import json
import unittest
from unittest.mock import Mock, patch

import revelator_volume as volume


class VolumeTest(unittest.TestCase):
    def test_only_default_sink_counts(self):
        sinks = [{"name": "other", "properties": {}},
                 {"name": "io44", "properties": {
                     "device.vendor.id": "0x194f", "device.product.id": "0x0424"}}]
        for name, expected in (("other", False), ("io44", True)):
            with patch("subprocess.check_output", side_effect=[name + "\n", json.dumps(sinks)]):
                self.assertEqual(volume.is_revelator_default(), expected)

    def test_headphone_limits_and_missing_readback(self):
        hw = Mock()
        for start, delta, expected in ((.21, 2, 23), (.99, 2, 100), (.01, -2, 0)):
            hw.poll_once.return_value = start
            self.assertEqual(volume.RevelatorIO44.adjust_phones(hw, delta), expected)
            hw.set_phones_volume.assert_called_with(expected / 100)
        hw.reset_mock()
        hw.poll_once.return_value = None
        with self.assertRaises(RuntimeError):
            volume.RevelatorIO44.adjust_phones(hw, 2)
        hw.set_phones_volume.assert_not_called()

    def test_kde_and_fallback(self):
        with patch("subprocess.run") as run:
            volume.desktop_volume("down")
            self.assertEqual(run.call_args.args[0][-1], "decrease_volume")
            run.side_effect = [FileNotFoundError(), None]
            volume.desktop_volume("up")
            self.assertEqual(run.call_args.args[0][-2:], ["@DEFAULT_AUDIO_SINK@", "5%+"])

    def test_cli_headphones_and_check(self):
        import tempfile
        with tempfile.TemporaryDirectory() as runtime, \
                patch.dict(volume.os.environ, XDG_RUNTIME_DIR=runtime), \
                patch.object(volume, "QCoreApplication"), \
                patch.object(volume, "is_revelator_default", return_value=True), \
                patch.object(volume, "headphones", return_value=42) as phones, \
                patch.object(volume, "desktop_volume") as desktop, \
                patch("builtins.print") as output:
            volume.main(["check"])
            output.assert_called_once_with("Revelator io44 headphones")
            phones.assert_not_called()
            for direction, delta in (("up", 2), ("down", -2)):
                volume.main([direction])
                phones.assert_called_with(delta)
            desktop.assert_not_called()

    def test_host_commands_use_original_library_path(self):
        with patch.object(volume.sys, "frozen", True, create=True), \
                patch.object(volume.sys, "_MEIPASS", "/bundle", create=True), \
                patch.dict(volume.os.environ, clear=True, LD_LIBRARY_PATH="/bundle",
                           QT_PLUGIN_PATH="/bundle/plugins"):
            self.assertNotIn("LD_LIBRARY_PATH", volume.host_environment())
            volume.os.environ["LD_LIBRARY_PATH_ORIG"] = "/host"
            env = volume.host_environment()
            self.assertEqual(env["LD_LIBRARY_PATH"], "/host")
            self.assertNotIn("QT_PLUGIN_PATH", env)
            self.assertEqual(volume.os.environ["LD_LIBRARY_PATH"], "/bundle")
