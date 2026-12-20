"""io44 channel preset transfers. The command-line diagnostic is read-only."""
import argparse
import math
import time
import json
import struct
import sys
from io import BytesIO
from pathlib import Path

from revelator_library import validate
from revelator_usb import RevelatorIO44

SLOTS = range(28)
# GetP / Appl / MemP / PrsM, little-endian FourCCs. Offset and token are zero.
PREFIX = b'PteGlppA' + bytes(4)
MEMORY = struct.Struct('<4sI4sIHIBHI')
BLOCK_SIZE = 2028


def slot_location(slot):
    kind, start, count = ('Factory', 0, 8) if slot < 16 else ('User', 16, 6)
    bank, index = divmod(slot - start, count)
    return bank, kind, index


def slot_label(slot):
    bank, kind, index = slot_location(slot)
    channel = "Mic/Inst" if bank == 0 else "Headset"
    return f'{channel} · {kind} {index + 1} (ID {slot})'


def decode_preset(data):
    """Decode the subset of UBJSON used by the io44."""
    stream = BytesIO(data)

    def take(size):
        if size < 0 or size > len(data):
            raise ValueError('Invalid preset field size')
        result = stream.read(size)
        if len(result) != size:
            raise ValueError('Truncated preset')
        return result

    def string():
        tag = take(1)
        if tag not in (b'i', b'U', b'I', b'l'):
            raise ValueError('Invalid string length')
        return take(value(tag)).decode('utf-8')

    def value(tag, depth=0):
        if depth > 16:
            raise ValueError('Preset nesting too deep')
        if tag == b'{':
            obj = {}
            while True:
                marker = take(1)
                if marker == b'}':
                    return obj
                stream.seek(-1, 1)
                key = string()
                obj[key] = value(take(1), depth + 1)
        if tag == b'S':
            return string()
        fmt = {b'i': 'b', b'U': 'B', b'I': 'h', b'l': 'i', b'd': 'f', b'D': 'd'}.get(tag)
        if not fmt:
            raise ValueError(f'Unsupported preset marker {tag!r}')
        return struct.unpack('>' + fmt, take(struct.calcsize(fmt)))[0]

    preset = value(take(1))
    if (stream.read() or not isinstance(preset, dict)
            or not isinstance(preset.get('preset_name'), str)):
        raise ValueError('Invalid channel preset')
    return preset


def read_slot(hw, slot):
    if slot not in SLOTS:
        raise ValueError('Invalid preset slot')
    return _read_memory(hw, b'MsrP', slot)


def read_button(hw, slot):
    if slot not in range(4):
        raise ValueError('Invalid front-panel slot')
    return _read_memory(hw, b'tatS', slot)


def button_name(hw, slot):
    preset = read_button(hw, slot)
    return preset['preset_name'] if preset else ''


def _read_memory(hw, tag, slot):
    header = MEMORY.pack(b'PmeM', BLOCK_SIZE, tag, slot, 0, 0, 0, 0, 0)
    reply = hw.send_raw_payload(PREFIX + header.ljust(BLOCK_SIZE, b'\0'))
    if not reply:
        raise TimeoutError('No reply from io44')
    if (len(reply) != 2048 or reply[:4] != b'\x00\x08\x01\x81'
            or reply[8:20] != b'ylpR' + PREFIX[4:] or reply[20:42] != header[:22]):
        raise ValueError('Unexpected USB preset response')
    flags, size, total = struct.unpack_from('<BHI', reply, 42)
    if tag == b'tatS' and flags == 2 and size == total == 0:
        return None  # No custom label for this button position.
    if flags or not 0 < size == total <= BLOCK_SIZE - MEMORY.size:
        raise ValueError('Incomplete or unsupported preset transfer')
    start = 20 + MEMORY.size
    return decode_preset(reply[start:start + size])


def user_slots(channel):
    if channel not in (0, 1):
        raise ValueError("Only Mic and Headset have preset storage")
    start = 16 + 6 * channel
    return range(start, start + 6)


def encode_preset(doc):
    """io44 UBJSON: big-endian scalar values inside a little-endian USB frame."""
    def string(text):
        data = text.encode("utf-8")
        if len(data) > 32767 or b"\0" in data:
            raise ValueError("Invalid preset string")
        return value(len(data)) + data

    def value(item, depth=0):
        if depth > 16:
            raise ValueError("Preset nesting too deep")
        if isinstance(item, dict):
            return b"{" + b"".join(string(k) + value(v, depth+1) for k, v in item.items()) + b"}"
        if isinstance(item, str):
            return b"S" + string(item)
        if isinstance(item, int):
            if -128 <= item <= 127:
                return b"i" + struct.pack(">b", item)
            if -32768 <= item <= 32767:
                return b"I" + struct.pack(">h", item)
            if -(2**31) <= item < 2**31:
                return b"l" + struct.pack(">i", item)
        if isinstance(item, float) and math.isfinite(item):
            return b"d" + struct.pack(">f", item)
        raise ValueError("Unsupported preset field")

    data = value(doc)
    if len(data) > 1998:  # Universal Control's maximum single MemP chunk
        raise ValueError("Preset exceeds the 1998-byte transfer limit")
    return data


