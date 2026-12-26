import copy
import math
from revelator_library import from_legacy, validate
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QDoubleSpinBox, QGridLayout, QGroupBox,
    QLabel, QPushButton, QScrollArea, QProgressBar, QComboBox
)
from PyQt6.QtCore import Qt, QSignalBlocker, pyqtSignal
from revelator_widgets import CompressorGraph, GateGraph, ResetSlider
from revelator_dsp import (
    eq_model, model_eq_bands, build_processor_order, EQ_FREQUENCIES,
    build_hpf_packets, build_eq_band_packets,
    build_compressor, compressor_model, compressor_params, safe_compressor, build_gate_payload, build_limiter_payload
)

DEFAULT_FC_CHANNEL = {
    "hpf_on": True, "hpf_freq": 80,
    "gate_on": False, "gate_th": -55, "gate_rng": -40, "gate_rel": 120,
    "comp_on": True, "comp_th": -18, "comp_rat": 25, "comp_att": 10, "comp_rel": 150, "comp_mk": 0,
    "eq_on": True,
    "eq_bands": [
        {"freq": 100, "gain": 0, "q": 10},
        {"freq": 400, "gain": 0, "q": 12},
        {"freq": 2500, "gain": 0, "q": 12},
        {"freq": 8000, "gain": 0, "q": 10},
    ],
    "lim_on": True, "lim_th": -1,
}


# Class IDs from Universal Control's bundled channel presets.
_defaults = from_legacy("Custom", DEFAULT_FC_CHANNEL)
MODEL_DEFAULTS = {
    "comp": {
        "Studio": _defaults["comp"],
        "FET": {"__classid": "{1F831EC1-B8AC-4EE9-AD53-54227AF53D58}",
                "input": -20., "output": -20., "ratio": 0, "attack": .00023, "release": .15},
        "Tube": {"__classid": "{7F8A4262-D377-48E3-9D48-15D82C400A71}",
                 "mode": 0, "gain": 55., "peak": 62.5},
    },
    "eq": {
        "Standard": _defaults["eq"],
        "Vintage": {"__classid": "{E1C5E024-C5CD-473C-B08A-6EC177812E01}",
                    "lowgain": 0., "lowfreq": 0, "lowmidgain": 0., "lowmidfreq": 0,
                    "himidgain": 0., "himidfreq": 0, "higain": 0.},
        "Passive": {"__classid": "{C0730CBB-5135-4558-9222-C40BDBA036ED}",
                    "bboost": 0., "batten": 0., "bfreq": 0, "mboost": 0.,
                    "bbwidth": 0., "mfreq": 0, "hatten": 0., "hsfreq": 0},
    },
}


def preset_fields(preset):
    """Translate only compatible processors. Times are seconds on the io44."""
    fields = {}
    missing = []
    hpf = preset.get("filter", {}).get("hpf")
    if hpf is not None:
        fields.update(hpf_on=hpf > 0, hpf_freq=max(20, round(hpf)))
    else:
        missing.append("HPF")
    gate = preset.get("gate", {})
    if gate.keys() >= {"on", "threshold", "range", "release"}:
        fields.update(gate_on=bool(gate["on"]), gate_th=round(gate["threshold"]),
                      gate_rng=round(gate["range"]), gate_rel=round(gate["release"] * 1000))
    else:
        missing.append("gate")
    comp = preset.get("comp", {})
    if compressor_model(comp) == "studio":
        fields.update(comp_on=bool(comp["on"]), comp_th=round(comp["threshold"]),
                      comp_rat=round(comp["ratio"] * 10), comp_att=round(comp["attack"] * 1000),
                      comp_rel=round(comp["release"] * 1000), comp_mk=round(comp["gain"] * 10))
    elif compressor_model(comp) is None:
        missing.append("compressor")
    else:
        fields["comp_on"] = bool(comp["on"])
    eq = preset.get("eq", {})
    if eq_model(eq) == "standard":
        fields.update(eq_on=bool(eq["eqallon"]), eq_bands=[
            {"freq": round(eq[f"eqfreq{i}"]), "gain": round(eq[f"eqgain{i}"] * 10),
             "q": round(eq[f"eqq{i}"] * 10)} for i in range(1, 5)])
    elif eq_model(eq):
        fields["eq_on"] = bool(eq["eqallon"])
    else:
        missing.append("EQ")
    limit = preset.get("limit", {})
    if limit.keys() >= {"limiteron", "threshold"}:
        fields.update(lim_on=bool(limit["limiteron"]), lim_th=round(limit["threshold"] * 10))
    else:
        missing.append("limiter")
    for value in [*fields.values(), *(v for band in fields.get("eq_bands", []) for v in band.values())]:
        if isinstance(value, int) and abs(value) > 100000:
            raise ValueError("Invalid preset parameter")
    return fields, missing


