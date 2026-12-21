# PyInstaller recipe for the Windows download (Dalil.exe).
#   .\.venv\Scripts\pyinstaller dalil.spec --noconfirm
# Output: dist\Dalil\Dalil.exe  (zip the whole dist\Dalil folder for a release)
from PyInstaller.utils.hooks import collect_data_files

datas = [
    ("data/gazetteer.sqlite", "data"),
    ("data/roads.bin", "data"),
    ("assets", "assets"),
    ("index.html", "."),
    ("styles.qss", "."),
]

# Big Qt parts Dalil doesn't use; leaving them out keeps the download smaller.
excludes = ["PySide6.Qt3DAnimation", "PySide6.Qt3DCore", "PySide6.Qt3DExtras", "PySide6.Qt3DInput", "PySide6.Qt3DLogic",
            "PySide6.Qt3DRender", "PySide6.QtQuick3D", "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs",
            "PySide6.QtDesigner", "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtSensors", "PySide6.QtSerialPort",
            "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtSpatialAudio",
            "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtHttpServer", "PySide6.QtLocation",
            "tkinter", "numpy", "shapely", "osmium", "pyarrow"]

a = Analysis(
    ["main.py"],
    pathex=[],
    datas=datas,
    hiddenimports=["PySide6.QtTextToSpeech", "PySide6.QtPositioning"],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Dalil",
    icon="assets/dalil.ico",
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="Dalil")
