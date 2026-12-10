# encoding: utf-8
###########################################################################################################
#
#	Calligraphic Brush — Filter with dialog for Glyphs
#
#	Strokes every path with a fixed oval or rectangular nib (shape, angle, thickness, width),
#	like Illustrator's calligraphic brush.
#
#	Sweep method adapted from VectorCraft, crates/brush/src/calli.rs
#	https://github.com/storytold/vectorcraft
#	Copyright (c) 2026 ArtCraft Team and the VectorCraft contributors, MIT License
#	(see VectorCraft-LICENSE-MIT.txt in this bundle)
#
###########################################################################################################

import objc
from collections import namedtuple
from math import acos, atan2, ceil, cos, degrees, hypot, radians, sin
from GlyphsApp import Glyphs, GSLayer, GSPath, GSNode, LINE, CURVE, OFFCURVE
from GlyphsApp.plugins import FilterWithDialog
from AppKit import NSAffineTransform, NSBezierPath, NSClickGestureRecognizer, NSColor, NSGradient, NSImage
from vanilla import Window, Group, TextBox, EditText, Slider, CheckBox, ImageView, SegmentedButton, Button
from vanilla.vanillaEditText import VanillaEditTextDelegate

KEY = "com.calligraphicbrush.CalligraphicBrush."
DEFAULTS = {"shape": 0, "angle": 30, "roundness": 20, "width": 100, "extremes": True, "toleranceStep": 6, "settingsOpen": False,  # step 6 = 3 units
	"vary": False, "angleEnd": None, "roundnessEnd": None, "widthEnd": None}  # end nib; None: same as the start
SHAPES = ["oval", "rectangle"]  # nib shapes, in the order of the Shape buttons
TOLERANCES = [0.1, 0.25, 0.5, 1, 1.5, 2, 3, 5, 6]  # units, one per slider tick
FIELDS = {  # key: (label, unit shown in the field, smallest value allowed, largest value allowed)
	"angle": ("Angle", "°", None, None),
	"roundness": ("Ratio", "%", 1, 100),  # stored as "roundness" so saved settings still work
	"width": ("Size", "", 1, None),  # stored as "width" so saved settings and custom parameters still work
}
TIPS = {  # shown when the pointer rests on a title
	"shape": "Nib shape. Oval gives round ends; Rectangle gives square ends and sharp, chisel-like corners.",
	"angle": "Nib angle in degrees. 0° is horizontal.",
	"roundness": "Nib thickness as a % of its width. 100% is a circle or square; low values are flat.",
	"width": "Nib size: its length in font units. At 1000 units per em, 100 is 1/10 em.",
	"tolerance": "How far the curves may stray from the exact edge. Lower: more exact, more nodes.",
	"extremes": "Add nodes at the extreme points of curves.",
	"vary": "Use a different nib at the end of each path: its angle, thickness and size change evenly from the start node to the end.",
}
DISCLOSURE_BEZEL, PUSH_ON_PUSH_OFF = 5, 1  # NSBezelStyleDisclosure, NSButtonTypePushOnPushOff
ARROW_STEPS = {"moveUp:": 1, "moveDown:": -1, "moveUpAndModifySelection:": 10, "moveDownAndModifySelection:": -10}
PREVIEW_SIZE = (240, 76)  # points; the nib and sample stroke at the top of the dialog (sets its width)

CURVE_SAMPLES = 64  # exact edge points measured per curve segment
ARC_STEP = 3        # degrees between measured points around corners and ends
SMOOTH_TURN = 0.5   # degrees: a smaller turn between segments counts as smooth

Settings = namedtuple("Settings", "angle roundness width extremes tolerance shape end")
Settings.__new__.__defaults__ = (None,)  # end: (angle, roundness, width) at the end of the path, or None


# ---------- vectors ----------
def add(a, b): return (a[0] + b[0], a[1] + b[1])
def sub(a, b): return (a[0] - b[0], a[1] - b[1])
def mul(a, k): return (a[0] * k, a[1] * k)
def dot(a, b): return a[0] * b[0] + a[1] * b[1]
def cross(a, b): return a[0] * b[1] - a[1] * b[0]
def dist(a, b): return hypot(a[0] - b[0], a[1] - b[1])

def rot(v, deg):
	r = radians(deg)
	return (v[0] * cos(r) - v[1] * sin(r), v[0] * sin(r) + v[1] * cos(r))

def unit(v):
	n = hypot(*v)
	return (v[0] / n, v[1] / n) if n > 1e-9 else None


# ---------- cubic Béziers ----------
def bez(c, t):
	m = 1 - t
	return tuple(m**3 * c[0][i] + 3*m*m*t * c[1][i] + 3*m*t*t * c[2][i] + t**3 * c[3][i] for i in range(2))

def bez_d1(c, t):
	m = 1 - t
	return tuple(3 * (m*m * (c[1][i] - c[0][i]) + 2*m*t * (c[2][i] - c[1][i]) + t*t * (c[3][i] - c[2][i])) for i in range(2))

def bez_d2(c, t):
	return tuple(6 * ((1 - t) * (c[2][i] - 2*c[1][i] + c[0][i]) + t * (c[3][i] - 2*c[2][i] + c[1][i])) for i in range(2))


# ---------- the nib ----------
def nib_shape(angle, roundness, width, shape):
	"""(long axis, short axis, half width, half thickness, shape)."""
	t = radians(angle)
	a = width / 2.0
	b = a * min(max(roundness, 1), 100) / 100.0
	return (cos(t), sin(t)), (-sin(t), cos(t)), a, b, shape

class Nib(object):
	"""The nib at any fraction f of the way along the path (0 = start, 1 = end).
	Without an end nib it is the same everywhere; otherwise angle, thickness and width change evenly."""

	def __init__(self, cfg):
		self.shape = cfg.shape
		self.start = (cfg.angle, cfg.roundness, cfg.width)
		self.end = tuple(cfg.end) if cfg.end else self.start
		self.varies = self.end != self.start
		self.fixed = nib_shape(cfg.angle, cfg.roundness, cfg.width, cfg.shape)
		self.reach = max(cfg.width, self.end[2]) / 2.0  # the most any nib reaches from the path

	def at(self, f):
		if not self.varies:
			return self.fixed
		return nib_shape(*([s + (e - s) * f for s, e in zip(self.start, self.end)] + [self.shape]))

make_nib = Nib

def reach(nib, d):
	"""How far the nib reaches in direction d."""
	u, v, a, b, shape = nib
	if shape == "rectangle":
		return a * abs(dot(u, d)) + b * abs(dot(v, d))
	return hypot(a * dot(u, d), b * dot(v, d))

def support(nib, d):
	"""The point of an oval nib that reaches farthest in direction d."""
	u, v, a, b = nib[:4]
	du, dv = dot(u, d), dot(v, d)
	den = max(hypot(a * du, b * dv), 1e-12)
	return add(mul(u, a * a * du / den), mul(v, b * b * dv / den))


