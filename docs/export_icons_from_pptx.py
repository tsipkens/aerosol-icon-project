#!/usr/bin/env python3
"""
Export every top-level icon group in a PowerPoint deck to its own SVG.

For each slide:
  * top-level GROUP shapes are treated as icons
  * non-group shapes that only contain text are treated as labels
  * each icon is named after its closest label (labels below an icon are
    preferred, since that is how the deck is laid out)

Each icon is rendered by building a temporary one-slide copy of the deck that
contains only that group, sizing the slide to the group's bounds (plus a little
padding), and converting it to SVG with LibreOffice. This keeps preset shapes
(rounded rectangles, arcs, arrows, ...) rendering exactly as LibreOffice
draws them.

Requirements:
    pip install python-pptx
    LibreOffice installed (the `soffice` command must be on your PATH)

Usage:
    python export_icons.py icons.pptx            # writes ./raw/*.svg
    python export_icons.py icons.pptx -o raw --padding 0.04
"""
import argparse
import copy
import math
import re
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from tqdm import tqdm

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.util import Inches
from lxml import etree

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
}


# --------------------------------------------------------------------------
# Finding icons and labels
# --------------------------------------------------------------------------
def is_label(shape):
    return (
        shape.shape_type != MSO_SHAPE_TYPE.GROUP
        and shape.has_text_frame
        and shape.text_frame.text.strip() != ""
    )


def clean_label(text):
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r'[\\/:*?"<>|]', "-", text)  # illegal in filenames
    return text.rstrip(". ")


def rect(shape):
    return (shape.left, shape.top, shape.left + shape.width, shape.top + shape.height)


def label_cost(icon, label):
    """Distance between two bounding boxes; labels below the icon get a small bonus."""
    il, it, ir, ib = rect(icon)
    ll, lt, lr, lb = rect(label)
    dx = max(ll - ir, il - lr, 0)
    dy = max(lt - ib, it - lb, 0)
    cost = math.hypot(dx, dy)
    if lt >= (it + ib) / 2:  # label sits in the lower half / below the icon
        cost *= 0.7
    return cost


def collect_icons(prs):
    """Return a list of dicts: slide index, group shape id, label text, x position."""
    found = []
    for s_idx, slide in enumerate(prs.slides):
        groups = [s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.GROUP]
        labels = [s for s in slide.shapes if is_label(s)]
        if not labels:
            print(f"  slide {s_idx + 1}: no labels found, skipping", file=sys.stderr)
            continue
        for g in groups:
            best = min(labels, key=lambda lab: label_cost(g, lab))
            found.append(
                {
                    "slide": s_idx,
                    "shape_id": g.shape_id,
                    "label": clean_label(best.text_frame.text),
                    "x": g.left,
                }
            )
    return found


def assign_filenames(icons):
    """Unique filenames. Repeated labels get _1, _2, ... in slide / left-to-right order."""
    by_label = defaultdict(list)
    for ic in icons:
        by_label[ic["label"]].append(ic)
    for label, items in by_label.items():
        items.sort(key=lambda i: (i["slide"], i["x"]))
        for n, ic in enumerate(items, 1):
            ic["name"] = f"{label}-{n}" if len(items) > 1 else label


