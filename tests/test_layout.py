import os
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from revelator_gui import QApplication, RevelatorMainWindow


class LayoutTest(unittest.TestCase):
    def test_dial_drag_uses_only_vertical_distance(self):
        from PyQt6.QtCore import QPoint, Qt
        from PyQt6.QtTest import QTest
        from revelator_widgets import ResetDial

        app = QApplication.instance() or QApplication([])
        dial = ResetDial(50)
        dial.setRange(0, 100)
        dial.setValue(50)
        dial.resize(48, 48)
        dial.show()
        changes = []
        dial.valueChanged.connect(changes.append)
        QTest.mousePress(dial, Qt.MouseButton.LeftButton, pos=QPoint(5, 24))
        QTest.mouseMove(dial, QPoint(42, 24))
        self.assertEqual(changes, [])
        QTest.mouseMove(dial, QPoint(42, 11))
        QTest.mouseMove(dial, QPoint(5, 11))
        QTest.mouseMove(dial, QPoint(24, 37))
        QTest.mouseRelease(dial, Qt.MouseButton.LeftButton, pos=QPoint(42, 37))
        self.assertEqual(changes, [60, 40])
        self.assertFalse(dial.isSliderDown())
        dial.close()

    def test_theme_menu_stays_visible_and_remembers_choice(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home), \
                patch.object(RevelatorMainWindow, "_connect_device"):
            for expected in (False, True, False):
                window = RevelatorMainWindow()
                window.resize(1280, 480)
                window.show()
                app.processEvents()
                button = window.menu_button
                action = button.menu().actions()[0]
                self.assertEqual(action.isChecked(), expected)
                self.assertEqual(bool(window.styleSheet()), expected)
                for knob in (*window.gain_knobs.values(), *window.rev_knobs.values(),
                             *window.pan_knobs.values(), *window.output_controls):
                    self.assertEqual(knob.dial.dark_theme, expected)
                    self.assertEqual(knob.readout.isHidden(), expected)
                self.assertTrue(button.isVisible())
                self.assertGreater(button.y(), window.sidebar_scroll.geometry().bottom())
                action.trigger()
                app.processEvents()
                self.assertEqual(bool(window.styleSheet()), not expected)
                knob = window.pan_knobs[0]
                self.assertEqual(knob.dial.height(), 48 if expected else 70)
                self.assertEqual(knob.readout.isHidden(), not expected)
                self.assertEqual(window.b48_1.dark_theme, not expected)
                for graph in (window.fc_panel.graph, window.fc_panel.gate_graph):
                    self.assertEqual(graph.dark_theme, not expected)
                    self.assertEqual(graph.parentWidget().title(), "Response")
                for widget in (window.fc_panel, window.fc_panel.reduction, window.masters[0]):
                    self.assertEqual(bool(widget.styleSheet()), not expected)
                window.hide()
                window.deleteLater()

    def test_sidebar_resizes_independently(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home), \
                patch.object(RevelatorMainWindow, "_connect_device"):
            window = RevelatorMainWindow()
            window.resize(1280, 720)
            window.show()
            app.processEvents()
            split = window.sidebar_split
            sidebar = window.sidebar_scroll.widget()
            layout = sidebar.layout()
            status_index = layout.indexOf(window.status_lbl)
            self.assertGreater(status_index, 0)
            self.assertEqual(layout.itemAt(status_index - 1).widget().title(), "Output Monitoring")
            self.assertEqual(layout.indexOf(window.preset_warning), status_index + 1)
            self.assertEqual(layout.indexOf(window.reconnect_btn), status_index + 2)
            self.assertEqual(window.centralWidget().layout().count(), 1)
            heights = window.mixer_split.sizes()
            split.moveSplitter(0, 1)
            narrow = split.sizes()
            split.moveSplitter(window.width(), 1)
            wide = split.sizes()
            self.assertTrue(all(narrow + wide))
            self.assertLess(narrow[0], wide[0])
            self.assertGreater(narrow[1], wide[1])
            self.assertEqual(window.mixer_split.sizes(), heights)
            window.hide()
            window.deleteLater()

    def test_fat_channel_stays_visible_across_buses(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home), \
                patch.object(RevelatorMainWindow, "_connect_device"):
            window = RevelatorMainWindow()
            window.resize(1280, 720)
            window.show()
            app.processEvents()
            self.assertEqual(window.tabs.count(), len(window.BUSES))
            window.fc_panel.channel_tabs.setCurrentIndex(1)
            from PyQt6.QtCore import QPoint, Qt
            from PyQt6.QtTest import QTest

            pan = window.pan_knobs[0]
            with patch.object(window.hw, "set_channel_pan") as set_pan:
                pan.setValue(75, emit=True)
                set_pan.assert_called_once_with(0, 0.75)
                pos = QPoint(42, 24)
                QTest.mouseClick(pan.dial, Qt.MouseButton.LeftButton, pos=pos)
                QTest.mouseDClick(pan.dial, Qt.MouseButton.LeftButton, pos=pos)
                QTest.mouseRelease(pan.dial, Qt.MouseButton.LeftButton, pos=pos)
                self.assertEqual(pan.value(), 50)
                set_pan.assert_called_with(0, 0.5)
            window.gain_knobs[0].setValue(320)
            window.rev_knobs[4].setValue(-120)
            with patch.object(window, "_safe") as send:
                for index in (1, 2, 0):
                    window.tabs.setCurrentIndex(index)
                    app.processEvents()
                    bus = window.BUSES[index][1]
                    for channel, cid in enumerate((3, 4, 6)):
                        strip = window.strips[cid, bus]
                        knobs = (window.gain_knobs[channel], window.rev_knobs[cid],
                                 window.pan_knobs[channel])
                        self.assertLess(window.input_controls[cid].geometry().right(), strip.slider.x())
                        self.assertLess(knobs[0].y(), knobs[1].y())
                        self.assertLess(knobs[1].y(), knobs[2].y())
                        for control in knobs:
                            self.assertTrue(strip.isAncestorOf(control))
                            self.assertTrue(control.isVisible())
                    self.assertTrue(window.strips[3, bus].isAncestorOf(window.b48_1))
                    self.assertEqual(window.gain_knobs[0].value(), 320)
                    self.assertEqual(window.rev_knobs[4].value(), -120)
                send.assert_not_called()
            for index, (_, bus) in enumerate(window.BUSES):
                window.tabs.setCurrentIndex(index)
                window.mixer_split.setSizes([0, 720] if index == 0 else [720, 0])
                app.processEvents()
                self.assertTrue(all(window.mixer_split.sizes()))
                self.assertTrue(window.masters[bus].isVisible())
                self.assertTrue(window.fc_panel.isVisible())
                self.assertEqual(window.fc_panel.cur_ch, 1)
            window.hide()
            window.deleteLater()

    def test_startup_source_persists_and_device_mode_skips_writes(self):
        from revelator_usb import RevelatorIO44

        app = QApplication.instance() or QApplication([])
        modes = []

        def connect(hw, auto_init):
            modes.append(auto_init)
            hw.connected = True
            hw.live_gain1 = 31.5
            hw.output_levels = (0.25, 0.5, -0.2)
            hw.preset_status = ((0, False), (2, True))
            return True, "Connected"

        def choices(window):
            menu = window.menu_button.menu()
            return next(a.menu() for a in menu.actions() if a.text() == "Startup").actions()

        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home), \
                patch.object(RevelatorIO44, "connect", connect), \
                patch.object(RevelatorIO44, "send_raw_payload") as send, \
                patch.object(RevelatorMainWindow, "_read_button_presets"), \
                patch.object(QApplication, "quit"):
            first = RevelatorMainWindow()
            device, saved = choices(first)
            self.assertTrue(saved.isChecked())
            first.gain_knobs[0].setValue(120)
            device.trigger()
            self.assertFalse(saved.isChecked())
            first.close()
            send.reset_mock()

            second = RevelatorMainWindow()
            device, saved = choices(second)
            self.assertTrue(device.isChecked())
            self.assertEqual(second.gain_knobs[0].value(), 315)
            self.assertEqual(second.blend_knob.value(), -20)
            self.assertFalse(second.fat_btns[0].isChecked())
            saved.trigger()
            second.close()
            send.assert_not_called()

            with patch.object(RevelatorIO44, "set_mixer_send") as mixer:
                third = RevelatorMainWindow()
                self.assertEqual(modes, [True, False, True])
                self.assertEqual(third.gain_knobs[0].value(), 120)
                self.assertEqual(mixer.call_count, len(third.strips))
                third.close()

    def test_reconnect_after_usb_loss(self):
        import errno
        import usb.core
        from revelator_usb import RevelatorIO44

        app = QApplication.instance() or QApplication([])

        def connect(hw, auto_init):
            hw.connected = True
            return True, "Connected"

        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home), \
                patch.object(RevelatorIO44, "connect", connect), \
                patch.object(RevelatorMainWindow, "_read_button_presets"):
            window = RevelatorMainWindow()
            self.assertTrue(window.reconnect_btn.isHidden())
            self.assertFalse(window.scan_timer.isActive())
            menu = window.menu_button.menu()
            actions = {action.text(): action for action in menu.actions()}
            lost = usb.core.USBError("Device removed", errno=errno.ENODEV)
            with patch.object(window.hw, "poll_once", side_effect=lost):
                window.hw._start_polling()
                window.hw._poll_thread.join(timeout=1)
            window._update_meters()
            self.assertFalse(window.reconnect_btn.isHidden())
            self.assertIn("disconnected", window.status_lbl.text())
            with patch.object(window.hw, "connect", return_value=(False, "USB error")):
                window.reconnect_btn.click()
                self.assertFalse(window.reconnect_btn.isHidden())
                self.assertIn("USB error", window.status_lbl.text())
            actions["Reconnect USB"].trigger()
            self.assertTrue(window.reconnect_btn.isHidden())
            self.assertFalse(window.scan_timer.isActive())
            window.deleteLater()