# ---------- reading the skeleton ----------
def segments(path):
	"""Each line as [p0, p1] and each curve as [p0, c1, c2, p3]."""
	nodes = list(path.nodes)
	if path.closed:  # Glyphs keeps a closed path's start node last in the list
		i = next((k for k in range(len(nodes) - 1, -1, -1) if nodes[k].type != OFFCURVE), None)
		if i is None:
			return
		nodes = nodes[i:] + nodes[:i + 1]
	if len(nodes) < 2:
		return
	start, off = (nodes[0].position.x, nodes[0].position.y), []
	for n in nodes[1:]:
		p = (n.position.x, n.position.y)
		if n.type == OFFCURVE:
			off.append(p)
			continue
		if len(off) == 2:
			yield [start] + off + [p]
		elif p != start:
			yield [start, p]
		start, off = p, []

class Run(list):
	"""(point, direction) samples along one piece of the skeleton.
	A curve's run keeps its curve, so points between two samples can be found exactly.
	where(t) is how far along the whole path the curve is at t (0 to 1), for a changing nib."""
	curve = None
	ts = None
	where = staticmethod(lambda t: 0.0)
	length = 0.0  # length of the whole path; 0 for fans, where the nib turns in place

def along(run, i, s=None):
	"""How far along the path sample i is, or the point a fraction s back towards sample i-1."""
	if run.ts is None:
		return run.where(0.0)
	t = run.ts[i] if s is None else run.ts[i - 1] + (run.ts[i] - run.ts[i - 1]) * s
	return run.where(t)

def sample(c):
	"""(point, direction) pairs along one segment."""
	if len(c) == 2:
		tg = unit(sub(c[1], c[0]))
		return Run([(c[0], tg), (c[1], tg)]) if tg else Run()
	out, ts = Run(), []
	for s in range(CURVE_SAMPLES + 1):
		t = s / float(CURVE_SAMPLES)
		tg = unit(bez_d1(c, min(max(t, 0.0001), 0.9999)))  # just inside, so a retracted handle still has a direction
		if tg:
			out.append((bez(c, t), tg))
			ts.append(t)
	out.curve, out.ts = c, ts
	return out if len(out) > 1 else Run()

def fan(p, tg, turn, f=0.0):
	"""The nib turning in place at p, a fraction f along the path: corners and the ends."""
	steps = max(int(ceil(abs(turn) / ARC_STEP)), 2)
	run = Run([(p, rot(tg, turn * k / float(steps))) for k in range(steps + 1)])
	run.where = lambda t: f
	return run

def between(run, i, s):
	"""Point and direction a fraction s of the way from sample i-1 to sample i."""
	(p0, t0), (p1, t1) = run[i - 1], run[i]
	if run.curve is not None:
		t = run.ts[i - 1] + (run.ts[i] - run.ts[i - 1]) * s
		return bez(run.curve, t), unit(bez_d1(run.curve, min(max(t, 0.0001), 0.9999))) or t1
	turn = degrees(atan2(cross(t0, t1), dot(t0, t1)))
	return add(p0, mul(sub(p1, p0), s)), rot(t0, turn * s)

def corner(before, after, f):
	"""A fan between two runs, or None if they already meet smoothly."""
	p, a = before[-1]
	b = after[0][1]
	turn = degrees(atan2(cross(a, b), dot(a, b)))
	return fan(p, a, turn, f) if abs(turn) > SMOOTH_TURN else None

def runs_for(path, varies=False):
	"""The path as runs of (point, direction): segments with corner fans between them.
	For a changing nib, lines are sampled like curves too, and every run knows how far along the path it is."""
	parts = list(segments(path))
	if varies:  # a line as an evenly spaced straight curve
		parts = [c if len(c) == 4 else [c[0], add(c[0], mul(sub(c[1], c[0]), 1 / 3.0)),
			add(c[0], mul(sub(c[1], c[0]), 2 / 3.0)), c[1]] for c in parts]
	lengths = []  # per part: length so far at each of CURVE_SAMPLES steps
	for c in parts:
		pts = [bez(c, k / float(CURVE_SAMPLES)) for k in range(CURVE_SAMPLES + 1)] if len(c) == 4 else c
		lengths.append([0.0])
		for p, q in zip(pts, pts[1:]):
			lengths[-1].append(lengths[-1][-1] + dist(p, q))
	total = sum(l[-1] for l in lengths) or 1.0

	def where(offset, table):
		def f(t):
			x = min(max(t, 0.0), 1.0) * (len(table) - 1)
			k = min(int(x), len(table) - 2)
			return (offset + table[k] + (table[k + 1] - table[k]) * (x - k)) / total
		return f

	runs, offset = [], 0.0
	for c, table in zip(parts, lengths):
		part = sample(c)
		if part:
			part.where, part.length = where(offset, table), total
			turn = runs and corner(runs[-1], part, offset / total)
			runs += [turn, part] if turn else [part]
		offset += table[-1]
	turn = path.closed and not varies and runs and corner(runs[-1], runs[0], 1.0)
	return runs + [turn] if turn else runs


# ---------- curve fitting (Schneider, with the exact edge tangents) ----------
def generate(P, U, t0, t1):
	"""Best cubic through P with handle directions t0 and t1 (least squares)."""
	p0, p3 = P[0], P[-1]
	c00 = c01 = c11 = x0 = x1 = 0.0
	for d, u in zip(P, U):
		m = 1 - u
		b0, b1, b2, b3 = m**3, 3*m*m*u, 3*m*u*u, u**3
		v1, v2 = mul(t0, b1), mul(t1, -b2)
		rest = sub(d, add(mul(p0, b0 + b1), mul(p3, b2 + b3)))
		c00 += dot(v1, v1); c01 += dot(v1, v2); c11 += dot(v2, v2)
		x0 += dot(v1, rest); x1 += dot(v2, rest)
	det = c00 * c11 - c01 * c01
	seg = dist(p0, p3)
	a1 = a2 = -1
	if abs(det) > 1e-12:
		a1 = (x0 * c11 - x1 * c01) / det
		a2 = (c00 * x1 - c01 * x0) / det
	if not (1e-6 * seg < a1 < 3 * seg and 1e-6 * seg < a2 < 3 * seg):
		a1 = a2 = seg / 3.0
	return [p0, add(p0, mul(t0, a1)), sub(p3, mul(t1, a2)), p3]

def max_error(P, U, c):
	worst, split = 0.0, len(P) // 2
	for i in range(1, len(P) - 1):
		e = dist(bez(c, U[i]), P[i])
		if e > worst:
			worst, split = e, i
	return worst, split

def reparam(P, U, c):
	"""One Newton step towards each point's closest parameter."""
	out = []
	for d, u in zip(P, U):
		q1, q2 = bez_d1(c, u), bez_d2(c, u)
		diff = sub(bez(c, u), d)
		den = dot(q1, q1) + dot(diff, q2)
		out.append(min(max(u - dot(diff, q1) / den, 0.0), 1.0) if abs(den) > 1e-12 else u)
	return out

def fit(P, T, tol):
	"""Cubics within tol of the points P, with tangents T at the ends and splits."""
	if len(P) == 2:
		k = dist(P[0], P[1]) / 3.0
		return [[P[0], add(P[0], mul(T[0], k)), sub(P[1], mul(T[1], k)), P[1]]]
	L = [0.0]
	for a, b in zip(P, P[1:]):
		L.append(L[-1] + dist(a, b))
	U = [l / L[-1] for l in L]
	c = generate(P, U, T[0], T[-1])
	e, split = max_error(P, U, c)
	if e < tol * 4:
		for _ in range(20):
			if e < tol:
				return [c]
			U = reparam(P, U, c)
			c = generate(P, U, T[0], T[-1])
			e, split = max_error(P, U, c)
		if e < tol:
			return [c]
	split = min(max(split, 1), len(P) - 2)
	return fit(P[:split + 1], T[:split + 1], tol) + fit(P[split:], T[split:], tol)

