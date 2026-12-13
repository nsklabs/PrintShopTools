"""Drag-to-reorder with animation, shared by every list in the app."""
from printshop.config import ACCENT_H, tk


class DragReorderMixin:
    """Methods of the main window that belong to this feature."""


    # ------------------------------------------------------ drag to reorder
    def make_draggable(self, row, widgets, index):
        """Let the user grab a card (anywhere except its buttons) and drag it up / down to a new place."""
        self._drag_rows.append(row)
        for w_ in widgets:
            w_.bind("<ButtonPress-1>", lambda e, k=index: self._drag_press(e, k))
            w_.bind("<B1-Motion>", self._drag_motion)
            w_.bind("<ButtonRelease-1>", lambda e, k=index: self._drag_release(e, k))

    def _drag_press(self, e, index):
        self._drag = {"i": index, "y0": e.y_root, "ptr": e.y_root, "on": False, "p": index, "job": None}

    def _drag_start(self, d):
        """Lift the grabbed card: every card becomes freely placeable so the others can slide out of the way."""
        rows = self._drag_rows
        n = len(rows)
        ys = [r.winfo_y() for r in rows]
        hs = [r.winfo_height() for r in rows]
        xs = [r.winfo_x() for r in rows]
        ws = [r.winfo_width() for r in rows]
        gap = (ys[1] - ys[0] - hs[0]) if n > 1 else 8
        total = ys[-1] + hs[-1] + gap
        d.update(on=True, ys=ys, hs=hs, gap=gap, total=total, cur=[float(y) for y in ys], rel=False, frames=0,
                 off=(d["y0"] - self.linner.winfo_rooty()) - ys[d["i"]], ydrag=float(ys[d["i"]]))
        self.linner.config(height=max(total, self.linner.winfo_height()))
        for k, r in enumerate(rows):
            r.pack_forget()
            r.place(x=xs[k], y=ys[k], width=ws[k], height=hs[k])
        src = d["i"]
        sh = tk.Frame(self.linner, bg="#050a14")
        sh.place(x=xs[src] + 5, y=ys[src] + 8, width=ws[src], height=hs[src])
        d["shadow"] = sh
        sh.lift()
        rows[src].lift()
        try:
            rows[src].config(highlightbackground=ACCENT_H, highlightthickness=3)
        except Exception:
            pass
        self.config(cursor="fleur")
        self._drag_tick()

    def _drag_tick(self):
        d = self._drag
        if not d or not d.get("on"):
            return
        try:
            rows = self._drag_rows
            n = len(rows)
            src, hs, gap, ys = d["i"], d["hs"], d["gap"], d["ys"]
            others = [k for k in range(n) if k != src]
            if not d["rel"]:
                top = self.lcanvas.winfo_rooty()
                bottom = top + self.lcanvas.winfo_height()
                if d["ptr"] < top + 34:
                    self.lcanvas.yview_scroll(-1, "units")
                elif d["ptr"] > bottom - 34:
                    self.lcanvas.yview_scroll(1, "units")
                py = d["ptr"] - self.linner.winfo_rooty()
                d["ydrag"] = min(max(py - d["off"], 0.0), max(0.0, d["total"] - hs[src] - gap))
                centre = d["ydrag"] + hs[src] / 2.0
                y, p = ys[0], 0
                for k, i in enumerate(others):
                    if y + hs[i] / 2.0 < centre:
                        p = k + 1
                    y += hs[i] + gap
                d["p"] = p
            p = d["p"]
            y, tgt = ys[0], {}
            for k, i in enumerate(others):
                if k == p:
                    y += hs[src] + gap
                tgt[i] = y
                y += hs[i] + gap
            slot = ys[0] + sum(hs[i] + gap for i in others[:p])
            settled = True
            for i in others:                                   # the other cards glide to their new places
                c = d["cur"][i]
                c += (tgt[i] - c) * 0.4
                if abs(tgt[i] - c) < 0.7:
                    c = float(tgt[i])
                else:
                    settled = False
                d["cur"][i] = c
                rows[i].place_configure(y=int(round(c)))
            if d["rel"]:                                       # dropped: the grabbed card settles into its slot
                d["ydrag"] += (slot - d["ydrag"]) * 0.45
                d["frames"] += 1
                if abs(slot - d["ydrag"]) < 1.5:
                    d["ydrag"] = float(slot)
                else:
                    settled = False
            yd = int(round(d["ydrag"]))
            rows[src].place_configure(y=yd)
            d["shadow"].place_configure(y=yd + (8 if not d["rel"] else 3))
            if d["rel"] and (settled or d["frames"] > 40):
                self._drag_finish()
                return
            d["job"] = self.after(15, self._drag_tick)
        except Exception:
            self._drag_finish()

    def _drag_finish(self):
        d, self._drag = self._drag, None
        self.config(cursor="")
        if d is None:
            return
        try:
            if d.get("job"):
                self.after_cancel(d["job"])
        except Exception:
            pass
        lst = self.current_list()
        src, dst = d["i"], d["p"]
        if 0 <= src < len(lst) and dst != src and 0 <= dst < len(lst):
            lst.insert(dst, lst.pop(src))
        self.sel = max(0, min(dst, len(lst) - 1)) if self.mode not in ("id", "passport") else self.sel
        self.update_all()

    def _drag_motion(self, e):
        d = self._drag
        if not d or not self._drag_rows:
            return
        d["ptr"] = e.y_root
        if not d["on"] and abs(e.y_root - d["y0"]) >= 7:
            self._drag_start(d)

    def _drag_release(self, e, index):
        d = self._drag
        if d is None:
            self.config(cursor="")
            return
        d["ptr"] = e.y_root
        if not d["on"]:
            self._drag = None
            if self.mode not in ("id", "passport"):
                self.select(index)
            return
        d["rel"] = True
