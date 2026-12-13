"""Images -> PDF: one page per image with crop / rotate / orientation."""
from printshop.config import (
    A4_H, A4_W, ACCENT, BORDER, CARD_BG, DANGER, FONT, GHOST, GHOST_H, Image,
    ImageReader, ImageTk, MUTED, OUT_DPI, RESAMPLE, RL_MM, TEXT, io, np, rl_canvas,
    tk,
)
from printshop.editors import RectCropEditor
from printshop.utils import flat_button


# ------------------------------------------------------- Images -> PDF helpers
class PageItem:
    """One image = one PDF page."""

    TRIM = True                       # "Trim white border" option (set by the app)

    def __init__(self, img, name):
        self.orig = img
        self.cur = img
        self.name = name
        self._thumb = None
        self._thumb_for = None
        self._eff = None

    def effective(self):
        """The picture exactly as it will be printed (white border trimmed when that option is on)."""
        key = (id(self.cur), PageItem.TRIM)
        if self._eff is None or self._eff[0] != key:
            self._eff = (key, trim_white_edges(self.cur) if PageItem.TRIM else self.cur, self.cur)
        return self._eff[1]

    @property
    def landscape(self):
        e = self.effective()
        return e.width >= e.height

    @property
    def modified(self):
        return self.cur is not self.orig

    def rotate(self, deg):
        """deg = 90 turns clockwise, -90 counter-clockwise."""
        t = getattr(Image, "Transpose", Image)
        self.cur = self.cur.transpose(t.ROTATE_270 if deg % 360 == 90 else t.ROTATE_90)

    def thumb(self, size=(132, 92)):
        if self._thumb_for is not self.cur:
            th = self.cur.copy()
            th.thumbnail(size, RESAMPLE)
            self._thumb, self._thumb_for = th, self.cur
        return self._thumb


def trim_white_edges(img):
    """Cut off the plain (white / light grey) border that many pictures carry around the artwork."""
    def once(im):
        f = min(1.0, 700.0 / max(im.size))
        sm = im.convert("RGB")
        if f < 1.0:
            sm = sm.resize((max(1, int(im.width * f)), max(1, int(im.height * f))), RESAMPLE)
        a = np.asarray(sm).astype(np.int16)
        h, w = a.shape[:2]
        edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
        bg = np.median(edge, axis=0)
        non = np.abs(a - bg).max(axis=2) > 18
        cols = np.where(non.mean(axis=0) > 0.004)[0]
        rows = np.where(non.mean(axis=1) > 0.004)[0]
        if len(cols) < 2 or len(rows) < 2:
            return im
        x0, x1, y0, y1 = cols[0], cols[-1] + 1, rows[0], rows[-1] + 1
        if (x1 - x0) * (y1 - y0) < 0.3 * w * h:
            return im
        return im.crop((int(x0 / f), int(y0 / f), min(im.width, int(x1 / f) + 1), min(im.height, int(y1 / f) + 1)))
    try:
        out = img
        for _ in range(3):                      # border may be made of two bands (white frame on grey)
            nxt = once(out)
            if nxt.size == out.size:
                break
            out = nxt
        return out
    except Exception:
        return img


def page_images(items, trim):
    PageItem.TRIM = bool(trim)
    return [i.effective() for i in items]


def page_size_mm(img):
    """(width, height) of the A4 page that matches the image orientation."""
    return (A4_H, A4_W) if img.width >= img.height else (A4_W, A4_H)


def fit_rect(img, pw, ph, margin):
    """x, y_from_top, w, h (mm) of the image fitted and centred on the page."""
    aw, ah = pw - 2 * margin, ph - 2 * margin
    f = min(aw / img.width, ah / img.height)
    w, h = img.width * f, img.height * f
    return (pw - w) / 2.0, (ph - h) / 2.0, w, h


def render_page_preview(img, margin_mm, dpi=80):
    pw, ph = page_size_mm(img)
    px = lambda mm: int(round(mm / 25.4 * dpi))
    page = Image.new("RGB", (px(pw), px(ph)), "white")
    x, y, w, h = fit_rect(img, pw, ph, margin_mm)
    page.paste(img.resize((max(1, px(w)), max(1, px(h))), RESAMPLE), (px(x), px(y)))
    return page


