import math
from datetime import datetime
from pathlib import Path
from revelator_library import ChannelLibrary, CHANNELS, validate, write_json
import sys, os, json, struct
from PyQt6.QtWidgets import (
    QDialogButtonBox, QFormLayout, QLineEdit, QMenu,
    QDialog, QFileDialog, QListWidget, QMessageBox, QSplitter, QScrollArea,
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QTabWidget, QGroupBox, QComboBox, QInputDialog, QFrame, QRadioButton, QButtonGroup
)
from PyQt6.QtCore import Qt, QTimer, QSignalBlocker, QSettings, qVersion
from PyQt6.QtGui import QActionGroup, QIcon
from revelator_presets import (SLOTS, read_button, read_slot, slot_label, slot_location, user_slots,
                               assign_button, store_preset, prepare_preset)
from revelator_usb import RevelatorIO44
from revelator_volume import VolumeService
from revelator_theme import DARK_STYLE, FAT_CHANNEL_STYLE, REDUCTION_STYLE
from revelator_widgets import ResetSlider, ChannelStrip, StudioKnob, PhantomLedButton
from revelator_fatchannel import FatChannelPanel, channel_packets
from revelator_dsp import build_reverb_payload

class RevelatorMainWindow(QMainWindow):
    # (display name, input_id, stereo)
    CHANNELS = [
        ("Mic 1", 3, False), ("Mic 2", 4, False), ("Line 3/4", 6, True),
        ("Playback", 0, True), ("Virtual A", 1, True), ("Virtual B", 2, True), ("Reverb Return", 5, True)
    ]
    BUSES = [("Main Out (Line 1/2)", 0), ("Stream Mix A", 1), ("Stream Mix B", 2)]

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Revelator IO 44 — Hardware & DSP Control")
        # The installer places the icon beside this module. Source runs use assets/.
        module_dir = Path(__file__).resolve().parent
        icon = module_dir / "revelator_icon.png"
        if not icon.is_file():
            icon = module_dir.parent / "assets" / icon.name
        self.setWindowIcon(QIcon(str(icon)))
        available = self.screen().availableGeometry()
        self.resize(min(1420, available.width()), min(920, available.height() - 48))
        self.hw = RevelatorIO44()
        self.last_state_path = os.path.join(self.hw.config_dir, "last_state.json")
        self.strips: dict[tuple[int, int], ChannelStrip] = {}
        self.library = ChannelLibrary(self.hw.config_dir)
        for error in self.library.migrate():
            print(f"Preset migration failed: {error}", file=sys.stderr)
        self.bank = {}
        self.overrides = {}
        self.scanned_channels = set()
        self.scanning_channel = None
        self.scan_timer = QTimer(self)
        self.scan_timer.timeout.connect(self._scan_slot)
        self.masters: dict[int, ChannelStrip] = {}
        self.rev_sliders: dict[int, ResetSlider] = {}

        self._device_session = False
        self._restoring_mixer = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self._save_last_state)

        self.preferences = QSettings(os.path.join(self.hw.config_dir, "ui.ini"), QSettings.Format.IniFormat)
        self._build_ui()
        self._refresh_presets()
        self._connect_device(initial=True)

        # Update meter decay every 16 ms, independently of USB polling.
        self.meter_timer = QTimer(self)
        self.meter_timer.timeout.connect(self._update_meters)
        self.meter_timer.start(16)

    def _schedule_save(self):
        self._save_timer.start(400)

    def _build_ui(self):
        root = QWidget(); self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)

        self.status_style = ""
        self.status_lbl = QLabel("Status: Disconnected")
        self.status_lbl.setWordWrap(True)
        self.reconnect_btn = QPushButton("Reconnect USB")
        self.reconnect_btn.clicked.connect(lambda: self._connect_device())

        self.sidebar_split = QSplitter(Qt.Orientation.Horizontal)
        left = QVBoxLayout()

        self.gain_knobs = {}
        self.rev_knobs = {}
        self.pan_knobs = {}
        self.fat_btns = {}
        self.mic_presets = {}
        self.selectors = {}
        self.button_presets = {}
        self.displayed_slots = {}

        self.input_controls = {}
        ch_configs = [
            ("Mic 1 (XMAX-L)", 0, 3, 600, 240, True),
            ("Mic 2 (Headset)", 1, 4, 250, 140, False),
            ("Line In 3/4 (Stereo)", 2, 6, 240, 0, False),
        ]
        for title, hw_ch, in_id, gmax, gdef, has_48v in ch_configs:
            gb = QGroupBox(title)
            gl = QVBoxLayout(gb)
            gl.setSpacing(4)

            controls = QWidget()
            controls.setObjectName("inputControls")
            self.input_controls[in_id] = controls
            controls.setToolTip("Shared across all mixes")
            panel = QVBoxLayout(controls)
            panel.setContentsMargins(0, 0, 0, 0)
            panel.setSpacing(2)
            gk = StudioKnob(
                "Gain", 0, gmax, gdef,
                lambda v: f"+{v/10:.1f} dB",
                lambda v, c=hw_ch: (self._safe(lambda: self.hw.set_mic_gain(c, v/10)), self._schedule_save())
            )
            rk = StudioKnob(
                "Reverb", -960, 60, -960,
                lambda v: "-∞ dB" if v <= -955 else f"{v/10:+.1f} dB",
                lambda v, i=in_id: (self._safe(lambda: self.hw.set_reverb_send(i, v/10)), self._schedule_save())
            )
            self.gain_knobs[hw_ch] = gk
            self.rev_knobs[in_id] = rk
            rk.setToolTip("Reverb send for all mixes")
            self.pan_knobs[hw_ch] = StudioKnob(
                "Pan", 0, 100, 50, self._fmt_pan,
                lambda v, c=hw_ch: self._on_pan(c, v)
            )
            for knob in (gk, rk, self.pan_knobs[hw_ch]):
                panel.addWidget(knob, alignment=Qt.AlignmentFlag.AlignHCenter)
            if has_48v:
                self.b48_1 = PhantomLedButton("+48V")
                self.b48_1.toggled.connect(lambda v: (self._safe(lambda: self.hw.set_phantom_48v(0, v)), self._schedule_save()))
                panel.addWidget(self.b48_1, alignment=Qt.AlignmentFlag.AlignHCenter)
            panel.addStretch()

            fb = QPushButton("FX On")
            fb.setObjectName("fatBtn")
            fb.setToolTip("Click to bypass or enable Fat Channel processing")
            fb.setCheckable(True)
            fb.setChecked(True)
            fb.toggled.connect(lambda v, btn=fb: btn.setText("FX On" if v else "FX Off"))
            fb.toggled.connect(lambda v, c=hw_ch: (self._safe(lambda: self.hw.set_fat_channel_enabled(c, v)), self._schedule_save()))
            self.fat_btns[hw_ch] = fb
            row = QHBoxLayout()
            combo = QComboBox()
            combo.setMinimumWidth(128)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setPlaceholderText("Channel Preset")
            combo.setToolTip("Choose a preset for this input only")
            self.selectors[hw_ch] = combo
            if hw_ch < 2:
                for pos in range(2):
                    combo.addItem(f"Button {pos + 1}", hw_ch * 2 + pos)
                self.mic_presets[hw_ch] = combo
            combo.activated.connect(lambda index, c=hw_ch: self._choose_preset(c, index))
            gl.addWidget(combo)
            save = QPushButton("Save As")
            save_menu = QMenu(save)
            save_menu.addAction("Save Local Preset", lambda checked=False, c=hw_ch: self._save_preset(c))
            save_menu.addAction("Load Local Preset", lambda checked=False, c=hw_ch: self._open_channel(c))
            save_menu.addAction("Export Device Preset", self._device_presets)
            save.setMenu(save_menu)
            row.addWidget(save)
            if hw_ch < 2:
                store = QPushButton("Store")
                store.setToolTip("Store this preset in a device user slot")
                store.clicked.connect(lambda _, c=hw_ch: self._write_channel(c, False))
                row.addWidget(store)
                assign = QPushButton("Assign")
                assign.setToolTip("Assign this preset to a front-panel button")
                assign.clicked.connect(lambda _, c=hw_ch: self._write_channel(c, True))
                row.addWidget(assign)
            row.addWidget(fb)
            gl.addLayout(row)
            left.addWidget(gb)

        gp = QGroupBox("Output Monitoring")
        outputs = QVBoxLayout(gp)
        knobs = QHBoxLayout()
        outputs.addLayout(knobs)
        self._blend_percent = None
        self.output_controls = []
        for name, minimum, setter in [
            ("Monitor", 0, self.hw.set_monitor_volume),
            ("Headphones", 0, self.hw.set_phones_volume),
            ("Mic ↔ Playback", -100, self._set_monitor_blend),
        ]:
            knob = StudioKnob(
                name, minimum, 100, 0, lambda v: f"{v}%",
                lambda v, fn=setter: self._safe(lambda: fn(v / 100))
            )
            knob.setAccessibleName(name)
            knob.setEnabled(False)
            knobs.addWidget(knob, 1, alignment=Qt.AlignmentFlag.AlignHCenter)
            self.output_controls.append(knob)
        self.blend_knob = self.output_controls[2]
        outputs.addWidget(QLabel("Headset Monitor Source:"))
        self.ph_src_group = QButtonGroup(self)
        self.ph_radios = {}
        for r_lbl, r_id in [("Main Out (Line 1/2)", 0), ("Stream Mix A", 1), ("Stream Mix B", 2)]:
            rb = QRadioButton(r_lbl)
            if r_id == 0:
                rb.setChecked(True)
            self.ph_src_group.addButton(rb, r_id)
            self.ph_radios[r_id] = rb
            outputs.addWidget(rb)
        self.ph_src_group.idClicked.connect(lambda rid: (self._safe(lambda: self.hw.set_phones_source(rid)), self._schedule_save()))


        left.addWidget(gp)
        left.addWidget(self.status_lbl)
        self.preset_warning = QLabel()
        self.preset_warning.setWordWrap(True)
        self.preset_warning.hide()
        left.addWidget(self.preset_warning)
        left.addWidget(self.reconnect_btn)
        left.addStretch()
        inputs = QWidget()
        left.setContentsMargins(0, 0, 0, 0)
        inputs.setLayout(left)
        sidebar = QScrollArea()
        sidebar.setFrameShape(QFrame.Shape.NoFrame)
        sidebar.setWidgetResizable(True)
        sidebar.setWidget(inputs)
        self.sidebar_scroll = sidebar
        sidebar_panel = QWidget()
        column = QVBoxLayout(sidebar_panel)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(sidebar, 1)
        self.menu_button = QPushButton("Menu")
        menu = QMenu(self.menu_button)
        styling = menu.addAction("Custom Dark Theme")
        styling.setCheckable(True)
        styling.setChecked(self.preferences.value("custom_theme", False, type=bool))
        styling.toggled.connect(self._toggle_theme)
        startup = menu.addMenu("Startup")
        group = QActionGroup(startup)
        restore = self.preferences.value("restore_session", True, type=bool)
        for label, use_app in (("Load from Device", False), ("Apply Last App Settings", True)):
            action = startup.addAction(label)
            group.addAction(action)
            action.setCheckable(True)
            action.setChecked(restore == use_app)
            action.triggered.connect(lambda checked, value=use_app: self._set_startup(value))
        menu.addSeparator()
        menu.addAction("Reconnect USB", lambda: self._connect_device())
        self.menu_button.setMenu(menu)
        column.addWidget(self.menu_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.sidebar_split.addWidget(sidebar_panel)

        self.tabs = QTabWidget()
        for bname, bid in self.BUSES:
            tab = QWidget(); tl = QHBoxLayout(tab)
            for cname, cid, is_st in self.CHANNELS:
                st = ChannelStrip(cname, cid, bid, self._on_strip_change, stereo=is_st, is_master=False)
                self.strips[(cid, bid)] = st
                tl.addWidget(st)
            sep = QFrame(); sep.setFrameShape(QFrame.Shape.VLine)
            sep.setObjectName("masterSeparator")
            tl.addWidget(sep)
            mst = ChannelStrip("Master Out", bid, bid, self._on_master_change, stereo=True, is_master=True)
            self.masters[bid] = mst
            tl.addWidget(mst)
            self.tabs.addTab(tab, bname)

        self.tabs.currentChanged.connect(self._show_input_controls)
        self._show_input_controls(self.tabs.currentIndex())

        self.fc_panel = FatChannelPanel(
            lambda payload: self._safe(lambda: self.hw.send_raw_payload(payload)),
            self._channel_edited
        )
        self.fc_panel.warning_changed.connect(self._show_preset_warning)
        g_rev_m = QGroupBox("Master Reverb DSP")
        lrm = QVBoxLayout(g_rev_m)
        self.rev_ctrl = {}
        for rkey, rmin, rmax, rdef, rfmt in [
            ("decay", 10, 98, 65, lambda v: f"Room Size / Decay: {v}%"),
            ("predelay", 0, 200, 50, lambda v: f"Pre-Delay: {v} ms"),
        ]:
            row = QHBoxLayout()
            lbl = QLabel(rfmt(rdef)); lbl.setMinimumWidth(165)
            sl = ResetSlider(Qt.Orientation.Horizontal, default_val=rdef)
            sl.setRange(rmin, rmax); sl.setValue(rdef)
            sl.valueChanged.connect(lambda v, l=lbl, fn=rfmt: (l.setText(fn(v)), self._push_reverb_params()))
            self.rev_ctrl[rkey] = (sl, lbl, rfmt)
            row.addWidget(lbl); row.addWidget(sl)
            lrm.addLayout(row)
        self.fc_panel.output_page.addWidget(g_rev_m, 1)
        self.mixer_split = QSplitter(Qt.Orientation.Vertical)
        for splitter in (self.sidebar_split, self.mixer_split):
            splitter.setChildrenCollapsible(False)
        self.fc_panel.setMinimumHeight(190)
        mixer_scroll = QScrollArea()
        mixer_scroll.setWidgetResizable(True)
        mixer_scroll.setWidget(self.tabs)
        self.mixer_split.addWidget(mixer_scroll)
        self.mixer_split.addWidget(self.fc_panel)
        self.mixer_split.setSizes([435, 420])
        self.sidebar_split.addWidget(self.mixer_split)
        main_layout.addWidget(self.sidebar_split, 1)
        self._apply_theme(styling.isChecked())
        self.sidebar_split.setSizes([350, 1050])

    def _set_status(self, message, color="#ff6b6b", bold=False):
        self.status_style = ("font-weight: bold; " if bold else "") + f"color: {color};"
        self.status_lbl.setStyleSheet(self.status_style if self.styleSheet() else "")
        self.status_lbl.setText(message)

    def _set_startup(self, restore):
        self.preferences.setValue("restore_session", restore)
        self.preferences.sync()

    def _toggle_theme(self, enabled):
        self._apply_theme(enabled)
        self.preferences.setValue("custom_theme", enabled)
        self.preferences.sync()

    def _apply_theme(self, enabled):
        self.setStyleSheet(DARK_STYLE if enabled else "")
        self.fc_panel.setStyleSheet(FAT_CHANNEL_STYLE if enabled else "")
        for graph in (self.fc_panel.graph, self.fc_panel.gate_graph):
            graph.set_dark_theme(enabled)
        self.fc_panel.reduction.setStyleSheet(REDUCTION_STYLE if enabled else "")
        self.status_lbl.setStyleSheet(self.status_style if enabled else "")
        self.preset_warning.setStyleSheet("color: #ffc361" if enabled else "")
        for separator in self.findChildren(QFrame, "masterSeparator"):
            separator.setStyleSheet("color: #3a404c;" if enabled else "")
        for strip in (*self.strips.values(), *self.masters.values()):
            strip.set_dark_theme(enabled)
        for knob in self.findChildren(StudioKnob):
            knob.set_dark_theme(enabled, knob in self.output_controls)
        self.b48_1.set_dark_theme(enabled)
        scroll = self.sidebar_scroll
        scroll.setMinimumWidth(scroll.widget().minimumSizeHint().width() +
                               scroll.verticalScrollBar().sizeHint().width())

    def _show_input_controls(self, index):
        # Each physical input has one set of controls shared by every bus.
        bus = self.BUSES[index][1]
        for cid, controls in self.input_controls.items():
            strip = self.strips[cid, bus]
            controls.setParent(strip)
            strip.fader_row.insertWidget(0, controls)
            controls.show()

    def _safe(self, fn):
        try:
            fn()
        except Exception as e:
            self._set_status(f"Status: {e}", bold=True)

    @staticmethod
    def _fmt_pan(v: int) -> str:
        if v == 50: return "C"
        return f"L {50-v}%" if v < 50 else f"R {v-50}%"

    def _on_pan(self, ch: int, v: int):
        self._safe(lambda: self.hw.set_channel_pan(ch, v / 100.0))
        self._schedule_save()

    def _push_reverb_params(self):
        dec = self.rev_ctrl["decay"][0].value() / 100.0
        pre = self.rev_ctrl["predelay"][0].value()
        self._safe(lambda: self.hw.send_raw_payload(build_reverb_payload(True, 1, dec, pre, 175.0)))
        self._schedule_save()

    def _send_strip(self, mix_id, input_id):
        # Wait for the device blend before restoring these two sends.
        if mix_id == 0 and input_id in (0, 3) and self._blend_percent is None:
            return
        strip = self.strips[input_id, mix_id]
        master = self.masters[mix_id]
        # Both faders use tenths of a dB. Fold the master into each send before applying the blend.
        db = (strip.slider.value() + master.slider.value()) / 10
        if (strip.mute_btn.isChecked() or master.mute_btn.isChecked()
                or min(strip.slider.value(), master.slider.value()) <= -955):
            db = -96.0
        elif mix_id == 0 and input_id in (0, 3):
            # Keep both faders at their chosen levels in the center.
            attenuation = self._blend_percent if input_id == 3 else -self._blend_percent
            if attenuation >= 100:
                db = -96.0
            elif attenuation > 0:
                db += 20 * math.log10(1 - attenuation / 100)
        self._safe(lambda: self.hw.set_mixer_send(mix_id, input_id, max(-96, min(10, db))))

    def _sync_blend(self, percent):
        if not self.hw.connected or percent == self._blend_percent:
            return
        self._blend_percent = percent
        # Attenuate the outgoing side before bringing up the other.
        for channel in ((3, 0) if percent > 0 else (0, 3)):
            self._send_strip(0, channel)

    def _on_strip_change(self, mix_id: int, input_id: int, db: float):
        if self._restoring_mixer:
            return
        self._send_strip(mix_id, input_id)
        self._schedule_save()

    def _on_master_change(self, mix_id: int, _key: int, db: float):
        if self._restoring_mixer:
            return
        for cid, bid in self.strips:
            if bid == mix_id:
                self._send_strip(bid, cid)
        self._schedule_save()

    def _connect_device(self, initial: bool = False):
        if not initial and self._save_timer.isActive():
            self._save_timer.stop()
            self._save_last_state()
        self.scan_timer.stop()
        self.scanned_channels.clear()
        self.scanning_channel = None
        self.bank.clear()
        self.overrides.clear()
        self._blend_percent = None
        restore = self.preferences.value("restore_session", True, type=bool)
        ok, msg = self.hw.connect(auto_init=restore)
        self._set_status(f"Status: {msg}", "#3ddc84" if ok else "#ff6b6b", bold=True)
        self.reconnect_btn.setVisible(not ok)
        if initial or ok:
            self._device_session = not restore or not ok
        if ok:
            self._read_button_presets()
            if restore and os.path.exists(self.last_state_path):
                with open(self.last_state_path) as saved:
                    self._apply_state_dict(json.load(saved))
            else:
                self.gain_knobs[0].setValue(int(round(self.hw.live_gain1 * 10)))
                self.gain_knobs[1].setValue(int(round(self.hw.live_gain2 * 10)))

        self._refresh_presets()
        self._update_meters()

    def _set_monitor_blend(self, value):
        self.hw.set_monitor_blend(value)
        self._sync_blend(round(value * 100))

    def _read_button_presets(self):
        self.displayed_slots.clear()
        self.button_presets.clear()
        for combo in self.mic_presets.values():
            for index in range(2):
                slot = combo.itemData(index)
                try:
                    preset = read_button(self.hw, slot)
                    self.button_presets[slot] = preset
                    name = preset["preset_name"] if preset else ""
                except (OSError, RuntimeError, ValueError):
                    name = ""
                label = f"Button {index + 1} · {name}" if name else f"Button {index + 1}"
                combo.setItemText(index, label)

    def _select_mic_preset(self, channel, index):
        slot = self.mic_presets[channel].itemData(index)
        try:
            self.hw.select_mic_preset(channel, slot)
        except (OSError, RuntimeError, ValueError) as error:
            self._set_status(f"Status: {error}", bold=True)
            self._sync_mic_presets()
            return
        self._sync_mic_presets(selected=channel)

    def _sync_mic_presets(self, selected=None):
        status = self.hw.preset_status if self.hw.connected else None
        for channel, combo in self.mic_presets.items():
            combo.setEnabled(status is not None)
            if status is None:
                combo.setCurrentIndex(-1)
                continue
            slot, enabled = status[channel]
            previous = self.displayed_slots.get(channel)
            if previous != slot or selected == channel:
                self.overrides.pop(channel, None)
                if previous is not None:
                    self._schedule_save()
                self.displayed_slots[channel] = slot
                self.fc_panel.show_button(channel, self.button_presets.get(slot),
                                          focus=selected == channel or previous is not None)
            if not combo.view().isVisible() and combo.currentData() != self.overrides.get(channel, slot):
                self._restore_selection(channel)
            self._set_fx_state(channel, enabled)

    def _set_fx_state(self, channel, enabled):
        button = self.fat_btns[channel]
        with QSignalBlocker(button):
            button.setChecked(enabled)
        button.setText("FX On" if enabled else "FX Off")

    def _update_meters(self):
        if not self.hw.connected and self.reconnect_btn.isHidden():
            self.scan_timer.stop()
            self._set_status("Status: USB disconnected", bold=True)
            self.reconnect_btn.show()
            self._refresh_presets()
        self._sync_mic_presets()
        gain = self.hw.mic1_comp_gain if self.hw.connected else None
        self.fc_panel.update_reduction(gain, self.fat_btns[0].isChecked())
        channel = self.fc_panel.cur_ch
        meter = ("in_3", "in_4", "in_6")[channel]
        level = max(self.hw.meters.get(meter, (0, 0))) if self.hw.connected else 0
        self.fc_panel.update_input_meter(level, self.fat_btns[channel].isChecked())
        levels = self.hw.output_levels if self.hw.connected else None
        for index, knob in enumerate(self.output_controls):
            knob.setEnabled(levels is not None)
            if levels is not None and not knob.isDragging():
                knob.setValue(round(levels[index] * 100))
        if not self.hw.connected:
            return
        if levels is not None:
            if self._device_session and self._blend_percent is None:
                self._blend_percent = self.blend_knob.value()
            else:
                self._sync_blend(self.blend_knob.value())
        m = self.hw.meters
        for (cid, bid), st in self.strips.items():
            l, r = m.get(f"in_{cid}", (0.0, 0.0))
            st.meter.push_levels(l, r)
        for bid, mst in self.masters.items():
            l, r = m.get(f"out_{bid}", (0.0, 0.0))
            mst.meter.push_levels(l, r)

    def _collect_state(self) -> dict:
        return {
            "gains": {str(c): k.value() / 10.0 for c, k in self.gain_knobs.items()},
            "pans": {str(c): s.value() for c, s in self.pan_knobs.items()},
            "fat_on": {str(c): b.isChecked() for c, b in self.fat_btns.items()},
            "p48_1": self.b48_1.isChecked(),
            "ph_src": self.ph_src_group.checkedId(), "reverb_dsp": {"decay": self.rev_ctrl["decay"][0].value(), "predelay": self.rev_ctrl["predelay"][0].value()},
            "rev_sends": {str(i): k.value() / 10.0 for i, k in self.rev_knobs.items()},
            "mixer": {f"{c}:{b}": st.slider.value() / 10.0 for (c, b), st in self.strips.items()},
            "mutes": {f"{c}:{b}": st.mute_btn.isChecked() for (c, b), st in self.strips.items()},
            "masters": {str(b): mst.slider.value() / 10.0 for b, mst in self.masters.items()},
            "master_mutes": {str(b): mst.mute_btn.isChecked() for b, mst in self.masters.items()},
            "fat_channels": self.fc_panel.export_state(),
            "channel_sources": {
                str(ch): {"slot": self.displayed_slots.get(ch), "source": self.overrides.get(ch),
                          "edited": ch in self.fc_panel.dirty}
                for ch in self.selectors if ch in self.overrides or ch in self.fc_panel.dirty
            },
        }

    def _apply_state_dict(self, st: dict):
        gains = st.get("gains", {"0": st.get("m1", 24.0), "1": st.get("m2", 18.0), "2": st.get("line_trim", 0.0)})
        for c_s, db in gains.items():
            c = int(c_s)
            if c in self.gain_knobs:
                self.gain_knobs[c].setValue(int(round(float(db) * 10)), emit=False)
                self._safe(lambda ch=c, g=float(db): self.hw.set_mic_gain(ch, g))

        pans = st.get("pans", {"0": st.get("pan1", 50), "1": st.get("pan2", 50), "2": 50})
        for c_s, pv in pans.items():
            c = int(c_s)
            if c in self.pan_knobs:
                self.pan_knobs[c].setValue(int(pv))
                self._safe(lambda ch=c, p=int(pv)/100.0: self.hw.set_channel_pan(ch, p))

        fats = st.get("fat_on", {"0": st.get("fat_1", True), "1": True, "2": True})
        if isinstance(fats, dict):
            for c_s, on in fats.items():
                c = int(c_s)
                if c in self.fat_btns:
                    self._set_fx_state(c, bool(on))
                    self._safe(lambda ch=c, v=bool(on): self.hw.set_fat_channel_enabled(ch, v))

        if "p48_1" in st:
            with QSignalBlocker(self.b48_1):
                self.b48_1.setChecked(bool(st["p48_1"]))
            self._safe(lambda: self.hw.set_phantom_48v(0, self.b48_1.isChecked()))
        ph_src = int(st.get("ph_src", 0))
        rb = self.ph_radios.get(ph_src)
        if rb:
            rb.blockSignals(True); rb.setChecked(True); rb.blockSignals(False)
        self._safe(lambda: self.hw.set_phones_source(ph_src))

        for rid_s, db in st.get("rev_sends", {}).items():
            rid = int(rid_s)
            if rid in self.rev_knobs:
                self.rev_knobs[rid].setValue(int(round(float(db) * 10)), emit=False)
                self._safe(lambda i=rid, d=float(db): self.hw.set_reverb_send(i, d))

        rd = st.get("reverb_dsp")
        if isinstance(rd, dict):
            for rk in ("decay", "predelay"):
                if rk in rd:
                    sl, lbl, fn = self.rev_ctrl[rk]
                    sl.blockSignals(True); sl.setValue(int(rd[rk])); lbl.setText(fn(int(rd[rk]))); sl.blockSignals(False)
            self._push_reverb_params()
        if "fat_channels" in st:
            self.fc_panel.import_state(st["fat_channels"])
            self._restore_channels(st)
        # Set all faders before writing sends, including unchanged slider values.
        self._restoring_mixer = True
        try:
            mutes = st.get("mutes", {})
            for k, db in st.get("mixer", {}).items():
                c, b = map(int, k.split(":"))
                strip = self.strips.get((c, b))
                if strip:
                    strip.mute_btn.setChecked(bool(mutes.get(k, False)))
                    strip.slider.setValue(int(round(float(db) * 10)))

            mmutes = st.get("master_mutes", {})
            for b_s, db in st.get("masters", {}).items():
                b = int(b_s)
                mst = self.masters.get(b)
                if mst:
                    mst.mute_btn.setChecked(bool(mmutes.get(b_s, False)))
                    mst.slider.setValue(int(round(float(db) * 10)))
        finally:
            self._restoring_mixer = False
        for cid, bid in self.strips:
            self._send_strip(bid, cid)

    def _restore_channels(self, state):
        # Recall only explicitly applied or edited documents, never a legacy snapshot.
        self.overrides.clear()
        self.displayed_slots.clear()
        status = self.hw.preset_status
        for ch in self.selectors:
            saved = state.get("channel_sources", {}).get(str(ch))
            if not saved:
                continue
            if ch in self.mic_presets and (not status or saved["slot"] != status[ch][0]):
                continue
            try:
                self.fc_panel.apply_channel(ch, state["fat_channels"][str(ch)],
                                            self._send_channel_packet, focus=False)
            except (OSError, ValueError, TypeError, KeyError, OverflowError, RuntimeError) as error:
                self._set_status(f"Could not restore {CHANNELS[ch]}: {error}")
                continue
            if ch in self.mic_presets:
                self.displayed_slots[ch] = saved["slot"]
            if saved.get("source"):
                self.overrides[ch] = saved["source"]
            if saved.get("edited"):
                self.fc_panel.dirty.add(ch)
            self._restore_selection(ch)

    def _save_last_state(self):
        write_json(self.last_state_path, self._collect_state())

    def _device_presets(self):
        if not self.hw.connected:
            QMessageBox.warning(self, "Device Presets", "Connect the io44 first.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Device Presets")
        dialog.resize(430, 480)
        layout = QVBoxLayout(dialog)
        status = QLabel("Reading channel presets")
        listing = QListWidget()
        export = QPushButton("Export Selected Channel to JSON")
        export.setEnabled(False)
        layout.addWidget(status)
        layout.addWidget(listing)
        layout.addWidget(export)
        presets = {}
        # Read one slot per event loop turn, with user slots first.
        slots = iter([*SLOTS[16:], *SLOTS[:16]])
        timer = QTimer(dialog)

        def read_next():
            slot = next(slots, None)
            if slot is None:
                timer.stop()
                status.setText(f"{len(presets)} populated slots. Select a channel to export.")
                return
            try:
                preset = read_slot(self.hw, slot)
            except (OSError, RuntimeError, ValueError) as error:
                timer.stop()
                status.setText(f"Read failed at ID {slot}: {error}")
                return
            name = preset["preset_name"]
            row = listing.count()
            listing.addItem(f"{slot_label(slot)}  —  {name}")
            if name == "/empty/":
                listing.item(row).setFlags(Qt.ItemFlag.NoItemFlags)
            else:
                presets[row] = (slot, preset)
            status.setText(f"Read {row + 1} of {len(SLOTS)} slots")

        def save():
            slot, preset = presets[listing.currentRow()]
            bank, kind, index = slot_location(slot)
            name = preset["preset_name"].strip().replace("/", "_").replace("\\", "_").replace("\0", "_")
            name = name or f"{kind} {index + 1}"
            path, _ = QFileDialog.getSaveFileName(
                dialog, "Export Device Preset", f"{CHANNELS[bank]} - {name}.json", "JSON (*.json)")
            if path:
                try:
                    content = json.dumps(preset, indent=2, allow_nan=False)
                    with open(path, "w", encoding="utf-8") as output:
                        output.write(content + "\n")
                except (OSError, ValueError) as error:
                    QMessageBox.warning(dialog, "Export Failed", str(error))

        listing.currentRowChanged.connect(lambda row: export.setEnabled(row in presets))
        export.clicked.connect(save)
        timer.timeout.connect(read_next)
        timer.start(10)
        dialog.exec()
        timer.stop()
        dialog.deleteLater()

    def _scan_slot(self):
        slot = next(self.pending_slots, None)
        if slot is None or not self.hw.connected:
            self.scan_timer.stop()
            if slot is None and self.hw.connected:
                self.scanned_channels.add(self.scanning_channel)
            self.scanning_channel = None
            self._refresh_presets()
            return
        try:
            preset = read_slot(self.hw, slot)
            if preset["preset_name"] != "/empty/":
                self.bank[slot] = preset
            else:
                self.bank.pop(slot, None)
        except (OSError, RuntimeError, ValueError) as error:
            self.scan_timer.stop()
            self.scanning_channel = None
            self._refresh_presets()
            self._set_status(f"Preset scan stopped at {slot}: {error}")

    def _refresh_presets(self):
        for ch, combo in self.selectors.items():
            first = 2 if ch in self.mic_presets else 0
            while combo.count() > first:
                combo.removeItem(first)
            if first:
                for base, count, label in [(16, 6, "User"), (0, 8, "Factory")]:
                    start = base + ch * count
                    for slot in range(start, start + count):
                        if slot in self.bank:
                            name = self.bank[slot]["preset_name"]
                            combo.addItem(f"{label} {slot-start+1} · {name}", f"device:{slot}")
                if self.hw.connected and ch not in self.scanned_channels:
                    if self.scanning_channel is None:
                        combo.addItem("Load Device Presets", "scan")
                    else:
                        combo.addItem(f"Reading {CHANNELS[self.scanning_channel]} presets", "busy")
                        combo.model().item(combo.count() - 1).setEnabled(False)
            for path in self.library.files(ch):
                combo.addItem(f"Local · {path.stem}", str(path))
            key = self.overrides.get(ch)
            if key and combo.findData(key) < 0:
                if key.startswith("device:"):
                    combo.addItem(f"Session · {self.fc_panel.presets[ch]['preset_name']}", key)
                else:
                    combo.addItem(f"File · {Path(key).stem}", key)
            self._restore_selection(ch)

    def _restore_selection(self, ch):
        combo = self.selectors[ch]
        key = self.overrides.get(ch, self.displayed_slots.get(ch))
        combo.setCurrentIndex(combo.findData(key) if key is not None else -1)
        for i in range(combo.count()):
            text = combo.itemText(i)
            dirty = i == combo.currentIndex() and ch in self.fc_panel.dirty
            if text.endswith(" *") != dirty:
                combo.setItemText(i, text.removesuffix(" *") + (" *" if dirty else ""))
        combo.setToolTip(combo.currentText() or "Choose a preset for this input only")

    def _show_preset_warning(self, ch, message):
        self.preset_warning.setText(f"{CHANNELS[ch]} · {message}" if message else "")
        self.preset_warning.setVisible(bool(message))

    def _channel_edited(self):
        self._restore_selection(self.fc_panel.cur_ch)
        self._schedule_save()

    def _choose_preset(self, ch, index):
        key = self.selectors[ch].itemData(index)
        if isinstance(key, int):
            self._select_mic_preset(ch, index)
            self._restore_selection(ch)
            return
        if key == "scan":
            self.scanning_channel = ch
            self.pending_slots = iter([*user_slots(ch), *range(8 * ch, 8 * ch + 8)])
            self.scan_timer.start(40)
            self._refresh_presets()
            return
        if key:
            self._load_channel(ch, key)
        self._restore_selection(ch)

    def _open_channel(self, ch):
        key, _ = QFileDialog.getOpenFileName(self, "Load Local Preset", "", "JSON (*.json)")
        if key:
            self._load_channel(ch, key)

    def _load_channel(self, ch, key):
        try:
            if key.startswith("device:"):
                slot = int(key.split(":")[1])
                doc = self.bank.get(slot)
                if doc is None:
                    # A restored session can be selected before the first scan.
                    doc = read_slot(self.hw, slot)
                    if doc["preset_name"] == "/empty/":
                        raise ValueError("This device preset is empty.")
                    self.bank[slot] = doc
            else:
                doc = json.loads(Path(key).read_text())
            missing = self.fc_panel.apply_channel(ch, doc, self._send_channel_packet)
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RuntimeError) as error:
            QMessageBox.warning(self, "Cannot Load Preset", str(error))
            return
        combo = self.selectors[ch]
        if combo.findData(key) < 0:
            combo.addItem(f"File · {Path(key).stem}", key)
        self.overrides[ch] = key
        self._restore_selection(ch)
        self._schedule_save()
        detail = "Unchanged: " + ", ".join(missing) if missing else "Applied supported controls"
        self._set_status(f"{CHANNELS[ch]} · {detail}", "#ffc361" if missing else "#3ddc84")

    def _send_channel_packet(self, packet):
        reply = self.hw.send_raw_payload(packet)
        if len(reply) != 8 or reply[:4] != b"\x08\x00\x01\x81":
            raise RuntimeError("No io44 acknowledgement. Some settings may have changed.")

    def _write_channel(self, ch, button):
        if not self.hw.connected:
            QMessageBox.warning(self, "Device Unavailable", "Connect the io44 first.")
            return
        title = "Assign to Button" if button else "Store to Device"
        doc = self.fc_panel.export_state()[str(ch)]
        dialog = None
        scanning = self.scan_timer.isActive()
        self.scan_timer.stop()
        try:
            slots = range(2*ch, 2*ch + 2) if button else user_slots(ch)
            read = read_button if button else read_slot
            contents = {slot: read(self.hw, slot) for slot in slots}
            options = []
            for number, old in enumerate(contents.values(), 1):
                name = old["preset_name"] if old else "Unnamed"
                if name == "/empty/":
                    name = "Empty"
                options.append(f"{'Button' if button else 'User'} {number} · {name}")
            dialog = QDialog(self)
            dialog.setWindowTitle(f"{title} · {CHANNELS[ch]}")
            form = QFormLayout(dialog)
            name = QLineEdit(doc["preset_name"])
            destination = QComboBox()
            destination.addItems(options)
            for index, old in enumerate(contents.values()):
                if old and old["preset_name"] == "/empty/":
                    destination.setCurrentIndex(index)
                    break
            form.addRow("Preset Name", name)
            form.addRow("Destination", destination)
            note = QLabel("This selects the button and changes live processing." if button else
                          "Saves the current channel settings without changing live audio.")
            note.setWordWrap(True)
            note.setMinimumWidth(330)
            form.addRow(note)
            actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
            actions.addButton(title, QDialogButtonBox.ButtonRole.AcceptRole)
            actions.rejected.connect(dialog.reject)
            actions.accepted.connect(dialog.accept)
            form.addRow(actions)
            if not dialog.exec():
                return
            if doc != self.fc_panel.presets[ch]:
                raise RuntimeError("The selected preset changed. Open the dialog again.")
            doc["preset_name"] = name.text().strip()
            prepare_preset(doc)
            slot = slots[destination.currentIndex()]
            previous = contents[slot]
            if button:
                packets, missing = channel_packets(ch, doc)
                if missing:
                    raise ValueError("Cannot assign unsupported processing: " + ", ".join(missing))
            if button or previous["preset_name"] != "/empty/":
                answer = QMessageBox.question(
                    self, title, f"Replace {CHANNELS[ch]} {destination.currentText()} "
                    f"with “{doc['preset_name']}”?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)
                if answer != QMessageBox.StandardButton.Yes:
                    return
                if previous:
                    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                    backup = Path(self.hw.config_dir) / "backups" / f"{stamp}-{'button' if button else 'user'}-{slot}.json"
                    write_json(backup, previous)

            self._set_status("Writing and verifying preset", "#ffc361")
            self.status_lbl.repaint()
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                if button:
                    result = assign_button(self.hw, ch, slot, doc, previous, packets)
                    self.button_presets[slot] = result
                    index = slot % 2
                    self.mic_presets[ch].setItemText(index, f"Button {index+1} · {result['preset_name']}")
                    self._sync_mic_presets(selected=ch)
                else:
                    result = store_preset(self.hw, ch, slot, doc, previous)
                    self.bank[slot] = result
                    self.fc_panel.show_button(ch, result)
                    self.overrides[ch] = f"device:{slot}"
            finally:
                QApplication.restoreOverrideCursor()
            self._refresh_presets()
            self._schedule_save()
            self._set_status(f"Verified · {CHANNELS[ch]} · {destination.currentText().split(' · ')[0]}", "#3ddc84")
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, OverflowError) as error:
            self._set_status(f"{title} failed")
            QMessageBox.warning(self, title, str(error))
        finally:
            if dialog is not None:
                dialog.deleteLater()
            if scanning:
                self.scan_timer.start()

    def _save_preset(self, ch):
        doc = self.fc_panel.presets[ch]
        name, ok = QInputDialog.getText(self, "Save Local Preset", "Preset Name:", text=doc["preset_name"])
        name = name.strip()
        if not ok:
            return
        if not name or "/" in name or name in (".", "..") or "\x00" in name:
            QMessageBox.warning(self, "Invalid Preset Name", "Enter a file name without slashes.")
            return
        path = self.library.directory(ch) / (name + ".json")
        if path.exists() and QMessageBox.question(self, "Save Local Preset", f"Replace {path.name}?") != QMessageBox.StandardButton.Yes:
            return
        try:
            saved = validate(dict(doc, preset_name=name))
            write_json(path, saved)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Cannot Save Preset", str(error))
            return
        self.fc_panel.show_button(ch, saved)
        self.overrides[ch] = str(path)
        self._refresh_presets()
        self._schedule_save()

    def closeEvent(self, event):
        save_on_close = self._save_timer.isActive() or not self._device_session
        self._save_timer.stop()
        self.scan_timer.stop()
        self.meter_timer.stop()
        try:
            if save_on_close:
                self._save_last_state()
        except OSError as exc:
            print(f"Could not save mixer settings: {exc}", file=sys.stderr)
        self.hw.disconnect()
        event.accept()
        QApplication.quit()


