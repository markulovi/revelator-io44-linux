import math
import struct

FS = 48000.0

def biquad_hpf(freq: float, q: float = 0.7071, fs: float = FS) -> tuple[float, float, float, float, float]:
    freq = max(20.0, min(1000.0, float(freq)))
    w0 = 2.0 * math.pi * freq / fs
    cos_w0 = math.cos(w0)
    alpha = math.sin(w0) / (2.0 * q)
    a0 = 1.0 + alpha
    b0 = ((1.0 + cos_w0) / 2.0) / a0
    b1 = (-(1.0 + cos_w0)) / a0
    b2 = ((1.0 + cos_w0) / 2.0) / a0
    neg_a1 = (2.0 * cos_w0) / a0
    neg_a2 = (-(1.0 - alpha)) / a0
    # The io44 interleaves feedforward and negated feedback terms [b0, -a1, b1, -a2, b2].
    return b0, neg_a1, b1, neg_a2, b2

def biquad_peaking(freq: float, gain_db: float, q: float = 1.0, fs: float = FS) -> tuple[float, float, float, float, float]:
    if abs(gain_db) < 0.05:
        return 1.0, 0.0, 0.0, 0.0, 0.0
    freq = max(20.0, min(20000.0, float(freq)))
    q = max(0.3, min(8.0, float(q)))
    A = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * freq / fs
    cos_w0 = math.cos(w0)
    alpha = math.sin(w0) / (2.0 * q)
    a0 = 1.0 + alpha / A
    b0 = (1.0 + alpha * A) / a0
    b1 = (-2.0 * cos_w0) / a0
    b2 = (1.0 - alpha * A) / a0
    neg_a1 = (2.0 * cos_w0) / a0
    neg_a2 = (-(1.0 - alpha / A)) / a0
    # The io44 interleaves feedforward and negated feedback terms [b0, -a1, b1, -a2, b2].
    return b0, neg_a1, b1, neg_a2, b2

def _build_mbdf_and_bqdf(tag: bytes, ch: int, idx_or_en: int, coeffs_44: tuple, coeffs_48: tuple) -> list[bytes]:
    # MBdf carries the rate table in a 512-byte body (520 bytes with the USB header).
    mb = bytearray(512)
    mb[0:4] = b"PteS"
    mb[4:8] = tag
    mb[8:12] = struct.pack("<I", ch)
    mb[12:16] = b"fdBM"
    mb[16:24] = struct.pack("<II", 500, 0)
    # Only EQ uses this field as a band index. HPF sends its enable flag in Bqdf below.
    mb[24:28] = struct.pack("<I", idx_or_en if tag == b"  qe" else 0)
    mb[28:48] = struct.pack("<5f", *coeffs_44)
    mb[48:52] = struct.pack("<f", 44100.0)
    mb[52:72] = struct.pack("<5f", *coeffs_48)
    mb[72:76] = struct.pack("<f", 48000.0)
    mb[76:96] = struct.pack("<5f", *coeffs_48)
    mb[96:100] = struct.pack("<f", 96000.0)
    mb[100:120] = struct.pack("<5f", *coeffs_48)

    # Bqdf carries one coefficient set in a 48-byte body (56 bytes with the USB header).
    bq = (
        b"PteS" + tag + struct.pack("<I", ch) + b"fdqB"
        + struct.pack("<III5f", 0x24, 0, idx_or_en, *coeffs_48)
    )
    return [bytes(mb), bq]

def build_hpf_packets(ch: int, enabled: bool, freq: float) -> list[bytes]:
    c44 = biquad_hpf(freq, fs=44100.0) if enabled else (1.0, 0.0, 0.0, 0.0, 0.0)
    c48 = biquad_hpf(freq, fs=48000.0) if enabled else (1.0, 0.0, 0.0, 0.0, 0.0)
    return _build_mbdf_and_bqdf(b"tlif", ch, 1 if enabled else 0, c44, c48)

def build_eq_band_packets(ch: int, band: int, enabled: bool, freq: float, gain_db: float, q: float, shelf=False) -> list[bytes]:
    def coefficients(fs):
        if not enabled:
            return (1., 0., 0., 0., 0.)
        if shelf and band in (0, 3):
            return biquad_shelf(freq, gain_db, q, fs, high=band == 3)
        return biquad_peaking(freq, gain_db, q, fs)
    c44, c48 = coefficients(44100), coefficients(48000)
    return _build_mbdf_and_bqdf(b"  qe", ch, band, c44, c48)

