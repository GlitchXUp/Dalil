"""Make the Android launcher icons and launch screens from assets/dalil.png."""
import sys
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath

app = QGuiApplication(sys.argv)
ROOT = Path(__file__).resolve().parents[2]
RES = ROOT / "mobile" / "android" / "app" / "src" / "main" / "res"
LOGO = QImage(str(ROOT / "assets" / "dalil.png"))
BG = QColor("#0D0F12")


def draw(size_w, size_h, logo_frac, shape=None, background=True):
    img = QImage(size_w, size_h, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    if shape:
        path = QPainterPath()
        if shape == "round":
            path.addEllipse(QRectF(0, 0, size_w, size_h))
        else:
            path.addRoundedRect(QRectF(0, 0, size_w, size_h), size_w * .2, size_h * .2)
        p.setClipPath(path)
    if background:
        p.fillRect(0, 0, size_w, size_h, BG)
    side = min(size_w, size_h) * logo_frac
    p.drawImage(QRectF((size_w - side) / 2, (size_h - side) / 2, side, side), LOGO)
    p.end()
    return img


for folder, px in {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}.items():
    d = RES / f"mipmap-{folder}"
    draw(px, px, .92, "square").save(str(d / "ic_launcher.png"))
    draw(px, px, .86, "round").save(str(d / "ic_launcher_round.png"))
    fg = round(px * 108 / 48)  # adaptive icon layer, 108dp with a 66dp safe zone
    draw(fg, fg, .62, None, background=False).save(str(d / "ic_launcher_foreground.png"))

(RES / "values" / "ic_launcher_background.xml").write_text(
    '<?xml version="1.0" encoding="utf-8"?>\n<resources>\n    <color name="ic_launcher_background">#0D0F12</color>\n</resources>\n', "utf-8")

for splash in RES.glob("drawable*/splash.png"):
    old = QImage(str(splash))
    draw(old.width(), old.height(), .28).save(str(splash))
print("icons and launch screens written")
