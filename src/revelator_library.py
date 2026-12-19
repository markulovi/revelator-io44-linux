"""One device-format JSON document per channel, separate from mixer state."""
import json
from revelator_dsp import EQ_FREQUENCIES, safe_compressor
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

CHANNELS = ('Mic', 'Headset', 'Line')
# Slider key -> device processor, parameter, slider units per device unit.
CONTROLS = {
    'hpf_freq': ('filter', 'hpf', 1),
    'gate_on': ('gate', 'on', 1), 'gate_th': ('gate', 'threshold', 1),
    'gate_rng': ('gate', 'range', 1), 'gate_rel': ('gate', 'release', 1000),
    'comp_on': ('comp', 'on', 1), 'comp_th': ('comp', 'threshold', 1),
    'comp_rat': ('comp', 'ratio', 10), 'comp_att': ('comp', 'attack', 1000),
    'comp_rel': ('comp', 'release', 1000), 'comp_mk': ('comp', 'gain', 10),
    'eq_on': ('eq', 'eqallon', 1), 'lim_on': ('limit', 'limiteron', 1),
    'lim_th': ('limit', 'threshold', 10),
}


def from_legacy(name, state):
    doc = {'preset_name': name, 'opt': {'swapcompeq': 0},
           'gate': {'keylisten': 0, 'expander': 1, 'keyfilter': 40, 'attack': .005},
           'comp': {'__classid': '{870D04F7-212E-4F9C-ADBB-39A97216433F}'},
           'eq': {'__classid': '{A0A8A068-14F0-4B04-BB6F-AF8329D0E8EE}'}}
    for key, (section, field, scale) in CONTROLS.items():
        doc.setdefault(section, {})[field] = int(state[key]) if key.endswith('_on') else state[key] / scale
    if not state['hpf_on']:
        doc['filter']['hpf'] = 0
    for i, band in enumerate(state['eq_bands'], 1):
        doc['eq'].update({f'eqfreq{i}': band['freq'], f'eqgain{i}': band['gain'] / 10,
                          f'eqq{i}': band['q'] / 10, f'eqbandon{i}': 1})
    return doc


def validate(doc):
    if (not isinstance(doc, dict) or not isinstance(doc.get('preset_name'), str)
            or doc['preset_name'] in ('', '/empty/') or 'fat_channels' in doc
            or not any(k in doc for k in ('filter', 'eq', 'comp', 'gate', 'limit'))):
        raise ValueError('Expected one io44 channel preset')
    for section in ('opt', 'filter', 'eq', 'comp', 'gate', 'limit', 'voicefx'):
        if section in doc and not isinstance(doc[section], dict):
            raise ValueError(f'Invalid {section} settings')
    if doc.keys() & {"gains", "pans", "fat_on", "p48_1", "mixer", "masters", "active_preset",
                     "ph_src", "rev_sends", "reverb_dsp", "mutes", "master_mutes"}:
        raise ValueError("Mixer settings do not belong in a channel preset")

    def check(group, field, lo, hi):
        if field in doc.get(group, {}):
            value = doc[group][field]
            if not isinstance(value, (float, int)) or not lo <= value <= hi:
                raise ValueError(f"Invalid {group}.{field}")

    for group, flags in {
        "opt": ("swapcompeq",), "gate": ("keylisten", "expander"),
        "comp": ("keylisten", "automode", "softknee", "mode"),
        "eq": ("eqbandop1", "eqbandop4"),
    }.items():
        for flag in flags:
            check(group, flag, 0, 1)
    for group in ("gate", "comp"):
        check(group, "keyfilter", 0, 24000)
        check(group, "attack", 0, 10)
    for field in ("gain", "peak", "input", "output", "ratio"):
        check("comp", field, -120, 120)
    for field, choices in EQ_FREQUENCIES.items():
        check("eq", field, 0, len(choices)-1)
        if doc.get("eq", {}).get(field, 0) % 1:
            raise ValueError(f"Invalid EQ index {field}")
    for field in ("lowgain", "lowmidgain", "himidgain", "higain"):
        check("eq", field, -16, 16)
    for field in ("bboost", "batten", "mboost", "bbwidth", "hatten"):
        check("eq", field, 0, 10)
    check("filter", "hpf", 0, 1001)
    for group in ("gate", "comp"):
        check(group, "on", 0, 1)
        check(group, "threshold", -120, 0)
        check(group, "release", 0, 30)
    check("gate", "range", -120, 0)
    if "threshold" in doc.get("comp", {}):
        check("comp", "ratio", 1, 100)
        check("comp", "gain", -24, 24)
        check("comp", "attack", 0, 10)
    elif "input" in doc.get("comp", {}):
        check("comp", "ratio", 0, 4)
        if doc["comp"].get("ratio", 0) % 1:
            raise ValueError("Invalid FET ratio index")
        for field in ("input", "output"):
            check("comp", field, -60, 0)
    elif "peak" in doc.get("comp", {}):
        check("comp", "gain", 0, 100)
        check("comp", "peak", 0, 100)
    check("limit", "threshold", -48, 0)
    check("limit", "limiteron", 0, 1)
    check("eq", "eqallon", 0, 1)
    for i in range(1, 5):
        check("eq", f"eqfreq{i}", 0, 24000)
        check("eq", f"eqgain{i}", -24, 24)
        check("eq", f"eqq{i}", 0, 100)
        check("eq", f"eqbandon{i}", 0, 1)
    json.dumps(doc, allow_nan=False)
    if "comp" in doc:
        return dict(doc, comp=safe_compressor(doc["comp"]))
    return doc


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(data, indent=2, allow_nan=False, ensure_ascii=False)
    # Keep the temporary file on the same filesystem so os.replace can publish the complete JSON atomically.
    with NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf8', delete=False) as tmp:
        tmp.write(content + '\n')
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


class ChannelLibrary:
    def __init__(self, config_dir):
        self.root = Path(config_dir) / 'presets'

    def directory(self, ch):
        return self.root / CHANNELS[ch]

    def files(self, ch):
        return sorted(self.directory(ch).glob('*.json'))

    def migrate(self):
        """Leave snapshots in place as backups. Never replace an edited channel."""
        errors = []
        for path in self.root.glob('*.json'):
            try:
                legacy = json.loads(path.read_text())
                if not isinstance(legacy, dict) or 'fat_channels' not in legacy:
                    continue
                for ch in range(len(CHANNELS)):
                    state = legacy['fat_channels'].get(str(ch))
                    target = self.directory(ch) / f'{path.stem}.json'
                    if state and not target.exists():
                        write_json(target, validate(from_legacy(path.stem, state)))
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
                errors.append(f'{path.name}: {error}')
        return errors
