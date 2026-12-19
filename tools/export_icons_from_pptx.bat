@echo off
rem Re-export every icon from icons.pptx, standardize it into svg/, and rebuild the manifest.
rem Needs: python-pptx, lxml, pyyaml, LibreOffice on PATH. Review the result with: git diff svg
cd /d "%~dp0\.."
rem Stale SVGs (icons deleted or renamed in the deck) in raw/ and svg/ are deleted, and their entries removed
rem from docs/meta.yaml; add --no-prune to only list them.
python tools\export_icons_from_pptx.py icons.pptx --out raw --incremental --compare svg || exit /b 1
python tools\gen_bound_box.py raw svg || exit /b 1
python tools\build_manifest.py || exit /b 1
