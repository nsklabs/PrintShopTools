"""Right-click menu on the preview: copy the picture or a PDF file to the clipboard,
so it can be pasted anywhere (WhatsApp, e-mail, Word, Explorer, Paint ...)."""
import datetime
import io
import os
import struct
import sys
import tempfile
import time

from printshop.config import ACCENT, CARD_BG, FONT, TEXT, messagebox, tk
from printshop.features.id_card import render_preview_page
from printshop.features.images_to_pdf import write_pages_pdf
from printshop.features.passport_photos import passport_preview_page

CF_DIB, CF_HDROP = 8, 15


# --------------------------------------------------------------- pure byte builders
def dib_bytes(img):
    """Windows clipboard 'DIB' data (BITMAPINFOHEADER + pixels) for a PIL image."""
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "BMP")
    return buf.getvalue()[14:]                     # drop the 14-byte BMP file header


def png_bytes(img):
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG")
    return buf.getvalue()


def hdrop_bytes(paths):
    """DROPFILES structure + double-null-terminated UTF-16 file list (what Explorer puts on copy)."""
    names = "".join(os.path.abspath(p) + "\0" for p in paths) + "\0"
    return struct.pack("<IiiII", 20, 0, 0, 0, 1) + names.encode("utf-16-le")


# --------------------------------------------------------------- Windows clipboard
class _WinClipboard:
    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ct = ctypes
        u, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
        u.OpenClipboard.argtypes, u.OpenClipboard.restype = [wintypes.HWND], wintypes.BOOL
        u.EmptyClipboard.restype = wintypes.BOOL
        u.CloseClipboard.restype = wintypes.BOOL
        u.SetClipboardData.argtypes, u.SetClipboardData.restype = [wintypes.UINT, wintypes.HANDLE], wintypes.HANDLE
        u.RegisterClipboardFormatW.argtypes, u.RegisterClipboardFormatW.restype = [wintypes.LPCWSTR], wintypes.UINT
        k.GlobalAlloc.argtypes, k.GlobalAlloc.restype = [wintypes.UINT, ctypes.c_size_t], wintypes.HGLOBAL
        k.GlobalLock.argtypes, k.GlobalLock.restype = [wintypes.HGLOBAL], wintypes.LPVOID
        k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        k.GlobalFree.argtypes = [wintypes.HGLOBAL]
        self.u, self.k = u, k

    def put(self, hwnd, items):
        """items: list of (format id or name, bytes). Replaces the clipboard content."""
        u, k, ct = self.u, self.k, self.ct
        for _ in range(20):                         # another program may hold the clipboard for a moment
            if u.OpenClipboard(hwnd):
                break
            time.sleep(0.05)
        else:
            raise RuntimeError("the clipboard is busy - try again")
        try:
            u.EmptyClipboard()
            for fmt, data in items:
                if isinstance(fmt, str):
                    fmt = u.RegisterClipboardFormatW(fmt)
                h = k.GlobalAlloc(0x0002, len(data))          # GMEM_MOVEABLE
                if not h:
                    raise MemoryError("not enough memory for the clipboard")
                p = k.GlobalLock(h)
                ct.memmove(p, data, len(data))
                k.GlobalUnlock(h)
                if not u.SetClipboardData(fmt, h):
                    k.GlobalFree(h)
                    raise RuntimeError("Windows refused the clipboard data")
        finally:
            u.CloseClipboard()


def _hwnd(widget):
    return int(widget.winfo_id())


def set_clipboard_image(widget, img):
    if not sys.platform.startswith("win"):
        raise RuntimeError("copying to the clipboard works on Windows only")
    _WinClipboard().put(_hwnd(widget), [(CF_DIB, dib_bytes(img)), ("PNG", png_bytes(img))])


def set_clipboard_files(widget, paths):
    if not sys.platform.startswith("win"):
        raise RuntimeError("copying to the clipboard works on Windows only")
    _WinClipboard().put(_hwnd(widget), [(CF_HDROP, hdrop_bytes(paths)),
                                        ("Preferred DropEffect", struct.pack("<I", 1))])   # 1 = copy