def processor_packets(doc, ch, group, band=None):
    """Use native precision even when the editor displays rounded values."""
    if group == "HPF":
        freq = doc["filter"]["hpf"]
        return build_hpf_packets(ch, freq > 0, freq)
    if group == "gate":
        g = doc["gate"]
        return [build_gate_payload(ch, g["on"], g["threshold"], g["range"], g["release"] * 1000,
                                   attack_ms=g.get("attack", .005) * 1000,
                                   expander=g.get("expander", 1), keyfilter=g.get("keyfilter", 40),
                                   keylisten=g.get("keylisten", 0))]
    if group == "compressor":
        return [build_compressor(ch, doc["comp"])]
    if group == "order":
        return [build_processor_order(ch, doc["opt"]["swapcompeq"])]
    if group == "EQ":
        eq = doc["eq"]
        packets = []
        if eq_model(eq) != "standard":
            for bi, params in enumerate(model_eq_bands(eq)):
                packets.extend(build_eq_band_packets(ch, bi, eq["eqallon"], *params, shelf=bi in (0, 3)))
            return packets
        for bi in range(4) if band is None else [band]:
            i = bi + 1
            enabled = eq["eqallon"] and eq.get(f"eqbandon{i}", 1)
            packets.extend(build_eq_band_packets(ch, bi, enabled, eq[f"eqfreq{i}"],
                                                 eq[f"eqgain{i}"], eq[f"eqq{i}"],
                                                 shelf=bool(eq.get(f"eqbandop{i}", 0))))
        return packets
    if group == "limiter":
        limit = doc["limit"]
        return [build_limiter_payload(ch, limit["limiteron"], limit["threshold"])]
    raise ValueError(f"Unknown processor {group}")


def channel_packets(ch, preset):
    preset = validate(preset)
    _, missing = preset_fields(preset)
    packets = []
    for name in ("HPF", "gate", "compressor", "EQ", "limiter"):
        if name not in missing:
            packets.extend(processor_packets(preset, ch, name))
    if packets and "swapcompeq" in preset.get("opt", {}):
        packets.extend(processor_packets(preset, ch, "order"))
    if not packets:
        raise ValueError("No compatible processors in this preset")
    if preset.get("voicefx", {}).get("on"):
        missing.append("Voice FX")
    return packets, missing