def prepare_preset(doc):
    doc = validate(doc)
    if not all(doc.get(k) for k in ("filter", "gate", "comp", "eq", "limit")):
        raise ValueError("Device storage requires a complete channel preset")
    if not doc["preset_name"].strip() or len(doc["preset_name"].encode()) > 64:
        raise ValueError("Enter a preset name of 1–64 UTF-8 bytes")
    return encode_preset(doc)


def _write_memory(hw, tag, slot, data):
    if not ((tag == b'MsrP' and slot in range(16, 28)) or
            (tag == b'tatS' and slot in range(4))):
        raise ValueError("Invalid write destination")
    if not 0 < len(data) <= 1998:
        raise ValueError("Invalid preset size")
    expected = decode_preset(data)
    header = MEMORY.pack(b'PmeM', BLOCK_SIZE, tag, slot, 0, 0, 0, len(data), len(data))
    body = b'PteSlppA' + bytes(4) + (header + data).ljust(BLOCK_SIZE, b'\0')
    reply = hw.send_raw_payload(body)
    # Flash can still be busy after the ACK. Never repeat a write on timeout.
    for delay in (.12, .25, .5):
        time.sleep(delay)
        try:
            actual = _read_memory(hw, tag, slot)
        except (TimeoutError, ValueError):
            continue
        if actual == expected:
            return actual
    detail = "Readback mismatch" if reply else "No acknowledgement or matching readback"
    raise RuntimeError(f"{detail}. The destination may have changed. Reconnect to check it.")


def store_preset(hw, channel, slot, doc, previous):
    if slot not in user_slots(channel):
        raise ValueError("Choose a user slot for this microphone")
    data = prepare_preset(doc)
    with hw.lock:
        if read_slot(hw, slot) != previous:
            raise RuntimeError("The destination changed. Choose the slot again.")
        return _write_memory(hw, b'MsrP', slot, data)


def assign_button(hw, channel, slot, doc, previous, packets):
    """Select the target before committing Stat so firmware snapshots its DSP."""
    if channel not in (0, 1) or slot not in (channel*2, channel*2 + 1):
        raise ValueError("Choose a button for this microphone")
    data = prepare_preset(doc)
    if not packets or any(packet[:4] != b'PteS' or
                          packet[4:8] not in (b'tlif', b'etag', b'pmoc', b'  qe', b' mil', b' tpo') or
                          int.from_bytes(packet[8:12], 'little') != channel for packet in packets):
        raise ValueError("Invalid channel DSP settings")
    with hw.lock:
        # The slot may have changed while the confirmation dialog was open.
        if read_button(hw, slot) != previous:
            raise RuntimeError("The button changed. Choose the destination again.")
        if hw.poll_once() is None or not hw.preset_status:
            raise RuntimeError("Could not check the active button")
        active, enabled = hw.preset_status[channel]
        if active != slot:
            hw.select_mic_preset(channel, slot)
        for packet in packets:
            ack = hw.send_raw_payload(packet)
            if len(ack) != 8 or ack[:4] != b'\x08\x00\x01\x81':
                raise RuntimeError("DSP update was not acknowledged. Check the active mic settings.")
        # The USB lock cannot prevent a physical button press while the DSP packets are in flight.
        if hw.poll_once() is None or not hw.preset_status or hw.preset_status[channel][0] != slot:
            raise RuntimeError("Button changed during assignment. No preset was written.")
        result = _write_memory(hw, b'tatS', slot, data)
        if hw.poll_once() is None or not hw.preset_status or hw.preset_status[channel] != (slot, enabled):
            raise RuntimeError("Button saved, but selection or bypass could not be confirmed. Reconnect.")
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--slot', type=int, choices=SLOTS, help='Read one zero-based slot ID')
    parser.add_argument('--export', type=Path, help='Write populated slots to a new JSON file')
    args = parser.parse_args()
    hw = RevelatorIO44()
    presets = {}
    try:
        hw.open_control_interface()
        hw._drain_in()
        for slot in SLOTS if args.slot is None else [args.slot]:
            preset = read_slot(hw, slot)
            name = preset['preset_name']
            print(f'{slot_label(slot)}: {name}')
            if name != '/empty/':
                presets[slot] = preset
    finally:
        hw.disconnect()
    if args.export:
        content = json.dumps(presets, indent=2, allow_nan=False)
        with args.export.open('x', encoding='utf-8') as output:
            output.write(content + '\n')


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(str(error))
