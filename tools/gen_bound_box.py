#!/usr/bin/env python3
"""
Standardize icon SVGs: one canvas, one stroke weight, flat tidy markup.

Reads every ``*.svg`` in a folder (by default the raw export from
``export_icons_from_pptx.py``) and writes a standardized copy of each:

  * the artwork is scaled so the heaviest visible outline is ``--stroke``
    (default 1.5) and that scale is BAKED INTO THE COORDINATES; there is no
    wrapper ``<g transform="scale(...)">`` any more, so a PowerPoint import
    (or any other editor) sees real sizes and un-grouping cannot shift anything;
  * the real ink bounds (geometry plus half the stroke) are measured, so
    centering does not depend on whatever frame the exporter happened to add;
  * every icon gets the same fixed canvas (``DEFAULT_CANVAS``, 112 x 98),
    ``viewBox="0 0 W H"`` with a zero origin, matching ``width`` / ``height``,
    and its artwork centered in it. An icon that does not fit stops the run
    instead of being squeezed or clipped;
  * an invisible ``<rect id="bounding-box">`` fills the canvas, so the frame
    survives an import into PowerPoint / Illustrator / Inkscape;
  * markup is flat and deterministic: ``rgb()`` colors become ``#RRGGBB``,
    exporter classes and unused ids are dropped, empty groups are collapsed,
    a fill path and its outline path with the same outline are merged into
    one shape, and numbers are rounded to ``--precision`` decimals.

Running it on its own output changes nothing (the script is idempotent).

Only similarity transforms (scale / translate) are understood. Anything that
cannot be handled without risking a visual change (rotation, skew, text,
images, ``<use>``, gradients, CSS) stops the run with a clear message for that
file instead of being silently mangled.

Usage:
    python tools/gen_bound_box.py                    # raw/ -> svg/, 112 x 98 canvas
    python tools/gen_bound_box.py svg svg            # tidy new icons dropped into svg/ (in place)
    python tools/gen_bound_box.py raw svg --canvas 128x128   # another fixed canvas
    python tools/gen_bound_box.py raw svg --auto-canvas      # size it to the largest icon
    python tools/gen_bound_box.py raw svg --auto-canvas --square --padding 2
    python tools/gen_bound_box.py raw svg --keep-pairs        # don't merge fill+outline

Standard library only.
"""
import argparse
import math
import re
import statistics
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)

# The one canvas every icon is placed on. build_manifest.py (and so CI) requires it too.
# Change it here if you ever resize the set, then re-run this script over svg/.
DEFAULT_CANVAS = (112, 98)

BOUNDING_BOX_ID = "bounding-box"
ICON_GROUP_ID = "icon"
LEGACY_SCALING_GROUP_ID = "svg_scaling_group"

# Palette from the README, used only to warn about off-palette colors.
PALETTE = {
    "#FFFFFF", "#F2F2F2", "#D9D9D9", "#BFBFBF", "#808080", "#404040", "#0B1220",
    "#2F6BFF", "#9FD5FD", "#F5B700", "#ED7D31", "#D9253A", "#02B256", "#6BD337",
}

# Presentation attributes this script understands and carries through.
INHERITED = ("fill", "stroke", "stroke-width", "stroke-linejoin", "stroke-linecap", "fill-rule")
DEFAULTS = {
    "fill": "#000000", "stroke": "none", "stroke-width": 1.0,
    "stroke-linejoin": "miter", "stroke-linecap": "butt", "fill-rule": "nonzero",
}
# Attributes that are harmless to drop.
IGNORED_ATTRS = {"id", "class", "version", "xmlns", "pointer-events", "width", "height",
                 "viewBox", "x", "y", "preserveAspectRatio"}


class UnsupportedSVG(ValueError):
    """Raised when a file uses a feature that cannot be standardized safely."""


# ======================================================================
# Small helpers
# ======================================================================

def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def fmt(value: float, digits: int) -> str:
    """Round and print compactly: 1.50 -> '1.5', -0.0001 -> '0'."""
    text = f"{value:.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
NUM_RE = re.compile(NUM)


def to_float(value, default=None):
    if value is None:
        return default
    m = NUM_RE.match(str(value).strip())
    return float(m.group(0)) if m else default


# ======================================================================
# Colors
# ======================================================================

