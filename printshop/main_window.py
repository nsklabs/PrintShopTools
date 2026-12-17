"""The main application window: tabs, lists, preview panel and shared actions."""
from printshop.config import (
    A4_H, A4_W, ACCENT, ACCENT_H, BG, BORDER, BaseTk, CARD_BG, DANGER, DND_FILES,
    FONT, GHOST, GHOST_H, HAS_DND, IMG_EXTS, Image, ImageGrab, ImageTk, LAYOUTS,
    MARGINS, MUTED, PANEL, RESAMPLE, SIZES, TEXT, ctypes, datetime, filedialog,
    messagebox, os, subprocess, sys, tempfile, tk, ttk,
)
from printshop.drag_reorder import DragReorderMixin
from printshop.features.edit_pdf import EditPdfMixin
from printshop.features.id_card import (
    ID_CLEAN, IdCardMixin, render_preview_page, write_pdf,
)
from printshop.features.images_to_pdf import (
    ImagesToPdfMixin, PageItem, page_images, render_page_preview, write_pages_pdf,
)
from printshop.features.merge_pdf import MergePdfMixin
from printshop.features.page_tools import PageToolsMixin
from printshop.features.pdf_cleanup import (
    CLEAN_MODES, CleanPage, PdfCleanupMixin, adjust_levels, enhance_page,
)
from printshop.features.remove_pages import RemovePagesMixin
from printshop.features.rotate_pdf import RotatePdfMixin
from printshop.features.signature import SignatureMixin, load_copy_libs, load_sig_libs
from printshop.utils import flat_button, normalize, open_file
from printshop.features import signature
from printshop.features.ai_assistant import AIAssistantMixin
from printshop.features.clipboard_copy import ClipboardMixin
from printshop.features.passport_photos import (
    PP_MARGINS, PassportMixin, passport_preview_page, write_passport_pdf,
)


def main():
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    App().mainloop()


