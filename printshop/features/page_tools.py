"""Shared engine for Rotate PDF and Remove Pages (PageDoc + common methods)."""
from printshop.config import (
    A4_H, A4_W, ACCENT, ACCENT_H, BORDER, CARD_BG, DANGER, FONT, GHOST, GHOST_H,
    Image, ImageDraw, ImageTk, MUTED, RESAMPLE, TEXT, datetime, filedialog, io,
    messagebox, os, tempfile, tk,
)
from printshop.utils import PasswordDialog, flat_button, open_file


class PageDoc:
    """A PDF opened in Rotate PDF / Remove Pages. Its password (if any) is already stripped from `data`."""
    ROT_TEXT = {0: "Not rotated", 90: "Rotated 90° right", 180: "Rotated 180°", 270: "Rotated 90° left"}

    def __init__(self, path, data, n, had_password=False):
        self.path = path
        self.name = os.path.basename(path)
        self.data = data
        self.n = n
        self.had_password = had_password
        self.rot = [0] * n          # extra clockwise turn per page (0 / 90 / 180 / 270)
        self.marks = set()          # pages that will be removed
        self._doc = None
        self._thumbs = {}
        self._big = {}

    def _render(self, i, scale):
        try:
            import pypdfium2 as pdfium
            if self._doc is None:
                self._doc = pdfium.PdfDocument(self.data)
            return self._doc[i].render(scale=scale).to_pil().convert("RGB")
        except Exception:
            return Image.new("RGB", (int(595 * scale), int(842 * scale)), "white")

    def thumb(self, i):
        if i not in self._thumbs:
            im = self._render(i, 0.3)
            im.thumbnail((100, 120), RESAMPLE)
            self._thumbs[i] = im
        return self._thumbs[i]

    def big(self, i):
        if i not in self._big:
            if len(self._big) > 6:
                self._big.clear()
            self._big[i] = self._render(i, 1.4)
        return self._big[i]

    def turned(self, im, i):
        r = self.rot[i] % 360
        return im.rotate(-r, expand=True) if r else im


