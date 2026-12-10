import json
import os
import sys
import tempfile

from PySide6.QtCore import Qt, QTimer, QRectF, QPointF, Signal, QLockFile
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractButton, QApplication, QCheckBox, QComboBox, QHBoxLayout,
                               QLabel, QMenu, QPushButton, QSlider, QSystemTrayIcon, QVBoxLayout,
                               QWidget)

import bzz_dsp as dsp

APP_NAME = "Bzz bzz"
BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
CFG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "BzzBzz")
CFG_PATH = os.path.join(CFG_DIR, "config.json")
NO_OUT = "— нет (только проверка микрофона) —"

BLURPLE, GREEN, GOLD = "#5865F2", "#3ba55d", "#c9962d"

STYLE = f"""
QWidget {{ background:#1e1f22; color:#f2f3f5; font-family:'Segoe UI','gg sans',Arial; font-size:14px; }}
QLabel#h1 {{ font-size:22px; font-weight:700; }}
QLabel#muted {{ color:#b5bac1; font-size:13px; }}
QLabel#warn {{ color:#f0b232; font-size:12px; }}
QLabel#err {{ color:#f23f43; font-size:12px; }}
QLabel#title {{ font-size:15px; font-weight:600; }}
QComboBox {{ background:#2b2d31; border:1px solid #111214; border-radius:4px; padding:7px 10px; }}
QComboBox QAbstractItemView {{ background:#2b2d31; selection-background-color:{BLURPLE}; }}
QPushButton {{ background:{BLURPLE}; border:none; border-radius:4px; padding:9px 18px; color:white; }}
QPushButton:hover {{ background:#4752c4; }}
QPushButton#stop {{ background:#da373c; }}
QPushButton#stop:hover {{ background:#a12828; }}
QCheckBox::indicator {{ width:16px; height:16px; }}
QSlider::groove:horizontal {{ height:6px; background:#4e5058; border-radius:3px; }}
QSlider::sub-page:horizontal {{ background:{BLURPLE}; border-radius:3px; }}
QSlider::handle:horizontal {{ background:white; width:16px; height:16px; margin:-5px 0; border-radius:8px; }}
"""


def res(name):
    return os.path.join(BASE, name)


class Toggle(QAbstractButton):
    def __init__(self, checked=False):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(42, 24)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#23a559" if on else "#80848e"))
        p.drawRoundedRect(QRectF(0, 0, 42, 24), 12, 12)
        p.setBrush(QColor("white"))
        p.drawEllipse(QPointF(30 if on else 12, 12), 9, 9)


class ThresholdSlider(QWidget):
    changed = Signal(float)
    M = 10

    def __init__(self):
        super().__init__()
        self.value_db = -50.0
        self.level_db = dsp.DB_MIN
        self.gate_open = False
        self.manual = True
        self.setFixedHeight(30)
        self.setCursor(Qt.PointingHandCursor)

    def _x(self, db):
        span = dsp.DB_MAX - dsp.DB_MIN
        return self.M + (db - dsp.DB_MIN) / span * (self.width() - 2 * self.M)

    def _db(self, x):
        span = dsp.DB_MAX - dsp.DB_MIN
        v = dsp.DB_MIN + (x - self.M) / (self.width() - 2 * self.M) * span
        return max(dsp.DB_MIN, min(dsp.DB_MAX, v))

    def set_live(self, level, gate_open):
        self.level_db, self.gate_open = level, gate_open
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cy, h = self.height() / 2, 6
        x0, x1 = self.M, self.width() - self.M
        hx = self._x(self.value_db)
        lx = self._x(self.level_db)
        p.setPen(Qt.NoPen)
        if self.manual:

            p.setBrush(QColor("#6b5520"))
            p.drawRoundedRect(QRectF(x0, cy - h / 2, hx - x0, h), 3, 3)
            p.setBrush(QColor("#1f5a35"))
            p.drawRoundedRect(QRectF(hx, cy - h / 2, x1 - hx, h), 3, 3)

            p.setBrush(QColor(GOLD))
            p.drawRoundedRect(QRectF(x0, cy - h / 2, max(0, min(lx, hx) - x0), h), 3, 3)
            if lx > hx:
                p.setBrush(QColor(GREEN))
                p.drawRect(QRectF(hx, cy - h / 2, lx - hx, h))
            p.setBrush(QColor("white"))
            p.drawEllipse(QPointF(hx, cy), 9, 9)
        else:

            p.setBrush(QColor("#34363c"))
            p.drawRoundedRect(QRectF(x0, cy - h / 2, x1 - x0, h), 3, 3)
            p.setBrush(QColor(GREEN if self.gate_open else GOLD))
            p.drawRoundedRect(QRectF(x0, cy - h / 2, max(0, lx - x0), h), 3, 3)

    def _set_from_mouse(self, x):
        if not self.manual:
            return
        self.value_db = round(self._db(x), 1)
        self.changed.emit(self.value_db)
        self.update()

    def mousePressEvent(self, e):
        self._set_from_mouse(e.position().x())

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            self._set_from_mouse(e.position().x())


