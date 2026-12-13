"""Rotate PDF: turn pages in any direction (password removed on save)."""
from printshop.features.page_tools import PageDoc


class RotatePdfMixin:
    """Methods of the main window that belong to this feature."""


    def pg_rotate(self, i, deg):
        doc = self.pdoc()
        if not doc:
            return
        doc.rot[i] = (doc.rot[i] + deg) % 360
        self._style_page_card(i)
        if i == self.sel:
            self.refresh_pg_preview()
        self.set_status(f"Page {i + 1}: {PageDoc.ROT_TEXT[doc.rot[i]].lower()}.")

    def pg_rotate_all(self, deg):
        doc = self.pdoc()
        if not doc:
            self.set_status("Open a PDF first.")
            return
        for i in range(doc.n):
            doc.rot[i] = 0 if deg is None else (doc.rot[i] + deg) % 360
        for i in list(self._pcards):
            self._style_page_card(i)
        self.refresh_pg_preview()
        self.set_status("All pages reset." if deg is None else f"All {doc.n} page(s) turned.")
