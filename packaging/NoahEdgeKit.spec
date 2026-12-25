# Build from a separate Windows build environment; see build_windows.ps1.
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH).resolve().parent
datas = [(str(root / "kit/app/static"), "kit/app/static"),
         (str(root / "kit/access"), "kit/access")]
datas += [(str(p), "kit/live") for p in sorted((root / "kit/live").iterdir())
          if p.suffix in (".json", ".txt")]
for package in ("webview", "pythonnet", "clr_loader"):
    datas += collect_data_files(package)

a = Analysis(
    [str(root / "kit/app/__main__.py")], pathex=[str(root)],
    binaries=[], datas=datas,
    hiddenimports=["webview.platforms.winforms", "webview.platforms.edgechromium", "clr"],
    hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=["numpy", "pandas", "matplotlib", "tkinter"],
    noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="NoahEdgeKit",
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=False, disable_windowed_traceback=True,
    icon=str(root / "packaging/icon/NoahEdgeKit.ico"))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="NoahEdgeKit")
