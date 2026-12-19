from PyQt6.QtWidgets import QWidget, QSlider, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton
from PyQt6.QtGui import QPainter, QColor, QLinearGradient
from PyQt6.QtCore import Qt, QTimer

class ResetSlider(QSlider):
    def __init__(self, orientation, default_val: int = 0):
        super().__init__(orientation)
        self.default_val = default_val

    def mouseDoubleClickEvent(self, event):
        self.setValue(self.default_val)
        event.accept()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta != 0:
            step = 1 if delta > 0 else -1
            self.setValue(self.value() + step)
            event.accept()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta != 0:
            step = 1 if delta > 0 else -1
            self.setValue(self.value() + step)
            event.accept()

class SmoothBallisticMeter(QWidget):
    def __init__(self, stereo: bool = True):
        super().__init__()
        self.stereo = stereo
        self.setFixedWidth(18 if stereo else 11)
        self.setMinimumHeight(165)
        self.cur_l = 0.0
        self.cur_r = 0.0
        self.peak_l = 0.0
        self.peak_r = 0.0
        self.hold_l = 0
        self.hold_r = 0
        self.peak_light = QTimer(self)
        self.peak_light.setSingleShot(True)
        self.peak_light.setInterval(1500)
        self.peak_light.timeout.connect(self.update)

    def push_levels(self, target_l: float, target_r: float):
        if target_l >= 1.0 or (self.stereo and target_r >= 1.0):
            self.peak_light.start()
        tl = max(0.0, min(1.0, target_l ** 0.55))
        tr = max(0.0, min(1.0, target_r ** 0.55))
        # Rise immediately and decay by a fixed amount per GUI update.
        self.cur_l = tl if tl >= self.cur_l else max(0.0, self.cur_l - 0.032)
        self.cur_r = tr if tr >= self.cur_r else max(0.0, self.cur_r - 0.032)

        if self.cur_l >= self.peak_l:
            self.peak_l = self.cur_l
            self.hold_l = 28
        elif self.hold_l > 0:
            self.hold_l -= 1
        else:
            self.peak_l = max(0.0, self.peak_l - 0.015)

        if self.cur_r >= self.peak_r:
            self.peak_r = self.cur_r
            self.hold_r = 28
        elif self.hold_r > 0:
            self.hold_r -= 1
        else:
            self.peak_r = max(0.0, self.peak_r - 0.015)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#0d0f13"))

        if self.peak_light.isActive():
            p.fillRect(1, 1, w - 2, 4, QColor("#ff3939"))

        # Leave a gap between the peak light and the white peak-hold marks.
        p.translate(0, 7)
        h -= 7
        grad = QLinearGradient(0, h, 0, 0)
        grad.setColorAt(0.0, QColor("#2ecc71"))
        grad.setColorAt(0.72, QColor("#f1c40f"))
        grad.setColorAt(0.95, QColor("#e74c3c"))

        def draw_bar(x: int, bw: int, val: float, pk: float):
            bh = int(val * (h - 2))
            if bh > 0:
                p.fillRect(x, h - 1 - bh, bw, bh, grad)
            if pk > 0.02:
                py = max(1, min(h - 3, h - 1 - int(pk * (h - 2))))
                p.fillRect(x, py, bw, 2, QColor("#ffffff"))

        if self.stereo:
            bw = (w - 4) // 2
            draw_bar(1, bw, self.cur_l, self.peak_l)
            draw_bar(w - 1 - bw, bw, self.cur_r, self.peak_r)
        else:
            draw_bar(1, w - 2, self.cur_l, self.peak_l)

