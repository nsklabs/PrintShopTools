"""Interactive crop editors (four-corner CropEditor, rectangle RectCropEditor)."""
from printshop.config import (
    ACCENT, ACCENT_H, BG, FONT, GHOST, GHOST_H, ImageTk, MUTED, OK, RESAMPLE, TEXT,
    messagebox, np, tk,
)
from printshop.features.card_detection import detect_card_quad
from printshop.utils import (
    center_window, default_quad, editor_limits, flat_button, make_stage,
    order_points, set_cursor,
)


class CropEditor(tk.Toplevel):
    """Fix the crop of one card: drag a corner dot, or drag an edge's square handle."""
    R = 12
    GRAB = 34
    HEAD = "Drag the round dots (corners) or the square handles (whole edges) onto the card"
    ZOOM_ON = "Zoom to card"

    def __init__(self, app, item):
        super().__init__(app)
        self.app, self.item = app, item
        self.title("Adjust crop")
        self.configure(bg=BG)
        self.transient(app)
        self.resizable(False, False)

        self.src = item.source
        sw, sh = self.src.size
        quad = item.quad if item.quad is not None else default_quad(sw, sh)
        self.pts = [[float(x), float(y)] for x, y in order_points(quad)]
        self.zoomed = item.quad is not None
        self.drag = None
        self.last = (0, 0)

        tk.Label(self, text=self.HEAD,
                 bg=BG, fg=TEXT, font=(FONT, 11, "bold")).pack(pady=(14, 8))
        self.holder, self.cv = make_stage(self)
        self.cv.bind("<Button-1>", self.on_down)
        self.cv.bind("<B1-Motion>", self.on_move)
        self.cv.bind("<Motion>", self.on_hover)
        self.cv.bind("<ButtonRelease-1>", self.on_up)
        self.ready = False

        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=18, pady=14)
        flat_button(bar, "Auto-detect", self.auto, GHOST, GHOST_H).pack(side="left")
        flat_button(bar, "Whole image", self.whole, GHOST, GHOST_H).pack(side="left", padx=(8, 0))
        self.zoom_btn = flat_button(bar, "", self.toggle_zoom, GHOST, GHOST_H)
        self.zoom_btn.pack(side="left", padx=8)
        flat_button(bar, "Cancel", self.destroy, GHOST, GHOST_H).pack(side="right", padx=(8, 0))
        flat_button(bar, "Apply  (Enter)", self.apply).pack(side="right")

        self.bind("<Return>", lambda e: self.apply())
        self.bind("<Escape>", lambda e: self.destroy())
        self.set_view()
        self.draw()
        self.ready = True
        center_window(self)
        self.wait_visibility()
        self.grab_set()
        self.focus_force()

    # --- view / coordinate mapping
    def set_view(self):
        sw, sh = self.src.size
        if self.zoomed:
            xs = [p[0] for p in self.pts]
            ys = [p[1] for p in self.pts]
            pad = 0.3 * max(max(xs) - min(xs), max(ys) - min(ys))
            x0, y0 = max(0, min(xs) - pad), max(0, min(ys) - pad)
            x1, y1 = min(sw, max(xs) + pad), min(sh, max(ys) + pad)
        else:
            x0, y0, x1, y1 = 0, 0, sw, sh
        self.vx, self.vy = x0, y0
        vw, vh = max(1.0, x1 - x0), max(1.0, y1 - y0)
        mw, mh = editor_limits(self)
        self.k = min(mw / vw, mh / vh, 4.0)
        dw, dh = max(1, int(vw * self.k)), max(1, int(vh * self.k))
        crop = self.src.crop((int(x0), int(y0), int(x1), int(y1))).resize((dw, dh), RESAMPLE)
        self.photo = ImageTk.PhotoImage(crop)
        self.cv.config(width=dw, height=dh)
        self.holder.config(width=max(dw, 860), height=dh)
        self.cv.delete("bg")
        self.cv.create_image(0, 0, anchor="nw", image=self.photo, tags="bg")
        self.zoom_btn.config(text="Show full image" if self.zoomed else self.ZOOM_ON)
        if getattr(self, "ready", False):
            center_window(self)

    def to_disp(self, p):
        return (p[0] - self.vx) * self.k, (p[1] - self.vy) * self.k

    def to_src(self, x, y):
        return x / self.k + self.vx, y / self.k + self.vy

    def handles(self):
        out = [self.to_disp(p) for p in self.pts]
        for i in range(4):
            a, b = self.to_disp(self.pts[i]), self.to_disp(self.pts[(i + 1) % 4])
            out.append(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
        return out

    def draw(self):
        self.cv.delete("ov")
        disp = [self.to_disp(p) for p in self.pts]
        self.cv.create_polygon(*[c for p in disp for c in p], outline=ACCENT_H, fill="", width=2, tags="ov")
        for i, (x, y) in enumerate(self.handles()):
            if i < 4:
                self.cv.create_oval(x - self.R, y - self.R, x + self.R, y + self.R,
                                    fill=ACCENT, outline="white", width=2, tags="ov")
            else:
                self.cv.create_rectangle(x - 9, y - 9, x + 9, y + 9,
                                         fill=OK, outline="white", width=2, tags="ov")

    # --- interaction
    def on_down(self, e):
        best, idx = None, None
        for i, (x, y) in enumerate(self.handles()):
            d = (x - e.x) ** 2 + (y - e.y) ** 2
            if best is None or d < best:
                best, idx = d, i
        self.drag = idx if best is not None and best <= self.GRAB ** 2 else None
        self.last = (e.x, e.y)

    def on_move(self, e):
        if self.drag is None:
            return
        i = self.drag
        if i < 4:
            self.pts[i] = list(self.to_src(e.x, e.y))
        else:
            a, b = i - 4, (i - 4 + 1) % 4
            d = np.array(self.pts[b]) - np.array(self.pts[a])
            L = float(np.linalg.norm(d))
            if L > 1e-6:
                n = np.array([-d[1], d[0]]) / L
                delta = np.dot(np.array([(e.x - self.last[0]) / self.k, (e.y - self.last[1]) / self.k]), n)
                for j in (a, b):
                    self.pts[j][0] += float(n[0] * delta)
                    self.pts[j][1] += float(n[1] * delta)
        self.last = (e.x, e.y)
        self.draw()

    def hit(self, e):
        best, idx = None, None
        for i, (x, y) in enumerate(self.handles()):
            d = (x - e.x) ** 2 + (y - e.y) ** 2
            if best is None or d < best:
                best, idx = d, i
        return idx if best is not None and best <= self.GRAB ** 2 else None

    def on_hover(self, e):
        if self.drag is not None:
            return
        i = self.hit(e)
        kind = "none" if i is None else {0: "nwse", 2: "nwse", 1: "nesw", 3: "nesw",
                                         4: "ns", 6: "ns", 5: "we", 7: "we"}[i]
        set_cursor(self.cv, kind)

    def on_up(self, e):
        self.drag = None
        self.on_hover(e)

    def whole(self):
        sw, sh = self.src.size
        self.pts = [[float(x), float(y)] for x, y in order_points(default_quad(sw, sh, 0.004))]
        self.zoomed = False
        self.set_view()
        self.draw()

    def toggle_zoom(self):
        self.zoomed = not self.zoomed
        self.set_view()
        self.draw()

    def auto(self):
        q = detect_card_quad(self.src)
        if q is None:
            messagebox.showinfo("Auto-detect", "Couldn't find the card edges automatically.", parent=self)
            return
        self.pts = [[float(x), float(y)] for x, y in order_points(q)]
        self.set_view()
        self.draw()

    def apply(self):
        self.item.quad = order_points(np.array(self.pts, dtype="float32"))
        self.item.status = "manual"
        self.item.recompute()
        self.app.update_all()
        self.destroy()


class RectCropEditor(tk.Toplevel):
    """Rectangle crop in a big, centred window.
    Drag a corner or an edge handle to resize, drag inside the box to move it."""
    GRAB = 30
    MIN = 20

    def __init__(self, app, item):
        super().__init__(app)
        self.app, self.item = app, item
        self.title("Crop image")
        self.configure(bg=BG)
        self.transient(app)
        self.resizable(False, False)

        img = item.cur
        sw, sh = img.size
        mw, mh = editor_limits(self)
        self.k = min(mw / sw, mh / sh, 4.0)
        self.dw, self.dh = max(1, int(sw * self.k)), max(1, int(sh * self.k))
        self.photo = ImageTk.PhotoImage(img.resize((self.dw, self.dh), RESAMPLE))

        tk.Label(self, text="Drag the green / blue handles to resize  •  drag inside the box to move it",
                 bg=BG, fg=TEXT, font=(FONT, 11, "bold")).pack(pady=(14, 8))
        self.holder, self.cv = make_stage(self)
        self.holder.config(width=max(self.dw, 860), height=self.dh)
        self.cv.config(width=self.dw, height=self.dh)
        self.cv.create_image(0, 0, anchor="nw", image=self.photo)

        self.box = [0.0, 0.0, float(self.dw), float(self.dh)]
        self.drag = None
        self.last = (0, 0)
        self.cv.bind("<Button-1>", self.on_down)
        self.cv.bind("<B1-Motion>", self.on_move)
        self.cv.bind("<Motion>", self.on_hover)
        self.cv.bind("<ButtonRelease-1>", self.on_up)

        self.info = tk.StringVar()
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=18, pady=14)
        flat_button(bar, "Select all", self.select_all, GHOST, GHOST_H).pack(side="left")
        tk.Label(bar, textvariable=self.info, bg=BG, fg=MUTED, font=(FONT, 10)).pack(side="left", padx=14)
        flat_button(bar, "Cancel", self.destroy, GHOST, GHOST_H).pack(side="right", padx=(8, 0))
        flat_button(bar, "Apply  (Enter)", self.apply).pack(side="right")
        self.bind("<Return>", lambda e: self.apply())
        self.bind("<Escape>", lambda e: self.destroy())

        self.draw()
        center_window(self)
        self.wait_visibility()
        self.grab_set()
        self.focus_force()

    def handle_pts(self):
        x0, y0, x1, y1 = self.box
        xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
        return [(x0, y0, -1, -1), (xm, y0, 0, -1), (x1, y0, 1, -1), (x1, ym, 1, 0),
                (x1, y1, 1, 1), (xm, y1, 0, 1), (x0, y1, -1, 1), (x0, ym, -1, 0)]

    @staticmethod
    def kind_of(sx, sy):
        if sx and sy:
            return "nwse" if sx == sy else "nesw"
        return "we" if sx else "ns"

    def draw(self):
        self.cv.delete("ov")
        x0, y0, x1, y1 = self.box
        for rect in ((0, 0, self.dw, y0), (0, y1, self.dw, self.dh), (0, y0, x0, y1), (x1, y0, self.dw, y1)):
            self.cv.create_rectangle(*rect, fill="black", stipple="gray50", outline="", tags="ov")
        self.cv.create_rectangle(x0, y0, x1, y1, outline=ACCENT_H, width=2, tags="ov")
        # rule-of-thirds guide lines
        for f in (1 / 3, 2 / 3):
            self.cv.create_line(x0 + (x1 - x0) * f, y0, x0 + (x1 - x0) * f, y1, fill="#a5b4fc", dash=(3, 5), tags="ov")
            self.cv.create_line(x0, y0 + (y1 - y0) * f, x1, y0 + (y1 - y0) * f, fill="#a5b4fc", dash=(3, 5), tags="ov")
        for x, y, sx, sy in self.handle_pts():
            if sx and sy:
                self.cv.create_rectangle(x - 10, y - 10, x + 10, y + 10, fill=ACCENT,
                                         outline="white", width=2, tags="ov")
            else:
                self.cv.create_rectangle(x - 11, y - 11, x + 11, y + 11, fill=OK,
                                         outline="white", width=2, tags="ov")
                self.cv.create_text(x, y - 1, text="↔" if sx else "↕", fill="white",
                                    font=(FONT, 11, "bold"), tags="ov")
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        self.cv.create_text(cx, cy, text="✥", fill="white", font=(FONT, 22, "bold"), tags="ov")
        sw, sh = self.item.cur.size
        self.info.set(f"Selected: {int(round((x1 - x0) / self.k))} × {int(round((y1 - y0) / self.k))} px"
                      f"  (of {sw} × {sh})")

    def hit(self, e):
        best, pick = None, None
        for x, y, sx, sy in self.handle_pts():
            d = (x - e.x) ** 2 + (y - e.y) ** 2
            if best is None or d < best:
                best, pick = d, (sx, sy)
        x0, y0, x1, y1 = self.box
        if best is not None and best <= self.GRAB ** 2:
            return ("h",) + pick
        if x0 <= e.x <= x1 and y0 <= e.y <= y1:
            return ("m",)
        return None

    def on_hover(self, e):
        if self.drag is not None:
            return
        h = self.hit(e)
        if h is None:
            set_cursor(self.cv, "none")
        elif h[0] == "m":
            set_cursor(self.cv, "move")
        else:
            set_cursor(self.cv, self.kind_of(h[1], h[2]))

    def on_down(self, e):
        self.drag = self.hit(e)
        self.last = (e.x, e.y)

    def on_up(self, e):
        self.drag = None
        self.on_hover(e)

    def on_move(self, e):
        if self.drag is None:
            return
        dx, dy = e.x - self.last[0], e.y - self.last[1]
        self.last = (e.x, e.y)
        x0, y0, x1, y1 = self.box
        if self.drag[0] == "h":
            _, sx, sy = self.drag
            if sx == -1:
                x0 = min(max(0, x0 + dx), x1 - self.MIN)
            elif sx == 1:
                x1 = max(min(self.dw, x1 + dx), x0 + self.MIN)
            if sy == -1:
                y0 = min(max(0, y0 + dy), y1 - self.MIN)
            elif sy == 1:
                y1 = max(min(self.dh, y1 + dy), y0 + self.MIN)
        else:
            w, h = x1 - x0, y1 - y0
            nx, ny = min(max(0, x0 + dx), self.dw - w), min(max(0, y0 + dy), self.dh - h)
            x0, y0, x1, y1 = nx, ny, nx + w, ny + h
        self.box = [x0, y0, x1, y1]
        self.draw()

    def select_all(self):
        self.box = [0.0, 0.0, float(self.dw), float(self.dh)]
        self.draw()

    def apply(self):
        sw, sh = self.item.cur.size
        x0, y0, x1, y1 = [int(round(v / self.k)) for v in self.box]
        x0, y0 = max(0, min(x0, sw - 1)), max(0, min(y0, sh - 1))
        x1, y1 = max(x0 + 1, min(x1, sw)), max(y0 + 1, min(y1, sh))
        if (x0, y0, x1, y1) != (0, 0, sw, sh):
            self.item.cur = self.item.cur.crop((x0, y0, x1, y1))
        self.app.update_all()
        self.destroy()
