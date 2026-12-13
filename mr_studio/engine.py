"""The separation pipeline. Runs in its own process so it can be cancelled cleanly.

How quality is protected
------------------------
AI models only *estimate* each sound. If we rebuilt the MR by adding the estimated
instrument tracks back together, every small model error would end up in the result.
Instead, each stage only takes out the sound it is sure about, and everything else
stays exactly as it was in the original file:

    crowd        = model estimate
    vocals       = model estimate (run on  original - crowd)
    instruments  = model estimates (run on original - crowd - vocals)
    other        = original - crowd - vocals - (drums + bass + ...)   <- the remainder

So the tracks always add up to the original exactly. Turning a track off subtracts only
that track; with nothing turned off you get the original file back, sample for sample.
All math is float64/float32 at the file's own sample rate; nothing is clipped or
normalized along the way.
"""
import json
import logging
import os
import time
import traceback

import numpy as np

from . import audio_io, paths

# Model files (all free, downloaded once on first use).
MODELS = {
    "crowd": "mel_band_roformer_crowd_aufr33_viperx_sdr_8.7144.ckpt",
    # Mel-Band RoFormer by Kimberley Jensen: higher published vocal score (SDR 12.60 vs 11.77)
    # than BS-RoFormer 1297 and 2.3x faster on CPU (3.3x vs 7.6x real time, 4 cores).
    "vocals_high": "vocals_mel_band_roformer.ckpt",
    "vocals_fast": "Kim_Vocal_2.onnx",
    "inst4": "htdemucs_ft.yaml",
    "inst6": "htdemucs_6s.yaml",
}

# Approximate download sizes, so the UI can say how much will be fetched.
MODEL_FILES = {
    "crowd": (["mel_band_roformer_crowd_aufr33_viperx_sdr_8.7144.ckpt"], 913),
    "vocals_high": (["vocals_mel_band_roformer.ckpt"], 913),
    "vocals_fast": (["Kim_Vocal_2.onnx"], 67),
    "inst4": (["f7e0c4bc-ba3fe64a.th", "d12395a8-e57c48e6.th", "92cfc3b6-ef3bcb9c.th", "04573f0d-f3cf25b2.th"], 337),
    "inst6": (["5c90dfd2-34c22ccb.th"], 55),
}

STEMS = {
    "crowd": {"label": "박수·관중", "color": "#f59e0b"},
    "vocals": {"label": "보컬", "color": "#ec4899"},
    "drums": {"label": "드럼", "color": "#ef4444"},
    "bass": {"label": "베이스", "color": "#8b5cf6"},
    "guitar": {"label": "기타 (Guitar)", "color": "#22c55e"},
    "piano": {"label": "피아노", "color": "#06b6d4"},
    "other": {"label": "그 외 악기", "color": "#3b82f6"},
    "instrumental": {"label": "반주 (MR)", "color": "#3b82f6"},
}

MODEL_SR = 44100
HEADROOM_PEAK = 0.5  # models get the audio at -6 dBFS peak; outputs are scaled back exactly


def models_needed(options):
    keys = []
    if options.get("crowd") == "on":
        keys.append("crowd")
    keys.append("vocals_fast" if options.get("quality") == "fast" else "vocals_high")
    if options.get("instruments") in ("4", "6"):
        keys.append("inst" + options["instruments"])
    return keys


def missing_download_mb(options):
    mdir = paths.models_dir()
    total = 0
    for key in models_needed(options):
        files, mb = MODEL_FILES[key]
        if not all(os.path.exists(os.path.join(mdir, f)) for f in files):
            total += mb
    return total


def plan(options):
    """The stages a job goes through, with rough relative cost for the progress bar."""
    stages = [{"key": "load", "label": "파일 불러오기", "weight": 1}]
    if options.get("crowd") == "on":
        stages.append({"key": "crowd", "label": "박수·관중 소리 분리", "weight": 32})
    # Weights follow measured CPU speed (seconds of work per second of music).
    stages.append({"key": "vocals", "label": "보컬 분리", "weight": 33 if options.get("quality") != "fast" else 6})
    if options.get("instruments") in ("4", "6"):
        w = 30 if options["instruments"] == "4" else 6
        if options.get("quality") == "fast":
            w = w // 2
        stages.append({"key": "instruments", "label": "악기별 분리", "weight": w})
    stages.append({"key": "save", "label": "저장", "weight": 1})
    return stages


# ---------------------------------------------------------------------------
# Worker process
# ---------------------------------------------------------------------------

