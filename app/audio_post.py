"""Audio finishing for GöyAlma TTS (numpy / scipy / soxr / soundfile).

Per chunk: trim the model's own edge silence, cap long internal silences, short fades.
Whole take: level-match chunks, join with the planned pauses, 70 Hz high-pass,
EBU R128 / ITU-R BS.1770 loudness to -16 LUFS with a -1 dBFS peak ceiling, 48 kHz 24-bit.
"""
import math

import numpy as np

TARGET_LUFS = -16.0
PEAK_CEILING_DB = -1.0
OUTPUT_RATE = 48000


def active_frames(audio, sr):
    """Per-10 ms RMS and a boolean mask of frames that carry speech."""
    hop = max(1, int(sr * 0.01))
    n = len(audio) // hop
    if n == 0:
        return np.zeros(0), np.zeros(0, dtype=bool), hop
    rms = np.sqrt(np.mean(audio[:n * hop].reshape(n, hop).astype("float64") ** 2, axis=1) + 1e-12)
    floor = max(float(rms.max()) * 10 ** (-42 / 20), 1e-4)
    return rms, rms > floor, hop


def trim_edges(audio, sr, lead=0.03, tail=0.08):
    _, mask, hop = active_frames(audio, sr)
    idx = mask.nonzero()[0]
    if len(idx) == 0:
        return audio, 0.0, 0.0
    start = max(0, idx[0] * hop - int(lead * sr))
    end = min(len(audio), (idx[-1] + 1) * hop + int(tail * sr))
    return audio[start:end], start / sr, (len(audio) - end) / sr


def speech_db(audio, sr):
    rms, mask, _ = active_frames(audio, sr)
    return float(20 * np.log10(np.sqrt(np.mean(rms[mask] ** 2)))) if mask.any() else None


def longest_gap(audio, sr):
    """Longest internal silence in seconds (same silence rule as cap_pauses)."""
    rms, _, hop = active_frames(audio, sr)
    if len(rms) == 0:
        return 0.0
    quiet = rms < max(float(rms.max()) * 10 ** (-38 / 20), 1e-4)
    best = run = 0
    for q in quiet[1:-1]:
        run = run + 1 if q else 0
        best = max(best, run)
    return best * hop / sr


def fade(audio, sr, fade_in=0.01, fade_out=0.02):
    out = audio.copy()
    a, b = min(len(out), int(fade_in * sr)), min(len(out), int(fade_out * sr))
    if a:
        out[:a] *= np.linspace(0, 1, a, dtype=out.dtype)
    if b:
        out[-b:] *= np.linspace(1, 0, b, dtype=out.dtype)
    return out


def cap_pauses(audio, sr, max_pause):
    """Shorten every internal silence longer than max_pause to exactly max_pause.

    Silence = consecutive 10 ms frames 38 dB under the loudest frame. The cut is taken
    from the middle of the gap with a 15 ms equal-power crossfade, so word tails and
    breaths at both edges stay intact. Returns (audio, removed seconds).
    """
    if max_pause is None or max_pause <= 0 or len(audio) == 0:
        return audio, 0.0
    rms, _, hop = active_frames(audio, sr)
    if len(rms) == 0:
        return audio, 0.0
    quiet = rms < max(float(rms.max()) * 10 ** (-38 / 20), 1e-4)
    runs, start = [], None
    for i, q in enumerate(quiet):
        if q and start is None:
            start = i
        elif not q and start is not None:
            runs.append((start, i)); start = None
    keep_frames = int(round(max_pause * 100))
    xf = int(0.015 * sr)
    pieces, cursor, removed = [], 0, 0
    for a, b in runs:
        if a == 0 or b >= len(quiet) - 1:  # edges are handled by trim_edges
            continue
        if b - a <= keep_frames:
            continue
        half = keep_frames // 2
        cut_from = (a + half) * hop
        cut_to = (b - (keep_frames - half)) * hop
        if cut_to - cut_from <= 2 * xf:
            continue
        pieces.append(audio[cursor:cut_from])
        cursor = cut_to
        removed += cut_to - cut_from
    if not pieces:
        return audio, 0.0
    pieces.append(audio[cursor:])
    out = pieces[0]
    t = np.linspace(0, math.pi / 2, xf, dtype=np.float32)
    fo, fi = np.cos(t), np.sin(t)
    for nxt in pieces[1:]:
        if len(out) < xf or len(nxt) < xf:
            out = np.concatenate([out, nxt]); continue
        blend = out[-xf:] * fo + nxt[:xf] * fi
        out = np.concatenate([out[:-xf], blend, nxt[xf:]])
    return out.astype(np.float32), removed / sr