def _configure_kde_theme():
    if "KDE" not in os.environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":"):
        return

    # PyInstaller replaces QT_PLUGIN_PATH. Keep its plugins first, and only
    # use host integration built for the same Qt release as the bundle.
    for lib in map(Path, ("/usr/lib", "/usr/lib64", "/usr/lib/x86_64-linux-gnu")):
        plugins = lib / "qt6/plugins"
        if not (lib / f"libQt6Core.so.{qVersion()}").is_file():
            continue
        if not (plugins / "platformthemes/KDEPlasmaPlatformTheme6.so").is_file():
            continue
        bundled = os.environ.get("QT_PLUGIN_PATH")
        os.environ["QT_PLUGIN_PATH"] = os.pathsep.join(filter(None, (bundled, str(plugins))))
        os.environ.setdefault("QT_QPA_PLATFORMTHEME", "kde")
        break


if __name__ == "__main__":
    if sys.argv[1:2] == ["--volume"]:
        from revelator_volume import main as volume_main
        sys.exit(volume_main(sys.argv[2:], prog=f"{Path(sys.argv[0]).name} --volume"))

    if getattr(sys, "frozen", False):
        _configure_kde_theme()
    QApplication.setDesktopFileName("revelator-control")
    app = QApplication(sys.argv)
    w = RevelatorMainWindow()
    volume_service = VolumeService(w.hw)
    volume_service.register()
    w.show()
    sys.exit(app.exec())
