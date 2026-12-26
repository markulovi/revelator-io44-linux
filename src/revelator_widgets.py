import math

from PyQt6.QtWidgets import (
    QCheckBox, QWIDGETSIZE_MAX,
    QDial, QFrame, QHBoxLayout, QLabel, QPushButton,
    QSlider, QVBoxLayout, QWidget,
)
from PyQt6.QtGui import QPainterPath, QColor, QLinearGradient, QPainter, QPen, QRadialGradient
from PyQt6.QtCore import QPointF, QRectF, QSignalBlocker, Qt, QTimer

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
        self.title_label = lbl = QLabel(title)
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

    def set_dark_theme(self, enabled):
        bg = "#2b261d" if self.is_master else "#1b2028"
        border = "#d4a017" if self.is_master else "#28384a"
        title = "#ffd166" if self.is_master else "#f0f3f8"
        value = "#ffd166" if self.is_master else "#74c0fc"
        self.setStyleSheet(
            f"QFrame {{ background-color: {bg}; border: 1px solid {border}; border-radius: 5px; }}"
            if enabled else "")
        self.title_label.setStyleSheet(
            f"font-weight: bold; color: {title}; border: none;" if enabled else "")
        self.val_lbl.setStyleSheet(
            f"color: {value}; font-family: monospace; border: none;" if enabled else "")

    def _on_slide(self, raw_val: int):
        db = raw_val / 10.0
        self.val_lbl.setText("-∞ dB" if db <= -95.5 else f"{db:+.1f} dB")
        if not self.mute_btn.isChecked():
            self.on_change_cb(self.mix_id, self.key_id, db)

    def _on_mute(self, muted: bool):
        db = (-145.0 if self.is_master else -96.0) if muted else (self.slider.value() / 10.0)
        self.on_change_cb(self.mix_id, self.key_id, db)


class PhantomLedButton(QCheckBox):
    dark_theme = False

    def set_dark_theme(self, enabled):
        self.dark_theme = enabled
        if enabled:
            self.setFixedSize(42, 48)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setMinimumSize(0, 0)
            self.setMaximumSize(QWIDGETSIZE_MAX, QWIDGETSIZE_MAX)
            self.unsetCursor()
        self.update()

    def hitButton(self, pos):
        return self.rect().contains(pos) if self.dark_theme else super().hitButton(pos)

    def paintEvent(self, event):
        if not self.dark_theme:
            return super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = self.width()
        cx, cy, r = w / 2.0, 17.0, 10.0

        if self.isChecked():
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
        p.drawText(0, 32, w, 15, Qt.AlignmentFlag.AlignCenter, self.text())


class ResetDial(QDial):
    def __init__(self, default):
        super().__init__()
        self.default = default
        self.dark_theme = False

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


    def paintEvent(self, event):
        if not self.dark_theme:
            return super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        if not self.isEnabled():
            p.setOpacity(0.5)

        p.setPen(QColor("#9fb3c8"))
        f = p.font(); f.setPointSize(8); f.setBold(True); p.setFont(f)
        p.drawText(0, 0, w, 14, Qt.AlignmentFlag.AlignCenter, self.accessibleName())

        cx, cy, r = w / 2.0, 34.0, 16.0
        # Qt measures arcs in sixteenths of a degree. Sweep clockwise from 225° to -45°.
        pen_bg = QPen(QColor("#0c0e12"), 4.0)
        pen_bg.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen_bg)
        p.drawArc(int(cx - r), int(cy - r), int(2 * r), int(2 * r), 225 * 16, -270 * 16)

        ratio = (self.value() - self.minimum()) / max(1, (self.maximum() - self.minimum()))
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
        p.drawText(0, 54, w, 16, Qt.AlignmentFlag.AlignCenter, self.fmt_fn(self.value()) if self.isEnabled() else "—")

class StudioKnob(QWidget):
    def __init__(self, title, vmin, vmax, vdef, fmt_fn, on_change_cb):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.title_label = QLabel(title)
        layout.addWidget(self.title_label, alignment=Qt.AlignmentFlag.AlignCenter)
        self.dial = ResetDial(vdef)
        self.dial.setAccessibleName(title)
        self.dial.setRange(vmin, vmax)
        self.dial.setValue(vdef)
        self.dial.setFixedSize(48, 48)
        layout.addWidget(self.dial, alignment=Qt.AlignmentFlag.AlignCenter)
        self.dial.fmt_fn = fmt_fn
        self.readout = QLabel(fmt_fn(vdef))
        layout.addWidget(self.readout, alignment=Qt.AlignmentFlag.AlignCenter)
        self.dial.valueChanged.connect(lambda value: self.readout.setText(fmt_fn(value)))
        self.dial.valueChanged.connect(on_change_cb)

    def set_dark_theme(self, enabled, output=False):
        self.title_label.setVisible(not enabled)
        self.readout.setVisible(not enabled)
        self.dial.dark_theme = enabled
        self.dial.setStyleSheet("background-color: transparent;" if enabled else "")
        if enabled:
            width = max(100, self.fontMetrics().horizontalAdvance(self.dial.accessibleName()) + 10) if output else 56
            self.dial.setFixedSize(width, 70)
            self.dial.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.dial.setFixedSize(48, 48)
            self.dial.unsetCursor()
        self.dial.update()

    def isDragging(self):
        return self.dial.isSliderDown()

    def setValue(self, v, emit=False):
        if emit:
            self.dial.setValue(v)
        else:
            with QSignalBlocker(self.dial):
                self.dial.setValue(v)
            self.readout.setText(self.dial.fmt_fn(self.value()))

    def value(self):
        return self.dial.value()