def is_straight(P, tol):
	chord = sub(P[-1], P[0])
	n = hypot(*chord)
	return n > 1e-9 and all(
		abs(cross(chord, sub(q, P[0]))) / n < tol / 4 and dot(sub(q, P[0]), chord) >= -1e-6 for q in P)


# ---------- outlines ----------
def nib_corner_key(nib, d):
	"""Which corner of a rectangular nib reaches farthest in direction d."""
	return dot(nib[0], d) >= 0, dot(nib[1], d) >= 0

def nib_corner(nib, key):
	u, v, a, b = nib[:4]
	return add(mul(u, a if key[0] else -a), mul(v, b if key[1] else -b))

def edge_dir(run, side, nib, tg, f):
	"""Direction in which the edge touches the nib. A steady nib touches at right angles to the path;
	a changing nib touches where its growth and the path's motion balance (the sweep's envelope)."""
	if not nib.varies or not run.length:
		return rot(tg, side)
	df = 1e-4
	lo, hi = max(f - df, 0.0), min(f + df, 1.0)
	grow = lambda d: (reach(nib.at(hi), d) - reach(nib.at(lo), d)) / ((hi - lo) * run.length)
	phi = float(side)
	for _ in range(8):  # cos(phi) = -growth: the touching point leans back as the nib grows, forward as it shrinks
		phi = degrees(acos(min(max(-grow(rot(tg, phi)), -1.0), 1.0))) * (1 if side > 0 else -1)
	return rot(tg, phi)

def edge_points(run, side, nib):
	"""Exact edge points for one side (+90 left, -90 right) of a run, with the path direction there.
	A rectangular nib's edge follows one corner at a time; where it changes corner, the nib's side
	is added as a straight line between two sharp points (marked True).
	A changing nib's edge is not parallel to the path, so its direction is left to the curve fitting (None)."""
	way = (lambda tg: None) if nib.varies else (lambda tg: tg)
	if nib.shape != "rectangle":
		out = []
		for i, (p, tg) in enumerate(run):
			f = along(run, i)
			out.append((add(p, support(nib.at(f), edge_dir(run, side, nib, tg, f))), way(tg)))
		return out
	key = lambda tg, f: nib_corner_key(nib.at(f), edge_dir(run, side, nib, tg, f))
	out, last = [], None
	for i, (p, tg) in enumerate(run):
		f = along(run, i)
		k, start = key(tg, f), 0.0
		for _ in range(4):  # between two samples the edge passes at most a few corners
			if last is None or k == last:
				break
			lo, hi = start, 1.0
			for _ in range(40):  # find where the corner changes
				mid = (lo + hi) / 2.0
				if key(between(run, i, mid)[1], along(run, i, mid)) == last:
					lo = mid
				else:
					hi = mid
			q, qt = between(run, i, hi)
			f_hi = along(run, i, hi)
			at, new = nib.at(f_hi), key(qt, f_hi)
			out.append((add(q, nib_corner(at, last)), way(qt), True))
			out.append((add(q, nib_corner(at, new)), way(qt), True))
			last, start = new, hi
		out.append((add(p, nib_corner(nib.at(f), k)), way(tg)))
		last = k
	return out

def open_contour(runs, nib):
	"""One closed outline around an open stroke: left edge, end cap, right edge back, start cap."""
	left = [edge_points(r, 90, nib) for r in runs]
	right = [edge_points(r, -90, nib)[::-1] for r in reversed(runs)]
	(p0, t0), (p1, t1) = runs[0][0], runs[-1][-1]
	end_cap = edge_points(fan(p1, t1, -180, 1.0), 90, nib)
	start_cap = edge_points(fan(p0, mul(t0, -1), -180, 0.0), 90, nib)
	return left + [end_cap] + right + [start_cap]

def raw_contours(path, nib):
	"""The stroke around one skeleton path: each contour is a list of runs of (edge point, direction).
	An open path gets one outline with ends; a closed path gets an outer and an inner outline.
	With a changing nib a closed path is drawn like an open one that ends where it began, both nibs showing there."""
	runs = runs_for(path, nib.varies)
	if not runs:
		return []
	if path.closed and not nib.varies:
		return [[edge_points(r, 90, nib) for r in runs], [edge_points(r, -90, nib)[::-1] for r in reversed(runs)]]
	return [open_contour(runs, nib)]

def vertices(runs, tol):
	"""One closed polyline: [point, direction or None, starts a new piece?]."""
	V = []
	for run in runs:
		for k, item in enumerate(run):
			q, tg = item[0], item[1]
			starts = k == 0 or len(item) > 2  # a node of the skeleton, or a sharp point of a rectangular nib
			if V and dist(q, V[-1][0]) < 1e-6:
				V[-1][2] = V[-1][2] or starts
				continue
			if k == 0 and V and dist(q, V[-1][0]) < tol * 2:  # tiny step at a smooth node
				V[-1] = [q, tg, True]
				continue
			V.append([q, tg, starts])
	while len(V) > 1 and dist(V[0][0], V[-1][0]) < 1e-6:
		V.pop()
	if V:
		V[0][2] = True
	return V

def drop_spikes(V):
	"""Remove points where the edge doubles straight back on itself (zero-width spikes)."""
	i = 0
	while len(V) > 3 and i < len(V):
		a, b, c = V[i - 1][0], V[i][0], V[(i + 1) % len(V)][0]
		d1, d2 = unit(sub(b, a)), unit(sub(c, b))
		if d1 and d2 and dot(d1, d2) < -0.9999:
			V[i - 1][2] = V[(i + 1) % len(V)][2] = True
			del V[i]
			if len(V) > 3 and dist(V[i - 1][0], V[i % len(V)][0]) < 1e-6:
				del V[i % len(V)]
			i = max(i - 2, 0)
		else:
			i += 1
	return V

def crossing(p, p2, q, q2):
	r, s = sub(p2, p), sub(q2, q)
	den = cross(r, s)
	if abs(den) < 1e-12:
		return None
	t, u = cross(sub(q, p), s) / den, cross(sub(q, p), r) / den
	return (t, u) if 1e-9 < t < 1 - 1e-9 and 1e-9 < u < 1 - 1e-9 else None

