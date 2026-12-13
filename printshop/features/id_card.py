"""ID Card Printer: card detection, straightening, A4 layout and PDF output."""
from printshop.config import (
    A4_H, A4_W, ACCENT, BORDER, CARD_BG, CARD_H, CARD_W, DANGER, FONT, GHOST,
    GHOST_H, Image, ImageDraw, ImageReader, ImageTk, LAYOUTS, OK, OUT_DPI, RESAMPLE,
    RL_MM, SIZES, TEXT, WARN, messagebox, rl_canvas, tk,
)
from printshop.editors import CropEditor
from printshop.features.card_detection import detect_card_quad, warp_card
from printshop.features.pdf_cleanup import enhance_page
from printshop.utils import flat_button, normalize


class CardItem:
    def __init__(self, source, name):
        self.source = source
        self.name = name
        self.quad = None
        self.rotation = 0          # clockwise degrees
        self.status = "none"       # auto | manual | none
        self.cropped = source

    def recompute(self):
        base = warp_card(self.source, self.quad) if self.quad is not None else self.source.copy()
        if self.rotation % 360:
            base = base.rotate(-self.rotation, expand=True)
        self.cropped = base


# ------------------------------------------------------------------- layout
def compute_layout(imgs, cols, scale, margin=12.0, gap=6.0):
    """Return pages; each page is a list of (img, x_mm, y_mm, w_mm, h_mm)."""
    if not imgs:
        return [[]]
    sizes = []
    for im in imgs:
        w, h = im.size
        bw, bh = (CARD_W, CARD_H) if w >= h else (CARD_H, CARD_W)
        f = min(bw / w, bh / h)
        sizes.append((w * f * scale, h * f * scale))
    uw, uh = A4_W - 2 * margin, A4_H - 2 * margin
    cw = max(s[0] for s in sizes)
    ch = max(s[1] for s in sizes)
    shrink = min(1.0, uw / cw, uh / ch)
    sizes = [(w * shrink, h * shrink) for w, h in sizes]
    cw, ch = cw * shrink, ch * shrink

    cols = max(1, min(cols, int((uw + gap) // (cw + gap))))
    rows = max(1, int((uh + gap) // (ch + gap)))
    per_page = cols * rows

    pages = []
    for start in range(0, len(imgs), per_page):
        chunk = list(range(start, min(start + per_page, len(imgs))))
        used_cols = min(cols, len(chunk))
        grid_w = used_cols * cw + (used_cols - 1) * gap
        x0 = (A4_W - grid_w) / 2.0
        page = []
        for n, idx in enumerate(chunk):
            r, c = divmod(n, cols)
            w, h = sizes[idx]
            x = x0 + c * (cw + gap) + (cw - w) / 2
            y = margin + r * (ch + gap) + (ch - h) / 2
            page.append((imgs[idx], x, y, w, h))
        pages.append(page)
    return pages


def render_preview_page(placements, dpi=90, border=True):
    px = lambda mm: int(round(mm / 25.4 * dpi))
    page = Image.new("RGB", (px(A4_W), px(A4_H)), "white")
    d = ImageDraw.Draw(page)
    for img, x, y, w, h in placements:
        tile = img.resize((max(1, px(w)), max(1, px(h))), RESAMPLE)
        page.paste(tile, (px(x), px(y)))
        if border:
            d.rectangle([px(x), px(y), px(x) + tile.width - 1, px(y) + tile.height - 1],
                        outline=(150, 150, 150))
    return page


def write_pdf(path, pages, border=True):
    c = rl_canvas.Canvas(path, pagesize=(A4_W * RL_MM, A4_H * RL_MM))
    c.setTitle("ID Card Copies")
    for pg in pages:
        for img, x, y, w, h in pg:
            size = (max(1, round(w / 25.4 * OUT_DPI)), max(1, round(h / 25.4 * OUT_DPI)))
            tile = img.resize(size, RESAMPLE)
            ry = (A4_H - y - h) * RL_MM
            c.drawImage(ImageReader(tile), x * RL_MM, ry, w * RL_MM, h * RL_MM)
            if border:
                c.setStrokeColorRGB(0.55, 0.55, 0.55)
                c.setLineWidth(0.4)
                c.setDash(2, 2)
                c.rect(x * RL_MM, ry, w * RL_MM, h * RL_MM, stroke=1, fill=0)
                c.setDash([])
        c.showPage()
    c.save()


ID_CLEAN = {"Off  (as photographed)": "orig", "Clean colour  (recommended)": "colour",
            "Black & white copy": "bw", "Grayscale": "gray"}


class IdCardMixin:
    """Methods of the main window that belong to this feature."""


    def add_image(self, img, name):
        """ID-card mode: add + auto-detect."""
        self.config(cursor="watch")
        self.set_status("Detecting card edges…")
        try:
            it = CardItem(normalize(img), name)
            try:
                q = detect_card_quad(it.source)
            except Exception:
                q = None
            if q is not None:
                it.quad, it.status = q, "auto"
            it.recompute()
            self.items.append(it)
        finally:
            self.config(cursor="")
        return it

    def review(self, new_items):
        if not self.review_var.get():
            return
        for it in new_items:
            if it in self.items:
                ed = CropEditor(self, it)
                self.wait_window(ed)

    def report(self, added, failed, missed):
        if added == 0 and failed == 0:
            self.set_status("No image found to add.")
        elif missed:
            self.set_status(f"Added {added}. {missed} card(s) not detected — click ✂ to set the corners.")
        else:
            self.set_status(f"Added {added} card(s) and cropped automatically ✓")
        if failed:
            messagebox.showwarning("Some files failed", f"{failed} file(s) could not be opened.")

    # ------------------------------------------------------ item operations
    def rotate(self, it, deg):               # ID-card mode
        it.rotation = (it.rotation + deg) % 360
        it.recompute()
        self.update_all()

    def edit_crop(self, it):                 # ID-card mode (4-corner)
        CropEditor(self, it)

    def fill_id_list(self):
        if not self.items:
            self.empty_hint("No cards yet.\nPaste or add the front and back of an ID.")
            return
        for n, it in enumerate(self.items, 1):
            row = tk.Frame(self.linner, bg=CARD_BG, highlightthickness=1, highlightbackground=BORDER)
            row.pack(fill="x", padx=6, pady=4)
            th = it.cropped.copy()
            th.thumbnail((132, 90), RESAMPLE)
            ph = ImageTk.PhotoImage(th)
            self.thumbs.append(ph)
            l_img = tk.Label(row, image=ph, bg=CARD_BG)
            l_img.grid(row=0, column=0, rowspan=3, padx=10, pady=10)
            l_ttl = tk.Label(row, text=f"Card {n}", bg=CARD_BG, fg=TEXT, font=(FONT, 11, "bold"))
            l_ttl.grid(row=0, column=1, sticky="sw", pady=(10, 0))
            txt, col = {"auto": ("Auto-cropped ✓", OK),
                        "manual": ("Crop adjusted ✓", OK),
                        "none": ("Card not found — use ✂", WARN)}[it.status]
            l_st = tk.Label(row, text=txt, bg=CARD_BG, fg=col, font=(FONT, 9))
            l_st.grid(row=1, column=1, sticky="nw")
            self.make_draggable(row, (row, l_img, l_ttl, l_st), n - 1)
            bar = tk.Frame(row, bg=CARD_BG)
            bar.grid(row=2, column=1, sticky="nw", pady=(0, 8))
            for label, cmd, hov in (
                ("⟲", lambda i=it: self.rotate(i, -90), GHOST_H),
                ("⟳", lambda i=it: self.rotate(i, 90), GHOST_H),
                ("✂", lambda i=it: self.edit_crop(i), ACCENT),
                ("▲", lambda i=it: self.move(i, -1), GHOST_H),
                ("▼", lambda i=it: self.move(i, 1), GHOST_H),
                ("✕", lambda i=it: self.remove(i), DANGER),
            ):
                flat_button(bar, label, cmd, GHOST, hov, size=10, padx=7, pady=2).pack(side="left", padx=(0, 4))

    def id_card_image(self, it):
        mode = ID_CLEAN[self.id_clean_var.get()]
        if mode == "orig":
            return it.cropped
        key = (id(it.cropped), mode)
        if getattr(it, "_cc", None) is None or it._cc[0] != key:
            it._cc = (key, enhance_page(it.cropped, mode, crop=False, max_side=2200, soft=True))
        return it._cc[1]

    def id_pages(self):
        return compute_layout([self.id_card_image(i) for i in self.items],
                              LAYOUTS[self.layout_var.get()], SIZES[self.size_var.get()])
