"""Local web server that the app window talks to. Listens on 127.0.0.1 only."""
import json
import mimetypes
import multiprocessing
import os
import queue
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import numpy as np
import soundfile as sf

from . import __version__, audio_io, engine, paths

# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")


def project_dir(pid):
    if not _ID_RE.match(pid or ""):
        raise KeyError(pid)
    d = os.path.join(paths.projects_dir(), pid)
    if not os.path.isdir(d):
        raise KeyError(pid)
    return d


def read_meta(pid):
    with open(os.path.join(project_dir(pid), "meta.json"), encoding="utf-8") as f:
        return json.load(f)


def write_meta(pid, meta):
    path = os.path.join(project_dir(pid), "meta.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def list_projects():
    out = []
    root = paths.projects_dir()
    for pid in os.listdir(root):
        try:
            out.append(read_meta(pid))
        except Exception:
            continue
    out.sort(key=lambda m: m.get("created", 0), reverse=True)
    return out


def safe_filename(name):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return name[:120] or "audio"


# ---------------------------------------------------------------------------
# Separation job (one at a time, in a child process)
# ---------------------------------------------------------------------------

class Job:
    def __init__(self, pid, options):
        self.pid = pid
        self.options = options
        self.stages = engine.plan(options)
        self.stage_index = 0
        self.stage_progress = 0.0
        self.download = None
        self.state = "running"
        self.error = None
        self.error_detail = None
        self.started = time.time()
        self.finished = None
        self.queue = None
        self.process = None

    def overall(self):
        weights = [s["weight"] for s in self.stages]
        done = sum(weights[: self.stage_index]) + weights[self.stage_index] * self.stage_progress
        return 1.0 if self.state == "done" else min(0.995, done / sum(weights))

    def to_json(self):
        elapsed = (self.finished or time.time()) - self.started
        return {
            "project": self.pid,
            "state": self.state,
            "stages": [{"key": s["key"], "label": s["label"]} for s in self.stages],
            "stage_index": self.stage_index,
            "stage_progress": self.stage_progress,
            "overall": self.overall(),
            "download": self.download,
            "elapsed": elapsed,
            "error": self.error,
            "error_detail": self.error_detail,
        }


class JobManager:
    def __init__(self):
        self.job = None
        self.lock = threading.Lock()

    def busy(self):
        return self.job is not None and self.job.state == "running"

    def start(self, pid, options):
        with self.lock:
            if self.busy():
                raise RuntimeError("이미 다른 곡을 분리하고 있어요. 끝난 뒤에 다시 시도해 주세요.")
            job = Job(pid, options)
            ctx = multiprocessing.get_context("spawn")
            job.queue = ctx.Queue()
            job.process = ctx.Process(target=engine.run_job, args=(project_dir(pid), options, job.queue), daemon=True)
            job.process.start()
            self.job = job
            meta = read_meta(pid)
            meta["status"] = "processing"
            meta["options"] = options
            write_meta(pid, meta)
            threading.Thread(target=self._pump, args=(job,), daemon=True).start()
            return job

    def _pump(self, job):
        while job.state == "running":
            try:
                msg = job.queue.get(timeout=0.5)
            except queue.Empty:
                if not job.process.is_alive() and job.state == "running":
                    # The worker died without saying why (e.g. killed for using too much memory).
                    time.sleep(0.5)
                    if job.state == "running" and job.queue.empty():
                        self._fail(job, "처리 프로그램이 갑자기 종료됐어요. 메모리가 부족했을 수 있어요. "
                                        "다른 프로그램을 닫고 '빠르게' 설정으로 다시 해 보세요.", None)
                continue
            except (EOFError, OSError):
                continue
            kind = msg.get("type")
            if kind == "stage":
                job.stage_index = msg["index"]
                job.stage_progress = 0.0
                job.download = None
            elif kind == "progress":
                job.stage_progress = max(job.stage_progress, float(msg["value"]))
            elif kind == "download":
                job.download = None if msg.get("finished") else {"done_mb": msg.get("done_mb"), "total_mb": msg.get("total_mb")}
            elif kind == "done":
                job.state = "done"
                job.finished = time.time()
            elif kind == "error":
                self._fail(job, msg.get("message"), msg.get("detail"))

    def _fail(self, job, message, detail):
        job.state = "error"
        job.error = message
        job.error_detail = detail
        job.finished = time.time()
        try:
            meta = read_meta(job.pid)
            meta["status"] = "new"
            write_meta(job.pid, meta)
        except Exception:
            pass

    def cancel(self):
        with self.lock:
            job = self.job
            if not job or job.state != "running":
                return
            job.state = "cancelled"
            job.finished = time.time()
            if job.process and job.process.is_alive():
                job.process.terminate()
                job.process.join(5)
                if job.process.is_alive():
                    job.process.kill()
            try:
                meta = read_meta(job.pid)
                meta["status"] = "new"
                write_meta(job.pid, meta)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def _stem_path(pid, key):
    return os.path.join(project_dir(pid), "stems", key + ".wav")


def _unique(path):
    base, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(path):
        path = f"{base} ({n}){ext}"
        n += 1
    return path


def _mix_name(meta, gains):
    labels = {s["key"]: s["label"] for s in meta["stems"]}
    labels.update({"crowd": "박수", "instrumental": "반주"})  # shorter names read better in file names
    keys = [s["key"] for s in meta["stems"]]
    on = [k for k in keys if gains.get(k, 1.0) > 0]
    if any(0 < gains.get(k, 1.0) != 1.0 for k in keys):
        return "커스텀 믹스"
    if len(on) == len(keys):
        return "원본"
    if len(on) == 1:
        return labels[on[0]].split(" (")[0] + "만"
    tags = []
    off = [k for k in keys if k not in on]
    if "vocals" in off:
        tags.append("MR")
    for k in off:
        if k != "vocals":
            tags.append(labels[k].split(" (")[0] + " 제거")
    return "·".join(tags)


def export(pid, gains, fmt_key, mode):
    if fmt_key not in audio_io.EXPORT_FORMATS:
        raise ValueError("지원하지 않는 형식이에요.")
    meta = read_meta(pid)
    if meta.get("status") != "ready":
        raise ValueError("아직 분리가 끝나지 않은 곡이에요.")
    spec = audio_io.EXPORT_FORMATS[fmt_key]
    sr = meta["sample_rate"]
    song = safe_filename(os.path.splitext(meta["name"])[0])
    gains = {k: float(np.clip(float(v), 0.0, 4.0)) for k, v in (gains or {}).items()}
    out_dir = os.path.join(paths.export_root(), song)
    os.makedirs(out_dir, exist_ok=True)

    if mode == "stems":
        folder = _unique(os.path.join(out_dir, "트랙별"))
        os.makedirs(folder)
        tracks = {}
        for s in meta["stems"]:
            data, _ = sf.read(_stem_path(pid, s["key"]), dtype="float32", always_2d=True)
            tracks[s["key"]] = data.astype(np.float64)
        # One shared level change for all tracks, so they still line up when mixed in another program.
        peak = max(float(np.max(np.abs(t))) for t in tracks.values())
        shared = 1.0
        if spec["subtype"] != "FLOAT" and peak > 0.999:
            shared = 0.999 / peak
        files = []
        for i, s in enumerate(meta["stems"], 1):
            path = os.path.join(folder, f"{i:02d} {safe_filename(s['label'])}.{spec['ext']}")
            audio_io.write_export(path, tracks[s["key"]] * shared, sr, fmt_key)
            files.append(path)
        return {"files": files, "folder": folder, "gain_db": 20 * np.log10(shared) if shared < 1 else 0.0}

    mix = None
    for s in meta["stems"]:
        g = gains.get(s["key"], 1.0)
        if g <= 0:
            continue
        data, _ = sf.read(_stem_path(pid, s["key"]), dtype="float32", always_2d=True)
        part = data.astype(np.float64) * g
        mix = part if mix is None else mix + part
    if mix is None:
        raise ValueError("모든 트랙이 꺼져 있어요. 최소 한 개는 켜 주세요.")
    path = _unique(os.path.join(out_dir, f"{song} [{_mix_name(meta, gains)}].{spec['ext']}"))
    gain_db = audio_io.write_export(path, mix, sr, fmt_key)
    return {"files": [path], "folder": out_dir, "gain_db": gain_db}


def preview_scale(pid):
    """One shared level for all preview files, so 'original minus a track' still cancels exactly."""
    meta = read_meta(pid)
    if "preview_scale" not in meta:
        peak = 0.0
        for path in [os.path.join(project_dir(pid), "original.wav")] + [_stem_path(pid, s["key"]) for s in meta["stems"]]:
            data, _ = sf.read(path, dtype="float32", always_2d=True)
            peak = max(peak, float(np.max(np.abs(data))) if data.size else 0.0)
        meta["preview_scale"] = min(1.0, 0.99 / peak) if peak > 0 else 1.0
        write_meta(pid, meta)
    return meta["preview_scale"]


def preview_file(pid, key):
    """16-bit copy of a track for in-app playback (the float original is used for export)."""
    meta = read_meta(pid)
    if key == "original":
        src = os.path.join(project_dir(pid), "original.wav")
    elif key in [s["key"] for s in meta.get("stems", [])]:
        src = _stem_path(pid, key)
    else:
        raise KeyError(key)
    d = os.path.join(project_dir(pid), "preview")
    os.makedirs(d, exist_ok=True)
    out = os.path.join(d, key + ".wav")
    if not os.path.exists(out):
        scale = preview_scale(pid)
        data, sr = sf.read(src, dtype="float32", always_2d=True)
        data = audio_io._tpdf_dither(data.astype(np.float64) * scale, 16, np.random.default_rng())
        data = np.clip(data, -1.0, 1.0 - 1.0 / 32768)
        tmp = out + ".tmp"
        sf.write(tmp, data, sr, subtype="PCM_16", format="WAV")
        os.replace(tmp, out)
    return out


def open_in_file_manager(path):
    path = os.path.realpath(path)
    allowed = [os.path.realpath(paths.export_root()), os.path.realpath(paths.data_dir())]
    if not any(path == a or path.startswith(a + os.sep) for a in allowed):
        raise PermissionError(path)
    if os.path.isfile(path):
        path = os.path.dirname(path)
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# ---------------------------------------------------------------------------
# System info (GPU detection is slow because it imports torch, so it runs in the background)
# ---------------------------------------------------------------------------

_device = {"kind": "checking", "label": "확인 중…"}


def _detect_device():
    try:
        import torch

        if torch.cuda.is_available():
            _device.update(kind="cuda", label=f"NVIDIA 그래픽카드 가속 ({torch.cuda.get_device_name(0)})")
        elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            _device.update(kind="mps", label="Apple 칩 가속 (Metal)")
        else:
            _device.update(kind="cpu", label=f"CPU 처리 (코어 {os.cpu_count()}개)")
    except Exception as exc:  # noqa: BLE001
        _device.update(kind="cpu", label=f"CPU 처리 ({exc.__class__.__name__})")


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr):
        super().__init__(addr, Handler)
        self.token = secrets.token_urlsafe(24)
        self.jobs = JobManager()
        self.last_heartbeat = None
        self.web_root = paths.resource_path("web")