def simple_loops(V):
	"""Split a closed polyline wherever it crosses itself, keeping each part's direction.
	The parts fill exactly the same area (nonzero rule), but none of them crosses itself."""
	n = len(V)
	box = lambda i: (min(V[i][0][0], V[(i + 1) % n][0][0]), max(V[i][0][0], V[(i + 1) % n][0][0]),
		min(V[i][0][1], V[(i + 1) % n][0][1]), max(V[i][0][1], V[(i + 1) % n][0][1]))
	boxes = [box(i) for i in range(n)]
	hits = {}  # segment -> [(t, crossing id)]
	active, count = [], 0
	for i in sorted(range(n), key=lambda i: boxes[i][0]):
		active = [j for j in active if boxes[j][1] >= boxes[i][0]]
		for j in active:
			if (i - j) % n in (1, n - 1) or boxes[j][3] < boxes[i][2] or boxes[i][3] < boxes[j][2]:
				continue
			c = crossing(V[i][0], V[(i + 1) % n][0], V[j][0], V[(j + 1) % n][0])
			if c:
				hits.setdefault(i, []).append((c[0], count))
				hits.setdefault(j, []).append((c[1], count))
				count += 1
		active.append(i)
	if not count:
		return [V]
	points, nxt, pair = [], [], {}
	for i in range(n):
		points.append(V[i])
		p, q = V[i][0], V[(i + 1) % n][0]
		for t, c in sorted(hits.get(i, [])):
			pair.setdefault(c, []).append(len(points))
			points.append([add(p, mul(sub(q, p), t)), None, True])
	nxt = [(k + 1) % len(points) for k in range(len(points))]
	for a, b in pair.values():  # reconnect each crossing so the paths touch instead of crossing
		nxt[a], nxt[b] = nxt[b], nxt[a]
	loops, seen = [], set()
	for k in range(len(points)):
		if k in seen:
			continue
		loop = []
		while k not in seen:
			seen.add(k)
			loop.append(points[k])
			k = nxt[k]
		loops.append(loop)
	return loops

def smooth_turn(V, i):
	"""The edge direction at vertex i if the edge barely turns there (under 10°), else None."""
	n = len(V)
	d1, d2 = unit(sub(V[i % n][0], V[(i - 1) % n][0])), unit(sub(V[(i + 1) % n][0], V[i % n][0]))
	return unit(add(d1, d2)) if d1 and d2 and dot(d1, d2) > 0.985 else None

def fit_loop(V, tol):
	"""Segments for one closed loop: fitted piece by piece between its corners and nodes."""
	starts = [i for i, v in enumerate(V) if v[2]] or [0]
	segs = []
	for a, b in zip(starts, starts[1:] + [starts[0] + len(V)]):
		piece = [V[i % len(V)] for i in range(a, b + 1)]
		ends = [smooth_turn(V, a), smooth_turn(V, b)]  # where the edge runs on smoothly into the next piece
		P = [v[0] for v in piece]
		if len(P) < 2:
			continue
		T = []
		for i, v in enumerate(piece):
			travel = sub(P[min(i + 1, len(P) - 1)], P[max(i - 1, 0)])
			if v[1]:
				t = v[1]  # the edge of a steady nib always runs parallel to the path
			elif i in (0, len(P) - 1) and ends[i and 1]:
				t = ends[i and 1]  # same direction on both sides of the join, so the node stays smooth
			elif i == 0:
				t = unit(sub(P[1], P[0]))  # a crossing point: follow the polyline
			elif i == len(P) - 1:
				t = unit(sub(P[-1], P[-2]))
			else:
				t = unit(travel)
			t = t or (1.0, 0.0)
			T.append(mul(t, -1) if dot(t, travel) < 0 else t)  # point it the way the edge travels
		segs += [[P[0], P[-1]]] if is_straight(P, tol) else fit(P, T, tol)
	for i, seg in enumerate(segs):  # a curve meeting a line almost smoothly takes the line's direction
		nxt = segs[(i + 1) % len(segs)]
		if (len(seg) == 4) != (len(nxt) == 4):
			line = unit(sub(nxt[1], nxt[0])) if len(nxt) == 2 else unit(sub(seg[1], seg[0]))
			curve, k = (seg, 2) if len(seg) == 4 else (nxt, 1)
			handle = sub(curve[k], curve[3 if k == 2 else 0])
			if line and unit(handle) and abs(dot(line, unit(handle))) > 0.99:  # under about 8°
				curve[k] = add(curve[3 if k == 2 else 0], mul(line, hypot(*handle) * (1 if dot(line, handle) > 0 else -1)))
	return segs

def skeleton_lines(path, varies=False):
	"""The skeleton as short straight pieces, fine enough to measure the nib's reach exactly,
	each with how far along the path it is (lines are split too when the nib changes along them)."""
	points = []
	for c in segments(path):
		if len(c) == 2:
			piece = [add(c[0], mul(sub(c[1], c[0]), k / 64.0)) for k in range(65)] if varies else list(c)
		else:
			piece = [bez(c, k / 256.0) for k in range(257)]
		points += piece[1:] if points else piece
	lines = list(zip(points, points[1:]))
	total = sum(dist(p, q) for p, q in lines) or 1.0
	out, done = [], 0.0
	for p, q in lines:
		step = dist(p, q)
		out.append((p, q, (done + step / 2.0) / total))
		done += step
	return out

def nib_reach(nib, p, q):
	"""How far the segment p–q is from the origin, measured in nib sizes (1 = touching the nib's edge)."""
	u, v, a, b, shape = nib
	x0, y0 = dot(p, u) / a, dot(p, v) / b
	x1, y1 = dot(q, u) / a, dot(q, v) / b
	dx, dy = x1 - x0, y1 - y0
	if shape != "rectangle":
		d2 = dx * dx + dy * dy
		t = min(max(-(x0 * dx + y0 * dy) / d2, 0.0), 1.0) if d2 > 1e-18 else 0.0
		return hypot(x0 + dx * t, y0 + dy * t)
	candidates = [0.0, 1.0]
	for num, den in ((-x0, dx), (-y0, dy), (y0 - x0, dx - dy), (-y0 - x0, dx + dy)):
		if abs(den) > 1e-18 and 0.0 < num / den < 1.0:
			candidates.append(num / den)
	return min(max(abs(x0 + dx * t), abs(y0 + dy * t)) for t in candidates)

def covered(q, lines, nib):
	"""True if the nib covers point q somewhere along the skeleton."""
	reach = nib.reach * 1.5
	for p0, p1, f in lines:
		if min(p0[0], p1[0]) - reach > q[0] or max(p0[0], p1[0]) + reach < q[0] \
				or min(p0[1], p1[1]) - reach > q[1] or max(p0[1], p1[1]) + reach < q[1]:
			continue
		if nib_reach(nib.at(f), sub(p0, q), sub(p1, q)) <= 1.0:
			return True
	return False

def winding(loops, q):
	"""How many times the loops wind around point q (nonzero rule: ink where this is not 0)."""
	w = 0
	for loop in loops:
		for i in range(len(loop)):
			(x1, y1), (x2, y2) = loop[i - 1][0], loop[i][0]
			if (y1 <= q[1]) != (y2 <= q[1]) and x1 + (q[1] - y1) * (x2 - x1) / (y2 - y1) > q[0]:
				w += 1 if y2 > y1 else -1
	return w

