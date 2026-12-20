import os
import struct
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication, QDoubleSpinBox, QPushButton
from revelator_dsp import biquad_shelf
from revelator_fatchannel import FatChannelPanel


class FatChannelTest(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.sent = []
        self.panel = FatChannelPanel(self.sent.append, lambda: None)
        self.addCleanup(self.panel.deleteLater)

    def test_processing_tabs_follow_input_without_writes(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest

        panel = self.panel
        panel.show()
        panel.pages.setCurrentIndex(2)
        bar = panel.channel_tabs.tabBar()
        self.assertEqual([bar.tabText(i) for i in range(bar.count())],
                         ["Mic", "Headset", "Line 3/4"])
        for index in (1, 2, 0):
            QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(index).center())
            self.app.processEvents()
            self.assertEqual(panel.cur_ch, index)
            self.assertTrue(panel.channel_tabs.currentWidget().isAncestorOf(panel.pages))
            self.assertTrue(panel.pages.currentWidget().isVisible())
            self.assertEqual(panel.pages.currentIndex(), 2)
        self.assertFalse(self.sent)

    def test_model_selection(self):
        from revelator_dsp import compressor_model, eq_model
        from revelator_fatchannel import processor_packets
        from revelator_presets import prepare_preset, decode_preset

        panel = self.panel
        panel.channel_tabs.setCurrentIndex(1)
        doc = panel.presets[1]
        doc["comp"].update(on=0, keyfilter=123, keylisten=1)
        doc["eq"]["eqallon"] = 0
        for section, group, detect, names in [
            ("comp", "compressor", compressor_model, ("FET", "Tube", "Studio")),
            ("eq", "EQ", eq_model, ("Vintage", "Passive", "Standard")),
        ]:
            ids = set()
            for name in names:
                self.sent.clear()
                panel.selectors[section].setCurrentText(name)
                self.assertEqual(self.sent, processor_packets(doc, 1, group))
                stored = decode_preset(prepare_preset(doc))
                self.assertEqual(detect(stored[section]), name.lower())
                ids.add(stored[section]["__classid"])
                self.assertEqual(stored["comp"]["on"], 0)
                self.assertEqual(stored["comp"]["keyfilter"], 123)
                self.assertEqual(stored["comp"]["keylisten"], 1)
                self.assertEqual(stored["eq"]["eqallon"], 0)
            self.assertEqual(len(ids), 3)
        self.assertEqual(panel.dirty, {1})

    def test_model_memory_and_recall(self):
        panel = self.panel
        original = panel.export_state()["0"]
        selector = panel.selectors["comp"]
        selector.setCurrentText("FET")
        panel.findChild(QDoubleSpinBox, "comp.input").setValue(-33)
        selector.setCurrentText("Tube")
        self.sent.clear()
        panel.channel_tabs.setCurrentIndex(1)
        self.assertEqual(selector.currentText(), "Studio")
        panel.channel_tabs.setCurrentIndex(0)
        self.assertEqual(selector.currentText(), "Tube")
        self.assertFalse(self.sent)
        selector.setCurrentText("FET")
        self.assertEqual(panel.presets[0]["comp"]["input"], -33)
        self.sent.clear()
        panel.show_button(0, original)
        self.assertEqual(selector.currentText(), "Studio")
        self.assertFalse(self.sent)
        selector.setCurrentText("FET")
        self.assertEqual(panel.presets[0]["comp"]["input"], -20)

    def test_mic_reduction(self):
        panel = self.panel
        panel.update_reduction(0.5)
        self.assertEqual(panel.reduction.value(), 60)
        panel.update_reduction(0)
        self.assertEqual(panel.reduction.value(), 300)
        panel.update_reduction(1)
        self.assertEqual(panel.reduction.value(), 0)
        panel.update_reduction(0.5, False)
        self.assertIn("bypass", panel.reduction.format())
        panel.update_reduction(None)
        self.assertNotIn("dB", panel.reduction.format())
        panel.channel_tabs.setCurrentIndex(1)
        self.assertTrue(panel.reduction.isHidden())
        self.assertFalse(self.sent)

    def test_zero_attack(self):
        from revelator_dsp import build_compressor
        from revelator_presets import prepare_preset, decode_preset

        panel = self.panel
        doc = panel.export_state()["0"]
        doc["comp"]["attack"] = 0
        panel.import_state({"0": doc})
        slider, spin = panel.s_cp_att
        self.assertEqual((slider.minimum(), spin.minimum(), spin.value()), (1, 1, 1))
        self.assertEqual(panel.presets[0]["comp"]["attack"], .001)
        self.assertFalse(self.sent)
        for comp, expected in [
            (doc["comp"], .001),
            (dict(on=1, input=-35, output=-15, ratio=0, attack=0, release=.15), .00002),
            (dict(doc["comp"], attack=.00025), .00025),
        ]:
            packet = build_compressor(0, comp)
            self.assertAlmostEqual(struct.unpack_from("<f", packet, 44)[0], expected)
            stored = decode_preset(prepare_preset(dict(doc, comp=comp)))
            self.assertAlmostEqual(stored["comp"]["attack"], expected)
        self.assertEqual(doc["comp"]["attack"], 0)
        doc["comp"]["attack"] = .00025
        panel.show_button(0, doc)
        self.assertGreater(slider.minimum(), 0)
        self.assertEqual(spin.value(), .25)

    def test_live_controls(self):
        panel = self.panel
        panel.channel_tabs.setCurrentIndex(2)
        self.assertFalse(self.sent)
        for key, value, tag in [
            ("gate.release", 375, b"etag"), ("comp.release", 280, b"pmoc"),
            ("limit.threshold", -4.5, b" mil"), ("eq.eqq4", 2.4, b"  qe"),
        ]:
            panel.findChild(QDoubleSpinBox, key).setValue(value)
            self.assertEqual(self.sent[-1][4:8], tag)
            self.assertEqual(struct.unpack_from("<I", self.sent[-1], 8)[0], 2)
        doc = panel.export_state()["2"]
        self.assertEqual(doc["gate"]["release"], .375)
        self.assertEqual(doc["comp"]["release"], .28)
        self.assertEqual(doc["limit"]["threshold"], -4.5)
        self.assertEqual(doc["eq"]["eqq4"], 2.4)
        panel.eq_controls[3][1][0].setValue(60)
        self.sent.clear()
        buttons = {b.property("parameter"): b for b in panel.findChildren(QPushButton)}
        buttons["eq.eqbandop4"].click()
        buttons["eq.eqbandon4"].click()
        self.assertEqual(len(self.sent), 4)
        self.assertEqual(struct.unpack_from("<I5f", self.sent[-1], 24), (3, 1, 0, 0, 0, 0))
        self.assertEqual(panel.presets[2]["eq"]["eqbandop4"], 1)
        self.assertEqual(panel.presets[2]["eq"]["eqbandon4"], 0)

    def test_alternate_models(self):
        panel = self.panel
        doc = panel.export_state()["0"]
        doc["comp"] = dict(on=1, input=-35, output=-15, ratio=0, attack=.000226105, release=.15)
        doc["eq"] = dict(eqallon=1, bboost=3.9, bfreq=3, batten=0, mboost=2,
                         bbwidth=4, mfreq=6, hatten=0, hsfreq=2)
        panel.show_button(0, doc)
        panel.findChild(QDoubleSpinBox, "comp.input").setValue(-20)
        panel.findChild(QDoubleSpinBox, "eq.bboost").setValue(5)
        panel.findChild(QDoubleSpinBox, "gate.attack").setValue(14)
        panel.channel_tabs.setCurrentIndex(1)
        panel.channel_tabs.setCurrentIndex(0)
        self.assertEqual([p[4:8] for p in self.sent], [b"pmoc"] + [b"  qe"]*8 + [b"etag"])
        self.assertAlmostEqual(struct.unpack_from("<f", self.sent[-1], 52)[0], .014)
        self.assertEqual(panel.dirty, {0})
        doc["comp"]["input"] = -20
        doc["eq"]["bboost"] = 5
        doc["gate"]["attack"] = .014
        self.assertEqual(panel.export_state()["0"], doc)

    def test_shelf_endpoints(self):
        for high in (False, True):
            for fs in (44100, 48000):
                b0, a1, b1, a2, b2 = biquad_shelf(800, 6, .7, fs, high)
                for z in (1, -1):
                    gain = (b0 + b1*z + b2) / (1 - a1*z - a2)
                    self.assertAlmostEqual(gain, 10**.3 if high == (z == -1) else 1)

    def test_gate_detector_and_order(self):
        panel = self.panel
        panel.channel_tabs.setCurrentIndex(1)
        buttons = {b.property("parameter"): b for b in panel.findChildren(QPushButton)}
        buttons["gate.on"].click()
        buttons["gate.keylisten"].click()
        buttons["gate.expander"].click()
        panel.findChild(QDoubleSpinBox, "gate.keyfilter").setValue(480)
        packet = self.sent[-1]
        self.assertEqual(len(packet), 84)
        params = struct.unpack_from("<11f4I", packet, 24)
        self.assertAlmostEqual(params[0], .003909, places=5)
        self.assertAlmostEqual(params[5], .01)
        self.assertAlmostEqual(params[6], 10**(55/20), places=4)
        self.assertEqual(params[-4:], (1440, 1, 0, 1))
        buttons["opt.swapcompeq"].click()
        self.assertEqual(self.sent[-1], b"PteS tpo" + struct.pack("<I", 1) +
                         b"iraP" + struct.pack("<4I", 20, 0, 0, 1))

    def test_studio_auto_and_sidechain(self):
        panel = self.panel
        panel.s_cp_att[0].setValue(34)
        buttons = {b.property("parameter"): b for b in panel.findChildren(QPushButton)}
        buttons["comp.automode"].click()
        buttons["comp.softknee"].click()
        buttons["comp.keylisten"].click()
        packet = self.sent[-1]
        self.assertEqual(len(packet), 76)
        params = struct.unpack_from("<6f2I", packet, 44)
        for actual, expected in zip(params, (.01, .15, .6, 3, -18, 1, 1, 1)):
            self.assertAlmostEqual(actual, expected)
        buttons["comp.automode"].click()
        self.assertAlmostEqual(struct.unpack_from("<f", self.sent[-1], 44)[0], .034)

    def test_tube_and_vintage(self):
        doc = self.panel.export_state()["0"]
        doc["comp"] = dict(on=1, mode=0, gain=55, peak=62.5)
        doc["eq"] = dict(eqallon=1, lowgain=2, lowfreq=3, lowmidgain=-2,
                         lowmidfreq=2, himidgain=1, himidfreq=0, higain=-1)
        self.assertEqual(self.panel.apply_channel(2, doc, self.sent.append), [])
        packet, = [p for p in self.sent if p[4:8] == b"pmoc"]
        self.assertAlmostEqual(struct.unpack_from("<f", packet, 60)[0], -30.25)
        self.assertEqual(sum(p[4:8] == b"  qe" for p in self.sent), 8)
        self.sent.clear()
        doc["eq"]["lowmidfreq"] = 3
        with self.assertRaises(ValueError):
            self.panel.apply_channel(2, doc, self.sent.append)
        self.assertFalse(self.sent)
