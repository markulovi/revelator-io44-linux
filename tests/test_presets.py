import json
import os
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QListWidget, QPushButton
from revelator_gui import RevelatorMainWindow
from revelator_presets import read_slot


def response(slot, name):
    data = b'{i\x0bpreset_nameSi' + bytes([len(name)]) + name + b'i\x04gate{i\x02ond\x3f\x80\0\0}}'
    prefix = b'\0\x08\x01\x81\x01\0\0\0ylpRlppA\0\0\0\0PmeM\xec\x07\0\0MsrP'
    return (prefix + struct.pack('<I7xHI', slot, len(data), len(data)) + data).ljust(2048, b'\0')


class PresetTest(unittest.TestCase):
    def test_get_only(self):
        hw = Mock()
        hw.send_raw_payload.return_value = response(16, b'Test')
        preset = read_slot(hw, 16)
        self.assertEqual(preset, {'preset_name': 'Test', 'gate': {'on': 1.0}})
        hw.send_raw_payload.assert_called_once_with(
            b'PteGlppA\0\0\0\0PmeM\xec\x07\0\0MsrP\x10'.ljust(2040, b'\0'))

    def test_bad_reply(self):
        hw = Mock()
        valid = response(0, b'Test')
        for packet in [b'', valid[:-1], response(1, b'Test'),
                       valid[:45] + bytes(4) + valid[49:], valid[:49] + bytes(1999)]:
            hw.send_raw_payload.return_value = packet
            with self.assertRaises((ValueError, TimeoutError)):
                read_slot(hw, 0)
        hw.reset_mock()
        with self.assertRaises(ValueError):
            read_slot(hw, 28)
        hw.send_raw_payload.assert_not_called()

    def test_browser(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home), \
                patch.object(RevelatorMainWindow, '_connect_device'):
            window = RevelatorMainWindow()
            self.assertIsNone(window.menuWidget())
            window.hw.connected = True
            path = Path(home) / 'channel.json'
            rows = []

            def export():
                dialog = app.activeModalWidget()
                listing = dialog.findChild(QListWidget)
                rows.append(listing.count())
                listing.setCurrentRow(0)
                dialog.findChild(QPushButton).click()
                dialog.reject()

            with patch('revelator_gui.read_slot', return_value={'preset_name': 'Test'}), \
                    patch('revelator_gui.QFileDialog.getSaveFileName', return_value=(str(path), '')) as save_file:
                QTimer.singleShot(500, export)
                save = next(b for b in window.findChildren(QPushButton) if b.text() == "Save As")
                next(a for a in save.menu().actions() if a.text() == "Export Device Preset").trigger()
            self.assertEqual(save_file.call_args.args[2], "Mic - Test.json")
            self.assertEqual(rows, [28])
            self.assertEqual(json.loads(path.read_text()), {'preset_name': 'Test'})
            window.hw.connected = False
            window.deleteLater()


