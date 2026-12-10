# Calligraphic Brush

A filter plugin for [Glyphs](https://glyphsapp.com) that strokes paths with a calligraphic nib, like the calligraphic brush in Adobe Illustrator. Draw a skeleton (a centre line) and the filter turns it into a filled outline, as if a broad pen or a cut reed pen (qalam) held at a fixed angle had traced it.

![Calligraphic Brush dialog](images/Screenshot.png)

![A skeleton stroked with an oval and a rectangular nib](images/shapes.png)

## Useful For

The plugin is useful for any script that is traditionally written with a broad-edged pen or a cut reed:

- **Arabic:** Naskh, Thuluth, Muhaqqaq, Ruqʿah and Diwani, written with the qalam.
- **Persian and Urdu:** Nastaʿliq and Shikasta.
- **Hebrew:** the square script and other broad-pen Hebrew hands.
- **Syriac, Armenian and Greek** broad-pen styles.
- **Latin:** Italic, Uncial, Foundational hand and Blackletter.

It also helps you:

- Sketch a whole alphabet quickly from skeleton strokes, then refine the outlines by hand.
- Try different pen angles and contrasts in seconds.
- Keep a skeleton master and generate the outlines on export.

![Angle 0° to 90° with a rectangular nib](images/angles.png)

![Ratio 10% to 100% with an oval nib](images/thickness.png)

## Features

- **Two nib shapes:** Oval gives round ends and soft joins. Rectangle gives square ends and sharp, chisel-like corners.
- **Nib angle, ratio and size:** the ratio is the nib's thickness as a percentage of its size.
- **Different end nib:** the angle, ratio and size can change evenly along each path, from its start node to its end.
- **Live preview** of the nib and a sample stroke at the top of the dialog.
- **Clean output:** overlaps are removed, extremes can be added, and every point is snapped to the font's grid.
- **Open and closed paths:** both are stroked, including counters, as in an *o*.
- **Custom parameter support,** so you can apply the brush on export.
- Settings are remembered between sessions.
- The number fields accept the arrow keys: ↑ and ↓ change the value by 1, or by 10 with Shift. The preview updates as you go.

## Installation

1. Download or clone this repository.
2. Double-click `CalligraphicBrush.glyphsFilter`. Glyphs will ask to install it.
3. Restart Glyphs.

The plugin needs the **vanilla** module. If it is missing, install it from *Window > Plugin Manager > Modules*.

## How to Use

1. Select the glyphs you want to stroke. Every path in the layer is stroked.
2. Choose *Filter > Calligraphic Brush*.
3. Set the options and click **Apply**.

## Why Another Nib Filter?

Glyphs has other ways to stroke a skeleton, such as pen points, [Offset Curve with Angle](https://github.com/mekkablue/OffsetCurveWithAngle) and [BroadNibber](https://github.com/mekkablue/BroadNibber). Calligraphic Brush is made for broad-pen and qalam work:

- **The nib never turns.** Its angle stays the same along the whole path, like a real pen.
- **Wide nibs stay clean.** It sweeps the nib instead of offsetting the curve, so the outline does not fold or break.
- **Oval or rectangular nib,** for round ends or the square ends and sharp joins of a cut reed.
- **Clean, editable output:** fitted Bézier curves, with every point on the font grid.

![The same ring with nib sizes from 40 to 320 units](images/widths.png)

## Settings

| Option | What it does |
| --- | --- |
| Shape | Oval or rectangular nib. |
| Angle | Nib angle in degrees. 0° is horizontal. |
| Ratio | Nib thickness as a percentage of its size. 100% is a circle or a square. |
| Size | Nib length in font units. |
| Different end nib | Lets you set the End values for Angle, Ratio and Size. The nib changes evenly from each path's start node to its end, following the path direction. When it is off, the End values match the Start values. |
| Tolerance | How far the curves may stray from the exact edge. Lower values are more exact but add nodes. The default is 3 units. |
| Add Extremes | Adds nodes at the extreme points of the curves. |

To remove the overlaps between separate strokes, run *Path > Remove Overlap* afterwards.

## Custom Parameter

To apply the brush on export, add a **Filter** (or **PreFilter**) custom parameter to an instance. The easiest way is to set up the dialog, then choose *Copy Custom Parameter* from the gear menu at the bottom of the dialog and paste it into the instance. For example:

```
CalligraphicBrush; shape:0; angle:30; roundness:20; width:100; extremes:1; tolerance:3;
```

| Key | Values |
| --- | --- |
| `shape` | `0` or `oval`, `1` or `rectangle` |
| `angle` | degrees |
| `roundness` (or `thickness`) | percent, 1–100 |
| `width` | the nib size, in font units |
| `angleEnd`, `roundnessEnd` (or `thicknessEnd`), `widthEnd` | the nib at the end of each path; leave them out for a nib that does not change |
| `extremes` | `1` on, `0` off |
| `tolerance` | font units |

## Credits

The nib sweep method is adapted from [VectorCraft](https://github.com/storytold/vectorcraft) (`crates/brush/src/calli.rs`), © 2026 ArtCraft Team and the VectorCraft contributors, MIT License. The full text is in `VectorCraft-LICENSE-MIT.txt`.

## License

Copyright 2026 Yazeed Omar ([@yazeedomar](https://github.com/yazeedomar)).

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE).
