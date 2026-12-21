"""Dalil (دليل): offline-capable navigation for Saudi Arabia."""
from __future__ import annotations

import ctypes
import os
import re
import sys
import time
from pathlib import Path


def needs_software_compositing() -> bool:
    """True on GPUs that show web content as a black rectangle in Qt 6.

    Intel HD Graphics 2000-4000 drivers can't share textures between Chromium and Qt. WebGL still
    runs on the GPU; only the final page compositing moves to the CPU.
    Set DALIL_SOFTWARE_COMPOSITING to 1 or 0 to override the detection.
    """
    forced = os.environ.get("DALIL_SOFTWARE_COMPOSITING")
    if forced is not None:
        return forced == "1"
    if sys.platform != "win32":
        return False

    class DisplayDevice(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("DeviceName", ctypes.c_wchar * 32), ("DeviceString", ctypes.c_wchar * 128),
                    ("StateFlags", ctypes.c_ulong), ("DeviceID", ctypes.c_wchar * 128), ("DeviceKey", ctypes.c_wchar * 128)]

    device, index = DisplayDevice(), 0
    device.cb = ctypes.sizeof(device)
    while ctypes.windll.user32.EnumDisplayDevicesW(None, index, ctypes.byref(device), 0):
        attached = device.StateFlags & 1
        if attached and re.search(r"Intel.*HD Graphics( (2000|2500|3000|4000))?$", device.DeviceString.strip()):
            return True
        index += 1
    return False


# Must be set before Qt WebEngine loads. The first two keep WebGL available on older GPUs and virtual machines.
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", " ".join(
    ["--ignore-gpu-blocklist", "--enable-unsafe-swiftshader"]
    + (["--disable-gpu-compositing"] if needs_software_compositing() else [])))
LITE = "--disable-gpu-compositing" in os.environ["QTWEBENGINE_CHROMIUM_FLAGS"]  # skip costly blur effects

from PySide6.QtCore import (QEvent, QObject, QPoint, QRect, QRectF, QSettings, QSize, Qt, QThreadPool,
                            QTimer, Signal)
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtPositioning import QGeoPositionInfo, QGeoPositionInfoSource
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtTextToSpeech import QTextToSpeech
from PySide6.QtWidgets import (QAbstractButton, QApplication, QButtonGroup, QComboBox, QDialog, QFrame, QHBoxLayout,
                               QInputDialog,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QProgressBar, QPushButton, QScrollArea, QSlider, QStackedWidget, QStyle,
                               QStyledItemDelegate, QVBoxLayout, QWidget)

from map_engine import MapView, Route, RouteError, Router, format_distance, format_duration, webchannel_js
from offline_tiles import (MAX_TILES_PER_DOWNLOAD, SOURCE_MAX_ZOOM, RegionDownload, TileServer, TileSource, TileStore,
                           count_tiles, dump_json)
from saudi_data import CURATED, POI_KINDS, REGIONS, RIYADH, Gazetteer, Place, Region, SavedPlaces, distance_km

APP_DIR = Path(__file__).resolve().parent  # program files (inside the bundle when packaged)
# Your own data: next to the code when run from source; in your user profile when installed as Dalil.exe.
USER_DIR = (Path(os.environ.get("APPDATA") or Path.home()) / "Dalil") if getattr(sys, "frozen", False) else APP_DIR
USER_DIR.mkdir(parents=True, exist_ok=True)
MARGIN, SIDEBAR_WIDTH = 16, 384
CYAN, GREEN, TEXT, MUTED = "#00E5FF", "#00A86B", "#F3F4F6", "#98A2B0"

ICONS = {
    "search": "M11 4a7 7 0 100 14 7 7 0 000-14zM16 16l4.500 4.500",
    "swap": "M8 4v16M4 16l4 4 4-4M16 20V4M12 8l4-4 4 4",
    "close": "M6 6l12 12M18 6L6 18",
    "trash": "M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13M10 11v5M14 11v5",
    "from": "M12 7a5 5 0 100 10 5 5 0 000-10z",
    "to": "M12 21s7-6.500 7-11.500A7 7 0 005 9.500C5 14.500 12 21 12 21zM12 7.500a2 2 0 100 4 2 2 0 000-4z",
    "pin": "M12 21s7-6.500 7-11.500A7 7 0 005 9.500C5 14.500 12 21 12 21zM12 7.500a2 2 0 100 4 2 2 0 000-4z",
    "city": "M4 20h16M6 20V9l6-4v15M12 20V9l6 3v8M9 12v.01M9 16v.01M15 15v.01",
    "district": "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
    "road": "M8 4L4 20M16 4l4 16M12 5v2M12 11v2M12 17v2",
    "landmark": "M12 4l2.500 5.200 5.700.7-4.200 3.900 1.100 5.700L12 16.700 6.900 19.500 8 13.800 3.800 9.900l5.700-.7z",
    "mosque": "M4 20h16M6 20v-7h12v7M6 13c0-4 6-5 6-8 0 3 6 4 6 8M10.500 20v-3a1.500 1.500 0 013 0v3",
    "fuel": "M5 20V5a1 1 0 011-1h7a1 1 0 011 1v15M4 20h11M7.500 8h4M14 11h2a1.500 1.500 0 011.500 1.500V16a1.500 1.500 0 003 0V9l-3-3",
    "cafe": "M5 9h11v5a4 4 0 01-4 4H9a4 4 0 01-4-4zM16 10h1.500a2.500 2.500 0 010 5H16M8 3v2.500M12 3v2.500M5 21h11",
    "rest": "M4 20L12 5l8 15M2.500 20h19M9 20l3-6 3 6",
    "hospital": "M5 4h14v16H5zM12 8v8M8 12h8",
    "depart": "M12 20V5M6 11l6-6 6 6", "straight": "M12 20V5M6 11l6-6 6 6",
    "right": "M6 20v-8a3 3 0 013-3h10M14 4l5 5-5 5", "left": "M18 20v-8a3 3 0 00-3-3H5M10 4L5 9l5 5",
    "slight-right": "M8 20v-7l8-8M9.500 5H16v6.500", "slight-left": "M16 20v-7L8 5M14.500 5H8v6.500",
    "sharp-right": "M7 20V6l10 10M17 9v7h-7", "sharp-left": "M17 20V6L7 16M7 9v7h7",
    "uturn": "M17 20V9a5 5 0 00-10 0v7M3 12l4 4 4-4", "merge": "M12 20v-6L6 8M12 14V4M8 8l4-4 4 4",
    "roundabout": "M12 21v-5M12 16a5 5 0 115-5M14 8l3 3 3-3", "arrive": "M6 21V4M6 4h12l-3 4 3 4H6",
}
ICONS["town"] = ICONS["village"] = ICONS["city"]
ICONS["street"] = ICONS["road"]
ICONS["region"] = ICONS["district"]
ICONS["me"] = "M3 11l18-8-8 18-2-8z"
ICONS["saved"] = ICONS["landmark"]
ICONS["edit"] = "M4 20h4L19 9l-4-4L4 16zM13 7l4 4"
GOLD = "#FFC857"  # saved places


