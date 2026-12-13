"""Reading and writing audio without losing quality.

Everything inside the app is 32-bit float at the file's own sample rate. Conversions
to integer formats happen only once, at export, with dither for 16-bit and a clean
gain change (never hard clipping) when the mix would go over full scale.
"""
import os
import subprocess
import sys
import tempfile

import numpy as np
import soundfile as sf

from . import paths

# Formats offered in the export menu.
EXPORT_FORMATS = {
    "wav24": {"ext": "wav", "label": "WAV 24-bit (추천)", "subtype": "PCM_24", "format": "WAV"},
    "wav16": {"ext": "wav", "label": "WAV 16-bit (CD 음질)", "subtype": "PCM_16", "format": "WAV"},
    "wav32f": {"ext": "wav", "label": "WAV 32-bit float (원본 그대로)", "subtype": "FLOAT", "format": "WAV"},
    "flac24": {"ext": "flac", "label": "FLAC 24-bit (무손실 압축)", "subtype": "PCM_24", "format": "FLAC"},
    "flac16": {"ext": "flac", "label": "FLAC 16-bit (무손실 압축)", "subtype": "PCM_16", "format": "FLAC"},
    "mp3": {"ext": "mp3", "label": "MP3 320kbps (용량 작음, 손실 압축)", "subtype": None, "format": "MP3"},
}

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW


def _run_ffmpeg(args):
    exe = paths.ffmpeg_exe()
    if not exe:
        raise RuntimeError("ffmpeg를 찾을 수 없어요.")
    proc = subprocess.run(
        [exe, "-hide_banner", "-loglevel", "error", "-y", *args],
        capture_output=True,
        creationflags=_NO_WINDOW,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace").strip() or "ffmpeg 오류")


def load_audio(path):
    """Return (frames x channels float32 array, sample_rate, info).

    WAV/FLAC/AIFF/OGG/MP3 are read directly; anything else (M4A, AAC, video files...)
    is decoded by ffmpeg to 32-bit float first. More than two channels are folded to
    stereo, since the separation models work in stereo.
    """
    info = {"source_format": os.path.splitext(path)[1].lstrip(".").upper()}
    data = sr = None
    try:
        meta = sf.info(path)
        info["source_subtype"] = meta.subtype
        if meta.channels <= 2:
            data, sr = sf.read(path, dtype="float32", always_2d=True)
    except Exception:
        data = None
    if data is None:
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "decoded.wav")
            args = ["-i", path, "-vn", "-map", "0:a:0", "-c:a", "pcm_f32le"]
            try:
                channels = sf.info(path).channels
            except Exception:
                channels = None
            if channels is None or channels > 2:
                args += ["-ac", "2"]
            _run_ffmpeg(args + [out])
            data, sr = sf.read(out, dtype="float32", always_2d=True)
            if data.shape[1] > 2:
                data = data[:, :2]
    if data.size == 0:
        raise ValueError("오디오가 비어 있어요.")
    if not np.isfinite(data).all():
        data = np.nan_to_num(data, nan=0.0, posinf=0.0, neginf=0.0)
    info["channels"] = int(data.shape[1])
    info["sample_rate"] = int(sr)
    info["frames"] = int(data.shape[0])
    return data, int(sr), info


def save_float(path, data, sr):
    """Internal storage: lossless 32-bit float WAV (RF64 when it would pass 4 GB)."""
    fmt = "RF64" if data.nbytes > 3_800_000_000 else "WAV"
    sf.write(path, np.asarray(data, dtype=np.float32), sr, subtype="FLOAT", format=fmt)


def _tpdf_dither(data, bits, rng):
    lsb = 1.0 / (2 ** (bits - 1))
    noise = (rng.random(data.shape) - rng.random(data.shape)) * lsb
    return data + noise


def prepare_for_export(data, fmt_key, rng=None):
    """Make float audio safe for the chosen format.

    Returns (audio, gain_db). If the peak is over full scale and the format cannot hold
    it, the whole file is turned down evenly (a pure volume change, no distortion), and
    the amount is reported so the UI can tell the user.
    """
    spec = EXPORT_FORMATS[fmt_key]
    data = np.asarray(data, dtype=np.float64)
    gain_db = 0.0
    if spec["subtype"] != "FLOAT":
        peak = float(np.max(np.abs(data))) if data.size else 0.0
        ceiling = 0.999  # leaves room for dither and MP3 encoding
        if spec["format"] == "MP3":
            ceiling = 0.977  # -0.2 dBFS: MP3 decoding can overshoot slightly
        if peak > ceiling:
            g = ceiling / peak
            data = data * g
            gain_db = 20 * np.log10(g)
    if spec["subtype"] == "PCM_16":
        data = _tpdf_dither(data, 16, rng or np.random.default_rng())
        data = np.clip(data, -1.0, 1.0 - 1.0 / 32768)
    elif spec["subtype"] == "PCM_24":
        data = np.clip(data, -1.0, 1.0 - 1.0 / 8388608)
    return data, gain_db


def write_export(path, data, sr, fmt_key):
    """Write a finished mix. Returns the gain change (dB) that was needed, 0.0 if none."""
    spec = EXPORT_FORMATS[fmt_key]
    data, gain_db = prepare_for_export(data, fmt_key)
    if spec["format"] == "MP3":
        with tempfile.TemporaryDirectory() as tmp:
            tmp_wav = os.path.join(tmp, "mix.wav")
            sf.write(tmp_wav, data.astype(np.float32), sr, subtype="FLOAT")
            args = ["-i", tmp_wav, "-c:a", "libmp3lame", "-b:a", "320k"]
            if sr not in (32000, 44100, 48000):
                args += ["-ar", "48000" if sr > 48000 else "44100"]
            _run_ffmpeg(args + [path])
    else:
        fmt = spec["format"]
        if fmt == "WAV" and data.shape[0] * data.shape[1] * 4 > 3_800_000_000:
            fmt = "RF64"
        sf.write(path, data, sr, subtype=spec["subtype"], format=fmt)
    return gain_db


def to_model_input(data, sr, target_sr=44100):
    """Stereo float32 at the model's sample rate (high-quality soxr resampling)."""
    x = data if data.shape[1] == 2 else np.repeat(data[:, :1], 2, axis=1)
    if sr != target_sr:
        import soxr

        x = soxr.resample(x, sr, target_sr, quality="VHQ")
    return np.ascontiguousarray(x, dtype=np.float32)


def from_model_output(stem, sr, channels, frames, model_sr=44100):
    """Bring a model output back to the original sample rate, channel count and length."""
    y = np.asarray(stem, dtype=np.float32)
    if sr != model_sr:
        import soxr

        y = soxr.resample(y, model_sr, sr, quality="VHQ")
    if y.shape[0] < frames:
        y = np.pad(y, ((0, frames - y.shape[0]), (0, 0)))
    y = y[:frames]
    if channels == 1:
        y = y.mean(axis=1, keepdims=True)
    return y.astype(np.float32)


def peaks(data, buckets=4000):
    """Min/max envelope for drawing a waveform."""
    mono = data.mean(axis=1) if data.ndim == 2 else data
    n = len(mono)
    if n == 0:
        return []
    buckets = max(1, min(buckets, n))
    edges = np.linspace(0, n, buckets + 1).astype(np.int64)
    hi = np.maximum.reduceat(mono, edges[:-1])
    lo = np.minimum.reduceat(mono, edges[:-1])
    out = np.empty(buckets * 2, dtype=np.float32)
    out[0::2] = lo
    out[1::2] = hi
    return [round(float(v), 4) for v in out]