RGB_RE = re.compile(r"^rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)$", re.I)


def normalize_color(value: str) -> str:
    """rgb(1,2,3) / #abc / #aabbcc -> #RRGGBB; 'none' and anything else unchanged."""
    v = value.strip()
    m = RGB_RE.match(v)
    if m:
        r, g, b = (max(0, min(255, int(x))) for x in m.groups())
        return f"#{r:02X}{g:02X}{b:02X}"
    if re.fullmatch(r"#[0-9a-fA-F]{6}", v):
        return v.upper()
    if re.fullmatch(r"#[0-9a-fA-F]{3}", v):
        return "#" + "".join(c * 2 for c in v[1:]).upper()
    return v.lower() if v.lower() in ("none", "currentcolor") else v


# ======================================================================
# Similarity transforms (uniform scale + translate), nothing fancier
# ======================================================================

@dataclass(frozen=True)
class Sim:
    k: float = 1.0
    tx: float = 0.0
    ty: float = 0.0

    def then(self, outer: "Sim") -> "Sim":
        """self applied first, then outer."""
        return Sim(self.k * outer.k, outer.k * self.tx + outer.tx, outer.k * self.ty + outer.ty)


def parse_transform(text: str) -> Sim:
    sim = Sim()
    items = list(re.finditer(r"(\w+)\s*\(([^)]*)\)", text))
    if not items:
        raise UnsupportedSVG(f"unreadable transform '{text}'")
    for m in items:
        name = m.group(1)
        args = [float(a) for a in NUM_RE.findall(m.group(2))]
        if name == "scale" and len(args) in (1, 2) and (len(args) == 1 or abs(args[0] - args[1]) < 1e-12):
            step = Sim(args[0])
        elif name == "translate" and len(args) in (1, 2):
            step = Sim(1.0, args[0], args[1] if len(args) == 2 else 0.0)
        elif (name == "matrix" and len(args) == 6 and abs(args[1]) < 1e-12 and abs(args[2]) < 1e-12
              and abs(args[0] - args[3]) < 1e-12):
            step = Sim(args[0], args[4], args[5])
        else:
            raise UnsupportedSVG(f"unsupported transform '{m.group(0)}' (only uniform scale/translate)")
        # a transform list is a matrix product: the rightmost item acts on the point first
        sim = Sim(sim.k * step.k, sim.k * step.tx + sim.tx, sim.k * step.ty + sim.ty)
    return sim


# ======================================================================
# Path parsing: everything becomes absolute M / L / C / Q / A / Z
# ======================================================================

PATH_TOKEN = re.compile(rf"([MmLlHhVvCcSsQqTtAaZz])|({NUM})")
ARITY = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}

Seg = Tuple  # ('M', x, y) | ('L', x, y) | ('C', x1, y1, x2, y2, x, y) | ('Q', ...) | ('A', rx, ry, rot, fa, fs, x, y) | ('Z',)


