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
  * meta.yaml is unreadable, or a record lacks icons, or uses a category that is not
    on the list below
  * a record names an icon with no file in svg/, or two records claim the same icon
  * an SVG in svg/ is not described by any record (tools/add_meta_placeholders.py
    fixes this by adding a record with only the file name)
  * an SVG cannot be parsed, has no viewBox, or is not on the standard canvas
    (112 x 98, set by DEFAULT_CANVAS in gen_bound_box.py; override with --canvas)

Problems that are only reported (warnings):
  * placeholder records: icons listed, but name and/or category still missing
  * file names that break the naming convention (README "Naming")
  * meta.yaml records not sorted by their first icon, as its header promises
  * icons whose viewBox does not start at 0 0
  * scripts, event handlers or external references inside an SVG
  * a record that lists more than one icon (each icon gets its own record)

Records may repeat the same metadata (e.g. dryer-1, dryer-2, dryer-3). Icons whose
records share name, manufacturer and models are listed as each other's "variants"
in icons.json.

Every message starts with the SVG file(s) it is about.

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
from collections import Counter, defaultdict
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
# Fields of meta.yaml that stay out of icons.json: 'icons' (each entry is one icon already) and
# fields for other tools, such as setup_designer_ids (the Aerosol Setup Designer reads meta.yaml).
MANIFEST_SKIP = {"icons", "setup_designer_ids"}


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

    meta = meta_path.name
    svg = lambda icon: f"{svg_dir.name}/{icon}.svg"                       # noqa: E731
    svgs = lambda icons: ", ".join(svg(i) for i in icons) or "(no icons)"  # noqa: E731

    owner = {}                      # icon id -> record index
    family = {}                     # record index -> (name, manufacturer, models), for named records
    members = defaultdict(list)     # (name, manufacturer, models) -> icons of every record with it
    kept = []                       # (record index, icons) of usable records, in file order
    for i, rec in enumerate(records):
        if not isinstance(rec, dict):
            errors.append(f"{meta} record {i + 1}: not a mapping")
            continue
        icons = rec.get("icons")
        label = f"{meta} record {i + 1} ('{rec.get('name') or '?'}')"
        if not icons:
            errors.append(f"{label}: no 'icons' listed")
            continue
        if not isinstance(icons, list) or not all(isinstance(v, str) for v in icons):
            errors.append(f"{label}: 'icons' must be a list of file names without '.svg'")
            continue
        clean = []
        for icon in icons:
            if icon.endswith(".svg"):
                errors.append(f"{svg(icon[:-4])}: written as '{icon}' in {meta}; drop the '.svg'")
                icon = icon[:-4]
            if icon in owner:
                errors.append(f"{svg(icon)}: listed by two records in {meta} "
                              f"(records {owner[icon] + 1} and {i + 1})")
                continue
            owner[icon] = i
            clean.append(icon)
            if not NAME_RE.match(icon):
                warnings.append(f"{svg(icon)}: file name does not follow the naming convention "
                                "(lowercase, hyphens, '--' before a variant)")
        kept.append((i, clean))
        if len(clean) > 1:
            warnings.append(f"{svgs(clean)}: one record in {meta} lists {len(clean)} icons; "
                            "give each icon its own record")
        missing = [f for f in ("name", "category") if not rec.get(f)]
        if missing:
            warnings.append(f"{svgs(clean)}: metadata incomplete in {meta} (missing {', '.join(missing)})")
        if rec.get("category") and rec["category"] not in CATEGORIES:
            errors.append(f"{svgs(clean)}: unknown category '{rec['category']}' in {meta} "
                          "(see the list in its header)")
        if rec.get("name"):
            # One record per icon, so alternates of one instrument repeat its metadata. Records that
            # share name + manufacturer + models are variants of each other (cpc-1/cpc-2); a shared
            # name alone is not enough (nebulizer-1/2/3 are different products).
            models = rec.get("models")
            models = tuple(sorted(str(v) for v in (models if isinstance(models, list) else [models] if models else [])))
            family[i] = (str(rec["name"]), str(rec.get("manufacturer") or ""), models)
            members[family[i]].extend(clean)
    firsts = [icons[0] for _i, icons in kept if icons]
    for a, b in zip(firsts, firsts[1:]):
        if a > b:
            warnings.append(f"{svg(b)}: its record in {meta} is out of order (should come before {svg(a)})")
            break

    # ---- svg/ ----
    files = {p.stem: p for p in sorted(svg_dir.glob("*.svg"))}
    for icon in owner:
        if icon not in files:
            errors.append(f"{svg(icon)}: listed in {meta} but the file does not exist")
    for stem in files:
        if stem not in owner:
            errors.append(f"{svg(stem)}: not described in {meta} "
                          "(tools/add_meta_placeholders.py adds a placeholder record)")

    parsed = {}
    for stem, path in files.items():
        try:
            vb, w, h, problems = parse_svg(path)
        except ValueError as err:
            errors.append(f"{svg(stem)}: {err}")
            continue
        parsed[stem] = (vb, w, h)
        for p in problems:
            warnings.append(f"{svg(stem)}: {p}")
    odd = sorted((stem for stem, (_vb, w, h) in parsed.items() if (w, h) != tuple(canvas)), key=natural_key)
    for s in odd:
        errors.append(f"{svg(s)}: canvas is {parsed[s][1]:g} x {parsed[s][2]:g}, not the standard "
                      f"{canvas[0]:g} x {canvas[1]:g} (fix with: python tools/gen_bound_box.py svg svg)")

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
    for stem in sorted(parsed, key=natural_key):
        rec = records[owner[stem]] if stem in owner else {}
        group = [i for i in rec.get("icons", []) if isinstance(i, str)]
        group = [i[:-4] if i.endswith(".svg") else i for i in group]
        if owner.get(stem) in family:
            group += [i for i in members[family[owner[stem]]] if i not in group]
        vb, w, h = parsed[stem]
        entry = {"id": stem, "file": f"{svg_dir.name}/{stem}.svg"}
        if raw_base:
            entry["url"] = raw_base + f"{stem}.svg"
        entry.update({"viewBox": vb, "width": w if not float(w).is_integer() else int(w),
                      "height": h if not float(h).is_integer() else int(h)})
        for key, value in rec.items():            # every record field except MANIFEST_SKIP passes through
            if key not in MANIFEST_SKIP:
                entry[key] = value
        entry["variants"] = [i for i in group if i != stem and i in parsed]
        entries.append(entry)

    cats = Counter(records[i].get("category") for i, _icons in kept)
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

    def count(n, word):
        return f"{n} {word}" + ("" if n == 1 else "s")

    def report(summary, stream=sys.stdout):
        """The summary line, then every error and warning under it, so the details are
        never separated from the count. On GitHub Actions, also as annotations."""
        print(f"[manifest] {summary}", file=stream)
        for kind, msgs in (("error", errors), ("warning", warnings)):
            for msg in msgs:
                print(f"::{kind}::{msg}" if on_ci else f"  {kind.upper()}: {msg}", file=stream)

    out = Path(args.out)
    try:
        shown = out.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        shown = str(out)
    tally = ", ".join([count(len(errors), "error")] * bool(errors) + [count(len(warnings), "warning")])
    if errors or (warnings and args.strict):
        report(f"{tally}; nothing written.", sys.stderr)
        return 1

    text = render(manifest)
    current = out.read_text(encoding="utf-8") if out.exists() else None
    if args.check:
        if current != text:
            report(f"{shown} is out of date ({tally}); run python tools/build_manifest.py", sys.stderr)
            return 1
        report(f"{shown} is up to date: {count(manifest['count'], 'icon')}, {tally}")
        return 0
    if current != text:
        out.write_text(text, encoding="utf-8", newline="\n")
    report(f"{shown}{'' if current != text else ' (unchanged)'}: {count(manifest['count'], 'icon')}, {tally}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
