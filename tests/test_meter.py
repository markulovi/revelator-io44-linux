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