# ---------------------------------------------------------------- sentence edges
# OmniVoice fills the whole duration window it is given. Before the first word it puts an inhale (an 80-260 ms
# hiss followed by a short dip) and after the last syllable a ~200 ms low hum (50-300 Hz), breath noise and
# sometimes a click. clean_edges() cuts both, keeping the word itself; the planned pause is added afterwards.
FRICATIVE_START = set("çsşfhxzjc")   # words whose first sound is a hiss: the hiss belongs to the word
PLOSIVE_START = set("ktpqgdb")       # burst/aspiration before the vowel: keep up to 40 ms of it


def edge_bands(audio, sr):
    """dB per 10 ms step (20 ms Hann window) in 50-300 Hz, 300-1000 Hz and 1-5 kHz."""
    hop = int(sr * 0.01)
    nfft = 1 << int(math.ceil(math.log2(2 * hop)))
    n = len(audio) // hop - 1
    if n <= 0:
        z = np.zeros(0)
        return z, z, z, hop
    idx = np.arange(n)[:, None] * hop + np.arange(2 * hop)[None, :]
    frames = audio[idx].astype(np.float64) * np.hanning(2 * hop)
    power = np.abs(np.fft.rfft(frames, nfft, axis=1)) ** 2
    f = np.fft.rfftfreq(nfft, 1 / sr)

    def band(lo, hi):
        return 10 * np.log10(power[:, (f >= lo) & (f < hi)].sum(axis=1) + 1e-12)
    return band(50, 300), band(300, 1000), band(1000, 5000), hop


def _first_letter(text):
    return next((ch for ch in (text or "").lower() if ch.isalpha()), "")


def cut_start(audio, sr, text="", bands=None, pre=0.02, fade_s=0.015, look=0.8):
    """Index where the first word starts (breath and other sounds before it are dropped).
    1. onset: first 40 ms of clear speech (300-1000 Hz within 15 dB of the chunk's typical level; for a word that
       starts with a hiss sound also 1-5 kHz within 11 dB);
    2. walk back to the first dip of >= 30 ms where every band is quiet; what is before it is breath;
    3. after the dip, start at the first voiced frame (first hiss frame for ç/s/ş/…; up to 40 ms of burst for k/t/p/q…)."""
    lo, mi, hi, hop = bands if bands is not None else edge_bands(audio, sr)
    if len(mi) < 10:
        return 0
    rl, rm, rh = np.percentile(lo, 90), np.percentile(mi, 90), np.percentile(hi, 90)
    first = _first_letter(text)
    fricative, plosive = first in FRICATIVE_START, first in PLOSIVE_START
    voiced = (lo > rl - 20) | (mi > rm - 22)
    hiss = hi > rh - 20
    quiet = (lo < rl - 25) & (mi < rm - 30) & (hi < rh - 22)
    speech = (mi > rm - 15) | ((hi > rh - 11) if fricative else False)
    last = min(len(mi), int(look / 0.01))
    onset = next((i for i in range(0, last - 3) if speech[i:i + 4].all()), None)
    if onset is None:
        return 0
    region, run = 0, 0
    for j in range(onset - 1, -1, -1):
        run = run + 1 if quiet[j] else 0
        if run >= 3:
            region = j + run
            break
    begin = next((f for f in range(region, onset + 1) if voiced[f] or (fricative and hiss[f])), onset)
    if plosive:
        k = 0
        while k < 4 and begin - 1 >= region and hiss[begin - 1]:
            begin -= 1
            k += 1
    return max(0, begin * hop - int(pre * sr))


