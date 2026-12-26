# Revelator IO 44 Control Panel for Linux

Control the **PreSonus Revelator IO 44** hardware mixer and on-device DSP from Linux. The Python 3 app uses PyQt6 for the interface and PyUSB for device control. Audio stays on the device and in your usual Linux audio stack.

> This version builds on the original work by [hpmusicante-pixel](https://github.com/hpmusicante-pixel/revelator-io44-linux) and includes improvements made with help from OpenAI Codex.

See [How the USB protocol works](PROTOCOL.md) for the connection sequence, live controls, metering and preset storage.

## 🚀 Installation

### 1. Install System Dependencies
* **Fedora:**
  ```bash
  sudo dnf install python3-pyqt6 python3-pyusb
  ```
* **Ubuntu / Debian:**
  ```bash
  sudo apt install python3-pyqt6 python3-usb
  ```
* **Arch Linux:**
  ```bash
  sudo pacman -S python-pyqt6 python-pyusb
  ```

### 2. Run the Installer
```bash
git clone https://github.com/hpmusicante-pixel/revelator-io44-linux.git
cd revelator-io44-linux
bash install.sh
```
Run the installer as your regular user. It copies the app to `~/.local/share/revelator_control/`, creates launchers in `~/.local/bin/` and offers a desktop shortcut. It uses `sudo` to install the system-wide [udev rule](udev/99-presonus-revelator.rules), which grants all local users read/write access to the matching USB device.

If you enabled login startup in an earlier version, the existing `~/.config/autostart/revelator-control.desktop` entry will now open the main window. Disable it in your desktop’s startup settings if you prefer to launch manually.

### 3. Start the control panel

Unplug and reconnect the io44 so the new rule takes effect. Launch **Revelator Control (IO 44)** from the application menu or run `~/.local/bin/revelator-control`.

**Connecting can change live audio.** The app attempts to disable Voice FX and restores saved mixer settings, including phantom power. To inspect device presets without restoring settings, use the [read-only diagnostic](#read-only-diagnostic).

USB status appears below the headset source controls. After a disconnect, plug the interface back in and click **Reconnect USB**. Closing the window quits the app and releases USB. Minimize the window to keep the mixer running.

Use **Menu → Custom Dark Theme** in the bottom-left corner to switch between the system appearance and the custom dark theme. The app remembers your choice.

On KDE Plasma, the AppImage uses the system Plasma theme plugin when the installed Qt version matches the bundled version exactly. If the plugin is missing or the versions differ, the AppImage uses its bundled Qt defaults. The installed Python version of the app uses system Qt directly.

## Mixing and monitoring

Each of the three mixes has its own faders, mutes and master level. Choose **Main Out (Line 1/2)**, **Stream Mix A** or **Stream Mix B** as the headset source. To make a separate headphone mix, select a stream mix and adjust its faders, including **Reverb Ret**.

* **Shared input controls** apply across mixes. Mic 1, Headset and stereo Line In 3/4 have gain, pan, reverb send and Fat Channel bypass. Mic 1 also has +48 V phantom power. The wheel adjusts gain and reverb in 0.1 dB steps. Double-click to restore the control's default, such as center for pan or off for reverb send.
* **Monitor**, **Headphones** and **Mic ↔ Playback** follow the device and are excluded from session recall. Select **Main Out** as the headset source to hear the blend. At center, Mic 1 and Playback use their fader levels. Turning toward −100% attenuates Playback and turning toward +100% attenuates Mic 1. The app adjusts only those two Main Out sends. Keep it running to follow front-panel changes.
* **Meters** show input, return and output levels with peak hold. The Mic 1 compressor meter estimates up to 30 dB of gain reduction from device status. Its calibration is provisional.
* **Live bars** on both graphs show relative mixer input activity. The meter scale has no verified conversion to detector dB, so the bars cannot tell you whether the gate is open or the compressor is above threshold.
* **Noise gate graph** shows how far Range lowers signals below the amber threshold. Expander mode previews a gradual 2:1 slope capped by Range. The ratio is illustrative.
* **Compressor graph** plots input (horizontal) against estimated steady-state output (vertical) in dB. The dashed diagonal shows unity and the amber line marks threshold. Attack and release affect timing, so they leave the curve unchanged.

## Fat Channel and reverb

Select **Mic**, **Headset** or **Line 3/4** in the top row of tabs below the mixer. The processing tab in the second row stays selected when you switch inputs. Drag the divider to resize the editor. Edits take effect immediately. Drag a slider, double-click it to reset, or type a value in the adjacent box.

| Tab | Controls and behavior |
| --- | --- |
| Filter & Gate | High-pass filter, gate or expander, threshold, range, attack, release and detector controls. |
| Compressor | Choose Studio, FET or Tube. Studio auto timing uses 10 ms attack and 150 ms release while retaining manual values. A 40 Hz key filter setting disables user filtering. |
| Equalizer | Standard has four individually switchable bands. Vintage and Passive approximate their curves with two shelves and two peaks. Hover over frequency indices for Hz values. |
| Output & Reverb | Limiter and EQ/compressor order apply to the selected channel. Room Size / Decay and Pre-Delay are shared across inputs. |

Switching **Type** retains edits per input until you load another preset or restart. Only active models are saved. Some DSP mappings were tested offline against Universal Control 5.1.1. An acknowledgement alone cannot confirm the resulting sound.

## Channel presets

Choose a preset beside an input. For Mic or Headset, choose **Load Device Presets** and reopen the menu after the scan to see presets in order of **Button**, **User**, **Factory**, then **Local**. The app remembers them until reconnect. Use **Save As → Load Local Preset** to load a single channel from a file. An asterisk marks edits.

| Action | Effect |
| --- | --- |
| Choose Factory, User or a file | Apply compatible processing to the selected input. Unsupported compressor and EQ models and Voice FX are skipped. |
| Choose Button | Recall one of the selected mic's two front-panel positions. The selection follows physical button changes. |
| Save As → Save Local Preset | Write a local JSON file under `~/.config/revelator_io44/presets/` in `Mic/`, `Headset/` or `Line/`. |
| Store | Save to one of six user slots for Mic or Headset. Factory slots are read-only. |
| Assign | Select a front-panel position, apply the processing live and save an independent copy there. Later edits to a user slot do not update the button. |
| Save As → Export Device Preset | Export a device slot without recalling it. |

**Assign changes live audio.** Button writes have been tested in simulation only. Presets with active Voice FX or unsupported processors can be stored but cannot be assigned. The app asks before overwriting an occupied destination and backs up readable device presets under `~/.config/revelator_io44/backups/`. It verifies device writes by reading the destination again. Allow a few seconds. If verification fails, reconnect and check the destination before retrying.

Channel presets leave mixer levels, gain, pan, phantom power, processing bypass, reverb sends and routing alone. The app saves these separately in `~/.config/revelator_io44/last_state.json`. It skips saved mic edits or selections if the physical button position changed or cannot be confirmed. On startup it converts legacy mixer presets into separate channel files, keeping originals and skipping existing destinations.

### Startup settings

Choose **Menu → Startup** to set what happens on the next launch or USB reconnect.

- **Apply Last App Settings** (default) sends the saved session to the device, including mixer levels and phantom power. Monitor volume, headphone volume and blend follow the hardware.
- **Load from Device** leaves device settings untouched. The panel reads mic gains, mic button presets and FX bypass, monitor and headphone levels, and blend. Other controls, including mixer faders and routing, show app values that may differ from the hardware. Closing without edits preserves the previous saved session.

### Read-only diagnostic

Quit the panel to release USB. From the repository root, run one of these commands to inspect device memory without GUI startup or DSP initialization.

```bash
python3 src/revelator_presets.py                         # List all 28 slots
python3 src/revelator_presets.py --slot 16               # First Mic user slot
python3 src/revelator_presets.py --export channels.json  # New file keyed by populated slot ID
```

## Keyboard volume knob (optional)

The installer adds `~/.local/bin/revelator-volume`. It needs `pactl` with JSON support (PipeWire with PulseAudio compatibility or PulseAudio). Run `~/.local/bin/revelator-volume check` to see which output it will control without changing the volume.

With the AppImage, use the same commands through `--volume`. The helper still needs `pactl` on the host. For keyboard shortcuts, use the absolute path to the AppImage followed by `--volume up` or `--volume down`.

```bash
./dist/Revelator-Control-x86_64.AppImage --volume check
./dist/Revelator-Control-x86_64.AppImage --volume up
./dist/Revelator-Control-x86_64.AppImage --volume down
```

In KDE System Settings → Keyboard → Shortcuts, add two command shortcuts. Use the full path to each command if needed.

| Key | Command |
| --- | --- |
| Volume Up | `~/.local/bin/revelator-volume up` |
| Volume Down | `~/.local/bin/revelator-volume down` |

Reassign the keys from Audio Volume when prompted. Keep the original Audio Volume actions available so the helper can invoke them via `qdbus6` for other outputs. If KDE's action is unavailable, the helper uses `wpctl` in 5% steps. Leave mute and Shift shortcuts unchanged. To undo, remove the command shortcuts and restore the two Audio Volume defaults.

When the default output is the io44, each step changes the hardware headphone level by 2 percentage points. Monitor volume, blend and desktop volume stay unchanged. The helper uses the running control panel over the session bus or accesses USB directly when the panel is closed. Restart an older panel after installing the update so it can accept requests. If USB access fails, the command reports an error instead of changing desktop volume.