class App(ClipboardMixin, AIAssistantMixin, PassportMixin, IdCardMixin, ImagesToPdfMixin, PageToolsMixin, RotatePdfMixin, RemovePagesMixin, MergePdfMixin, EditPdfMixin, PdfCleanupMixin, SignatureMixin, DragReorderMixin, BaseTk):
    def __init__(self):
        super().__init__()
        self.title("ID Card Printer")
        self.geometry("1180x780")
        self.minsize(1000, 660)
        self.report_callback_exception = self._on_tk_error
        try:                                     # always start maximised (full window)
            self.state("zoomed")
        except Exception:
            try:
                self.attributes("-zoomed", True)
            except Exception:
                pass
        self.after(50, self._maximise)
        self.configure(bg=BG)

        self.mode = "id"
        self.items = []        # ID-card mode
        self.ppitems = []      # Passport Photos mode
        self.aiitems = []      # AI Assistant mode
        self.pitems = []       # Images -> PDF mode
        self.reports = []      # Signature Verification mode
        self.cleans = []       # PDF Clean Up mode
        self.edocs = []        # Edit PDF mode (at most one document)
        self.mdocs = []        # Merge PDF mode
        self.rdocs = []        # Rotate PDF mode (at most one document)
        self.xdocs = []        # Remove Pages mode (at most one document)
        self._pcards = {}      # page cards of Rotate / Remove
        self._fill_token = None
        self._mprev = None     # cached first-page picture for the Merge preview
        self._drag = None      # list drag-and-drop state
        self._drag_rows = []
        self.ed_geo = None
        self._ed_img = None
        self.passwords = {}    # PDF passwords, kept in memory only
        self.thumbs = []
        self.sel = 0           # selected page in Images -> PDF mode
        self.page_index = 0    # preview page in ID-card mode
        self.preview_photo = None
        self._pv_job = None

        self.layout_var = tk.StringVar(value=list(LAYOUTS)[0])
        self.size_var = tk.StringVar(value="150%")
        self.cut_var = tk.BooleanVar(value=True)
        self.review_var = tk.BooleanVar(value=True)
        self.margin_var = tk.StringVar(value=list(MARGINS)[1])
        self.trim_var = tk.BooleanVar(value=True)
        self.clean_filter_var = tk.StringVar(value=list(CLEAN_MODES)[0])
        self.clean_crop_var = tk.BooleanVar(value=True)
        self.clean_compare_var = tk.BooleanVar(value=False)
        self.clean_bright_var = tk.IntVar(value=0)
        self.clean_contrast_var = tk.IntVar(value=0)
        self.id_clean_var = tk.StringVar(value=list(ID_CLEAN)[0])
        self.pp_copies_var = tk.StringVar(value="4")
        self.pp_margin_var = tk.StringVar(value=list(PP_MARGINS)[0])
        self.pp_cut_var = tk.BooleanVar(value=True)
        self.edit_tool_var = tk.StringVar(value="text")
        self.rm_text = tk.StringVar()
        self.edit_size_var = tk.StringVar(value="12")
        self.edit_zoom_var = tk.StringVar(value="Fit page")
        self.online_var = tk.BooleanVar(value=False)
        self.checked_var = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(value="Copy an image (e.g. from WhatsApp) and press Ctrl+V.")
        self.sub_var = tk.StringVar()
        self.list_title = tk.StringVar()

        self.style_widgets()
        self.build_ui()

        for seq in ("<Control-v>", "<Control-V>", "<Command-v>"):
            self.bind_all(seq, self.paste_clipboard)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(seq, self.global_wheel)
        if HAS_DND:
            self.drop_target_register(DND_FILES)
            self.dnd_bind("<<Drop>>", self.on_drop)
        self.set_mode("id")

    # ------------------------------------------------------------- styling
    def style_widgets(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure("TCombobox", fieldbackground=CARD_BG, background=GHOST, foreground=TEXT,
                     arrowcolor=TEXT, bordercolor=BORDER, lightcolor=CARD_BG, darkcolor=CARD_BG,
                     padding=5)
        st.map("TCombobox", fieldbackground=[("readonly", CARD_BG)],
               foreground=[("readonly", TEXT)], selectbackground=[("readonly", CARD_BG)],
               selectforeground=[("readonly", TEXT)])
        st.configure("Vertical.TScrollbar", background=GHOST, troughcolor=PANEL,
                     bordercolor=PANEL, arrowcolor=TEXT)
        self.option_add("*TCombobox*Listbox.background", CARD_BG)
        self.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.option_add("*TCombobox*Listbox.font", (FONT, 10))

    def _layout_tabs(self, e=None):
        """Keep every tab visible: when the window is too narrow the tabs drop onto their own row."""
        try:
            need = self._tl.winfo_reqwidth() + self._modes.winfo_reqwidth() + 30
            wide = self._head.winfo_width() >= need
            if wide != self._tabs_wide:
                self._tabs_wide = wide
                if wide:
                    self._modes.grid_configure(row=0, column=1, columnspan=1, sticky="e", pady=0)
                else:
                    self._modes.grid_configure(row=1, column=0, columnspan=2, sticky="w", pady=(10, 0))
        except Exception:
            pass

    def build_ui(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        # header
        head = tk.Frame(self, bg=BG)
        head.grid(row=0, column=0, sticky="ew", padx=22, pady=(16, 10))
        head.columnconfigure(1, weight=1)
        tl = tk.Frame(head, bg=BG)
        tl.grid(row=0, column=0, sticky="w")
        tk.Frame(tl, bg=ACCENT, width=5, height=44).pack(side="left", padx=(0, 12))
        box = tk.Frame(tl, bg=BG)
        box.pack(side="left")
        tk.Label(box, text="ID Card Printer", bg=BG, fg=TEXT,
                 font=(FONT, 20, "bold")).pack(anchor="w")
        tk.Label(box, textvariable=self.sub_var, bg=BG, fg=MUTED, font=(FONT, 10)).pack(anchor="w")
        modes = tk.Frame(head, bg=BG)
        modes.grid(row=0, column=1, sticky="e")
        self._head, self._tl, self._modes, self._tabs_wide = head, tl, modes, True
        head.bind("<Configure>", self._layout_tabs)
        self.mode_btns = {}
        for key, label in (("id", "🪪  ID Card Printer"), ("pdf", "🖼  Images → PDF"),
                           ("sig", "🔏  Signature Verification"), ("clean", "🧹  PDF Clean Up"), ("edit", "✏️  Edit PDF"),
                           ("passport", "🛂  Passport Photos"), ("ai", "🤖  AI"), ("merge", "🔗  Merge PDF"), ("rotate", "🔄  Rotate PDF"), ("remove", "🗑  Remove Pages")):
            b = tk.Button(modes, text=label, command=lambda k=key: self.set_mode(k), relief="flat",
                          bd=0, cursor="hand2", padx=12, pady=9, font=(FONT, 10, "bold"))
            b.pack(side="left", padx=(6, 0))
            self.mode_btns[key] = b

        # body
        body = tk.Frame(self, bg=BG)
        body.grid(row=1, column=0, sticky="nsew", padx=22)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        left = tk.Frame(body, bg=PANEL, width=470)
        left.grid(row=0, column=0, sticky="ns", padx=(0, 14))
        left.grid_propagate(False)
        left.pack_propagate(False)
        self.build_left(left)

        right = tk.Frame(body, bg=PANEL)
        right.grid(row=0, column=1, sticky="nsew")
        self.build_right(right)

        # footer
        foot = tk.Frame(self, bg=BG)
        foot.grid(row=2, column=0, sticky="ew", padx=22, pady=14)
        tk.Label(foot, textvariable=self.status_var, bg=BG, fg=MUTED,
                 font=(FONT, 10), anchor="w").pack(side="left", fill="x", expand=True)
        self.foot_main = flat_button(foot, "Create PDF & Open  ▶", self.create_and_open,
                                     size=12, padx=26, pady=11)
        self.foot_main.pack(side="right")
        self.foot_alt = flat_button(foot, "Save PDF as…", self.save_as, GHOST, GHOST_H,
                                    padx=18, pady=11)
        self.foot_alt.pack(side="right", padx=(0, 10))
        self.foot_mid = flat_button(foot, "Save verified copy…", self.save_verified_copy, GHOST, GHOST_H,
                                    padx=18, pady=11)

    def build_left(self, left):
        self.drop = tk.Canvas(left, height=104, bg=PANEL, highlightthickness=0, cursor="hand2")
        self.drop.pack(fill="x", padx=14, pady=(14, 8))
        self.drop.bind("<Configure>", self.draw_drop)
        self.drop.bind("<Button-1>", self.paste_clipboard)

        row = tk.Frame(left, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 10))
        flat_button(row, "📋  Paste", self.paste_clipboard).pack(side="left")
        self.add_btn = flat_button(row, "📁  Add images", self.add_files, GHOST, GHOST_H)
        self.add_btn.pack(side="left", padx=8)
        flat_button(row, "Clear all", self.clear_all, GHOST, DANGER).pack(side="right")

        self.left_opts = tk.Frame(left, bg=PANEL)
        self.left_opts.pack(fill="x", padx=12, pady=(0, 6))
        self.review_cb = tk.Checkbutton(
            self.left_opts, text="Review crop after adding (recommended)", variable=self.review_var,
            bg=PANEL, fg=TEXT, selectcolor=CARD_BG, activebackground=PANEL, activeforeground=TEXT,
            font=(FONT, 10), bd=0, highlightthickness=0)
        self.pdf_hint = tk.Label(
            self.left_opts, text="Each image = one page. Portrait images make portrait pages,\n"
                                 "landscape images make landscape pages.",
            bg=PANEL, fg=MUTED, font=(FONT, 9), justify="left")
        self.sig_hint = tk.Label(
            self.left_opts, text="Green ✔ genuine & trusted   •   Yellow ? signer not trusted yet\n"
                                 "Red ✖ altered or invalid", bg=PANEL, fg=MUTED, font=(FONT, 9), justify="left")
        self.clean_hint = tk.Label(
            self.left_opts, text="Add a PDF or a photo of a document (phone photo, WhatsApp scan).\n"
                                 "Shadows, grey background and colour cast are removed.",
            bg=PANEL, fg=MUTED, font=(FONT, 9), justify="left")
        self.edit_hint = tk.Label(self.left_opts, text="", bg=PANEL, fg=MUTED, font=(FONT, 9),
                                  justify="left", wraplength=430)
        self.merge_hint = tk.Label(
            self.left_opts, text="Add two or more PDFs, then drag them up or down into the order you want.",
            bg=PANEL, fg=MUTED, font=(FONT, 9), justify="left", wraplength=430)
        self.online_cb = tk.Checkbutton(
            self.left_opts, text="Check certificate revocation online (slower)", variable=self.online_var,
            command=self.reverify_all, bg=PANEL, fg=TEXT, selectcolor=CARD_BG, activebackground=PANEL,
            activeforeground=TEXT, font=(FONT, 10), bd=0, highlightthickness=0)
        self.checked_cb = tk.Checkbutton(
            self.left_opts, text="Add small “checked by this app” line to the copy", variable=self.checked_var,
            bg=PANEL, fg=TEXT, selectcolor=CARD_BG, activebackground=PANEL,
            activeforeground=TEXT, font=(FONT, 10), bd=0, highlightthickness=0)
        self.trusted_btn = flat_button(self.left_opts, "🔐  Trusted certificates…", self.manage_trust,
                                       GHOST, GHOST_H, size=9, padx=10, pady=4)

        tk.Label(left, textvariable=self.list_title, bg=PANEL, fg=MUTED,
                 font=(FONT, 9, "bold")).pack(anchor="w", padx=16)

        wrap = tk.Frame(left, bg=PANEL)
        wrap.pack(fill="both", expand=True, padx=(8, 4), pady=(4, 10))
        self.lcanvas = tk.Canvas(wrap, bg=PANEL, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.lcanvas.yview)
        self.lcanvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.lcanvas.pack(side="left", fill="both", expand=True)
        self.linner = tk.Frame(self.lcanvas, bg=PANEL)
        self.lwin = self.lcanvas.create_window((0, 0), window=self.linner, anchor="nw")
        self.linner.bind("<Configure>",
                         lambda e: self.lcanvas.configure(scrollregion=self.lcanvas.bbox("all")))
        self.lcanvas.bind("<Configure>", lambda e: self.lcanvas.itemconfig(self.lwin, width=e.width))

    def build_right(self, right):
        self.opts_holder = tk.Frame(right, bg=PANEL)
        self.opts_holder.pack(fill="x", padx=14, pady=(14, 6))

        def lab(parent, t):
            return tk.Label(parent, text=t, bg=PANEL, fg=MUTED, font=(FONT, 9, "bold"))

        # ID-card options
        self.id_opts = tk.Frame(self.opts_holder, bg=PANEL)
        lab(self.id_opts, "LAYOUT").grid(row=0, column=0, sticky="w")
        lab(self.id_opts, "SIZE").grid(row=0, column=1, sticky="w", padx=(12, 0))
        cb1 = ttk.Combobox(self.id_opts, textvariable=self.layout_var, values=list(LAYOUTS),
                           state="readonly", width=28, font=(FONT, 10))
        cb2 = ttk.Combobox(self.id_opts, textvariable=self.size_var, values=list(SIZES),
                           state="readonly", width=18, font=(FONT, 10))
        cb1.grid(row=1, column=0, sticky="w")
        cb2.grid(row=1, column=1, sticky="w", padx=(12, 0))
        for cb in (cb1, cb2):
            cb.bind("<<ComboboxSelected>>", lambda e: self.refresh_preview())
        tk.Checkbutton(self.id_opts, text="Cut-line border", variable=self.cut_var,
                       command=self.refresh_preview, bg=PANEL, fg=TEXT, selectcolor=CARD_BG,
                       activebackground=PANEL, activeforeground=TEXT, font=(FONT, 10),
                       bd=0, highlightthickness=0).grid(row=1, column=2, padx=(14, 0))

        lab(self.id_opts, "CLEAN UP").grid(row=2, column=0, sticky="w", pady=(8, 0))
        cb_c = ttk.Combobox(self.id_opts, textvariable=self.id_clean_var, values=list(ID_CLEAN),
                            state="readonly", width=28, font=(FONT, 10))
        cb_c.grid(row=3, column=0, sticky="w")
        cb_c.bind("<<ComboboxSelected>>", lambda e: self.refresh_preview())
        lab(self.id_opts, "Removes shadows & dirty background").grid(row=3, column=1, columnspan=2, sticky="w",
                                                                     padx=(12, 0))

        # Images -> PDF options
        self.pdf_opts = tk.Frame(self.opts_holder, bg=PANEL)
        lab(self.pdf_opts, "PAGE MARGIN").grid(row=0, column=0, sticky="w")
        cb3 = ttk.Combobox(self.pdf_opts, textvariable=self.margin_var, values=list(MARGINS),
                           state="readonly", width=26, font=(FONT, 10))
        cb3.grid(row=1, column=0, sticky="w")
        cb3.bind("<<ComboboxSelected>>", lambda e: self.refresh_preview())
        tk.Checkbutton(self.pdf_opts, text="Trim white border of the picture", variable=self.trim_var,
                       command=self.on_trim_changed, bg=PANEL, fg=TEXT, selectcolor=CARD_BG,
                       activebackground=PANEL, activeforeground=TEXT, font=(FONT, 10), bd=0,
                       highlightthickness=0).grid(row=1, column=1, padx=(14, 0), sticky="w")
        tk.Label(self.pdf_opts, text="Page size: A4  •  orientation follows each image",
                 bg=PANEL, fg=MUTED, font=(FONT, 9)).grid(row=2, column=0, columnspan=2, sticky="w")

        # Signature Verification options
        self.sig_opts = tk.Frame(self.opts_holder, bg=PANEL)
        lab(self.sig_opts, "WHAT IS CHECKED").grid(row=0, column=0, sticky="w")
        tk.Label(self.sig_opts, text="Signature integrity  •  who signed  •  is the signer trusted  •  "
                                     "changes made after signing", bg=PANEL, fg=MUTED,
                 font=(FONT, 9)).grid(row=1, column=0, sticky="w")

        # PDF Clean Up options
        self.clean_opts = tk.Frame(self.opts_holder, bg=PANEL)
        lab(self.clean_opts, "FILTER").grid(row=0, column=0, sticky="w")
        cb4 = ttk.Combobox(self.clean_opts, textvariable=self.clean_filter_var, values=list(CLEAN_MODES),
                           state="readonly", width=30, font=(FONT, 10))
        cb4.grid(row=1, column=0, sticky="w")
        cb4.bind("<<ComboboxSelected>>", lambda e: self.refresh_preview())
        for col, (txt, var) in enumerate((("Crop & straighten page edges", self.clean_crop_var),
                                          ("Compare with original", self.clean_compare_var)), 1):
            tk.Checkbutton(self.clean_opts, text=txt, variable=var, command=self.refresh_preview,
                           bg=PANEL, fg=TEXT, selectcolor=CARD_BG, activebackground=PANEL,
                           activeforeground=TEXT, font=(FONT, 10), bd=0,
                           highlightthickness=0).grid(row=1, column=col, padx=(14, 0), sticky="w")

        # Passport Photos options
        self.build_passport_options(lab)

        # Merge PDF options
        self.merge_opts = tk.Frame(self.opts_holder, bg=PANEL)
        lab(self.merge_opts, "MERGE ORDER").grid(row=0, column=0, sticky="w")
        tk.Label(self.merge_opts, text="Grab a file in the list and drag it up or down.  The merged PDF follows the "
                                       "list from top to bottom.", bg=PANEL, fg=MUTED,
                 font=(FONT, 9)).grid(row=1, column=0, sticky="w")

        # Rotate PDF options
        self.rot_opts = tk.Frame(self.opts_holder, bg=PANEL)
        lab(self.rot_opts, "ROTATE ALL PAGES").grid(row=0, column=0, columnspan=4, sticky="w")
        for col, (txt, deg) in enumerate((("⟲  Left 90°", -90), ("⟳  Right 90°", 90), ("↻  Upside down 180°", 180))):
            flat_button(self.rot_opts, txt, lambda d=deg: self.pg_rotate_all(d), GHOST, GHOST_H, size=10, padx=12,
                        pady=6).grid(row=1, column=col, padx=(0, 6), pady=(0, 4), sticky="w")
        flat_button(self.rot_opts, "↺  Reset", lambda: self.pg_rotate_all(None), GHOST, DANGER, size=10, padx=12,
                    pady=6).grid(row=1, column=3, pady=(0, 4), sticky="w")
        tk.Label(self.rot_opts, text="To turn just one page use the buttons on its card.  "
                                     "Password-protected PDFs ask for the password first and the saved copy has no password.",
                 bg=PANEL, fg=MUTED, font=(FONT, 9), justify="left", wraplength=620).grid(
            row=2, column=0, columnspan=4, sticky="w")

        # Remove Pages options
        self.rm_opts = tk.Frame(self.opts_holder, bg=PANEL)
        lab(self.rm_opts, "PAGES TO REMOVE").grid(row=0, column=0, columnspan=5, sticky="w")
        tk.Entry(self.rm_opts, textvariable=self.rm_text, width=24, bg=CARD_BG, fg=TEXT, insertbackground=TEXT,
                 relief="flat", font=(FONT, 11)).grid(row=1, column=0, ipady=5, sticky="w")
        flat_button(self.rm_opts, "Mark these pages", self.pg_mark_text, ACCENT, ACCENT_H, size=10, padx=12,
                    pady=5).grid(row=1, column=1, padx=(8, 6), sticky="w")
        flat_button(self.rm_opts, "Odd", lambda: self.pg_mark_parity(1), GHOST, GHOST_H, size=10, padx=10,
                    pady=5).grid(row=1, column=2, padx=(0, 6))
        flat_button(self.rm_opts, "Even", lambda: self.pg_mark_parity(0), GHOST, GHOST_H, size=10, padx=10,
                    pady=5).grid(row=1, column=3, padx=(0, 6))
        flat_button(self.rm_opts, "Clear marks", self.pg_clear_marks, GHOST, DANGER, size=10, padx=10,
                    pady=5).grid(row=1, column=4)
        tk.Label(self.rm_opts, text="Type page numbers like  1, 3, 5-8  or press “✕ Remove page” on a card.  "
                                    "Marked pages are shown in red.", bg=PANEL, fg=MUTED, font=(FONT, 9),
                 justify="left", wraplength=620).grid(row=2, column=0, columnspan=5, sticky="w", pady=(4, 0))

        # Edit PDF options
        self.edit_opts = tk.Frame(self.opts_holder, bg=PANEL)
        lab(self.edit_opts, "TOOL").grid(row=0, column=0, columnspan=2, sticky="w")
        for n, (val, txt) in enumerate((("text", "✎  Edit text"), ("add", "＋  Add text"),
                                        ("white", "▭  White-out"), ("image", "🖼  Image / signature"))):
            tk.Radiobutton(self.edit_opts, text=txt, value=val, variable=self.edit_tool_var, indicatoron=False,
                           command=self.ed_tool_changed, bg=GHOST, fg=TEXT, selectcolor=ACCENT,
                           activebackground=GHOST_H, activeforeground="white", bd=0, relief="flat",
                           highlightthickness=0, padx=10, pady=6, width=19, anchor="w",
                           font=(FONT, 10, "bold")).grid(row=1 + n // 2, column=n % 2, padx=(0, 6), pady=(0, 6),
                                                          sticky="w")
        row3 = tk.Frame(self.edit_opts, bg=PANEL)
        row3.grid(row=3, column=0, columnspan=2, sticky="w")
        tk.Label(row3, text="Zoom", bg=PANEL, fg=MUTED, font=(FONT, 10)).pack(side="left")
        zc = ttk.Combobox(row3, textvariable=self.edit_zoom_var, state="readonly", width=10, font=(FONT, 10),
                          values=["Fit page", "100%", "150%", "200%", "300%"])
        zc.pack(side="left", padx=(6, 10))
        zc.bind("<<ComboboxSelected>>", lambda e: self.refresh_preview())
        flat_button(row3, "↶ Undo", self.ed_undo, GHOST, GHOST_H, size=9, padx=10, pady=4).pack(side="left", padx=(0, 6))
        flat_button(row3, "Reset all", self.ed_reset, GHOST, DANGER, size=9, padx=10, pady=4).pack(side="left")

        for r_, (txt, var) in enumerate((("Brightness", self.clean_bright_var), ("Contrast", self.clean_contrast_var))):
            tk.Label(self.clean_opts, text=txt, bg=PANEL, fg=MUTED, font=(FONT, 10)).grid(
                row=2 + r_, column=0, sticky="w", pady=(6, 0))
            sc_ = tk.Scale(self.clean_opts, from_=-50, to=50, orient="horizontal", variable=var, length=260,
                           showvalue=True, bg=PANEL, fg=TEXT, troughcolor=CARD_BG, highlightthickness=0, bd=0,
                           activebackground=ACCENT, font=(FONT, 9))
            sc_.grid(row=2 + r_, column=1, columnspan=2, sticky="w", padx=(10, 0))
            sc_.bind("<ButtonRelease-1>", lambda e: self.refresh_preview())
        flat_button(self.clean_opts, "Reset sliders", lambda: (self.clean_bright_var.set(0),
                                                               self.clean_contrast_var.set(0),
                                                               self.refresh_preview()),
                    GHOST, GHOST_H, size=9, padx=10, pady=3).grid(row=4, column=0, sticky="w", pady=(6, 0))

        self.build_ai_panel(right)

        self.pv = tk.Canvas(right, bg="#0b1220", highlightthickness=0)
        self.pv.pack(fill="both", expand=True, padx=14, pady=6)
        self.pv.bind("<Configure>", self.on_pv_configure)
        self.pv.bind("<Button-1>", self.ed_press)
        self.pv.bind("<B1-Motion>", self.ed_drag)
        self.pv.bind("<ButtonRelease-1>", self.ed_release)
        self.pv.bind("<Motion>", self.ed_hover)
        self.pv.bind("<ButtonPress-3>", lambda e: self.mode == "edit" and self.pv.scan_mark(e.x, e.y))
        self.pv.bind("<B3-Motion>", lambda e: self.mode == "edit" and self.pv.scan_dragto(e.x, e.y, gain=1))
        self.build_preview_menu()          # after the bindings above, so it adds to them
        self.bind_all("<Control-z>", lambda e: self.mode == "edit" and self.ed_undo())

        nav = tk.Frame(right, bg=PANEL)
        self.nav = nav
        nav.pack(pady=(0, 12))
        flat_button(nav, "◀", lambda: self.change_page(-1), GHOST, GHOST_H,
                    padx=10, pady=3).pack(side="left")
        self.page_lbl = tk.Label(nav, text="Page 1 / 1", bg=PANEL, fg=MUTED,
                                 font=(FONT, 10), width=26)
        self.page_lbl.pack(side="left")
        flat_button(nav, "▶", lambda: self.change_page(1), GHOST, GHOST_H,
                    padx=10, pady=3).pack(side="left")

        # Signature Verification results (shown instead of the page preview)
        self.sig_panel = tk.Frame(right, bg=PANEL)
        self.sig_head = tk.Frame(self.sig_panel, bg=PANEL)
        self.sig_head.pack(fill="x", pady=(0, 10))
        wrapf = tk.Frame(self.sig_panel, bg=PANEL)
        wrapf.pack(fill="both", expand=True)
        self.sig_cv = tk.Canvas(wrapf, bg=PANEL, highlightthickness=0)
        sb = ttk.Scrollbar(wrapf, orient="vertical", command=self.sig_cv.yview)
        self.sig_cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.sig_cv.pack(side="left", fill="both", expand=True)
        self.sig_inner = tk.Frame(self.sig_cv, bg=PANEL)
        self.sig_win = self.sig_cv.create_window((0, 0), window=self.sig_inner, anchor="nw")
        self.sig_inner.bind("<Configure>", lambda e: self.sig_cv.configure(scrollregion=self.sig_cv.bbox("all")))
        self.sig_cv.bind("<Configure>", lambda e: self.sig_cv.itemconfig(self.sig_win, width=e.width))

    # ------------------------------------------------------------ mode switch
    def _on_tk_error(self, exc, val, tb):
        """Never fail silently: show what went wrong and keep the app running."""
        import traceback
        text = "".join(traceback.format_exception(exc, val, tb))
        try:
            folder = os.path.join(os.path.expanduser("~"), ".idcardprinter")
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "error.log"), "a", encoding="utf-8") as fh:
                fh.write(f"\n--- {datetime.datetime.now():%Y-%m-%d %H:%M:%S}\n{text}")
        except Exception:
            pass
        try:
            self.set_status(f"Something went wrong: {val}")
            if getattr(self, "_last_err", None) != str(val):
                self._last_err = str(val)
                messagebox.showerror("Something went wrong",
                                     f"{type(val).__name__}: {val}\n\n(details saved to ~/.idcardprinter/error.log)")
        except Exception:
            pass

    def _maximise(self):
        try:
            self.state("zoomed")
        except Exception:
            pass

    def set_mode(self, mode):
        self.mode = mode
        for k, b in self.mode_btns.items():
            on = k == mode
            b.config(bg=ACCENT if on else GHOST, fg="white",
                     activebackground=ACCENT_H if on else GHOST_H, activeforeground="white")
        for w in (self.id_opts, self.pdf_opts, self.sig_opts, self.clean_opts, self.clean_hint, self.edit_opts, self.edit_hint,
                  self.merge_opts, self.merge_hint, self.rot_opts, self.rm_opts, self.pp_opts, self.ai_panel,
                  self.review_cb, self.pdf_hint,
                  self.sig_hint, self.online_cb, self.checked_cb, self.trusted_btn, self.foot_mid):
            w.pack_forget()
        for w in (self.pv, self.nav, self.sig_panel):
            w.pack_forget()
        if mode == "sig":
            self.sig_panel.pack(fill="both", expand=True, padx=14, pady=(6, 12))
        else:
            if mode == "ai":
                self.ai_panel.pack(side="bottom", fill="x", padx=14, pady=(0, 12))
            self.pv.pack(fill="both", expand=True, padx=14, pady=6)
            if mode != "ai":
                self.nav.pack(pady=(0, 12))

        if mode == "id":
            self.id_opts.pack(anchor="w")
            self.review_cb.pack(anchor="w")
            self.sub_var.set("Paste or add ID photos  →  auto-crop  →  one print-ready A4 page")
            self.list_title.set("YOUR CARDS")
            self.title("ID Card Printer")
            self.add_btn.config(text="📁  Add images")
            self.foot_main.config(text="Create PDF & Open  ▶", command=self.create_and_open)
            self.foot_alt.config(text="Save PDF as…", command=self.save_as)
            self.set_status("Copy an image (e.g. from WhatsApp) and press Ctrl+V.")
        elif mode == "pdf":
            self.pdf_opts.pack(anchor="w")
            self.pdf_hint.pack(anchor="w")
            self.sub_var.set("Paste or add images  →  one PDF page per image  →  crop & rotate each page")
            self.list_title.set("YOUR PAGES  •  drag a card up or down to reorder")
            self.title("Images → PDF")
            self.add_btn.config(text="📁  Add images")
            self.foot_main.config(text="Create PDF & Open  ▶", command=self.create_and_open)
            self.foot_alt.config(text="Save PDF as…", command=self.save_as)
            self.set_status("Copy an image (e.g. from WhatsApp) and press Ctrl+V.")
        elif mode == "passport":
            self.pp_opts.pack(anchor="w")
            self.sub_var.set("Add a passport photo  →  fitted to 3.5 × 4.5 cm  →  4 to 20 copies on an A4 sheet")
            self.list_title.set("YOUR PHOTOS  •  drag a card up or down to reorder")
            self.title("Passport Photos")
            self.add_btn.config(text="📁  Add photos")
            self.foot_main.config(text="Create PDF & Open  ▶", command=self.create_and_open)
            self.foot_alt.config(text="Save PDF as…", command=self.save_as)
            self.set_status("Copy a passport photo and press Ctrl+V.")
        elif mode == "ai":
            self.sub_var.set("Chat with the AI  →  enhance quality, change background colour, passport size  →  print")
            self.list_title.set("YOUR PHOTOS  •  click a photo to work on it")
            self.title("AI Assistant")
            self.add_btn.config(text="📁  Add photos")
            self.foot_main.config(text="Send to Passport sheet  ▶", command=self.ai_send_passport)
            self.foot_alt.config(text="Save photo as…", command=self.ai_save_image)
            self.set_status("Add a photo, then type what you want, e.g. “make the background blue”.")
            self.ai_greet()
        elif mode == "edit":
            self.edit_opts.pack(anchor="w")
            self.edit_hint.pack(anchor="w", pady=(4, 0))
            self.ed_tool_changed()
            self.sub_var.set("Open a PDF  →  click text to change it, add text, white-out or place a signature")
            self.list_title.set("YOUR PDF")
            self.title("Edit PDF")
            self.add_btn.config(text="📁  Open PDF")
            self.foot_main.config(text="Save & Open  ▶", command=self.edit_save_open)
            self.foot_alt.config(text="Save PDF as…", command=self.edit_save_as)
            self.set_status("Open a PDF (or press Ctrl+V after copying one in File Explorer).")
        elif mode == "merge":
            self.merge_opts.pack(anchor="w")
            self.merge_hint.pack(anchor="w", pady=(4, 0))
            self.sub_var.set("Add several PDFs  →  drag them into order  →  one merged PDF")
            self.list_title.set("YOUR PDFs  •  drag up or down to reorder")
            self.title("Merge PDF")
            self.add_btn.config(text="📁  Add PDFs")
            self.foot_main.config(text="Merge & Open  ▶", command=self.merge_open)
            self.foot_alt.config(text="Save merged PDF as…", command=self.merge_save_as)
            self.set_status("Add two or more PDFs (or press Ctrl+V after copying them in File Explorer).")
        elif mode == "rotate":
            self.rot_opts.pack(anchor="w")
            self.sub_var.set("Open a PDF  →  turn pages left, right or upside down  →  save")
            self.list_title.set("PAGES  •  click a card to preview it")
            self.title("Rotate PDF")
            self.add_btn.config(text="📁  Open PDF")
            self.foot_main.config(text="Rotate & Open  ▶", command=self.pg_open)
            self.foot_alt.config(text="Save rotated PDF as…", command=self.pg_save_as)
            self.set_status("Open a PDF (a password is asked first if it has one).")
        elif mode == "remove":
            self.rm_opts.pack(anchor="w")
            self.sub_var.set("Open a PDF  →  mark the pages you don't want  →  save without them")
            self.list_title.set("PAGES  •  press ✕ Remove page on the ones to delete")
            self.title("Remove Pages")
            self.add_btn.config(text="📁  Open PDF")
            self.foot_main.config(text="Remove & Open  ▶", command=self.pg_open)
            self.foot_alt.config(text="Save PDF as…", command=self.pg_save_as)
            self.set_status("Open a PDF (a password is asked first if it has one).")
        elif mode == "clean":
            self.clean_opts.pack(anchor="w")
            self.clean_hint.pack(anchor="w")
            self.sub_var.set("Clean up photographed documents  →  remove shadows & dark background  →  crisp PDF")
            self.list_title.set("YOUR PAGES  •  drag a card to reorder")
            self.title("PDF Clean Up")
            self.add_btn.config(text="📁  Add PDFs / photos")
            self.foot_main.config(text="Clean & Open  ▶", command=self.create_and_open)
            self.foot_alt.config(text="Save cleaned PDF as…", command=self.save_as)
            self.set_status("Add a PDF or photo of a document, then press Clean & Open.")
        else:
            self.sig_opts.pack(anchor="w")
            self.sig_hint.pack(anchor="w", pady=(0, 4))
            self.online_cb.pack(anchor="w")
            self.checked_cb.pack(anchor="w")
            self.trusted_btn.pack(anchor="w", padx=4, pady=(4, 0))
            self.sub_var.set("Check digital signatures in PDFs, the way Adobe Acrobat does")
            self.list_title.set("YOUR DOCUMENTS")
            self.title("Signature Verification")
            self.add_btn.config(text="📁  Add PDFs")
            self.foot_main.config(text="Open PDF  ▶", command=self.open_selected_pdf)
            self.foot_alt.config(text="Save report…", command=self.save_report)
            self.foot_mid.pack(side="right", padx=(0, 10))
            self.set_status("Add a signed PDF to verify it." if signature.HAS_SIG else
                            "Signature checking needs the pyhanko package — add a PDF and click “Install pyhanko now”.")
        self.draw_drop()
        self.update_all()

    def draw_drop(self, e=None):
        c = self.drop
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        c.create_rectangle(2, 2, w - 2, h - 2, outline=ACCENT, dash=(6, 5), width=2)
        if self.mode == "sig":
            head = "Press  Ctrl + V  to paste a signed PDF"
            hint = "Copy the file in File Explorer first, or use Add PDFs"
        elif self.mode == "edit":
            head = "Press  Ctrl + V  to paste a PDF"
            hint = "Copy the file in File Explorer, or use Open PDF"
        elif self.mode == "merge":
            head = "Press  Ctrl + V  to paste PDFs"
            hint = "Copy PDFs in File Explorer, or use Add PDFs"
        elif self.mode in ("rotate", "remove"):
            head = "Press  Ctrl + V  to paste a PDF"
            hint = "Copy the file in File Explorer, or use Open PDF"
        elif self.mode == "clean":
            head = "Press  Ctrl + V  to paste a PDF or photo"
            hint = "Copy a PDF in File Explorer, or a picture from WhatsApp"
        else:
            head = "Press  Ctrl + V  to paste an image"
            hint = "Copied from WhatsApp, browser or file explorer"
        if HAS_DND:
            hint += " — or drop files here"
        c.create_text(w / 2, h / 2 - 12, text=head, fill=TEXT, font=(FONT, 13, "bold"))
        c.create_text(w / 2, h / 2 + 14, text=hint, fill=MUTED, font=(FONT, 9))

    def global_wheel(self, e):
        """Scroll whichever list (left cards / signature results) is under the mouse."""
        try:
            w = self.winfo_containing(e.x_root, e.y_root)
        except Exception:
            return
        num = getattr(e, "num", 0)
        d = -1 if (num == 4 or (num != 5 and getattr(e, "delta", 0) > 0)) else 1
        while w is not None:
            if w is self.lcanvas:
                self.lcanvas.yview_scroll(d, "units")
                return
            if w is self.pv and self.mode == "edit":
                if getattr(e, "state", 0) & 0x1:
                    self.pv.xview_scroll(d * 3, "units")
                else:
                    self.pv.yview_scroll(d * 3, "units")
                return
            if w is self.sig_cv:
                self.sig_cv.yview_scroll(d, "units")
                return
            w = getattr(w, "master", None)

    # --------------------------------------------------------- adding images
    def set_status(self, msg):
        self.status_var.set(msg)
        self.update_idletasks()

    def current_list(self):
        return {"id": self.items, "passport": self.ppitems, "ai": self.aiitems, "pdf": self.pitems, "sig": self.reports, "clean": self.cleans,
                "edit": self.edocs, "merge": self.mdocs, "rotate": self.rdocs,
                "remove": self.xdocs}[self.mode]

    def ingest(self, pairs, failed=0):
        if self.mode == "sig":
            self.set_status("Copy a PDF file (Ctrl+C in File Explorer), then press Ctrl+V — or use Add PDFs.")
            return
        if self.mode == "edit":
            self.set_status("Use the “Image / signature” tool to place a picture on the PDF.")
            return
        if self.mode == "merge":
            self.set_status("Copy PDF files (Ctrl+C in File Explorer), then press Ctrl+V — or use Add PDFs.")
            return
        if self.mode in ("rotate", "remove"):
            self.set_status("Copy a PDF file (Ctrl+C in File Explorer), then press Ctrl+V — or use Open PDF.")
            return
        if self.mode == "passport":
            self.passport_ingest(pairs, failed)
            return
        if self.mode == "ai":
            self.ai_ingest(pairs, failed)
            return
        if self.mode == "clean":
            for img, name in pairs:
                self.cleans.append(CleanPage(normalize(img), name))
            if pairs:
                self.sel = len(self.cleans) - 1
            self.update_all()
            self.set_status(f"{len(self.cleans)} page(s) ready — press Clean & Open." if pairs
                            else "No image found to add.")
            return
        if self.mode == "id":
            new, missed = [], 0
            for img, name in pairs:
                it = self.add_image(img, name)
                new.append(it)
                missed += it.status == "none"
            self.update_all()
            self.report(len(new), failed, missed)
            self.review(new)
        else:
            for img, name in pairs:
                self.pitems.append(PageItem(normalize(img), name))
            if pairs:
                self.sel = len(self.pitems) - 1
            self.update_all()
            if pairs:
                self.set_status(f"Added {len(pairs)} image(s). {len(self.pitems)} page(s) in the PDF.")
            else:
                self.set_status("No image found to add.")
            if failed:
                messagebox.showwarning("Some files failed", f"{failed} file(s) could not be opened.")

    def load_paths(self, paths):
        if self.mode == "sig":
            self.load_pdfs(paths)
            return
        if self.mode == "clean":
            self.load_clean(paths)
            return
        if self.mode == "edit":
            self.load_edit(paths)
            return
        if self.mode == "merge":
            self.load_merge(paths)
            return
        if self.mode in ("rotate", "remove"):
            self.load_pagedoc(paths)
            return
        pairs, failed = [], 0
        for p in paths:
            if not str(p).lower().endswith(IMG_EXTS):
                continue
            try:
                with Image.open(p) as im:
                    im.load()
                    pairs.append((normalize(im), os.path.basename(p)))
            except Exception:
                failed += 1
        self.ingest(pairs, failed)

    def paste_clipboard(self, event=None):
        try:
            data = ImageGrab.grabclipboard()
        except Exception as exc:
            self.set_status(f"Clipboard not available: {exc}")
            return
        if isinstance(data, Image.Image):
            self.ingest([(data.copy(), "Pasted image")])
        elif isinstance(data, (list, tuple)) and data:
            self.load_paths(data)
        else:
            try:  # maybe a file path was copied as text
                txt = self.clipboard_get().strip().strip('"')
                if os.path.isfile(txt):
                    self.load_paths([txt])
                    return
            except tk.TclError:
                pass
            self.set_status("No image in the clipboard. Copy an image first, then press Ctrl+V.")

    def add_files(self):
        if self.mode == "sig":
            paths = filedialog.askopenfilenames(
                title="Select signed PDFs", filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")])
        elif self.mode in ("rotate", "remove"):
            paths = filedialog.askopenfilenames(title="Open a PDF",
                                                filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")])
        elif self.mode == "merge":
            paths = filedialog.askopenfilenames(title="Select PDFs to merge",
                                                filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")])
        elif self.mode == "edit":
            paths = filedialog.askopenfilenames(title="Open a PDF to edit",
                                                filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")])
        elif self.mode == "clean":
            paths = filedialog.askopenfilenames(
                title="Select PDFs or photos of documents",
                filetypes=[("PDFs and images", "*.pdf *.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff"),
                           ("All files", "*.*")])
        else:
            paths = filedialog.askopenfilenames(
                title="Select images",
                filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff"), ("All files", "*.*")])
        if paths:
            self.load_paths(paths)

    def on_drop(self, event):
        self.load_paths(self.tk.splitlist(event.data))

    def clear_all(self):
        lst = self.current_list()
        if lst and messagebox.askyesno("Clear all", "Remove everything from the list?"):
            lst.clear()
            self.sel = 0
            self.update_all()
            self.set_status("Cleared.")

    def move(self, it, delta):
        lst = self.current_list()
        i = lst.index(it)
        j = i + delta
        if 0 <= j < len(lst):
            lst[i], lst[j] = lst[j], lst[i]
            if self.mode in ("pdf", "sig", "clean"):
                self.sel = j
            self.update_all()

    def remove(self, it):
        lst = self.current_list()
        lst.remove(it)
        self.sel = max(0, min(self.sel, len(lst) - 1))
        self.update_all()

    def select(self, n):
        self.sel = n
        self.refresh_list()
        self.refresh_preview()

    # --------------------------------------------------------------- views
    def update_all(self):
        if self.mode in ("rotate", "remove"):
            doc = self.pdoc()
            self.sel = max(0, min(self.sel, (doc.n if doc else 1) - 1))
        else:
            self.sel = max(0, min(self.sel, len(self.current_list()) - 1))
        self.refresh_list()
        self.refresh_preview()

    def refresh_list(self):
        y = self.lcanvas.yview()[0]
        for w in self.linner.winfo_children():
            w.destroy()
        self.thumbs = []
        if self._drag and self._drag.get("job"):
            try:
                self.after_cancel(self._drag["job"])
            except Exception:
                pass
        self._drag_rows = []
        self._drag = None
        self._fill_token = None
        self._pcards = {}
        if self.mode == "id":
            self.fill_id_list()
        elif self.mode == "pdf":
            self.fill_pdf_list()
        elif self.mode == "passport":
            self.fill_passport_list()
        elif self.mode == "ai":
            self.fill_ai_list()
        elif self.mode == "clean":
            self.fill_clean_list()
        elif self.mode == "edit":
            self.fill_edit_list()
        elif self.mode == "merge":
            self.fill_merge_list()
        elif self.mode in ("rotate", "remove"):
            self.fill_page_cards()
        else:
            self.fill_sig_list()
        self.after_idle(lambda: self.lcanvas.yview_moveto(y))

    def empty_hint(self, text):
        tk.Label(self.linner, text=text, bg=PANEL, fg=MUTED, font=(FONT, 10), pady=30).pack(fill="x")

    # ----------------------------------------------------------------- Edit PDF
    def ensure_edit_libs(self):
        import importlib
        for attempt in (0, 1):
            try:
                importlib.import_module("pypdf")
                importlib.import_module("pypdfium2")
                return True
            except ImportError:
                if attempt:
                    break
                if not messagebox.askyesno("One more package",
                                           "Editing PDFs needs the 'pypdf' and 'pypdfium2' packages.\n\nInstall them now?"):
                    return False
                if not self.pip_install(["pypdf", "pypdfium2"]):
                    return False
                importlib.invalidate_caches()
        messagebox.showinfo("Restart needed", "Installed. Please close and reopen the app, then try again.")
        return False

    def pip_install(self, packages):
        """pip-install into the Python that runs this app. True on success."""
        self.set_status("Installing " + ", ".join(packages) + " … this can take a minute")
        self.config(cursor="watch")
        self.update()
        try:
            kw = {"creationflags": 0x08000000} if sys.platform.startswith("win") else {}
            proc = subprocess.run([sys.executable, "-m", "pip", "install", *packages],
                                  capture_output=True, text=True, timeout=900, **kw)
            out = (proc.stdout or "") + (proc.stderr or "")
            ok = proc.returncode == 0
        except Exception as exc:
            ok, out = False, str(exc)
        finally:
            self.config(cursor="")
        if not ok:
            messagebox.showerror("Install failed",
                                 "pip could not install the package.\n\nTry this in a terminal:\n"
                                 f'"{sys.executable}" -m pip install {" ".join(packages)}\n\n' + out[-600:])
            self.set_status("Install failed.")
            return False
        load_sig_libs()
        load_copy_libs()
        return True

    def on_pv_configure(self, e):
        if self._pv_job:
            self.after_cancel(self._pv_job)
        self._pv_job = self.after(60, self.refresh_preview)

    def change_page(self, d):
        if self.mode in ("id", "passport"):
            self.page_index += d
            self.refresh_preview()
        elif self.mode == "edit":
            if self.edocs:
                doc = self.edocs[0]
                doc.page = max(0, min(doc.page + d, doc.pages - 1))
                self.refresh_preview()
        elif self.mode in ("rotate", "remove"):
            doc = self.pdoc()
            if doc:
                self.pg_select(max(0, min(self.sel + d, doc.n - 1)), scroll=True)
        else:
            self.sel = max(0, min(self.sel + d, len(self.current_list()) - 1))
            self.refresh_list()
            self.refresh_preview()

    def refresh_preview(self):
        if self.mode == "sig":
            self.refresh_sig_panel()
            return
        if self.mode == "ai":
            self.refresh_ai_preview()
            return
        if self.mode == "clean":
            self.refresh_clean_preview()
            return
        if self.mode == "edit":
            self.refresh_edit_preview()
            return
        if self.mode == "merge":
            self.refresh_merge_preview()
            return
        if self.mode in ("rotate", "remove"):
            self.refresh_pg_preview()
            return
        try:
            self._refresh_preview_main()
        except Exception as exc:
            self.page_lbl.config(text="Preview problem")
            self.draw_preview(Image.new("RGB", (int(A4_W / 25.4 * 80), int(A4_H / 25.4 * 80)), "white"),
                              f"Could not draw the preview:\n{type(exc).__name__}: {exc}")
            raise

    def _refresh_preview_main(self):
        if self.mode == "passport":
            pages = self.passport_pages()
            self.page_index = max(0, min(self.page_index, len(pages) - 1))
            self.page_lbl.config(text=f"Sheet {self.page_index + 1} / {len(pages)}  •  "
                                      f"{len(pages[self.page_index])} photos on this sheet")
            pg = passport_preview_page(pages[self.page_index], dpi=90, border=self.pp_cut_var.get())
            self.draw_preview(pg, None if self.ppitems else "A4 preview appears here")
        elif self.mode == "id":
            pages = self.id_pages()
            self.page_index = max(0, min(self.page_index, len(pages) - 1))
            self.page_lbl.config(text=f"Page {self.page_index + 1} / {len(pages)}")
            pg = render_preview_page(pages[self.page_index], dpi=90, border=self.cut_var.get())
            self.draw_preview(pg, None if self.items else "A4 preview appears here")
        elif self.pitems:
            self.sel = max(0, min(self.sel, len(self.pitems) - 1))
            it = self.pitems[self.sel]
            pg = render_page_preview(page_images([it], self.trim_var.get())[0], MARGINS[self.margin_var.get()], dpi=80)
            self.page_lbl.config(
                text=f"Page {self.sel + 1} / {len(self.pitems)}  •  {'Landscape' if it.landscape else 'Portrait'}")
            self.draw_preview(pg, None)
        else:
            pg = Image.new("RGB", (int(A4_W / 25.4 * 80), int(A4_H / 25.4 * 80)), "white")
            self.page_lbl.config(text="Page 0 / 0")
            self.draw_preview(pg, "Each image becomes one PDF page")

    def draw_preview(self, pg, placeholder):
        self.pv_source = pg                      # kept so the right-click menu can copy it
        cw, ch = max(self.pv.winfo_width(), 50), max(self.pv.winfo_height(), 50)
        pad = 18
        f = min((cw - 2 * pad) / pg.width, (ch - 2 * pad) / pg.height)
        pg = pg.resize((max(1, int(pg.width * f)), max(1, int(pg.height * f))), RESAMPLE)
        self.preview_photo = ImageTk.PhotoImage(pg)
        x, y = (cw - pg.width) // 2, (ch - pg.height) // 2
        self.pv.delete("all")
        self.pv.create_rectangle(x + 5, y + 6, x + pg.width + 5, y + pg.height + 6,
                                 fill="#050a14", outline="")
        self.pv.create_image(x, y, anchor="nw", image=self.preview_photo)
        if placeholder:
            self.pv.create_text(cw / 2, ch / 2, text=placeholder, fill="#64748b", font=(FONT, 12))

    # ----------------------------------------------------------------- PDF
    def build_pdf(self, path):
        if self.mode == "passport":
            write_passport_pdf(path, self.passport_pages(), self.pp_cut_var.get())
        elif self.mode == "id":
            write_pdf(path, self.id_pages(), self.cut_var.get())
        elif self.mode == "clean":
            mode, crop = CLEAN_MODES[self.clean_filter_var.get()], self.clean_crop_var.get()
            pages = []
            self.config(cursor="watch")
            try:
                for n, pg in enumerate(self.cleans, 1):
                    self.set_status(f"Cleaning page {n} / {len(self.cleans)} …")
                    pages.append(adjust_levels(enhance_page(pg.base(), mode, pg.auto_found() if (crop and pg.quad is None) else False),
                                               self.clean_bright_var.get(), self.clean_contrast_var.get()))
                write_pages_pdf(path, pages, 0.0, quality=85)
            finally:
                self.config(cursor="")
        else:
            write_pages_pdf(path, page_images(self.pitems, self.trim_var.get()), MARGINS[self.margin_var.get()])

    def create_and_open(self):
        if not self.current_list():
            messagebox.showinfo("Nothing to print", "Paste or add at least one image first.")
            return
        folder = os.path.join(tempfile.gettempdir(), "IDCardPrinter")
        os.makedirs(folder, exist_ok=True)
        prefix = {"id": "ID", "clean": "Clean", "passport": "Passport"}.get(self.mode, "Images")
        path = os.path.join(folder, f"{prefix}_{datetime.datetime.now():%Y%m%d_%H%M%S}.pdf")
        try:
            self.build_pdf(path)
            open_file(path)
            self.set_status(f"PDF opened in your default viewer  •  {path}")
        except Exception as exc:
            messagebox.showerror("Could not create PDF", str(exc))

    def save_as(self):
        if not self.current_list():
            messagebox.showinfo("Nothing to save", "Paste or add at least one image first.")
            return
        prefix = {"id": "ID", "clean": "Clean", "passport": "Passport"}.get(self.mode, "Images")
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf", filetypes=[("PDF", "*.pdf")],
            initialfile=f"{prefix}_{datetime.datetime.now():%Y%m%d_%H%M}.pdf")
        if path:
            try:
                self.build_pdf(path)
                self.set_status(f"Saved: {path}")
            except Exception as exc:
                messagebox.showerror("Could not save PDF", str(exc))