class MicSelectorTest(unittest.TestCase):
    @staticmethod
    def status(mic, headset, flags=0):
        response = bytearray(240)
        response[20:24] = b'tSaJ'
        struct.pack_into('<3I', response, 196, mic, headset, flags)
        return response

    def test_select_and_follow_front_panel(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home), \
                patch.object(RevelatorMainWindow, '_connect_device'):
            window = RevelatorMainWindow()
            hw = window.hw
            hw.connected = True
            with patch.object(hw, 'send_raw_payload', return_value=self.status(0, 2, 32)) as send:
                hw.poll_once()
                send.reset_mock()
                window._sync_mic_presets()
                self.assertFalse(window.fat_btns[0].isChecked())
                self.assertTrue(window.fat_btns[1].isChecked())
                self.assertEqual(window.mic_presets[0].currentData(), 0)
                self.assertEqual(window.mic_presets[1].currentData(), 2)
                send.assert_not_called()
                for ch, slot in [(0, 2), (1, 0), (0, 16), (1, 22), (2, 4)]:
                    with self.assertRaises(ValueError):
                        hw.select_mic_preset(ch, slot)
                send.assert_not_called()
                ack = b'\x08\x00\x01\x81' + bytes(4)
                for ch, slot in [(0, 1), (1, 3)]:
                    send.side_effect = [ack, self.status(1, 2 + ch)]
                    window.mic_presets[ch].activated.emit(1)
                    self.assertEqual(send.call_count, 2)
                    self.assertEqual(send.call_args_list[0].args[0],
                                     b'PteSlppA' + bytes(4) + b'iraP' +
                                     struct.pack('<IIII', 20, ch, 16, slot))
                    self.assertEqual(window.mic_presets[ch].currentData(), slot)
                    send.reset_mock()
                send.side_effect = [ack, self.status(1, 3)]
                with self.assertRaises(RuntimeError):
                    hw.select_mic_preset(1, 2)
                hw.disconnect()
                window._sync_mic_presets()
                self.assertFalse(window.mic_presets[0].isEnabled())
            window.deleteLater()

    def test_button_labels(self):
        from revelator_presets import button_name
        hw = Mock()
        hw.send_raw_payload.return_value = response(2, b'Test').replace(b'MsrP', b'tatS')
        self.assertEqual(button_name(hw, 2), 'Test')
        self.assertEqual(hw.send_raw_payload.call_args.args[0][20:24], b'tatS')
        hw.send_raw_payload.return_value = hw.send_raw_payload.return_value[:42] + b'\x02' + bytes(2005)
        self.assertEqual(button_name(hw, 2), '')

    def test_device_sliders_follow_slots_without_writes(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home), \
                patch.object(RevelatorMainWindow, '_connect_device'):
            window = RevelatorMainWindow()
            hw = window.hw
            hw.connected = True
            panel = window.fc_panel
            mic = dict(preset_name='A', filter={'hpf': 40.45},
                       gate=dict(on=0, threshold=-24, range=-60, release=.5),
                       comp=dict(on=1, threshold=-32, ratio=2.47, attack=.02, release=.15, gain=18),
                       limit=dict(limiteron=1, threshold=-3),
                       eq={'eqallon': 1, **{f'{k}{i}': v for i in range(1, 5)
                           for k, v in [('eqfreq', [100, 260, 1200, 5000][i-1]),
                                        ('eqgain', -1.5), ('eqq', 2.3)]}})
            headset = dict(mic, preset_name='B', gate=dict(on=1, threshold=-48, range=-84, release=.5))
            with patch('revelator_gui.read_button', side_effect=[mic, None, headset, None]):
                window._read_button_presets()
            with patch.object(hw, 'send_raw_payload') as send:
                hw.preset_status = ((0, True), (3, True))
                window._sync_mic_presets()
                self.assertEqual(panel.cur_ch, 0)
                self.assertEqual(panel.s_cp_th[0].value(), -32)
                self.assertEqual(panel.s_cp_rat[0].value(), 25)
                self.assertEqual(panel.s_cp_att[0].value(), 20)
                self.assertEqual(panel.s_cp_mk[0].value(), 180)
                self.assertEqual(panel.eq_controls[1][1][0].value(), -15)
                self.assertEqual(panel.ch_states[0]['lim_th'], -30)
                self.assertFalse(panel.btn_gate.isChecked())
                hw.preset_status = ((0, True), (2, True))
                window._sync_mic_presets()
                self.assertEqual(panel.channel_tabs.currentIndex(), 1)
                self.assertTrue(panel.btn_gate.isChecked())
                self.assertEqual(panel.s_gate_rng[0].value(), -84)
                self.assertTrue(window.preset_warning.isHidden())
                hw.preset_status = ((0, False), (2, True))
                window._sync_mic_presets()
                self.assertEqual(panel.cur_ch, 1)
                hw.preset_status = ((1, True), (2, True))
                window._sync_mic_presets()
                self.assertIn('local', window.preset_warning.text())
                self.assertEqual(panel.s_cp_th[0].value(), -32)
                send.assert_not_called()
            hw.disconnect()
            window.deleteLater()