def compressor_output(level, slope, knee, threshold, gain):
    """Steady-state dB estimate with a quadratic transition across the knee."""
    delta = level - threshold
    excess = max(0, delta)
    if abs(delta) < knee / 2:
        excess = (delta + knee / 2) ** 2 / (2 * knee)
    return level + gain - slope * excess


def gate_output(level, attenuation, expander, threshold):
    """Illustrate expansion at 2:1 since the device exposes no ratio."""
    if level >= threshold:
        return level
    return level + (max(attenuation, level - threshold) if expander else attenuation)


class DynamicsGraph(QWidget):
    def __init__(self):
        super().__init__()
        self.dark_theme = False
        self.setMinimumSize(215, 152)
        self.setAccessibleName(f"{self.name} input and output curve")
        self.setToolTip(
            "Dashed line = unity. Amber line = threshold.\n"
            "The live bar shows relative mixer input activity. "
            "It cannot be compared to the detector threshold in dB.\n"
            "Attack and release affect timing, not the steady-state curve."
        )
        self.params = None
        self.level = 0
        self.fx_enabled = True

    def set_dark_theme(self, enabled):
        self.dark_theme = enabled
        self.update()

    def set_curve(self, params):
        self.params = params
        self.update()

    def set_meter(self, level, enabled):
        if (level, enabled) != (self.level, self.fx_enabled):
            self.level, self.fx_enabled = level, enabled
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        background = QColor("#161a20") if self.dark_theme else palette.window().color()
        text = palette.windowText().color()
        accent = QColor("#80d5ff") if self.dark_theme else palette.highlight().color()
        amber = QColor("#ffc361" if background.lightness() < 128 else "#aa5800")
        grid = QColor(text)
        grid.setAlpha(38)
        muted = QColor(text)
        muted.setAlpha(155)
        if self.dark_theme:
            p.fillRect(self.rect(), background)
        font = self.font()
        font.setBold(False)
        font.setPixelSize(max(10, self.fontMetrics().height() * 3 // 4))
        p.setFont(font)
        fm = p.fontMetrics()
        line = fm.height()
        w, h = self.width(), self.height()
        left = fm.horizontalAdvance("-192") + 7
        box = QRectF(left, line + 7, w - left - 10, h - 3 * line - 13)
        params = self.params if self.fx_enabled else None

        span = self.output_max - self.output_min

        def point(db, out):
            return QPointF(box.right() + db * box.width() / self.input_span,
                           box.top() + (self.output_max - out) * box.height() / span)

        p.setPen(text)
        p.drawText(3, fm.ascent(), "Output (dB)")
        label = "Input (dB)"
        p.drawText(round(box.center().x() - fm.horizontalAdvance(label) / 2), h - fm.descent(), label)
        if params:
            # JaSt mixer meter positions have no verified detector dB calibration.
            bar = QRectF(w - 60, (line - 6) / 2, 55, 6)
            p.drawText(w - 65 - fm.horizontalAdvance("Live"), fm.ascent(), "Live")
            p.fillRect(bar, grid)
            bar.setWidth(bar.width() * self.level)
            p.fillRect(bar, accent)
        else:
            p.drawText(w - fm.horizontalAdvance("Bypass") - 4, fm.ascent(), "Bypass")
        for db in range(self.output_min, self.output_max + 1, self.tick):
            pos = point(db, db)
            p.setPen(grid)
            p.drawLine(point(-self.input_span, db), point(0, db))
            if -self.input_span <= db <= 0:
                p.drawLine(point(db, self.output_min), point(db, self.output_max))
            p.setPen(text)
            width = fm.horizontalAdvance(str(db))
            if span / self.tick * (line - 1) <= box.height() or (db - self.output_max) % (2 * self.tick) == 0 or db == self.output_min:
                p.drawText(left - width - 5, round(pos.y()) + fm.ascent() // 2, str(db))
            if -self.input_span <= db <= 0:
                p.drawText(round(pos.x() - width / 2), h - line - fm.descent(), str(db))

        p.setClipRect(box.adjusted(-1, -1, 1, 1))
        p.setPen(QPen(muted, 1, Qt.PenStyle.DashLine))
        p.drawLine(point(-self.input_span, -self.input_span), point(0, 0))
        if params:
            threshold = params[2]
            p.setPen(QPen(amber, 1, Qt.PenStyle.DashLine))
            p.drawLine(point(threshold, self.output_min), point(threshold, self.output_max))

        def curve(db):
            return point(db, self.output(db, *params) if params else db)

        path = self.curve_path(curve, point, params)
        p.setPen(QPen(accent if params else muted, 2.3))
        p.drawPath(path)


class CompressorGraph(DynamicsGraph):
    name = "Compressor"
    output = staticmethod(compressor_output)
    input_span = 60
    output_min, output_max = -60, 12
    tick = 12

    def curve_path(self, curve, point, params):
        path = QPainterPath(curve(-self.input_span))
        for i in range(1, 241):
            path.lineTo(curve(self.input_span * (i / 240 - 1)))
        return path


class GateGraph(DynamicsGraph):
    name = "Gate"
    output = staticmethod(gate_output)
    input_span = 120
    output_min, output_max = -192, 0
    tick = 24

    def __init__(self):
        super().__init__()
        self.setToolTip(self.toolTip() + "\nExpander preview assumes a 2:1 ratio.")

    def curve_path(self, curve, point, params):
        path = QPainterPath(curve(-self.input_span))
        if params:
            attenuation, expander, threshold = params
            if expander:
                bend = max(-self.input_span, threshold + attenuation)
                path.lineTo(curve(bend))
            else:
                path.lineTo(point(threshold, threshold + attenuation))
            path.lineTo(curve(threshold))
        path.lineTo(curve(0))
        return path