class ChannelStrip(QFrame):
    def __init__(self, title: str, key_id: int, mix_id: int, on_change_cb, stereo: bool = True, is_master: bool = False):
        super().__init__()
        self.key_id, self.mix_id, self.on_change_cb = key_id, mix_id, on_change_cb
        self.is_master = is_master
        bg = "#2b261d" if is_master else "#1b2028"
        brd = "#d4a017" if is_master else "#28384a"
        tcol = "#ffd166" if is_master else "#f0f3f8"
        self.setStyleSheet(f"QFrame {{ background-color: {bg}; border: 1px solid {brd}; border-radius: 5px; }}")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 8, 6, 8)
        lbl = QLabel(title)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet(f"font-weight: bold; color: {tcol}; border: none;")
        layout.addWidget(lbl)
        layout.setSpacing(3)

        self.val_lbl = QLabel("0.0 dB")
        self.val_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.val_lbl.setStyleSheet(f"color: {'#ffd166' if is_master else '#74c0fc'}; font-family: monospace; border: none;")
        layout.addWidget(self.val_lbl)

        self.fader_row = QHBoxLayout()
        self.slider = ResetSlider(Qt.Orientation.Vertical, default_val=0)
        self.slider.setRange(-960, 60 if is_master else 100)
        self.slider.setValue(0)
        self.slider.setMinimumHeight(165)
        self.slider.valueChanged.connect(self._on_slide)
        self.fader_row.addWidget(self.slider)

        self.meter = SmoothBallisticMeter(stereo=stereo)
        self.fader_row.addWidget(self.meter)
        layout.addLayout(self.fader_row, 1)

        self.mute_btn = QPushButton("MUTE")
        self.mute_btn.setCheckable(True)
        self.mute_btn.toggled.connect(self._on_mute)
        layout.addWidget(self.mute_btn)

    def _on_slide(self, raw_val: int):
        db = raw_val / 10.0
        self.val_lbl.setText("-∞ dB" if db <= -95.5 else f"{db:+.1f} dB")
        if not self.mute_btn.isChecked():
            self.on_change_cb(self.mix_id, self.key_id, db)

    def _on_mute(self, muted: bool):
        db = (-145.0 if self.is_master else -96.0) if muted else (self.slider.value() / 10.0)
        self.on_change_cb(self.mix_id, self.key_id, db)

import math
from PyQt6.QtGui import QPen

class StudioKnob(QWidget):
    def __init__(self, title: str, vmin: int, vmax: int, vdef: int, fmt_fn, on_change_cb):
        super().__init__()
        self.title = title
        self.vmin = vmin
        self.vmax = vmax
        self.vdef = vdef
        self.val = vdef
        self.fmt_fn = fmt_fn
        self.on_change = on_change_cb
        self._drag_y = None
        self._drag_start_val = vdef
        self.setFixedSize(56, 70)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def isDragging(self):
        return self._drag_y is not None

    def changeEvent(self, event):
        if not self.isEnabled():
            self._drag_y = None
        super().changeEvent(event)

    def setValue(self, v: int, emit: bool = False):
        v = max(self.vmin, min(self.vmax, int(v)))
        if v != self.val:
            self.val = v
            self.update()
            if emit and self.on_change:
                self.on_change(self.val)

    def value(self) -> int:
        return self.val

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_y = event.position().y()
            self._drag_start_val = self.val
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_y is not None:
            dy = self._drag_y - event.position().y()
            span = self.vmax - self.vmin
            delta = int(round((dy / 130.0) * span))
            self.setValue(self._drag_start_val + delta, emit=True)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_y = None

    def mouseDoubleClickEvent(self, event):
        self.setValue(self.vdef, emit=True)
        event.accept()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta != 0:
            step = 1 if delta > 0 else -1
            self.setValue(self.val + step, emit=True)
            event.accept()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        if not self.isEnabled():
            p.setOpacity(0.5)

        p.setPen(QColor("#9fb3c8"))
        f = p.font(); f.setPointSize(8); f.setBold(True); p.setFont(f)
        p.drawText(0, 0, w, 14, Qt.AlignmentFlag.AlignCenter, self.title)

        cx, cy, r = w / 2.0, 34.0, 16.0
        # Qt measures arcs in sixteenths of a degree. Sweep clockwise from 225° to -45°.
        pen_bg = QPen(QColor("#0c0e12"), 4.0)
        pen_bg.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen_bg)
        p.drawArc(int(cx - r), int(cy - r), int(2 * r), int(2 * r), 225 * 16, -270 * 16)

        ratio = (self.val - self.vmin) / max(1, (self.vmax - self.vmin))
        pen_fg = QPen(QColor("#339af0"), 4.0)
        pen_fg.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen_fg)
        p.drawArc(int(cx - r), int(cy - r), int(2 * r), int(2 * r), 225 * 16, int(-270 * 16 * ratio))

        # Knob body
        p.setPen(QPen(QColor("#2c3c4f"), 1.5))
        p.setBrush(QColor("#1e242d"))
        p.drawEllipse(int(cx - 11), int(cy - 11), 22, 22)

        # Invert the sine term because screen coordinates increase downward.
        ang = math.radians(225.0 - 270.0 * ratio)
        p.setPen(QPen(QColor("#ffffff"), 2.0))
        p.drawLine(int(cx + 5 * math.cos(ang)), int(cy - 5 * math.sin(ang)), int(cx + 10 * math.cos(ang)), int(cy - 10 * math.sin(ang)))

        p.setPen(QColor("#74c0fc"))
        f.setBold(False); p.setFont(f)
        p.drawText(0, 54, w, 16, Qt.AlignmentFlag.AlignCenter, self.fmt_fn(self.val) if self.isEnabled() else "—")

