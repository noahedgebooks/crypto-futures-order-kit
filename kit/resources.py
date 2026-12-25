"""Paths for shipped, read-only resources in a checkout or PyInstaller bundle."""
import sys
from pathlib import Path


def resource_path(relative):
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    return root / relative
