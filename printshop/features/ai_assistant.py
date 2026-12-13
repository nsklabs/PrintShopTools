"""AI Assistant tab: a chat box that edits photos (enhance, background colour, passport crop ...)."""
import queue
import threading

from printshop.config import (
    IMG_EXTS, os, ACCENT, ACCENT_H, BG, BORDER, CARD_BG, DANGER, FONT, GHOST, GHOST_H, Image, ImageTk, MUTED,
    OK, PANEL, RESAMPLE, TEXT, WARN, filedialog, messagebox, tk, ttk,
)
from printshop.features.ai_tools import (
    CONTROL, HELP, IMAGE_OPS, LABELS, PROVIDERS, apply_op, load_config, plan, save_config,
)
from printshop.features.images_to_pdf import PageItem
from printshop.utils import center_window, flat_button, normalize


class AISettingsDialog(tk.Toplevel):
    """Choose the AI service and paste the key (stored only on this computer)."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("AI settings")
        self.configure(bg=BG)
        self.transient(app)
        self.resizable(False, False)
        cfg = app.ai_cfg
        self.prov = tk.StringVar(value=cfg.get("provider") if cfg.get("provider") in PROVIDERS else list(PROVIDERS)[0])
        self.key = tk.StringVar(value=cfg.get("api_key", ""))
        self.model = tk.StringVar(value=cfg.get("model", ""))
        self.base = tk.StringVar(value=cfg.get("base_url", ""))

        def lab(t):
            return tk.Label(self, text=t, bg=BG, fg=MUTED, font=(FONT, 9, "bold"))

        pad = {"padx": 20, "sticky": "w"}
        tk.Label(self, text="AI chat service", bg=BG, fg=TEXT, font=(FONT, 14, "bold")).grid(
            row=0, column=0, pady=(16, 4), **pad)
        tk.Label(self, text="Photo editing always runs on your computer for free. The key is only used so the "
                            "chat can understand any wording.\nGroq and Google Gemini have free keys "
                            "(console.groq.com • aistudio.google.com). The ChatGPT / OpenAI API is paid.",
                 bg=BG, fg=MUTED, font=(FONT, 9), justify="left").grid(row=1, column=0, pady=(0, 10), **pad)
        lab("SERVICE").grid(row=2, column=0, **pad)
        cb = ttk.Combobox(self, textvariable=self.prov, values=list(PROVIDERS), state="readonly", width=44)
        cb.grid(row=3, column=0, pady=(0, 8), **pad)
        cb.bind("<<ComboboxSelected>>", self.fill_defaults)
        lab("API KEY").grid(row=4, column=0, **pad)
        tk.Entry(self, textvariable=self.key, show="•", width=52, bg=CARD_BG, fg=TEXT, insertbackground=TEXT,
                 relief="flat", font=(FONT, 10)).grid(row=5, column=0, ipady=5, pady=(0, 8), **pad)
        lab("MODEL").grid(row=6, column=0, **pad)
        tk.Entry(self, textvariable=self.model, width=52, bg=CARD_BG, fg=TEXT, insertbackground=TEXT,
                 relief="flat", font=(FONT, 10)).grid(row=7, column=0, ipady=5, pady=(0, 8), **pad)
        lab("ADDRESS (only for Custom)").grid(row=8, column=0, **pad)
        tk.Entry(self, textvariable=self.base, width=52, bg=CARD_BG, fg=TEXT, insertbackground=TEXT,
                 relief="flat", font=(FONT, 10)).grid(row=9, column=0, ipady=5, pady=(0, 14), **pad)
        bar = tk.Frame(self, bg=BG)
        bar.grid(row=10, column=0, pady=(0, 16), padx=20, sticky="e")
        flat_button(bar, "Cancel", self.destroy, GHOST, GHOST_H).pack(side="right", padx=(8, 0))
        flat_button(bar, "Save", self.save).pack(side="right")
        self.bind("<Escape>", lambda e: self.destroy())
        center_window(self)
        self.wait_visibility()
        self.grab_set()

    def fill_defaults(self, e=None):
        base, model = PROVIDERS[self.prov.get()]
        self.model.set(model)
        self.base.set(base if not self.prov.get().startswith("Custom") else self.base.get())

    def save(self):
        prov = self.prov.get()
        cfg = {"provider": prov, "api_key": self.key.get().strip(),
               "model": self.model.get().strip() or PROVIDERS[prov][1],
               "base_url": self.base.get().strip() or PROVIDERS[prov][0]}
        if prov.startswith("Offline") and cfg["api_key"]:
            messagebox.showinfo("AI settings", "A key is entered but the service is still “Offline”.\n"
                                "Choose OpenAI / ChatGPT (or Groq / Gemini) in the SERVICE box, then Save.")
            return
        self.app.ai_cfg = cfg
        if not save_config(cfg):
            messagebox.showwarning("AI settings", "Could not save the settings file; they apply until you close the app.")
        self.app.ai_update_mode_label()
        self.destroy()


class AIAssistantMixin:
    """Methods of the main window that belong to this feature."""

    # ------------------------------------------------------------ panel
    def build_ai_panel(self, right):
        self.ai_cfg = load_config()
        self.ai_q = queue.Queue()
        self.ai_busy = False
        self.ai_hist = []
        self.ai_greeted = False
        self.ai_mode_var = tk.StringVar()
        p = self.ai_panel = tk.Frame(right, bg=PANEL)

        chips = tk.Frame(p, bg=PANEL)
        chips.pack(fill="x", pady=(0, 6))
        for txt, cmd in (("✨ Enhance quality", "enhance the quality"),
                         ("⬜ White background", "make the background white"),
                         ("🟦 Blue background", "make the background blue"),
                         ("🪪 Passport size crop", "crop to passport size"),
                         ("🪄 AI restore", "restore to studio quality with white background"),
                         ("🆓 Free AI restore", "free local restore with white background")):
            flat_button(chips, txt, lambda c=cmd: self.ai_send(c), GHOST, GHOST_H, size=9, padx=9, pady=3
                        ).pack(side="left", padx=(0, 5))
        flat_button(chips, "↶ Undo", lambda: self.ai_send("undo"), GHOST, GHOST_H, size=9, padx=9, pady=3
                    ).pack(side="left", padx=(0, 5))
        flat_button(chips, "⬇ Install free AI", self.ai_install_local, GHOST, GHOST_H, size=9, padx=9, pady=3
                    ).pack(side="left", padx=(0, 5))
        flat_button(chips, "⚙ AI settings", lambda: AISettingsDialog(self), GHOST, ACCENT, size=9, padx=9, pady=3
                    ).pack(side="right")

        box = tk.Frame(p, bg=CARD_BG)
        box.pack(fill="x")
        self.ai_log_w = tk.Text(box, height=9, bg=CARD_BG, fg=TEXT, relief="flat", wrap="word", bd=0,
                                font=(FONT, 10), state="disabled", padx=10, pady=8, highlightthickness=0)
        sb = ttk.Scrollbar(box, orient="vertical", command=self.ai_log_w.yview)
        self.ai_log_w.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.ai_log_w.pack(side="left", fill="x", expand=True)
        self.ai_log_w.tag_config("you", foreground=ACCENT_H, font=(FONT, 10, "bold"))
        self.ai_log_w.tag_config("bot", foreground=TEXT)
        self.ai_log_w.tag_config("err", foreground=DANGER)
        self.ai_log_w.tag_config("dim", foreground=MUTED)

        row = tk.Frame(p, bg=PANEL)
        row.pack(fill="x", pady=(8, 0))
        self.ai_entry = tk.Entry(row, bg=CARD_BG, fg=TEXT, insertbackground=TEXT, relief="flat", font=(FONT, 11))
        self.ai_entry.pack(side="left", fill="x", expand=True, ipady=8)
        self.ai_entry.bind("<Return>", lambda e: self.ai_send())
        self.ai_entry.bind("<Control-v>", self._ai_paste)
        self.ai_entry.bind("<Control-V>", self._ai_paste)
        flat_button(row, "Send  ▶", self.ai_send, padx=16, pady=7).pack(side="left", padx=(8, 0))
        tk.Label(p, textvariable=self.ai_mode_var, bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(anchor="w", pady=(4, 0))
        self.ai_update_mode_label()

    def _ai_paste(self, e):
        try:
            txt = self.clipboard_get()
        except tk.TclError:
            return None                      # image in clipboard: let the app paste it as a photo
        self.ai_entry.insert("insert", txt.replace("\n", " "))
        return "break"

    def ai_update_mode_label(self):
        c = self.ai_cfg
        if c.get("api_key") and not c.get("provider", "").startswith("Offline"):
            self.ai_mode_var.set(f"AI chat: {c['provider'].split('  ')[0]} • {c.get('model', '')}   "
                                 "(photo editing runs on this computer)")
        else:
            self.ai_mode_var.set("Offline mode: simple commands work without any key. Add a free key in "
                                 "⚙ AI settings to chat in your own words.")

    def ai_log(self, who, text, tag):
        w = self.ai_log_w
        w.config(state="normal")
        w.insert("end", who + "  ", tag if tag != "bot" else "dim")
        w.insert("end", text + "\n\n", tag)
        w.config(state="disabled")
        w.see("end")

    def ai_greet(self):
        if self.ai_greeted:
            return
        self.ai_greeted = True
        self.ai_log("AI", "Hi! Add a photo (Ctrl+V or 📁), then tell me what to do.\n" + HELP, "bot")

    # ------------------------------------------------------------ photos
    def ai_ingest(self, pairs, failed=0):
        for img, name in pairs:
            it = PageItem(normalize(img), name)
            it.history = []
            self.aiitems.append(it)
        if pairs:
            self.sel = len(self.aiitems) - 1
        self.update_all()
        self.set_status(f"{len(pairs)} photo(s) added — tell the AI what to do." if pairs else "No image found to add.")
        if failed:
            messagebox.showwarning("Some files failed", f"{failed} file(s) could not be opened.")

    def fill_ai_list(self):
        if not self.aiitems:
            self.empty_hint("No photos yet.\nPaste or add a photo, then chat with the AI.")
            return
        small = lambda parent, text, cmd, hov=GHOST_H: flat_button(parent, text, cmd, GHOST, hov, size=9,
                                                                    padx=7, pady=2)
        for n, it in enumerate(self.aiitems):
            on = n == self.sel
            row = tk.Frame(self.linner, bg=CARD_BG, highlightthickness=2 if on else 1,
                           highlightbackground=ACCENT if on else BORDER)
            row.pack(fill="x", padx=6, pady=4)
            ph = ImageTk.PhotoImage(it.thumb())
            self.thumbs.append(ph)
            l_img = tk.Label(row, image=ph, bg=CARD_BG, cursor="hand2")
            l_img.grid(row=0, column=0, rowspan=3, padx=10, pady=10)
            t1 = tk.Label(row, text=f"Photo {n + 1}", bg=CARD_BG, fg=TEXT, font=(FONT, 11, "bold"))
            t1.grid(row=0, column=1, sticky="sw", pady=(10, 0))
            done = len(getattr(it, "history", []))
            t2 = tk.Label(row, text=f"{it.cur.width} × {it.cur.height} px" + (f"  •  {done} edit(s)" if done else ""),
                          bg=CARD_BG, fg=OK if done else MUTED, font=(FONT, 9))
            t2.grid(row=1, column=1, sticky="nw")
            self.make_draggable(row, (row, l_img, t1, t2), n)
            bar = tk.Frame(row, bg=CARD_BG)
            bar.grid(row=2, column=1, sticky="nw", pady=(0, 8))
            for text, cmd, hov in (("↶ Undo", lambda i=it: self.ai_undo_item(i), GHOST_H),
                                   ("↺ Reset", lambda i=it: self.ai_reset_item(i), GHOST_H),
                                   ("✕", lambda i=it: self.remove(i), DANGER)):
                small(bar, text, cmd, hov).pack(side="left", padx=(0, 4))

    def refresh_ai_preview(self):
        if self.aiitems:
            self.sel = max(0, min(self.sel, len(self.aiitems) - 1))
            it = self.aiitems[self.sel]
            self.page_lbl.config(text=f"Photo {self.sel + 1} / {len(self.aiitems)}")
            self.draw_preview(it.cur.convert("RGB"), None)
        else:
            self.page_lbl.config(text="")
            self.draw_preview(Image.new("RGB", (600, 700), "white"), "Add a photo, then tell the AI what to do")

    # ------------------------------------------------------------ history
    def _ai_push(self, it, new):
        h = getattr(it, "history", None)
        if h is None:
            h = it.history = []
        h.append(it.cur)
        del h[:-12]
        it.cur = new

    def ai_undo_item(self, it):
        h = getattr(it, "history", [])
        if h:
            it.cur = h.pop()
            self.update_all()
            return True
        self.set_status("Nothing to undo for this photo.")
        return False

    def ai_reset_item(self, it):
        if it.cur is not it.orig:
            self._ai_push(it, it.orig)
        self.update_all()

    # ------------------------------------------------------------ chat
    def ai_send(self, text=None):
        if text is None:
            text = self.ai_entry.get().strip()
            self.ai_entry.delete(0, "end")
        if not text:
            return
        if self.ai_busy:
            self.set_status("The AI is still working — one moment…")
            return
        self.ai_greet()
        self.ai_log("You", text, "you")
        path = text.strip().strip('"')
        if os.path.isfile(path) and path.lower().endswith(IMG_EXTS):       # a file path typed or pasted
            self.load_paths([path])
            self.ai_log("AI", "Photo added. Now tell me what to do with it.", "bot")
            return
        if not self.aiitems:
            self.ai_log("AI", "Please add a photo first (Ctrl+V to paste, or the 📁 Add photos button).", "bot")
            return
        sel = max(0, min(self.sel, len(self.aiitems) - 1))
        snap = [(it, it.cur) for it in self.aiitems]
        self.ai_busy = True
        self.config(cursor="watch")
        self.set_status("AI is working…")
        threading.Thread(target=self._ai_worker, args=(text, snap, sel, dict(self.ai_cfg), list(self.ai_hist)),
                         daemon=True).start()
        self.after(120, self._ai_poll)

    def _ai_worker(self, text, snap, sel, cfg, hist):
        try:
            reply, acts, scope, note = plan(cfg, hist, text)
            targets = snap if scope == "all" else [snap[sel]]
            cur = {id(it): img for it, img in targets}
            ops, done, dirty = [], [], set()
            for a in acts:
                name = a["name"]
                if name in IMAGE_OPS:
                    for it, _ in targets:
                        notes_here = []
                        chain = [name]
                        if name == "ai_restore":
                            chain.append("local_restore")      # no OpenAI key: try the free local AI
                        for step in chain:
                            try:
                                cur[id(it)] = apply_op(cur[id(it)], step, a.get("args"), cfg)
                                name = step
                                break
                            except Exception as exc:
                                if step not in ("ai_restore", "local_restore"):
                                    raise
                                notes_here.append(f"{LABELS[step]} not available: {exc}")
                        else:
                            col = (a.get("args") or {}).get("color") or "#ffffff"
                            cur[id(it)] = apply_op(apply_op(cur[id(it)], "bg_color", {"color": col}), "enhance", {})
                            name = "enhance"
                            notes_here.append("used the offline enhancer instead")
                        if notes_here:
                            note = (note + "\n" if note else "") + "(" + " • ".join(notes_here) + ")"
                        dirty.add(id(it))
                    done.append(LABELS[name])
                elif name in CONTROL:
                    for it, _ in targets:                   # keep the order: flush edits before undo/send
                        if id(it) in dirty:
                            ops.append(("set", it, cur[id(it)]))
                            dirty.discard(id(it))
                    ops.append(("ctl", name, a.get("args") or {}, [it for it, _ in targets]))
                    done.append(LABELS[name])
            for it, _ in targets:
                if id(it) in dirty:
                    ops.append(("set", it, cur[id(it)]))
            self.ai_q.put(("ok", {"text": text, "reply": reply, "ops": ops, "done": done, "note": note}))
        except Exception as exc:
            self.ai_q.put(("err", f"{type(exc).__name__}: {exc}"))

    def _ai_poll(self):
        try:
            kind, data = self.ai_q.get_nowait()
        except queue.Empty:
            self.after(120, self._ai_poll)
            return
        self.ai_busy = False
        self.config(cursor="")
        if kind == "err":
            self.ai_log("AI", "Sorry, that did not work: " + data, "err")
            self.set_status("AI error.")
            return
        self.ai_apply(data)

    def ai_apply(self, d):
        sent = False
        for op in d["ops"]:
            if op[0] == "set":
                self._ai_push(op[1], op[2])
            else:
                _, name, args, items = op
                if name == "undo":
                    for it in items:
                        self.ai_undo_item(it)
                elif name == "reset":
                    for it in items:
                        if it.cur is not it.orig:
                            self._ai_push(it, it.orig)
                elif name == "send_passport":
                    self.ai_to_passport(items, args.get("copies"))
                    sent = True
                elif name == "save":
                    self.ai_save_image()
        if sent:
            return
        self.update_all()
        lines = []
        if d["reply"]:
            lines.append(d["reply"])
        if d["done"]:
            lines.append("✓ " + ", ".join(d["done"]))
        if d["note"]:
            lines.append(d["note"])
        self.ai_log("AI", "\n".join(lines) or HELP, "bot")
        self.ai_hist += [{"role": "user", "content": d["text"]},
                         {"role": "assistant", "content": d["reply"] or ", ".join(d["done"])}]
        self.set_status("Done." if d["done"] else "Ready.")

    def ai_install_local(self):
        from printshop.features import ai_local
        if ai_local.available():
            messagebox.showinfo("Free AI", "The free local AI is already installed.\nUse “🆓 Free AI restore”.")
            return
        if not messagebox.askyesno("Install free AI",
                                   "This installs PyTorch, GFPGAN and Real-ESRGAN (about 1-2 GB, a few minutes).\n"
                                   "The first restore also downloads two model files once.\n\nInstall now?"):
            return
        if self.pip_install(ai_local.PACKAGES):
            messagebox.showinfo("Free AI", "Installed. Please close and reopen the app, then press “🆓 Free AI restore”.")

    # ------------------------------------------------------------ outputs
    def ai_to_passport(self, items=None, copies=None):
        items = items or ([self.aiitems[self.sel]] if self.aiitems else [])
        if not items:
            messagebox.showinfo("Passport Photos", "Add a photo first.")
            return
        for it in items:
            self.ppitems.append(PageItem(it.cur.copy(), "AI photo"))
        try:
            if copies and str(int(copies)) in ("4", "8", "12", "16", "20"):
                self.pp_copies_var.set(str(int(copies)))
        except (TypeError, ValueError):
            pass
        self.page_index = 0
        self.set_mode("passport")
        self.set_status(f"{len(items)} photo(s) sent to the Passport Photos sheet.")

    def ai_send_passport(self):
        self.ai_to_passport()

    def ai_save_image(self):
        if not self.aiitems:
            messagebox.showinfo("Nothing to save", "Add a photo first.")
            return
        it = self.aiitems[max(0, min(self.sel, len(self.aiitems) - 1))]
        path = filedialog.asksaveasfilename(defaultextension=".jpg", initialfile="photo_ai.jpg",
                                            filetypes=[("JPEG", "*.jpg"), ("PNG", "*.png")])
        if path:
            try:
                if path.lower().endswith(".png"):
                    it.cur.save(path)
                else:
                    it.cur.convert("RGB").save(path, quality=95, dpi=(300, 300))
                self.set_status(f"Saved: {path}")
            except Exception as exc:
                messagebox.showerror("Could not save", str(exc))