from PyQt6.QtGui import QRadialGradient
from PyQt6.QtCore import pyqtSignal

class PhantomLedButton(QWidget):
    toggled = pyqtSignal(bool)

    def __init__(self, text: str = "+48V"):
        super().__init__()
        self.text = text
        self._checked = False
        self.setFixedSize(42, 48)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, val: bool):
        val = bool(val)
        if self._checked != val:
            self._checked = val
            self.update()
            self.toggled.emit(self._checked)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setChecked(not self._checked)
            event.accept()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = self.width()
        cx, cy, r = w / 2.0, 17.0, 10.0

        if self._checked:
            # Translucent outer glow
            glow = QRadialGradient(cx, cy, r * 1.7)
            glow.setColorAt(0.0, QColor(255, 55, 60, 140))
            glow.setColorAt(0.6, QColor(235, 35, 40, 65))
            glow.setColorAt(1.0, QColor(235, 35, 40, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow)
            p.drawEllipse(int(cx - r * 1.7), int(cy - r * 1.7), int(r * 3.4), int(r * 3.4))

            # Radial gradient for the illuminated red lens
            lens = QRadialGradient(cx - 3, cy - 3, r * 1.2)
            lens.setColorAt(0.0, QColor(255, 165, 165, 240))
            lens.setColorAt(0.35, QColor(240, 45, 50, 225))
            lens.setColorAt(1.0, QColor(140, 15, 20, 235))
            p.setPen(QPen(QColor(255, 130, 135, 220), 1.3))
            p.setBrush(lens)
            p.drawEllipse(int(cx - r), int(cy - r), int(2 * r), int(2 * r))

            # Glossy highlight along the top edge
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 115))
            p.drawEllipse(int(cx - 5), int(cy - 7), 7, 4)
            p.setPen(QColor("#ff8787"))
        else:
            # Smoked glass when unlit
            lens = QRadialGradient(cx - 2, cy - 2, r * 1.2)
            lens.setColorAt(0.0, QColor(75, 32, 35, 210))
            lens.setColorAt(1.0, QColor(26, 13, 15, 230))
            p.setPen(QPen(QColor("#4a2528"), 1.3))
            p.setBrush(lens)
            p.drawEllipse(int(cx - r), int(cy - r), int(2 * r), int(2 * r))
            p.setPen(QColor("#8fa3b8"))

        f = p.font(); f.setPointSize(8); f.setBold(True); p.setFont(f)
        p.drawText(0, 32, w, 15, Qt.AlignmentFlag.AlignCenter, self.text)
