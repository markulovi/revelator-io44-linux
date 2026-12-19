import os
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from revelator_gui import QApplication, RevelatorMainWindow


class CloseTest(unittest.TestCase):
    def test_close_saves_state_disconnects_and_quits(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home), \
                patch.object(RevelatorMainWindow, "_connect_device"), \
                patch.object(QApplication, "quit") as quit_app:
            window = RevelatorMainWindow()
            self.assertFalse(window.windowIcon().pixmap(32, 32).isNull())
            window.show()
            with patch.object(window.hw, "disconnect") as disconnect:
                self.assertTrue(window.close())
                disconnect.assert_called_once_with()
            self.assertTrue(os.path.isfile(window.last_state_path))
            quit_app.assert_called_once_with()
