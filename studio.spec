# PyInstaller spec for the desktop app: `uv run --group build pyinstaller studio.spec`.
# Manim, Kokoro and ffmpeg are not bundled: background renders and exports run with the
# Python found on PATH (or STUDIO_PYTHON) that has `studio` and Manim installed.
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = [("studio/schema", "studio/schema"), ("studio/library", "studio/library")]
datas += collect_data_files("qtawesome")

a = Analysis(
    ["studio/__main__.py"],
    pathex=["."],
    datas=datas,
    hiddenimports=collect_submodules(
        "pyqtgraph", filter=lambda n: not any(x in n for x in ("examples", "opengl", "jupyter"))
    ),
    excludes=["manim", "torch", "kokoro", "misaki", "spacy", "scipy", "IPython", "matplotlib", "tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="studio", console=False)
coll = COLLECT(exe, a.binaries, a.datas, name="studio")