class _Reporter:
    """Turns the library's tqdm progress bars into messages for the UI."""

    def __init__(self, queue):
        self.queue = queue
        self.bars_done = 0
        self.bars_expected = 1
        self.last_sent = 0.0

    def reset(self, bars_expected):
        self.bars_done = 0
        self.bars_expected = max(1, bars_expected)

    def send(self, msg):
        self.queue.put(msg)

    def bar_update(self, bar):
        now = time.monotonic()
        total = bar.total or 0
        if getattr(bar, "unit", "") == "iB":  # model download
            if now - self.last_sent > 0.3 or (total and bar.n >= total):
                self.last_sent = now
                self.send({"type": "download", "done_mb": round(bar.n / 1e6, 1), "total_mb": round(total / 1e6, 1) if total else None})
            return
        if total and now - self.last_sent > 0.3:
            self.last_sent = now
            frac = (self.bars_done + min(1.0, bar.n / total)) / self.bars_expected
            self.send({"type": "progress", "value": min(0.99, frac)})

    def bar_closed(self, bar):
        if getattr(bar, "unit", "") == "iB":
            self.send({"type": "download", "finished": True})
            return
        if bar.total:
            self.bars_done += 1
            self.send({"type": "progress", "value": min(0.99, self.bars_done / self.bars_expected)})


def _install_tqdm_hook(reporter):
    import io

    import tqdm as tqdm_module

    base = tqdm_module.tqdm

    class ReportingTqdm(base):
        def __init__(self, *args, **kwargs):
            kwargs["file"] = io.StringIO()
            kwargs["mininterval"] = 0.25
            kwargs.pop("disable", None)
            super().__init__(*args, **kwargs)

        def update(self, n=1):
            out = super().update(n)
            reporter.bar_update(self)
            return out

        def close(self):
            if not getattr(self, "_mr_closed", False):
                self._mr_closed = True
                reporter.bar_closed(self)
            return super().close()

    tqdm_module.tqdm = ReportingTqdm


def _pick(result, want):
    """Find a stem in a model's output dict by name, ignoring case and 'No X' stems."""
    for name, arr in result.items():
        low = name.lower().strip()
        if low == want or (want in low and not low.startswith("no")):
            return arr
    raise KeyError(f"model output has no '{want}' stem (got {list(result)})")


def run_job(project_dir, options, queue):
    """Entry point of the worker process."""
    import sys

    # The Windows app has no console: give stray prints somewhere harmless to go.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.path.join(paths.data_dir(), "worker-error.log"), "a", encoding="utf-8")
    reporter = _Reporter(queue)
    _exit_with_parent()
    try:
        _install_tqdm_hook(reporter)
        paths.ensure_ffmpeg_on_path()
        _separate(project_dir, options, reporter)
        reporter.send({"type": "done"})
    except Exception as exc:  # noqa: BLE001 - everything goes back to the UI
        traceback.print_exc()
        reporter.send({"type": "error", "message": _friendly_error(exc), "detail": traceback.format_exc()})


def _exit_with_parent():
    """If the app itself is closed or crashes, stop instead of running on in the background."""
    import multiprocessing
    import threading

    parent = multiprocessing.parent_process()
    if parent is None:
        return

    def watch():
        while True:
            time.sleep(2)
            if not parent.is_alive():
                os._exit(1)

    threading.Thread(target=watch, daemon=True).start()


def _friendly_error(exc):
    text = str(exc)
    low = text.lower()
    if isinstance(exc, MemoryError) or "out of memory" in low or "not enough memory" in low:
        return "메모리가 부족해요. 다른 프로그램을 닫거나 '빠르게' 설정으로 다시 해 보세요."
    if "connection" in low or "urlopen" in low or "resolve" in low or "timed out" in low or "http" in low:
        return "모델을 내려받지 못했어요. 인터넷 연결을 확인하고 다시 시도해 주세요. (처음 한 번만 인터넷이 필요해요)"
    if "no space" in low or "disk" in low:
        return "저장 공간이 부족해요. 디스크 공간을 확보한 뒤 다시 시도해 주세요."
    return f"처리 중 문제가 생겼어요: {text}"


def _has_gpu():
    try:
        import torch

        return torch.cuda.is_available() or (hasattr(torch.backends, "mps") and torch.backends.mps.is_available())
    except Exception:
        return False


def _make_separator(options, model_key):
    from audio_separator.separator import Separator

    fast = options.get("quality") == "fast"
    # RoFormer overlap: 4 is the model's own setting; 2 is about twice as fast with a
    # barely measurable difference, so CPUs use 2 unless a graphics card is available.
    overlap = 4 if (_has_gpu() and not fast) else 2
    mdxc = {"segment_size": 256, "override_model_segment_size": False, "batch_size": None,
            "overlap": overlap, "pitch_shift": 0}
    demucs = {"segment_size": "Default", "shifts": 1 if fast else 2, "overlap": 0.25, "segments_enabled": True}
    mdx = {"hop_length": 1024, "segment_size": 256, "overlap": 0.25 if fast else 0.5, "batch_size": 1, "enable_denoise": False}
    sep = Separator(
        log_level=logging.WARNING,
        model_file_dir=paths.models_dir(),
        output_dir=os.path.join(paths.data_dir(), "tmp"),
        normalization_threshold=1.0,  # never rescale: we control levels ourselves
        amplification_threshold=0.0,
        sample_rate=MODEL_SR,
        mdxc_params=mdxc,
        demucs_params=demucs,
        mdx_params=mdx,
    )
    sep.load_model(MODELS[model_key])
    return sep


