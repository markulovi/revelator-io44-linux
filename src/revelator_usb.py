import errno
import os, json, struct, threading, time
import usb.core, usb.util

class RevelatorIO44:
    VID, PID, INTF, ALT, EP_OUT, EP_IN = 0x194F, 0x0424, 5, 1, 0x01, 0x81

    def __init__(self):
        self.dev = None
        self.seq = 1
        self.connected = False
        self.output_levels = None
        self.mic1_comp_gain = None
        self.preset_status = None
        # Preset transfers hold this lock across multiple calls to send_raw_payload, which locks again.
        self.lock = threading.RLock()
        # Each meter exposes a normalized (left, right) pair in [0, 1]. Mono inputs repeat the same value.
        self.meters: dict[str, tuple[float, float]] = {}
        self.live_gain1 = 24.0
        self.live_gain2 = 18.0
        self._stop_evt = threading.Event()
        self._pause_poll = False
        self._poll_thread = None
        self.config_dir = os.path.expanduser("~/.config/revelator_io44")
        os.makedirs(os.path.join(self.config_dir, "presets"), exist_ok=True)

    def _unlock_xmos(self):
        with self.lock:
            for bmReq, bReq, wVal, wIdx, wLen in [
                (0xC0, 0xA5, 0x0000, 0x0004, 16),
                (0xC0, 0xA5, 0x0000, 0x0004, 112),
                (0xA1, 0x02, 0x0100, 0x0005, 1),
                (0xA1, 0x01, 0x0100, 0x0005, 4),
                (0xC1, 0x00, 0x0000, 0x0005, 2),
                (0xC1, 0x01, 0x0000, 0x0005, 4),
                (0xC1, 0x01, 0x0100, 0x0005, 4),
            ]:
                try:
                    self.dev.ctrl_transfer(bmReq, bReq, wVal, wIdx, wLen, timeout=300)
                except Exception:
                    pass

    def open_control_interface(self):
        dev = usb.core.find(idVendor=self.VID, idProduct=self.PID)
        if dev is None:
            raise RuntimeError("Revelator IO 44 not detected on USB")
        if dev.is_kernel_driver_active(self.INTF):
            dev.detach_kernel_driver(self.INTF)
        usb.util.claim_interface(dev, self.INTF)
        dev.set_interface_altsetting(interface=self.INTF, alternate_setting=self.ALT)
        self.dev = dev
        self.connected = True

    def connect(self, auto_init: bool = True) -> tuple[bool, str]:
        self.disconnect()
        try:
            self.open_control_interface()
            dev = self.dev
            self._unlock_xmos()
            self._drain_in()
            if auto_init:
                self.init_dsp_from_capture()
                try:
                    self.set_voice_fx(0)
                except Exception:
                    # Only on Voice FX failure, unmute headphones and reset all three bus masters to unity.
                    self.set_phones_mute(False)
                    for b in (0, 1, 2):
                        self.set_bus_master(b, 0.0)
            self.poll_once()
            self._start_polling()
            return True, f"Connected & Ready (Bus {dev.bus}, Addr {dev.address})"
        except Exception as e:
            self.dev = None
            self.connected = False
            return False, f"USB Error: {e}"

    def disconnect(self):
        self._stop_evt.set()
        if self._poll_thread and self._poll_thread.is_alive():
            self._poll_thread.join(timeout=0.5)
        if self.dev is not None:
            try:
                usb.util.release_interface(self.dev, self.INTF)
            except Exception:
                pass
        self.dev = None
        self.connected = False
        self.output_levels = None
        self.mic1_comp_gain = None
        self.preset_status = None

    def _drain_in(self):
        if not self.dev:
            return
        with self.lock:
            for _ in range(12):
                try:
                    self.dev.read(self.EP_IN, 4096, timeout=15)
                except Exception:
                    break

    def _next_seq(self) -> int:
        s = self.seq
        self.seq = (self.seq + 1) & 0xFFFFFFFF
        return s if s != 0 else 1

    def send_raw_payload(self, body: bytes, read_reply: bool = True) -> bytes:
        with self.lock:
            if not self.connected or self.dev is None:
                raise RuntimeError("Device not connected")
            seq = self._next_seq()
            pkt = struct.pack("<HBBI", 8 + len(body), 0x01, 0x01, seq) + body
            try:
                self.dev.write(self.EP_OUT, pkt, timeout=250)
            except usb.core.USBTimeoutError:
                return b""
            if not read_reply:
                return b""
            try:
                # Flash commits can take seconds. Wait for the ACK before reading back.
                flash = body.startswith(b"PteSlppA" + bytes(4) + b"PmeM")
                return bytes(self.dev.read(self.EP_IN, 4096, timeout=5000 if flash else 150))
            except usb.core.USBTimeoutError:
                return b""

    @staticmethod
    def _norm(v: float) -> float:
        if v != v or v <= 0.065:
            return 0.0
        return min(1.0, (v - 0.065) / 2.35)

    def poll_once(self):
        jast_body = b"PteG" + b"lppA" + struct.pack("<I", 0) + b"tSaJ" + struct.pack("<I", 0xdc) + (b"\x00" * 212)
        resp = self.send_raw_payload(jast_body, read_reply=True)
        if len(resp) >= 240 and resp[20:24] == b"tSaJ":
            # JaSt includes two absolute front-panel slot IDs and bypass flags.
            mic, headset, flags = struct.unpack_from("<3I", resp, 196)
            self.preset_status = (
                ((mic, not flags & 32), (headset, not flags & 64))
                if mic in (0, 1) and headset in (2, 3) else None
            )
            v = struct.unpack("<53f", resp[28:240])
            self.mic1_comp_gain = v[27] if 0 <= v[27] <= 1 else None
            # JaSt reports headphones, monitor and mic/playback blend.
            phones, monitor, blend = v[45:48]
            if 0 <= phones <= 1 and 0 <= monitor <= 1 and -1 <= blend <= 1:
                self.output_levels = (monitor, phones, blend)
            n = self._norm
            self.meters = {
                "in_3": (n(v[6]), n(v[6])),    # Mic 1 (Mono)
                "in_4": (n(v[8]), n(v[8])),    # Mic 2 (Mono)
                "in_6": (n(v[12]), n(v[13])),  # Line 3/4 (Stereo)
                "in_0": (n(v[0]), n(v[1])),    # Playback (Stereo)
                "in_1": (n(v[2]), n(v[3])),    # Virtual A (Stereo)
                "in_2": (n(v[4]), n(v[5])),    # Virtual B (Stereo)
                "in_5": (n(v[10]), n(v[11])),  # Reverb return (independent left and right)
                "out_0": (n(v[14]), n(v[15])), # Master Main Out (Stereo)
                "out_1": (n(v[16]), n(v[17])), # Master Stream A (Stereo)
                "out_2": (n(v[18]), n(v[19])), # Master Stream B (Stereo)
            }
            if 0.0 <= v[48] <= 60.0:
                self.live_gain1 = round(v[48], 1)
            if 0.0 <= v[49] <= 60.0:
                self.live_gain2 = round(v[49], 1)

            return phones
        self.mic1_comp_gain = None

    def adjust_phones(self, delta: int):
        # Read on every step so rapid repeats and front-panel changes compose.
        phones = self.poll_once()
        if phones is None or not 0 <= phones <= 1:
            raise RuntimeError("No valid headphone level from io44")
        level = max(0, min(100, round(phones * 100) + delta))
        if not self.set_phones_volume(level / 100):
            raise RuntimeError("No acknowledgement from io44")
        return level

    def _start_polling(self):
        self._stop_evt.clear()
        def loop():
            while not self._stop_evt.is_set() and self.connected:
                if not self._pause_poll:
                    try:
                        self.poll_once()
                    except usb.core.USBError as error:
                        if error.errno == errno.ENODEV or error.backend_error_code == -4:
                            # LIBUSB_ERROR_NO_DEVICE
                            self.connected = False
                            break
                    except Exception:
                        pass
                time.sleep(0.03)  # The GUI smooths meter decay between USB polls.
        self._poll_thread = threading.Thread(target=loop, daemon=True)
        self._poll_thread.start()

    def init_dsp_from_capture(self) -> int:
        self._pause_poll = True
        try:
            self._drain_in()
            ufile = os.path.join(self.config_dir, "unlock_59.json")
            if not os.path.exists(ufile):
                return 0
            burst = json.load(open(ufile, "r"))
            sent = 0
            for h in burst:
                raw = bytes.fromhex(h)
                if len(raw) >= 12:
                    self.send_raw_payload(raw[8:], read_reply=True)
                    sent += 1
            return sent
        finally:
            self._pause_poll = False

    def set_phantom_48v(self, mic_idx: int, enabled: bool):
        self.send_raw_payload(b"PteS" + b"lppA" + struct.pack("<I", 0) + b"iraP" + struct.pack("<IIII", 0x14, mic_idx, 0, 1 if enabled else 0))

    def set_mic_gain(self, mic_idx: int, gain_db: float):
        gain_db = max(0.0, min(60.0, float(gain_db)))
        self.send_raw_payload(b"PteS" + b"lppA" + struct.pack("<I", 0) + b"araP" + struct.pack("<IIIf", 0x14, mic_idx, 3, gain_db))

    def select_mic_preset(self, channel, slot):
        if channel not in (0, 1) or slot not in (2 * channel, 2 * channel + 1):
            raise ValueError("Invalid front-panel slot for microphone")
        # Appl Pari 16 selects a button slot. Never write preset or cache memory.
        packet = b"PteSlppA" + bytes(4) + b"iraP" + struct.pack("<IIII", 20, channel, 16, slot)
        reply = self.send_raw_payload(packet)
        if len(reply) != 8 or reply[:4] != b"\x08\x00\x01\x81":
            raise RuntimeError("No preset acknowledgement from io44")
        if self.poll_once() is None or not self.preset_status or self.preset_status[channel][0] != slot:
            raise RuntimeError("io44 did not confirm the requested slot")

    def set_fat_channel_enabled(self, mic_idx: int, enabled: bool):
        self.send_raw_payload(b"PteS" + b"lppA" + struct.pack("<I", 0) + b"araP" + struct.pack("<IIIf", 0x14, mic_idx, 4, 1.0 if enabled else 0.0))

    def set_phones_source(self, src_id: int):
        self.send_raw_payload(b"PteS" + b"lppA" + struct.pack("<I", 0) + b"iraP" + struct.pack("<IIII", 0x14, 0, 11, max(0, min(2, int(src_id)))))

    def set_phones_mute(self, muted: bool):
        self.send_raw_payload(b"PteS" + b"lppA" + struct.pack("<I", 0) + b"iraP" + struct.pack("<IIII", 0x14, 0, 15, 1 if muted else 0))

    def _set_output_level(self, parameter: int, ratio: float, minimum: float = 0.0):
        level = max(minimum, min(1.0, float(ratio)))
        return self.send_raw_payload(
            b"PteSlppA" + struct.pack("<I4sIIIf", 0, b"araP", 0x14, 0, parameter, level)
        )

    def set_phones_volume(self, ratio: float):
        return self._set_output_level(1, ratio)

    def set_monitor_volume(self, ratio: float):
        self._set_output_level(2, ratio)

    def set_monitor_blend(self, ratio: float):
        self._set_output_level(10, ratio, minimum=-1.0)

    def set_bus_master(self, mix_id: int, db: float):
        # Master Out=0, Stream Mix A=1, Stream Mix B=2 (-145 to +6 dB)
        db = max(-145.0, min(6.0, float(db)))
        self.send_raw_payload(b"PteS" + struct.pack("<II", 0, 0) + b"araP" + struct.pack("<IIIf", 0x14, mix_id, 1, db))

    def set_reverb_send(self, input_id: int, db: float):
        hw_ch = {3: 0, 4: 1, 6: 2}.get(input_id, 0)
        db = max(-96.0, min(6.0, float(db)))
        self.send_raw_payload(b"PteS" + struct.pack("<II", 0, 0) + b"araP" + struct.pack("<IIIf", 0x14, hw_ch, 1, db))

    def set_mixer_send(self, mix_id: int, input_id: int, db: float):
        db = max(-96.0, min(10.0, float(db)))
        # The Line 3/4 strip controls two separate hardware sends.
        targets = (6, 7) if input_id == 6 else (input_id,)
        for tid in targets:
            payload = bytearray(508)
            payload[0:4] = b"PteS"; payload[4:8] = b"\x64\x00\x00\x00"
            payload[8:12] = struct.pack("<I", mix_id); payload[12:16] = b"mrpm"
            payload[20:28] = struct.pack("<II", 0, tid); payload[28:32] = struct.pack("<f", db)
            payload[504:508] = struct.pack("<I", 1)
            self.send_raw_payload(bytes(payload))

    def set_voice_fx(self, fx_id: int):
        fx_id = max(0, min(5, int(fx_id)))
        # Disable the separate doubler and echo stages first so they cannot carry over to the next effect.
        self.send_raw_payload(b"PteS" + b"\xc9\x00\x00\x00" + struct.pack("<I", 0) + b"vdog" + struct.pack("<III4f", 0x20, 0, 0, 0.5, 0.5, 0.5, 0.5))
        self.send_raw_payload(b"PteS" + b"\xc9\x00\x00\x00" + struct.pack("<I", 0) + b"hcev" + struct.pack("<III3f", 0x1c, 0, 0, 0.5, 0.25, 0.125))
        if fx_id == 0:
            self.send_raw_payload(b"PteS" + b"\xc9\x00\x00\x00" + struct.pack("<I", 0) + b"xFoV" + struct.pack("<III", 0x10, 0, 0))
        elif fx_id == 1:  # Doubler (godv ON = 1)
            self.send_raw_payload(b"PteS" + b"\xc9\x00\x00\x00" + struct.pack("<I", 0) + b"xFoV" + struct.pack("<III", 0x10, 0, 0))
            self.send_raw_payload(b"PteS" + b"\xc9\x00\x00\x00" + struct.pack("<I", 0) + b"vdog" + struct.pack("<III4f", 0x20, 0, 1, 0.5, 0.5, 0.5, 0.5))
        elif fx_id == 2:  # Detune (VoFx = 1)
            self.send_raw_payload(b"PteS" + b"\xc9\x00\x00\x00" + struct.pack("<I", 0) + b"xFoV" + struct.pack("<III", 0x10, 0, 1))
        elif fx_id == 3:  # Vocoder (VoFx = 3 + botb)
            self.send_raw_payload(b"PteS" + b"\xc9\x00\x00\x00" + struct.pack("<I", 0) + b"xFoV" + struct.pack("<III", 0x10, 0, 3))
            self.send_raw_payload(b"PteS" + b"\xc9\x00\x00\x00" + struct.pack("<I", 0) + b"btob" + struct.pack("<IIfffIff", 0x28, 0, 30.0, 0.5, 1.0, 1, 50.0, 0.5))
        elif fx_id == 4:  # Ring Mod (VoFx = 4 + botc)
            self.send_raw_payload(b"PteS" + b"\xc9\x00\x00\x00" + struct.pack("<I", 0) + b"xFoV" + struct.pack("<III", 0x10, 0, 4))
            self.send_raw_payload(b"PteS" + b"\xc9\x00\x00\x00" + struct.pack("<I", 0) + b"ctob" + struct.pack("<III5f", 0x28, 0, 1, 0.675, 0.6, 0.5, 1.0, 0.5))
        elif fx_id == 5:  # Filter/Echo (VoFx = 5 + vech ON = 1)
            self.send_raw_payload(b"PteS" + b"\xc9\x00\x00\x00" + struct.pack("<I", 0) + b"xFoV" + struct.pack("<III", 0x10, 0, 5))
            self.send_raw_payload(b"PteS" + b"\xc9\x00\x00\x00" + struct.pack("<I", 0) + b"hcev" + struct.pack("<III3f", 0x1c, 0, 1, 0.5, 0.25, 0.125))

    def set_limiter(self, ch: int, enabled: bool, thresh_db: float = -1.0):
        gain_lin = 10.0 ** (-thresh_db / 20.0)
        self.send_raw_payload(b"PteS" + b" mil" + struct.pack("<I", ch) + b" mil" + struct.pack("<IIff", 0x18, 0, 1 if enabled else 0, gain_lin) + struct.pack("<f", 1.0))

    def set_channel_pan(self, hw_ch: int, pan: float):
        pan = max(0.0, min(1.0, float(pan)))
        self.send_raw_payload(b"PteS" + struct.pack("<II", 0, 0) + b"araP" + struct.pack("<IIIf", 0x14, hw_ch, 2, pan))
