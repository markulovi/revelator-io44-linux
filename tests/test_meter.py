import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from revelator_widgets import SmoothBallisticMeter


class MeterTest(unittest.TestCase):
    def test_peak_light_holds_then_clears_without_new_samples(self):
        app = QApplication.instance() or QApplication([])
        for stereo in (False, True):
            with self.subTest(stereo=stereo):
                meter = SmoothBallisticMeter(stereo)
                meter.resize(meter.width(), 165)
                self.assertEqual(meter.peak_light.interval(), 1500)
                meter.peak_light.setInterval(50)

                def light_color():
                    return meter.grab().toImage().pixelColor(2, 2).name()

                meter.push_levels(0.99, 0.99)
                self.assertEqual(light_color(), "#0d0f13")
                meter.push_levels(0 if stereo else 1, 1 if stereo else 0)
                meter.push_levels(0, 0)
                self.assertEqual(light_color(), "#ff3939")
                QTest.qWait(100)
                self.assertEqual(light_color(), "#0d0f13")

    def test_compressor_transfer(self):
        from revelator_widgets import compressor_output

        # 4:1 above -20 dB with 3 dB makeup.
        self.assertEqual(compressor_output(-40, .75, .01, -20, 3), -37)
        self.assertEqual(compressor_output(-8, .75, .01, -20, 3), -14)
        self.assertEqual(compressor_output(-20, .75, 4, -20, 3), -17.375)

    def test_compressor_graph_tracks_edits_models_and_bypass(self):
        from revelator_fatchannel import FatChannelPanel

        app = QApplication.instance() or QApplication([])
        panel = FatChannelPanel(lambda *args: None, lambda: None)
        graph = panel.graph
        panel.s_cp_th[0].setValue(-30)
        self.assertEqual(graph.params[2], -30)
        for model in ("FET", "Tube", "Studio"):
            panel.selectors["comp"].setCurrentText(model)
            self.assertIsNotNone(graph.params)
            idle = graph.grab().toImage()
            graph.set_meter(.7, True)
            self.assertNotEqual(graph.grab().toImage(), idle)
            graph.set_meter(.7, False)
            self.assertFalse(graph.fx_enabled)
        panel.btn_comp.setChecked(False)
        self.assertIsNone(graph.params)

    def test_gate_and_expander_transfer(self):
        from revelator_widgets import gate_output

        self.assertEqual(gate_output(-55, -40, False, -55), -55)
        self.assertEqual(gate_output(-56, -40, False, -55), -96)
        self.assertEqual(gate_output(-56, -40, True, -55), -57)
        self.assertEqual(gate_output(-100, -40, True, -55), -140)

    def test_gate_graph_edits_live_meter_and_channel_change(self):
        from revelator_fatchannel import FatChannelPanel

        app = QApplication.instance() or QApplication([])
        panel = FatChannelPanel(lambda *args: None, lambda: None)
        graph = panel.gate_graph
        panel.btn_gate.setChecked(True)
        panel.s_gate_th[0].setValue(-42)
        panel.s_gate_rng[0].setValue(-24)
        self.assertEqual(graph.params, (-24, 1, -42))
        idle = graph.grab().toImage()
        panel.update_input_meter(.2, True)
        live = graph.grab().toImage()
        self.assertNotEqual(live, idle)
        # Relative activity belongs only in the header, never on the dB axes.
        for graph_widget in (graph, panel.graph):
            active = graph_widget.grab().toImage()
            graph_widget.set_meter(0, True)
            silent = graph_widget.grab().toImage()
            plot = active.rect().adjusted(0, 20, 0, 0)
            self.assertNotEqual(active, silent)
            self.assertEqual(active.copy(plot), silent.copy(plot))
        panel.update_input_meter(.2, False)
        self.assertNotEqual(graph.grab().toImage(), live)
        panel.channel_tabs.setCurrentIndex(1)
        self.assertEqual(graph.level, 0)
        self.assertIsNone(graph.params)
