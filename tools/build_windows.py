"""Build the Windows download: dist/Dalil-Windows.zip (unzip, double-click Dalil.exe).

    .venv\\Scripts\\python -m pip install pyinstaller
    .venv\\Scripts\\python tools\\build_windows.py
"""
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist" / "Dalil"

# Parts of Qt that come along with the web engine but that Dalil never uses.
UNUSED = [
    "PySide6/resources/qtwebengine_devtools_resources.debug.pak",
    "PySide6/resources/qtwebengine_devtools_resources.pak",
    "PySide6/qml",
    "PySide6/translations",
]
UNUSED_GLOBS = ["PySide6/Qt6Quick3D*.dll", "PySide6/Qt6QuickControls2*.dll", "PySide6/Qt6QuickDialogs2*.dll",
                "PySide6/Qt6QuickTimeline*.dll", "PySide6/Qt6Pdf*.dll", "PySide6/Qt6ShaderTools.dll",
                "PySide6/Qt6Charts*.dll", "PySide6/Qt6Graphs*.dll", "PySide6/Qt6DataVisualization*.dll",
                "PySide6/Qt6VirtualKeyboard*.dll", "PySide6/Qt6Designer*.dll", "PySide6/Qt6Location*.dll"]


def main():
    subprocess.run([sys.executable, "-m", "PyInstaller", str(ROOT / "dalil.spec"), "--noconfirm", "--log-level", "WARN"],
                   cwd=ROOT, check=True)
    internal = DIST / "_internal"
    freed = 0
    for rel in UNUSED:
        p = internal / rel
        if p.is_dir():
            freed += sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
            shutil.rmtree(p)
        elif p.exists():
            freed += p.stat().st_size
            p.unlink()
    for pattern in UNUSED_GLOBS:
        for p in internal.glob(pattern):
            freed += p.stat().st_size
            p.unlink()
    size = sum(f.stat().st_size for f in DIST.rglob("*") if f.is_file())
    print(f"removed {freed / 1e6:.0f} MB of unused Qt parts; app folder is {size / 1e6:.0f} MB")

    out = ROOT / "dist" / "Dalil-Windows.zip"
    out.unlink(missing_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(DIST.rglob("*")):
            if f.is_file():
                z.write(f, Path("Dalil") / f.relative_to(DIST))
    print(f"{out.name}: {out.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
