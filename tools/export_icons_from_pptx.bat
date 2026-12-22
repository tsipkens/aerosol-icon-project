@echo off
rem Re-export every icon from icons.pptx, standardize it into svg/, and rebuild the manifest.
rem Needs: python-pptx, lxml, pyyaml, LibreOffice on PATH. Review the result with: git diff svg
rem Python: the "aerosol-icons" conda env (conda env create -f environment.yml) if it exists,
rem otherwise whatever "python" is on PATH. Set ICON_PYTHON to override.
cd /d "%~dp0\.."
if not defined ICON_PYTHON (
    set "ICON_PYTHON=python"
    for %%R in ("%USERPROFILE%\miniconda3" "%USERPROFILE%\anaconda3" "%LOCALAPPDATA%\miniconda3") do (
        if exist "%%~R\envs\aerosol-icons\python.exe" set "ICON_PYTHON=%%~R\envs\aerosol-icons\python.exe"
    )
)
echo Using Python: %ICON_PYTHON%
rem Stale SVGs (icons deleted or renamed in the deck) in raw/ and svg/ are deleted, and their entries removed
rem from docs/meta.yaml; add --no-prune to only list them.
"%ICON_PYTHON%" tools\export_icons_from_pptx.py icons.pptx --out raw --incremental --compare svg || exit /b 1
"%ICON_PYTHON%" tools\gen_bound_box.py raw svg || exit /b 1
"%ICON_PYTHON%" tools\add_meta_placeholders.py || exit /b 1
"%ICON_PYTHON%" tools\build_manifest.py || exit /b 1
