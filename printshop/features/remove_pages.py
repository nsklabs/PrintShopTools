"""Remove Pages: mark pages (single / odd / even) and delete them."""
from printshop.config import messagebox


class RemovePagesMixin:
    """Methods of the main window that belong to this feature."""


    def pg_marks_changed(self):
        doc = self.pdoc()
        for i in list(self._pcards):
            self._style_page_card(i)
        self.refresh_pg_preview()
        if doc:
            k = len(doc.marks)
            self.set_status(f"{k} page(s) marked for removal — {doc.n - k} will remain.")

    def pg_toggle(self, i):
        doc = self.pdoc()
        if not doc:
            return
        doc.marks.symmetric_difference_update({i})
        self._style_page_card(i)
        if i == self.sel:
            self.refresh_pg_preview()
        k = len(doc.marks)
        self.set_status(f"{k} page(s) marked for removal — {doc.n - k} will remain.")

    def pg_mark_text(self):
        doc = self.pdoc()
        if not doc:
            self.set_status("Open a PDF first.")
            return
        picked, bad = set(), []
        for tok in self.rm_text.get().replace(";", ",").split(","):
            tok = tok.strip()
            if not tok:
                continue
            try:
                if "-" in tok:
                    a, b = (int(x) for x in tok.split("-", 1))
                    if a > b:
                        a, b = b, a
                    rng = range(a, b + 1)
                else:
                    rng = [int(tok)]
            except ValueError:
                bad.append(tok)
                continue
            for p in rng:
                if 1 <= p <= doc.n:
                    picked.add(p - 1)
                else:
                    bad.append(str(p))
        if bad:
            messagebox.showinfo("Remove Pages", f"These are not pages of this PDF (1 – {doc.n}):  {', '.join(bad[:8])}")
        if picked:
            doc.marks |= picked
            self.pg_marks_changed()

    def pg_mark_parity(self, odd):
        doc = self.pdoc()
        if not doc:
            self.set_status("Open a PDF first.")
            return
        doc.marks |= {i for i in range(doc.n) if (i % 2 == 0) == bool(odd)}
        self.pg_marks_changed()

    def pg_clear_marks(self):
        doc = self.pdoc()
        if doc:
            doc.marks.clear()
            self.pg_marks_changed()
