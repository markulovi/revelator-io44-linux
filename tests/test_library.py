import copy
import json
import os
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from revelator_gui import QApplication, RevelatorMainWindow
from revelator_fatchannel import DEFAULT_FC_CHANNEL
from revelator_library import ChannelLibrary, from_legacy, write_json


class LibraryTest(unittest.TestCase):
    def test_migration(self):
        with TemporaryDirectory() as home:
            lib = ChannelLibrary(home)
            original = lib.root / "Old.json"
            write_json(original, {"gains": {"0": 42}, "pans": {}, "fat_on": {},
                                  "fat_channels": {str(c): DEFAULT_FC_CHANNEL for c in range(3)}})
            before = original.read_bytes()
            self.assertEqual(lib.migrate(), [])
            for ch in range(3):
                path, = lib.files(ch)
                doc = json.loads(path.read_text())
                self.assertEqual(doc["preset_name"], "Old")
                self.assertEqual(doc["comp"]["attack"], .01)
                self.assertFalse({"gains", "pans", "fat_on", "fat_channels"} & doc.keys())
            path.write_text("unchanged")
            self.assertEqual(lib.migrate(), [])
            self.assertEqual(path.read_text(), "unchanged")
            self.assertEqual(original.read_bytes(), before)


class ChannelTest(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        home = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home))
        self.enterContext(patch.object(RevelatorMainWindow, "_connect_device"))
        self.w = RevelatorMainWindow()
        self.w.hw.connected = True
        self.w.hw.preset_status = ((0, True), (2, False))
        self.w._sync_mic_presets()
        self.send = self.enterContext(patch.object(self.w.hw, "send_raw_payload", return_value=b'\x08\x00\x01\x81' + bytes(4)))
        self.doc = from_legacy("Example", DEFAULT_FC_CHANNEL)
        self.doc["comp"]["ratio"] = 2.471678
        self.doc["voicefx"] = {"on": 0, "unknown": [1, 2]}
        self.doc["filter"]["hpf"] = 40.455875
        self.doc["icon_id"] = "mic"

    def tearDown(self):
        self.w.meter_timer.stop()
        self.w._save_timer.stop()
        self.w.hw.disconnect()
        self.w.deleteLater()

    def test_load_device_presets_on_demand(self):
        local = self.w.library.directory(1) / "Local.json"
        write_json(local, self.doc)
        self.w._refresh_presets()
        combo = self.w.selectors[1]
        with patch("revelator_gui.read_slot", return_value=self.doc) as read:
            combo.activated.emit(combo.findData("scan"))
            read.assert_not_called()
            self.assertTrue(self.w.scan_timer.isActive())
            for _ in range(15):
                self.w._scan_slot()
            self.assertEqual([call.args[1] for call in read.call_args_list],
                             [*range(22, 28), *range(8, 16)])
        self.assertFalse(self.w.scan_timer.isActive())
        self.assertEqual(combo.currentData(), 2)
        self.assertEqual(combo.findData("scan"), -1)
        self.assertEqual([combo.itemData(i) for i in range(combo.count())],
                         [2, 3, *[f"device:{i}" for i in (*range(22, 28), *range(8, 16))], str(local)])
        self.assertGreaterEqual(self.w.selectors[0].findData("scan"), 0)
        self.send.assert_not_called()

    def test_load_edit_save(self):
        before = self.w._collect_state()
        self.w.bank = {0: self.doc, 22: self.doc}
        self.w._refresh_presets()
        combo = self.w.selectors[1]
        self.assertEqual(combo.findData("device:0"), -1)
        combo.activated.emit(combo.findData("device:22"))
        self.w._sync_mic_presets()
        self.assertEqual(combo.currentData(), "device:22")
        self.assertFalse(self.w.fat_btns[1].isChecked())
        after = self.w._collect_state()
        before["fat_channels"]["1"] = self.doc
        self.assertEqual(after.pop("channel_sources"), {"1": {"slot": 2, "edited": False, "source": "device:22"}})
        before.pop("channel_sources")
        self.assertEqual(before, after)
        panel = self.w.fc_panel
        panel.s_cp_th[0].setValue(-31)
        self.assertEqual(self.doc["comp"]["threshold"], -18)
        self.assertTrue(combo.currentText().endswith(" *"))
        for call in self.send.call_args_list:
            packet = call.args[0]
            self.assertIn(packet[4:8], [b"pmoc", b" tpo", b" mil", b"etag", b"  qe", b"tlif"])
            self.assertEqual(struct.unpack_from("<I", packet, 8)[0], 1)
        self.send.reset_mock()
        with patch("revelator_gui.QInputDialog.getText", return_value=("Backup", True)):
            self.w._save_preset(1)
        self.send.assert_not_called()
        expected = copy.deepcopy(self.doc)
        expected["comp"]["threshold"] = -31
        expected["preset_name"] = "Backup"
        saved, = self.w.library.files(1)
        self.assertEqual(json.loads(saved.read_text()), expected)
        self.assertFalse(combo.currentText().endswith(" *"))
        self.w.hw.preset_status = ((0, True), (3, False))
        self.w._sync_mic_presets()
        self.assertEqual(combo.currentData(), 3)

    def test_unsupported_models_preserved(self):
        self.doc["comp"] = {"on": 1, "peak": 33, "gain": 55}
        self.doc["voicefx"]["on"] = 1
        panel = self.w.fc_panel
        skipped = panel.apply_channel(0, self.doc, self.send)
        self.assertEqual(skipped, ["compressor", "Voice FX"])
        self.assertFalse(panel.btn_comp.isEnabled())
        self.assertIn("Missing or unrecognized preset settings for compressor", self.w.preset_warning.text())
        panel.channel_tabs.setCurrentIndex(2)
        self.assertTrue(self.w.preset_warning.isHidden())
        panel.channel_tabs.setCurrentIndex(0)
        self.assertFalse(self.w.preset_warning.isHidden())
        self.assertFalse(any(c.args[0][4:8] == b"pmoc" for c in self.send.call_args_list))
        self.assertEqual(panel.export_state()["0"], self.doc)

    def test_session_respects_device_slot_changes(self):
        state = self.w._collect_state()
        state["fat_channels"]["1"] = self.doc
        state["channel_sources"] = {"1": {"slot": 2, "edited": True, "source": "device:22"}}
        self.w._restore_channels(state)
        self.w._sync_mic_presets()
        self.assertEqual(self.w.fc_panel.presets[1], self.doc)
        self.assertEqual(self.w.overrides[1], "device:22")
        self.assertIn(1, self.w.fc_panel.dirty)
        self.assertTrue(self.send.called)
        self.send.reset_mock()
        self.w.hw.preset_status = ((0, True), (3, True))
        self.w._restore_channels(state)
        self.send.assert_not_called()
        self.assertNotIn(1, self.w.overrides)

    def test_invalid_load_is_atomic(self):
        with self.assertRaises(ValueError):
            self.w.fc_panel.apply_channel(0, self.w._collect_state(), self.send)
        self.doc["comp"]["gain"] = float('nan')
        with self.assertRaises(ValueError):
            self.w.fc_panel.apply_channel(0, self.doc, self.send)
        self.send.assert_not_called()