def is_edge(loop, loops, lines, nib):
	"""True if ink lies on one side of the loop and not the other anywhere along it.
	Loops left inside ink (or inside empty space) by folds in the edge are not edges, and neither is
	the inner outline of a counter that the nib fills completely; the second check measures the nib directly."""
	n = len(loop)
	spread = range(0, n, max(n // 40, 1))  # spaced around the loop: a loop may be an edge along only part of it
	longest = sorted(range(n), key=lambda i: -dist(loop[i - 1][0], loop[i][0]))[:8]
	for i in list(longest) + list(spread):
		a, b = loop[i - 1][0], loop[i][0]
		side = unit(rot(sub(b, a), 90))
		if side:
			mid = mul(add(a, b), 0.5)
			if (winding(loops, add(mid, mul(side, 0.05))) != 0) == (winding(loops, sub(mid, mul(side, 0.05))) != 0):
				continue  # ink (or empty space) on both sides here
			if covered(add(mid, mul(side, 1.0)), lines, nib) != covered(sub(mid, mul(side, 1.0)), lines, nib):
				return True  # and the nib really reaches one side but not the other
	return False

def area(points):
	return sum(cross(points[i - 1], points[i]) for i in range(len(points))) / 2.0

def outlines(path, nib, tol):
	"""The stroke around one skeleton path, as simple closed contours of segments.
	Glyphs decides holes by how contours nest, so only loops that really edge the ink are kept."""
	loops, lines = [], skeleton_lines(path, nib.varies)
	for runs in raw_contours(path, nib):
		V = drop_spikes(vertices(runs, tol))
		if len(V) >= 3:
			loops += [loop for loop in simple_loops(V) if len(loop) >= 3]
	out = []
	for loop in loops:
		pts = [v[0] for v in loop]
		xs, ys = [p[0] for p in pts], [p[1] for p in pts]
		if max(max(xs) - min(xs), max(ys) - min(ys)) < tol * 2 or abs(area(pts)) < tol * tol:
			continue  # specks left by folds in the edge
		if nib.varies and 2 * abs(area(pts)) / sum(dist(pts[i - 1], pts[i]) for i in range(len(pts))) < 3:
			continue  # slivers left where a changing nib's inner edge folds (under 3 units wide on average)
		if not is_edge(loop, loops, lines, nib):
			continue
		segs = fit_loop(loop, tol)
		if segs:
			out.append(segs)
	return out

def to_gspath(segs):
	path = GSPath()
	for i, s in enumerate(segs):
		for xy in s[1:-1]:
			path.nodes.append(GSNode(xy, OFFCURVE))
		path.nodes.append(GSNode(s[-1], CURVE if len(s) == 4 else LINE))
		nxt = segs[(i + 1) % len(segs)]
		a, b = unit(sub(s[-1], s[-2])), unit(sub(nxt[1], nxt[0]))
		path.nodes[-1].smooth = bool(a and b and dot(a, b) > 0.9998)
	path.closed = True
	return path


# ---------- applying it to a layer ----------
def font_grid(layer):
	"""The font's grid step (Grid spacing / Subdivision in Font Info), or 0 for no grid."""
	glyph = layer.parent
	font = glyph.parent if glyph is not None else None
	font = font or Glyphs.font
	try:
		return max(float(font.gridLength), 0.0) if font is not None else 0.0
	except Exception:
		return 0.0

def snap(paths, grid):
	"""Round every point to the grid and rebuild each path from the rounded points.
	Building new nodes (rather than moving the old ones) stops Glyphs nudging smooth nodes off the grid.
	Segments that collapse to a point are dropped; a node stays smooth while its handles stay in line."""
	if grid <= 0:
		return
	on_grid = lambda v: round(v / grid) * grid
	for path in paths:
		pts = [[on_grid(node.position.x), on_grid(node.position.y), node.type, node.smooth] for node in path.nodes]
		n = len(pts)
		for i, (x, y, kind, smooth) in enumerate(pts):  # a smooth node at an extreme keeps straight handles
			before, after = pts[i - 1], pts[(i + 1) % n]
			if smooth and kind != OFFCURVE and before[2] == OFFCURVE and after[2] == OFFCURVE:
				d = (after[0] - before[0], after[1] - before[1])
				for k in (0, 1):
					if abs(d[k]) <= abs(d[1 - k]) * 0.05:
						before[k] = after[k] = pts[i][k]
		oncurve = [i for i, p in enumerate(pts) if p[2] != OFFCURVE]
		doomed = set()
		if len(oncurve) >= 3:
			previous = pts[oncurve[-1]][:2]
			for i in oncurve:
				handles, k = [], i - 1
				while pts[k % n][2] == OFFCURVE:
					handles.append(k % n)
					k -= 1
				left = len(oncurve) - len([j for j in doomed if pts[j][2] != OFFCURVE])
				if pts[i][:2] == previous and all(pts[h][:2] == previous for h in handles) and left > 2:
					doomed.update([i] + handles)
				else:
					previous = pts[i][:2]
		pts = [p for i, p in enumerate(pts) if i not in doomed]
		n, nodes = len(pts), []
		for i, (x, y, kind, smooth) in enumerate(pts):
			if smooth:
				a, b = pts[i - 1], pts[(i + 1) % n]
				d1, d2 = (x - a[0], y - a[1]), (b[0] - x, b[1] - y)
				u1, u2 = unit(d1), unit(d2)
				smooth = bool(u1 and u2) and dot(u1, u2) > 0.999  # within about 2.5 degrees after rounding
			node = GSNode((x, y), kind)
			node.smooth = bool(smooth) and kind != OFFCURVE
			nodes.append(node)
		path.nodes = nodes

def tidy(paths, extremes, grid):
	"""Remove the overlaps inside a group of paths, apart from the rest of the layer."""
	tmp = GSLayer()
	for p in paths:
		tmp.shapes.append(p)
	tmp.removeOverlap()
	if extremes:
		tmp.addNodesAtExtremes()
	tmp.correctPathDirection()
	snap(tmp.paths, grid)  # last, so nothing moves the points off the grid again
	return [p.copy() for p in tmp.paths]

def stroke_layer(layer, cfg, grid=0.0):
	originals = list(layer.paths)
	if not originals or cfg.width <= 0:
		return
	nib = make_nib(cfg)
	strokes = [[to_gspath(s) for s in outlines(p, nib, cfg.tolerance) if s] for p in originals]
	for p in originals:
		layer.shapes.remove(p)
	for stroke in strokes:
		try:
			stroke = tidy(stroke, cfg.extremes, grid)
		except Exception as e:
			print("Calligraphic Brush: could not remove overlaps (%s); kept them." % e)
			snap(stroke, grid)
		for p in stroke:
			layer.shapes.append(p)


def settings_from_parameters(params):
	"""Settings from a custom parameter such as "shape:1; angle:30; thickness:20; width:100; extremes:1; tolerance:2",
	optionally with an end nib: "angleEnd:60; thicknessEnd:20; widthEnd:60"."""
	get = lambda key, default: params.get(key, default)
	flag = lambda value: str(value).strip().lower() not in ("0", "false", "no", "off")
	shape = str(get("shape", DEFAULTS["shape"])).strip().lower()
	if shape not in SHAPES:
		try:
			shape = SHAPES[min(max(int(float(shape)), 0), len(SHAPES) - 1)]
		except ValueError:
			shape = SHAPES[0]
	cfg = Settings(
		float(get("angle", DEFAULTS["angle"])),
		float(get("thickness", get("roundness", DEFAULTS["roundness"]))),
		float(get("width", DEFAULTS["width"])),
		flag(get("extremes", DEFAULTS["extremes"])),
		float(get("tolerance", TOLERANCES[DEFAULTS["toleranceStep"]])),
		shape)
	if any(k in params for k in ("angleEnd", "thicknessEnd", "roundnessEnd", "widthEnd")):
		cfg = cfg._replace(end=(float(get("angleEnd", cfg.angle)),  # anything left out stays as at the start
			float(get("thicknessEnd", get("roundnessEnd", cfg.roundness))), float(get("widthEnd", cfg.width))))
	return cfg


# ---------- the dialog ----------
def number(text):
	"""The number typed in a field, ignoring its unit ("30°", "20 %") and allowing a decimal comma."""
	return float(text.replace(",", ".").strip().rstrip("°%u ").strip())


NIB_BOX = PREVIEW_SIZE[1]  # the square nib panel on the left; the sample stroke fills the rest
SAMPLE_S = [(14, 28, "l"), (36, 62, "o"), (62, 57, "o"), (76, 38, "c"),
	(90, 19, "o"), (116, 14, "o"), (138, 48, "c")]  # the S curve in the sample panel, in points
_samples = {}
END_GREY = 0.72  # the end nib in the preview: a plain light grey

_Point = namedtuple("Point", "x y")
_Node = namedtuple("Node", "position type")      # just enough of a GSNode for outlines()
_Path = namedtuple("Path", "nodes closed")

def sample_stroke(angle, roundness, shape, end=None):
	"""The S curve stroked with the nib, as segments in preview points (cached).
	end is (angle, roundness, width as a multiple of the start width), or None."""
	key = (round(angle, 2), round(roundness, 2), shape, end)
	if key not in _samples:
		if len(_samples) > 200:
			_samples.clear()
		kinds = {"l": LINE, "c": CURVE, "o": OFFCURVE}
		path = _Path([_Node(_Point(x, y), kinds[t]) for x, y, t in SAMPLE_S], False)
		size = 20.0 / max(1.0, end[2]) if end else 20.0  # the larger nib is always 20 points wide
		cfg = Settings(angle, roundness, size, True, 0.25, shape, end and (end[0], end[1], size * end[2]))
		_samples[key] = outlines(path, make_nib(cfg), cfg.tolerance)
	return _samples[key]

def nib_preview(angle, roundness, shape="oval", end=None):
	"""Like the brush preview in Illustrator: the nib with an arrow for its angle, then a sample S stroke.
	Both are always the same size; only the angle, thickness and shape change.
	end is (angle, roundness, width as a multiple of the start width): that nib is drawn faintly behind."""
	w, h = PREVIEW_SIZE
	box = NIB_BOX
	size = box / 2.0 - 14  # half the longest nib's length, leaving room for the arrow
	scale = 1.0 / max(1.0, end[2]) if end else 1.0
	a = size * scale
	b = max(a * min(max(roundness, 1), 100) / 100.0, 0.6)
	sample = sample_stroke(angle, roundness, shape, end)

	def nib_path(a, b, angle):
		path = NSBezierPath.bezierPathWithRect_ if shape == "rectangle" else NSBezierPath.bezierPathWithOvalInRect_
		path = path(((-a, -b), (2 * a, 2 * b)))
		turn = NSAffineTransform.transform()
		turn.translateXBy_yBy_(box / 2.0, h / 2.0)
		turn.rotateByDegrees_(angle)
		path.transformUsingAffineTransform_(turn)
		return path

	def panel(x, width):
		NSColor.whiteColor().set()
		NSBezierPath.fillRect_(((x, 0), (width, h)))
		NSColor.colorWithCalibratedWhite_alpha_(0.88, 1.0).set()
		grid = NSBezierPath.bezierPath()
		grid.moveToPoint_((x + width / 2.0, 0))
		grid.lineToPoint_((x + width / 2.0, h))
		grid.moveToPoint_((x, h / 2.0))
		grid.lineToPoint_((x + width, h / 2.0))
		grid.setLineWidth_(1.0)
		grid.stroke()

	def border(x, width):
		NSColor.colorWithCalibratedWhite_alpha_(0.7, 1.0).set()
		NSBezierPath.strokeRect_(((x + 0.5, 0.5), (width - 1, h - 1)))

	def draw(rect):
		# nib panel
		panel(0, box)
		if end:
			end_a = size * end[2] * scale
			NSColor.colorWithCalibratedWhite_alpha_(END_GREY, 1.0).set()
			nib_path(end_a, max(end_a * min(max(end[1], 1), 100) / 100.0, 0.6), end[0]).fill()
		nib = nib_path(a, b, angle)
		arrow = NSBezierPath.bezierPath()  # a line through the nib, pointing along its angle
		reach = box / 2.0 - 5
		arrow.moveToPoint_((-reach, 0))
		arrow.lineToPoint_((reach, 0))
		arrow.moveToPoint_((reach - 7, 5))
		arrow.lineToPoint_((reach, 0))
		arrow.lineToPoint_((reach - 7, -5))
		arrow.setLineWidth_(1.2)
		turn = NSAffineTransform.transform()
		turn.translateXBy_yBy_(box / 2.0, h / 2.0)
		turn.rotateByDegrees_(angle)
		arrow.transformUsingAffineTransform_(turn)
		NSColor.colorWithCalibratedWhite_alpha_(0.15, 1.0).set()
		nib.fill()
		NSColor.blackColor().set()
		arrow.stroke()
		border(0, box)
		# sample stroke panel
		x0 = box + 8
		panel(x0, w - x0)
		stroke = NSBezierPath.bezierPath()
		for segs in sample:
			stroke.moveToPoint_((segs[0][0][0] + x0, segs[0][0][1]))
			for seg in segs:
				q = [(x + x0, y) for x, y in seg]
				if len(q) == 4:
					stroke.curveToPoint_controlPoint1_controlPoint2_(q[3], q[1], q[2])
				else:
					stroke.lineToPoint_(q[1])
			stroke.closePath()
		if end:  # black at the start, fading to the end nib's grey
			NSGradient.alloc().initWithStartingColor_endingColor_(
				NSColor.blackColor(), NSColor.colorWithCalibratedWhite_alpha_(END_GREY, 1.0)).drawInBezierPath_angle_(stroke, 0)
		else:
			NSColor.blackColor().set()
			stroke.fill()
		border(x0, w - x0)
		return True

	return NSImage.imageWithSize_flipped_drawingHandler_((w, h), False, draw)

class CalligraphicBrushFieldDelegate(VanillaEditTextDelegate):
	"""Lets ↑ and ↓ change a number field by 1, or by 10 with Shift."""

	def control_textView_doCommandBySelector_(self, control, textView, selector):
		name = selector.decode() if isinstance(selector, bytes) else str(selector)
		step = ARROW_STEPS.get(name)
		arrow = getattr(self, "arrow", None)
		if step is None or arrow is None:
			return False
		arrow(control.vanillaWrapper() if hasattr(control, "vanillaWrapper") else control, step)
		textView.selectAll_(None)
		return True

class NumberField(EditText):
	nsTextFieldDelegateClass = CalligraphicBrushFieldDelegate

def build_dialog(owner):
	"""The dialog's controls. owner supplies the callbacks; returns (window, group, fields)."""
	# Glyphs sizes the dialog with auto layout, and vanilla needs a window to build views in.
	# Regular-size controls, like Glyphs' own filters. Layout: preview, the nib (shape, start and end values),
	# then a Settings section that opens with a disclosure triangle.
	LABEL = 90  # label column; labels are right-aligned to its edge, as in Mac forms
	window = Window((300, 300))
	ui = window.group = Group("auto")
	ui.preview = ImageView("auto", horizontalAlignment="center", verticalAlignment="center", scale="none")
	ui.preview.getNSImageView().setAccessibilityLabel_("Brush preview")

	ui.shapeLabel = TextBox("auto", "Shape", alignment="right")
	ui.shapeLabel.setToolTip(TIPS["shape"])
	ui.shape = SegmentedButton("auto", [dict(title=""), dict(title="")], callback=owner.shapeChanged_)
	buttons = ui.shape.getNSSegmentedButton()
	buttons.setAccessibilityLabel_("Shape")
	for index, (symbol, name) in enumerate((("oval.fill", "Oval"), ("rectangle.fill", "Rectangle"))):
		icon = NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, name)  # Apple SF Symbols
		if icon is not None:
			buttons.setImage_forSegment_(icon, index)
		else:
			buttons.setLabel_forSegment_(name, index)
		buttons.setToolTip_forSegment_(name, index)
		buttons.setWidth_forSegment_(34, index)

	ui.startTitle = TextBox("auto", "Start", sizeStyle="small", alignment="center")
	ui.endTitle = TextBox("auto", "End", sizeStyle="small", alignment="center")
	for column in (ui.startTitle, ui.endTitle):
		column.getNSTextField().setTextColor_(NSColor.secondaryLabelColor())
	fields = {}
	rules = ["H:|-10-[preview(%d)]-10-|" % PREVIEW_SIZE[0], "H:|-10-[shapeLabel(%d)]-6-[shape]" % LABEL,
		"H:|-%d-[startTitle(56)]-28-[endTitle(56)]" % (10 + LABEL + 6)]
	for key, (label, _unit, _, _) in FIELDS.items():
		title = TextBox("auto", label, alignment="right")  # Mac forms: labels end at a shared edge
		title.setToolTip(TIPS[key])
		start = NumberField("auto", "", continuous=False, callback=owner.fieldChanged_)
		end = NumberField("auto", "", continuous=False, callback=owner.fieldChanged_)  # greyed out unless the end differs
		for field, name, field_key in ((start, label, key), (end, label + " at the end", key + "End")):
			field._target.arrow = owner.fieldStepped
			field.key = field_key
			field.getNSTextField().setAccessibilityLabel_(name)
			fields[field_key] = field
		arrow = TextBox("auto", "→", alignment="center")
		arrow.getNSTextField().setTextColor_(NSColor.secondaryLabelColor())
		for suffix, control in (("Label", title), ("Field", start), ("Arrow", arrow), ("EndField", end)):
			setattr(ui, key + suffix, control)
		rules.append("H:|-10-[{0}Label({1})]-6-[{0}Field(56)]-6-[{0}Arrow(16)]-6-[{0}EndField(56)]".format(key, LABEL))
	ui.vary = CheckBox("auto", "Different end nib", callback=owner.checkChanged_)
	ui.vary.key = "vary"
	ui.vary.setToolTip(TIPS["vary"])
	rules.append("H:|-%d-[vary]-10-|" % (10 + LABEL + 6))

	# Settings: a standard disclosure triangle and its label; clicking either opens it
	ui.settingsTriangle = Button("auto", "", callback=owner.settingsToggled_)
	triangle = ui.settingsTriangle.getNSButton()
	triangle.setBezelStyle_(DISCLOSURE_BEZEL)
	triangle.setButtonType_(PUSH_ON_PUSH_OFF)
	triangle.setTitle_("")
	triangle.setAccessibilityLabel_("Settings")
	ui.settingsTitle = TextBox("auto", "Settings")  # a standard label; clicking it opens the section too
	title = ui.settingsTitle.getNSTextField()
	title.addGestureRecognizer_(NSClickGestureRecognizer.alloc().initWithTarget_action_(owner, "settingsToggled:"))
	rules += ["H:|-10-[settingsTriangle(13)]-4-[settingsTitle]"]

	ui.settings = Group("auto")
	settings = ui.settings
	settings.toleranceLabel = TextBox("auto", "Tolerance", alignment="right")
	settings.toleranceLabel.setToolTip(TIPS["tolerance"])
	settings.toleranceLow = TextBox("auto", "Low", sizeStyle="small")
	settings.toleranceHigh = TextBox("auto", "High", sizeStyle="small")
	for end in (settings.toleranceLow, settings.toleranceHigh):
		end.getNSTextField().setTextColor_(NSColor.secondaryLabelColor())
	settings.toleranceSlider = Slider("auto", minValue=0, maxValue=len(TOLERANCES) - 1,
		tickMarkCount=len(TOLERANCES), stopOnTickMarks=True, callback=owner.toleranceChanged_)
	settings.toleranceSlider.getNSSlider().setAccessibilityLabel_("Tolerance")
	settings.extremesLabel = TextBox("auto", "Add Extremes", alignment="right")
	settings.extremesLabel.setToolTip(TIPS["extremes"])
	settings.extremes = CheckBox("auto", "", callback=owner.checkChanged_)
	settings.extremes.key = "extremes"
	settings.extremes.getNSButton().setAccessibilityLabel_("Add Extremes")
	settings.addAutoPosSizeRules([  # pinned to the top only, so the group can shrink to nothing
		"H:|-0-[toleranceLabel(%d)]-6-[toleranceLow]-6-[toleranceSlider]-6-[toleranceHigh]-0-|" % LABEL,
		"H:|-0-[extremesLabel(%d)]-6-[extremes(22)]" % LABEL,
		"V:|-8-[toleranceSlider(22)]-8-[extremes(22)]",
		"V:|-11-[toleranceLabel]", "V:|-13-[toleranceLow]", "V:|-13-[toleranceHigh]",
		"V:[toleranceSlider]-11-[extremesLabel]",
	])
	rules += ["H:|-10-[settings]-10-|"]

	# One column of rows; text labels sit 3 points lower than their 22-point controls to line up.
	ROW, GAP = 22, 6
	y = 10 + PREVIEW_SIZE[1] + 10
	rules += ["V:|-10-[preview(%d)]" % PREVIEW_SIZE[1], "V:|-%d-[shape(%d)]" % (y, ROW), "V:|-%d-[shapeLabel]" % (y + 3)]
	y += ROW + 8
	rules += ["V:|-%d-[startTitle]" % y, "V:|-%d-[endTitle]" % y]
	y += 16
	for key in FIELDS:
		rules += ["V:|-%d-[%sField(%d)]" % (y, key, ROW), "V:|-%d-[%sEndField(%d)]" % (y, key, ROW)]
		rules += ["V:|-%d-[%s%s]" % (y + 3, key, part) for part in ("Label", "Arrow")]
		y += ROW + GAP
	rules += ["V:|-%d-[vary(%d)]" % (y, ROW)]
	y += ROW + GAP
	# The bottom margin is a minimum, so while the sheet resizes nothing above it is pulled out of place.
	rules += ["V:|-%d-[settingsTriangle(22)]-0-[settings]-(>=12)-|" % y]
	ui.addAutoPosSizeRules(rules)
	triangle.centerYAnchor().constraintEqualToAnchor_(title.centerYAnchor()).setActive_(True)
	settings.height = settings.getNSView().heightAnchor().constraintEqualToConstant_(0)
	settings.height.setActive_(True)
	return window, ui, fields

SETTINGS_HEIGHT = 8 + 22 + 8 + 22  # gap, Tolerance row, gap, Add Extremes row


# ---------- the plugin ----------
class CalligraphicBrush(FilterWithDialog):

	@objc.python_method
	def settings(self):
		self.menuName = Glyphs.localize({"en": "Calligraphic Brush", "ar": "فرشاة الخط"})
		self.actionButtonLabel = Glyphs.localize({"en": "Apply", "ar": "تطبيق"})

		self.w, self.paletteView, self.fields = build_dialog(self)
		self.dialog = self.paletteView.getNSView()

	@objc.python_method
	def start(self):
		Glyphs.registerDefaults({KEY + k: v for k, v in DEFAULTS.items() if v is not None})
		for key in FIELDS:
			self.showValue(key, self.pref(key))
		self.paletteView.vary.set(bool(self.pref("vary")))
		self.showEnds()
		self.paletteView.settings.toleranceSlider.set(self.toleranceStep())
		self.paletteView.settings.extremes.set(bool(self.pref("extremes")))
		self.showSettings(bool(self.pref("settingsOpen")))
		self.paletteView.shape.set(self.shapeIndex())
		self.showPreview()

	# ----- helpers -----
	@objc.python_method
	def pref(self, key):
		value = Glyphs.defaults[KEY + key]
		return DEFAULTS[key] if value is None else value

	@objc.python_method
	def shapeIndex(self):
		return min(max(int(self.pref("shape")), 0), len(SHAPES) - 1)

	@objc.python_method
	def toleranceStep(self):
		return min(max(int(self.pref("toleranceStep")), 0), len(TOLERANCES) - 1)

	@objc.python_method
	def fmt(self, value):
		return ("%.2f" % float(value)).rstrip("0").rstrip(".")

	@objc.python_method
	def endValue(self, key):
		"""The end nib's value for angle, roundness or width; the start's until it is set."""
		value = self.pref(key + "End")
		return self.pref(key) if value is None else value

	@objc.python_method
	def value(self, key):
		"""The stored value behind a field: a start key such as "angle", or an end key such as "angleEnd"."""
		return self.endValue(key[:-3]) if key.endswith("End") else self.pref(key)

	@objc.python_method
	def endNib(self):
		"""(angle, roundness, width) at the end of the path, or None when the nib does not change."""
		return tuple(float(self.endValue(key)) for key in FIELDS) if self.pref("vary") else None

	@objc.python_method
	def showValue(self, key, value):
		self.fields[key].set(self.fmt(value) + FIELDS[key[:-3] if key.endswith("End") else key][1])  # e.g. 30°, 20%

	@objc.python_method
	def showEnds(self):
		"""End fields: editable with "Different end nib"; otherwise greyed out, showing the start values."""
		on = bool(self.pref("vary"))
		for key in FIELDS:
			self.fields[key + "End"].enable(on)
			self.showValue(key + "End", self.endValue(key) if on else self.pref(key))

	@objc.python_method
	def showPreview(self):
		end = self.endNib()
		width = float(self.pref("width")) or 1.0
		self.paletteView.preview.setImage(imageObject=nib_preview(
			float(self.pref("angle")), float(self.pref("roundness")), SHAPES[self.shapeIndex()],
			end and (end[0], end[1], end[2] / width)))

	@objc.python_method
	def store(self, key, value):
		Glyphs.defaults[KEY + key] = value
		if key == "vary" and value:  # the end fields come on holding the values they showed: the start's
			for name in FIELDS:
				Glyphs.defaults[KEY + name + "End"] = self.pref(name)
		if key == "vary" or key in FIELDS:
			self.showEnds()
		if key != "extremes":
			self.showPreview()
		self.update()  # refresh the result shown in the Edit view

	# ----- callbacks -----
	def fieldChanged_(self, sender):
		try:
			value = number(sender.get())
		except ValueError:
			self.showValue(sender.key, self.value(sender.key))
			return
		self.applyValue(sender.key, value)

	@objc.python_method
	def fieldStepped(self, sender, step):
		try:
			value = number(sender.get())
		except ValueError:
			value = float(self.value(sender.key))
		self.applyValue(sender.key, value + step)

	@objc.python_method
	def applyValue(self, key, value):
		base = key[:-3] if key.endswith("End") else key  # the end fields share their row's limits
		if base == "angle":
			value = (value + 180) % 360 - 180  # 190° is the same nib as -170°
		smallest, largest = FIELDS[base][2:4]
		if smallest is not None:
			value = max(value, smallest)
		if largest is not None:
			value = min(value, largest)
		self.showValue(key, value)
		self.store(key, value)

	def toleranceChanged_(self, sender):
		Glyphs.defaults[KEY + "toleranceStep"] = int(round(sender.get()))
		self.update()

	def settingsToggled_(self, sender):
		is_open = not bool(self.pref("settingsOpen"))
		Glyphs.defaults[KEY + "settingsOpen"] = is_open
		self.showSettings(is_open)

	@objc.python_method
	def showSettings(self, is_open):
		"""Open or close the Settings section and resize the sheet in one step, top edge fixed."""
		ui = self.paletteView
		ui.settingsTriangle.getNSButton().setState_(1 if is_open else 0)
		ui.settings.height.setConstant_(SETTINGS_HEIGHT if is_open else 0)
		ui.settings.show(is_open)
		window = self.dialog.window()
		if window is None:
			return  # not on screen yet: the sheet opens at the right size
		window.layoutIfNeeded()  # a sheet that follows its content's constraints resizes here by itself
		change = self.dialog.fittingSize().height - self.dialog.frame().size.height
		if abs(change) > 0.5:
			frame = window.frame()
			frame.origin.y -= change
			frame.size.height += change
			window.setFrame_display_(frame, True)

	def shapeChanged_(self, sender):
		self.store("shape", int(sender.get()))

	def checkChanged_(self, sender):
		self.store(sender.key, bool(sender.get()))

	# ----- the filter -----
	@objc.python_method
	def filter(self, layer, inEditView, customParameters):
		if customParameters:  # on export, from a Filter custom parameter
			cfg = settings_from_parameters(dict(customParameters))
		else:
			cfg = Settings(float(self.pref("angle")), float(self.pref("roundness")), float(self.pref("width")),
				bool(self.pref("extremes")), TOLERANCES[self.toleranceStep()], SHAPES[self.shapeIndex()], self.endNib())
		stroke_layer(layer, cfg, font_grid(layer))

	@objc.python_method
	def generateCustomParameter(self):
		text = "%s; shape:%d; angle:%s; roundness:%s; width:%s; extremes:%d; tolerance:%s;" % (
			self.__class__.__name__, self.shapeIndex(),
			self.fmt(self.pref("angle")), self.fmt(self.pref("roundness")), self.fmt(self.pref("width")),
			bool(self.pref("extremes")), self.fmt(TOLERANCES[self.toleranceStep()]),
		)
		end = self.endNib()
		if end:
			text += " angleEnd:%s; roundnessEnd:%s; widthEnd:%s;" % tuple(self.fmt(v) for v in end)
		return text

	@objc.python_method
	def __file__(self):
		"""Please leave this method unchanged"""
		return __file__
