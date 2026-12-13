"""Shared imports, optional-library detection and constants (colours, sizes, layouts)."""
import io
import threading
import itertools
import os
import sys
import tempfile
import datetime
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

try:
    import numpy as np
    import cv2
    from PIL import Image, ImageTk, ImageGrab, ImageOps, ImageDraw
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.lib.utils import ImageReader
    from reportlab.lib.units import mm as RL_MM
except ImportError as exc:  # pragma: no cover
    _r = tk.Tk()
    _r.withdraw()
    messagebox.showerror(
        "Missing package",
        f"{exc}\n\nInstall the requirements with:\n"
        "pip install pillow opencv-python numpy reportlab",
    )
    sys.exit(1)

try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    BaseTk = TkinterDnD.Tk
    HAS_DND = True
except Exception:
    BaseTk = tk.Tk
    HAS_DND = False
    DND_FILES = None

RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS

# ----------------------------------------------------------------- constants
A4_W, A4_H = 210.0, 297.0          # mm
CARD_W, CARD_H = 85.6, 54.0        # mm (ID-1 card size)
OUT_DPI = 300
MAX_SRC = 3200                     # px, downscale huge phone photos

BG = "#0f172a"
PANEL = "#1e293b"
CARD_BG = "#273449"
BORDER = "#334155"
TEXT = "#e2e8f0"
MUTED = "#94a3b8"
ACCENT = "#6366f1"
ACCENT_H = "#818cf8"
OK = "#22c55e"
WARN = "#f59e0b"
DANGER = "#ef4444"
DANGER_H = "#f87171"
GHOST = "#334155"
GHOST_H = "#475569"

FONT = "Segoe UI"
LAYOUTS = {"Stacked (one below the other)": 1, "Side by side": 2}
IMG_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".gif")
MARGINS = {"No margin (full page)": 0.0, "Tiny margin (3 mm)": 3.0, "Small margin (8 mm)": 8.0,
           "Normal margin (15 mm)": 15.0}
SIZES = {"Actual size (100%)": 1.0, "115%": 1.15, "125%": 1.25, "150%": 1.5, "175%": 1.75}
import hashlib
import logging
import ssl
import ctypes