def icon(name: str, color: str = TEXT, size: int = 20) -> QPixmap:
    ratio = QApplication.instance().devicePixelRatio()
    pix = QPixmap(round(size * ratio), round(size * ratio))
    pix.fill(Qt.GlobalColor.transparent)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="{ICONS[name]}"/></svg>')
    painter = QPainter(pix)
    QSvgRenderer(svg.encode()).render(painter, QRectF(0, 0, pix.width(), pix.height()))
    painter.end()
    pix.setDevicePixelRatio(ratio)
    return pix


def megabytes(size: int) -> str:
    return f"{size / 1e6:.1f} MB" if size < 99.5e6 else f"{size / 1e6:,.0f} MB"


# --------------------------------------------------------------------------- background work
class Task(QObject):
    """Run a function on a thread pool and deliver its result on the UI thread."""

    finished = Signal(bool, object)
    _live: set["Task"] = set()  # keeps each task alive until its result has been delivered

    def __init__(self, fn, on_done, on_failed=lambda _: None):
        super().__init__()
        self.fn, self.on_done, self.on_failed = fn, on_done, on_failed
        self.finished.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

    def start(self, pool: QThreadPool):
        Task._live.add(self)
        pool.start(self._run)

    def _run(self):
        try:
            ok, value = True, self.fn()
        except Exception as exc:  # handed to on_failed, which decides what the user sees
            ok, value = False, exc
        self.finished.emit(ok, value)

    def _deliver(self, ok, value):
        Task._live.discard(self)
        (self.on_done if ok else self.on_failed)(value)

# --------------------------------------------------------------------------- small widgets
class Locator(QObject):
    """The device's position from Windows Location (GPS, Wi-Fi or cell, whatever the PC has)."""

    moved = Signal(float, float, float, float)  # lat, lon, accuracy metres, speed m/s (-1 unknown)
    failed = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.last: tuple[float, float, float] | None = None
        self.source = QGeoPositionInfoSource.createDefaultSource(self)
        if self.source is None:
            return
        self.source.setPreferredPositioningMethods(QGeoPositionInfoSource.PositioningMethod.AllPositioningMethods)
        self.source.setUpdateInterval(1000)
        self.source.positionUpdated.connect(self._update)
        self.source.errorOccurred.connect(self._error)

    @property
    def available(self) -> bool:
        return self.source is not None

    def start(self):
        if self.source:
            self.source.startUpdates()

    def stop(self):
        if self.source:
            self.source.stopUpdates()

    def _update(self, info: QGeoPositionInfo):
        c = info.coordinate()
        if not c.isValid():
            return
        a = QGeoPositionInfo.Attribute
        acc = info.attribute(a.HorizontalAccuracy) if info.hasAttribute(a.HorizontalAccuracy) else 0.0
        speed = info.attribute(a.GroundSpeed) if info.hasAttribute(a.GroundSpeed) else -1.0
        self.last = (c.latitude(), c.longitude(), acc)
        self.moved.emit(c.latitude(), c.longitude(), acc, speed if speed == speed else -1.0)

    def _error(self, error):
        e = QGeoPositionInfoSource.Error
        if error == e.AccessError:
            self.failed.emit("Dalil can't see your location. Turn on Location in Windows Settings → "
                             "Privacy & security → Location, and allow desktop apps to use it.")
        elif error == e.UpdateTimeoutError:
            self.failed.emit("Still looking for your location…")
        else:
            self.failed.emit("Your location isn't available right now.")


class Speaker(QObject):
    """Says directions out loud with the Windows voices (English always; Arabic if one is installed)."""

    def __init__(self, parent):
        super().__init__(parent)
        engines = QTextToSpeech.availableEngines()
        self.tts = QTextToSpeech("winrt" if "winrt" in engines else "", self)
        voices = self.tts.availableVoices()
        self.voices = {
            "en": next((v for v in voices if v.locale().name().startswith("en")), None),
            "ar": next((v for v in voices if v.locale().name().startswith("ar")), None),
        }
        self.tts.setRate(0.05)

    @property
    def has_arabic(self) -> bool:
        return self.voices["ar"] is not None

    def say(self, text: str, lang: str):
        self.tts.stop()  # the newest instruction matters most
        if not text:
            return
        voice = self.voices["ar" if lang.startswith("ar") else "en"]
        if voice is None:
            return
        self.tts.setVoice(voice)
        self.tts.say(text)


def label(text="", name="", wrap=False) -> QLabel:
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


def icon_button(name: str, tip: str) -> QPushButton:
    b = QPushButton()
    b.setObjectName("iconButton")
    b.setIcon(QIcon(icon(name, MUTED)))
    b.setIconSize(QSize(20, 20))
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def button(text: str, name: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setObjectName(name)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


class Switch(QAbstractButton):
    """On/off switch; emerald when on."""

    def __init__(self, name: str):
        super().__init__()
        self.setCheckable(True)
        self.setAccessibleName(name)
        self.setFixedSize(50, 30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QColor(CYAN) if self.hasFocus() else Qt.PenStyle.NoPen)
        p.setBrush(QColor(GREEN if self.isChecked() else "#323C49"))
        p.drawRoundedRect(QRectF(2, 3, 46, 24), 12, 12)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(TEXT))
        p.drawEllipse(QRectF(27 if self.isChecked() else 5, 6, 18, 18))


PLACE_ROLE = Qt.ItemDataRole.UserRole


