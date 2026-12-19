#!/usr/bin/env python3
"""
Prove that two folders of SVGs draw the same pictures.

Use it after changing how the SVGs are produced (a new standardizer, a new
export method) to check that nothing moved, shrank or changed color.

Each file in OLD is rendered next to its namesake in NEW at the same number of
pixels per drawing unit. A different canvas or a shifted origin does not matter:
NEW is re-rendered through a window moved onto the old artwork (the move is
measured from the two renders), and the two pictures are then compared:

  * size of the ink, in drawing units (catches anything scaled or clipped)
  * share of ink pixels that differ visibly (catches moved or recolored parts)

It also reports the empty margin between each NEW icon's ink and its canvas
edge, so a clipped icon cannot slip through.

Usage:
    python tools/verify_svgs.py OLD_DIR NEW_DIR [--zoom 8] [--margin 0.5]

Needs numpy and Pillow, plus one SVG renderer: rsvg-convert (librsvg), resvg
or cairosvg. Exit status is 1 if any file fails.
"""
import argparse
import io
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image


def renderer():
    for tool in ("rsvg-convert", "resvg"):
        if shutil.which(tool):
            return tool
    try:
        import cairosvg  # noqa: F401
        return "cairosvg"
    except ImportError:
        sys.exit("No SVG renderer found. Install librsvg (rsvg-convert), resvg, or `pip install cairosvg`.")


def user_size(svg_path: Path):
    """Width and height in drawing units (viewBox), which both folders share."""
    head = svg_path.read_text(encoding="utf-8", errors="replace")[:2000]
    m = re.search(r'viewBox\s*=\s*"([^"]+)"', head)
    parts = [float(v) for v in re.split(r"[\s,]+", m.group(1).strip())]
    return parts[2], parts[3]


def render(tool, svg_path: Path, zoom: float, tmp: Path, window=None) -> np.ndarray:
    """
    RGBA array with `zoom` pixels per drawing unit. `window` = (x, y, w, h) renders that
    part of the drawing instead of the file's own viewBox.
    """
    w, h = user_size(svg_path)
    out = tmp / "r.png"
    if window is not None:
        x0, y0, w, h = window
        text = svg_path.read_text(encoding="utf-8")
        text = re.sub(r'viewBox\s*=\s*"[^"]*"', f'viewBox="{x0} {y0} {w} {h}"', text, count=1)
        svg_path = tmp / "window.svg"
        svg_path.write_text(text, encoding="utf-8")
    pw, ph = round(w * zoom), round(h * zoom)
    if tool == "rsvg-convert":
        # -w/-h fix the pixel size; the viewBox does the scaling, whatever width/height say
        cmd = ["rsvg-convert", "-w", str(pw), "-h", str(ph), "-o", str(out), str(svg_path)]
    elif tool == "resvg":
        cmd = ["resvg", "-w", str(pw), "-h", str(ph), str(svg_path), str(out)]
    else:
        import cairosvg
        cairosvg.svg2png(url=str(svg_path), write_to=str(out), output_width=pw, output_height=ph)
        cmd = None
    if cmd:
        subprocess.run(cmd, check=True, capture_output=True)
    return np.array(Image.open(out).convert("RGBA"))


def centroid(rgba: np.ndarray):
    """Alpha-weighted centre of the ink in pixels (accurate to a small fraction of a pixel)."""
    a = rgba[..., 3].astype(np.float64)
    ys, xs = np.mgrid[0:a.shape[0], 0:a.shape[1]]
    total = a.sum()
    return (a * xs).sum() / total, (a * ys).sum() / total


def ink_box(rgba: np.ndarray):
    ys, xs = np.nonzero(rgba[..., 3] > 8)
    if len(xs) == 0:
        return None
    return xs.min(), ys.min(), xs.max() + 1, ys.max() + 1