def parse_path(d: str) -> List[Seg]:
    tokens = [(m.group(1), m.group(2)) for m in PATH_TOKEN.finditer(d)]
    segs: List[Seg] = []
    i = 0
    cmd = None
    cx = cy = sx = sy = 0.0          # current point, subpath start
    last_c = None                    # last cubic/quadratic control point (for S / T)
    last_cmd = None
    while i < len(tokens):
        letter, number = tokens[i]
        if letter:
            cmd = letter
            i += 1
            if cmd in "Zz":
                segs.append(("Z",))
                cx, cy = sx, sy
                last_c, last_cmd = None, "Z"
                continue
        elif cmd is None or cmd in "Zz":
            raise UnsupportedSVG("malformed path data")
        up = cmd.upper()
        rel = cmd.islower()
        n = ARITY[up]
        args = []
        for _ in range(n):
            if i >= len(tokens) or tokens[i][1] is None:
                raise UnsupportedSVG("malformed path data")
            args.append(float(tokens[i][1]))
            i += 1
        if up == "M":
            x, y = args
            if rel:
                x, y = cx + x, cy + y
            segs.append(("M", x, y))
            cx, cy, sx, sy = x, y, x, y
            cmd = "l" if rel else "L"   # extra pairs after M are implicit lineto
            last_c, last_cmd = None, "M"
        elif up == "L":
            x, y = args
            if rel:
                x, y = cx + x, cy + y
            segs.append(("L", x, y))
            cx, cy = x, y
            last_c, last_cmd = None, "L"
        elif up == "H":
            x = args[0] + (cx if rel else 0.0)
            segs.append(("L", x, cy))
            cx = x
            last_c, last_cmd = None, "L"
        elif up == "V":
            y = args[0] + (cy if rel else 0.0)
            segs.append(("L", cx, y))
            cy = y
            last_c, last_cmd = None, "L"
        elif up == "C":
            a = list(args)
            if rel:
                a = [a[0] + cx, a[1] + cy, a[2] + cx, a[3] + cy, a[4] + cx, a[5] + cy]
            segs.append(("C", *a))
            last_c, last_cmd = (a[2], a[3]), "C"
            cx, cy = a[4], a[5]
        elif up == "S":
            a = list(args)
            if rel:
                a = [a[0] + cx, a[1] + cy, a[2] + cx, a[3] + cy]
            if last_cmd == "C" and last_c:
                x1, y1 = 2 * cx - last_c[0], 2 * cy - last_c[1]
            else:
                x1, y1 = cx, cy
            segs.append(("C", x1, y1, a[0], a[1], a[2], a[3]))
            last_c, last_cmd = (a[0], a[1]), "C"
            cx, cy = a[2], a[3]
        elif up == "Q":
            a = list(args)
            if rel:
                a = [a[0] + cx, a[1] + cy, a[2] + cx, a[3] + cy]
            segs.append(("Q", *a))
            last_c, last_cmd = (a[0], a[1]), "Q"
            cx, cy = a[2], a[3]
        elif up == "T":
            x, y = args
            if rel:
                x, y = cx + x, cy + y
            if last_cmd == "Q" and last_c:
                x1, y1 = 2 * cx - last_c[0], 2 * cy - last_c[1]
            else:
                x1, y1 = cx, cy
            segs.append(("Q", x1, y1, x, y))
            last_c, last_cmd = (x1, y1), "Q"
            cx, cy = x, y
        elif up == "A":
            rx, ry, rot, fa, fs, x, y = args
            if rel:
                x, y = cx + x, cy + y
            segs.append(("A", rx, ry, rot, fa, fs, x, y))
            cx, cy = x, y
            last_c, last_cmd = None, "A"
    return segs


def transform_segs(segs: List[Seg], k: float, tx: float, ty: float) -> List[Seg]:
    """Apply x' = k*x + tx, y' = k*y + ty. Radii scale; angle and flags don't."""
    out: List[Seg] = []
    for s in segs:
        op = s[0]
        if op == "Z":
            out.append(s)
        elif op == "A":
            _, rx, ry, rot, fa, fs, x, y = s
            out.append(("A", rx * k, ry * k, rot, fa, fs, k * x + tx, k * y + ty))
        else:
            pts = s[1:]
            out.append((op, *[(k * v + (tx if j % 2 == 0 else ty)) for j, v in enumerate(pts)]))
    return out


def format_path(segs: List[Seg], digits: int) -> str:
    parts = []
    for s in segs:
        op = s[0]
        if op == "Z":
            parts.append("Z")
        elif op == "A":
            _, rx, ry, rot, fa, fs, x, y = s
            parts.append(f"A {fmt(rx, digits)} {fmt(ry, digits)} {fmt(rot, 3)} {int(fa)} {int(fs)} "
                         f"{fmt(x, digits)} {fmt(y, digits)}")
        else:
            parts.append(op + " " + " ".join(fmt(v, digits) for v in s[1:]))
    return " ".join(parts)


# ======================================================================
# Exact bounds (cubic / quadratic extrema, arc extrema)
# ======================================================================

Box = Tuple[float, float, float, float]


def _grow(box: Optional[Box], x: float, y: float) -> Box:
    if box is None:
        return (x, y, x, y)
    return (min(box[0], x), min(box[1], y), max(box[2], x), max(box[3], y))