class Handler(BaseHTTPRequestHandler):
    server: Server
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    # --- helpers -----------------------------------------------------------
    def _send(self, code, body=b"", ctype="application/json; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _error(self, code, message):
        self._json({"error": message}, code)

    def _body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _authorized(self):
        return secrets.compare_digest(self.headers.get("X-Token", ""), self.server.token)

    def _send_file(self, path, ctype=None):
        ctype = ctype or mimetypes.guess_type(path)[0] or "application/octet-stream"
        size = os.path.getsize(path)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with open(path, "rb") as f:
            shutil.copyfileobj(f, self.wfile, 1 << 20)

    # --- routing -------------------------------------------------------------
    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def _dispatch(self, method):
        if not self._host_ok():
            return self._error(403, "forbidden")
        url = urlparse(self.path)
        parts = [unquote(p) for p in url.path.strip("/").split("/") if p]
        try:
            if not parts or parts[0] != "api":
                if method != "GET":
                    return self._error(405, "method")
                return self._static(url.path)
            if not self._authorized():
                return self._error(403, "token")
            return self._api(method, parts[1:], parse_qs(url.query))
        except KeyError:
            return self._error(404, "찾을 수 없어요.")
        except (ValueError, RuntimeError, PermissionError) as exc:
            return self._error(400, str(exc))
        except (BrokenPipeError, ConnectionResetError):
            return None
        except Exception as exc:  # noqa: BLE001
            import traceback

            traceback.print_exc()
            return self._error(500, f"오류가 났어요: {exc}")

    def _static(self, path):
        rel = path.lstrip("/") or "index.html"
        full = os.path.realpath(os.path.join(self.server.web_root, rel))
        root = os.path.realpath(self.server.web_root)
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return self._error(404, "not found")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            self._send(200, f.read(), ctype)

    def _api(self, method, parts, query):
        srv = self.server
        route = (method, *parts[:1])

        if route == ("POST", "heartbeat"):
            srv.last_heartbeat = time.time()
            return self._json({"ok": True})

        if route == ("GET", "info"):
            return self._json({
                "version": __version__,
                "device": _device,
                "export_root": paths.export_root(),
                "formats": [{"key": k, "label": v["label"]} for k, v in audio_io.EXPORT_FORMATS.items()],
            })

        if route == ("GET", "download-size"):
            opts = {k: v[0] for k, v in query.items()}
            return self._json({"mb": engine.missing_download_mb(opts)})

        if route == ("GET", "job"):
            job = srv.jobs.job
            return self._json(job.to_json() if job else None)

        if route == ("POST", "job") and parts[1:] == ["cancel"]:
            srv.jobs.cancel()
            return self._json({"ok": True})

        if route == ("POST", "open"):
            open_in_file_manager(self._body_json().get("path", ""))
            return self._json({"ok": True})

        if route == ("GET", "projects") and len(parts) == 1:
            return self._json(list_projects())

        if route == ("POST", "projects") and len(parts) == 1:
            return self._upload(query)

        if parts[:1] == ["projects"] and len(parts) >= 2:
            pid = parts[1]
            sub = parts[2:]
            if method == "GET" and not sub:
                meta = read_meta(pid)
                if meta.get("status") == "ready":
                    meta["preview_scale"] = preview_scale(pid)
                peaks_path = os.path.join(project_dir(pid), "peaks.json")
                if os.path.exists(peaks_path):
                    with open(peaks_path, encoding="utf-8") as f:
                        meta["peaks"] = json.load(f)
                return self._json(meta)
            if method == "GET" and len(sub) == 2 and sub[0] == "audio":
                return self._send_file(preview_file(pid, sub[1]), "audio/wav")
            if method == "POST" and sub == ["separate"]:
                options = self._clean_options(self._body_json())
                srv.jobs.start(pid, options)
                return self._json(srv.jobs.job.to_json())
            if method == "POST" and sub == ["export"]:
                body = self._body_json()
                return self._json(export(pid, body.get("gains"), body.get("format", "wav24"), body.get("mode", "mix")))
            if method == "POST" and sub == ["rename"]:
                meta = read_meta(pid)
                meta["name"] = str(self._body_json().get("name", meta["name"]))[:200]
                write_meta(pid, meta)
                return self._json(meta)
            if method == "POST" and sub == ["delete"]:
                job = srv.jobs.job
                if job and job.pid == pid and job.state == "running":
                    raise RuntimeError("분리 중인 곡은 지울 수 없어요. 먼저 취소해 주세요.")
                shutil.rmtree(project_dir(pid), ignore_errors=True)
                return self._json({"ok": True})
        return self._error(404, "없는 기능이에요.")

    @staticmethod
    def _clean_options(raw):
        return {
            "crowd": "off" if raw.get("crowd") == "off" else "on",
            "instruments": raw.get("instruments") if raw.get("instruments") in ("none", "4", "6") else "6",
            "quality": raw.get("quality") if raw.get("quality") in ("high", "fast") else "high",
        }

    def _upload(self, query):
        name = (query.get("name") or ["audio"])[0]
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            raise ValueError("빈 파일이에요.")
        pid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        d = os.path.join(paths.projects_dir(), pid)
        os.makedirs(d)
        ext = os.path.splitext(name)[1].lower()[:10] or ".bin"
        src = "source" + ext
        try:
            with open(os.path.join(d, src), "wb") as f:
                remaining = length
                while remaining > 0:
                    chunk = self.rfile.read(min(remaining, 1 << 20))
                    if not chunk:
                        raise ValueError("파일 전송이 중간에 끊겼어요.")
                    f.write(chunk)
                    remaining -= len(chunk)
            meta = {"id": pid, "name": os.path.basename(name), "source_file": src,
                    "status": "new", "created": time.time()}
            try:
                info = sf.info(os.path.join(d, src))
                meta.update(duration=info.duration, sample_rate=info.samplerate, channels=info.channels)
            except Exception:
                pass
            with open(os.path.join(d, "meta.json"), "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=1)
        except Exception:
            shutil.rmtree(d, ignore_errors=True)
            raise
        return self._json(meta)


def create_server(port=0):
    threading.Thread(target=_detect_device, daemon=True).start()
    srv = Server(("127.0.0.1", port))
    return srv
