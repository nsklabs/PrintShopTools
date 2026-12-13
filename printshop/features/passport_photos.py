"""Passport Photos: auto-fit photos to 3.5 x 4.5 cm and tile 4-20 copies on an A4 sheet."""
from printshop.config import (
    A4_H, A4_W, ACCENT, BORDER, CARD_BG, DANGER, FONT, GHOST, GHOST_H, Image, ImageDraw,
    ImageReader, ImageTk, PANEL, RESAMPLE, RL_MM, TEXT, MUTED, messagebox, rl_canvas, tk, ttk,
)
from printshop.editors import RectCropEditor
from printshop.features.images_to_pdf import PageItem
from printshop.utils import flat_button, normalize

PHOTO_W, PHOTO_H = 35.0, 45.0            # mm  (3.5 cm x 4.5 cm)
COPIES = ["4", "8", "12", "16", "20"]    # multiples of 4, maximum 20
COLS = 4
PX_W, PX_H = 413, 531                    # 3.5 x 4.5 cm at 300 dpi
PP_MARGINS = {"1 cm  (default)": 10.0, "0.5 cm": 5.0, "1.5 cm": 15.0, "2 cm": 20.0}


def fit_passport(img):
    """Fill the 3.5 x 4.5 cm frame (centre crop, keeps a little more headroom) at print resolution."""
    im = img.convert("RGB")
    w, h = im.size
    target = PHOTO_W / PHOTO_H
    if w / h > target:                           # too wide: trim the sides equally
        nw = int(round(h * target))
        x0 = (w - nw) // 2
        im = im.crop((x0, 0, x0 + nw, h))
    else:                                        # too tall: trim mostly from the bottom
        nh = int(round(w / target))
        y0 = int((h - nh) * 0.25)
        im = im.crop((0, y0, w, y0 + nh))
    return im.resize((PX_W, PX_H), RESAMPLE)


