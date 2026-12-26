from pathlib import Path

_icons = Path(__file__).resolve().parent / "theme"
if not _icons.is_dir():
    _icons = _icons.parent.parent / "assets/theme"

DARK_STYLE = """
QMainWindow, QWidget { background-color: #121519; color: #dce3ec; font-family: 'Noto Sans', sans-serif; font-size: 12px; }
QGroupBox QLabel, QRadioButton, QSlider, QWidget#inputControls, StudioKnob, PhantomLedButton {
    background-color: transparent;
}
QSplitter::handle { background: #121519; }
QSplitter::handle:hover { background: #5ea8e6; }
QGroupBox {
    border: 1px solid #28384a;
    border-radius: 6px;
    margin-top: 12px;
    padding-top: 10px;
    font-weight: bold;
    color: #5ea8e6;
    background-color: #161a20;
}
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; }
QPushButton { background-color: #1e232c; border: 1px solid #2c3645; border-radius: 4px; padding: 6px 10px; color: #e2e8f0; }
QPushButton:hover { background-color: #252c38; border-color: #3b82c4; }
QPushButton:checked { background-color: #c93436; border-color: #e05254; font-weight: bold; }
QPushButton#fatBtn:checked { background-color: #1864ab; border-color: #339af0; font-weight: bold; }
QTabWidget::pane { border: 1px solid #28384a; border-radius: 5px; background-color: #161a20; }
QTabBar::tab { background-color: #1a1f26; color: #8fa3b8; padding: 8px 14px; border-top-left-radius: 4px; border-top-right-radius: 4px; margin-right: 2px; border: 1px solid #232b36; border-bottom: none; }
QTabBar::tab:selected { background-color: #1864ab; color: #ffffff; font-weight: bold; border-color: #2b7bc4; }
QComboBox { background-color: #1e232c; border: 1px solid #2c3c4f; border-radius: 4px; padding: 5px 8px; }
QComboBox::down-arrow { image: url("@icons/down.svg"); width: 10px; height: 6px; }
QComboBox::drop-down { border: none; background: transparent; width: 20px; }
QRadioButton::indicator { width: 13px; height: 13px; border-radius: 7px; border: 1px solid #35506b; background: #0e1115; }
QRadioButton::indicator:checked { background: #228be6; border: 2px solid #d0ebff; }
QRadioButton#phantomBtn { color: #dce3ec; font-weight: bold; font-size: 11px; }
QRadioButton#phantomBtn::indicator { width: 14px; height: 14px; border-radius: 7px; border: 1px solid #6b2c2e; background: #160d0e; }
QRadioButton#phantomBtn::indicator:checked { background: rgba(235, 59, 62, 0.85); border: 2px solid rgba(255, 145, 145, 0.95); }

QSlider::groove:horizontal, ResetSlider::groove:horizontal {
    background: #0c0e12; height: 5px; border-radius: 2px; border: 1px solid #202936;
}
QSlider::sub-page:horizontal, ResetSlider::sub-page:horizontal {
    background: #1864ab; border-radius: 2px;
}
QSlider::handle:horizontal, ResetSlider::handle:horizontal {
    background: #339af0; border: 1px solid #10141a; width: 13px; height: 13px; margin: -5px 0; border-radius: 6px;
}
QSlider::handle:horizontal:hover, ResetSlider::handle:horizontal:hover { background: #5cb3ff; }

QSlider::groove:vertical, ResetSlider::groove:vertical {
    background: #0c0e12; width: 5px; border-radius: 2px; border: 1px solid #202936;
}
QSlider::add-page:vertical, ResetSlider::add-page:vertical {
    background: #1864ab; border-radius: 2px;
}
QSlider::handle:vertical, ResetSlider::handle:vertical {
    background: #339af0; border: 1px solid #10141a; width: 15px; height: 11px; margin: 0 -6px; border-radius: 3px;
}
QSlider::handle:vertical:hover, ResetSlider::handle:vertical:hover { background: #5cb3ff; }
""".replace("@icons", str(_icons))

FAT_CHANNEL_STYLE = """
            QDoubleSpinBox { background: #101923; color: #80d5ff; padding: 1px 3px; max-height: 1.65em;
                border: 1px solid #30445a; border-radius: 4px; }
            QDoubleSpinBox:focus { border-color: #80d5ff; }
            QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {
                border: none; background: transparent; width: 18px; }
            QDoubleSpinBox::up-arrow { image: url("@icons/up.svg"); width: 9px; height: 6px; }
            QDoubleSpinBox::down-arrow { image: url("@icons/down.svg"); width: 9px; height: 6px; }
            QDoubleSpinBox QLineEdit { background: transparent; border: none; }
            QPushButton#fatBtn:checked { background: #145579; border-color: #34b5de; }
            QGroupBox QLabel { background: transparent; }
            QGroupBox:disabled { color: #798797; }
        """.replace("@icons", str(_icons))
REDUCTION_STYLE = (
            "QProgressBar { background: #20252b; color: white; border-radius: 3px; }"
            "QProgressBar::chunk { background: #985611; border-radius: 3px; }")