class SegmentBar(QWidget):
    N = 48

    def __init__(self):
        super().__init__()
        self.frac = 0.0
        self.setFixedHeight(34)

    def set_level(self, db):
        self.frac = max(0.0, min(1.0, (db + 80.0) / 80.0))
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setPen(Qt.NoPen)
        w = self.width() / self.N
        lit = int(self.frac * self.N + 0.5)
        for i in range(self.N):
            p.setBrush(QColor(GREEN if i < lit else "#4e5058"))
            p.drawRoundedRect(QRectF(i * w + 1, 2, max(2, w - 3), self.height() - 4), 1.5, 1.5)


def row(*widgets, stretch_first=True):
    box = QHBoxLayout()
    box.setContentsMargins(0, 0, 0, 0)
    for i, w in enumerate(widgets):
        box.addWidget(w, 1 if (i == 0 and stretch_first) else 0)
    return box


def lbl(text, name=None, wrap=True):
    l = QLabel(text)
    if name:
        l.setObjectName(name)
    l.setWordWrap(wrap)
    return l


class Main(QWidget):
    def __init__(self, tray_only=False):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(res("icon.ico")))
        self.setMinimumWidth(560)
        self.setStyleSheet(STYLE)
        self.cfg = self._load()
        self.engine = dsp.Engine()
        self.testing = False
        self._build()
        self._tray()
        self._apply_cfg_to_engine()
        self._start_engine()
        t = QTimer(self)
        t.timeout.connect(self._tick)
        t.start(33)
        if not tray_only:
            self.show()


    def _load(self):
        d = {"mic": "", "out": "", "mon": "", "gain": 100, "mon_gain": 100,
             "threshold": -50.0, "auto": True, "denoise": True}
        try:
            with open(CFG_PATH, encoding="utf-8") as f:
                d.update(json.load(f))
        except Exception:
            pass
        return d

    def _save(self):
        try:
            os.makedirs(CFG_DIR, exist_ok=True)
            with open(CFG_PATH, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, ensure_ascii=False, indent=1)
        except Exception:
            pass


    def _build(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 24, 28, 24)
        v.setSpacing(12)

        head = QHBoxLayout()
        pic = QLabel()
        pm = QPixmap(res("icon512.png")).scaled(44, 44, Qt.KeepAspectRatio, Qt.FastTransformation)
        pic.setPixmap(pm)
        pic.setFixedSize(48, 48)
        head.addWidget(pic)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(lbl(APP_NAME, "h1"))
        self.engine_lbl = lbl("", "muted")
        titles.addWidget(self.engine_lbl)
        head.addLayout(titles, 1)
        v.addLayout(head)
        v.addSpacing(6)


        self.cb_mic, self.cb_out, self.cb_mon = QComboBox(), QComboBox(), QComboBox()
        ins, outs = dsp.list_devices("input"), dsp.list_devices("output")
        for i, n in ins:
            self.cb_mic.addItem(n, i)
        self.cb_out.addItem(NO_OUT, None)
        for i, n in outs:
            self.cb_out.addItem(n, i)
            self.cb_mon.addItem(n, i)
        self._select(self.cb_mic, self.cfg["mic"], dsp.default_device("input"))
        self._select(self.cb_mon, self.cfg["mon"], dsp.default_device("output"))
        self._select_out()
        v.addWidget(lbl("Микрофон", "title"))
        v.addWidget(self.cb_mic)
        v.addWidget(lbl("Выход", "title"))
        v.addWidget(self.cb_out)
        v.addWidget(lbl("Прослушивание", "title"))
        v.addWidget(self.cb_mon)
        for cb in (self.cb_mic, self.cb_out, self.cb_mon):
            cb.currentIndexChanged.connect(self._devices_changed)
        v.addSpacing(8)


        self.tg_dn = Toggle(self.cfg["denoise"])
        v.addLayout(row(lbl("Шумоподавление", "title"), self.tg_dn))
        v.addSpacing(8)


        self.tg_auto = Toggle(self.cfg["auto"])
        v.addLayout(row(lbl("Автоматически определять чувствительность ввода", "title"), self.tg_auto))
        self.thr = ThresholdSlider()
        self.thr.value_db = float(self.cfg["threshold"])
        self.thr.manual = not self.cfg["auto"]
        v.addWidget(self.thr)
        v.addSpacing(8)


        self.sl_gain = QSlider(Qt.Horizontal)
        self.sl_gain.setRange(0, 200)
        self.sl_gain.setValue(int(self.cfg["gain"]))
        self.sl_mon = QSlider(Qt.Horizontal)
        self.sl_mon.setRange(0, 200)
        self.sl_mon.setValue(int(self.cfg["mon_gain"]))
        self.lb_gain, self.lb_mon = lbl("", "title", False), lbl("", "title", False)
        cols = QHBoxLayout()
        for lab, sl in ((self.lb_gain, self.sl_gain), (self.lb_mon, self.sl_mon)):
            c = QVBoxLayout()
            c.addWidget(lab)
            c.addWidget(sl)
            cols.addLayout(c, 1)
            cols.addSpacing(16)
        v.addLayout(cols)
        v.addSpacing(6)


        self.btn_test = QPushButton("Проверка микрофона")
        self.btn_test.setCursor(Qt.PointingHandCursor)
        self.bar = SegmentBar()
        tl = QHBoxLayout()
        tl.addWidget(self.btn_test)
        tl.addWidget(self.bar, 1)
        v.addLayout(tl)
        self.btn_rec = QPushButton("Запись 8 с (до / после)")
        self.btn_rec.setCursor(Qt.PointingHandCursor)
        self.btn_rec.clicked.connect(self._record)
        v.addWidget(self.btn_rec)
        self.err_lbl = lbl("", "err")
        v.addWidget(self.err_lbl)
        v.addSpacing(4)

        self.chk_auto = QCheckBox("Автозапуск")
        self.chk_auto.setChecked(self._autostart_get())
        v.addWidget(self.chk_auto)

        self.tg_dn.toggled.connect(self._settings_changed)
        self.tg_auto.toggled.connect(self._settings_changed)
        self.thr.changed.connect(self._settings_changed)
        self.sl_gain.valueChanged.connect(self._settings_changed)
        self.sl_mon.valueChanged.connect(self._settings_changed)
        self.btn_test.clicked.connect(self._toggle_test)
        self.chk_auto.toggled.connect(self._autostart_set)
        self._refresh_labels()

    def _select(self, cb, name, default_idx):
        for k in range(cb.count()):
            if name and cb.itemText(k) == name:
                cb.setCurrentIndex(k)
                return
        for k in range(cb.count()):
            if cb.itemData(k) == default_idx:
                cb.setCurrentIndex(k)
                return

    def _select_out(self):
        name = self.cfg["out"]
        for k in range(self.cb_out.count()):
            if name and self.cb_out.itemText(k) == name:
                self.cb_out.setCurrentIndex(k)
                return
        if name == NO_OUT:
            return
        for k in range(self.cb_out.count()):
            if "CABLE Input" in self.cb_out.itemText(k):
                self.cb_out.setCurrentIndex(k)
                return
        self.cb_out.setCurrentIndex(0)


    def _tray(self):
        self.tray = QSystemTrayIcon(QIcon(res("icon.ico")), self)
        self.tray.setToolTip(APP_NAME)
        menu = QMenu()
        a_open = QAction("Открыть Bzz bzz", self)
        a_open.triggered.connect(self.show_window)
        self.a_dn = QAction("Шумоподавление", self, checkable=True)
        self.a_dn.setChecked(self.cfg["denoise"])
        self.a_dn.toggled.connect(self.tg_dn.setChecked)
        a_quit = QAction("Выход", self)
        a_quit.triggered.connect(self.quit_app)
        menu.addAction(a_open)
        menu.addAction(self.a_dn)
        menu.addSeparator()
        menu.addAction(a_quit)
        self.tray.setContextMenu(menu)
        self._menu = menu
        self.tray.activated.connect(
            lambda r: self.show_window() if r in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) else None)
        self.tray.show()

    def show_window(self):
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.raise_()
        self.activateWindow()

    def closeEvent(self, e):
        e.ignore()
        self.hide()

    def quit_app(self):
        self.engine.stop()
        self.tray.hide()
        QApplication.quit()


    def _refresh_labels(self):
        self.lb_gain.setText(f"Громкость микрофона  {self.sl_gain.value()}%")
        self.lb_mon.setText(f"Громкость прослушивания  {self.sl_mon.value()}%")
        self.engine_lbl.setText("Движок: " + self.engine.engine_name)

    def _apply_cfg_to_engine(self):
        e = self.engine
        e.denoise = self.tg_dn.isChecked()
        e.auto = self.tg_auto.isChecked()
        e.threshold_db = self.thr.value_db
        e.mic_gain = self.sl_gain.value() / 100.0
        e.monitor_gain = self.sl_mon.value() / 100.0
        self.thr.manual = not e.auto

    def _settings_changed(self, *_):
        self._apply_cfg_to_engine()
        self.a_dn.blockSignals(True)
        self.a_dn.setChecked(self.tg_dn.isChecked())
        self.a_dn.blockSignals(False)
        self.cfg.update(denoise=self.tg_dn.isChecked(), auto=self.tg_auto.isChecked(),
                        threshold=self.thr.value_db, gain=self.sl_gain.value(), mon_gain=self.sl_mon.value())
        self._save()
        self._refresh_labels()
        self.thr.update()

    def _devices_changed(self, *_):
        self.cfg.update(mic=self.cb_mic.currentText(), out=self.cb_out.currentText(), mon=self.cb_mon.currentText())
        self._save()
        self._start_engine()
        self._refresh_labels()

    def _start_engine(self):
        was = self.testing
        self.engine.start(self.cb_mic.currentData(), self.cb_out.currentData(), self.cb_mon.currentData())
        if was:
            self.engine.set_monitor(True)

    def _toggle_test(self):
        self.testing = not self.testing
        if self.testing and not self.engine.set_monitor(True):
            self.testing = False
        if not self.testing:
            self.engine.set_monitor(False)
        self.btn_test.setText("Остановить" if self.testing else "Проверка микрофона")
        self.btn_test.setObjectName("stop" if self.testing else "")
        self.btn_test.setStyleSheet("")
        self.btn_test.style().unpolish(self.btn_test)
        self.btn_test.style().polish(self.btn_test)

    def _record(self):
        self.btn_rec.setEnabled(False)
        self.btn_rec.setText("Запись…")
        self.engine.rec_start()
        QTimer.singleShot(8000, self._record_done)

    def _record_done(self):
        desk = os.path.join(os.path.expanduser("~"), "Desktop")
        if not os.path.isdir(desk):
            desk = os.path.expanduser("~")
        self.engine.rec_stop(os.path.join(desk, "BzzBzz_before.wav"),
                                  os.path.join(desk, "BzzBzz_after.wav"))
        self.btn_rec.setEnabled(True)
        self.btn_rec.setText("Запись 8 с (до / после)")

    def _tick(self):
        if not self.isVisible():
            return
        e = self.engine
        self.thr.set_live(e.level_db, e.gate_open)
        self.bar.set_level(e.level_db)
        self.err_lbl.setText(e.error)
        self.engine_lbl.setText("Движок: " + e.engine_name)


    RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

    def _autostart_get(self):
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.RUN_KEY) as k:
                winreg.QueryValueEx(k, "BzzBzz")
            return True
        except Exception:
            return False

    def _autostart_set(self, on):
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                if on:
                    if getattr(sys, "frozen", False):
                        cmd = f'"{sys.executable}" --tray'
                    else:
                        pyw = sys.executable.replace("python.exe", "pythonw.exe")
                        cmd = f'"{pyw}" "{os.path.abspath(__file__)}" --tray'
                    winreg.SetValueEx(k, "BzzBzz", 0, winreg.REG_SZ, cmd)
                else:
                    winreg.DeleteValue(k, "BzzBzz")
        except Exception:
            pass


def main():
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("bzzbzz.app")
    except Exception:
        pass
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    lock = QLockFile(os.path.join(tempfile.gettempdir(), "bzzbzz.lock"))
    if not lock.tryLock(100):
        return 0
    w = Main(tray_only="--tray" in sys.argv)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
