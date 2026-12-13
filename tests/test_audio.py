"""Fast checks that need no AI models:  python -m pytest tests"""
import os

import numpy as np
import soundfile as sf

from mr_studio import audio_io, server


def test_export_never_clips(tmp_path):
    sr = 44100
    t = np.arange(sr) / sr
    loud = np.stack([np.sin(2 * np.pi * 220 * t)] * 2, 1) * 1.6  # 4 dB over full scale
    for fmt in ("wav16", "wav24", "flac24"):
        path = tmp_path / f"o.{audio_io.EXPORT_FORMATS[fmt]['ext']}"
        gain_db = audio_io.write_export(str(path), loud, sr, fmt)
        back, _ = sf.read(str(path), dtype="float64")
        assert gain_db < -4.0
        # a clean level change: same shape as the input, just quieter
        scaled = loud * (10 ** (gain_db / 20))
        assert np.max(np.abs(back - scaled)) < 1e-3


def test_float_export_is_untouched(tmp_path):
    x = np.random.default_rng(0).standard_normal((1000, 2)) * 2.0
    path = tmp_path / "f.wav"
    assert audio_io.write_export(str(path), x, 48000, "wav32f") == 0.0
    back, _ = sf.read(str(path), dtype="float64")
    assert np.max(np.abs(back - x.astype(np.float32))) == 0.0


def test_resample_roundtrip_is_transparent():
    sr = 48000
    rng = np.random.default_rng(1)
    x = rng.standard_normal((sr * 2, 2)).astype(np.float32) * 0.1
    # band-limit below the 44.1 kHz Nyquist so the round trip can be exact
    spec = np.fft.rfft(x, axis=0)
    spec[int(len(spec) * 20000 / 24000):] = 0
    x = np.fft.irfft(spec, n=len(x), axis=0).astype(np.float32)
    m = audio_io.to_model_input(x, sr)
    back = audio_io.from_model_output(m, sr, 2, len(x))
    err = np.max(np.abs(back - x)[4000:-4000])
    assert err < 1e-4


def test_mono_stays_mono():
    x = np.zeros((1000, 1), np.float32)
    m = audio_io.to_model_input(x, 44100)
    assert m.shape == (1000, 2)
    assert audio_io.from_model_output(m, 44100, 1, 1000).shape == (1000, 1)


def test_mix_names():
    meta = {"stems": [{"key": k, "label": l} for k, l in
                      [("vocals", "보컬"), ("crowd", "박수·관중"), ("drums", "드럼"), ("other", "그 외 악기")]]}
    assert server._mix_name(meta, {"vocals": 0, "crowd": 0}) == "MR·박수 제거"
    assert server._mix_name(meta, {"crowd": 0}) == "박수 제거"
    assert server._mix_name(meta, {}) == "원본"
    assert server._mix_name(meta, {"vocals": 1, "crowd": 0, "drums": 0, "other": 0}) == "보컬만"
    assert server._mix_name(meta, {"drums": 0.5}) == "커스텀 믹스"


def test_safe_filename():
    assert server.safe_filename('a/b:c*?"<>|.mp3') == "a_b_c______.mp3"
    assert os.sep not in server.safe_filename("../../etc/passwd")