def passport_layout(tiles, copies, margin):
    """Pages of (img, x, y, w, h) in mm.  Photos run from the left margin to the right margin
    with equal gaps between them; copies fill row by row."""
    uw, uh = A4_W - 2 * margin, A4_H - 2 * margin
    cols = COLS
    gap_x = (uw - cols * PHOTO_W) / (cols - 1)                 # equal space between the photos
    rows_per = max(1, int((uh + 3.0) // (PHOTO_H + 3.0)))      # rows that fit with at least 3 mm gap
    gap_y = min(gap_x, (uh - rows_per * PHOTO_H) / (rows_per - 1)) if rows_per > 1 else 0.0
    rows = []                                    # each row: list of images
    for t in tiles:
        left = copies
        while left > 0:
            n = min(cols, left)
            rows.append([t] * n)
            left -= n
    if not rows:
        return [[]]
    pages = []
    for s in range(0, len(rows), rows_per):
        page = []
        for r, row in enumerate(rows[s:s + rows_per]):
            y = margin + r * (PHOTO_H + gap_y)
            for c, img in enumerate(row):
                page.append((img, margin + c * (PHOTO_W + gap_x), y, PHOTO_W, PHOTO_H))
        pages.append(page)
    return pages


BORDER_PT = 0.75                                  # black photo border, 3/4 pt


def passport_preview_page(placements, dpi=90, border=True):
    px = lambda mm: int(round(mm / 25.4 * dpi))
    page = Image.new("RGB", (px(A4_W), px(A4_H)), "white")
    d = ImageDraw.Draw(page)
    for img, x, y, w, h in placements:
        tile = img.resize((max(1, px(w)), max(1, px(h))), RESAMPLE)
        page.paste(tile, (px(x), px(y)))
        if border:
            d.rectangle([px(x), px(y), px(x) + tile.width - 1, px(y) + tile.height - 1],
                        outline=(0, 0, 0), width=max(1, round(BORDER_PT / 72 * dpi)))
    return page


def write_passport_pdf(path, pages, border=True):
    c = rl_canvas.Canvas(path, pagesize=(A4_W * RL_MM, A4_H * RL_MM))
    c.setTitle("Passport Photos")
    for pg in pages:
        for img, x, y, w, h in pg:
            ry = (A4_H - y - h) * RL_MM
            c.drawImage(ImageReader(img), x * RL_MM, ry, w * RL_MM, h * RL_MM)
            if border:
                c.setStrokeColorRGB(0, 0, 0)
                c.setLineWidth(BORDER_PT)
                c.setDash([])
                c.rect(x * RL_MM, ry, w * RL_MM, h * RL_MM, stroke=1, fill=0)
        c.showPage()
    c.save()


class PassportMixin:
    """Methods of the main window that belong to this feature."""

    def build_passport_options(self, lab):
        self.pp_opts = tk.Frame(self.opts_holder, bg=PANEL)
        lab(self.pp_opts, "COPIES OF EACH PHOTO").grid(row=0, column=0, sticky="w")
        lab(self.pp_opts, "SHEET BORDER").grid(row=0, column=1, sticky="w", padx=(12, 0))
        cb1 = ttk.Combobox(self.pp_opts, textvariable=self.pp_copies_var, values=COPIES,
                           state="readonly", width=10, font=(FONT, 10))
        cb2 = ttk.Combobox(self.pp_opts, textvariable=self.pp_margin_var, values=list(PP_MARGINS),
                           state="readonly", width=16, font=(FONT, 10))
        cb1.grid(row=1, column=0, sticky="w")
        cb2.grid(row=1, column=1, sticky="w", padx=(12, 0))
        for cb in (cb1, cb2):
            cb.bind("<<ComboboxSelected>>", lambda e: self.update_all())
        tk.Checkbutton(self.pp_opts, text="Black border (3/4 pt)", variable=self.pp_cut_var,
                       command=self.refresh_preview, bg=PANEL, fg=TEXT, selectcolor=CARD_BG,
                       activebackground=PANEL, activeforeground=TEXT, font=(FONT, 10),
                       bd=0, highlightthickness=0).grid(row=1, column=2, padx=(14, 0))
        tk.Label(self.pp_opts, text="Every photo is fitted to 3.5 × 4.5 cm on an A4 sheet.  Copies come in "
                                    "multiples of 4, maximum 20.  Use ✂ Crop to choose the part of the picture.",
                 bg=PANEL, fg=MUTED, font=(FONT, 9), justify="left", wraplength=620).grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))

    # ------------------------------------------------------------ adding
    def passport_ingest(self, pairs, failed=0):
        for img, name in pairs:
            self.ppitems.append(PageItem(normalize(img), name))
        self.page_index = 0
        self.update_all()
        if pairs:
            self.set_status(f"Added {len(pairs)} photo(s) — fitted to 3.5 × 4.5 cm automatically ✓")
        else:
            self.set_status("No image found to add.")
        if failed:
            messagebox.showwarning("Some files failed", f"{failed} file(s) could not be opened.")

    # ------------------------------------------------------------ output
    def passport_tile(self, it):
        key = id(it.cur)
        if getattr(it, "_pp", None) is None or it._pp[0] != key:
            it._pp = (key, fit_passport(it.cur))
        return it._pp[1]

    def passport_copies(self):
        try:
            return max(4, min(20, int(self.pp_copies_var.get())))
        except ValueError:
            return 4

    def passport_pages(self):
        return passport_layout([self.passport_tile(i) for i in self.ppitems],
                               self.passport_copies(), PP_MARGINS[self.pp_margin_var.get()])

    # ------------------------------------------------------------ list
    def rotate_passport(self, it, deg):
        it.rotate(deg)
        self.update_all()

    def crop_passport(self, it):
        RectCropEditor(self, it)

    def reset_passport(self, it):
        it.cur = it.orig
        self.update_all()

    def fill_passport_list(self):
        if not self.ppitems:
            self.empty_hint("No photos yet.\nPaste or add a passport photo — it is fitted to 3.5 × 4.5 cm.")
            return
        small = lambda parent, text, cmd, hov=GHOST_H: flat_button(
            parent, text, cmd, GHOST, hov, size=9, padx=7, pady=2)
        n_copies = self.passport_copies()
        for n, it in enumerate(self.ppitems):
            row = tk.Frame(self.linner, bg=CARD_BG, highlightthickness=1, highlightbackground=BORDER)
            row.pack(fill="x", padx=6, pady=4)
            th = self.passport_tile(it).copy()
            th.thumbnail((84, 108), RESAMPLE)
            ph = ImageTk.PhotoImage(th)
            self.thumbs.append(ph)
            l_img = tk.Label(row, image=ph, bg=CARD_BG, cursor="hand2")
            l_img.grid(row=0, column=0, rowspan=3, padx=10, pady=10)
            t1 = tk.Label(row, text=f"Photo {n + 1}", bg=CARD_BG, fg=TEXT, font=(FONT, 11, "bold"))
            t1.grid(row=0, column=1, sticky="sw", pady=(10, 0))
            t2 = tk.Label(row, text=f"{n_copies} copies  •  3.5 × 4.5 cm" + ("  •  cropped" if it.modified else ""),
                          bg=CARD_BG, fg=MUTED, font=(FONT, 9))
            t2.grid(row=1, column=1, sticky="nw")
            self.make_draggable(row, (row, l_img, t1, t2), n)
            bar = tk.Frame(row, bg=CARD_BG)
            bar.grid(row=2, column=1, sticky="nw", pady=(0, 8))
            for text, cmd, hov in (("⟲", lambda i=it: self.rotate_passport(i, -90), GHOST_H),
                                   ("⟳", lambda i=it: self.rotate_passport(i, 90), GHOST_H),
                                   ("✂ Crop", lambda i=it: self.crop_passport(i), ACCENT),
                                   ("↺", lambda i=it: self.reset_passport(i), GHOST_H),
                                   ("▲", lambda i=it: self.move(i, -1), GHOST_H),
                                   ("▼", lambda i=it: self.move(i, 1), GHOST_H),
                                   ("✕", lambda i=it: self.remove(i), DANGER)):
                small(bar, text, cmd, hov).pack(side="left", padx=(0, 4))