def _bars_for(model_key, options):
    # Demucs fine-tuned is a bag of 4 models, each with its own progress bar per shift.
    if model_key == "inst4":
        return 4 * (1 if options.get("quality") == "fast" else 2)
    if model_key == "inst6":
        return 1 if options.get("quality") == "fast" else 2
    return 1


def _run_model(options, model_key, audio44, reporter):
    peak = float(np.max(np.abs(audio44))) if audio44.size else 0.0
    k = HEADROOM_PEAK / peak if peak > 1e-9 else 1.0
    sep = _make_separator(options, model_key)
    reporter.reset(_bars_for(model_key, options))
    result = sep.separate_numpy((audio44 * k).astype(np.float32), MODEL_SR)
    out = {name: (np.asarray(arr, dtype=np.float32) / np.float32(k)) for name, arr in result.items()}
    del sep
    _free_memory()
    return out


def _free_memory():
    import gc

    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        if hasattr(torch, "mps") and torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except Exception:
        pass


def _separate(project_dir, options, reporter):
    meta_path = os.path.join(project_dir, "meta.json")
    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)
    stage_keys = [s["key"] for s in plan(options)]
    stage = lambda key: reporter.send({"type": "stage", "index": stage_keys.index(key)})  # noqa: E731

    # 1. Load the original exactly as it is.
    stage("load")
    original, sr, info = audio_io.load_audio(os.path.join(project_dir, meta["source_file"]))
    frames, channels = original.shape
    audio_io.save_float(os.path.join(project_dir, "original.wav"), original, sr)
    mix44 = audio_io.to_model_input(original, sr, MODEL_SR)

    back = lambda arr: audio_io.from_model_output(arr, sr, channels, frames, MODEL_SR)  # noqa: E731
    stems = {}

    # 2. Crowd / applause, taken from the full mix.
    if "crowd" in stage_keys:
        stage("crowd")
        res = _run_model(options, "crowd", mix44, reporter)
        crowd44 = _pick(res, "crowd")
        stems["crowd"] = back(crowd44)
        mix44 = (mix44 - crowd44).astype(np.float32)

    # 3. Vocals, from what is left.
    stage("vocals")
    vkey = "vocals_fast" if options.get("quality") == "fast" else "vocals_high"
    res = _run_model(options, vkey, mix44, reporter)
    vocals44 = _pick(res, "vocals")
    stems["vocals"] = back(vocals44)
    mix44 = (mix44 - vocals44).astype(np.float32)

    # 4. Instruments, from the accompaniment.
    if "instruments" in stage_keys:
        stage("instruments")
        key = "inst" + options["instruments"]
        res = _run_model(options, key, mix44, reporter)
        names = ["drums", "bass"] + (["guitar", "piano"] if key == "inst6" else [])
        for name in names:
            stems[name] = back(_pick(res, name))
        # Vocal traces the vocal model left behind (reverb tails, backing voices)
        # belong with the vocals, so muting vocals removes them too.
        try:
            stems["vocals"] = stems["vocals"] + back(_pick(res, "vocals"))
        except KeyError:
            pass

    # 5. The remainder: everything not claimed above, straight from the original.
    stage("save")
    rest_key = "other" if "instruments" in stage_keys else "instrumental"
    rest = original.astype(np.float64)
    for arr in stems.values():
        rest -= arr
    stems[rest_key] = rest.astype(np.float32)
    del rest

    order = [k for k in ("vocals", "crowd", "drums", "bass", "guitar", "piano", "other", "instrumental") if k in stems]
    stem_dir = os.path.join(project_dir, "stems")
    os.makedirs(stem_dir, exist_ok=True)
    peak_data = {}
    peak = float(np.max(np.abs(original))) if original.size else 0.0
    for key in order:
        audio_io.save_float(os.path.join(stem_dir, key + ".wav"), stems[key], sr)
        peak_data[key] = audio_io.peaks(stems[key])
        peak = max(peak, float(np.max(np.abs(stems[key]))))
    with open(os.path.join(project_dir, "peaks.json"), "w", encoding="utf-8") as f:
        json.dump(peak_data, f)

    check = original.astype(np.float64)
    for key in order:
        check -= stems[key]
    err = float(np.max(np.abs(check)))
    meta.update({
        "status": "ready",
        "options": options,
        "sample_rate": sr,
        "channels": channels,
        "frames": frames,
        "duration": frames / sr,
        "stems": [{"key": k, **STEMS[k]} for k in order],
        "reconstruction_error": err,
        "preview_scale": min(1.0, 0.99 / peak) if peak > 0 else 1.0,
        "finished": time.time(),
    })
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
