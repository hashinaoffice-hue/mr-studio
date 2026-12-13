"""Start MR Studio: local server + an app window (or the default browser as a fallback)."""
import argparse
import multiprocessing
import os
import sys
import threading
import time
import webbrowser

from . import paths, server


def _reset_interrupted_projects():
    """A project left 'processing' by a crash or forced quit can be separated again."""
    for meta in server.list_projects():
        if meta.get("status") == "processing":
            meta["status"] = "new"
            try:
                server.write_meta(meta["id"], meta)
            except Exception:
                pass


def _watch_browser(srv):
    """Browser mode has no window to close, so stop once the page has been gone a while."""
    while True:
        time.sleep(5)
        hb = srv.last_heartbeat
        if hb and time.time() - hb > 45 and not srv.jobs.busy():
            srv.shutdown()
            return


def main():
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser(prog="mr-studio")
    parser.add_argument("--browser", action="store_true", help="열린 창 대신 기본 웹 브라우저 사용")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-open", action="store_true", help="창/브라우저를 열지 않음 (테스트용)")
    parser.add_argument("--selftest", action="store_true", help="설치 상태 점검 후 종료")
    args = parser.parse_args()

    # A windowed build on Windows has no console; keep stray prints from crashing.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.path.join(paths.data_dir(), "error.log"), "a", encoding="utf-8")

    if args.selftest:
        from . import selftest

        selftest.run()
        return

    paths.ensure_ffmpeg_on_path()
    _reset_interrupted_projects()
    srv = server.create_server(args.port)
    port = srv.server_address[1]
    url = f"http://127.0.0.1:{port}/?t={srv.token}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"MR Studio running at {url}", flush=True)

    if args.no_open:
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
        finally:
            srv.jobs.cancel()
        return

    if not args.browser and _run_window(url):
        srv.jobs.cancel()
        srv.shutdown()
        return

    webbrowser.open(url)
    try:
        _watch_browser(srv)
    except KeyboardInterrupt:
        pass
    srv.jobs.cancel()


def _run_window(url):
    """Native app window via pywebview. Returns False if it is not available here."""
    try:
        import webview
    except Exception:
        return False
    try:
        webview.create_window("MR Studio", url, width=1280, height=860, min_size=(960, 640))
        webview.start()
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"App window unavailable ({exc}); opening in browser instead.", flush=True)
        return False


if __name__ == "__main__":
    main()