# --------------------------------------------------------------- the window part
class ClipboardMixin:
    """Methods of the main window that belong to this feature."""

    def build_preview_menu(self):
        m = self.pv_menu = tk.Menu(self, tearoff=0, bg=CARD_BG, fg=TEXT, activebackground=ACCENT,
                                   activeforeground="white", bd=0, font=(FONT, 10))
        m.add_command(label="🖼   Copy picture  (paste anywhere)", command=self.copy_preview_image)
        m.add_command(label="📄   Copy as PDF file  (paste in WhatsApp, e-mail, folders…)",
                      command=self.copy_preview_pdf)
        # add="+" so the right-drag panning of the Edit PDF tab keeps working; the menu opens on release
        # when the mouse did not move (a click, not a drag)
        self.pv.bind("<ButtonPress-3>", self._rc_down, add="+")
        self.pv.bind("<ButtonRelease-3>", self._rc_up, add="+")
        self.pv.bind("<Button-2>", self.show_preview_menu, add="+")
        self.pv.bind("<Control-c>", lambda e: self.copy_preview_image())
        self.pv.bind("<Button-1>", lambda e: self.pv.focus_set(), add="+")

    def _rc_down(self, event):
        self._rc_pos = (event.x, event.y)

    def _rc_up(self, event):
        x0, y0 = getattr(self, "_rc_pos", (event.x, event.y))
        if abs(event.x - x0) < 6 and abs(event.y - y0) < 6:
            self.show_preview_menu(event)

    def show_preview_menu(self, event):
        try:
            self.pv_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.pv_menu.grab_release()

    # ------------------------------------------------------------ picture
    def preview_full_image(self):
        """The picture of what the preview shows, at print resolution where that is cheap."""
        if self.mode == "id" and self.items:
            pages = self.id_pages()
            i = max(0, min(self.page_index, len(pages) - 1))
            return render_preview_page(pages[i], dpi=200, border=self.cut_var.get())
        if self.mode == "passport" and self.ppitems:
            pages = self.passport_pages()
            i = max(0, min(self.page_index, len(pages) - 1))
            return passport_preview_page(pages[i], dpi=200, border=self.pp_cut_var.get())
        if self.mode == "ai" and self.aiitems:
            return self.aiitems[max(0, min(self.sel, len(self.aiitems) - 1))].cur
        return getattr(self, "pv_source", None)

    def copy_preview_image(self):
        try:
            img = self.preview_full_image()
            if img is None:
                messagebox.showinfo("Copy picture", "There is nothing in the preview to copy yet.")
                return
            set_clipboard_image(self, img)
            self.set_status("Picture copied — press Ctrl+V in any program (WhatsApp, Word, Paint, e-mail …).")
        except Exception as exc:
            messagebox.showerror("Could not copy the picture", f"{type(exc).__name__}: {exc}")

    # ------------------------------------------------------------ PDF file
    def _clip_path(self, prefix):
        folder = os.path.join(tempfile.gettempdir(), "IDCardPrinter")
        os.makedirs(folder, exist_ok=True)
        return os.path.join(folder, f"{prefix}_{datetime.datetime.now():%Y%m%d_%H%M%S}.pdf")

    def preview_pdf_file(self):
        """Create (or find) the PDF that belongs to the current tab. Returns its path or None."""
        mode = self.mode
        if mode in ("id", "passport", "pdf", "clean"):
            if not self.current_list():
                messagebox.showinfo("Copy PDF", "Add at least one image first.")
                return None
            path = self._clip_path({"id": "ID", "passport": "Passport", "clean": "Clean"}.get(mode, "Images"))
            self.config(cursor="watch")
            try:
                self.build_pdf(path)
            finally:
                self.config(cursor="")
            return path
        if mode == "ai":
            if not self.aiitems:
                messagebox.showinfo("Copy PDF", "Add a photo first.")
                return None
            path = self._clip_path("Photo")
            write_pages_pdf(path, [self.aiitems[max(0, min(self.sel, len(self.aiitems) - 1))].cur.convert("RGB")], 0.0)
            return path
        if mode == "merge":
            if not self.merge_ready():
                return None
            path = self._clip_path("Merged")
            self.config(cursor="watch")
            try:
                self.build_merge(path)
            finally:
                self.config(cursor="")
            return path
        if mode in ("rotate", "remove"):
            if not self.pg_ready():
                return None
            path = self._clip_path(self.pg_prefix())
            self.pg_build(path)
            return path
        if mode == "edit":
            if not self.edocs:
                messagebox.showinfo("Copy PDF", "Open a PDF first.")
                return None
            path = self._clip_path(os.path.splitext(self.edocs[0].name)[0] + "_edited")
            self._ed_write(path)
            return path
        if mode == "sig":
            rep = self.current_report()
            if rep is None:
                return None
            if rep.needs_password or rep.error or not (rep.sigs or rep.encrypted):
                return rep.path                         # nothing to unlock or stamp: the file itself
            path = self._clip_path(os.path.splitext(rep.name)[0] + "_verified")
            return path if self.make_copy(rep, path) else None
        return None

    def copy_preview_pdf(self):
        try:
            path = self.preview_pdf_file()
            if not path:
                return
            set_clipboard_files(self, [path])
            self.set_status(f"PDF copied ({os.path.basename(path)}) — press Ctrl+V in a folder, WhatsApp, e-mail …")
        except Exception as exc:
            messagebox.showerror("Could not copy the PDF", f"{type(exc).__name__}: {exc}")