#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
[[ $(uname -sm) == 'Linux x86_64' ]] || { echo "Requires x86_64 Linux" >&2; exit 1; }

python=build/venv/bin/python
if [[ ! -x $python ]]; then
    python3 -m venv --system-site-packages build/venv
fi
"$python" -c 'import PyQt6.QtWidgets, PyQt6.QtDBus, usb.core'
if ! "$python" -c 'import PyInstaller' 2>/dev/null; then
    "$python" -m pip install PyInstaller==6.22.3
fi

download() {
    if [[ ! -s build/$1 ]]; then
        curl -fL "https://github.com/AppImage/$2/releases/download/continuous/$3" -o "build/$1.part"
        mv "build/$1.part" "build/$1"
    fi
}
download appimagetool appimagetool appimagetool-x86_64.AppImage
download runtime-x86_64 type2-runtime runtime-x86_64
chmod +x build/appimagetool

mkdir -p dist
appdir=$(mktemp -d "$PWD/build/AppDir.XXXXXXXX")
trap 'rm -rf "$appdir"' EXIT
sip_module=$("$python" -c "import PyQt6.sip; print(PyQt6.sip.__file__)")
"$python" -m PyInstaller --noconfirm --onedir --name revelator-control \
    --specpath build --distpath "$appdir/usr" --workpath build/pyinstaller \
    --add-binary "$sip_module:PyQt6" \
    --add-data "$PWD/assets/revelator_icon.png:." \
    --add-data "$PWD/assets/theme:theme" \
    --add-binary /usr/lib/libusb-1.0.so.0:. "$PWD/src/revelator_gui.py"

cat > "$appdir/AppRun" <<'RUN'
#!/bin/sh
exec "$(dirname "$0")/usr/revelator-control/revelator-control" "$@"
RUN
chmod +x "$appdir/AppRun"
cp assets/revelator_icon.png "$appdir/revelator-control.png"
ln -s revelator-control.png "$appdir/.DirIcon"
cp LICENSE "$appdir/"
cat > "$appdir/revelator-control.desktop" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=Revelator Control (IO 44)
Exec=revelator-control
Icon=revelator-control
Categories=AudioVideo;Audio;Mixer;
Terminal=false
DESKTOP

chmod -R a+rX "$appdir"
ARCH=x86_64 build/appimagetool --appimage-extract-and-run \
    --runtime-file "$PWD/build/runtime-x86_64" "$appdir" \
    "$PWD/dist/Revelator-Control-x86_64.AppImage"
