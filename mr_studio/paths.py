"""Where MR Studio keeps its files, and how it finds ffmpeg."""
import os
import shutil
import sys

APP_NAME = "MR Studio"


def _ensure(path):
    os.makedirs(path, exist_ok=True)
    return path


def data_dir():
    """Per-user folder for models and projects (not the install folder, which may be read-only)."""
    override = os.environ.get("MR_STUDIO_HOME")
    if override:
        return _ensure(override)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
        return _ensure(os.path.join(base, APP_NAME))
    if sys.platform == "darwin":
        return _ensure(os.path.expanduser("~/Library/Application Support/" + APP_NAME))
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return _ensure(os.path.join(base, "mr-studio"))


def models_dir():
    return _ensure(os.path.join(data_dir(), "models"))


def projects_dir():
    return _ensure(os.path.join(data_dir(), "projects"))


def export_root():
    """Finished files go to the user's Music folder, where people will look for them."""
    override = os.environ.get("MR_STUDIO_EXPORT")
    if override:
        return _ensure(override)
    music = os.path.join(os.path.expanduser("~"), "Music")
    if not os.path.isdir(music):
        music = os.path.expanduser("~")
    return _ensure(os.path.join(music, APP_NAME))


def resource_path(*parts):
    """A file shipped with the app (works both from source and inside a PyInstaller bundle)."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    if hasattr(sys, "_MEIPASS"):
        base = os.path.join(base, "mr_studio")
    return os.path.join(base, *parts)


def ffmpeg_exe():
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def ensure_ffmpeg_on_path():
    """The separation library calls plain `ffmpeg`, so make sure that name resolves.

    The bundled binary from imageio-ffmpeg has a versioned file name, so we expose it
    under the name `ffmpeg` in a private folder and put that folder first on PATH.
    """
    if shutil.which("ffmpeg"):
        return shutil.which("ffmpeg")
    exe = ffmpeg_exe()
    if not exe:
        return None
    bin_dir = _ensure(os.path.join(data_dir(), "bin"))
    name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    target = os.path.join(bin_dir, name)
    if not os.path.exists(target) or os.path.getsize(target) != os.path.getsize(exe):
        try:
            if os.path.lexists(target):
                os.remove(target)
            if sys.platform == "win32":
                shutil.copy2(exe, target)
            else:
                os.symlink(exe, target)
        except OSError:
            shutil.copy2(exe, target)
            os.chmod(target, 0o755)
    os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")
    return target
