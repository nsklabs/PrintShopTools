"""Edit PDF: add / replace text and whiteout on existing PDFs."""
from printshop.config import (
    A4_H, A4_W, ACCENT, BG, CARD_BG, DANGER, FONT, GHOST, GHOST_H, Image, ImageOps,
    ImageReader, ImageTk, MUTED, TEXT, ctypes, datetime, filedialog, io, messagebox,
    np, os, sys, tempfile, tk,
)
from printshop.utils import PasswordDialog, center_window, flat_button, open_file


# ------------------------------------------------------------------ Edit PDF
# Change text in an existing PDF, add new text, white-out parts and place pictures / signatures.
# Every change is drawn on top of the page (the old text is covered), like a typical PDF editor.
import ctypes

STD = {"times": ("Times-Roman", "Times-Bold", "Times-Italic", "Times-BoldItalic"),
       "helv": ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Helvetica-BoldOblique"),
       "courier": ("Courier", "Courier-Bold", "Courier-Oblique", "Courier-BoldOblique")}
_UNI = {}


def _font_dirs():
    d = []
    if sys.platform.startswith("win"):
        d.append(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
    d += ["/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/truetype/liberation", "/Library/Fonts",
          "/System/Library/Fonts/Supplemental"]
    return d


def unicode_font(text, bold=False):
    """A TrueType font that can show non-Latin text (Tamil / Hindi ...) or None."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    indic = any(ord(ch) > 0x0900 and ord(ch) < 0x0E00 for ch in text)
    cands = (["nirmala.ttf" if not bold else "nirmalab.ttf", "Nirmala.ttc"] if indic else []) + \
            (["arialbd.ttf"] if bold else ["arial.ttf"]) + \
            (["DejaVuSans-Bold.ttf"] if bold else ["DejaVuSans.ttf"])
    for fn in cands:
        for d in _font_dirs():
            p = os.path.join(d, fn)
            if os.path.exists(p):
                name = "ED-" + fn
                if name not in _UNI:
                    try:
                        pdfmetrics.registerFont(TTFont(name, p))
                        _UNI[name] = True
                    except Exception:
                        _UNI[name] = False
                if _UNI[name]:
                    return name
    return None


def pick_font(fontname, weight, flags, text):
    """Choose a reportlab font close to the original one."""
    n = (fontname or "").lower()
    fam = "times" if ("times" in n or "serif" in n and "sans" not in n or "roman" in n or "cambria" in n or "georgia" in n) \
        else "courier" if ("courier" in n or "mono" in n or "consol" in n) else "helv"
    bold = "bold" in n or (weight or 400) >= 600
    ital = "italic" in n or "oblique" in n or bool(flags & 0x40)
    try:
        text.encode("latin-1")
        return STD[fam][(1 if bold else 0) + (2 if ital else 0)]
    except UnicodeEncodeError:
        return unicode_font(text, bold) or STD[fam][(1 if bold else 0) + (2 if ital else 0)]


def page_lines(page):
    """Editable text lines of a pdfium page: [{'rect':(l,b,r,t),'text','size','font','weight','flags'}]."""
    import pypdfium2 as pdfium
    raw = pdfium.raw
    tp = page.get_textpage()
    items = []
    for i in range(tp.count_rects()):
        l, b, r, t = tp.get_rect(i)
        if r - l < 0.5 or t - b < 1:
            continue
        items.append([l, b, r, t])
    lines = [list(q) for q in items]
    merged = True
    while merged:                                    # join word pieces that sit on the same text line
        merged = False
        for i in range(len(lines)):
            for j in range(i + 1, len(lines)):
                A, B = lines[i], lines[j]
                ha, hb = A[3] - A[1], B[3] - B[1]
                ov = min(A[3], B[3]) - max(A[1], B[1])
                gap = max(B[0] - A[2], A[0] - B[2])
                if ov > 0.5 * min(ha, hb) and gap < 2.0 * max(ha, hb) and abs(ha - hb) < 0.8 * max(ha, hb):
                    A[0], A[1], A[2], A[3] = min(A[0], B[0]), min(A[1], B[1]), max(A[2], B[2]), max(A[3], B[3])
                    del lines[j]
                    merged = True
                    break
            if merged:
                break
    lines.sort(key=lambda q: (-(q[1] + q[3]) / 2, q[0]))
    out = []
    for l, b, r, t in lines:
        try:
            txt = tp.get_text_bounded(l - 0.5, b + 0.8, r + 0.5, t - 0.8).replace("\r", "").replace("\n", " ").strip()
        except Exception:
            txt = ""
        if not txt:
            continue
        size, fname, weight, flags = (t - b) / 1.15, "", 400, 0
        try:
            idx = raw.FPDFText_GetCharIndexAtPos(tp.raw, l + 1, (b + t) / 2, 3, 3)
            if idx >= 0:
                size = raw.FPDFText_GetFontSize(tp.raw, idx) or size
                buf = ctypes.create_string_buffer(160)
                fl = ctypes.c_int(0)
                raw.FPDFText_GetFontInfo(tp.raw, idx, buf, 160, ctypes.byref(fl))
                fname, flags = buf.value.decode("latin-1", "replace"), fl.value
                weight = raw.FPDFText_GetFontWeight(tp.raw, idx)
        except Exception:
            pass
        out.append({"rect": (l, b, r, t), "text": txt, "size": float(size), "font": fname,
                    "weight": weight, "flags": flags})
    return out


def make_overlay(w, h, ops):
    """One-page PDF (bytes) with the edit operations drawn on it. Coordinates are PDF points."""
    from reportlab.pdfgen import canvas
    from reportlab.lib.utils import ImageReader
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(w, h))
    for op in ops:
        k = op["type"]
        if k in ("white", "edit"):
            l, b, r, t = op["rect"]
            c.setFillColorRGB(*op.get("bg", (1, 1, 1)))
            c.setStrokeColorRGB(*op.get("bg", (1, 1, 1)))
            c.rect(l, b, r - l, t - b, stroke=0, fill=1)
        if k in ("edit", "text"):
            c.setFillColorRGB(*op.get("color", (0, 0, 0)))
            c.setFont(op["font"], op["size"])
            y = op["y"]
            for line in op["text"].split("\n"):
                c.drawString(op["x"], y, line)
                y -= op["size"] * 1.2
        if k == "image":
            l, b, r, t = op["rect"]
            c.drawImage(ImageReader(op["img"]), l, b, r - l, t - b, mask="auto")
    c.save()
    return buf.getvalue()


def apply_ops(data, page_index, ops):
    import pypdf
    from pypdf import Transformation
    reader = pypdf.PdfReader(io.BytesIO(data))
    writer = pypdf.PdfWriter(clone_from=reader)
    page = writer.pages[page_index]
    mb = page.mediabox
    w, h = float(mb.width), float(mb.height)
    ov = pypdf.PdfReader(io.BytesIO(make_overlay(w, h, ops))).pages[0]
    page.merge_transformed_page(ov, Transformation().translate(float(mb.left), float(mb.bottom)))
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def sample_colors(img, rect, scale, page_h):
    """Background colour around a rectangle and the ink colour inside it (0..1 RGB tuples)."""
    try:
        a = np.asarray(img.convert("RGB")).astype(int)
        l, b, r, t = rect
        x0, x1 = int(l * scale), int(r * scale)
        y0, y1 = int((page_h - t) * scale), int((page_h - b) * scale)
        H, W = a.shape[:2]
        x0, y0, x1, y1 = max(1, x0), max(1, y0), min(W - 2, x1), min(H - 2, y1)
        ring = np.concatenate([a[y0 - 1, x0:x1], a[y1 + 1, x0:x1], a[y0:y1, x0 - 1], a[y0:y1, x1 + 1]])
        bg = np.median(ring, axis=0)
        if bg.min() > 235:
            bg = np.array([255, 255, 255])
        box = a[y0:y1, x0:x1].reshape(-1, 3)
        dark = box[np.argsort(box.sum(1))[: max(1, len(box) // 40)]]
        ink = np.median(dark, axis=0)
        if ink.max() - ink.min() < 60 or ink.sum() > 450:
            ink = np.array([0, 0, 0])
        return tuple(bg / 255.0), tuple(ink / 255.0)
    except Exception:
        return (1, 1, 1), (0, 0, 0)


class EditDoc:
    """The PDF being edited. `data` always holds the current version (edits already applied)."""

    def __init__(self, path, data):
        self.path, self.name = path, os.path.basename(path)
        self.data, self.history = data, []
        self.page, self.rev = 0, 0
        self._pdf = None
        self._lines = {}
        self.load()

    def load(self):
        import pypdfium2 as pdfium
        if self._pdf is not None:
            try:
                self._pdf.close()
            except Exception:
                pass
        self._pdf = pdfium.PdfDocument(self.data)
        self._lines = {}
        self.pages = len(self._pdf)
        self.page = max(0, min(self.page, self.pages - 1))

    def size(self):
        return self._pdf[self.page].get_size()

    def render(self, scale):
        return self._pdf[self.page].render(scale=scale).to_pil().convert("RGB")

    def lines(self):
        if self.page not in self._lines:
            self._lines[self.page] = page_lines(self._pdf[self.page])
        return self._lines[self.page]

    def line_at(self, x, y):
        best = None
        for ln in self.lines():
            l, b, r, t = ln["rect"]
            if l - 2 <= x <= r + 2 and b - 2 <= y <= t + 2:
                area = (r - l) * (t - b)
                if best is None or area < best[0]:
                    best = (area, ln)
        return best[1] if best else None

    def apply(self, ops):
        new = apply_ops(self.data, self.page, ops)
        self.history.append(self.data)
        del self.history[:-40]
        self.data = new
        self.rev += 1
        self.load()

    def undo(self):
        if not self.history:
            return False
        self.data = self.history.pop()
        self.rev += 1
        self.load()
        return True

    def reset(self):
        if self.history:
            self.data = self.history[0]
            self.history = []
            self.rev += 1
            self.load()

    def default_style(self):
        """Most common font / size on this page, so added text looks like the document."""
        ls = self.lines()
        if not ls:
            return "Helvetica", 12.0
        from collections import Counter
        sz = Counter(round(l["size"]) for l in ls).most_common(1)[0][0]
        fl = next((l for l in ls if round(l["size"]) == sz), ls[0])
        return pick_font(fl["font"], fl["weight"], fl["flags"], "a"), float(sz)


class TextDialog(tk.Toplevel):
    """Small window to type text (several lines allowed). `result` = (text, size) or None."""

    def __init__(self, app, title, text="", size=12.0, ask_size=False):
        super().__init__(app)
        self.result = None
        self.title(title)
        self.configure(bg=BG)
        self.transient(app)
        self.resizable(False, False)
        tk.Label(self, text=title, bg=BG, fg=TEXT, font=(FONT, 12, "bold")).pack(padx=20, pady=(16, 6), anchor="w")
        self.txt = tk.Text(self, width=62, height=4, bg=CARD_BG, fg=TEXT, insertbackground=TEXT, relief="flat",
                           font=(FONT, 12), wrap="word", padx=8, pady=6)
        self.txt.pack(padx=20, pady=4)
        self.txt.insert("1.0", text)
        self.size_var = tk.StringVar(value=f"{size:g}")
        if ask_size:
            row = tk.Frame(self, bg=BG)
            row.pack(padx=20, pady=(6, 0), anchor="w")
            tk.Label(row, text="Text size", bg=BG, fg=MUTED, font=(FONT, 10)).pack(side="left")
            tk.Spinbox(row, from_=5, to=96, width=5, textvariable=self.size_var, bg=CARD_BG, fg=TEXT,
                       buttonbackground=GHOST, relief="flat", font=(FONT, 11)).pack(side="left", padx=8)
        tk.Label(self, text="Enter = new line   •   Ctrl + Enter = apply", bg=BG, fg=MUTED,
                 font=(FONT, 9)).pack(padx=20, pady=(6, 0), anchor="w")
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=20, pady=14)
        flat_button(bar, "Cancel", self.destroy, GHOST, GHOST_H).pack(side="right", padx=(8, 0))
        flat_button(bar, "Apply", self.ok).pack(side="right")
        self.bind("<Control-Return>", lambda e: self.ok())
        self.bind("<Escape>", lambda e: self.destroy())
        center_window(self)
        self.wait_visibility()
        self.grab_set()
        self.txt.focus_set()

    def ok(self):
        text = self.txt.get("1.0", "end").rstrip("\n")
        try:
            size = max(4.0, float(self.size_var.get()))
        except ValueError:
            size = 12.0
        self.result = (text, size)
        self.destroy()


class EditPdfMixin:
    """Methods of the main window that belong to this feature."""


    def load_edit(self, paths):
        pdfs = [p for p in paths if str(p).lower().endswith(".pdf")]
        if not pdfs:
            self.set_status("Please choose a PDF file.")
            return
        if not self.ensure_edit_libs():
            return
        import pypdf
        path = pdfs[0]
        abspath = os.path.abspath(path)
        pw = self.passwords.get(abspath, "")
        self.config(cursor="watch")
        try:
            reader = pypdf.PdfReader(path)
            while reader.is_encrypted and reader.decrypt(pw or "") == 0:
                dlg = PasswordDialog(self, os.path.basename(path), bool(pw))
                self.wait_window(dlg)
                if dlg.result is None:
                    return
                pw = dlg.result
                self.passwords[abspath] = pw
            writer = pypdf.PdfWriter(clone_from=reader)
            buf = io.BytesIO()
            writer.write(buf)
            self.edocs[:] = [EditDoc(path, buf.getvalue())]
        except Exception as exc:
            messagebox.showerror("Could not open PDF", f"{os.path.basename(path)}\n\n{type(exc).__name__}: {exc}")
            return
        finally:
            self.config(cursor="")
        self.sel = 0
        self.update_all()
        self.set_status(f"{self.edocs[0].name} — click a line of text to change it.")

    def fill_edit_list(self):
        if not self.edocs:
            self.empty_hint("No PDF yet.\nPaste or open a PDF to edit it.")
            return
        doc = self.edocs[0]
        row = tk.Frame(self.linner, bg=CARD_BG, highlightthickness=2, highlightbackground=ACCENT)
        row.pack(fill="x", padx=6, pady=4)
        tk.Label(row, text="📄", bg=CARD_BG, fg=TEXT, font=(FONT, 22)).grid(row=0, column=0, rowspan=2, padx=12, pady=10)
        tk.Label(row, text=doc.name, bg=CARD_BG, fg=TEXT, font=(FONT, 11, "bold"), wraplength=280,
                 justify="left").grid(row=0, column=1, sticky="sw", pady=(10, 0))
        tk.Label(row, text=f"{doc.pages} page(s)  •  {len(doc.history)} change(s)", bg=CARD_BG, fg=MUTED,
                 font=(FONT, 9)).grid(row=1, column=1, sticky="nw", pady=(0, 10))
        flat_button(row, "✕", lambda: (self.edocs.clear(), self.update_all()), GHOST, DANGER, size=9, padx=8,
                    pady=2).grid(row=0, column=2, padx=10)

    def ed_tool_changed(self):
        tool = self.edit_tool_var.get()
        self.edit_hint.config(text={
            "text": "Click a line of text to change it. The old line is covered and your text is written in its place.",
            "add": "Click where the new text should start.",
            "white": "Drag a box over anything you want to hide.",
            "image": "Drag a box where the picture / signature should go, then choose the image file.",
        }[tool])
        self.pv.config(cursor="hand2" if tool == "text" else "crosshair")
        self._ed_drag = None

    def refresh_edit_preview(self):
        if not self.edocs:
            self.ed_geo = None
            self.page_lbl.config(text="Page 0 / 0")
            pg = Image.new("RGB", (int(A4_W / 25.4 * 80), int(A4_H / 25.4 * 80)), "white")
            self.pv.configure(scrollregion=(0, 0, 1, 1))
            self.draw_preview(pg, "Open a PDF to edit it")
            return
        doc = self.edocs[0]
        W, H = doc.size()
        cw, ch = max(self.pv.winfo_width(), 50), max(self.pv.winfo_height(), 50)
        pad = 16
        z = self.edit_zoom_var.get()
        if z == "Fit page":
            sc = min((cw - 2 * pad) / W, (ch - 2 * pad) / H)
        else:
            sc = int(z.rstrip("%")) / 100.0 * 96 / 72
        sc = max(0.2, round(sc, 3))
        key = (id(doc), doc.rev, doc.page, sc)
        if not self._ed_img or self._ed_img[0] != key:
            img = doc.render(sc)
            self._ed_img = (key, img, ImageTk.PhotoImage(img))
        _, img, photo = self._ed_img
        iw, ih = img.size
        rw, rh = max(cw, iw + 2 * pad), max(ch, ih + 2 * pad)
        ox, oy = (rw - iw) // 2, (rh - ih) // 2
        self.pv.delete("all")
        self.pv.configure(scrollregion=(0, 0, rw, rh))
        self.pv.create_rectangle(ox + 5, oy + 6, ox + iw + 5, oy + ih + 6, fill="#050a14", outline="")
        self.pv.create_image(ox, oy, anchor="nw", image=photo)
        self.ed_geo = (ox, oy, sc, W, H)
        self.page_lbl.config(text=f"Page {doc.page + 1} / {doc.pages}  •  {len(doc.history)} change(s)")

    def _ed_point(self, e):
        if not self.edocs or not self.ed_geo:
            return None
        ox, oy, sc, W, H = self.ed_geo
        x = (self.pv.canvasx(e.x) - ox) / sc
        y = H - (self.pv.canvasy(e.y) - oy) / sc
        return x, y

    def _ed_to_canvas(self, x, y):
        ox, oy, sc, W, H = self.ed_geo
        return ox + x * sc, oy + (H - y) * sc

    def ed_hover(self, e):
        if self.mode != "edit" or self.edit_tool_var.get() != "text":
            return
        self.pv.delete("hover")
        pt = self._ed_point(e)
        if pt:
            ln = self.edocs[0].line_at(*pt)
            if ln:
                l, b, r, t = ln["rect"]
                x0, y0 = self._ed_to_canvas(l - 1, t + 1)
                x1, y1 = self._ed_to_canvas(r + 1, b - 1)
                self.pv.create_rectangle(x0, y0, x1, y1, outline=ACCENT, width=2, tags="hover")

    def ed_press(self, e):
        if self.mode != "edit":
            return
        pt = self._ed_point(e)
        if not pt:
            return
        tool = self.edit_tool_var.get()
        doc = self.edocs[0]
        if tool == "text":
            ln = doc.line_at(*pt)
            if not ln:
                self.set_status("No text found there. Use “Add text” to write on an empty place.")
                return
            dlg = TextDialog(self, "Change this text", ln["text"], ln["size"])
            self.wait_window(dlg)
            if dlg.result is None:
                return
            new = dlg.result[0]
            l, b, r, t = ln["rect"]
            bg, ink = sample_colors(self._ed_img[1], ln["rect"], self.ed_geo[2], self.ed_geo[4])
            font = pick_font(ln["font"], ln["weight"], ln["flags"], new)
            op = {"type": "edit", "rect": (l - 1, b - 0.8, r + 1, t + 0.8), "x": l, "y": b + (t - b) * 0.2,
                  "size": ln["size"], "font": font, "text": new, "bg": bg, "color": ink}
            self.ed_apply([op])
        elif tool == "add":
            font, size = doc.default_style()
            dlg = TextDialog(self, "Add text", "", size, ask_size=True)
            self.wait_window(dlg)
            if dlg.result is None or not dlg.result[0].strip():
                return
            text, size = dlg.result
            self.ed_apply([{"type": "text", "x": pt[0], "y": pt[1] - size * 0.8, "size": size,
                            "font": font if all(ord(c) < 256 for c in text) else (unicode_font(text) or font),
                            "text": text, "color": (0, 0, 0)}])
        else:
            self._ed_drag = (e.x, e.y, pt)

    def ed_drag(self, e):
        d = getattr(self, "_ed_drag", None)
        if self.mode != "edit" or not d:
            return
        self.pv.delete("rubber")
        self.pv.create_rectangle(self.pv.canvasx(d[0]), self.pv.canvasy(d[1]), self.pv.canvasx(e.x),
                                 self.pv.canvasy(e.y), outline=ACCENT, width=2, dash=(5, 3), tags="rubber")

    def ed_release(self, e):
        d = getattr(self, "_ed_drag", None)
        self._ed_drag = None
        if self.mode != "edit" or not d:
            return
        self.pv.delete("rubber")
        p2 = self._ed_point(e)
        if not p2:
            return
        x0, x1 = sorted((d[2][0], p2[0]))
        y0, y1 = sorted((d[2][1], p2[1]))
        if x1 - x0 < 4 or y1 - y0 < 4:
            return
        if self.edit_tool_var.get() == "white":
            bg, _ = sample_colors(self._ed_img[1], (x0, y0, x1, y1), self.ed_geo[2], self.ed_geo[4])
            self.ed_apply([{"type": "white", "rect": (x0, y0, x1, y1), "bg": bg}])
            return
        path = filedialog.askopenfilename(
            title="Choose the picture / signature",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.webp *.gif"), ("All files", "*.*")])
        if not path:
            return
        try:
            with Image.open(path) as im:
                im.load()
                img = ImageOps.exif_transpose(im).convert("RGBA")
        except Exception as exc:
            messagebox.showerror("Could not open the image", str(exc))
            return
        k = min((x1 - x0) / img.width, (y1 - y0) / img.height)
        w, h = img.width * k, img.height * k
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        self.ed_apply([{"type": "image", "img": img, "rect": (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)}])

    def ed_apply(self, ops):
        doc = self.edocs[0]
        self.config(cursor="watch")
        try:
            doc.apply(ops)
        except Exception as exc:
            messagebox.showerror("Could not apply the change", f"{type(exc).__name__}: {exc}")
        finally:
            self.config(cursor="")
        self.update_all()
        self.set_status(f"{len(doc.history)} change(s) — Ctrl+Z to undo, then Save & Open when finished.")

    def ed_undo(self):
        if self.edocs and self.edocs[0].undo():
            self.update_all()
            self.set_status("Last change undone.")

    def ed_reset(self):
        if self.edocs and self.edocs[0].history and messagebox.askyesno("Reset all", "Remove all your changes?"):
            self.edocs[0].reset()
            self.update_all()

    def _ed_write(self, path):
        with open(path, "wb") as fh:
            fh.write(self.edocs[0].data)

    def edit_save_as(self):
        if not self.edocs:
            messagebox.showinfo("Nothing to save", "Open a PDF first.")
            return
        stem = os.path.splitext(self.edocs[0].name)[0]
        path = filedialog.asksaveasfilename(defaultextension=".pdf", filetypes=[("PDF", "*.pdf")],
                                            initialfile=f"{stem}_edited.pdf")
        if path:
            try:
                self._ed_write(path)
                self.set_status(f"Saved: {path}")
            except Exception as exc:
                messagebox.showerror("Could not save PDF", str(exc))

    def edit_save_open(self):
        if not self.edocs:
            messagebox.showinfo("Nothing to save", "Open a PDF first.")
            return
        folder = os.path.join(tempfile.gettempdir(), "IDCardPrinter")
        os.makedirs(folder, exist_ok=True)
        stem = os.path.splitext(self.edocs[0].name)[0]
        path = os.path.join(folder, f"{stem}_edited_{datetime.datetime.now():%H%M%S}.pdf")
        try:
            self._ed_write(path)
            open_file(path)
            self.set_status(f"PDF opened in your default viewer  •  {path}")
        except Exception as exc:
            messagebox.showerror("Could not save PDF", str(exc))
