# PyInstaller build recipe:  pyinstaller packaging/mr_studio.spec
import os
import sys

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
datas = [(os.path.join(ROOT, "mr_studio", "web"), "mr_studio/web")]
binaries = []
hiddenimports = []

for pkg in ("audio_separator", "imageio_ffmpeg", "soxr", "soundfile", "librosa", "onnxruntime",
            "rotary_embedding_torch", "beartype", "ml_collections", "julius", "diffq", "einops", "resampy",
            "samplerate", "onnx2torch", "torchvision"):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as exc:  # optional on some platforms
        print(f"skip {pkg}: {exc}")

if sys.platform in ("win32", "darwin"):
    try:
        d, b, h = collect_all("webview")
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as exc:
        print(f"skip webview: {exc}")

hiddenimports += collect_submodules("mr_studio")

a = Analysis(
    [os.path.join(ROOT, "run.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "IPython", "jupyter", "pytest", "torchaudio", "tensorboard"],
    noarchive=False,
)
pyz = PYZ(a.pure)

icon = None
if sys.platform == "win32" and os.path.exists(os.path.join(SPECPATH, "icon.ico")):
    icon = os.path.join(SPECPATH, "icon.ico")
if sys.platform == "darwin" and os.path.exists(os.path.join(SPECPATH, "icon.icns")):
    icon = os.path.join(SPECPATH, "icon.icns")

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MR Studio",
    console=False,
    icon=icon,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="MR Studio", upx=False)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="MR Studio.app",
        icon=icon,
        bundle_identifier="app.mrstudio",
        info_plist={
            "CFBundleDisplayName": "MR Studio",
            "CFBundleShortVersionString": "1.0.0",
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "12.0",
        },
    )
