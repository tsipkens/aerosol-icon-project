
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo-mark-dark.svg">
  <img alt="Aerosol icon project mark" src="docs/logo-mark.svg" width="256">
</picture>

**An open source set of icons for aerosol instrumentation.**

[![DOI](https://img.shields.io/badge/DOI-10.5281%2Fzenodo.22691988-2F6BFF?style=flat&labelColor=0B1220)](https://doi.org/10.5281/zenodo.22691988)
![License](https://img.shields.io/badge/license-GPL--3.0-2F6BFF?style=flat&labelColor=0B1220)
<!-- ![Formats](https://img.shields.io/badge/formats-SVG%20%C2%B7%20PPTX-2F6BFF?style=flat&labelColor=0B1220)

[Browse](https://tsipkens.github.io/aerosol-icon-project/) · [Use](#using-the-icons) · [Style guide](#style-guide) · [Contribute](#contributing) · [Cite](#citing) -->

<br>

<a href="https://tsipkens.github.io/aerosol-icon-project/">
<picture> <source media="(prefers-color-scheme: dark)" srcset="docs/icons-dark.svg"> <img alt="Preview of all icons" src="docs/icons-light.svg"> </picture>
</a>

<br>

A public icon pack for a range of common aerosol-related devices: particle counters, mobility and mass analyzers, samplers, generators, diluters, and the equipment around them. The icons are provided as SVGs (a subset) or in PPTX (the full set). Click the preview above to browse them all.

## Using the icons

| I want… | Go to |
| :-- | :-- |
| A single icon for a web page, poster, or paper | [`svg/`](svg), one file per icon, named after the instrument (e.g. `cpc.svg`) |
| The full icon set, editable in PowerPoint | [`icons.pptx`](icons.pptx) |
| A quick visual index | [online gallery](https://tsipkens.github.io/aerosol-icon-project/) |
| A machine-readable list (names, categories, aliases, URLs, canvas size) | [`docs/icons.json`](docs/icons.json), generated from [`docs/meta.yaml`](docs/meta.yaml) |

Missing an instrument? [Open an issue](../../issues) and say which device you need. A photo or product page helps.

## Style guide

The icons are meant to read as one family. They keep the detail that makes each instrument recognizable and standardize everything around it. The principles below apply to new contributions, and existing icons are being brought in line over time.

<!-- > [!NOTE]
> **Migration in progress.** Some existing icons still use the earlier style (hairline 1.25 px outline, a wider range of colors, a landscape canvas). They’re being updated to this guide. Contributions should follow the guide below, not the older icons. -->

### Principles

1. **No manufacturer logos.** Logos are left out to avoid direct advertising and unwarranted use of marks.

2. **One outline weight.** A single stroke weight with round caps and joins, so the set looks consistent at any size.

3. **A small, shared palette.** Five grays plus white and ink, and seven accents, across the whole set (below). One accent hue per instrument.

4. **One signature detail.** Each icon keeps the one thing that makes it recognizable (a gauge, a droplet, a laser beam, a syringe) and drops the rest. Keep screens to two text lines at most, and leave out screws, vents, and secondary borders.

5. **Flat and front-on.** No gradients, shadows, or 3D perspective. Orthographic front or side views only.

6. **Room to breathe.** Every icon sits in a similar canvas with a consistent live area, so a pump and a particle sizer carry similar visual weight.

<!-- ### At a glance

| | |
| :-- | :-- |
| **Canvas** | 128 × 128, 8 px padding |
| **Live area** | Longest side ≈ 84% of the canvas; small parts (e.g. a neutralizer) ≥ 60% |
| **Outline** | 2 px (about 2% of the icon width), 1.5 px for internal detail |
| **Caps and joins** | Round |
| **Outline color** | Ink `#0B1220`, set via `currentColor` where possible so icons work in dark mode |
| **Fills** | Flat tones from the palette below |
| **Detail** | Roughly 20 shapes or fewer |
| **Minimum size** | 16 px, which is just outline and accent | -->

### Palette

| | Name | Hex | Used for |
| :-: | :-- | :-- | :-- |
| ![#FFFFFF](https://img.shields.io/badge/-%20%20%20%20-FFFFFF?style=flat) | White | `#FFFFFF` | Screens and labels |
| ![#F2F2F2](https://img.shields.io/badge/-%20%20%20%20-F2F2F2?style=flat) | Off-white | `#F2F2F2` | White instrument faces |
| ![#D9D9D9](https://img.shields.io/badge/-%20%20%20%20-D9D9D9?style=flat) | Standard gray | `#D9D9D9` | Main body |
| ![#BFBFBF](https://img.shields.io/badge/-%20%20%20%20-BFBFBF?style=flat) | Mid tint | `#BFBFBF` | Secondary panels |
| ![#808080](https://img.shields.io/badge/-%20%20%20%20-808080?style=flat) | Slate | `#808080` | Dark regions |
| ![#404040](https://img.shields.io/badge/-%20%20%20%20-404040?style=flat) | Off-black | `#404040` | Black instrument faces |
| ![#0B1220](https://img.shields.io/badge/-%20%20%20%20-0B1220?style=flat) | Ink | `#0B1220` | Outline, dark housings |
| ![#2F6BFF](https://img.shields.io/badge/-%20%20%20%20-2F6BFF?style=flat) | Blue | `#2F6BFF` | Accent |
| ![#9FD5FD](https://img.shields.io/badge/-%20%20%20%20-9FD5FD?style=flat) | Light blue | `#9FD5FD` | Accent |
| ![#F5B700](https://img.shields.io/badge/-%20%20%20%20-F5B700?style=flat) | Amber | `#F5B700` | Accent |
| ![#ED7D31](https://img.shields.io/badge/-%20%20%20%20-ED7D31?style=flat) | Orange | `#ED7D31` | Accent |
| ![#D9253A](https://img.shields.io/badge/-%20%20%20%20-D9253A?style=flat) | Red | `#D9253A` | Accent |
| ![#02B256](https://img.shields.io/badge/-%20%20%20%20-02B256?style=flat) | Green | `#02B256` | Accent |
| ![#6BD337](https://img.shields.io/badge/-%20%20%20%20-6BD337?style=flat) | Lime | `#6BD337` | Accent |

**NOTE**: A few icons still use in-between grays (`#A6A6A6`, `#595959`) or pure black (`#000000`) and are being brought in line with this palette. Near-miss colors are snapped to the palette automatically when icons are exported from the PPTX. 

<!-- <details>
<summary><b>Updating an older icon? Color mapping</b></summary>

<br>

| Old fills | New |
| :-- | :-- |
| `#D9D9D9` `#D9D9D8` `#C6C6C5` `#F2F2F2` `#F3F3F3` `#FAFAFA` | Tint `#E6EDF8` |
| `#BFBFBF` `#A6A6A6` | Mid tint `#C5D2EA` |
| `#7F7F7F` `#595959` | Slate `#5B6B8A` |
| `#404040` `#262626` and black outlines | Ink `#0B1220` |
| Yellows (`#F6B803`, `#ECAE01`) | Amber `#F5B700` |
| Blues (`#0070DA`, `#0083E6`, `#0F85C5`, `#1A80C3`, `#418FCD`, `#4472C4`, `#5B9BD5`) | Blue `#2F6BFF` |
| Light blues (`#89C6DB`, `#66BFE2`, `#B5BBD0`) | Light blue `#9DBBFF` |
| Reds (`#FF0000`, `#CF3131`, `#F21703`, `#CA2337`, `#E4281E`, `#ED1C32`, `#C21C23`, `#F04C4E`, `#B73C58`) | Red `#E5484D` |
| Greens (`#00A44D`, `#00B050`, `#14A181`, `#70AD47`, `#69A93D`, `#65CBA4`) | Green `#12A579` |

</details> -->

### Naming

Use lowercase, hyphenated names after the instrument: `cpc.svg`, `dma.svg`, `rotating-disk-diluter.svg`. For alternative versions of the same instrument, use a double hyphen and a descriptor, such as `cpc--handheld.svg`, where possible. The plain name is the default version.

### Rebuilding the SVGs

The icons are drawn in `icons.pptx` and exported to `svg/` with the scripts in `tools/`. On Windows, `tools/export_icons_from_pptx.bat` runs all of this. Otherwise, from the repository root:

```bash
pip install python-pptx lxml pyyaml          # plus LibreOffice (`soffice`) on your PATH
python tools/export_icons_from_pptx.py icons.pptx -o raw --incremental --compare svg   # PPTX -> raw/ (LibreOffice)
python tools/gen_bound_box.py raw svg                                    # raw/ -> svg/ (standardize)
python tools/verify_svgs.py <old svg folder> svg                         # optional: prove nothing moved
python tools/build_manifest.py                                           # check meta.yaml, write docs/icons.json
```

- **Export** runs several LibreOffice processes at once; `--incremental` skips icons that have not changed since the last run. Afterwards it deletes *stale* SVGs in `raw/` (and `svg/`, with `--compare svg`) whose names are no longer in the deck, e.g. after renaming or deleting an icon, removes their entries from `docs/meta.yaml` (comments and formatting are kept), and lists what it removed; `--no-prune` only lists them. A renamed icon still needs a new `meta.yaml` entry under its new name.
- **Standardize** puts every icon on the same fixed 112 × 98 canvas (set by `DEFAULT_CANVAS` in `tools/gen_bound_box.py`; an icon that does not fit stops the run) with `viewBox="0 0 W H"`, one outline weight (1.5), real coordinates rather than a scaling wrapper, `#RRGGBB` colors, and an invisible `bounding-box` rectangle that keeps the frame when an SVG is imported into PowerPoint or an editor. Running it again on its own output changes nothing.
- **Manifest** fails if `docs/meta.yaml` and `svg/` disagree (an icon without a record, a record without a file, an unknown category) or if any SVG is not on the standard canvas.

**Automatic.** On every push to `main` or `developer`, CI checks `docs/meta.yaml` against `svg/` and regenerates the preview and `docs/icons.json`; pull requests get the same check. Standardizing is *not* automatic: run `python tools/gen_bound_box.py` yourself on new icons (the check fails, with that command in the message, if an SVG is not on the standard canvas). To run the same check and refresh `docs/icons.json` and the README previews locally on every commit, enable the pre-commit hook once per clone: `git config core.hooksPath .githooks` (Git then ignores any older, untracked `.git/hooks/pre-commit`). So adding an icon is: standardize the SVG into `svg/`, add its record to `docs/meta.yaml`, commit.

### Previewing locally

To see your edits in the gallery before pushing, serve the repository root and open the docs page:

```bash
python -m http.server 8000      # from the repository root
# then open http://localhost:8000/docs/
```

On `localhost` the gallery reads `svg/` and `docs/meta.yaml` from disk (the tab title ends in "(local)"); on the published site it reads the GitHub repo. Add `?source=github` or `?source=local` to the address to force one. Opening `index.html` directly from disk can't read files, so use the "choose folder" button there.

---

### Contributing

Contributions can be made, whether by way of a new icon, a fix, or a request. Requests can be made by raising an issue against this repository.

<!-- Before opening a pull request, check your icon against this list:

- [ ] It fits the 128 × 128 canvas with 8 px padding
- [ ] The outline is 2 px with round caps and joins
- [ ] Only palette colors are used
- [ ] It has one signature detail, and you can say what it is
- [ ] It is flat, with no gradients or shadows
- [ ] It has no manufacturer logos
- [ ] It still reads in black and white and at 16 px
- [ ] If you removed one more detail, it would stop being recognizable (otherwise, remove it)
- [ ] The file name follows the [naming](#naming) convention -->


### Citing

If you use these icons in a publication or presentation, please cite the project:

```bibtex
@software{sipkens_aerosol_icon_project,
  author = {Sipkens, Timothy},
  title  = {Aerosol icon project},
  year   = {2026},
  doi    = {10.5281/zenodo.22691988},
  url    = {https://github.com/tsipkens/aerosol-icon-project}
}
```


Released under the <a href="LICENSE">GPL-3.0 license</a>. The mark and icons are part of this repository.
