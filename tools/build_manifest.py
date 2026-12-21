#!/usr/bin/env python3
"""
Build docs/icons.json from docs/meta.yaml and the SVGs in svg/, and check that the
two agree.

    python tools/build_manifest.py                 # check, then write docs/icons.json
    python tools/build_manifest.py --check         # check, and fail if icons.json is stale
    python tools/build_manifest.py --strict        # warnings fail too

meta.yaml stays the one place people edit. icons.json is generated from it, so
scripts, other sites and slide tools can look icons up without scraping the gallery
or the GitHub tree: one record per icon, with its URL, canvas (viewBox) and the
instrument's name, category, aliases, manufacturer and models.

Problems that stop the build (exit status 1):
  * meta.yaml is unreadable, or a record lacks name / category / icons, or uses a
    category that is not on the list below
  * a record names an icon with no file in svg/, or two records claim the same icon
  * an SVG in svg/ is not described by any record
  * an SVG cannot be parsed, has no viewBox, or is not on the standard canvas
    (112 x 98, set by DEFAULT_CANVAS in gen_bound_box.py; override with --canvas)

Problems that are only reported (warnings):
  * file names that break the naming convention (README "Naming")
  * meta.yaml records not sorted by their first icon, as its header promises
  * icons whose viewBox does not start at 0 0
  * scripts, event handlers or external references inside an SVG
  * the same instrument name used by two records

Needs Python 3.8+ and PyYAML. The output has no timestamps, so unchanged inputs give
an unchanged file (which keeps CI commits quiet).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: pip install pyyaml")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from gen_bound_box import DEFAULT_CANVAS  # noqa: E402  the one place the standard canvas is defined

# Keep in step with the header of docs/meta.yaml.
CATEGORIES = [
    "Source", "Classifier", "Size distribution", "Number concentration", "Mass concentration",
    "Charge", "Absorption / black carbon", "Integrating nephelometer / scattering", "Composition",
    "Gas analyzer", "Ice nucleation", "Sampler", "Conditioner", "Diluter", "Flow",
]
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*(?:--[a-z0-9]+(?:-[a-z0-9]+)*)?$")
SCHEMA_VERSION = 1


def natural_key(text):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", text.lower())]


def load_project_info(cff_path: Path, ref: str):
    """Title, DOI, license, repository and version from CITATION.cff (all optional)."""
    info = {"name": "Aerosol icon project", "version": None, "doi": None, "license": None,
            "repository": None, "website": None}
    if cff_path.exists():
        data = yaml.safe_load(cff_path.read_text(encoding="utf-8")) or {}
        info["name"] = data.get("title", info["name"])
        info["version"] = str(data["version"]) if data.get("version") is not None else None
        info["doi"] = data.get("doi")
        info["license"] = data.get("license")
        info["repository"] = data.get("repository-code")
        info["website"] = data.get("url")
    if info["version"] is None:  # fall back to the latest tag, if this is a git checkout with tags
        try:
            tag = subprocess.run(["git", "describe", "--tags", "--abbrev=0"], cwd=ROOT, capture_output=True,
                                 text=True, timeout=10)
            if tag.returncode == 0 and tag.stdout.strip():
                info["version"] = tag.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return info


def parse_svg(path: Path):
    """(viewBox string, width, height, [problems]) for one SVG."""
    problems = []
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as err:
        raise ValueError(f"not valid XML ({err})")
    if root.tag.rsplit("}", 1)[-1] != "svg":
        raise ValueError("root element is not <svg>")
    vb = root.get("viewBox")
    if not vb:
        raise ValueError("no viewBox")
    try:
        x, y, w, h = (float(v) for v in re.split(r"[\s,]+", vb.strip()))
    except ValueError:
        raise ValueError(f"unreadable viewBox '{vb}'")
    if w <= 0 or h <= 0:
        raise ValueError(f"empty viewBox '{vb}'")
    if (x, y) != (0.0, 0.0):
        problems.append(f"viewBox starts at {x:g} {y:g}, not 0 0")
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""
        if tag in ("script", "foreignObject"):
            problems.append(f"contains <{tag}>")
        for key, val in el.attrib.items():
            k = key.rsplit("}", 1)[-1]
            if k.lower().startswith("on"):
                problems.append(f"has event handler '{k}'")
            if k == "href" and not val.startswith("#"):
                problems.append(f"links to '{val[:40]}'")
    return f"{fmt(x)} {fmt(y)} {fmt(w)} {fmt(h)}", w, h, problems


def fmt(v):
    return str(int(v)) if float(v).is_integer() else repr(float(v))


def build(svg_dir: Path, meta_path: Path, cff_path: Path, ref: str, canvas=DEFAULT_CANVAS):
    errors, warnings = [], []

    # ---- meta.yaml ----
    try:
        records = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as err:
        return None, [f"{meta_path.name}: cannot be read ({err})"], []
    if not isinstance(records, list):
        return None, [f"{meta_path.name}: expected a list of records"], []

    owner = {}                      # icon id -> record index
    names = Counter()
    for i, rec in enumerate(records):
        where = f"{meta_path.name} record {i + 1}"
        if not isinstance(rec, dict):
            errors.append(f"{where}: not a mapping")
            continue
        where = f"{meta_path.name}: '{rec.get('name', f'record {i + 1}')}'"
        for field in ("name", "category", "icons"):
            if not rec.get(field):
                errors.append(f"{where}: missing '{field}'")
        if rec.get("category") and rec["category"] not in CATEGORIES:
            errors.append(f"{where}: unknown category '{rec['category']}' (see header of meta.yaml)")
        icons = rec.get("icons")
        if icons is not None and (not isinstance(icons, list) or not all(isinstance(v, str) for v in icons)):
            errors.append(f"{where}: 'icons' must be a list of file names without '.svg'")
            continue
        for icon in icons or []:
            if icon.endswith(".svg"):
                errors.append(f"{where}: '{icon}' should be written without '.svg'")
            if icon in owner:
                errors.append(f"{where}: icon '{icon}' is already used by record {owner[icon] + 1}")
            owner[icon] = i
            if not NAME_RE.match(icon):
                warnings.append(f"{icon}: file name does not follow the naming convention "
                                "(lowercase, hyphens, '--' before a variant)")
        if rec.get("name"):
            names[rec["name"]] += 1
    for name, n in names.items():
        if n > 1:
            warnings.append(f"{meta_path.name}: the name '{name}' is used by {n} records")
    firsts = [r["icons"][0] for r in records if isinstance(r, dict) and r.get("icons")]
    for a, b in zip(firsts, firsts[1:]):
        if a > b:
            warnings.append(f"{meta_path.name}: records are not sorted by first icon ('{a}' comes before '{b}')")
            break

    # ---- svg/ ----
    files = {p.stem: p for p in sorted(svg_dir.glob("*.svg"))}
    for icon in owner:
        if icon not in files:
            errors.append(f"{meta_path.name}: icon '{icon}' has no file {svg_dir.name}/{icon}.svg")
    for stem in files:
        if stem not in owner:
            errors.append(f"{svg_dir.name}/{stem}.svg is not described in {meta_path.name}")

    canvases, parsed = Counter(), {}
    for stem, path in files.items():
        try:
            vb, w, h, problems = parse_svg(path)
        except ValueError as err:
            errors.append(f"{svg_dir.name}/{path.name}: {err}")
            continue
        parsed[stem] = (vb, w, h)
        canvases[(w, h)] += 1
        for p in problems:
            warnings.append(f"{svg_dir.name}/{path.name}: {p}")
    odd = sorted((stem for stem, (_vb, w, h) in parsed.items() if (w, h) != tuple(canvas)), key=natural_key)
    if odd:
        errors.append(f"{len(odd)} icon(s) do not have the standard {canvas[0]:g} x {canvas[1]:g} canvas: "
                      + ", ".join(f"{s} ({parsed[s][1]:g} x {parsed[s][2]:g})" for s in odd[:8])
                      + (" ..." if len(odd) > 8 else "")
                      + ". Fix with: python tools/gen_bound_box.py svg svg")

    if errors:
        return None, errors, warnings

    # ---- manifest ----
    project = load_project_info(cff_path, ref)
    repo = None
    m = re.match(r"https?://github\.com/([^/]+)/([^/#?]+?)(?:\.git)?/?$", project["repository"] or "")
    if m:
        repo = (m.group(1), m.group(2))
    raw_base = f"https://raw.githubusercontent.com/{repo[0]}/{repo[1]}/{ref}/{svg_dir.name}/" if repo else None
    cdn_base = f"https://cdn.jsdelivr.net/gh/{repo[0]}/{repo[1]}@{ref}/{svg_dir.name}/" if repo else None

    entries = []
    for stem in sorted(files, key=natural_key):
        rec = records[owner[stem]]
        vb, w, h = parsed[stem]
        entry = {"id": stem, "file": f"{svg_dir.name}/{stem}.svg"}
        if raw_base:
            entry["url"] = raw_base + f"{stem}.svg"
        entry.update({"viewBox": vb, "width": w if not float(w).is_integer() else int(w),
                      "height": h if not float(h).is_integer() else int(h)})
        for key, value in rec.items():            # every record field except 'icons' passes through
            if key != "icons":
                entry[key] = value
        entry["variants"] = [i for i in rec["icons"] if i != stem]
        entries.append(entry)

    cats = Counter(r["category"] for r in records)
    common = tuple(canvas)
    manifest = {
        "schema": SCHEMA_VERSION,
        "project": project,
        "svg_base_url": raw_base,
        "svg_base_url_cdn": cdn_base,
        "canvas": {"width": int(common[0]) if float(common[0]).is_integer() else common[0],
                   "height": int(common[1]) if float(common[1]).is_integer() else common[1],
                   "uniform": True},
        "categories": [{"name": c, "count": cats[c]} for c in CATEGORIES if cats[c]],
        "count": len(entries),
        "icons": entries,
    }
    return manifest, errors, warnings


def render(manifest) -> str:
    return json.dumps(manifest, indent=1, ensure_ascii=False) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--svg", default=str(ROOT / "svg"), help="folder of SVGs (default: svg/)")
    ap.add_argument("--meta", default=str(ROOT / "docs" / "meta.yaml"))
    ap.add_argument("--cff", default=str(ROOT / "CITATION.cff"))
    ap.add_argument("--out", default=str(ROOT / "docs" / "icons.json"))
    ap.add_argument("--canvas", metavar="WxH", default=f"{DEFAULT_CANVAS[0]}x{DEFAULT_CANVAS[1]}",
                    help="required canvas of every SVG (default %(default)s)")
    ap.add_argument("--ref", default="main", help="branch or tag used in the URLs (default: main)")
    ap.add_argument("--check", action="store_true", help="don't write; fail if --out is out of date")
    ap.add_argument("--strict", action="store_true", help="treat warnings as errors")
    args = ap.parse_args(argv)

    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*[xX]\s*(\d+(?:\.\d+)?)\s*", args.canvas)
    if not m:
        ap.error("--canvas must look like 112x98")
    manifest, errors, warnings = build(Path(args.svg), Path(args.meta), Path(args.cff), args.ref,
                                       (float(m.group(1)), float(m.group(2))))
    on_ci = os.environ.get("GITHUB_ACTIONS") == "true"

    def show(kind, msgs):
        for msg in msgs:
            print(f"::{kind}::{msg}" if on_ci else f"{kind.upper()}: {msg}", file=sys.stderr)

    show("warning", warnings)
    show("error", errors)
    if errors or (warnings and args.strict):
        print(f"[manifest] {len(errors)} error(s), {len(warnings)} warning(s); nothing written.", file=sys.stderr)
        return 1

    text = render(manifest)
    out = Path(args.out)
    current = out.read_text(encoding="utf-8") if out.exists() else None
    if args.check:
        if current != text:
            print(f"[manifest] {out} is out of date; run python tools/build_manifest.py", file=sys.stderr)
            return 1
        print(f"[manifest] {out} is up to date ({manifest['count']} icons)")
        return 0
    if current != text:
        out.write_text(text, encoding="utf-8", newline="\n")
    print(f"[manifest] {out}: {manifest['count']} icons, {len(warnings)} warning(s)"
          + ("" if current != text else " (unchanged)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