def _cubic_roots(p0, p1, p2, p3):
    # derivative: 3[(p1-p0)(1-t)^2 + 2(p2-p1)(1-t)t + (p3-p2)t^2] -> a t^2 + b t + c
    a = -p0 + 3 * p1 - 3 * p2 + p3
    b = 2 * (p0 - 2 * p1 + p2)
    c = p1 - p0
    if abs(a) < 1e-12:
        return [-c / b] if abs(b) > 1e-12 else []
    disc = b * b - 4 * a * c
    if disc < 0:
        return []
    r = math.sqrt(disc)
    return [(-b + r) / (2 * a), (-b - r) / (2 * a)]


def _arc_extreme_points(x1, y1, rx, ry, phi_deg, fa, fs, x2, y2):
    """Points where an SVG elliptical arc is extreme in x or y (endpoints excluded)."""
    rx, ry = abs(rx), abs(ry)
    if rx == 0 or ry == 0 or (x1 == x2 and y1 == y2):
        return []
    phi = math.radians(phi_deg)
    cp, sp = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    x1p, y1p = cp * dx + sp * dy, -sp * dx + cp * dy
    lam = x1p ** 2 / rx ** 2 + y1p ** 2 / ry ** 2
    if lam > 1:
        rx, ry = rx * math.sqrt(lam), ry * math.sqrt(lam)
    num = rx ** 2 * ry ** 2 - rx ** 2 * y1p ** 2 - ry ** 2 * x1p ** 2
    den = rx ** 2 * y1p ** 2 + ry ** 2 * x1p ** 2
    co = math.sqrt(max(0.0, num / den)) * (-1 if fa == fs else 1)
    cxp, cyp = co * rx * y1p / ry, -co * ry * x1p / rx
    cx = cp * cxp - sp * cyp + (x1 + x2) / 2
    cy = sp * cxp + cp * cyp + (y1 + y2) / 2
    th1 = math.atan2((y1p - cyp) / ry, (x1p - cxp) / rx)
    th2 = math.atan2((-y1p - cyp) / ry, (-x1p - cxp) / rx)
    dth = th2 - th1
    if not fs and dth > 0:
        dth -= 2 * math.pi
    elif fs and dth < 0:
        dth += 2 * math.pi
    pts = []
    for base in (math.atan2(-ry * sp, rx * cp), math.atan2(ry * cp, rx * sp)):
        for th in (base, base + math.pi):
            rel = (th - th1) % (2 * math.pi) if dth >= 0 else -((th1 - th) % (2 * math.pi))
            if (dth >= 0 and 0 <= rel <= dth) or (dth < 0 and dth <= rel <= 0):
                pts.append((cx + rx * math.cos(th) * cp - ry * math.sin(th) * sp,
                            cy + rx * math.cos(th) * sp + ry * math.sin(th) * cp))
    return pts


def segs_bounds(segs: List[Seg]) -> Optional[Box]:
    box = None
    cx = cy = sx = sy = 0.0
    for s in segs:
        op = s[0]
        if op == "M":
            cx, cy = sx, sy = s[1], s[2]
            box = _grow(box, cx, cy)
        elif op == "L":
            cx, cy = s[1], s[2]
            box = _grow(box, cx, cy)
        elif op == "C":
            _, x1, y1, x2, y2, x, y = s
            box = _grow(box, x, y)
            for axis, (p0, p1, p2, p3) in enumerate(((cx, x1, x2, x), (cy, y1, y2, y))):
                for t in _cubic_roots(p0, p1, p2, p3):
                    if 0 < t < 1:
                        u = 1 - t
                        xt = u ** 3 * cx + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t ** 3 * x
                        yt = u ** 3 * cy + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t ** 3 * y
                        box = _grow(box, xt, yt)
            cx, cy = x, y
        elif op == "Q":
            _, x1, y1, x, y = s
            box = _grow(box, x, y)
            for p0, p1, p2, axis in ((cx, x1, x, 0), (cy, y1, y, 1)):
                den = p0 - 2 * p1 + p2
                if abs(den) > 1e-12:
                    t = (p0 - p1) / den
                    if 0 < t < 1:
                        u = 1 - t
                        xt = u * u * cx + 2 * u * t * x1 + t * t * x
                        yt = u * u * cy + 2 * u * t * y1 + t * t * y
                        box = _grow(box, xt, yt)
            cx, cy = x, y
        elif op == "A":
            _, rx, ry, rot, fa, fs, x, y = s
            for px, py in _arc_extreme_points(cx, cy, rx, ry, rot, fa, fs, x, y):
                box = _grow(box, px, py)
            box = _grow(box, x, y)
            cx, cy = x, y
        elif op == "Z":
            cx, cy = sx, sy
    return box


