import os
import struct
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from revelator_gui import QApplication, RevelatorMainWindow


class OutputTest(unittest.TestCase):
    def test_device_startup_only_requests_status(self):
        from revelator_usb import RevelatorIO44

        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home):
            hw = RevelatorIO44()

        def open_device():
            hw.dev = Mock(bus=1, address=2)
            hw.connected = True

        with patch.object(hw, "open_control_interface", open_device), \
                patch.object(hw, "_drain_in"), patch.object(hw, "_start_polling"), \
                patch.object(hw, "init_dsp_from_capture") as init, \
                patch.object(hw, "send_raw_payload", return_value=b"") as send:
            ok, message = hw.connect(auto_init=False)
            self.assertTrue(ok, message)
            init.assert_not_called()
            send.assert_called_once()
            self.assertTrue(send.call_args.args[0].startswith(b"PteGlppA"))

    def test_mic_gain_from_status_packet(self):
        from revelator_usb import RevelatorIO44

        packet = bytearray(240)
        packet[20:24] = b"tSaJ"
        struct.pack_into("<f", packet, 28 + 27 * 4, 0.875)
        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home):
            hw = RevelatorIO44()
        with patch.object(hw, "send_raw_payload", side_effect=[packet, packet[:100]]):
            hw.poll_once()
            self.assertEqual(hw.mic1_comp_gain, 0.875)
            hw.poll_once()
            self.assertIsNone(hw.mic1_comp_gain)

    def test_front_panel_and_knob_writes(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home), \
                patch.object(RevelatorMainWindow, "_connect_device"):
            window = RevelatorMainWindow()
            window.show()
            app.processEvents()
            hw = window.hw
            hw.connected = True
            response = bytearray(240)
            response[20:24] = b"tSaJ"
            struct.pack_into("<3f", response, 208, .2, 0, 1)
            with patch.object(hw, "send_raw_payload", return_value=response) as send, \
                    patch.object(hw, "set_mixer_send") as mixer:
                hw.poll_once()
                send.reset_mock()
                window._update_meters()
                knobs = window.output_controls
                for left, right in zip(knobs, knobs[1:]):
                    self.assertEqual(left.y(), right.y())
                    self.assertLess(left.geometry().right(), right.x())
                for radio in window.ph_radios.values():
                    self.assertGreater(radio.y(), knobs[2].geometry().bottom())
                self.assertEqual([s.value() for s in knobs], [0, 20, 100])
                send.assert_not_called()
                self.assertEqual(mixer.call_args_list, [call(0, 3, -96), call(0, 0, 0)])
                for knob, parameter in zip(knobs, (2, 1, 10)):
                    knob.setValue(50, emit=True)
                    send.assert_called_once_with(
                        b"PteSlppA" + bytes(4) + b"araP" +
                        struct.pack("<IIIf", 20, 0, parameter, .5)
                    )
                    send.reset_mock()
                QTest.mousePress(knobs[0].dial, Qt.MouseButton.LeftButton)
                dragged_value = knobs[0].value()
                struct.pack_into("<3f", response, 208, .3, .1, -.5)
                hw.poll_once()
                send.reset_mock()
                window._update_meters()
                self.assertEqual([s.value() for s in knobs], [dragged_value, 30, -50])
                QTest.mouseRelease(knobs[0].dial, Qt.MouseButton.LeftButton)
                window._update_meters()
                self.assertEqual([s.value() for s in knobs], [10, 30, -50])
                send.assert_not_called()
                for percent in (-100, 0, 100):
                    knobs[2].setValue(percent, emit=True)
                    self.assertEqual(send.call_args.args[0][-4:], struct.pack("<f", percent / 100))
                    send.reset_mock()
                self.assertEqual(mixer.call_args_list[-2:], [call(0, 3, -96), call(0, 0, 0)])
                mixer.reset_mock()
                struct.pack_into("<f", response, 216, -1)
                hw.poll_once()
                window._update_meters()
                window._update_meters()
                self.assertEqual(mixer.call_args_list, [call(0, 0, -96), call(0, 3, 0)])
                window.strips[0, 0].slider.setValue(-60)
                mixer.assert_called_with(0, 0, -96)
                window.masters[0].slider.setValue(-30)
                mixer.assert_any_call(0, 3, -3)
                window.strips[3, 0].mute_btn.setChecked(True)
                mixer.reset_mock()
                knobs[2].setValue(0, emit=True)
                self.assertEqual(mixer.call_args_list, [call(0, 0, -9), call(0, 3, -96)])
                hw.disconnect()
                window._update_meters()
                self.assertFalse(any(s.isEnabled() for s in knobs))
