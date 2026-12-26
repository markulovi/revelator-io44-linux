#!/usr/bin/env bash
set -e

APP_DIR="$HOME/.local/share/revelator_control"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="$HOME/.local/share/applications"
CONFIG_DIR="$HOME/.config/revelator_io44"

echo "=== Installing Revelator IO 44 Control Panel for Linux ==="
mkdir -p "$APP_DIR" "$BIN_DIR" "$APPS_DIR" "$CONFIG_DIR/presets"

cp src/*.py "$APP_DIR/"
cp assets/revelator_icon.png "$APP_DIR/"
cp -R assets/theme "$APP_DIR/"

cat << 'WRAP' > "$BIN_DIR/revelator-control"
#!/usr/bin/env bash
PYTHONPATH="$HOME/.local/share/revelator_control" exec python3 "$HOME/.local/share/revelator_control/revelator_gui.py" "$@"
WRAP
chmod +x "$BIN_DIR/revelator-control"

cat << 'WRAP' > "$BIN_DIR/revelator-volume"
#!/usr/bin/env bash
exec python3 "$HOME/.local/share/revelator_control/revelator_volume.py" "$@"
WRAP
chmod +x "$BIN_DIR/revelator-volume"

cat << DESK > "$APPS_DIR/revelator-control.desktop"
[Desktop Entry]
Type=Application
Name=Revelator Control (IO 44)
Comment=Native Hardware & DSP Control Panel for PreSonus Revelator IO 44
Exec=$BIN_DIR/revelator-control
Icon=$APP_DIR/revelator_icon.png
Terminal=false
Categories=AudioVideo;Audio;Mixer;
DESK

echo ""
DESK_DIR=$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")
SHORTCUT="$DESK_DIR/Revelator-Control.desktop"
if [[ -f "$SHORTCUT" ]]; then
    echo "-> Desktop shortcut already exists."
else
    read -p "Do you want to create a Desktop shortcut? [y/N]: " ans_desk
    if [[ "$ans_desk" =~ ^[Yy]$ ]]; then
        mkdir -p "$DESK_DIR"
        cp "$APPS_DIR/revelator-control.desktop" "$SHORTCUT"
        chmod +x "$SHORTCUT"
        echo "-> Desktop shortcut created."
    fi
fi

echo ""
RULE=99-presonus-revelator.rules
if cmp -s "udev/$RULE" "/etc/udev/rules.d/$RULE"; then
    echo "udev rule is already up to date."
else
    echo "Installing udev rule (requires sudo password)..."
    sudo cp "udev/$RULE" /etc/udev/rules.d/
    sudo udevadm control --reload-rules && sudo udevadm trigger
fi

echo ""
echo "Installation complete! Make sure Python dependencies are installed:"
echo "  Fedora: sudo dnf install python3-pyqt6 python3-pyusb"
echo "  Ubuntu/Debian: sudo apt install python3-pyqt6 python3-usb"
echo "  Arch: sudo pacman -S python-pyqt6 python-pyusb"
echo "Run 'revelator-control' or launch it from your Application Menu!"