# ======================================================================
# Reading an icon
# ======================================================================

@dataclass
class Shape:
    segs: List[Seg]
    fill: str
    stroke: str
    width: float          # stroke width in document units (0 if no visible stroke)
    join: str
    cap: str
    rule: str

    @property
    def stroked(self) -> bool:
        return self.stroke != "none" and self.width > 0

    @property
    def filled(self) -> bool:
        return self.fill != "none"


@dataclass
class Icon:
    name: str
    shapes: List[Shape] = field(default_factory=list)
    extras: List[ET.Element] = field(default_factory=list)   # <title>/<desc> kept as-is


def _rect_segs(e: ET.Element) -> List[Seg]:
    if e.get("rx") not in (None, "0") or e.get("ry") not in (None, "0"):
        raise UnsupportedSVG("rounded <rect> (use a <path>)")
    x, y = to_float(e.get("x"), 0.0), to_float(e.get("y"), 0.0)
    w, h = to_float(e.get("width"), 0.0), to_float(e.get("height"), 0.0)
    return [("M", x, y), ("L", x + w, y), ("L", x + w, y + h), ("L", x, y + h), ("Z",)]


def _poly_segs(e: ET.Element, close: bool) -> List[Seg]:
    nums = [float(v) for v in NUM_RE.findall(e.get("points", ""))]
    if len(nums) < 4 or len(nums) % 2:
        raise UnsupportedSVG("bad points list")
    pts = list(zip(nums[0::2], nums[1::2]))
    segs: List[Seg] = [("M", *pts[0])] + [("L", *p) for p in pts[1:]]
    return segs + [("Z",)] if close else segs


def _ellipse_segs(cx, cy, rx, ry) -> List[Seg]:
    return [("M", cx + rx, cy), ("A", rx, ry, 0, 0, 1, cx - rx, cy),
            ("A", rx, ry, 0, 0, 1, cx + rx, cy), ("Z",)]


