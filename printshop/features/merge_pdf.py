"""Merge PDF: combine several PDFs, reorder by dragging."""
from printshop.config import (
    A4_H, A4_W, ACCENT, BORDER, CARD_BG, DANGER, FONT, GHOST, Image, MUTED, TEXT,
    datetime, filedialog, messagebox, os, tempfile, tk,
)
from printshop.utils import PasswordDialog, flat_button, open_file


class MergeDoc:
    """One PDF waiting in the Merge PDF list."""

    def __init__(self, path, pages, password=""):
        self.path = path
        self.name = os.path.basename(path)
        self.pages = pages
        self.password = password
        try:
            self.size = os.path.getsize(path)
        except OSError:
            self.size = 0

    def size_text(self):
        kb = self.size / 1024.0
        return f"{kb:,.0f} KB" if kb < 1024 else f"{kb / 1024.0:,.1f} MB"

    def first_page(self, scale=1.4):
        """Picture of the first page (None when it cannot be drawn)."""
        try:
            import pypdfium2 as pdfium
            doc = pdfium.PdfDocument(self.path, password=self.password or None)
            try:
                return doc[0].render(scale=scale).to_pil().convert("RGB")
            finally:
                doc.close()
        except Exception:
            return None


class MergePdfMixin:
    """Methods of the main window that belong to this feature."""


    # ---------------------------------------------------------------- Merge PDF
    def load_merge(self, paths):
        pdfs = [p for p in paths if str(p).lower().endswith(".pdf")]
        if not pdfs:
            self.set_status("Please choose PDF files.")
            return
        if not self.ensure_edit_libs():
            return
        import pypdf
        added = 0
        self.config(cursor="watch")
        try:
            for path in pdfs:
                abspath = os.path.abspath(path)
                pw = self.passwords.get(abspath, "")
                try:
                    reader = pypdf.PdfReader(path)
                    cancelled = False
                    while reader.is_encrypted and reader.decrypt(pw or "") == 0:
                        dlg = PasswordDialog(self, os.path.basename(path), bool(pw))
                        self.wait_window(dlg)
                        if dlg.result is None:
                            cancelled = True
                            break
                        pw = dlg.result
                        self.passwords[abspath] = pw
                    if cancelled:
                        continue
                    count = len(reader.pages)
                except Exception as exc:
                    messagebox.showerror("Could not open PDF",
                                         f"{os.path.basename(path)}\n\n{type(exc).__name__}: {exc}")
                    continue
                self.mdocs.append(MergeDoc(path, count, pw))
                added += 1
        finally:
            self.config(cursor="")
        if added:
            self.sel = len(self.mdocs) - 1
        self.update_all()
        total = sum(d.pages for d in self.mdocs)
        self.set_status(f"{len(self.mdocs)} PDF(s), {total} page(s) in total — drag to reorder, then press Merge & Open."
                        if added else "Nothing was added.")

    def fill_merge_list(self):
        if not self.mdocs:
            self.empty_hint("No PDFs yet.\nAdd two or more PDFs, then drag them\ninto the order you want.")
            return
        for n, d in enumerate(self.mdocs):
            on = n == self.sel
            row = tk.Frame(self.linner, bg=CARD_BG, highlightthickness=2 if on else 1,
                           highlightbackground=ACCENT if on else BORDER)
            row.pack(fill="x", padx=6, pady=5)
            grip = tk.Label(row, text="⠿", bg=CARD_BG, fg=MUTED, font=(FONT, 22), cursor="fleur")
            grip.grid(row=0, column=0, rowspan=2, padx=(10, 2), pady=16)
            num = tk.Label(row, text=str(n + 1), bg=ACCENT, fg="white", font=(FONT, 13, "bold"), width=3, pady=4)
            num.grid(row=0, column=1, rowspan=2, padx=(2, 10))
            name = tk.Label(row, text=d.name, bg=CARD_BG, fg=TEXT, font=(FONT, 14, "bold"), wraplength=250,
                            justify="left", anchor="w")
            name.grid(row=0, column=2, sticky="sw", pady=(12, 0))
            sub = tk.Label(row, text=f"{d.pages} page(s)  •  {d.size_text()}", bg=CARD_BG, fg=MUTED,
                           font=(FONT, 10), anchor="w")
            sub.grid(row=1, column=2, sticky="nw", pady=(2, 12))
            row.columnconfigure(2, weight=1)
            flat_button(row, "✕", lambda i=d: self.remove(i), GHOST, DANGER, size=10, padx=9,
                        pady=3).grid(row=0, column=3, rowspan=2, padx=10)
            self.make_draggable(row, (row, grip, num, name, sub), n)

    def refresh_merge_preview(self):
        if not self.mdocs:
            self.page_lbl.config(text="File 0 / 0")
            self.draw_preview(Image.new("RGB", (int(A4_W / 25.4 * 80), int(A4_H / 25.4 * 80)), "white"),
                              "Add PDFs to merge them")
            return
        self.sel = max(0, min(self.sel, len(self.mdocs) - 1))
        d = self.mdocs[self.sel]
        key = (d.path, d.password)
        if self._mprev is None or self._mprev[0] != key:
            self.config(cursor="watch")
            try:
                self._mprev = (key, d.first_page())
            finally:
                self.config(cursor="")
        pg = self._mprev[1]
        total = sum(x.pages for x in self.mdocs)
        self.page_lbl.config(text=f"File {self.sel + 1} / {len(self.mdocs)}")
        self.set_status(f"{len(self.mdocs)} PDF(s), {total} page(s) in total — drag to reorder, then press Merge & Open.")
        if pg is None:
            self.draw_preview(Image.new("RGB", (int(A4_W / 25.4 * 80), int(A4_H / 25.4 * 80)), "white"),
                              "Preview not available for this file")
        else:
            self.draw_preview(pg, None)

    def build_merge(self, path):
        import pypdf
        writer = pypdf.PdfWriter()
        for n, d in enumerate(self.mdocs, 1):
            self.set_status(f"Merging {n} / {len(self.mdocs)}:  {d.name} …")
            reader = pypdf.PdfReader(d.path)
            if reader.is_encrypted and reader.decrypt(d.password or "") == 0:
                raise ValueError(f"Could not unlock {d.name}")
            writer.append(reader)
        with open(path, "wb") as fh:
            writer.write(fh)

    def merge_ready(self):
        if len(self.mdocs) < 2:
            messagebox.showinfo("Merge PDF", "Add at least two PDFs to merge.")
            return False
        return True

    def merge_open(self):
        if not self.merge_ready():
            return
        folder = os.path.join(tempfile.gettempdir(), "IDCardPrinter")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"Merged_{datetime.datetime.now():%Y%m%d_%H%M%S}.pdf")
        self.config(cursor="watch")
        try:
            self.build_merge(path)
            open_file(path)
            self.set_status(f"Merged PDF opened in your default viewer  •  {path}")
        except Exception as exc:
            messagebox.showerror("Could not merge the PDFs", f"{type(exc).__name__}: {exc}")
        finally:
            self.config(cursor="")

    def merge_save_as(self):
        if not self.merge_ready():
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf", filetypes=[("PDF", "*.pdf")],
            initialfile=f"Merged_{datetime.datetime.now():%Y%m%d_%H%M}.pdf")
        if not path:
            return
        self.config(cursor="watch")
        try:
            self.build_merge(path)
            self.set_status(f"Saved: {path}")
        except Exception as exc:
            messagebox.showerror("Could not merge the PDFs", f"{type(exc).__name__}: {exc}")
        finally:
            self.config(cursor="")