def _key_filter(freq, q, fs=FS):
    """Unity-peak band-pass detector. The lowest setting bypasses filtering."""
    if freq <= 40.001:
        return (1., 0., 0., 0., 0.)
    w = 2 * math.pi * min(freq, 20000) / fs
    alpha = math.sin(w) / (2 * q)
    b = alpha / (1 + alpha)
    return b, 2 * math.cos(w) / (1 + alpha), 0., 2 * b - 1, -b


def compressor_model(c):
    if c.keys() >= {"on", "threshold", "ratio", "attack", "release", "gain"}:
        return "studio"
    if c.keys() >= {"on", "input", "output", "ratio", "attack", "release"}:
        return "fet"
    if c.keys() >= {"on", "mode", "gain", "peak"}:
        return "tube"
    return None


def safe_compressor(c):
    """Zero attack can leave the io44 mic muted until power is cycled."""
    if "attack" in c and c["attack"] <= 0:
        return dict(c, attack=.00002 if "input" in c and "threshold" not in c else .001)
    return c


def _compressor_params(c):
    """Convert model settings to cpxt seconds, slope, knee, threshold and gain dB."""
    model = compressor_model(c)
    if model == "studio":
        attack, release = (.01, .15) if c.get("automode") else (c["attack"], c["release"])
        return (attack, release, 1 - 1/c["ratio"], 3 if c.get("softknee") else .01,
                c["threshold"], c["gain"])
    if model == "fet":
        # Each ratio switch position has its own threshold and output calibration.
        i = int(c["ratio"])
        ratio = (6.5, 9.9, 14, 22, 20)[i]
        x, y = -40 - c["input"], c["output"]
        threshold = .007861*x*x + 1.52*x + 6.13 - (3.75, 2, 1.1, 0, 2)[i]
        gain = (.005727*y + 1.435)*y + 6.591 - threshold + 4 + (-3, -1.7, -1.2, 0, -1.7)[i]
        return (c["attack"] * (5 if i == 4 else 1), c["release"] * 10,
                1 - 1/ratio, 2.5, threshold, gain)
    if model == "tube":
        peak = c["peak"]
        ratio = 2.5 + peak / (12 if c["mode"] else 18)
        return (.02 + .0005*peak, .38, 1 - 1/ratio if peak else 0,
                3, 1 - .5*peak, .5*(c["gain"] - 40))
    raise ValueError("Unsupported compressor")


def build_compressor(ch, c):
    attack, release, slope, knee, threshold, gain = _compressor_params(safe_compressor(c))
    freq = c.get("keyfilter", 40)
    listen = bool(c.get("keylisten"))
    detector = _key_filter(freq, math.sqrt(.5))
    if compressor_model(c) == "tube" and freq <= 40.001 and not listen:
        # Tube detection uses a half-level high shelf when no user filter is set.
        shelf = biquad_shelf(15000, 7, .5, FS, high=True)
        detector = tuple(v if i in (1, 3) else v*.5 for i, v in enumerate(shelf))
    return (b"PteSpmoc" + struct.pack("<I", ch) + b"txpc"
            + struct.pack("<II11fII", 0x40, 0, *detector, attack, release, slope,
                          knee, threshold, 10**(gain/20), bool(c["on"]), listen))


def build_gate_payload(ch, enabled, thresh_db, range_db, release_ms, *,
                       attack_ms=5, expander=True, keyfilter=40, keylisten=False):
    # The envelope runs at a quarter of the sample rate. Gate mode uses
    # half the expander release time for the pole and the sample counter.
    attack = max(.00002, attack_ms / 1000)
    release = max(.0001, release_ms / 1000)
    envelope = release if expander else release / 2
    pole = -8 * math.pi / FS
    return (b"PteSetag" + struct.pack("<I", ch) + b"etag"
            + struct.pack("<II11f4I", 0x48, 0, *_key_filter(keyfilter, 8),
                          10**(range_db/20), 10**(-thresh_db/20), attack, release,
                          math.exp(pole/attack), math.exp(pole/envelope),
                          math.ceil(envelope*FS/2), bool(enabled), bool(expander), bool(keylisten)))


