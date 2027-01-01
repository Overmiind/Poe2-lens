"""Builds a folder with PoE2Overlay.exe (PyInstaller, --onedir mode).

    python -m tools.build_exe          ->  dist/PoE2Overlay/PoE2Overlay.exe

--onedir is a deliberate choice: --onefile unpacks ~150 MB to a temporary folder on every start (3–6 s), while --onedir
starts in ~1 s.
"""
from __future__ import annotations

import PyInstaller.__main__

import config

if __name__ == "__main__":
    PyInstaller.__main__.run([
        str(config.BASE_DIR / "main.py"),
        "--name", "PoE2Overlay",
        "--noconfirm",
        "--windowed",                         # no console
        "--onedir",
        "--add-data", f"{config.ASSETS_DIR};assets",
        "--collect-all", "rapidocr_onnxruntime",
        "--collect-submodules", "winrt",
        "--collect-binaries", "dxcam",
        "--exclude-module", "tkinter",
        "--exclude-module", "matplotlib",
        "--optimize", "2",
    ])