# --------------------------------------------------------------------------
# Building a one-group deck
# --------------------------------------------------------------------------
def make_single_group_pptx(src, icon, pad_emu, out_path):
    prs = Presentation(src)

    # keep only the icon's slide
    sld_id_lst = prs.slides._sldIdLst
    for i, sld_id in reversed(list(enumerate(list(sld_id_lst)))):
        if i != icon["slide"]:
            prs.part.drop_rel(sld_id.rId)
            sld_id_lst.remove(sld_id)
    slide = prs.slides[0]

    # keep only the target group
    target = None
    for shp in list(slide.shapes):
        if shp.shape_id == icon["shape_id"] and shp.shape_type == MSO_SHAPE_TYPE.GROUP:
            target = shp
        else:
            shp._element.getparent().remove(shp._element)

    # no master shapes, transparent background
    slide._element.set("showMasterSp", "0")
    cSld = slide._element.find("p:cSld", NS)
    old_bg = cSld.find("p:bg", NS)
    if old_bg is not None:
        cSld.remove(old_bg)
    bg = etree.fromstring(
        '<p:bg xmlns:p="%s" xmlns:a="%s"><p:bgPr><a:noFill/><a:effectLst/></p:bgPr></p:bg>'
        % (NS["p"], NS["a"])
    )
    cSld.insert(0, bg)

    # crop the slide to the group
    w, h = target.width, target.height
    target.left, target.top = pad_emu, pad_emu
    # python-pptx refuses slides under 1", so write sldSz directly
    sld_sz = prs._element.find("p:sldSz", NS)
    sld_sz.set("cx", str(int(w + 2 * pad_emu)))
    sld_sz.set("cy", str(int(h + 2 * pad_emu)))
    sld_sz.attrib.pop("type", None)
    prs.save(out_path)


# --------------------------------------------------------------------------
# LibreOffice
# --------------------------------------------------------------------------
def find_soffice():
    for name in ("soffice", "libreoffice"):
        path = shutil.which(name)
        if path:
            return path
    for path in (
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ):
        if Path(path).exists():
            return path
    sys.exit("Could not find LibreOffice (soffice). Install it or add it to PATH.")


