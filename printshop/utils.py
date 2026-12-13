"""Small shared helpers: geometry, widgets, cursors, windows and the password dialog."""
from printshop.config import (
    ACCENT, ACCENT_H, BG, CARD_BG, DANGER, FONT, GHOST, GHOST_H, Image, ImageOps,
    MAX_SRC, MUTED, RESAMPLE, TEXT, np, os, subprocess, sys, tk,
)


# ------------------------------------------------------------ image helpers
def normalize(img):
    """EXIF-rotate, flatten transparency, convert to RGB, cap the size."""
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, "white")
        bg.paste(rgba, mask=rgba.split()[3])
        img = bg
    else:
        img = img.convert("RGB")
    if max(img.size) > MAX_SRC:
        img.thumbnail((MAX_SRC, MAX_SRC), RESAMPLE)
    return img


def order_points(pts):
    pts = np.array(pts, dtype="float32")
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array(
        [pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]],
        dtype="float32",
    )  # tl, tr, br, bl


def default_quad(w, h, inset=0.04):
    x, y = w * inset, h * inset
    return np.array([[x, y], [w - x, y], [w - x, h - y], [x, h - y]], dtype="float32")


def open_file(path):
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# ---------------------------------------------------------------- UI helpers
def flat_button(parent, text, command, bg=ACCENT, hover=ACCENT_H, fg="white",
                size=10, bold=True, padx=14, pady=8):
    b = tk.Button(parent, text=text, command=command, bg=bg, fg=fg,
                  activebackground=hover, activeforeground=fg, relief="flat", bd=0,
                  cursor="hand2", padx=padx, pady=pady,
                  font=(FONT, size, "bold" if bold else "normal"))
    b.bind("<Enter>", lambda e: b.config(bg=hover))
    b.bind("<Leave>", lambda e: b.config(bg=bg))
    return b


# --------------------------------------------------------- editor helpers
def editor_limits(win):
    """Biggest image area (w, h) that still leaves room for the title and buttons."""
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    return max(400, int(sw * 0.86)), max(300, min(int(sh * 0.78), sh - 250))


def center_window(win):
    """Put a window in the middle of the screen."""
    win.update_idletasks()
    w, h = win.winfo_reqwidth(), win.winfo_reqheight()
    x = max(0, (win.winfo_screenwidth() - w) // 2)
    y = max(0, (win.winfo_screenheight() - h) // 2 - 20)
    win.geometry(f"+{x}+{y}")


def _cursor_names():
    if sys.platform.startswith("win"):
        return {"nwse": "size_nw_se", "nesw": "size_ne_sw", "ns": "size_ns", "we": "size_we",
                "move": "fleur", "none": "arrow"}
    return {"nwse": "bottom_right_corner", "nesw": "bottom_left_corner", "ns": "sb_v_double_arrow",
            "we": "sb_h_double_arrow", "move": "fleur", "none": "arrow"}


CURSORS = _cursor_names()


def set_cursor(widget, kind):
    try:
        widget.config(cursor=CURSORS.get(kind, "arrow"))
    except tk.TclError:
        try:
            widget.config(cursor="fleur" if kind == "move" else "arrow")
        except tk.TclError:
            pass


def make_stage(win, width_min=860):
    """A dark holder that keeps the window wide and the canvas centred in it."""
    holder = tk.Frame(win, bg="black")
    holder.pack(padx=18)
    holder.pack_propagate(False)
    cv = tk.Canvas(holder, bg="black", highlightthickness=0, cursor="arrow")
    cv.place(relx=0.5, rely=0.5, anchor="center")
    return holder, cv


class PasswordDialog(tk.Toplevel):
    """Asks for a PDF's password. The password is only kept in memory while the app runs."""

    def __init__(self, app, name, wrong=False):
        super().__init__(app)
        self.result = None
        self.title("Password required")
        self.configure(bg=BG)
        self.transient(app)
        self.resizable(False, False)
        tk.Label(self, text="🔒  This PDF is password-protected", bg=BG, fg=TEXT,
                 font=(FONT, 12, "bold")).pack(padx=22, pady=(18, 2), anchor="w")
        tk.Label(self, text=name, bg=BG, fg=MUTED, font=(FONT, 9), wraplength=440,
                 justify="left").pack(padx=22, anchor="w")
        if wrong:
            tk.Label(self, text="That password was not correct — please try again.", bg=BG, fg=DANGER,
                     font=(FONT, 10, "bold")).pack(padx=22, pady=(8, 0), anchor="w")
        self.var = tk.StringVar()
        self.entry = tk.Entry(self, textvariable=self.var, show="•", width=34, bg=CARD_BG, fg=TEXT,
                              insertbackground=TEXT, relief="flat", font=(FONT, 12))
        self.entry.pack(padx=22, pady=(12, 4), ipady=6, anchor="w")
        self.show = tk.BooleanVar(value=False)
        tk.Checkbutton(self, text="Show password", variable=self.show, command=self.toggle, bg=BG,
                       fg=TEXT, selectcolor=CARD_BG, activebackground=BG, activeforeground=TEXT,
                       font=(FONT, 9), bd=0, highlightthickness=0).pack(padx=18, anchor="w")
        tk.Label(self, text="e-Aadhaar PDFs: first 4 letters of your name in CAPITALS + birth year\n"
                            "(for example  RAJE1980)", bg=BG, fg=MUTED, font=(FONT, 9),
                 justify="left").pack(padx=22, pady=(8, 0), anchor="w")
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=22, pady=16)
        flat_button(bar, "Cancel", self.destroy, GHOST, GHOST_H).pack(side="right", padx=(8, 0))
        flat_button(bar, "Unlock", self.ok).pack(side="right")
        self.bind("<Return>", lambda e: self.ok())
        self.bind("<Escape>", lambda e: self.destroy())
        center_window(self)
        self.wait_visibility()
        self.grab_set()
        self.entry.focus_set()

    def toggle(self):
        self.entry.config(show="" if self.show.get() else "•")

    def ok(self):
        self.result = self.var.get()
        self.destroy()