def write_pages_pdf(path, images, margin_mm, quality=92):
    """One A4 page per image; page orientation follows the image."""
    c = rl_canvas.Canvas(path)
    c.setTitle("Images")
    for img in images:
        pw, ph = page_size_mm(img)
        c.setPageSize((pw * RL_MM, ph * RL_MM))
        x, y, w, h = fit_rect(img, pw, ph, margin_mm)
        tw, th = max(1, round(w / 25.4 * OUT_DPI)), max(1, round(h / 25.4 * OUT_DPI))
        im = img.resize((tw, th), RESAMPLE) if (img.width > tw or img.height > th) else img
        buf = io.BytesIO()
        im.convert("L" if im.mode == "L" else "RGB").save(buf, "JPEG", quality=quality)
        buf.seek(0)
        c.drawImage(ImageReader(buf), x * RL_MM, (ph - y - h) * RL_MM, w * RL_MM, h * RL_MM)
        c.showPage()
    c.save()


class ImagesToPdfMixin:
    """Methods of the main window that belong to this feature."""


    def rotate_page(self, it, deg):          # Images -> PDF mode
        it.rotate(deg)
        self.update_all()

    def on_trim_changed(self):
        PageItem.TRIM = bool(self.trim_var.get())
        self.update_all()

    def orient_page(self, it, want):
        if (want == "portrait" and it.landscape) or (want == "landscape" and not it.landscape):
            it.rotate(90)
        self.update_all()

    def crop_page(self, it):
        RectCropEditor(self, it)

    def reset_page(self, it):
        it.cur = it.orig
        self.update_all()

    def fill_pdf_list(self):
        if not self.pitems:
            self.empty_hint("No images yet.\nPaste or add images — each becomes one PDF page.")
            return
        small = lambda parent, text, cmd, hov=GHOST_H: flat_button(
            parent, text, cmd, GHOST, hov, size=9, padx=7, pady=2)
        for n, it in enumerate(self.pitems):
            on = n == self.sel
            row = tk.Frame(self.linner, bg=CARD_BG, highlightthickness=2 if on else 1,
                           highlightbackground=ACCENT if on else BORDER)
            row.pack(fill="x", padx=6, pady=4)
            ph = ImageTk.PhotoImage(it.thumb())
            self.thumbs.append(ph)
            th = tk.Label(row, image=ph, bg=CARD_BG, cursor="hand2")
            th.grid(row=0, column=0, rowspan=4, padx=10, pady=10)
            orient = "Landscape" if it.landscape else "Portrait"
            t1 = tk.Label(row, text=f"Page {n + 1}  •  {orient}", bg=CARD_BG, fg=TEXT,
                          font=(FONT, 11, "bold"))
            t1.grid(row=0, column=1, sticky="sw", pady=(10, 0))
            t2 = tk.Label(row, text=f"{it.cur.width} × {it.cur.height} px" + ("  •  edited" if it.modified else ""),
                          bg=CARD_BG, fg=MUTED, font=(FONT, 9))
            t2.grid(row=1, column=1, sticky="nw")
            self.make_draggable(row, (row, th, t1, t2), n)

            bar1 = tk.Frame(row, bg=CARD_BG)
            bar1.grid(row=2, column=1, sticky="nw", pady=(4, 0))
            for text, cmd in (("⟲", lambda i=it: self.rotate_page(i, -90)),
                              ("⟳", lambda i=it: self.rotate_page(i, 90)),
                              ("▯ Portrait", lambda i=it: self.orient_page(i, "portrait")),
                              ("▭ Landscape", lambda i=it: self.orient_page(i, "landscape"))):
                small(bar1, text, cmd).pack(side="left", padx=(0, 4))
            bar2 = tk.Frame(row, bg=CARD_BG)
            bar2.grid(row=3, column=1, sticky="nw", pady=(4, 8))
            small(bar2, "✂ Crop", lambda i=it: self.crop_page(i), ACCENT).pack(side="left", padx=(0, 4))
            small(bar2, "↺ Reset", lambda i=it: self.reset_page(i)).pack(side="left", padx=(0, 4))
            small(bar2, "✕", lambda i=it: self.remove(i), DANGER).pack(side="left")
