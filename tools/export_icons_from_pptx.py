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

Speed
-----
The SVGs are byte-for-byte what the original, slower version of this script
wrote. The time went to two places, both of which are now cheap:

  * building the one-icon decks: the old code re-opened and re-saved the whole
    presentation (every slide) once per icon. Now each slide is parsed once and
    each icon deck is assembled straight from the package parts.
  * LibreOffice: icons are converted by several LibreOffice processes at once
    (``--jobs``, default: your CPU count, at most 4), each started once rather
    than once per 15 icons.

``--incremental`` goes further when you are iterating: an icon whose one-icon
deck is unchanged since the last run is not sent to LibreOffice again.

Requirements:
    pip install python-pptx lxml
    LibreOffice installed (the `soffice` command must be on your PATH)
    pip install tqdm      # optional, for a progress bar

Usage:
    python export_icons_from_pptx.py icons.pptx            # writes ./raw2/*.svg
    python export_icons_from_pptx.py icons.pptx -o raw --padding 0.04
    python export_icons_from_pptx.py icons.pptx -o raw --incremental
    python export_icons_from_pptx.py icons.pptx -o raw --incremental --force   # redo everything
    python export_icons_from_pptx.py icons.pptx -o raw --compare svg              # also prune stale svg/ files
    python export_icons_from_pptx.py icons.pptx -o raw --compare svg --no-prune   # only list them