def read_icon(path: Path) -> Icon:
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as err:
        raise UnsupportedSVG(f"not valid XML ({err})")
    if local(root.tag) != "svg":
        raise UnsupportedSVG("root element is not <svg>")
    icon = Icon(name=path.stem)

    def paint_of(e: ET.Element, parent: Dict) -> Dict:
        if e.get("style"):
            raise UnsupportedSVG("inline style= attributes are not supported")
        out = dict(parent)
        for key in INHERITED:
            if e.get(key) is not None:
                v = e.get(key).strip()
                out[key] = normalize_color(v) if key in ("fill", "stroke") else (
                    to_float(v) if key == "stroke-width" else v)
        for key, val in e.attrib.items():
            if "url(" in val or key.endswith("href"):
                raise UnsupportedSVG(f"references (gradients, clip paths, <use>) are not supported: {key}")
        return out

    def check_group_attrs(e: ET.Element):
        for key in e.attrib:
            if key not in INHERITED and key not in IGNORED_ATTRS and key != "transform":
                raise UnsupportedSVG(f"unsupported attribute '{key}' on <g> (opacity, filter, clip-path, ...)")

    def walk(e: ET.Element, paint: Dict, sim: Sim):
        for child in e:
            tag = local(child.tag)
            if not tag:
                continue
            if tag in ("title", "desc") and e is root:
                icon.extras.append(child)
                continue
            if tag in ("defs", "metadata") and len(child) == 0:
                continue
            if tag == "style" or tag == "script":
                raise UnsupportedSVG(f"<{tag}> elements are not supported")
            if child.get("id") == BOUNDING_BOX_ID:
                continue
            if tag == "g":
                check_group_attrs(child)
                inner = sim
                if child.get("transform"):
                    inner = parse_transform(child.get("transform")).then(sim)
                walk(child, paint_of(child, paint), inner)
                continue
            if child.get("transform"):
                raise UnsupportedSVG(f"transform on <{tag}> (wrap it in a <g> or flatten it first)")
            if tag == "path":
                segs = parse_path(child.get("d", ""))
            elif tag == "rect":
                segs = _rect_segs(child)
            elif tag == "polygon":
                segs = _poly_segs(child, True)
            elif tag == "polyline":
                segs = _poly_segs(child, False)
            elif tag == "line":
                segs = [("M", to_float(child.get("x1"), 0.0), to_float(child.get("y1"), 0.0)),
                        ("L", to_float(child.get("x2"), 0.0), to_float(child.get("y2"), 0.0))]
            elif tag == "circle":
                r = to_float(child.get("r"), 0.0)
                segs = _ellipse_segs(to_float(child.get("cx"), 0.0), to_float(child.get("cy"), 0.0), r, r)
            elif tag == "ellipse":
                segs = _ellipse_segs(to_float(child.get("cx"), 0.0), to_float(child.get("cy"), 0.0),
                                     to_float(child.get("rx"), 0.0), to_float(child.get("ry"), 0.0))
            else:
                raise UnsupportedSVG(f"unsupported element <{tag}>")
            p = paint_of(child, paint)
            for key in child.attrib:
                if key not in INHERITED and key not in IGNORED_ATTRS and key not in (
                        "d", "points", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry"):
                    raise UnsupportedSVG(f"unsupported attribute '{key}' on <{tag}>")
            segs = transform_segs(segs, sim.k, sim.tx, sim.ty)
            width = (p["stroke-width"] or 0.0) * sim.k
            icon.shapes.append(Shape(
                segs=segs, fill=p["fill"], stroke=p["stroke"],
                width=width if p["stroke"] != "none" else 0.0,
                join=p["stroke-linejoin"], cap=p["stroke-linecap"], rule=p["fill-rule"]))

    base = dict(DEFAULTS)
    walk(root, paint_of(root, base), Sim())
    if not icon.shapes:
        raise UnsupportedSVG("no drawable shapes found")
    return icon


# ======================================================================
# Measuring and writing
# ======================================================================

def ink_bounds(icon: Icon, k: float) -> Box:
    """Bounds of the artwork after scaling by k, including half of each visible stroke."""
    box = None
    for s in icon.shapes:
        b = segs_bounds(s.segs)
        if b is None:
            continue
        pad = (s.width * k / 2) if s.stroked else 0.0
        box = _grow(box, b[0] * k - pad, b[1] * k - pad)
        box = _grow(box, b[2] * k + pad, b[3] * k + pad)
    if box is None:
        raise UnsupportedSVG("could not measure the artwork")
    return box


def merge_pairs(shapes: List[Shape], digits: int) -> List[Shape]:
    """Fuse 'fill-only path' + 'outline-only path with identical outline' into one shape."""
    out: List[Shape] = []
    for s in shapes:
        prev = out[-1] if out else None
        if (prev is not None and prev.filled and not prev.stroked and s.stroked and not s.filled
                and format_path(prev.segs, digits) == format_path(s.segs, digits)):
            out[-1] = Shape(segs=prev.segs, fill=prev.fill, stroke=s.stroke, width=s.width,
                            join=s.join, cap=s.cap, rule=prev.rule)
        else:
            out.append(s)
    return out


def build_svg(icon: Icon, k: float, tx: float, ty: float, canvas: Tuple[float, float],
              digits: int, merge: bool) -> ET.Element:
    width, height = canvas
    shapes = [Shape(transform_segs(s.segs, k, tx, ty), s.fill, s.stroke, s.width * k, s.join, s.cap, s.rule)
              for s in icon.shapes]
    # round the geometry first so merging compares what will actually be written
    if merge:
        shapes = merge_pairs(shapes, digits)

    stroked = [s for s in shapes if s.stroked]
    filled = [s for s in shapes if s.filled]

    def majority(values, default):
        if not values:
            return default
        return max(sorted(set(values)), key=values.count)

    root_rule = majority([s.rule for s in filled], DEFAULTS["fill-rule"])
    root_join = majority([s.join for s in stroked], DEFAULTS["stroke-linejoin"])
    root_cap = majority([s.cap for s in stroked], DEFAULTS["stroke-linecap"])

    svg = ET.Element(f"{{{SVG_NS}}}svg", {
        "version": "1.1",
        "viewBox": f"0 0 {fmt(width, 3)} {fmt(height, 3)}",
        "width": fmt(width, 3),
        "height": fmt(height, 3),
    })
    if root_rule != DEFAULTS["fill-rule"]:
        svg.set("fill-rule", root_rule)
    if root_join != DEFAULTS["stroke-linejoin"]:
        svg.set("stroke-linejoin", root_join)
    if root_cap != DEFAULTS["stroke-linecap"]:
        svg.set("stroke-linecap", root_cap)

    for extra in icon.extras:
        svg.append(extra)
    ET.SubElement(svg, f"{{{SVG_NS}}}rect", {
        "id": BOUNDING_BOX_ID, "x": "0", "y": "0",
        "width": fmt(width, 3), "height": fmt(height, 3),
        "fill": "none", "pointer-events": "all",
    })
    group = ET.SubElement(svg, f"{{{SVG_NS}}}g", {"id": ICON_GROUP_ID})
    for s in shapes:
        attrs = {"fill": s.fill}
        if s.stroked:
            attrs["stroke"] = s.stroke
            attrs["stroke-width"] = fmt(s.width, 3)
            if s.join != root_join:
                attrs["stroke-linejoin"] = s.join
            if s.cap != root_cap:
                attrs["stroke-linecap"] = s.cap
        else:
            attrs["stroke"] = "none"
        if s.filled and s.rule != root_rule:
            attrs["fill-rule"] = s.rule
        attrs["d"] = format_path(s.segs, digits)
        ET.SubElement(group, f"{{{SVG_NS}}}path", attrs)
    return svg


def to_text(svg: ET.Element) -> str:
    ET.indent(svg, space="  ")
    return ET.tostring(svg, encoding="unicode") + "\n"


# ======================================================================
# Public API
# ======================================================================

def standardize_svgs(
    folder_path: str,
    target_path: str,
    target_stroke: float = 1.5,
    target_size: Optional[Tuple[float, float]] = DEFAULT_CANVAS,
    padding: float = 1.0,
    precision: int = 3,
    square: bool = False,
    round_canvas: bool = True,
    merge: bool = True,
    quiet: bool = False,
) -> Dict:
    """
    Standardize every SVG in ``folder_path`` into ``target_path``.

    ``target_size`` fixes the canvas (width, height) outright (default ``DEFAULT_CANVAS``);
    every icon must fit inside it. With ``target_size=None`` the canvas is the largest artwork plus ``2 * padding``
    (rounded up to whole units when ``round_canvas``; made square if ``square``).

    Returns a summary dict (canvas, per-file scale and shift, skipped files).
    """
    src, dst = Path(folder_path), Path(target_path)
    if not src.is_dir():
        raise SystemExit(f"Directory '{folder_path}' does not exist.")
    files = sorted(src.glob("*.svg"), key=lambda p: p.name.lower())
    if not files:
        raise SystemExit(f"No SVG files found in '{folder_path}'.")

    def log(msg):
        if not quiet:
            print(msg)

    icons: Dict[Path, Icon] = {}
    scales: Dict[Path, float] = {}
    boxes: Dict[Path, Box] = {}
    skipped: Dict[str, str] = {}

    for f in files:
        try:
            icon = read_icon(f)
            widths = [s.width for s in icon.shapes if s.stroked]
            if target_stroke and widths:
                k = target_stroke / max(widths)
            else:
                k = 1.0
                if target_stroke:
                    log(f"  {f.name}: no visible strokes, left unscaled")
            icons[f], scales[f], boxes[f] = icon, k, ink_bounds(icon, k)
        except UnsupportedSVG as err:
            skipped[f.name] = str(err)
            print(f"SKIPPED {f.name}: {err}", file=sys.stderr)

    if not icons:
        raise SystemExit("Nothing could be standardized.")

    # ---- canvas ----
    max_w = max(b[2] - b[0] for b in boxes.values())
    max_h = max(b[3] - b[1] for b in boxes.values())
    if target_size is not None:
        cw, ch = float(target_size[0]), float(target_size[1])
        if max_w > cw + 1e-9 or max_h > ch + 1e-9:
            raise SystemExit(f"Largest artwork is {max_w:.2f} x {max_h:.2f}, which does not fit "
                             f"a {cw:g} x {ch:g} canvas.")
    else:
        cw, ch = max_w + 2 * padding, max_h + 2 * padding
        if square:
            cw = ch = max(cw, ch)
        if round_canvas:
            cw, ch = math.ceil(cw - 1e-9), math.ceil(ch - 1e-9)

    # ---- write ----
    dst.mkdir(parents=True, exist_ok=True)
    shifts = {}
    for f, icon in icons.items():
        k, (x0, y0, x1, y1) = scales[f], boxes[f]
        # center the ink; snap the shift so repeated runs land on the same numbers
        tx = round((cw - (x1 - x0)) / 2 - x0, precision)
        ty = round((ch - (y1 - y0)) / 2 - y0, precision)
        # an icon that is already centered to within rounding noise stays put, so a second
        # run over the output rewrites identical files
        tx = 0.0 if abs(tx) < 5 * 10 ** -precision else tx
        ty = 0.0 if abs(ty) < 5 * 10 ** -precision else ty
        svg = build_svg(icon, k, tx, ty, (cw, ch), precision, merge)
        (dst / f.name).write_text(to_text(svg), encoding="utf-8", newline="\n")
        shifts[f.name] = (tx, ty)

    # ---- report ----
    ks = list(scales.values())
    med = statistics.median(ks)
    odd = {f.name: scales[f] / med for f in scales if abs(scales[f] / med - 1) > 0.005}
    log(f"Standardized {len(icons)} of {len(files)} SVG(s) into {dst}")
    log(f"  canvas {cw:g} x {ch:g} (largest artwork {max_w:.2f} x {max_h:.2f}, padding {padding:g})")
    log(f"  scale  median {med:.6g}" + (f"  min {min(ks):.6g}  max {max(ks):.6g}" if len(set(ks)) > 1 else ""))
    if odd:
        log("  WARNING: these icons were scaled differently from the rest. Their outline weight in the")
        log("  source differs, so they will look larger or smaller than their neighbours:")
        for name, ratio in sorted(odd.items()):
            log(f"    {name}: x{ratio:.3f} relative to the median")
    colors = set()
    for icon in icons.values():
        for s in icon.shapes:
            colors.update(c for c in (s.fill, s.stroke) if c not in ("none", "currentcolor"))
    off = sorted(colors - PALETTE)
    if off:
        log(f"  off-palette colors in use: {', '.join(off)}")
    return {"canvas": (cw, ch), "scales": {f.name: v for f, v in scales.items()},
            "shifts": shifts, "skipped": skipped, "off_palette": off}


# ======================================================================
# Command line
# ======================================================================

def main(argv=None):
    here = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src", nargs="?", default=str(here / "raw"), help="folder of source SVGs (default: raw/)")
    ap.add_argument("dst", nargs="?", default=str(here / "svg"), help="output folder (default: svg/)")
    ap.add_argument("--stroke", type=float, default=1.5, help="heaviest outline after scaling (default 1.5; 0 = don't scale)")
    ap.add_argument("--padding", type=float, default=1.0, help="with --auto-canvas: space around the largest icon (default 1)")
    ap.add_argument("--canvas", metavar="WxH", default=f"{DEFAULT_CANVAS[0]}x{DEFAULT_CANVAS[1]}",
                    help="fixed canvas size (default %(default)s)")
    ap.add_argument("--auto-canvas", action="store_true",
                    help="ignore --canvas and size the canvas to the largest icon plus --padding")
    ap.add_argument("--square", action="store_true", help="with --auto-canvas: make the canvas square")
    ap.add_argument("--no-round", action="store_true", help="with --auto-canvas: don't round up to whole units")
    ap.add_argument("--precision", type=int, default=3, help="decimals kept in coordinates (default 3)")
    ap.add_argument("--keep-pairs", action="store_true", help="keep each fill and its outline as two paths")
    args = ap.parse_args(argv)

    size = None
    if args.canvas and not args.auto_canvas:
        m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*[xX*,]\s*(\d+(?:\.\d+)?)\s*", args.canvas)
        if not m:
            ap.error("--canvas must look like 128x128")
        size = (float(m.group(1)), float(m.group(2)))

    result = standardize_svgs(args.src, args.dst, target_stroke=args.stroke, target_size=size,
                              padding=args.padding, precision=args.precision, square=args.square,
                              round_canvas=not args.no_round, merge=not args.keep_pairs)
    if result["skipped"]:
        sys.exit(f"{len(result['skipped'])} file(s) could not be standardized (see messages above).")


if __name__ == "__main__":
    main()