def convert_to_svg(soffice, pptx_files, outdir, batch=15):
    """Convert files to SVG with as few soffice launches as practical."""
    with tempfile.TemporaryDirectory() as profile:
        print('Converting to SVG ...')
        for ii in tqdm(range(0, len(pptx_files), batch)):
            chunk = [str(f) for f in pptx_files[ii : ii + batch]]
            subprocess.run(
                [
                    soffice,
                    f"-env:UserInstallation={Path(profile).resolve().as_uri()}",
                    "--headless",
                    "--convert-to",
                    "svg",
                    "--outdir",
                    str(outdir),
                    *chunk,
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )


# --------------------------------------------------------------------------
# Cleaning up LibreOffice's SVG
# --------------------------------------------------------------------------
SVG = "http://www.w3.org/2000/svg"
XLINK = "http://www.w3.org/1999/xlink"
# Presentation attributes LibreOffice puts on the root that the drawing inherits
INHERITED_ROOT_ATTRS = ("fill-rule", "stroke-width", "stroke-linejoin", "stroke-linecap")
# Reusable definitions worth carrying over if the drawing uses them
DEF_TAGS = {"clipPath", "linearGradient", "radialGradient", "pattern", "mask", "marker"}


# Off-palette colours that are close to a palette colour (see "Palette" in the
# README) are snapped to it on export, so stray near-misses in the deck don't
# reach the SVGs. Keys and values are (r, g, b).
PALETTE_SNAP = {
    (217, 217, 216): (217, 217, 217),  # -> standard gray  #D9D9D9
    (198, 198, 197): (191, 191, 191),  # -> mid tint       #BFBFBF
    (243, 243, 243): (242, 242, 242),  # -> off-white      #F2F2F2
    (250, 250, 250): (242, 242, 242),  # -> off-white      #F2F2F2
    (127, 127, 127): (128, 128, 128),  # -> slate          #808080
    (207, 49, 49):   (217, 37, 58),    # -> red            #D9253A
    (255, 0, 0):     (217, 37, 58),    # -> red            #D9253A
    (0, 176, 80):    (2, 178, 86),     # -> green          #02B256
    (0, 131, 230):   (47, 107, 255),   # -> blue           #2F6BFF
    (0, 112, 218):   (47, 107, 255),   # -> blue           #2F6BFF
    (102, 191, 226): (159, 213, 253),  # -> light blue     #9FD5FD
}


def snap_colors(svg_text):
    """Replace rgb(r,g,b) values listed in PALETTE_SNAP with their palette colour."""
    def repl(m):
        rgb = tuple(int(v) for v in m.groups())
        return "rgb({},{},{})".format(*PALETTE_SNAP.get(rgb, rgb))
    return re.sub(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", repl, svg_text)


def clean_svg(src, dest):
    """
    LibreOffice's SVG export is a slideshow player: ~450 KB of JavaScript,
    master-slide boilerplate, and the whole slide wrapped in visibility="hidden"
    (the script un-hides it). Extract just the drawing into a plain SVG.
    """
    root = etree.parse(str(src)).getroot()
    # (an empty "Page" also exists inside LibreOffice's DummySlide, so look
    # only within the real SlideGroup)
    slide_group = next(
        (e for e in root.iter(f"{{{SVG}}}g") if e.get("class") == "SlideGroup"), None
    )
    page = None
    if slide_group is not None:
        page = next(
            (e for e in slide_group.iter(f"{{{SVG}}}g") if e.get("class") == "Page"),
            None,
        )
    if page is None or len(page) == 0:
        shutil.copyfile(src, dest)  # unexpected layout: keep the original
        return

    new_root = etree.Element(
        f"{{{SVG}}}svg", nsmap={None: SVG, "xlink": XLINK}, version="1.1"
    )
    view_box = root.get("viewBox")
    new_root.set("viewBox", view_box)
    _, _, vw, vh = (float(v) for v in view_box.split())
    # LibreOffice's viewBox units are 1/100 mm
    new_root.set("width", f"{vw / 100:.3f}mm")
    new_root.set("height", f"{vh / 100:.3f}mm")
    for attr in INHERITED_ROOT_ATTRS:
        if root.get(attr) is not None:
            new_root.set(attr, root.get(attr))

    # carry over gradients / clip paths etc. (except the slide-level clip LO adds)
    defs = etree.SubElement(new_root, f"{{{SVG}}}defs")
    for el in root.iter():
        if (
            isinstance(el.tag, str)
            and etree.QName(el).localname in DEF_TAGS
            and not (el.get("id") or "").startswith("presentation_clip_path")
        ):
            defs.append(copy.deepcopy(el))
    if len(defs) == 0:
        new_root.remove(defs)

    body = etree.SubElement(new_root, f"{{{SVG}}}g", id="icon")
    for child in page:
        body.append(copy.deepcopy(child))

    # drop invisible bounding-box helper rectangles
    for el in list(body.iter(f"{{{SVG}}}rect")):
        if el.get("class") == "BoundingBox":
            el.getparent().remove(el)

    etree.ElementTree(new_root).write(
        str(dest), xml_declaration=True, encoding="UTF-8", pretty_print=True
    )
    dest = Path(dest)
    dest.write_text(snap_colors(dest.read_text(encoding="utf-8")), encoding="utf-8")


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pptx", help="input PowerPoint file")
    ap.add_argument("-o", "--out", default="raw2", help="output folder (default: raw2)")
    ap.add_argument("--padding", type=float, default=0.03, help="padding around each icon, inches (default 0.03)")
    args = ap.parse_args()

    soffice = find_soffice()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    pad = Inches(args.padding)

    prs = Presentation(args.pptx)
    icons = collect_icons(prs)
    assign_filenames(icons)
    del prs

    print(f"Found {len(icons)} icon groups")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        files = []
        for n, ic in enumerate(icons):
            # temp filename is index-based so odd characters never reach soffice
            f = tmp / f"icon_{n:03d}.pptx"
            make_single_group_pptx(args.pptx, ic, pad, f)
            files.append(f)

        convert_to_svg(soffice, files, tmp)

        for n, ic in enumerate(icons):
            svg = tmp / f"icon_{n:03d}.svg"
            dest = out_dir / f"{ic['name']}.svg"
            if not svg.exists():
                print(f"  FAILED: {ic['name']}", file=sys.stderr)
                continue
            clean_svg(svg, dest)
            print(f"  slide {ic['slide'] + 1}: {dest}")

    print(f"Done. SVGs are in {out_dir.resolve()}")


if __name__ == "__main__":
    main()