Stale files: after exporting, SVGs in the output folder (and any --compare
folder) whose names are no longer icons in the deck -- deleted or renamed
icons -- are deleted and listed. Their entries are also removed from
docs/meta.yaml (when they have no file left in svg/), so build_manifest.py
does not fail on them. With --no-prune nothing is deleted; they are only listed.
"""
import argparse
import copy
import hashlib
import io
import json
import math
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.util import Inches
from lxml import etree

try:  # progress bar is a nicety, not a requirement
    from tqdm import tqdm
except ImportError:  # pragma: no cover
    tqdm = None

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
}
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
SLIDE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
# bumped whenever clean_svg / PALETTE_SNAP / deck building change what ends up in an SVG
CACHE_VERSION = "1"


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
# Building the one-group decks
# --------------------------------------------------------------------------
SHAPE_TAGS = {f"{{{NS['p']}}}{t}" for t in ("sp", "grpSp", "graphicFrame", "cxnSp", "pic")}
ZIP_DATE = (2000, 1, 1, 0, 0, 0)  # fixed, so identical decks are identical bytes
# Parts that change every time PowerPoint saves but never affect how a slide is drawn;
# they are left out of the --incremental cache key.
VOLATILE_PREFIXES = ("docProps/", "ppt/viewProps.xml", "ppt/presProps.xml", "ppt/notesSlides/",
                     "ppt/notesMasters/", "ppt/printerSettings/")


def _xml_bytes(root):
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


class DeckBuilder:
    """
    Builds a one-icon deck per icon without re-opening the presentation each time.

    Result is what python-pptx used to produce (one slide, only that group, a
    transparent background, a slide cropped to the group), but each slide is
    parsed once and every deck is assembled straight from the package parts.
    """

    def __init__(self, src, prs):
        self.prs = prs
        with zipfile.ZipFile(src) as z:
            self.raw = {n: z.read(n) for n in z.namelist()}

        pres_part = "ppt/presentation.xml"
        self.pres_part = pres_part
        rels = self._rels(pres_part)
        self.slide_rids = [s.rId for s in prs.slides._sldIdLst]
        self.slide_parts = [rels[rid][1] for rid in self.slide_rids]

        self.pres_xml = etree.fromstring(self.raw[pres_part])
        self.pres_rels = etree.fromstring(self.raw[self._rels_name(pres_part)])
        self.content_types = etree.fromstring(self.raw["[Content_Types].xml"])

        self.shells, self.groups = {}, {}
        for s_idx, slide in enumerate(prs.slides):
            shell = copy.deepcopy(slide._element)
            tree = shell.find(".//p:spTree", NS)
            for child in list(tree):
                if child.tag in SHAPE_TAGS:
                    tree.remove(child)
            self.shells[s_idx] = shell
            for shp in slide.shapes:
                if shp.shape_type == MSO_SHAPE_TYPE.GROUP:
                    self.groups.setdefault((s_idx, shp.shape_id), []).append(shp._element)
        self._part_sets = {}
        self._static_hashes = {}

    # -- package plumbing ---------------------------------------------------
    @staticmethod
    def _rels_name(part):
        d, f = posixpath.split(part)
        return posixpath.join(d, "_rels", f + ".rels")

    def _rels(self, part):
        """{rId: (type, target part name)} for the internal relationships of a part ('' = package)."""
        name = "_rels/.rels" if part == "" else self._rels_name(part)
        if name not in self.raw:
            return {}
        base = posixpath.dirname(part)
        out = {}
        for r in etree.fromstring(self.raw[name]):
            if r.get("TargetMode") == "External":
                continue
            target = r.get("Target")
            target = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(base, target))
            out[r.get("Id")] = (r.get("Type"), target)
        return out

    def _parts_for(self, s_idx):
        """Names of every part that stays reachable when only slide s_idx is left."""
        if s_idx in self._part_sets:
            return self._part_sets[s_idx]
        other_slides = {p for i, p in enumerate(self.slide_parts) if i != s_idx}
        keep = set()

        def visit(part):
            if part in keep or part not in self.raw:
                return
            keep.add(part)
            for _rid, (_typ, target) in self._rels(part).items():
                if part == self.pres_part and target in other_slides:
                    continue
                visit(target)

        for _rid, (_typ, target) in self._rels("").items():
            visit(target)
        files = set(keep) | {"[Content_Types].xml", "_rels/.rels"}
        files |= {self._rels_name(p) for p in keep if self._rels_name(p) in self.raw}
        self._part_sets[s_idx] = (keep, files)
        return keep, files

    def _static_hash(self, s_idx):
        """Hash of everything a slide inherits (layout, master, theme, media) that affects drawing."""
        if s_idx not in self._static_hashes:
            keep_parts, files = self._parts_for(s_idx)
            h = hashlib.sha256()
            for name in sorted(files):
                if name.startswith(VOLATILE_PREFIXES) or name in (
                        "[Content_Types].xml", "_rels/.rels", self.pres_part, self._rels_name(self.pres_part),
                        self.slide_parts[s_idx]):
                    continue
                h.update(name.encode() + b"\0" + self.raw[name] + b"\0")
            self._static_hashes[s_idx] = h.hexdigest()
        return self._static_hashes[s_idx]

    # -- one icon -------------------------------------------------------------
    def build(self, icon, pad_emu):
        """
        Return (deck bytes, key) for a one-slide deck that holds only this icon's group.

        The key identifies everything that decides how the icon is drawn, and ignores
        what PowerPoint rewrites on every save (document properties, view state).
        """
        s_idx = icon["slide"]
        keep_parts, files = self._parts_for(s_idx)

        # slide: only the target group, transparent background, no master shapes
        slide = copy.deepcopy(self.shells[s_idx])
        tree = slide.find(".//p:spTree", NS)
        matches = self.groups.get((s_idx, icon["shape_id"]))
        if not matches:
            raise RuntimeError(f"group {icon['shape_id']} not found on slide {s_idx + 1}")
        for el in matches:
            tree.append(copy.deepcopy(el))
        target = tree[-1]
        slide.set("showMasterSp", "0")
        cSld = slide.find("p:cSld", NS)
        old_bg = cSld.find("p:bg", NS)
        if old_bg is not None:
            cSld.remove(old_bg)
        cSld.insert(0, etree.fromstring(
            '<p:bg xmlns:p="%s" xmlns:a="%s"><p:bgPr><a:noFill/><a:effectLst/></p:bgPr></p:bg>'
            % (NS["p"], NS["a"])))

        # crop the slide to the group
        xfrm = target.find("p:grpSpPr/a:xfrm", NS)
        if xfrm is None or xfrm.find("a:off", NS) is None or xfrm.find("a:ext", NS) is None:
            raise RuntimeError(f"group {icon['shape_id']} on slide {s_idx + 1} has no position/size")
        w, h = int(xfrm.find("a:ext", NS).get("cx")), int(xfrm.find("a:ext", NS).get("cy"))
        off = xfrm.find("a:off", NS)
        off.set("x", str(int(pad_emu)))
        off.set("y", str(int(pad_emu)))

        pres = copy.deepcopy(self.pres_xml)
        sld_lst = pres.find("p:sldIdLst", NS)
        keep_rid = self.slide_rids[s_idx]
        for sld_id in list(sld_lst):
            if sld_id.get(f"{{http://schemas.openxmlformats.org/officeDocument/2006/relationships}}id") != keep_rid:
                sld_lst.remove(sld_id)
        sld_sz = pres.find("p:sldSz", NS)
        sld_sz.set("cx", str(int(w + 2 * pad_emu)))
        sld_sz.set("cy", str(int(h + 2 * pad_emu)))
        sld_sz.attrib.pop("type", None)

        pres_rels = copy.deepcopy(self.pres_rels)
        for r in list(pres_rels):
            if r.get("Type") == SLIDE_REL and r.get("Id") != keep_rid:
                pres_rels.remove(r)

        ctypes = copy.deepcopy(self.content_types)
        for el in list(ctypes):
            if el.tag == f"{{{CT_NS}}}Override" and el.get("PartName").lstrip("/") not in keep_parts:
                ctypes.remove(el)

        key = hashlib.sha256(
            _xml_bytes(slide) + etree.tostring(sld_sz) + etree.tostring(pres.find("p:defaultTextStyle", NS))
            + self.raw.get(self._rels_name(self.slide_parts[s_idx]), b"")
            + self._static_hash(s_idx).encode()
        ).hexdigest()

        replaced = {
            "[Content_Types].xml": _xml_bytes(ctypes),
            self.pres_part: _xml_bytes(pres),
            self._rels_name(self.pres_part): _xml_bytes(pres_rels),
            self.slide_parts[s_idx]: _xml_bytes(slide),
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            for name in ["[Content_Types].xml", "_rels/.rels"] + sorted(files - {"[Content_Types].xml", "_rels/.rels"}):
                info = zipfile.ZipInfo(name, ZIP_DATE)
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, replaced.get(name, self.raw.get(name)))
        return buf.getvalue(), key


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


def soffice_version(soffice):
    try:
        out = subprocess.run([soffice, "--version"], capture_output=True, text=True, timeout=120).stdout
        return out.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _run_soffice(soffice, profile, files, outdir):
    subprocess.run(
        [
            soffice,
            f"-env:UserInstallation={Path(profile).resolve().as_uri()}",
            "--headless",
            "--norestore",
            "--nolockcheck",
            "--convert-to",
            "svg",
            "--outdir",
            str(outdir),
            *[str(f) for f in files],
        ],
        check=False,  # a crash is handled below by retrying whatever is missing
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def default_jobs():
    return max(1, min(4, os.cpu_count() or 1))


def convert_to_svg(soffice, pptx_files, outdir, jobs=None, quiet=False):
    """
    Convert files to SVG with a few LibreOffice processes running side by side.

    Each process gets its own profile and one share of the files, so LibreOffice
    starts once per process instead of once per small batch. Anything that
    didn't come out (a crash, say) is retried on its own.
    """
    pptx_files = list(pptx_files)
    if not pptx_files:
        return
    jobs = max(1, min(jobs or default_jobs(), len(pptx_files)))
    expected = {f.with_suffix(".svg").name for f in pptx_files}
    bar = tqdm(total=len(pptx_files), desc="Converting to SVG", disable=quiet) if tqdm else None
    if bar is None and not quiet:
        print(f"Converting {len(pptx_files)} icons to SVG with {jobs} LibreOffice process(es) ...")

    with tempfile.TemporaryDirectory() as profiles:
        shares = [pptx_files[i::jobs] for i in range(jobs)]
        with ThreadPoolExecutor(jobs) as pool:
            futures = [
                pool.submit(_run_soffice, soffice, Path(profiles) / f"p{i}", share, outdir)
                for i, share in enumerate(shares)
            ]
            done_so_far = 0
            while not all(f.done() for f in futures):
                time.sleep(0.2)
                if bar is not None:
                    n = len(expected & {p.name for p in Path(outdir).glob("*.svg")})
                    bar.update(n - done_so_far)
                    done_so_far = n
            for f in futures:
                f.result()
            if bar is not None:
                bar.update(len(pptx_files) - done_so_far)
        if bar is not None:
            bar.close()

        missing = [f for f in pptx_files if not (Path(outdir) / f.with_suffix(".svg").name).exists()]
        if missing:
            print(f"  retrying {len(missing)} icon(s) that LibreOffice did not finish ...", file=sys.stderr)
            for ii in range(0, len(missing), 5):
                _run_soffice(soffice, Path(profiles) / "retry", missing[ii:ii + 5], outdir)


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
    ap.add_argument("-j", "--jobs", type=int, default=None,
                    help=f"LibreOffice processes to run at once (default: CPU count, at most 4 = {default_jobs()} here)")
    ap.add_argument("--incremental", action="store_true",
                    help="skip LibreOffice for icons whose one-icon deck has not changed since the last run "
                         "(raw conversions are kept in <out>/.cache)")
    ap.add_argument("--force", action="store_true",
                    help="with --incremental: ignore the cache and convert every icon again "
                         "(the cache is refreshed). Without --incremental everything is converted anyway")
    ap.add_argument("--prune", action=argparse.BooleanOptionalAction, default=True,
                    help="delete stale SVGs (names no longer in the deck) from the output folder and any --compare "
                         "folder (default). With --no-prune they are only listed")
    ap.add_argument("--compare", action="append", default=[], metavar="DIR",
                    help="also look for stale SVGs in DIR, e.g. the standardized svg/ folder (repeatable)")
    ap.add_argument("--meta", default=str(Path(__file__).resolve().parent.parent / "docs" / "meta.yaml"),
                    help="metadata file to update when pruning: icons no longer in the deck and without a file in "
                         "the svg/ folder next to its docs/ folder are removed (default: this repo's docs/meta.yaml; "
                         "pass --meta '' to leave it alone)")
    ap.add_argument("-q", "--quiet", action="store_true", help="don't print one line per icon")
    args = ap.parse_args()

    t0 = time.time()
    soffice = find_soffice()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    pad = Inches(args.padding)

    prs = Presentation(args.pptx)
    icons = collect_icons(prs)
    assign_filenames(icons)
    builder = DeckBuilder(args.pptx, prs)
    del prs

    print(f"Found {len(icons)} icon groups")
    cache_dir = out_dir / ".cache"
    lo_version = soffice_version(soffice) if args.incremental else ""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        to_convert, keys, hits = [], {}, 0
        for n, ic in enumerate(icons):
            # temp filename is index-based so odd characters never reach soffice
            f = tmp / f"icon_{n:03d}.pptx"
            deck, key = builder.build(ic, pad)
            if args.incremental:
                key = hashlib.sha256((key + lo_version + CACHE_VERSION).encode()).hexdigest()
                keys[n] = key
                cached = cache_dir / f"{key}.svg"
                if cached.exists() and not args.force:
                    shutil.copyfile(cached, tmp / f"icon_{n:03d}.svg")
                    hits += 1
                    continue
            f.write_bytes(deck)
            to_convert.append(f)
        if args.incremental:
            print(f"  {hits} unchanged icon(s) reused from cache, {len(to_convert)} to convert")

        convert_to_svg(soffice, to_convert, tmp, jobs=args.jobs, quiet=args.quiet)

        if args.incremental:
            cache_dir.mkdir(exist_ok=True)
            for n, key in keys.items():
                raw = tmp / f"icon_{n:03d}.svg"
                if raw.exists() and (args.force or not (cache_dir / f"{key}.svg").exists()):
                    shutil.copyfile(raw, cache_dir / f"{key}.svg")
            live = {f"{k}.svg" for k in keys.values()}
            for stale in cache_dir.glob("*.svg"):
                if stale.name not in live:
                    stale.unlink()

        for n, ic in enumerate(icons):
            svg = tmp / f"icon_{n:03d}.svg"
            dest = out_dir / f"{ic['name']}.svg"
            if not svg.exists():
                print(f"  FAILED: {ic['name']}", file=sys.stderr)
                continue
            clean_svg(svg, dest)
            if not args.quiet:
                print(f"  slide {ic['slide'] + 1}: {dest}")

    names = [ic["name"] for ic in icons]
    report_stale(names, [out_dir, *map(Path, args.compare)], prune=args.prune)
    if args.prune and args.meta and Path(args.meta).is_file():
        meta = Path(args.meta)
        prune_meta(meta, names, meta.resolve().parent.parent / "svg")
    print(f"Done in {time.time() - t0:.1f} s. SVGs are in {out_dir.resolve()}")


def report_stale(names, folders, prune=False):
    """List (or, with prune, delete) SVGs in `folders` whose names are not icons in the deck.

    Only top-level *.svg files are considered; subfolders such as .cache are left alone.
    Names are compared case-insensitively, as Windows file systems do. Returns the stale paths.
    """
    expected = {f"{n}.svg".lower() for n in names}
    stale = []
    for folder in folders:
        if not folder.is_dir():
            print(f"  (stale check: {folder} does not exist, skipped)")
            continue
        stale += sorted((p for p in folder.glob("*.svg") if p.name.lower() not in expected),
                        key=lambda p: p.name.lower())
    if not stale:
        print("No stale SVGs: every file name matches an icon in the deck.")
        return stale
    verb = "Deleting" if prune else "Found"
    print(f"{verb} {len(stale)} stale SVG(s) whose names are no longer in the deck:")
    for p in stale:
        print(f"  {p}")
        if prune:
            p.unlink()
    if not prune:
        print("  Re-run without --no-prune to delete them (and their docs/meta.yaml entries).")
    return stale


def prune_meta(meta_path, names, svg_dir):
    """Drop icons from meta.yaml that are no longer in the deck and have no file in svg_dir.

    Keeps build_manifest.py from failing on a record whose SVG was just pruned. Icons still in
    the deck are never touched, so a typo in meta.yaml is still caught by the manifest check.
    meta.yaml is edited as text so comments and formatting survive: the name is removed from its
    `icons: [...]` list, and a record whose list becomes empty is removed together with the comment
    lines directly above it. Returns the removed icon names.
    """
    expected = {n.lower() for n in names}
    keep = lambda n: n.lower() in expected or (svg_dir / f"{n}.svg").exists()
    lines = meta_path.read_text(encoding="utf-8").splitlines(keepends=True)
    icons_re = re.compile(r"^(\s+icons:\s*\[)([^\]]*)(\].*)$", re.S)
    removed, drop = [], set()
    for i, line in enumerate(lines):
        m = icons_re.match(line)
        if not m:
            continue
        items = [s.strip() for s in m.group(2).split(",") if s.strip()]
        kept = [s for s in items if keep(s.strip("'\""))]
        if kept == items:
            continue
        removed += [s.strip("'\"") for s in items if s not in kept]
        if kept:
            lines[i] = m.group(1) + ", ".join(kept) + m.group(3)
            continue
        # Empty list: drop the whole record, its leading comments, and one blank line after it.
        start = i
        while start > 0 and not lines[start].lstrip().startswith("- "):
            start -= 1
        while start > 0 and lines[start - 1].lstrip().startswith("#") and not lines[start - 1].startswith("# Metadata"):
            start -= 1
        end = i + 1
        while end < len(lines) and lines[end].strip() and not lines[end].lstrip().startswith(("- ", "#")):
            end += 1
        if end < len(lines) and not lines[end].strip():
            end += 1
        drop.update(range(start, end))
    if not removed:
        return removed
    text = "".join(l for k, l in enumerate(lines) if k not in drop)
    try:
        import yaml
        yaml.safe_load(text)
    except ImportError:
        pass
    except yaml.YAMLError as err:
        print(f"  NOT updating {meta_path}: the edited file would not parse ({err})", file=sys.stderr)
        return []
    meta_path.write_text(text, encoding="utf-8", newline="")
    print(f"Removed {len(removed)} pruned icon(s) from {meta_path}: {', '.join(removed)}")
    return removed


if __name__ == "__main__":
    main()