def build_limiter_payload(ch: int, enabled: bool, thresh_db: float) -> bytes:
    # The first float is a bypass flag (0 enables limiting). The second is inverse linear gain.
    thresh_lin = max(1.0, min(16.0, 10.0 ** (-float(thresh_db) / 20.0)))
    return (
        b"PteS" + b" mil" + struct.pack("<I", ch) + b" mil"
        + struct.pack("<IIff", 0x18, 0, 0 if enabled else 1, thresh_lin)
        + struct.pack("<f", 0.9997)
    )

def build_reverb_payload(enabled: bool, rev_type: int, decay: float, predelay_ms: float, hpf_freq: float) -> bytes:
    b0, na1, b1, na2, b2 = biquad_hpf(hpf_freq, fs=FS)
    predelay_s = max(0.0, min(0.25, float(predelay_ms) / 1000.0))
    decay_val = max(0.10, min(0.98, float(decay)))
    return (
        b"PteS" + b"\xca\x00\x00\x00" + struct.pack("<I", 0) + b"bvrv"
        + struct.pack("<IIIfI3f5f",
            0x38, 0, 1 if enabled else 0, 1.0, int(rev_type),
            predelay_s, decay_val, float(hpf_freq),
            b0, na1, b1, na2, b2
        )
    )


def biquad_shelf(freq, gain_db, q, fs, high):
    """RBJ shelving filter in the io44 coefficient order."""
    if abs(gain_db) < .05:
        return (1., 0., 0., 0., 0.)
    a = 10 ** (gain_db / 40)
    w = 2 * math.pi * max(20, min(freq, 20000)) / fs
    sign = 1 if high else -1
    c = sign * math.cos(w)
    beta = math.sqrt(a) * math.sin(w) / max(.3, min(q, 8))
    numerator = a + 1 + (a - 1) * c
    denominator = a + 1 - (a - 1) * c
    a0 = denominator + beta
    return (a * (numerator + beta) / a0,
            -2 * sign * (a - 1 - (a + 1) * c) / a0,
            -2 * sign * a * (a - 1 + (a + 1) * c) / a0,
            (beta - denominator) / a0,
            a * (numerator - beta) / a0)


EQ_FREQUENCIES = {
    "lowfreq": (35, 60, 110, 220),
    "lowmidfreq": (360, 700, 1600),
    "himidfreq": (3200, 4800, 7200),
    "bfreq": (20, 30, 60, 100),
    "mfreq": (3000, 4000, 5000, 8000, 10000, 12000, 16000),
    "hsfreq": (5000, 10000, 20000),
}


def eq_model(eq):
    if "eqallon" not in eq:
        return None
    if all(f"{k}{i}" in eq for k in ("eqfreq", "eqgain", "eqq") for i in range(1, 5)):
        return "standard"
    if eq.keys() >= {"lowgain", "lowfreq", "lowmidgain", "lowmidfreq", "himidgain", "himidfreq", "higain"}:
        return "vintage"
    if eq.keys() >= {"bboost", "batten", "bfreq", "mboost", "bbwidth", "mfreq", "hatten", "hsfreq"}:
        return "passive"
    return None


def model_eq_bands(eq):
    """Approximate analog curves with two shelves and two peaks."""
    def freq(field):
        return EQ_FREQUENCIES[field][int(eq[field])]

    if eq_model(eq) == "vintage":
        return [(freq("lowfreq"), eq["lowgain"], .707),
                (freq("lowmidfreq"), eq["lowmidgain"], 1),
                (freq("himidfreq"), eq["himidgain"], 1),
                (12000, eq["higain"], .707)]
    low = freq("bfreq")
    return [(low, eq["bboost"], .707),
            (2*low, -eq["batten"], .65),
            (freq("mfreq"), eq["mboost"], 4 / (1 + eq["bbwidth"])),
            (freq("hsfreq"), -eq["hatten"], .707)]


def build_processor_order(ch, swap):
    return b"PteS tpo" + struct.pack("<I", ch) + b"iraP" + struct.pack("<4I", 20, 0, 0, int(swap))