def cut_end(audio, sr, bands=None, keep=0.03, look=0.9):
    """Index where the sentence ends: 30 ms after the last frame whose 300-1000 Hz energy is within 15 dB, or 1-5 kHz
    within 11 dB (final s, ş, x, t, q), of the chunk's typical speech level. A short separate sound after the
    sentence (<= 60 ms after a gap of >= 50 ms: click, lip smack) is not speech."""
    lo, mi, hi, hop = bands if bands is not None else edge_bands(audio, sr)
    if len(mi) < 5:
        return len(audio)
    rm, rh = np.percentile(mi, 90), np.percentile(hi, 90)
    first = max(0, len(mi) - int(look / 0.01))
    idx = list(np.nonzero((mi[first:] > rm - 15) | (hi[first:] > rh - 11))[0])
    if not idx:
        return len(audio)
    while True:
        start = len(idx) - 1
        while start > 0 and idx[start] - idx[start - 1] == 1:
            start -= 1
        if start == 0:
            break
        if idx[-1] - idx[start] + 1 <= 6 and idx[start] - idx[start - 1] - 1 >= 5:
            idx = idx[:start]
        else:
            break
    return min(len(audio), (first + idx[-1] + 2) * hop + int(keep * sr))


def clean_edges(audio, sr, text=""):
    """Cut the breath before the first word and the hum/breath/click after the last one, with short raised-cosine
    fades. Falls back to a plain silence trim if the result would look wrong (very short or most of the take gone).
    Returns (audio, seconds cut at the start, seconds cut at the end)."""
    if len(audio) < int(0.3 * sr):
        out, a, b = trim_edges(audio, sr)
        return fade(out, sr), a, b
    bands = edge_bands(audio, sr)
    s = cut_start(audio, sr, text, bands)
    e = cut_end(audio, sr, bands)
    if e - s < max(int(0.25 * sr), int(0.45 * len(audio))):
        out, a, b = trim_edges(audio, sr)
        return fade(out, sr), a, b
    out = audio[s:e].astype(np.float32).copy()
    k = min(int(0.015 * sr), len(out) // 4)
    if s > 0 and k:
        out[:k] *= np.sin(np.linspace(0, math.pi / 2, k, dtype=np.float32)) ** 2
    elif k:
        out[:k] *= np.linspace(0, 1, k, dtype=np.float32)
    k = min(int(0.03 * sr), len(out) // 4)
    if k:
        out[-k:] *= np.cos(np.linspace(0, math.pi / 2, k, dtype=np.float32)) ** 2
    return out, s / sr, (len(audio) - e) / sr


# ---------------------------------------------------------------- loudness (BS.1770-4)
def _k_weighting(fs):
    G, Q, fc = 3.999843853973347, 0.7071752369554196, 1681.974450955533
    K = math.tan(math.pi * fc / fs)
    Vh, Vb = 10 ** (G / 20), (10 ** (G / 20)) ** 0.4996667741545416
    a0 = 1 + K / Q + K * K
    b1 = [(Vh + Vb * K / Q + K * K) / a0, 2 * (K * K - Vh) / a0, (Vh - Vb * K / Q + K * K) / a0]
    a1 = [1.0, 2 * (K * K - 1) / a0, (1 - K / Q + K * K) / a0]
    Q, fc = 0.5003270373238773, 38.13547087602444
    K = math.tan(math.pi * fc / fs)
    a0 = 1 + K / Q + K * K
    b2 = [1.0, -2.0, 1.0]
    a2 = [1.0, 2 * (K * K - 1) / a0, (1 - K / Q + K * K) / a0]
    return (b1, a1), (b2, a2)


def integrated_lufs(audio, sr):
    from scipy.signal import lfilter
    (b1, a1), (b2, a2) = _k_weighting(sr)
    y = lfilter(b2, a2, lfilter(b1, a1, audio.astype(np.float64)))
    block, step = int(0.4 * sr), int(0.1 * sr)
    if len(y) < block:
        z = [float(np.mean(y ** 2))] if len(y) else []
    else:
        z = [float(np.mean(y[i:i + block] ** 2)) for i in range(0, len(y) - block + 1, step)]
    z = np.array([v for v in z if v > 0])
    if len(z) == 0:
        return None
    loud = -0.691 + 10 * np.log10(z)
    z = z[loud > -70]
    if len(z) == 0:
        return None
    rel = -0.691 + 10 * np.log10(np.mean(z)) - 10
    z = z[(-0.691 + 10 * np.log10(z)) > rel]
    return float(-0.691 + 10 * np.log10(np.mean(z))) if len(z) else None


def highpass(audio, sr, hz=70.0):
    from scipy.signal import butter, sosfiltfilt
    sos = butter(2, hz / (sr / 2), btype="highpass", output="sos")
    return sosfiltfilt(sos, audio).astype(np.float32)


def resample(audio, sr, target):
    if sr == target:
        return audio.astype(np.float32)
    import soxr
    return soxr.resample(audio.astype(np.float32), sr, target, quality="VHQ").astype(np.float32)


def limit(audio, sr, ceiling_db=PEAK_CEILING_DB, max_reduction_db=6.0):
    """Transparent look-ahead peak limiter (5 ms look-ahead, 20 ms smoothing), at most max_reduction_db."""
    from scipy.ndimage import maximum_filter1d
    ceiling = 10 ** (ceiling_db / 20)
    look = max(1, int(0.005 * sr))
    env = maximum_filter1d(np.abs(audio), size=2 * look + 1)
    want = np.minimum(1.0, ceiling / np.maximum(env, 1e-9))
    want = np.maximum(want, 10 ** (-max_reduction_db / 20))
    # min-filter then centred box filter of the same width: smooth, and never above `want`
    from scipy.ndimage import minimum_filter1d, uniform_filter1d
    width = max(3, int(0.02 * sr) | 1)
    gain = uniform_filter1d(minimum_filter1d(want, size=width), size=width)
    out = audio * gain.astype(np.float32)
    peak = float(np.max(np.abs(out))) if len(out) else 0.0
    if peak > ceiling:  # residual overs after the reduction cap
        out *= np.float32(ceiling / peak)
    return out.astype(np.float32)


def master(audio, sr):
    """High-pass, loudness to TARGET_LUFS with a look-ahead limiter at the peak ceiling, 48 kHz."""
    y = resample(highpass(audio, sr), sr, OUTPUT_RATE)
    before = integrated_lufs(y, OUTPUT_RATE)
    gain_db = 0.0 if before is None else max(-20.0, min(20.0, TARGET_LUFS - before))
    y = limit(y * np.float32(10 ** (gain_db / 20)), OUTPUT_RATE)
    y = fade(y, OUTPUT_RATE, 0.005, 0.03)
    after = integrated_lufs(y, OUTPUT_RATE)
    return y, {"lufs_before": None if before is None else round(before, 1),
               "lufs": None if after is None else round(after, 1), "gain_db": round(gain_db, 2),
               "peak_dbfs": round(20 * math.log10(max(float(np.max(np.abs(y))), 1e-9)), 2) if len(y) else None,
               "sample_rate": OUTPUT_RATE}


def load_any(path, target_sr):
    """Decode any audio file (wav/flac/mp3/m4a/ogg…) to mono float32 at target_sr."""
    import soundfile as sf
    try:
        data, sr = sf.read(str(path), dtype="float32", always_2d=True)
        mono = data.mean(axis=1)
    except Exception:
        import av
        frames, sr = [], None
        with av.open(str(path)) as container:
            stream = next(s for s in container.streams if s.type == "audio")
            resampler = av.AudioResampler(format="flt", layout="mono", rate=target_sr)
            for frame in container.decode(stream):
                for out in resampler.resample(frame):
                    frames.append(out.to_ndarray().reshape(-1))
            for out in resampler.resample(None):
                frames.append(out.to_ndarray().reshape(-1))
        mono, sr = (np.concatenate(frames) if frames else np.zeros(0, np.float32)), target_sr
    return resample(mono, sr, target_sr), target_sr


def write_mp3(path, audio, sr, bitrate=192000):
    """MP3 export through PyAV (its bundled FFmpeg includes LAME). Returns True on success."""
    try:
        import av
        with av.open(str(path), "w", format="mp3") as out:
            stream = out.add_stream("mp3", rate=sr)
            stream.bit_rate = bitrate
            stream.layout = "mono"
            samples = np.clip(audio, -1, 1).astype(np.float32).reshape(1, -1)
            frame = av.AudioFrame.from_ndarray(samples, format="flt", layout="mono")
            frame.sample_rate = sr
            for packet in stream.encode(frame):
                out.mux(packet)
            for packet in stream.encode(None):
                out.mux(packet)
        return True
    except Exception:
        try:
            import os
            os.remove(path)
        except OSError:
            pass
        return False


# ---------------------------------------------------------------- streaming (any length)
# Long texts (an hour of speech and more) are finished block by block, so memory use stays flat:
# raw.wav is read twice (loudness, then processing) and voice.wav / voice.mp3 are written as they go.
BLOCK_SECONDS = 20.0


class LoudnessMeter:
    """BS.1770-4 integrated loudness, fed block by block (same gating as integrated_lufs)."""

    def __init__(self, sr):
        from scipy.signal import lfilter_zi
        (self.b1, self.a1), (self.b2, self.a2) = _k_weighting(sr)
        self.z1 = lfilter_zi(self.b1, self.a1) * 0.0
        self.z2 = lfilter_zi(self.b2, self.a2) * 0.0
        self.hop = int(0.1 * sr)
        self.carry = np.zeros(0)
        self.bins = []          # mean square of each 100 ms

    def feed(self, audio):
        from scipy.signal import lfilter
        y, self.z1 = lfilter(self.b1, self.a1, audio.astype(np.float64), zi=self.z1)
        y, self.z2 = lfilter(self.b2, self.a2, y, zi=self.z2)
        y = np.concatenate([self.carry, y * y])
        n = len(y) // self.hop
        if n:
            self.bins.extend(y[:n * self.hop].reshape(n, self.hop).mean(axis=1).tolist())
        self.carry = y[n * self.hop:]

    def result(self):
        bins = np.array(self.bins)
        if len(bins) < 4:
            z = [float(np.mean(np.concatenate([bins, self.carry])))] if len(bins) or len(self.carry) else []
        else:
            z = np.convolve(bins, np.ones(4) / 4, mode="valid")
        z = np.array([v for v in z if v > 0])
        if len(z) == 0:
            return None
        z = z[(-0.691 + 10 * np.log10(z)) > -70]
        if len(z) == 0:
            return None
        rel = -0.691 + 10 * np.log10(np.mean(z)) - 10
        z = z[(-0.691 + 10 * np.log10(z)) > rel]
        return float(-0.691 + 10 * np.log10(np.mean(z))) if len(z) else None


class _HighPass:
    """70 Hz high-pass that keeps its state between blocks."""

    def __init__(self, sr, hz=70.0):
        from scipy.signal import butter
        self.sos = butter(2, hz / (sr / 2), btype="highpass", output="sos")
        self.zi = np.zeros((self.sos.shape[0], 2))

    def __call__(self, audio):
        from scipy.signal import sosfilt
        y, self.zi = sosfilt(self.sos, audio.astype(np.float64), zi=self.zi)
        return y.astype(np.float32)


def _blocks(path, sr):
    import soundfile as sf
    with sf.SoundFile(str(path)) as f:
        for block in f.blocks(blocksize=int(BLOCK_SECONDS * sr), dtype="float32", always_2d=True):
            yield block.mean(axis=1) if block.shape[1] > 1 else block[:, 0]


def _limited(blocks, sr, ceiling_db=PEAK_CEILING_DB):
    """limit() applied block by block with enough context on both sides that the result is seamless."""
    ctx = int(0.06 * sr)
    prev_tail = np.zeros(0, np.float32)
    pending = None
    for block in blocks:
        if pending is not None:
            yield _limit_center(prev_tail, pending, block[:ctx], sr, ceiling_db)
            prev_tail = pending[-ctx:]
        pending = block
    if pending is not None:
        yield _limit_center(prev_tail, pending, np.zeros(0, np.float32), sr, ceiling_db)


def _limit_center(before, block, after, sr, ceiling_db):
    joined = np.concatenate([before, block, after]).astype(np.float32)
    out = limit(joined, sr, ceiling_db)
    return out[len(before):len(before) + len(block)]


def master_file(raw_path, sr, wav_path, mp3_path=None, bitrate=192000):
    """Master raw.wav into voice.wav (48 kHz, 24-bit) and optionally voice.mp3, in constant memory.

    Same chain as master(): 70 Hz high-pass, loudness to TARGET_LUFS, look-ahead limiter at the peak
    ceiling, 48 kHz resampling, 5 ms / 30 ms edge fades. Returns (seconds, mastering info, mp3 written).
    """
    import soundfile as sf
    import soxr
    # pass 1: loudness of the high-passed take
    hp, meter = _HighPass(sr), LoudnessMeter(sr)
    total = 0
    for block in _blocks(raw_path, sr):
        meter.feed(hp(block))
        total += len(block)
    before = meter.result()
    gain_db = 0.0 if before is None else max(-20.0, min(20.0, TARGET_LUFS - before))
    gain = np.float32(10 ** (gain_db / 20))

    # pass 2: high-pass, gain, limiter, resample, fades, write
    hp = _HighPass(sr)
    gained = (hp(b) * gain for b in _blocks(raw_path, sr))
    stream = soxr.ResampleStream(sr, OUTPUT_RATE, 1, dtype="float32", quality="VHQ")
    out_total = int(round(total * OUTPUT_RATE / sr))
    fade_in, fade_out = int(0.005 * OUTPUT_RATE), int(0.03 * OUTPUT_RATE)
    after_meter, peak, written = LoudnessMeter(OUTPUT_RATE), 0.0, 0
    mp3 = None
    if mp3_path is not None:
        mp3 = _Mp3Writer(mp3_path, OUTPUT_RATE, bitrate)
    held = np.zeros(0, np.float32)   # the last fade_out samples are held back until the end is known

    def emit(chunk, wav):
        nonlocal written, peak
        if not len(chunk):
            return
        if written < fade_in:
            n = min(len(chunk), fade_in - written)
            chunk = chunk.copy()
            chunk[:n] *= np.linspace(written / fade_in, (written + n) / fade_in, n, endpoint=False, dtype=np.float32)
        chunk = np.clip(chunk, -1.0, 1.0)
        wav.write(chunk)
        if mp3 is not None:
            mp3.write(chunk)
        after_meter.feed(chunk)
        peak = max(peak, float(np.max(np.abs(chunk))))
        written += len(chunk)

    with sf.SoundFile(str(wav_path), "w", samplerate=OUTPUT_RATE, channels=1, subtype="PCM_24") as wav:
        # 0.3 dB of headroom: resampling to 48 kHz can raise peaks slightly above the 24 kHz ceiling
        for block in _limited(gained, sr, PEAK_CEILING_DB - 0.3):
            y = stream.resample_chunk(block.astype(np.float32), last=False)
            y = np.concatenate([held, y])
            held = y[-fade_out:] if len(y) > fade_out else y
            emit(y[:len(y) - len(held)], wav)
        y = np.concatenate([held, stream.resample_chunk(np.zeros(0, np.float32), last=True)])
        if len(y):
            n = min(len(y), fade_out)
            y = y.copy()
            y[-n:] *= np.linspace(1, 0, n, dtype=np.float32)
        emit(y, wav)
    ok_mp3 = mp3.close() if mp3 is not None else False
    after = after_meter.result()
    info = {"lufs_before": None if before is None else round(before, 1),
            "lufs": None if after is None else round(after, 1), "gain_db": round(gain_db, 2),
            "peak_dbfs": round(20 * math.log10(max(peak, 1e-9)), 2) if written else None,
            "sample_rate": OUTPUT_RATE}
    return written / OUTPUT_RATE, info, ok_mp3


class _Mp3Writer:
    """Incremental MP3 encoder (PyAV). A failure only disables the MP3; the WAV is unaffected."""

    def __init__(self, path, sr, bitrate):
        self.path, self.sr, self.ok = path, sr, True
        try:
            import av
            self.av = av
            self.out = av.open(str(path), "w", format="mp3")
            self.stream = self.out.add_stream("mp3", rate=sr)
            self.stream.bit_rate = bitrate
            self.stream.layout = "mono"
            self.pts = 0
        except Exception:
            self.ok = False
            self._remove()

    def write(self, audio):
        if not self.ok:
            return
        try:
            frame = self.av.AudioFrame.from_ndarray(audio.astype(np.float32).reshape(1, -1), format="flt", layout="mono")
            frame.sample_rate = self.sr
            frame.pts = self.pts
            self.pts += len(audio)
            for packet in self.stream.encode(frame):
                self.out.mux(packet)
        except Exception:
            self.ok = False

    def close(self):
        if self.ok:
            try:
                for packet in self.stream.encode(None):
                    self.out.mux(packet)
            except Exception:
                self.ok = False
        try:
            if hasattr(self, "out"):
                self.out.close()
        except Exception:
            self.ok = False
        if not self.ok:
            self._remove()
        return self.ok

    def _remove(self):
        try:
            import os
            os.remove(self.path)
        except OSError:
            pass
