#!/usr/bin/env python3
"""
Add a placeholder record to docs/meta.yaml for every SVG in svg/ that no record lists.

    python tools/add_meta_placeholders.py                 # svg/ and docs/meta.yaml
    python tools/add_meta_placeholders.py --svg DIR --meta FILE

A placeholder holds only the file name:

    - icons: [new-icon]

Fill in name, category, etc. by hand afterwards. Until then, build_manifest.py
accepts the record but warns that its metadata is incomplete.

The file is edited as text, so comments and layout are kept, and each placeholder
goes where the sort order (first icon, ASCII) says it belongs. Running it again
adds nothing. Needs PyYAML.
"""
import argparse
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: pip install pyyaml")

ROOT = Path(__file__).resolve().parent.parent


def add_placeholders(svg_dir: Path, meta_path: Path):
    """Insert the placeholders and return the icon ids added. Raises ValueError if
    meta.yaml can't be parsed or isn't a list of records."""
    text = meta_path.read_text(encoding="utf-8")
    try:
        records = yaml.safe_load(text)
    except yaml.YAMLError as err:
        raise ValueError(f"{meta_path.name} cannot be read ({err})")
    if records is None:
        records = []
    if not isinstance(records, list):
        raise ValueError(f"{meta_path.name}: expected a list of records")
    listed = {i for r in records if isinstance(r, dict) and isinstance(r.get("icons"), list)
              for i in r["icons"] if isinstance(i, str)}
    new = sorted(p.stem for p in svg_dir.glob("*.svg") if p.stem not in listed)
    if not new:
        return []

    lines = text.splitlines(keepends=True)
    starts = [n for n, line in enumerate(lines) if line.startswith("- ")]
    if len(starts) != len(records):         # unusual layout: append at the end instead
        firsts = []
    else:
        firsts = [r["icons"][0] if isinstance(r, dict) and isinstance(r.get("icons"), list) and r["icons"]
                  else None for r in records]
    inserts = {}                            # line index -> [ids to insert before it]
    tail = []
    for stem in new:
        at = next((k for k, f in enumerate(firsts) if f is not None and f > stem), None)
        if at is None:
            tail.append(stem)
            continue
        n = starts[at]
        while n > 0 and lines[n - 1].startswith("#"):   # keep the next record's comment with it
            n -= 1
        inserts.setdefault(n, []).append(stem)
    out = []
    for n, line in enumerate(lines):
        for stem in inserts.get(n, []):
            out.append(f"- icons: [{stem}]\n\n")
        out.append(line)
    if tail:
        if out and not out[-1].endswith("\n"):
            out.append("\n")
        if out and out[-1].strip():
            out.append("\n")
        out.append("\n".join(f"- icons: [{s}]\n" for s in tail))
    meta_path.write_text("".join(out), encoding="utf-8", newline="\n")
    return new


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--svg", default=str(ROOT / "svg"), help="folder of SVGs (default: svg/)")
    ap.add_argument("--meta", default=str(ROOT / "docs" / "meta.yaml"))
    args = ap.parse_args(argv)
    meta = Path(args.meta)
    try:
        added = add_placeholders(Path(args.svg), meta)
    except (OSError, ValueError) as err:
        print(f"[placeholders] {err}", file=sys.stderr)
        return 1
    for stem in added:
        print(f"[placeholders] added '{stem}' to {meta.name}; fill in its metadata")
    if not added:
        print(f"[placeholders] every SVG already has a record in {meta.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