class PageToolsMixin:
    """Methods of the main window that belong to this feature."""


    # ------------------------------------------------- Rotate PDF / Remove Pages
    def pdoc(self):
        lst = self.rdocs if self.mode == "rotate" else self.xdocs
        return lst[0] if lst else None

    def load_pagedoc(self, paths):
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
            had = bool(reader.is_encrypted)
            while reader.is_encrypted and reader.decrypt(pw or "") == 0:   # password is asked FIRST
                dlg = PasswordDialog(self, os.path.basename(path), bool(pw))
                self.wait_window(dlg)
                if dlg.result is None:
                    return
                pw = dlg.result
                self.passwords[abspath] = pw
            writer = pypdf.PdfWriter(clone_from=reader)                   # an unlocked copy: the password is gone
            buf = io.BytesIO()
            writer.write(buf)
            doc = PageDoc(path, buf.getvalue(), len(reader.pages), had)
        except Exception as exc:
            messagebox.showerror("Could not open PDF", f"{os.path.basename(path)}\n\n{type(exc).__name__}: {exc}")
            return
        finally:
            self.config(cursor="")
        (self.rdocs if self.mode == "rotate" else self.xdocs)[:] = [doc]
        self.sel = 0
        self.update_all()
        self.set_status(f"{doc.name} — {doc.n} page(s)." + ("  Password removed: the saved copy opens without one."
                                                           if had else ""))

    def fill_page_cards(self):
        doc = self.pdoc()
        if not doc:
            self.empty_hint("No PDF yet.\nOpen or paste a PDF." )
            return
        token = object()
        self._fill_token = token

        def build(start):
            if self._fill_token is not token or self.mode not in ("rotate", "remove"):
                return
            for i in range(start, min(start + 10, doc.n)):
                self._make_page_card(doc, i)
            if start + 10 < doc.n:
                self.after(8, lambda: build(start + 10))

        build(0)

    def _make_page_card(self, doc, i):
        rotate = self.mode == "rotate"
        row = tk.Frame(self.linner, bg=CARD_BG, highlightthickness=1, highlightbackground=BORDER)
        row.pack(fill="x", padx=6, pady=4)
        img = tk.Label(row, bg=CARD_BG, width=132, height=132, cursor="hand2")
        img.grid(row=0, column=0, rowspan=3, padx=10, pady=8)
        t1 = tk.Label(row, text=f"Page {i + 1}", bg=CARD_BG, fg=TEXT, font=(FONT, 12, "bold"))
        t1.grid(row=0, column=1, sticky="sw", pady=(16, 0))
        t2 = tk.Label(row, text="", bg=CARD_BG, fg=MUTED, font=(FONT, 10))
        t2.grid(row=1, column=1, sticky="nw")
        bar = tk.Frame(row, bg=CARD_BG)
        bar.grid(row=2, column=1, sticky="nw", pady=(4, 10))
        btn = None
        if rotate:
            for txt, deg in (("⟲ Left", -90), ("⟳ Right", 90), ("↻ 180°", 180)):
                flat_button(bar, txt, lambda k=i, d=deg: self.pg_rotate(k, d), GHOST, GHOST_H, size=10, padx=10,
                            pady=4).pack(side="left", padx=(0, 5))
        else:
            btn = flat_button(bar, "✕ Remove page", lambda k=i: self.pg_toggle(k), GHOST, DANGER, size=10, padx=12,
                              pady=4)
            btn.pack(side="left")
        for w_ in (row, img, t1, t2):
            w_.bind("<Button-1>", lambda e, k=i: self.pg_select(k))
        self._pcards[i] = {"row": row, "img": img, "t1": t1, "t2": t2, "btn": btn, "ph": None}
        self._style_page_card(i)

    def _style_page_card(self, i):
        c = self._pcards.get(i)
        doc = self.pdoc()
        if not c or not doc:
            return
        try:
            marked = self.mode == "remove" and i in doc.marks
            on = i == self.sel
            c["row"].config(highlightthickness=2 if (on or marked) else 1,
                            highlightbackground=DANGER if marked else (ACCENT if on else BORDER))
            im = doc.turned(doc.thumb(i), i)
            if marked:
                im = Image.blend(im, Image.new("RGB", im.size, (220, 38, 38)), 0.5)
            im = im.copy()
            im.thumbnail((130, 130), RESAMPLE)
            c["ph"] = ImageTk.PhotoImage(im)
            c["img"].config(image=c["ph"])
            if self.mode == "rotate":
                c["t2"].config(text=PageDoc.ROT_TEXT[doc.rot[i] % 360], fg=ACCENT_H if doc.rot[i] else MUTED)
            else:
                c["t2"].config(text="Will be removed" if marked else "Will be kept", fg=DANGER if marked else MUTED)
                c["btn"].config(text="↶ Keep page" if marked else "✕ Remove page")
        except Exception:
            pass

    def pg_select(self, i, scroll=False):
        doc = self.pdoc()
        if not doc:
            return
        old, self.sel = self.sel, max(0, min(i, doc.n - 1))
        self._style_page_card(old)
        self._style_page_card(self.sel)
        if scroll and doc.n > 1:
            self.lcanvas.yview_moveto(max(0.0, (self.sel - 1) / float(doc.n)))
        self.refresh_pg_preview()

    def refresh_pg_preview(self):
        doc = self.pdoc()
        if not doc:
            self.page_lbl.config(text="Page 0 / 0")
            self.draw_preview(Image.new("RGB", (int(A4_W / 25.4 * 80), int(A4_H / 25.4 * 80)), "white"),
                              "Open a PDF to rotate its pages" if self.mode == "rotate"
                              else "Open a PDF to remove pages from it")
            return
        self.sel = max(0, min(self.sel, doc.n - 1))
        im = doc.turned(doc.big(self.sel), self.sel)
        extra = ""
        if self.mode == "remove" and self.sel in doc.marks:
            from PIL import ImageDraw
            im = Image.blend(im, Image.new("RGB", im.size, (220, 38, 38)), 0.45)
            d = ImageDraw.Draw(im)
            w, h = im.size
            t = max(8, w // 40)
            d.line([(w * 0.2, h * 0.2), (w * 0.8, h * 0.8)], fill=(255, 255, 255), width=t)
            d.line([(w * 0.8, h * 0.2), (w * 0.2, h * 0.8)], fill=(255, 255, 255), width=t)
            extra = "  •  will be removed"
        elif self.mode == "rotate" and doc.rot[self.sel]:
            extra = "  •  " + PageDoc.ROT_TEXT[doc.rot[self.sel] % 360].lower()
        self.page_lbl.config(text=f"Page {self.sel + 1} / {doc.n}{extra}")
        self.draw_preview(im, None)

    def pg_build(self, path):
        import pypdf
        doc = self.pdoc()
        reader = pypdf.PdfReader(io.BytesIO(doc.data))
        if self.mode == "rotate":
            writer = pypdf.PdfWriter(clone_from=reader)
            for i, deg in enumerate(doc.rot):
                if deg:
                    writer.pages[i].rotate(deg)
        else:
            writer = pypdf.PdfWriter()
            for i, pg in enumerate(reader.pages):
                if i not in doc.marks:
                    writer.add_page(pg)
        with open(path, "wb") as fh:
            writer.write(fh)

    def pg_ready(self):
        doc = self.pdoc()
        if not doc:
            messagebox.showinfo("Open a PDF", "Open a PDF first.")
            return False
        if self.mode == "remove":
            if not doc.marks:
                messagebox.showinfo("Remove Pages", "Mark at least one page to remove first.")
                return False
            if len(doc.marks) >= doc.n:
                messagebox.showinfo("Remove Pages", "At least one page has to stay in the PDF.")
                return False
        return True

    def pg_prefix(self):
        return "Rotated" if self.mode == "rotate" else "Pages_removed"

    def pg_open(self):
        if not self.pg_ready():
            return
        folder = os.path.join(tempfile.gettempdir(), "IDCardPrinter")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{self.pg_prefix()}_{datetime.datetime.now():%Y%m%d_%H%M%S}.pdf")
        self.config(cursor="watch")
        try:
            self.pg_build(path)
            open_file(path)
            self.set_status(f"PDF opened in your default viewer  •  {path}")
        except Exception as exc:
            messagebox.showerror("Could not save the PDF", f"{type(exc).__name__}: {exc}")
        finally:
            self.config(cursor="")

    def pg_save_as(self):
        if not self.pg_ready():
            return
        doc = self.pdoc()
        stem = os.path.splitext(doc.name)[0]
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf", filetypes=[("PDF", "*.pdf")],
            initialfile=f"{stem}_{'rotated' if self.mode == 'rotate' else 'pages_removed'}.pdf")
        if not path:
            return
        self.config(cursor="watch")
        try:
            self.pg_build(path)
            self.set_status(f"Saved: {path}")
        except Exception as exc:
            messagebox.showerror("Could not save the PDF", f"{type(exc).__name__}: {exc}")
        finally:
            self.config(cursor="")