def over_white(rgba: np.ndarray) -> np.ndarray:
    a = rgba[..., 3:4].astype(np.float32) / 255
    return (rgba[..., :3] * a + 255 * (1 - a)).astype(np.float32)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("old")
    ap.add_argument("new")
    ap.add_argument("--zoom", type=float, default=8, help="pixels per drawing unit (default 8)")
    ap.add_argument("--max-size-diff", type=float, default=None,
                    help="allowed ink width/height change, units (default: 3 pixels, i.e. 3/zoom)")
    ap.add_argument("--max-diff-share", type=float, default=0.01, help="allowed share of ink pixels that differ")
    ap.add_argument("--margin", type=float, default=0.5, help="minimum empty margin around new ink, units")
    args = ap.parse_args()

    tool = renderer()
    if args.max_size_diff is None:
        args.max_size_diff = 3 / args.zoom   # edge pixels with faint anti-aliasing blur the measured size
    old_dir, new_dir = Path(args.old), Path(args.new)
    names = sorted(p.name for p in old_dir.glob("*.svg"))
    missing = [n for n in names if not (new_dir / n).exists()]
    extra = sorted(p.name for p in new_dir.glob("*.svg") if p.name not in names)
    rows, failed = [], []
    for n in missing:
        failed.append((n, "missing in NEW"))
    for n in extra:
        failed.append((n, "only in NEW"))

    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        for n in names:
            if n in missing:
                continue
            a, b = render(tool, old_dir / n, args.zoom, tmp), render(tool, new_dir / n, args.zoom, tmp)
            ba, bb = ink_box(a), ink_box(b)
            if ba is None or bb is None:
                failed.append((n, "blank render"))
                continue
            wa, ha = (ba[2] - ba[0]) / args.zoom, (ba[3] - ba[1]) / args.zoom
            wb, hb = (bb[2] - bb[0]) / args.zoom, (bb[3] - bb[1]) / args.zoom
            # move NEW's window so its artwork lands exactly where OLD's sits
            (ax, ay), (bx, by) = centroid(a), centroid(b)
            nx0, ny0 = (float(v) for v in re.split(r"[\s,]+", re.search(
                r'viewBox\s*=\s*"([^"]+)"', (new_dir / n).read_text(encoding="utf-8")).group(1).strip())[:2])
            ow, oh = user_size(old_dir / n)
            window = (nx0 + (bx - ax) / args.zoom, ny0 + (by - ay) / args.zoom, ow, oh)
            b2 = render(tool, new_dir / n, args.zoom, tmp, window=window)
            diff = np.abs(over_white(a) - over_white(b2)).max(axis=2)
            ink = max(1, int((a[..., 3] > 8).sum()))
            share = float((diff > 64).sum()) / ink
            cw, ch = user_size(new_dir / n)
            m = min(bb[0], bb[1], b.shape[1] - bb[2], b.shape[0] - bb[3]) / args.zoom
            rows.append((n, abs(wa - wb), abs(ha - hb), share, m, cw, ch))
            why = []
            if max(abs(wa - wb), abs(ha - hb)) > args.max_size_diff:
                why.append(f"ink size changed by {max(abs(wa - wb), abs(ha - hb)):.3f} units")
            if share > args.max_diff_share:
                why.append(f"{share:.2%} of ink differs")
            if m < args.margin:
                why.append(f"only {m:.2f} units of margin (clipped?)")
            if why:
                failed.append((n, "; ".join(why)))

    if rows:
        worst = max(rows, key=lambda r: r[3])
        print(f"Compared {len(rows)} icons with {tool} at {args.zoom:g} px/unit")
        print(f"  largest ink size change : {max(max(r[1], r[2]) for r in rows):.4f} units")
        print(f"  worst pixel difference  : {worst[3]:.4%} of ink ({worst[0]})")
        print(f"  smallest canvas margin  : {min(r[4] for r in rows):.2f} units")
        print(f"  canvases                : {sorted({(r[5], r[6]) for r in rows})}")
    if failed:
        print(f"\n{len(failed)} problem(s):")
        for n, why in failed:
            print(f"  {n}: {why}")
        sys.exit(1)
    print("All icons match.")


if __name__ == "__main__":
    main()