class FatChannelPanel(QWidget):
    warning_changed = pyqtSignal(int, str)

    def __init__(self, send_payload_cb, on_state_changed_cb):
        super().__init__()
        self.send_payload = send_payload_cb
        self.on_changed = on_state_changed_cb
        self.cur_ch = 0
        self.presets = {ch: from_legacy("Custom", DEFAULT_FC_CHANNEL) for ch in range(3)}
        self.model_memory = {ch: {} for ch in self.presets}
        self.selectors = {}
        # The preset stores zero for bypass. Remember the cutoff separately so re-enabling restores it.
        self.hpf_memory = [80, 80, 80]
        self.dirty = set()
        self._loading_ui = False
        self._build_ui()
        self._load_ch_to_ui(0)

    def _page(self, title, section=None):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget()
        if section:
            column = QVBoxLayout(body)
            column.setContentsMargins(5, 2, 5, 5)
            row = QHBoxLayout()
            row.addWidget(QLabel("Type"))
            selector = QComboBox()
            selector.setAccessibleName(title + " type")
            for name in MODEL_DEFAULTS[section]:
                selector.addItem(name, name.lower())
            selector.currentTextChanged.connect(lambda name: self._select_model(section, name))
            self.selectors[section] = selector
            row.addWidget(selector)
            row.addStretch()
            column.addLayout(row)
            layout = QHBoxLayout()
            column.addLayout(layout)
        else:
            layout = QHBoxLayout(body)
        layout.setContentsMargins(5, 2, 5, 5)
        scroll.setWidget(body)
        self.pages.addTab(scroll, title)
        return layout

    def _select_model(self, section, name):
        if self._loading_ui or not name:
            return
        ch = self.cur_ch
        doc = self.presets[ch]
        old = doc.get(section, {})
        if section == "comp":
            current = compressor_model(old)
            group = "compressor"
        else:
            current = eq_model(old)
            group = "EQ"
        if current == name.lower():
            return
        memory = self.model_memory[ch]
        if current:
            memory[current] = old
        new = memory.get(name.lower(), MODEL_DEFAULTS[section][name]).copy()
        if section == "comp":
            new.update(on=old.get("on", 0), keyfilter=old.get("keyfilter", 40),
                       keylisten=old.get("keylisten", 0))
        else:
            new["eqallon"] = old.get("eqallon", 0)
        doc[section] = new
        self._load_ch_to_ui(ch)
        self._push_group(ch, group)
        self._mark_local_edit()

    def _card(self, page, title, section, group, model=None):
        box = QGroupBox(title)
        page.addWidget(box, 1)
        layout = QVBoxLayout(box)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.setSpacing(5)
        self.cards.append((box, section, group, model))
        self.section, self.group, self.layout = section, group, layout
        self.card = box
        self.band = None

    def _graph_card(self, page, graph, index):
        box = QGroupBox("Response")
        page.insertWidget(index, box, 1)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(5, 3, 5, 5)
        layout.addWidget(graph)
        return box

    def _toggle(self, title, field, default=0):
        button = QPushButton(title)
        button.setCheckable(True)
        if self.band is None:
            self.layout.addWidget(button)
        else:
            self.matrix.addWidget(button, self.band + 1, 4 if field.startswith("eqbandop") else 0)
        self._bind(button, field, default)
        return button

    def _number(self, title, field, low, high, default, unit="", scale=1):
        row = QHBoxLayout()
        slider = ResetSlider(Qt.Orientation.Horizontal, default_val=round(default * scale))
        slider.setAccessibleName(title)
        slider.setMinimumWidth(60)
        spin = QDoubleSpinBox()
        spin.setAccessibleName(title)
        spin.setDecimals(0 if "index" in title else 3 if unit == "ms" else 2 if scale == 10 else 1)
        spin.setSuffix(" " + unit if unit else "")
        if field in EQ_FREQUENCIES:
            choices = "  ·  ".join(f"{i} = {v} Hz" for i, v in enumerate(EQ_FREQUENCIES[field]))
            spin.setToolTip(choices)
            slider.setToolTip(choices)
        spin.setKeyboardTracking(False)
        spin.setMinimumWidth(94)
        spin.setSingleStep(1 / scale)
        if self.band is None:
            label = QLabel(title)
            label.setMinimumWidth(68)
            row.addWidget(label)
        row.addWidget(slider, 1)
        row.addWidget(spin)
        if self.band is None:
            self.layout.addLayout(row)
        else:
            column = {"Frequency": 1, "Gain": 2, "Q": 3}[title]
            self.matrix.addLayout(row, self.band + 1, column)
        factor = 1000 if unit == "ms" else 1

        comp_attack = self.section == "comp" and field == "attack"

        def display(value):
            v = value * factor
            with QSignalBlocker(slider), QSignalBlocker(spin):
                # A positive sub-ms preset can round to zero on the Studio slider.
                minimum = min(low, v)
                if comp_attack:
                    minimum = max(.001, minimum)
                slider_min = round(minimum * scale)
                slider.setRange(max(1, slider_min) if comp_attack else slider_min, round(max(high, v) * scale))
                slider.setValue(round(v * scale))
                spin.setRange(minimum, max(high, v))
                spin.setValue(v)

        slider.valueChanged.connect(lambda v: spin.setValue(v / scale))
        spin.valueChanged.connect(lambda v: display(v / factor))
        self._bind(spin, field, default / factor, display, factor)
        return slider, spin

    def _bind(self, widget, field, default, display=None, factor=1):
        section, band = self.section, self.band
        group, card = self.group, self.card
        parameter = f"{section}.{field}"
        widget.setObjectName(parameter if display else "fatBtn")
        widget.setProperty("parameter", parameter)
        if display is None:
            def display(value):
                with QSignalBlocker(widget):
                    widget.setChecked(bool(value))
            signal = widget.toggled
        else:
            signal = widget.valueChanged

        def update(value):
            if self._loading_ui or not card.isEnabled() or card.isHidden():
                return
            ch = self.cur_ch
            doc = self.presets[ch]
            if section == "filter":
                if field == "hpf":
                    self.hpf_memory[ch] = value
                doc["filter"]["hpf"] = self.hpf_memory[ch] if self.btn_hpf.isChecked() else 0
            else:
                doc.setdefault(section, {})[field] = int(value) if isinstance(value, bool) else value / factor
            if section == "comp":
                self._refresh_curve()
            elif section == "gate":
                self._refresh_gate_curve()
            self._push_group(ch, group, band)
            self._mark_local_edit()

        signal.connect(update)
        self.bindings.append((self.card, section, field, default, display))

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(3, 3, 3, 3)
        self.cards, self.bindings = [], []
        self.channel_tabs = QTabWidget()
        outer.addWidget(self.channel_tabs)
        for name in ("Mic", "Headset", "Line 3/4"):
            channel = QWidget()
            layout = QVBoxLayout(channel)
            layout.setContentsMargins(0, 0, 0, 0)
            self.channel_tabs.addTab(channel, name)

        # Share one editor so switching inputs keeps the active processing tab.
        self.device_warnings = {}
        self.pages = QTabWidget()
        self.channel_tabs.currentWidget().layout().addWidget(self.pages)
        self.channel_tabs.currentChanged.connect(self._switch_channel)
        page = self._page("Filter && Gate")
        self._card(page, "High-Pass Filter", "filter", "HPF")
        self.btn_hpf = self._toggle("High-Pass", "enabled")
        self.s_hpf_f = self._number("Cutoff", "hpf", 20, 1000, 80, "Hz")
        self._card(page, "Noise Gate", "gate", "gate")
        self.btn_gate = self._toggle("Gate", "on")
        self.s_gate_th = self._number("Threshold", "threshold", -96, 0, -55, "dB")
        self.s_gate_rng = self._number("Range", "range", -96, 0, -40, "dB")
        self._number("Attack", "attack", .1, 500, 5, "ms", 10)
        self._number("Release", "release", 1, 3000, 120, "ms")
        self.gate_graph = GateGraph()
        self.gate_card = self._graph_card(page, self.gate_graph, 2)
        self._card(page, "Gate Detector", "gate", "gate")
        self._toggle("Expander", "expander", 1)
        self._sidechain()

        page = self._page("Compressor", "comp")
        self._card(page, "Studio", "comp", "compressor", "studio")
        self.btn_comp = self._toggle("Compressor", "on")
        self.s_cp_th = self._number("Threshold", "threshold", -60, 0, -18, "dB")
        self.s_cp_rat = self._number("Ratio", "ratio", 1, 20, 2.5, ":1", 10)
        self.s_cp_mk = self._number("Makeup", "gain", -24, 24, 0, "dB", 10)
        self._card(page, "Envelope", "comp", "compressor", "studio")
        self.s_cp_att = self._number("Attack", "attack", 1, 200, 10, "ms")
        self.s_cp_rel = self._number("Release", "release", 1, 3000, 150, "ms")
        self.auto = self._toggle("Auto Timing", "automode")
        self.auto.setToolTip("Use 10 ms attack and 150 ms release. Manual values are retained.")
        self.auto.toggled.connect(self._sync_timing)
        self._toggle("Soft Knee", "softknee")
        self._card(page, "FET", "comp", "compressor", model="fet")
        self._toggle("Compressor", "on")
        for field in ("input", "output"):
            self._number(field.title(), field, -60, 0, -20, "dB", 10)
        for widget in self._number("Ratio Index", "ratio", 0, 4, 0):
            widget.setToolTip("0 = 4:1  ·  1 = 8:1  ·  2 = 12:1  ·  3 = 20:1  ·  4 = All")
        self._number("Attack", "attack", .02, .8, .23, "ms", 1000)
        self._number("Release", "release", 50, 1100, 150, "ms")
        self._card(page, "Tube", "comp", "compressor", model="tube")
        self._toggle("Compressor", "on")
        self._toggle("Limit Mode", "mode")
        self._number("Gain", "gain", 0, 100, 55, scale=10)
        self._number("Peak Reduction", "peak", 0, 100, 62.5, scale=10)
        self._card(page, "Sidechain", "comp", "compressor")
        self._sidechain()

        self.reduction = QProgressBar()
        self.reduction.setRange(0, 300)
        self.reduction.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.reduction.setAccessibleName("Estimated compressor gain reduction")
        self.reduction.setToolTip("Mic 1 · Estimated from JaSt field 27 assuming linear gain · 0–30 dB")
        self.layout.addWidget(self.reduction)
        self.graph = CompressorGraph()
        self.comp_card = self._graph_card(page, self.graph, 1)

        page = self._page("Equalizer", "eq")
        self._card(page, "Parametric", "eq", "EQ", "standard")
        self.btn_eq = self._toggle("Equalizer", "eqallon")
        self.matrix = QGridLayout()
        self.layout.addLayout(self.matrix)
        for column, heading in enumerate(("Band", "Frequency", "Gain", "Q", "Shape")):
            self.matrix.addWidget(QLabel(heading), 0, column)
        self.eq_controls = []
        for i, name in enumerate(("Low", "Low Mid", "High Mid", "High"), 1):
            self.band = i - 1
            band = DEFAULT_FC_CHANNEL["eq_bands"][self.band]
            self._toggle(name, f"eqbandon{i}", 1)
            freq = self._number("Frequency", f"eqfreq{i}", 20, 20000, band["freq"], "Hz")
            gain = self._number("Gain", f"eqgain{i}", -15, 15, 0, "dB", 10)
            q = self._number("Q", f"eqq{i}", .3, 8, band["q"]/10, scale=10)
            self.eq_controls.append((freq, gain, q))
            if i in (1, 4):
                self._toggle("Shelf", f"eqbandop{i}")

        self._card(page, "Vintage · approximate curve", "eq", "EQ", model="vintage")
        self._toggle("Equalizer", "eqallon")
        for prefix, label in (("low", "Low"), ("lowmid", "Low Mid"), ("himid", "High Mid"), ("hi", "High")):
            self._number(label, prefix+"gain", -16, 16, 0, "dB", 10)
            if prefix != "hi":
                self._number(label+" Freq Index", prefix+"freq", 0, len(EQ_FREQUENCIES[prefix+"freq"])-1, 0)
        self._card(page, "Passive · approximate curve", "eq", "EQ", model="passive")
        self._toggle("Equalizer", "eqallon")
        for name, field, top in (("Low Boost", "bboost", 10), ("Low Cut", "batten", 10),
                                 ("Low Freq Index", "bfreq", 3), ("High Boost", "mboost", 10),
                                 ("Bandwidth", "bbwidth", 10), ("Boost Freq Index", "mfreq", 6),
                                 ("High Cut", "hatten", 10), ("Cut Freq Index", "hsfreq", 2)):
            self._number(name, field, 0, top, 0, scale=10 if top == 10 else 1)

        page = self._page("Output && Reverb")
        self._card(page, "Limiter", "limit", "limiter")
        self.btn_lim = self._toggle("Limiter", "limiteron")
        self._number("Threshold", "threshold", -24, 0, -.1, "dBFS", 10)
        self._card(page, "Processor Order", "opt", "order")
        self._toggle("EQ Before Compressor", "swapcompeq")
        self.output_page = page

    def _sync_timing(self):
        for widget in (*self.s_cp_att, *self.s_cp_rel):
            widget.setEnabled(not self.auto.isChecked())

    def _refresh_gate_curve(self):
        gate = self.presets[self.cur_ch].get("gate", {})
        supported = gate.keys() >= {"on", "threshold", "range", "release"}
        self.gate_card.setVisible(supported)
        params = None
        if supported and gate["on"]:
            params = gate["range"], gate.get("expander", 1), gate["threshold"]
        self.gate_graph.set_curve(params)

    def update_input_meter(self, level, enabled):
        self.graph.set_meter(level, enabled)
        self.gate_graph.set_meter(level, enabled)

    def _refresh_curve(self):
        comp = self.presets[self.cur_ch].get("comp", {})
        supported = compressor_model(comp) is not None
        self.comp_card.setVisible(supported)
        params = compressor_params(safe_compressor(comp))[2:] if supported and comp.get("on") else None
        self.graph.set_curve(params)

    def update_reduction(self, gain, fx_enabled=True):
        if self.cur_ch != 0:
            return
        value = 0
        if gain is None:
            label = "Gain Reduction —"
        elif not fx_enabled or not self.presets[0].get("comp", {}).get("on"):
            label = "Gain Reduction · bypass"
        else:
            # The bypass test establishes unity. The dB calibration is provisional.
            value = round(-200 * math.log10(gain)) if gain else 300
            reading = "≥30" if value >= 300 else f"{value / 10:.1f}"
            label = f"Est. Reduction  {reading} dB"
        self.reduction.setValue(min(value, 300))
        if self.reduction.format() != label:
            self.reduction.setFormat(label)

    def _sidechain(self):
        self._number("Key Filter", "keyfilter", 40, 16000, 40, "Hz")
        self._toggle("Key Listen", "keylisten")

    def show_button(self, ch, preset, focus=False):
        """Reflect cached front-panel settings without issuing DSP writes."""
        message = "No device data · showing local values"
        if preset:
            try:
                preset = validate(preset)
                preset_fields(preset)
            except (TypeError, ValueError, OverflowError, AttributeError):
                message = "Invalid device data · showing local values"
            else:
                self.presets[ch] = copy.deepcopy(preset)
                self.model_memory[ch].clear()
                self.dirty.discard(ch)
                self.hpf_memory[ch] = preset.get("filter", {}).get("hpf") or 80
                message = ""
        self.device_warnings[ch] = message
        if focus and ch != self.cur_ch:
            self.channel_tabs.setCurrentIndex(ch)
        elif self.cur_ch == ch:
            self._load_ch_to_ui(ch)

    def _switch_channel(self, cid: int):
        self.channel_tabs.widget(cid).layout().addWidget(self.pages)
        self.cur_ch = cid
        self._load_ch_to_ui(cid)

    @property
    def ch_states(self):
        # A derived display view. Only the native documents are editable.
        views = {}
        for ch, doc in self.presets.items():
            fields, _ = preset_fields(doc)
            views[ch] = {**DEFAULT_FC_CHANNEL, **fields}
            if not fields.get("hpf_on", True):
                views[ch]["hpf_freq"] = round(self.hpf_memory[ch])
        return views

    def _mark_local_edit(self):
        ch = self.cur_ch
        self.dirty.add(ch)
        self.on_changed()

    def _push_group(self, ch, group, band=None):
        for packet in processor_packets(self.presets[ch], ch, group, band):
            self.send_payload(packet)

    def apply_channel(self, ch, preset, send, focus=True):
        """Prepare all packets before sending. Never touch another input or the mixer."""
        packets, missing = channel_packets(ch, preset)
        for packet in packets:
            send(packet)
        self.show_button(ch, preset, focus=focus)
        return missing

    def _load_ch_to_ui(self, ch):
        # Populating widgets can emit change signals. Suppress edits and USB writes during refresh.
        self._loading_ui = True
        try:
            self.reduction.setVisible(ch == 0)
            self.update_input_meter(0, True)
            self._refresh_gate_curve()
            self._refresh_curve()
            self.update_reduction(None)
            doc = self.presets[ch]
            _, missing = preset_fields(doc)
            warning = self.device_warnings.get(ch, "")
            if missing and not warning:
                warning = "Missing or unrecognized preset settings for " + ", ".join(missing)
            self.warning_changed.emit(ch, warning)
            comp, eq = doc.get("comp", {}), doc.get("eq", {})
            models = {
                "comp": compressor_model(comp),
                "eq": eq_model(eq),
            }
            for section, selector in self.selectors.items():
                with QSignalBlocker(selector):
                    selector.setCurrentIndex(selector.findData(models[section]))
                if models[section] is None:
                    models[section] = selector.itemData(0)
            for box, section, group, model in self.cards:
                box.setVisible(model is None or models[section] == model)
                enabled = group not in missing
                box.setEnabled(enabled)
            for box, section, field, default, display in self.bindings:
                if box.isHidden():
                    continue
                value = doc.get(section, {}).get(field, default)
                if section == "filter":
                    value = self.hpf_memory[ch] if field == "hpf" else doc.get("filter", {}).get("hpf", 0)
                display(value)
            self._sync_timing()
        finally:
            self._loading_ui = False

    def export_state(self):
        return {str(ch): copy.deepcopy(doc) for ch, doc in self.presets.items()}

    def import_state(self, data):
        for ch in self.presets:
            doc = data.get(str(ch))
            if doc:
                if "preset_name" not in doc:
                    doc = from_legacy("Custom", {**DEFAULT_FC_CHANNEL, **doc})
                self.show_button(ch, doc)
