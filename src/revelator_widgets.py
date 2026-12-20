from PyQt6.QtWidgets import (
    QDial, QFrame, QHBoxLayout, QLabel, QPushButton,
    QSlider, QVBoxLayout, QWidget,
)
from PyQt6.QtGui import QColor, QLinearGradient, QPainter
from PyQt6.QtCore import QSignalBlocker, Qt, QTimer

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

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 8, 6, 8)
        lbl = QLabel(title)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(lbl)
        layout.setSpacing(3)

        self.val_lbl = QLabel("0.0 dB")
        self.val_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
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

        self.mute_btn = QPushButton("Mute")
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


class ResetDial(QDial):
    def __init__(self, default):
        super().__init__()
        self.default = default

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        self._drag_y = event.globalPosition().y()
        self._drag_value = self.value()
        self.setSliderDown(True)
        event.accept()

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            dy = self._drag_y - event.globalPosition().y()
            span = self.maximum() - self.minimum()
            self.setValue(self._drag_value + round(dy * span / 130))
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(False)
            event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(False)
            self.setValue(self.default)
            event.accept()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            self.setValue(self.value() + (1 if delta > 0 else -1))
            event.accept()


class StudioKnob(QWidget):
    def __init__(self, title, vmin, vmax, vdef, fmt_fn, on_change_cb):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(QLabel(title), alignment=Qt.AlignmentFlag.AlignCenter)
        self.dial = ResetDial(vdef)
        self.dial.setAccessibleName(title)
        self.dial.setRange(vmin, vmax)
        self.dial.setValue(vdef)
        self.dial.setFixedSize(48, 48)
        layout.addWidget(self.dial, alignment=Qt.AlignmentFlag.AlignCenter)
        self.fmt_fn = fmt_fn
        self.readout = QLabel(fmt_fn(vdef))
        layout.addWidget(self.readout, alignment=Qt.AlignmentFlag.AlignCenter)
        self.dial.valueChanged.connect(lambda value: self.readout.setText(fmt_fn(value)))
        self.dial.valueChanged.connect(on_change_cb)

    def isDragging(self):
        return self.dial.isSliderDown()

    def setValue(self, v, emit=False):
        if emit:
            self.dial.setValue(v)
        else:
            with QSignalBlocker(self.dial):
                self.dial.setValue(v)
            self.readout.setText(self.fmt_fn(self.value()))

    def value(self):
        return self.dial.value()