class PlaceDelegate(QStyledItemDelegate):
    """English on the left, Arabic set right-to-left on the right, category underneath."""

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), 56)

    def paint(self, p, option, index):
        place: Place = index.data(PLACE_ROLE)
        r = option.rect.adjusted(6, 2, -6, -2)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if option.state & (QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#262E39"))
            p.drawRoundedRect(r, 10, 10)
        color = POI_KINDS[place.kind][2] if place.kind in POI_KINDS else GOLD if place.kind == "saved" else MUTED
        p.drawPixmap(r.left() + 10, r.center().y() - 9, icon(place.kind if place.kind in ICONS else "pin", color))
        text = r.adjusted(42, 6, -12, -6)
        top = QRect(text.left(), text.top(), text.width(), text.height() // 2)
        bottom = QRect(text.left(), top.bottom(), text.width(), text.height() // 2)
        fm = option.fontMetrics
        arabic = place.ar if place.en and place.ar else ""
        ar_width = min(fm.horizontalAdvance(arabic) + 4, text.width() // 2) if arabic else 0
        en_width = text.width() - ar_width - (10 if arabic else 0)
        p.setPen(QColor(TEXT))
        mode = Qt.TextElideMode.ElideRight
        p.drawText(top.adjusted(0, 0, en_width - top.width(), 0),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignAbsolute,
                   fm.elidedText(place.title, mode, en_width))
        if arabic:
            p.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            p.drawText(QRect(top.right() - ar_width, top.top(), ar_width, top.height()),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignAbsolute,
                       fm.elidedText(arabic, mode, ar_width))
            p.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        p.setPen(QColor(MUTED))
        small = p.font()
        small.setPixelSize(12)
        p.setFont(small)
        here = getattr(self.parent(), "here", None)  # distance from the device, when its location is known
        away = format_distance(distance_km(*here, place.lat, place.lon) * 1000) if here and place.kind != "me" else ""
        away_width = p.fontMetrics().horizontalAdvance(away) + 8 if away else 0
        if away:
            p.setPen(QColor(CYAN))
            p.drawText(bottom, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignAbsolute, away)
            p.setPen(QColor(MUTED))
        p.drawText(bottom.adjusted(0, 0, -away_width, 0),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignAbsolute,
                   p.fontMetrics().elidedText(place.subtitle, mode, text.width() - away_width))
        p.restore()


class Suggestions(QListWidget):
    """One floating result list, shared by every search field. Never takes keyboard focus."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("suggestions")
        self.setItemDelegate(PlaceDelegate(self))
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.field: SearchField | None = None
        self.here: tuple[float, float] | None = None
        self.itemClicked.connect(lambda item: self.field and self.field.choose(item.data(PLACE_ROLE)))
        self.hide()

    def present(self, field: "SearchField", places: list[Place]):
        self.field = field
        self.clear()
        for place in places:
            item = QListWidgetItem(self)
            item.setData(PLACE_ROLE, place)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{place.title}, {place.subtitle}")
        if not places:
            self.hide()
            return
        self.setCurrentRow(0)
        corner = field.mapTo(self.parentWidget(), QPoint(0, field.height() + 6))
        self.setGeometry(corner.x(), corner.y(), field.width(), len(places) * 56 + 4)
        self.raise_()
        self.show()


class SearchField(QLineEdit):
    """Bilingual search box. `place` is set only when its text is a chosen result."""

    chosen = Signal(object)

    def __init__(self, window: "MainWindow", placeholder: str, icon_name: str, color: str = MUTED):
        super().__init__()
        self.window_ = window
        self.place: Place | None = None
        self.setPlaceholderText(placeholder)
        self.setAccessibleName(placeholder)
        self.addAction(QIcon(icon(icon_name, color)), QLineEdit.ActionPosition.LeadingPosition)
        clear = self.addAction(QIcon(icon("close", MUTED)), QLineEdit.ActionPosition.TrailingPosition)
        clear.setToolTip("Clear")
        clear.setVisible(False)
        clear.triggered.connect(self.reset)
        self.textChanged.connect(lambda t: clear.setVisible(bool(t)))
        self.timer = QTimer(self, singleShot=True, interval=110)
        self.timer.timeout.connect(self._search)
        self.textEdited.connect(self._edited)

    def _edited(self):
        self.place = None
        self.timer.start()

    def _search(self):
        w = self.window_
        text = self.text().strip()
        saved = w.saved.match(text)
        places = saved + w.gazetteer.search(text, w.center, limit=max(1, 8 - len(saved)))  # your own places first
        mine = w.my_place()
        if mine and self is not w.search and text and (
                "my location".startswith(text.lower()) or text.lower() in ("me", "here", "current location")
                or "موقعي".startswith(text)):
            places = [mine] + places[:7]
        w.suggestions.present(self, places)

    def reset(self):
        self.clear()
        self.place = None
        self.window_.suggestions.hide()
        self.chosen.emit(None)

    def set_place(self, place: Place | None):
        self.place = place
        self.setText(place.title if place else "")
        self.setCursorPosition(0)

    def choose(self, place: Place):
        self.timer.stop()
        self.set_place(place)
        self.window_.suggestions.hide()
        self.chosen.emit(place)

    def keyPressEvent(self, e):
        box = self.window_.suggestions
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.timer.isActive():
            self.timer.stop()
            self._search()
        if box.isVisible() and box.field is self:
            if e.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                step = 1 if e.key() == Qt.Key.Key_Down else -1
                box.setCurrentRow((box.currentRow() + step) % box.count())
                return
            if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.choose(box.currentItem().data(PLACE_ROLE))
                return
            if e.key() == Qt.Key.Key_Escape:
                box.hide()
                return
        super().keyPressEvent(e)

    def focusOutEvent(self, e):
        if self.window_.suggestions.field is self:
            self.window_.suggestions.hide()
        super().focusOutEvent(e)


class StepDelegate(QStyledItemDelegate):
    """Turn icon, instruction (up to two lines), Arabic road name, distance."""

    FLAGS = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap
    # Fixed, because Qt asks for row heights before it knows the row width.
    TEXT_WIDTH = SIDEBAR_WIDTH - 2 * 16 - 8 - 44 - 74

    def _text_rect(self, option, step):
        return option.fontMetrics.boundingRect(QRect(0, 0, self.TEXT_WIDTH, 400), self.FLAGS, step.text)

    def sizeHint(self, option, index):
        step = index.data(PLACE_ROLE)
        extra = 20 if step.name_ar and step.name_ar not in step.text else 0
        return QSize(option.rect.width(), max(44, self._text_rect(option, step).height() + extra + 20))

    def paint(self, p, option, index):
        step = index.data(PLACE_ROLE)
        r = option.rect
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        active = bool(option.state & QStyle.StateFlag.State_Selected)
        if active or option.state & QStyle.StateFlag.State_MouseOver:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#262E39" if active else "#1A1F26"))
            p.drawRoundedRect(r.adjusted(0, 1, -8, -1), 10, 10)
        tint = GREEN if step.icon == "arrive" else CYAN if active else TEXT
        p.drawPixmap(r.left() + 10, r.top() + 11, icon(step.icon, tint))
        box = self._text_rect(option, step)
        p.setPen(QColor(TEXT))
        p.drawText(QRect(r.left() + 42, r.top() + 10, self.TEXT_WIDTH, box.height()), self.FLAGS, step.text)
        p.setPen(QColor(MUTED))
        if step.distance:
            p.drawText(QRect(r.right() - 84, r.top() + 10, 68, 20),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, format_distance(step.distance))
        if step.name_ar and step.name_ar not in step.text:
            p.drawText(QRect(r.left() + 42, r.top() + 10 + box.height(), r.width() - 118, 20),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignAbsolute,
                       step.name_ar)
        p.restore()


# --------------------------------------------------------------------------- download dialog
class DownloadDialog(QDialog):
    progressed = Signal(int, int, int)
    completed = Signal(str, str)

    def __init__(self, window: "MainWindow"):
        super().__init__(window)
        self.window_ = window
        self.worker: RegionDownload | None = None
        self.setWindowTitle("Download city area")
        self.setFixedWidth(460)
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 22, 24, 22)
        box.setSpacing(10)

        box.addWidget(label("Area", "heading"))
        self.city = QComboBox()
        self.city.setAccessibleName("Area")
        saved = {r["key"] for r in window.store.regions()}
        for region in REGIONS:
            self.city.addItem(f"{region.en}  ·  {region.ar}" + ("  (saved)" if region.key in saved else ""), region)
        self.city.setCurrentIndex(1)
        box.addWidget(self.city)

        self.radius_label = label("", "muted")
        self.radius = self._slider(8, 60, "Area size")
        self.zmin_label = label("", "muted")
        self.zmin = self._slider(0, SOURCE_MAX_ZOOM, "Lowest zoom")
        self.zmax_label = label("", "muted")
        self.zmax = self._slider(0, SOURCE_MAX_ZOOM, "Highest zoom")
        for text, slider in ((self.radius_label, self.radius), (self.zmin_label, self.zmin), (self.zmax_label, self.zmax)):
            box.addSpacing(6)
            box.addWidget(text)
            box.addWidget(slider)
        box.addSpacing(10)
        self.estimate = label("", "muted", wrap=True)
        box.addWidget(self.estimate)
        self.bar = QProgressBar(textVisible=False)
        self.bar.hide()
        box.addWidget(self.bar)
        self.message = label("", "muted", wrap=True)
        self.message.hide()
        box.addWidget(self.message)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.close_button = button("Close")
        self.start_button = button("Download", "primary")
        self.start_button.setDefault(True)
        row.addWidget(self.close_button)
        row.addWidget(self.start_button, 1)
        box.addSpacing(8)
        box.addLayout(row)

        self.city.currentIndexChanged.connect(self._city_changed)
        self.radius.valueChanged.connect(self._update)
        self.zmin.valueChanged.connect(lambda v: (self.zmax.setValue(max(v, self.zmax.value())), self._update()))
        self.zmax.valueChanged.connect(lambda v: (self.zmin.setValue(min(v, self.zmin.value())), self._update()))
        self.close_button.clicked.connect(self.reject)
        self.start_button.clicked.connect(self.start)
        self.progressed.connect(self._progress)
        self.completed.connect(self._finished)
        self._city_changed()

    @staticmethod
    def _slider(low, high, name) -> QSlider:
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(low, high)
        s.setAccessibleName(name)
        s.setMinimumHeight(26)
        return s

    @property
    def region(self) -> Region:
        return self.city.currentData()

    def _city_changed(self):
        region = self.region
        if not region.bounds:
            self.radius.setValue(int(region.radius_km))
        self.zmax.setValue(region.zoom[1])
        self.zmin.setValue(region.zoom[0])
        self.message.hide()
        self.bar.hide()
        self._update()

    def _selection(self):
        return self.region.bbox(self.radius.value()), self.zmin.value(), self.zmax.value()

    def _update(self):
        fixed = self.region.bounds is not None
        self.radius.setEnabled(not fixed and not self.worker)
        self.radius_label.setText("Covers the whole country" if fixed else f"Within {self.radius.value()} km of the centre")
        detail = ["country", "country", "country", "country", "regions", "regions", "highways", "highways", "main roads",
                  "main roads", "towns", "districts", "streets", "streets", "every street and building"]
        self.zmin_label.setText(f"From zoom {self.zmin.value()}: {detail[self.zmin.value()]}")
        self.zmax_label.setText(f"To zoom {self.zmax.value()}: {detail[self.zmax.value()]}")
        tiles = count_tiles(*self._selection())
        fits = tiles <= MAX_TILES_PER_DOWNLOAD
        self.estimate.setText(
            f"{tiles:,} map tiles. Each download is limited to 50 MB." if fits else
            f"{tiles:,} map tiles is over the {MAX_TILES_PER_DOWNLOAD:,} limit for one download. "
            "Reduce the area or the highest zoom.")
        self.start_button.setEnabled(fits and not self.worker and not self.window_.offline_toggle.isChecked())
        if self.window_.offline_toggle.isChecked():
            self.estimate.setText("Offline Mode is on. Turn it off to download maps.")

    def _busy(self, busy: bool):
        for w in (self.city, self.zmin, self.zmax):
            w.setEnabled(not busy)
        self.start_button.setText("Downloading…" if busy else "Download")
        self.close_button.setText("Stop" if busy else "Close")
        self._update()

    def start(self):
        region, (bbox, zmin, zmax) = self.region, self._selection()
        self.worker = RegionDownload(self.window_.source, region.key, region.en, region.ar, bbox, zmin, zmax,
                                     self.progressed.emit, self.completed.emit)
        self.bar.setRange(0, 0)
        self.bar.show()
        self.message.setText("Connecting…")
        self.message.show()
        self._busy(True)
        self.worker.start()

    def _progress(self, done, total, size):
        self.bar.setRange(0, total)
        self.bar.setValue(done)
        self.message.setText(f"{done:,} of {total:,} tiles  ·  {megabytes(size)}")

    def _finished(self, status, message):
        self.worker = None
        self.message.setText(message)
        if status == "failed":
            self.bar.hide()
        index = self.city.currentIndex()
        if status != "failed" and "(saved)" not in self.city.itemText(index):
            self.city.setItemText(index, self.city.itemText(index) + "  (saved)")
        self._busy(False)
        self.window_.refresh_storage()

    def reject(self):
        if self.worker:
            self.worker.cancel()  # the finished signal then restores the form
            self.message.setText("Stopping…")
            return
        super().reject()


# --------------------------------------------------------------------------- main window
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Dalil")
        self.setMinimumSize(1080, 680)
        self.resize(1440, 860)
        self.settings = QSettings(str(USER_DIR / "dalil.ini"), QSettings.Format.IniFormat)
        self.gazetteer = Gazetteer(APP_DIR / "data" / "gazetteer.sqlite")
        self.saved = SavedPlaces(USER_DIR / "saved_places.json")
        self.router = Router(APP_DIR / "data" / "roads.bin")
        self.store = TileStore(USER_DIR / "offline_tiles")
        self.source = TileSource(self.store)
        self.source.offline = self.settings.value("offline", False, type=bool)
        self.center, self.zoom, self.bounds = RIYADH, 10.5, None
        self.network: bool | None = None
        self.route: Route | None = None
        self.request = 0
        self.chip = ""
        self.navigating = False
        self.pool = QThreadPool(self)

        self.server = TileServer(self.source, APP_DIR)
        channel_js = webchannel_js()
        self.server.add_resource("/qwebchannel.js", "text/javascript", lambda: channel_js)
        self.server.add_resource("/highways.geojson", "application/geo+json", lambda: self.router.graph.highways_geojson())
        self.server.add_resource("/cities.geojson", "application/geo+json", self._cities_geojson)

        root = QWidget()
        self.setCentralWidget(root)
        self.map = MapView(self.server.url, LITE, root)
        self.sidebar = self._build_sidebar(root)
        self.suggestions = Suggestions(root)
        root.installEventFilter(self)

        bridge = self.map.bridge
        bridge.ready.connect(self._map_ready)
        bridge.failed.connect(lambda message: print(f"[map] {message}"))
        bridge.viewChanged.connect(self._view_changed)
        bridge.endpointPicked.connect(self._endpoint_picked)
        bridge.poiPicked.connect(self._poi_picked)
        bridge.chipToggled.connect(self._toggle_chip)
        bridge.stepReached.connect(self._step_reached)
        bridge.navigationEnded.connect(self._navigation_ended)
        bridge.locateRequested.connect(self._locate_me)
        bridge.offRoute.connect(self._reroute)
        self.speaker = Speaker(self)
        bridge.speakRequested.connect(self.speaker.say)
        bridge.voiceModeChanged.connect(lambda mode: self.settings.setValue("voice", mode))
        bridge.saveRequested.connect(lambda p: self._save_place(p["lat"], p["lon"], p.get("title", ""), p.get("kind", "")))

        self.locator = Locator(self)
        self.locator.moved.connect(self._moved)
        self.locator.failed.connect(self._location_failed)
        self.centred_on_me = False
        self.rerouting = False

        self.refresh_storage()
        Task(lambda: self.router.graph, lambda _: None, self._graph_failed).start(self.pool)
        self.ping_timer = QTimer(self, interval=20_000)
        self.ping_timer.timeout.connect(self._check_network)
        self.ping_timer.start()
        self._check_network()

    # ---- layout
    def eventFilter(self, obj, event):
        if obj is self.centralWidget() and event.type() == QEvent.Type.Resize:
            self.map.setGeometry(obj.rect())
            self.sidebar.setGeometry(MARGIN, MARGIN, SIDEBAR_WIDTH, obj.height() - 2 * MARGIN)
            self.suggestions.hide()
        return super().eventFilter(obj, event)

    def _build_sidebar(self, parent) -> QFrame:
        side = QFrame(parent)
        side.setObjectName("sidebar")
        box = QVBoxLayout(side)
        box.setContentsMargins(16, 16, 16, 16)
        box.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(12)
        logo = QLabel()
        ratio = QApplication.instance().devicePixelRatio()
        pix = QPixmap(str(APP_DIR / "assets" / "dalil.png")).scaled(
            round(38 * ratio), round(38 * ratio), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation)
        pix.setDevicePixelRatio(ratio)
        logo.setPixmap(pix)
        head.addWidget(logo)
        head.addWidget(label("Dalil", "brand"))
        head.addStretch()
        head.addWidget(label("دليل", "brandAr"))
        box.addLayout(head)

        self.search = SearchField(self, "Search places, roads or coordinates", "search")
        self.search.chosen.connect(lambda p: p and self._show_place(p))
        box.addWidget(self.search)

        tabs = QFrame()
        tabs.setObjectName("tabs")
        row = QHBoxLayout(tabs)
        row.setContentsMargins(4, 4, 4, 4)
        row.setSpacing(4)
        self.stack = QStackedWidget()
        self.tab_group = QButtonGroup(self)
        for i, text in enumerate(("Directions", "Saved", "Offline maps")):
            tab = button(text, "tab")
            tab.setCheckable(True)
            self.tab_group.addButton(tab, i)
            row.addWidget(tab, 1)
        self.tab_group.button(0).setChecked(True)
        self.tab_group.idClicked.connect(self._tab_clicked)
        box.addWidget(tabs)
        self.stack.addWidget(self._build_directions())
        self.stack.addWidget(self._build_saved())
        self.stack.addWidget(self._build_offline())
        box.addWidget(self.stack, 1)
        return side

    def _build_directions(self) -> QWidget:
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        ends = QHBoxLayout()
        ends.setSpacing(6)
        fields = QVBoxLayout()
        fields.setSpacing(8)
        self.origin = SearchField(self, "From", "from", GREEN)
        self.target = SearchField(self, "To", "to", CYAN)
        for f in (self.origin, self.target):
            f.chosen.connect(lambda _: self._endpoints_changed())
            fields.addWidget(f)
        use_me = self.origin.addAction(QIcon(icon("me", CYAN)), QLineEdit.ActionPosition.TrailingPosition)
        use_me.setToolTip("Start from my location")
        use_me.triggered.connect(self._start_from_me)
        ends.addLayout(fields, 1)
        swap = icon_button("swap", "Swap start and destination")
        swap.clicked.connect(self._swap)
        ends.addWidget(swap)
        box.addLayout(ends)

        self.hint = label("Choose a start and a destination, or right-click the map.", "muted", wrap=True)
        box.addWidget(self.hint)

        self.summary = QWidget()
        s = QVBoxLayout(self.summary)
        s.setContentsMargins(2, 4, 2, 0)
        s.setSpacing(2)
        top = QHBoxLayout()
        self.time_label = label("", "big")
        self.source_badge = label("", "badge")
        top.addWidget(self.time_label)
        top.addStretch()
        top.addWidget(self.source_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        s.addLayout(top)
        self.distance_label = label("", "muted")
        s.addWidget(self.distance_label)
        self.note_label = label("", "muted", wrap=True)
        s.addWidget(self.note_label)
        box.addWidget(self.summary)

        self.steps = QListWidget()
        self.steps.setAccessibleName("Turn-by-turn directions")
        self.steps.setItemDelegate(StepDelegate(self.steps))
        self.steps.setMouseTracking(True)
        self.steps.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.steps.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.steps.itemClicked.connect(lambda item: self.map.send("focusStep", index=self.steps.row(item)))
        box.addWidget(self.steps, 1)
        self.filler = QWidget()
        box.addWidget(self.filler, 1)

        self.go = button("Start navigation", "primary")
        self.go.clicked.connect(self._toggle_navigation)
        box.addWidget(self.go)
        self._show_route(None)
        return page

    def _build_saved(self) -> QWidget:
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(12)
        self.save_me = button("Save my location", "primary")
        self.save_me.clicked.connect(self._save_my_location)
        box.addWidget(self.save_me)
        box.addWidget(label("Or press Save on any place, or right-click the map. "
                            "Type a saved name in any search box to find it.", "muted", wrap=True))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("scrollBody")
        self.saved_list = QVBoxLayout(body)
        self.saved_list.setContentsMargins(0, 0, 6, 0)
        self.saved_list.setSpacing(8)
        scroll.setWidget(body)
        box.addWidget(scroll, 1)
        self.refresh_saved()
        return page

    def refresh_saved(self):
        while self.saved_list.count():
            item = self.saved_list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        places = self.saved.places()
        for place in places:
            self.saved_list.addWidget(self._saved_row(place))
        if not places:
            self.saved_list.addWidget(label("No saved places yet. Save your home, work or any spot "
                                            "so you can find it by name.", "muted", wrap=True))
        self.saved_list.addStretch()
        self.map.send("saved", places=[p.to_dict() for p in places])

    def _saved_row(self, place: Place) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        row = QHBoxLayout(card)
        row.setContentsMargins(12, 10, 8, 10)
        row.setSpacing(6)
        star = QLabel()
        star.setPixmap(icon("saved", GOLD))
        row.addWidget(star)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(label(place.title, "heading"))
        where = place.area or f"{place.lat:.5f}, {place.lon:.5f}"
        here = self.me_point()
        if here:
            where += f"  ·  {format_distance(distance_km(*here, place.lat, place.lon) * 1000)} away"
        words.addWidget(label(where, "muted"))
        row.addLayout(words, 1)
        for name, tip, action in (("to", f"Directions to {place.title}", lambda: self._go_to(place)),
                                  ("search", f"Show {place.title} on the map", lambda: self._show_place(place)),
                                  ("edit", f"Rename {place.title}", lambda: self._rename_saved(place)),
                                  ("trash", f"Delete {place.title}", lambda: self._delete_saved(place))):
            b = icon_button(name, tip)
            b.clicked.connect(action)
            row.addWidget(b)
        return card

    def _ask_name(self, title: str, default: str) -> str | None:
        name, ok = QInputDialog.getText(self, title, "Name, for example My home or Office:", text=default)
        name = " ".join(name.split())
        return name if ok and name else None

    def _save_place(self, lat: float, lon: float, title: str = "", kind: str = ""):
        default = "" if kind in ("pin", "me", "") else title
        name = self._ask_name("Save place", default)
        if not name:
            return
        if any(s["name"].lower() == name.lower() for s in self.saved.items):
            ask = QMessageBox(self)
            ask.setWindowTitle("Save place")
            ask.setText(f"You already have a place called \"{name}\". Replace it with this one?")
            yes = ask.addButton("Replace", QMessageBox.ButtonRole.AcceptRole)
            ask.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            ask.exec()
            if ask.clickedButton() is not yes:
                return
        where = self.gazetteer.nearest_label(lat, lon)
        self.saved.add(name, lat, lon, where.removeprefix("Near ") if where.startswith("Near ") else "")
        self.refresh_saved()
        self.map.send("toast", text=f"Saved as \"{name}\". Type it in search to find it.")

    def _save_my_location(self):
        here = self.me_point()
        if not here:
            self._locate_me()
            return
        self._save_place(*here, "My home", "me")

    def _go_to(self, place: Place):
        self.target.set_place(place)
        if not (self.origin.place and self.origin.place.kind == "me"):
            self.origin.set_place(None)  # fills in with My location when it's known
        self._endpoints_changed()

    def _rename_saved(self, place: Place):
        name = self._ask_name("Rename place", place.title)
        if name and name != place.title:
            self.saved.rename(place.title, name)
            self.refresh_saved()

    def _delete_saved(self, place: Place):
        ask = QMessageBox(self)
        ask.setWindowTitle("Delete saved place")
        ask.setText(f"Delete \"{place.title}\" from your saved places?")
        yes = ask.addButton("Delete", QMessageBox.ButtonRole.DestructiveRole)
        ask.addButton("Keep", QMessageBox.ButtonRole.RejectRole)
        ask.exec()
        if ask.clickedButton() is yes:
            self.saved.remove(place.title)
            self.refresh_saved()

    def _build_offline(self) -> QWidget:
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(12)

        card = QFrame()
        card.setObjectName("card")
        inner = QVBoxLayout(card)
        inner.setContentsMargins(14, 12, 12, 12)
        inner.setSpacing(10)
        row = QHBoxLayout()
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addWidget(label("Offline Mode", "heading"))
        words.addWidget(label("Use only saved maps and the built-in road network.", "muted", wrap=True))
        row.addLayout(words, 1)
        self.offline_toggle = Switch("Offline Mode")
        self.offline_toggle.setChecked(self.source.offline)
        self.offline_toggle.toggled.connect(self._offline_toggled)
        row.addWidget(self.offline_toggle)
        inner.addLayout(row)
        rule = QFrame()
        rule.setObjectName("rule")
        inner.addWidget(rule)
        row = QHBoxLayout()
        self.storage_label = label("", "muted")
        row.addWidget(self.storage_label, 1)
        self.clear_button = button("Clear browsing cache", "link")
        self.clear_button.setToolTip("Removes tiles saved while browsing. Downloaded areas stay.")
        self.clear_button.clicked.connect(self._clear_cache)
        row.addWidget(self.clear_button)
        inner.addLayout(row)
        box.addWidget(card)

        box.addWidget(label("Downloaded areas", "heading"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("scrollBody")
        self.region_list = QVBoxLayout(body)
        self.region_list.setContentsMargins(0, 0, 6, 0)
        self.region_list.setSpacing(8)
        scroll.setWidget(body)
        box.addWidget(scroll, 1)
        self.download_button = button("Download city area", "primary")
        self.download_button.clicked.connect(self._open_download)
        box.addWidget(self.download_button)
        return page

    # ---- map events
    def _map_ready(self):
        view = {"lat": float(self.settings.value("lat", RIYADH[0])), "lon": float(self.settings.value("lon", RIYADH[1])),
                "zoom": float(self.settings.value("zoom", 10.5))}
        self.map.send("init", kinds=POI_KINDS, view=view)
        self.map.send("voice", mode=self.settings.value("voice", "en"), arabic=self.speaker.has_arabic)
        self._apply_mode()
        self.locator.start()

    def _cities_geojson(self) -> bytes:
        return dump_json({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"en": en, "ar": ar},
             "geometry": {"type": "Point", "coordinates": [lon, lat]}}
            for kind, en, ar, lat, lon, *_ in CURATED if kind == "city"]})

    def _view_changed(self, lat, lon, zoom, bounds):
        self.center, self.zoom, self.bounds = (lat, lon), zoom, bounds
        if self.chip:
            self._send_pois()

    def _toggle_chip(self, kind):
        self.chip = "" if self.chip == kind else kind
        self._send_pois()

    def _send_pois(self):
        places = self.gazetteer.pois(self.chip, *self.bounds) if self.chip and self.bounds else []
        self.map.send("pois", kind=self.chip, places=[p.to_dict() for p in places])

    def _show_place(self, place: Place):
        zoom = {"city": 11, "town": 12.5, "district": 14, "village": 13.5, "road": 13, "region": 7.5,
                "street": 16}.get(place.kind, 16.5)
        self.map.send("fly", lat=place.lat, lon=place.lon, zoom=zoom)
        self.map.send("place", place=place.to_dict())

    def _endpoint_picked(self, which, lat, lon):
        place = Place("pin", self.gazetteer.nearest_label(lat, lon), "", lat, lon)
        (self.origin if which == "from" else self.target).set_place(place)
        self._endpoints_changed()

    def _poi_picked(self, poi):
        place = Place(poi["kind"], poi.get("en", ""), poi.get("ar", ""), poi["lat"], poi["lon"])
        self.target.set_place(place)
        self._endpoints_changed()
        if not self.origin.place:
            self.origin.setFocus()

    # ---- my location
    def me_point(self) -> tuple[float, float] | None:
        locator = getattr(self, "locator", None)  # the sidebar is built before the locator starts
        return locator.last[:2] if locator and locator.last else None

    def my_place(self) -> Place | None:
        here = self.me_point()
        return Place("me", "My location", "موقعي", *here) if here else None

    def _moved(self, lat, lon, accuracy, speed):
        self.suggestions.here = (lat, lon)
        self.map.send("me", lat=lat, lon=lon, acc=accuracy, speed=speed)
        if self.origin.place and self.origin.place.kind == "me" and not self.navigating:
            self.origin.place = self.my_place()  # keep "My location" current without re-routing
        if not self.centred_on_me and not self.route and not self.navigating:
            self.centred_on_me = True
            self.map.send("locate", lat=lat, lon=lon)
        if not getattr(self, "distances_shown", False):
            self.distances_shown = True
            self.refresh_saved()  # now the saved list can say how far each place is

    def _location_failed(self, message):
        self.map.send("toast", text=message)

    def _locate_me(self):
        here = self.me_point()
        if not self.locator.available:
            self.map.send("toast", text="This computer has no location service, so Dalil can't find you.")
        elif here:
            self.map.send("locate", lat=here[0], lon=here[1])
        else:
            self.map.send("toast", text="Finding your location…")
            self.centred_on_me = False  # fly there as soon as the first fix arrives
            self.locator.start()

    def _start_from_me(self):
        place = self.my_place()
        if not place:
            self._locate_me()
            return
        self.origin.set_place(place)
        self._endpoints_changed()

    def _reroute(self, lat, lon):
        """Left the route during live navigation: new route from here to the same destination."""
        target = self.target.place
        if not (self.navigating and target) or self.rerouting:
            self.map.send("rerouteFailed")
            return
        self.rerouting = True
        offline = self.is_offline

        def done(route):
            self.rerouting = False
            if self.navigating:
                self._show_route(route, live_update=True)

        def failed(exc):
            self.rerouting = False
            self.map.send("rerouteFailed")
            self._route_failed(exc)

        Task(lambda: self.router.route((lat, lon), (target.lat, target.lon), offline), done, failed).start(self.pool)

    # ---- routing
    def _swap(self):
        a, b = self.origin.place, self.target.place
        self.origin.set_place(b)
        self.target.set_place(a)
        self._endpoints_changed()

    def _endpoints_changed(self, show_tab=True):
        if show_tab:
            self.tab_group.button(0).setChecked(True)
            self.stack.setCurrentIndex(0)
        if self.target.place and not self.origin.place and not self.origin.text() and self.my_place():
            self.origin.set_place(self.my_place())  # like any phone map: start from where you are
        a, b = self.origin.place, self.target.place
        self.map.send("endpoints", **{"from": a and a.to_dict(), "to": b and b.to_dict()})
        self.request += 1
        self._show_route(None)
        if not (a and b):
            self._set_hint("Choose a start and a destination, or right-click the map." if not (a or b)
                           else "Now choose a destination." if a else "Now choose a start.")
            return
        self._set_hint("Finding the fastest route…")
        ticket, offline = self.request, self.is_offline
        Task(
            lambda: self.router.route((a.lat, a.lon), (b.lat, b.lon), offline),
            lambda route: ticket == self.request and self._show_route(route),
            lambda exc: ticket == self.request and self._route_failed(exc)).start(self.pool)

    def _set_hint(self, text, error=False):
        self.hint.setObjectName("error" if error else "muted")
        self.hint.setStyle(self.hint.style())
        self.hint.setText(text)
        self.hint.setVisible(bool(text))

    def _route_failed(self, exc):
        if not isinstance(exc, RouteError):
            print(f"[route] {type(exc).__name__}: {exc}", file=sys.stderr)
        self._set_hint(str(exc) if isinstance(exc, RouteError) else "The route couldn't be calculated. Try another point.", True)

    def _graph_failed(self, exc):
        print(f"[roads] {exc}", file=sys.stderr)
        self._set_hint("The offline road map (data/roads.bin) couldn't be loaded, so offline routes are unavailable.", True)

    def _show_route(self, route: Route | None, live_update: bool = False):
        if live_update and route is not None:  # rerouted mid-drive: keep navigating
            self.route = route
            self.steps.clear()
            self._fill_route(route)
            self.map.send("reroute", **route.to_dict())
            return
        had_route, self.route = self.route is not None, route
        self.summary.setVisible(route is not None)
        self.steps.setVisible(route is not None)
        self.filler.setVisible(route is None)
        self.go.setEnabled(route is not None)
        self.steps.clear()
        if route is None:
            self._set_navigating(False)
            if had_route:
                self.map.send("clearRoute")
            return
        self._set_hint("")
        self._fill_route(route)
        self.map.send("route", **route.to_dict())

    def _fill_route(self, route: Route):
        self.time_label.setText(format_duration(route.duration))
        eta = time.strftime("%H:%M", time.localtime(time.time() + route.duration))
        self.distance_label.setText(f"{format_distance(route.distance)}  ·  Arrive {eta}")
        self._set_badge(self.source_badge, "online" if route.source == "online" else "offline",
                        "Online route" if route.source == "online" else "Offline route")
        self.note_label.setText(route.note)
        self.note_label.setVisible(bool(route.note))
        for step in route.steps:
            item = QListWidgetItem(self.steps)
            item.setData(PLACE_ROLE, step)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{step.text}, {format_distance(step.distance)}")

    @staticmethod
    def _set_badge(badge, tone, text):
        badge.setProperty("tone", tone)
        badge.setStyle(badge.style())
        badge.setText(text)

    def _toggle_navigation(self):
        if self.navigating:
            self._set_navigating(False)
            self.map.send("stopNav")
        elif self.route:
            self.go.setFocus()
            live = bool(self.origin.place and self.origin.place.kind == "me")
            self._set_navigating(True)
            self.map.send("startNav", live=live)
            if not live:
                self.map.send("toast", text="Practice drive. To be guided for real, set From to My location.")

    def _set_navigating(self, on: bool):
        self.navigating = on
        self.go.setText("End navigation" if on else "Start navigation")
        self.go.setObjectName("danger" if on else "primary")
        self.go.setStyle(self.go.style())
        for w in (self.origin, self.target):
            w.setEnabled(not on)
        if not on:
            self.steps.clearSelection()

    def _step_reached(self, index, _metres, _seconds):
        if self.navigating and index + 1 < self.steps.count():
            self.steps.setCurrentRow(index + 1)
            self.steps.scrollToItem(self.steps.item(index + 1), QListWidget.ScrollHint.PositionAtCenter)

    def _navigation_ended(self, _arrived):
        self._set_navigating(False)

    # ---- connectivity and storage
    @property
    def is_offline(self) -> bool:
        return self.source.offline or self.network is False

    def _check_network(self):
        if not self.source.offline:
            Task(self.source.ping, self._network_known).start(self.pool)

    def _network_known(self, up: bool):
        if self.source.offline:
            return
        changed, self.network = up != self.network, up
        if changed:
            self._apply_mode()

    def _offline_toggled(self, on: bool):
        self.source.offline = on
        self.settings.setValue("offline", on)
        self.network = None
        self._apply_mode()
        self._check_network()
        if self.route and not self.navigating:
            self._endpoints_changed(show_tab=False)  # same trip, recalculated with the engine now in use

    def _apply_mode(self):
        self.map.send("offline", on=self.is_offline)
        self._update_status()

    def _update_status(self):
        if not self.is_offline:
            state, text = "online", "ONLINE"
        elif self.store.has_regions():
            state, text = "ready", "OFFLINE READY"
        else:
            state, text = "empty", "OFFLINE"
        self.map.send("status", state=state, text=text)

    def refresh_storage(self):
        regions = self.store.regions()
        self.storage_label.setText(f"{megabytes(self.store.size_bytes())} of maps saved")
        while self.region_list.count():
            item = self.region_list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for region in regions:
            self.region_list.addWidget(self._region_row(region))
        if not regions:
            self.region_list.addWidget(label(
                "None yet. Areas you browse are cached automatically. Download a city to have all of it offline.",
                "muted", wrap=True))
        self.region_list.addStretch()
        self._update_status()

    def _region_row(self, region: dict) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 10, 8, 10)
        row.setSpacing(6)
        words = QVBoxLayout()
        words.setSpacing(2)
        title = QHBoxLayout()
        title.addWidget(label(region["en"], "heading"))
        title.addStretch()
        title.addWidget(label(region["ar"], "muted"))
        words.addLayout(title)
        info = QHBoxLayout()
        info.addWidget(label(f"{megabytes(region['bytes'])}  ·  zoom {region['zmin']}–{region['zmax']}", "muted"))
        info.addStretch()
        badge = label("", "badge")
        self._set_badge(badge, *(("offline", "Offline ready") if region["complete"] else ("partial", "Incomplete")))
        info.addWidget(badge)
        words.addLayout(info)
        row.addLayout(words, 1)
        show = icon_button("search", f"Show {region['en']}")
        show.clicked.connect(lambda: self.map.send("fit", bbox=region["bbox"]))
        remove = icon_button("trash", f"Delete {region['en']}")
        remove.clicked.connect(lambda: self._delete_region(region))
        row.addWidget(show)
        row.addWidget(remove)
        return card

    def _delete_region(self, region: dict):
        ask = QMessageBox(self)
        ask.setWindowTitle("Delete offline area")
        ask.setText(f"Delete the {region['en']} map? This frees {megabytes(region['bytes'])}.")
        yes = ask.addButton("Delete", QMessageBox.ButtonRole.DestructiveRole)
        ask.addButton("Keep", QMessageBox.ButtonRole.RejectRole)
        ask.exec()
        if ask.clickedButton() is yes:
            self.store.delete_region(region["key"])
            self.refresh_storage()

    def _tab_clicked(self, index: int):
        self.stack.setCurrentIndex(index)
        if index == 2:
            self.refresh_storage()  # browsing adds to the cache in the background

    def _open_download(self):
        dialog = DownloadDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def _clear_cache(self):
        self.store.clear_browsing_cache()
        self.refresh_storage()

    def showEvent(self, event):
        super().showEvent(event)
        self.search.setFocus()

    def closeEvent(self, event):
        self.ping_timer.stop()
        self.speaker.tts.stop()
        self.locator.stop()
        self.settings.setValue("lat", self.center[0])
        self.settings.setValue("lon", self.center[1])
        self.settings.setValue("zoom", self.zoom)
        self.settings.sync()
        self.pool.waitForDone(3000)
        self.server.stop()
        super().closeEvent(event)


def main() -> int:
    if sys.platform == "win32":  # give Dalil its own taskbar icon instead of Python's
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Dalil.Navigator")
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv)
    app.setApplicationName("Dalil")
    app.setWindowIcon(QIcon(str(APP_DIR / "assets" / "dalil.ico")))
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    app.setStyle("Fusion")
    qss = (APP_DIR / "styles.qss").read_text("utf-8")
    app.setStyleSheet(qss.replace("url(assets/", f"url({(APP_DIR / 'assets').as_posix()}/"))

    missing = [n for n in ("roads.bin", "gazetteer.sqlite") if not (APP_DIR / "data" / n).is_file()]
    if missing:
        QMessageBox.critical(None, "Dalil", f"Missing from the data folder: {', '.join(missing)}.\n"
                                            "Restore it, or rebuild it with tools/build_data.py.")
        return 1
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
