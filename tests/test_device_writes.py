import os
import struct
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication, QComboBox, QDialog, QMessageBox, QPushButton
from revelator_gui import RevelatorMainWindow
from revelator_fatchannel import DEFAULT_FC_CHANNEL, channel_packets
from revelator_library import from_legacy
from revelator_presets import (MEMORY, BLOCK_SIZE, assign_button, store_preset, encode_preset,
                               decode_preset, prepare_preset)


EMPTY = {"preset_name": "/empty/"}
ACK = b'\x08\x00\x01\x81' + bytes(4)


class SimulatedDevice:
    def __init__(self):
        self.lock = threading.RLock()
        self.connected = True
        self.preset_status = [(0, True), (2, False)]
        self.memory = {}
        self.writes = []
        self.dsp = []
        self.drop_write = False

    def poll_once(self):
        return 0.0

    def select_mic_preset(self, channel, slot):
        self.preset_status[channel] = (slot, self.preset_status[channel][1])

    def send_raw_payload(self, packet):
        if packet[12:16] != b'PmeM':
            self.dsp.append(packet)
            return ACK
        assert len(packet) == 2040
        assert packet[4:12] == b'lppA' + bytes(4)
        _, length, tag, slot, token, offset, flags, size, total = MEMORY.unpack_from(packet, 12)
        assert length == BLOCK_SIZE and not (offset or flags or token)
        if packet[:4] == b'PteS':
            assert size == total and size > 0
            assert not any(packet[41+size:])
            self.writes.append((tag, slot))
            if not self.drop_write:
                self.memory[tag, slot] = packet[41:41+size]
            return ACK
        assert packet[:4] == b'PteG'
        data = self.memory.get((tag, slot), encode_preset(EMPTY))
        prefix = struct.pack('<HBBI', 2048, 1, 129, 1) + b'ylpRlppA' + bytes(4)
        header = MEMORY.pack(b'PmeM', length, tag, slot, 0, 0, 0, len(data), len(data))
        return (prefix + header + data).ljust(2048, b'\0')


class DeviceWriteTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('revelator_presets.time.sleep'))
        self.hw = SimulatedDevice()
        self.preset = from_legacy("Mic Ä", DEFAULT_FC_CHANNEL)
        self.preset["filter"]["hpf"] = 40.455875
        self.preset["extra"] = {"small": -1, "medium": 301, "large": 33000}

    def test_write_and_readback_both_banks(self):
        for ch, slot in [(0, 16), (0, 21), (1, 22), (1, 27)]:
            result = store_preset(self.hw, ch, slot, self.preset, EMPTY)
            self.assertEqual(self.hw.writes[-1], (b'MsrP', slot))
            self.assertEqual(result, decode_preset(encode_preset(self.preset)))
            self.assertEqual(result["preset_name"], "Mic Ä")
            self.assertAlmostEqual(result["filter"]["hpf"], 40.455875, places=5)
        self.assertFalse(self.hw.dsp)

    def test_guardrails(self):
        for ch, slot in [(0, 0), (0, 15), (0, 22), (1, 21), (1, 28), (2, 28)]:
            with self.assertRaises(ValueError):
                store_preset(self.hw, ch, slot, self.preset, EMPTY)
        with self.assertRaises(RuntimeError):
            store_preset(self.hw, 0, 16, self.preset, self.preset)
        for doc in (EMPTY, dict(self.preset, extra="a"*2000), dict(self.preset, extra=[1])):
            with self.assertRaises(ValueError):
                prepare_preset(doc)
        self.assertFalse(self.hw.writes)

    def test_failed_readback_never_rewrites(self):
        self.hw.drop_write = True
        with self.assertRaisesRegex(RuntimeError, "mismatch"):
            store_preset(self.hw, 1, 26, self.preset, EMPTY)
        self.assertEqual(self.hw.writes, [(b'MsrP', 26)])

    def test_assign_button(self):
        packets, _ = channel_packets(1, self.preset)
        with self.assertRaises(ValueError):
            assign_button(self.hw, 1, 0, self.preset, EMPTY, packets)
        with self.assertRaises(ValueError):
            assign_button(self.hw, 0, 0, self.preset, EMPTY, packets)
        self.assertFalse(self.hw.writes)
        result = assign_button(self.hw, 1, 3, self.preset, EMPTY, packets)
        self.assertEqual(self.hw.writes, [(b'tatS', 3)])
        self.assertEqual(self.hw.preset_status, [(0, True), (3, False)])
        self.assertEqual(self.hw.dsp, packets)
        self.assertEqual(result["preset_name"], "Mic Ä")

    def test_gui_store_assign_cancel(self):
        self.app = QApplication.instance() or QApplication([])
        home = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home))
        self.enterContext(patch.object(RevelatorMainWindow, '_connect_device'))
        w = RevelatorMainWindow()
        self.addCleanup(w.deleteLater)
        w.meter_timer.stop()
        self.hw.config_dir = w.hw.config_dir
        w.hw = self.hw
        w._sync_mic_presets()
        w.fc_panel.show_button(1, self.preset)
        for channel, selector in w.selectors.items():
            buttons = {b.text(): b for b in selector.parentWidget().findChildren(QPushButton)}
            expected = {"Save as", "FX On" if w.fat_btns[channel].isChecked() else "FX Off"}
            if channel < 2:
                expected.update({"Store", "Assign"})
            self.assertEqual(set(buttons), expected)
            with patch.object(w, "_save_preset") as save:
                actions = buttons["Save as"].menu().actions()
                next(a for a in actions if a.text() == "Save Local Preset…").trigger()
                save.assert_called_once_with(channel)
            with patch("revelator_gui.QFileDialog.getOpenFileName", return_value=("input.json", "")), \
                    patch.object(w, "_load_channel") as load:
                next(a for a in actions if a.text() == "Load local preset…").trigger()
                load.assert_called_once_with(channel, "input.json")
            if channel == 1:
                headset = buttons

        def choose(dialog):
            dialog.findChild(QComboBox).setCurrentIndex(1)
            return QDialog.DialogCode.Accepted

        with patch.object(QDialog, 'exec', choose), patch.object(QMessageBox, 'question') as confirm, \
                patch.object(QMessageBox, 'warning') as warning:
            headset["Store"].click()
            confirm.assert_not_called()
            self.assertEqual(w.bank[23]["preset_name"], "Mic Ä")
            confirm.return_value = QMessageBox.StandardButton.No
            headset["Store"].click()
            headset["Assign"].click()
            self.assertEqual(self.hw.writes, [(b'MsrP', 23)])
            self.hw.memory[b'tatS', 3] = encode_preset(dict(self.preset, preset_name="Old"))
            confirm.return_value = QMessageBox.StandardButton.Yes
            headset["Assign"].click()
            warning.assert_not_called()
            self.assertEqual(w.mic_presets[1].currentData(), 3)
            self.assertIn("Mic Ä", w.mic_presets[1].currentText())
            backup, = (Path(self.hw.config_dir) / 'backups').glob('*.json')
            self.assertIn('Old', backup.read_text())
        w._save_timer.stop()

    def test_flash_timeout_and_late_readback(self):
        from revelator_usb import RevelatorIO44
        from unittest.mock import Mock
        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home):
            hw = RevelatorIO44()
            hw.dev = Mock()
            hw.connected = True
            hw.dev.read.return_value = ACK
            hw.send_raw_payload(b'PteSlppA' + bytes(4) + b'PmeM')
            self.assertEqual(hw.dev.read.call_args.kwargs['timeout'], 5000)
            hw.send_raw_payload(b'PteGlppA' + bytes(4) + b'PmeM')
            self.assertEqual(hw.dev.read.call_args.kwargs['timeout'], 150)
        previous = self.hw.send_raw_payload
        def delayed(packet):
            response = previous(packet)
            if packet.startswith(b'PteS'):
                return b''
            if self.hw.writes and not getattr(self.hw, 'retried', False):
                self.hw.retried = True
                return b''
            return response
        self.hw.send_raw_payload = delayed
        result = store_preset(self.hw, 0, 17, self.preset, EMPTY)
        self.assertEqual(result["preset_name"], "Mic Ä")
        self.assertEqual(self.hw.writes, [(b'MsrP', 17)])
