"""Quick check that a built app has everything it needs. Used by the build pipeline.

Exit code 0 = OK. Does not download models.
"""
import multiprocessing
import os
import sys
import tempfile
import time
import traceback


def _child(q):
    try:
        import torch  # noqa: F401
        from audio_separator.separator import Separator  # noqa: F401
        from audio_separator.separator.architectures import mdx_separator, mdxc_separator  # noqa: F401

        q.put("ok")
    except Exception as exc:  # noqa: BLE001
        q.put(f"fail: {exc}")


def run():
    import numpy as np
    import soundfile as sf

    from . import audio_io, paths

    log = []
    ok = True

    def check(name, fn):
        nonlocal ok
        t = time.time()
        try:
            fn()
            log.append(f"[ok]   {name} ({time.time() - t:.1f}s)")
        except Exception:
            ok = False
            log.append(f"[FAIL] {name}\n{traceback.format_exc()}")

    def ffmpeg():
        assert paths.ensure_ffmpeg_on_path(), "no ffmpeg"

    def roundtrip():
        with tempfile.TemporaryDirectory() as tmp:
            sr = 48000
            t = np.arange(sr) / sr
            x = np.stack([np.sin(2 * np.pi * 440 * t), np.sin(2 * np.pi * 660 * t)], 1) * 0.5
            src = os.path.join(tmp, "a.wav")
            sf.write(src, x, sr, subtype="PCM_24")
            y, sr2, _ = audio_io.load_audio(src)
            assert sr2 == sr and y.shape == x.shape and np.max(np.abs(y - x)) < 1e-6
            m = audio_io.to_model_input(y, sr)
            back = audio_io.from_model_output(m, sr, 2, len(y))
            assert np.max(np.abs(back - y)[2000:-2000]) < 1e-4  # edges of an abrupt test tone differ slightly
            mp3 = os.path.join(tmp, "a.mp3")
            audio_io.write_export(mp3, y, sr, "mp3")
            z, _, _ = audio_io.load_audio(mp3)  # mp3 decode through soundfile or ffmpeg
            assert z.shape[1] == 2
            for fmt in ("wav16", "wav24", "wav32f", "flac24"):
                audio_io.write_export(os.path.join(tmp, "o." + fmt), y, sr, fmt)

    def engine_imports():
        import onnxruntime  # noqa: F401
        import torch
        from audio_separator.separator import Separator

        Separator(info_only=True, model_file_dir=paths.models_dir())
        # Every model type the app uses must import inside the built app.
        from audio_separator.separator.architectures import (  # noqa: F401
            demucs_separator,
            mdx_separator,
            mdxc_separator,
        )
        log.append(f"       torch {torch.__version__}, cuda={torch.cuda.is_available()}")

    def worker_process():
        ctx = multiprocessing.get_context("spawn")
        q = ctx.Queue()
        p = ctx.Process(target=_child, args=(q,))
        p.start()
        res = q.get(timeout=300)
        p.join(30)
        assert res == "ok", res

    def web_files():
        for f in ("index.html", "app.js", "style.css"):
            assert os.path.exists(paths.resource_path("web", f)), f

    check("ffmpeg", ffmpeg)
    check("web files", web_files)
    check("audio read/write", roundtrip)
    check("separation engine", engine_imports)
    check("worker process", worker_process)
    text = "\n".join(log) + ("\nSELFTEST OK\n" if ok else "\nSELFTEST FAILED\n")
    print(text, flush=True)
    try:
        with open(os.path.join(paths.data_dir(), "selftest.log"), "w", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass
    sys.exit(0 if ok else 1)
