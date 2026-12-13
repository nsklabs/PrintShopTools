"""PDF Clean Up: paper-edge detection, de-skew, enhancement (Adobe Scan style)."""
from printshop.config import (
    A4_H, A4_W, ACCENT, BORDER, CARD_BG, DANGER, FONT, GHOST, GHOST_H, IMG_EXTS,
    Image, ImageTk, MUTED, RESAMPLE, TEXT, cv2, itertools, messagebox, np, os,
    threading, tk,
)
from printshop.editors import CropEditor, RectCropEditor
from printshop.utils import PasswordDialog, flat_button, normalize, order_points


# ---------------------------------------------------------------------- app
# ------------------------------------------------------------ PDF clean up
# "Adobe Scan" style clean-up for photographed / scanned documents: find the sheet, remove shadows and
# the grey / tinted background, whiten the paper and make the print crisp.
CLEAN_MODES = {"Auto colour  (like Adobe Scan)": "colour", "Black & white document": "bw",
               "Grayscale": "gray", "Original  (no clean-up)": "orig"}


class NeedRenderer(Exception):
    pass


class NeedPassword(Exception):
    pass


def _small(a, long_target=900):
    h, w = a.shape[:2]
    f = min(1.0, long_target / float(max(h, w)))
    return cv2.resize(a, (max(1, int(w * f)), max(1, int(h * f))), interpolation=cv2.INTER_AREA), f


def flatten_light(a, div=38.0):
    """RGB uint8 -> float32 0..1 where the paper is 1.0 (removes shadows, colour cast, uneven light)."""
    small, _ = _small(a)
    k = max(5, int(round(max(small.shape[:2]) / div)) | 1)
    bg = cv2.dilate(small, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    bg = cv2.medianBlur(bg, k | 1)
    bg = cv2.GaussianBlur(bg, (0, 0), k / 2.0)
    bg = cv2.resize(bg, (a.shape[1], a.shape[0]), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    return np.clip(a.astype(np.float32) / np.maximum(bg, 20.0), 0, 1.0)


def clean_edges(n):
    """Whiten dark bands (table, shadow) that touch the border of the picture."""
    g = n.mean(axis=2)
    h, w = g.shape
    bh, bw = max(1, int(h * 0.04)), max(1, int(w * 0.04))
    cm, rm = g.mean(axis=0), g.mean(axis=1)
    i = 0
    while i < bw and cm[i] < 0.75:
        i += 1
    n[:, :i] = 1.0
    i = 0
    while i < bw and cm[w - 1 - i] < 0.75:
        i += 1
    if i:
        n[:, w - i:] = 1.0
    i = 0
    while i < bh and rm[i] < 0.75:
        i += 1
    n[:i, :] = 1.0
    i = 0
    while i < bh and rm[h - 1 - i] < 0.75:
        i += 1
    if i:
        n[h - i:, :] = 1.0
    return n


def _order_quad(pts):
    pts = np.array(pts, np.float32).reshape(4, 2)
    s, d = pts.sum(1), np.diff(pts, axis=1).ravel()
    return np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]], np.float32)



# ---------------------------------------------------------------------------
# Advanced paper-edge finder (Adobe-Scan style): straight-line (Hough) candidates, contrast scoring, refinement
# ---------------------------------------------------------------------------
def _line_intersect(l1, l2):
    vx1, vy1, x1, y1 = (float(v) for v in l1)
    vx2, vy2, x2, y2 = (float(v) for v in l2)
    det = vx2 * vy1 - vx1 * vy2
    if abs(det) < 1e-6:
        return None
    t0 = (vx2 * (y2 - y1) - (x2 - x1) * vy2) / det
    return np.array([x1 + vx1 * t0, y1 + vy1 * t0], np.float32)


def _pp_seg_lines(segs):
    """segments -> list of dict(theta, rho, w, p0, p1) merged by angle/offset."""
    items = []
    for x1, y1, x2, y2 in segs:
        L = float(np.hypot(x2 - x1, y2 - y1))
        th = np.arctan2(y2 - y1, x2 - x1) % np.pi
        nx, ny = -np.sin(th), np.cos(th)
        rho = x1 * nx + y1 * ny
        items.append([th, rho, L, (x1, y1), (x2, y2)])
    items.sort(key=lambda t: -t[2])
    groups = []
    for it in items:
        for g in groups:
            dth = abs(it[0] - g["th"]); dth = min(dth, np.pi - dth)
            if dth < np.radians(4) and abs(it[1] - g["rho"]) < 14:
                g["pts"] += [it[3], it[4]]; g["w"] += it[2]; break
        else:
            groups.append({"th": it[0], "rho": it[1], "w": it[2], "pts": [it[3], it[4]]})
    out = []
    for g in groups:
        fl = cv2.fitLine(np.array(g["pts"], np.float32), cv2.DIST_L2, 0, 0.01, 0.01).ravel()
        out.append({"line": fl, "w": g["w"], "th": float(np.arctan2(fl[1], fl[0]) % np.pi)})
    return out

def _pp_support(edge_d, gray, sat, q, w, h):
    """How well the 4 sides sit on real edges (0..1) plus the paper-vs-outside contrast."""
    tot, cnt, contrast = 0.0, 0, []
    c = q.mean(0)
    for i in range(4):
        a, b = q[i], q[(i + 1) % 4]
        ab = b - a; L = np.linalg.norm(ab)
        if L < 20: return 0.0, 0.0
        nrm = np.array([-ab[1], ab[0]]) / L
        if np.dot(c - a, nrm) < 0: nrm = -nrm
        side_hit, side_n = 0, 0
        for t in np.linspace(0.04, 0.96, 20):
            p = a + ab * t
            pi, po = p + nrm * 8, p - nrm * 8
            if not (2 <= p[0] < w - 2 and 2 <= p[1] < h - 2): continue
            side_n += 1
            if 0 <= pi[0] < w and 0 <= pi[1] < h and 0 <= po[0] < w and 0 <= po[1] < h:
                gi, go = float(gray[int(pi[1]), int(pi[0])]), float(gray[int(po[1]), int(po[0])])
                si, so = float(sat[int(pi[1]), int(pi[0])]), float(sat[int(po[1]), int(po[0])])
                cv_ = max(0.0, min(1.0, ((gi - go) + (so - si) * 0.6) / 60.0))
                contrast.append(cv_)
                if edge_d[int(p[1]), int(p[0])] and cv_ >= 0.25:
                    side_hit += 1
        if side_n < 0.25 * 20:
            tot += 0.55; cnt += 1                      # side lies outside the picture: unknown, neutral
        else:
            tot += side_hit / side_n; cnt += 1
    return tot / cnt, (float(np.mean(contrast)) if contrast else 0.0)


def _pp_line_candidates(small):
    sh, sw = small.shape[:2]
    blur = cv2.GaussianBlur(small, (5, 5), 0)
    hsv = cv2.cvtColor(blur, cv2.COLOR_RGB2HSV)
    gray = cv2.cvtColor(blur, cv2.COLOR_RGB2GRAY)
    sat = hsv[..., 1]
    e1 = cv2.Canny(gray, 30, 90)
    e2 = cv2.Canny(sat, 30, 90)
    edges = cv2.bitwise_or(e1, e2)
    edge_d = cv2.dilate(edges, np.ones((7, 7), np.uint8)) > 0
    minlen = int(0.2 * max(sh, sw))
    segs = cv2.HoughLinesP(edges, 1, np.pi / 360, 50, minLineLength=minlen, maxLineGap=14)
    if segs is None: return [], edge_d, gray, sat
    lines = _pp_seg_lines(segs.reshape(-1, 4))
    lines = [l for l in lines if l["w"] >= minlen]
    if len(lines) < 4: return [], edge_d, gray, sat
    # dominant direction from the longest lines
    ths = np.array([l["th"] for l in lines]); ws = np.array([l["w"] for l in lines])
    best_a, best_s = 0, -1
    for a in np.linspace(0, np.pi, 90, endpoint=False):
        d = np.abs(((ths - a) + np.pi / 2) % np.pi - np.pi / 2)
        d2 = np.abs(((ths - a - np.pi / 2) + np.pi / 2) % np.pi - np.pi / 2)
        s = (ws * (np.cos(np.minimum(d, d2)) ** 8)).sum()
        if s > best_s: best_a, best_s = a, s
    def fam(l, off):
        return abs(((l["th"] - best_a - off) + np.pi / 2) % np.pi - np.pi / 2) < np.radians(32)
    A = sorted([l for l in lines if fam(l, 0)], key=lambda l: -l["w"])[:14]
    B = sorted([l for l in lines if fam(l, np.pi / 2)], key=lambda l: -l["w"])[:14]
    for (x0, y0, dx, dy) in ((2, 2, 1, 0), (2, sh - 3, 1, 0), (2, 2, 0, 1), (sw - 3, 2, 0, 1)):
        l = {"line": np.array([dx, dy, x0, y0], np.float32), "w": 1.0, "th": float(np.arctan2(dy, dx) % np.pi)}
        if fam(l, 0) and len(A) < 12: A.append(l)
        elif fam(l, np.pi / 2) and len(B) < 12: B.append(l)
    cands = []
    for (a1, a2), (b1, b2) in itertools.product(itertools.combinations(A, 2), itertools.combinations(B, 2)):
        da = abs(((a1["th"] - a2["th"]) + np.pi / 2) % np.pi - np.pi / 2)
        db = abs(((b1["th"] - b2["th"]) + np.pi / 2) % np.pi - np.pi / 2)
        if da > np.radians(14) or db > np.radians(14):
            continue                                   # opposite sides of a sheet are nearly parallel
        pts = []
        ok = True
        for la, lb in ((a1, b1), (b1, a2), (a2, b2), (b2, a1)):
            p = _line_intersect(la["line"], lb["line"])
            if p is None: ok = False; break
            pts.append(p)
        if not ok: continue
        q = np.array(pts, np.float32)
        if not cv2.isContourConvex(q.reshape(-1, 1, 2)): continue
        area = cv2.contourArea(q) / float(sh * sw)
        if area < 0.2 or area > 1.6: continue
        if q[:, 0].min() < -0.2 * sw or q[:, 0].max() > 1.2 * sw or q[:, 1].min() < -0.2 * sh or q[:, 1].max() > 1.2 * sh:
            continue
        cands.append(_order_quad(q))
    return cands, edge_d, gray, sat


def _pp_contrast_map(small):
    blur = cv2.GaussianBlur(small, (5, 5), 0)
    hsv = cv2.cvtColor(blur, cv2.COLOR_RGB2HSV)
    gray = cv2.cvtColor(blur, cv2.COLOR_RGB2GRAY).astype(np.float32)
    return blur, gray, hsv[..., 1].astype(np.float32)

def _pp_sides(q, n=36):
    c = q.mean(0); out = []
    for i in range(4):
        a, b = q[i], q[(i + 1) % 4]; ab = b - a; L = float(np.hypot(*ab))
        nr = np.array([-ab[1], ab[0]]) / max(L, 1e-6)
        if np.dot(c - a, nr) < 0: nr = -nr
        ts = np.linspace(0.05, 0.95, n)[:, None]
        out.append((a + ab * ts, nr))
    return out

def _pp_samp(img, p):
    h, w = img.shape[:2]
    px, py = p[:, 0], p[:, 1]
    ok = (px >= 0) & (px < w) & (py >= 0) & (py < h)
    x = np.minimum(np.maximum(px, 0), w - 1).astype(np.intp); y = np.minimum(np.maximum(py, 0), h - 1).astype(np.intp)
    return img[y, x], ok

def _ppquad_score(blur, gray, sat, q, med=None, detail=False):
    """Mean signed paper/background contrast across the 4 sides minus 'outside still looks like paper'."""
    h, w = gray.shape
    if med is None:
        m = np.zeros((h, w), np.uint8); cv2.fillPoly(m, [q.astype(np.int32)], 255)
        m = cv2.erode(m, np.ones((9, 9), np.uint8)) > 0
        if m.sum() < 50: return -9.0
        med = np.median(blur[m], axis=0)
    cons, pens, inner = [], [], []
    for p, nr in _pp_sides(q):
        gi, vi = _pp_samp(gray, p + nr * 7); go, vo = _pp_samp(gray, p - nr * 7)
        si, _ = _pp_samp(sat, p + nr * 7); so, _ = _pp_samp(sat, p - nr * 7)
        v = vi & vo
        if v.sum() < 8:                       # side lies on / outside the picture border: neutral
            cons.append(0.30); pens.append(0.0); continue
        c = np.clip(((gi - go) + (so - si) * 0.6) / 45.0, -0.6, 1.0)[v]
        cons.append(float(c.mean()))
        ins = []
        for off in (8, 14, 22, 32):
            bi, vv = _pp_samp(blur, p + nr * off)
            if vv.any(): ins.append(bi[vv].astype(np.float32))
        if ins and sum(len(o) for o in ins) >= 12:
            mi = np.median(np.concatenate(ins), axis=0)           # band just inside the side must look like the sheet
            inner.append(float(np.clip((float(np.abs(mi - med).max()) - 38.0) / 40.0, 0.0, 1.0)))
        outs = []
        for off in (10, 18, 26, 40, 60, 90, 120):
            bo, vv = _pp_samp(blur, p - nr * off)
            if vv.any(): outs.append(bo[vv].astype(np.float32))
        if outs and sum(len(o) for o in outs) >= 12:
            mo = np.median(np.concatenate(outs), axis=0)          # median colour of the strip beyond this side
            d = float(np.abs(mo - med).max())
            pens.append(float(np.clip(1.0 - (d - 8.0) / 40.0, 0.0, 1.0)))
        else:
            pens.append(0.0)
    s = float(np.mean(cons)) - 2.0 * float(np.mean(pens)) - (1.0 * float(np.mean(inner)) + 2.0 * float(np.max(inner)) if inner else 0.0) + 0.6 * min(cv2.contourArea(q.astype(np.float32)) / (h * w), 1.0) + 0.5 * float(np.min(cons))
    return (s, cons, pens) if detail else s

def _pp_side_score(blur, gray, sat, a, b, c, med):
    """Quality of one side a->b of the sheet (c = a point inside): contrast, outside-not-paper, inside-is-paper."""
    ab = b - a; L = float(np.hypot(*ab))
    if L < 20: return -9.0
    nr = np.array([-ab[1], ab[0]]) / L
    if np.dot(c - a, nr) < 0: nr = -nr
    p = a + ab * np.linspace(0.05, 0.95, 28)[:, None]
    gi, vi = _pp_samp(gray, p + nr * 7); go, vo = _pp_samp(gray, p - nr * 7)
    si, _ = _pp_samp(sat, p + nr * 7); so, _ = _pp_samp(sat, p - nr * 7)
    v = vi & vo
    if v.sum() < 10: return 0.3
    con = float(np.clip(((gi - go) + (so - si) * 0.6) / 45.0, -0.6, 1.0)[v].mean())
    outs, ins = [], []
    for off in (10, 22, 40, 70):
        bo, vv = _pp_samp(blur, p - nr * off)
        if vv.any(): outs.append(bo[vv].astype(np.float32))
    sats = []
    for off in (8, 14, 22, 32):
        bi, vv = _pp_samp(blur, p + nr * off)
        if vv.any(): ins.append(bi[vv].astype(np.float32))
        sv, vv2 = _pp_samp(sat, p + nr * off)
        if vv2.any(): sats.append(sv[vv2])
    po = pi_ = 0.0
    if outs and sum(len(o) for o in outs) >= 12:
        d = float(np.abs(np.median(np.concatenate(outs), axis=0) - med).max()); po = float(np.clip(1.0 - (d - 8.0) / 40.0, 0.0, 1.0))
    if ins and sum(len(o) for o in ins) >= 12:
        d = float(np.abs(np.median(np.concatenate(ins), axis=0) - med).max()); pi_ = float(np.clip((d - 38.0) / 40.0, 0.0, 1.0))
    if sats and sum(len(x) for x in sats) >= 12:
        fr = float((np.concatenate(sats) > 80).mean())          # coloured (bedsheet-like) pixels just inside this side
        pi_ = max(pi_, float(np.clip((fr - 0.12) / 0.30, 0.0, 1.0)))
    return con - 2.0 * po - 2.0 * pi_


def _pp_mmed(vals, ok):
    """Median over axis 1 of vals (K,N,3) counting only entries where ok (K,N) is true."""
    x = np.where(ok[..., None], vals, np.inf)
    x.sort(axis=1)
    cnt = ok.sum(1)
    lo = np.maximum((cnt - 1) // 2, 0)[:, None, None]
    hi = np.maximum(cnt // 2, 0)[:, None, None]
    lo_v = np.take_along_axis(x, np.broadcast_to(lo, (x.shape[0], 1, 3)), 1)
    hi_v = np.take_along_axis(x, np.broadcast_to(hi, (x.shape[0], 1, 3)), 1)
    m = (lo_v + hi_v)[:, 0, :] / 2.0
    return np.where(np.isfinite(m), m, 0.0), cnt


def _pp_side_scores(blur, gray, sat, A, B, c, med):
    """Vectorised _pp_side_score for many candidate sides (A[k] -> B[k]) at once."""
    h, w = gray.shape
    K = len(A)
    AB = B - A
    L = np.hypot(AB[:, 0], AB[:, 1])
    nr = np.stack([-AB[:, 1], AB[:, 0]], 1) / np.maximum(L, 1e-6)[:, None]
    flip = ((c[None, :] - A) * nr).sum(1) < 0
    nr[flip] *= -1
    P = A[:, None, :] + AB[:, None, :] * np.linspace(0.05, 0.95, 28)[None, :, None]

    def S(img, off):
        Q = P + nr[:, None, :] * off
        qx, qy = Q[..., 0], Q[..., 1]
        ok = (qx >= 0) & (qx < w) & (qy >= 0) & (qy < h)
        x = np.minimum(np.maximum(qx, 0), w - 1).astype(np.intp)
        y = np.minimum(np.maximum(qy, 0), h - 1).astype(np.intp)
        return img[y, x].astype(np.float32), ok

    gi, vi = S(gray, 7); go, vo = S(gray, -7)
    si, _ = S(sat, 7); so, _ = S(sat, -7)
    v = vi & vo
    cnt = v.sum(1)
    con = (np.clip(((gi - go) + (so - si) * 0.6) / 45.0, -0.6, 1.0) * v).sum(1) / np.maximum(cnt, 1)
    ov, ook = [], []
    for off in (10, 22, 40, 70):
        a_, b_ = S(blur, -off); ov.append(a_); ook.append(b_)
    mo, co = _pp_mmed(np.concatenate(ov, 1), np.concatenate(ook, 1))
    po = np.where(co >= 12, np.clip(1.0 - (np.abs(mo - med[None, :]).max(1) - 8.0) / 40.0, 0.0, 1.0), 0.0)
    iv, iok, sv, sok = [], [], [], []
    for off in (8, 14, 22, 32):
        a_, b_ = S(blur, off); iv.append(a_); iok.append(b_)
        a2, b2 = S(sat, off); sv.append(a2); sok.append(b2)
    mi, ci = _pp_mmed(np.concatenate(iv, 1), np.concatenate(iok, 1))
    pin = np.where(ci >= 12, np.clip((np.abs(mi - med[None, :]).max(1) - 38.0) / 40.0, 0.0, 1.0), 0.0)
    sv = np.concatenate(sv, 1); sok = np.concatenate(sok, 1)
    cs = sok.sum(1)
    fr = ((sv > 80) & sok).sum(1) / np.maximum(cs, 1)
    pin = np.maximum(pin, np.where(cs >= 12, np.clip((fr - 0.12) / 0.30, 0.0, 1.0), 0.0))
    sc = con - 2.0 * po - 2.0 * pin
    sc = np.where(cnt < 10, 0.3, sc)
    return np.where(L < 20, -9.0, sc)


def _pp_refine_sides(blur, gray, sat, q, med):
    """Slide / tilt each side of the sheet on its own until it sits on the real paper edge, then re-intersect."""
    h, w = gray.shape
    q = q.astype(np.float32).copy()
    for S, SS, A, AS, reps in ((140, 10, 12.0, 4.0, 1), (24, 4, 3.0, 1.5, 1), (14, 3, 1.6, 0.8, 2), (6, 2, 0.8, 0.4, 2), (3, 1, 0.4, 0.2, 2)):
        for _ in range(reps):
            c = q.mean(0); lines = []
            for i in range(4):
                a, b = q[i], q[(i + 1) % 4]; ab = b - a; L = float(np.hypot(*ab))
                if L < 20: return q
                nr = np.array([-ab[1], ab[0]]) / L
                mid = (a + b) / 2.0
                angs = np.arange(-A, A + 1e-6, AS)
                shs = np.arange(-S, S + 1e-6, SS)
                A_l, B_l, pen = [], [], []
                for ang in angs:
                    cs, sn = np.cos(np.radians(ang)), np.sin(np.radians(ang))
                    R = np.array([[cs, -sn], [sn, cs]], np.float32)
                    a2 = mid + R @ (a - mid); b2 = mid + R @ (b - mid)
                    A_l.append(a2[None, :] + nr[None, :] * shs[:, None])
                    B_l.append(b2[None, :] + nr[None, :] * shs[:, None])
                    pen.append(0.002 * np.abs(shs) + 0.01 * abs(ang))
                A_all = np.concatenate(A_l).astype(np.float32); B_all = np.concatenate(B_l).astype(np.float32)
                scs = _pp_side_scores(blur, gray, sat, A_all, B_all, c, med) - np.concatenate(pen)
                k = int(np.argmax(scs)); bl = (A_all[k], B_all[k])
                lines.append(bl)
            nq = []
            for i in range(4):
                (a1, b1), (a2, b2) = lines[i - 1], lines[i]
                d1, d2 = b1 - a1, b2 - a2
                p = _line_intersect(np.array([d1[0], d1[1], a1[0], a1[1]], np.float64), np.array([d2[0], d2[1], a2[0], a2[1]], np.float64))
                if p is None: return q
                nq.append(p)
            nq = np.array(nq, np.float32)
            if not cv2.isContourConvex(nq.reshape(-1, 1, 2)): return q
            if np.abs(nq).max() > 3 * max(h, w): return q
            nq[:, 0] = np.clip(nq[:, 0], 0, w - 1); nq[:, 1] = np.clip(nq[:, 1], 0, h - 1)
            q = nq
    return q


def _pp_refine(blur, gray, sat, q, med):
    q = q.astype(np.float32).copy(); best = _ppquad_score(blur, gray, sat, q, med)
    for step in (4, 2):
        improved = True; it = 0
        while improved and it < 8:
            improved = False; it += 1
            for i in range(4):
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1)):
                    t = q.copy(); t[i] += (dx * step, dy * step)
                    if not cv2.isContourConvex(t.reshape(-1, 1, 2)): continue
                    if t[:, 0].min() < 0 or t[:, 1].min() < 0 or t[:, 0].max() > gray.shape[1] - 1 or t[:, 1].max() > gray.shape[0] - 1: continue
                    s = _ppquad_score(blur, gray, sat, t, med)
                    if s > best + 1e-4: best, q, improved = s, t, True
    return q, best



def _pp_seg_candidates(small):
    h,w=small.shape[:2]
    blur=cv2.GaussianBlur(small,(7,7),0)
    lab=cv2.cvtColor(blur,cv2.COLOR_RGB2LAB).astype(np.float32)
    L=lab[...,0]; ch=np.hypot(lab[...,1]-128,lab[...,2]-128)
    # paper model from the brightest, least coloured pixels
    thrL=np.percentile(L,55); bright=L>=thrL
    cmed=np.median(ch[bright]); 
    out=[]
    for ck in (1.6,2.4,3.4):
        for lk in (0.80,0.70):
            m=((ch<=max(cmed*ck,cmed+5))&(L>=np.percentile(L,55)*lk)).astype(np.uint8)*255
            m=cv2.morphologyEx(m,cv2.MORPH_CLOSE,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(15,15)))
            m=cv2.morphologyEx(m,cv2.MORPH_OPEN,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(11,11)))
            n,lbl,st,_=cv2.connectedComponentsWithStats(m)
            if n<2: continue
            # component that covers the centre, else the largest
            c=lbl[h//2,w//2]
            if c==0: c=1+int(np.argmax(st[1:,cv2.CC_STAT_AREA]))
            comp=(lbl==c).astype(np.uint8)*255
            cs,_=cv2.findContours(comp,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
            if not cs: continue
            cnt=max(cs,key=cv2.contourArea); hull=cv2.convexHull(cnt)
            if cv2.contourArea(hull)<0.15*h*w: continue
            ap=cv2.approxPolyDP(hull,0.03*cv2.arcLength(hull,True),True)
            q=ap.reshape(-1,2).astype(np.float32) if len(ap)==4 else cv2.boxPoints(cv2.minAreaRect(hull))
            out.append(q.astype(np.float32))
    return out


def _paper_quad_lines(a):
    """Adobe-Scan-like paper finder: Hough lines -> candidate quads -> contrast scoring -> corner refinement."""
    H, W = a.shape[:2]; f = min(1.0, 700.0 / max(H, W))
    small = cv2.resize(a, (max(1, int(W * f)), max(1, int(H * f))), interpolation=cv2.INTER_AREA) if f < 1 else a.copy()
    sh, sw = small.shape[:2]
    cands, ed, g, s_ = _pp_line_candidates(small)
    try:
        segq = _pp_seg_candidates(small)               # colour-based "paper blob" outlines (ignore ink lines)
    except Exception:
        segq = []
    if not cands and not segq: return None
    blur, gray, sat = _pp_contrast_map(small)
    pre = []
    if len(cands) > 220:                              # keep the biggest shapes only (the sheet is rarely small)
        cands = sorted(cands, key=lambda c_: -cv2.contourArea(np.asarray(c_, np.float32)))[:220]
    for q in cands:
        sup, con = _pp_support(ed, g, s_, q, sw, sh)
        pre.append((2 * sup + 1.5 * con + 0.8 * min(cv2.contourArea(q) / (sh * sw), 1.0), q))
    pre.sort(key=lambda t: -t[0])
    scored = []
    for _, q in pre[:30]:
        scored.append((_ppquad_score(blur, gray, sat, q), q))
    scored.sort(key=lambda t: -t[0])
    sseg = sorted([(_ppquad_score(blur, gray, sat, np.clip(q, 0, [sw - 1, sh - 1])), q) for q in segq], key=lambda t: -t[0])
    pool, seen = [], []
    for sc, q in scored[:1] + sseg[:2]:
        if any(np.abs(q - o).max() < 6 for o in seen): continue
        seen.append(q); pool.append((sc, q))
    out = []
    for sc, q in pool:
        q = q.copy(); q[:, 0] = np.clip(q[:, 0], 0, sw - 1); q[:, 1] = np.clip(q[:, 1], 0, sh - 1)
        m = np.zeros((sh, sw), np.uint8); cv2.fillPoly(m, [q.astype(np.int32)], 255)
        m = cv2.erode(m, np.ones((9, 9), np.uint8)) > 0
        med = np.median(blur[m], axis=0)
        q = _pp_refine_sides(blur, gray, sat, q, med)
        q, s2 = _pp_refine(blur, gray, sat, q, med)
        out.append((s2, q))
    out.sort(key=lambda t: -t[0])
    sc, q = out[0]
    frame = np.array([[0, 0], [sw - 1, 0], [sw - 1, sh - 1], [0, sh - 1]], np.float32)
    fsc = _ppquad_score(blur, gray, sat, frame)
    m = np.zeros((sh, sw), np.uint8); cv2.fillPoly(m, [q.astype(np.int32)], 255)
    inner_m = cv2.erode(m, np.ones((9, 9), np.uint8)) > 0
    outer_m = cv2.erode(cv2.bitwise_not(cv2.dilate(m, np.ones((9, 9), np.uint8))), np.ones((5, 5), np.uint8)) > 0
    ex = 0.0                                                         # how much of the cut-away part still looks like paper
    if outer_m.sum() > 0.03 * sh * sw and inner_m.sum() > 50:
        mdn = np.median(blur[inner_m], axis=0)
        ex = float((np.abs(blur[outer_m].astype(np.float32) - mdn).max(1) < 35).mean())
    if not ((sc >= fsc + 0.45 and ex < 0.6) or (ex < 0.25 and sc >= fsc - 0.1)):
        return None                                                  # not clearly better than "the picture is the page"
    return _order_quad(q.astype(np.float32) / f), sc


def _find_paper_quad_basic(a):
    """Corners (4x2, ordered TL TR BR BL, in the picture's own pixels) of the sheet of paper, or None."""
    try:
        h, w = a.shape[:2]
        small, f = _small(a, 700)
        sh, sw = small.shape[:2]
        gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_RGB2GRAY), (9, 9), 0)
        best = None
        t, m = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        masks = []
        if t >= 60:
            masks.append(cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (15, 15)),
                                          iterations=2))
        edges = cv2.Canny(gray, 40, 120)
        masks.append(cv2.morphologyEx(cv2.dilate(edges, np.ones((5, 5), np.uint8)), cv2.MORPH_CLOSE,
                                      cv2.getStructuringElement(cv2.MORPH_RECT, (25, 25)), iterations=2))
        for mk in masks:
            cs, _ = cv2.findContours(mk, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for c in sorted(cs, key=cv2.contourArea, reverse=True)[:3]:
                hull = cv2.convexHull(c)
                ratio = cv2.contourArea(hull) / float(sh * sw)
                if ratio < 0.25:
                    continue
                ap = cv2.approxPolyDP(hull, 0.02 * cv2.arcLength(hull, True), True)
                quad = ap.reshape(-1, 2) if len(ap) == 4 else cv2.boxPoints(cv2.minAreaRect(hull))
                q = _order_quad(quad) / f
                q[:, 0] = np.clip(q[:, 0], 0, w - 1)
                q[:, 1] = np.clip(q[:, 1], 0, h - 1)
                if best is None or ratio > best[0]:
                    best = (ratio, q)
                break
            if best is not None and best[0] > 0.45:
                break
        return None if best is None else (best[1], best[0])
    except Exception:
        return None


def find_paper_quad(a):
    """Corners (4x2, ordered TL TR BR BL, in the picture's own pixels) of the sheet of paper, or None.
    Uses the advanced line-based finder first and the simple outline finder as a fallback."""
    try:
        h, w = a.shape[:2]
        r = _paper_quad_lines(a)
        if r is not None:
            q, sc = r
            q = np.asarray(q, np.float32)
            q[:, 0] = np.clip(q[:, 0], 0, w - 1)
            q[:, 1] = np.clip(q[:, 1], 0, h - 1)
            ratio = cv2.contourArea(q.astype(np.float32)) / float(w * h)
            if sc >= 1.0 and ratio >= 0.3:
                return q, ratio
    except Exception:
        pass
    return _find_paper_quad_basic(a)


def warp_free(img, quad):
    """Straighten the area inside `quad` (any shape) into a rectangle of the natural size."""
    a = np.asarray(img.convert("RGB"))
    q = _order_quad(quad)
    wd = int(round(max(np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[3]))))
    ht = int(round(max(np.linalg.norm(q[3] - q[0]), np.linalg.norm(q[2] - q[1]))))
    wd, ht = max(16, wd), max(16, ht)
    dst = np.array([[0, 0], [wd - 1, 0], [wd - 1, ht - 1], [0, ht - 1]], np.float32)
    M = cv2.getPerspectiveTransform(q.astype(np.float32), dst)
    out = cv2.warpPerspective(a, M, (wd, ht), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(out)


def paper_quad_rel(img):
    """Detect the sheet once (on a fixed-size copy) and return (corners as fractions of the picture, ratio) or False.
    The same answer is then used for the preview and for the final PDF, so both always agree."""
    try:
        sm = img.convert("RGB")
        sm.thumbnail((1000, 1000), Image.BILINEAR, reducing_gap=3.0)
        a = np.asarray(sm)
        r = find_paper_quad(a)
        if not r:
            return False
        h, w = a.shape[:2]
        return (np.asarray(r[0], np.float32) / np.array([w, h], np.float32), float(r[1]))
    except Exception:
        return False


def crop_paper(a, found=None):
    """Find the sheet of paper in a photo and straighten it. Returns the input when unsure.
    `found` = result of paper_quad_rel (False = no sheet found); None = detect here."""
    try:
        h, w = a.shape[:2]
        if found is None:
            found = find_paper_quad(a)
        elif found is not False:
            found = (found[0] * np.array([w, h], np.float32), found[1])
        if not found:
            return a
        q, ratio = found
        wd = int(round(max(np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[3]))))
        ht = int(round(max(np.linalg.norm(q[3] - q[0]), np.linalg.norm(q[2] - q[1]))))
        if wd < 0.4 * w or ht < 0.4 * h:
            return a
        if ratio > 0.985 and abs(wd - w) < 0.02 * w and abs(ht - h) < 0.02 * h:
            return a                                   # the picture already is the page
        cx = q.mean(0)
        q = cx + (q - cx) * 0.992
        return np.asarray(warp_free(Image.fromarray(a), q))
    except Exception:
        return a


def adjust_levels(img, bright=0, contrast=0):
    """Brightness / contrast sliders (-50 .. 50) like a scanner app."""
    if not bright and not contrast:
        return img
    a = np.asarray(img).astype(np.float32)
    a = (a - 128.0) * (1.0 + contrast / 100.0) + 128.0 + bright * 1.6
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def enhance_page(img, mode="colour", crop=True, max_side=3300, soft=False):
    im = img.convert("RGB")
    if max(im.size) > max_side:
        im.thumbnail((max_side, max_side), RESAMPLE)
    a = np.asarray(im)
    if crop:
        a = crop_paper(a, None if crop is True else crop)
    if mode == "orig":
        return Image.fromarray(np.ascontiguousarray(a))
    n = flatten_light(a, 5.0 if soft else 38.0)          # soft = ID cards: keep the big photo area
    if not soft:
        n = clean_edges(n)
    g = n @ np.array([0.299, 0.587, 0.114], np.float32)
    if mode == "bw":
        t = np.clip((g - 0.45) / 0.30, 0, 1)
        out = t * t * (3 - 2 * t)
    elif mode == "gray":
        out = np.clip((g - 0.15) / 0.80, 0, 1) ** 1.6
    elif soft:
        out = np.clip((n - 0.05) / 0.93, 0, 1) ** 1.12
    else:
        out = np.clip((n - 0.12) / 0.80, 0, 1) ** 1.5
    u8 = (out * 255 + 0.5).astype(np.uint8)
    blur = cv2.GaussianBlur(u8, (0, 0), 1.2)
    u8 = cv2.addWeighted(u8, 1.6, blur, -0.6, 0)
    return Image.fromarray(u8, "L" if u8.ndim == 2 else "RGB")


class CleanPage:
    """One photographed / scanned page waiting to be cleaned."""

    def __init__(self, img, name):
        self.orig0 = img
        self.orig = img
        self.name = name
        self.quad = None               # corners chosen in the edge editor (None = automatic)
        self.status = "auto"
        self.cropped = None
        self._cache = None
        self._thumb = None
        self._auto = None              # (id of the picture, detected sheet)
        self._lock = threading.Lock()

    def auto_ready(self):
        return self._auto is not None and self._auto[0] == id(self.base())

    def auto_found(self):
        """Sheet outline for this page (detected once and remembered)."""
        with self._lock:
            b = self.base()
            if self._auto is None or self._auto[0] != id(b):
                self._auto = (id(b), paper_quad_rel(b))
            return self._auto[1]

    def _dirty(self):
        self._cache = self._thumb = None

    @property
    def source(self):
        return self.orig

    def recompute(self):
        self.cropped = warp_free(self.orig, self.quad) if self.quad is not None else None
        self._dirty()

    def base(self):
        return self.cropped if self.cropped is not None else self.orig

    @property
    def cur(self):                       # lets the Images -> PDF crop window edit this page too
        return self.base()

    @cur.setter
    def cur(self, value):
        self.orig, self.quad, self.cropped = value, None, None
        self._dirty()

    def reset(self):
        self.orig, self.quad, self.cropped, self.status = self.orig0, None, None, "auto"
        self._dirty()

    def rotate(self, deg):
        t = getattr(Image, "Transpose", Image)
        self.orig = self.orig.transpose(t.ROTATE_270 if deg % 360 == 90 else t.ROTATE_90)
        self.quad, self.cropped = None, None
        self._dirty()

    def preview(self, mode, crop, bright=0, contrast=0, side=1500):
        key = (mode, crop and self.quad is None, id(self.base()))
        if self._cache is None or self._cache[0] != key:
            sm = self.base().copy()
            sm.thumbnail((side, side), RESAMPLE)
            self._cache = (key, enhance_page(sm, mode, self.auto_found() if key[1] else False), sm)
        return adjust_levels(self._cache[1], bright, contrast)

    def source_preview(self):
        return self._cache[2] if self._cache else self.base()

    def thumb(self, size=(110, 150)):
        if self._thumb is None:
            t = self.base().copy()
            t.thumbnail(size, RESAMPLE)
            self._thumb = t
        return self._thumb


class PageEdgeEditor(CropEditor):
    """Adobe-Scan style edge picker for a page: 4 corner dots + 4 edge handles, auto-detect, zoom."""
    HEAD = "Drag the round dots (corners) or the square handles (edges) onto the edges of the page"
    ZOOM_ON = "Zoom to page"

    def __init__(self, app, item):
        self._saved = item.quad
        self._applied = False
        if item.quad is None:
            found = find_paper_quad(np.asarray(item.orig.convert("RGB")))
            item.quad = found[0] if found else None
        super().__init__(app, item)
        self.title("Crop the edges of the page")

    def destroy(self):
        if not self._applied:
            self.item.quad = self._saved
        super().destroy()

    def auto(self):
        found = find_paper_quad(np.asarray(self.src.convert("RGB")))
        if not found:
            messagebox.showinfo("Auto-detect", "Couldn't find the page edges automatically.\n"
                                "Drag the dots onto the corners of the page.", parent=self)
            return
        self.pts = [[float(x), float(y)] for x, y in order_points(found[0])]
        self.set_view()
        self.draw()

    def apply(self):
        self._applied = True
        super().apply()


def _embedded_page_image(page):
    """The scanned photo itself, when a PDF page is just one big picture."""
    try:
        imgs = list(page.images)
        if len(imgs) != 1:
            return None
        im = imgs[0].image
        pw, ph = float(page.mediabox.width), float(page.mediabox.height)
        if abs((im.width / float(im.height)) / (pw / ph) - 1) > 0.12:
            return None
        rot = int(page.rotation or 0) % 360
        im = normalize(im)
        return im.rotate(-rot, expand=True) if rot else im
    except Exception:
        return None


def pdf_to_images(path, password=""):
    """Every page of a PDF as a PIL image: the original photo when possible, else a rendering."""
    reader = None
    try:
        import pypdf
        reader = pypdf.PdfReader(path)
        if reader.is_encrypted and reader.decrypt(password or "") == 0:
            raise NeedPassword()
    except NeedPassword:
        raise
    except Exception:
        reader = None
    doc = [None]

    def pdfium_doc():
        if doc[0] is None:
            try:
                import pypdfium2 as pdfium
            except ImportError:
                raise NeedRenderer()
            try:
                doc[0] = pdfium.PdfDocument(path, password=password or None)
            except Exception as exc:
                if "password" in str(exc).lower():
                    raise NeedPassword()
                raise
        return doc[0]

    count = len(reader.pages) if reader is not None else len(pdfium_doc())
    out = []
    for i in range(count):
        img = _embedded_page_image(reader.pages[i]) if reader is not None else None
        if img is None:
            page = pdfium_doc()[i]
            w, h = page.get_size()
            scale = min(3300.0 / max(w, h), 220.0 / 72.0)
            img = page.render(scale=scale).to_pil().convert("RGB")
        out.append(img)
    return out


class PdfCleanupMixin:
    """Methods of the main window that belong to this feature."""


    # ------------------------------------------------------------ PDF clean up
    def add_clean_pdf(self, path):
        """Read every page of a PDF into the clean-up list. Returns the number of pages added."""
        import importlib
        abspath = os.path.abspath(path)
        pw = self.passwords.get(abspath, "")
        installed = False
        while True:
            try:
                imgs = pdf_to_images(path, pw)
                break
            except NeedPassword:
                dlg = PasswordDialog(self, os.path.basename(path), bool(pw))
                self.wait_window(dlg)
                if dlg.result is None:
                    return 0
                pw = dlg.result
                self.passwords[abspath] = pw
            except NeedRenderer:
                if installed or not messagebox.askyesno(
                        "One more package",
                        "This PDF is not just a photo, so it has to be rendered first.\n"
                        "That needs the 'pypdfium2' package.\n\nInstall it now?"):
                    if installed:
                        messagebox.showinfo("Restart needed", "Installed. Please close and reopen the app, then try again.")
                    return 0
                if not self.pip_install(["pypdfium2", "pypdf"]):
                    return 0
                installed = True
                importlib.invalidate_caches()
            except Exception as exc:
                messagebox.showerror("Could not read PDF", f"{os.path.basename(path)}\n\n{type(exc).__name__}: {exc}")
                return 0
        base = os.path.basename(path)
        for n, im in enumerate(imgs, 1):
            self.cleans.append(CleanPage(im, f"{base}  •  page {n}"))
        return len(imgs)

    def load_clean(self, paths):
        added = failed = 0
        self.config(cursor="watch")
        try:
            for p in paths:
                low = str(p).lower()
                self.set_status(f"Reading {os.path.basename(str(p))} …")
                if low.endswith(".pdf"):
                    n = self.add_clean_pdf(p)
                    added += n
                    failed += n == 0
                elif low.endswith(IMG_EXTS):
                    try:
                        with Image.open(p) as im:
                            im.load()
                            self.cleans.append(CleanPage(normalize(im), os.path.basename(str(p))))
                        added += 1
                    except Exception:
                        failed += 1
        finally:
            self.config(cursor="")
        if added:
            self.sel = len(self.cleans) - 1
        self.update_all()
        self.set_status(f"{len(self.cleans)} page(s) ready — press Clean & Open." if added
                        else "Nothing was added. Choose PDF files or pictures.")

    def rotate_clean(self, it, deg):
        it.rotate(deg)
        self.update_all()

    def fill_clean_list(self):
        if not self.cleans:
            self.empty_hint("No pages yet.\nPaste or add a PDF or a photo of a document.")
            return
        small = lambda parent, text, cmd, hov=GHOST_H: flat_button(
            parent, text, cmd, GHOST, hov, size=9, padx=7, pady=2)
        for n, it in enumerate(self.cleans):
            on = n == self.sel
            row = tk.Frame(self.linner, bg=CARD_BG, highlightthickness=2 if on else 1,
                           highlightbackground=ACCENT if on else BORDER)
            row.pack(fill="x", padx=6, pady=4)
            ph = ImageTk.PhotoImage(it.thumb())
            self.thumbs.append(ph)
            th = tk.Label(row, image=ph, bg=CARD_BG, cursor="hand2")
            th.grid(row=0, column=0, rowspan=4, padx=10, pady=10)
            t1 = tk.Label(row, text=f"Page {n + 1}", bg=CARD_BG, fg=TEXT, font=(FONT, 11, "bold"))
            t1.grid(row=0, column=1, sticky="sw", pady=(10, 0))
            t2 = tk.Label(row, text=it.name, bg=CARD_BG, fg=MUTED, font=(FONT, 9), wraplength=250,
                          justify="left")
            t2.grid(row=1, column=1, sticky="nw")
            self.make_draggable(row, (row, th, t1, t2), n)
            bar = tk.Frame(row, bg=CARD_BG)
            bar.grid(row=2, column=1, sticky="nw", pady=(4, 0))
            bar2 = tk.Frame(row, bg=CARD_BG)
            bar2.grid(row=3, column=1, sticky="nw", pady=(4, 8))
            for parent, items in (
                    (bar, (("⟲", lambda i=it: self.rotate_clean(i, -90), GHOST_H),
                           ("⟳", lambda i=it: self.rotate_clean(i, 90), GHOST_H),
                           ("⛶ Edges", lambda i=it: PageEdgeEditor(self, i), ACCENT),
                           ("✂ Crop", lambda i=it: RectCropEditor(self, i), GHOST_H))),
                    (bar2, (("↺ Reset", lambda i=it: (i.reset(), self.update_all()), GHOST_H),
                            ("✕", lambda i=it: self.remove(i), DANGER)))):
                for text, cmd, hov in items:
                    small(parent, text, cmd, hov).pack(side="left", padx=(0, 4))

    def _clean_prefetch(self):
        """Detect the page edges of all waiting pages in the background so the window never freezes."""
        if getattr(self, "_pf_thread", None) is not None and self._pf_thread.is_alive():
            return
        pend = [p for p in self.cleans if not p.auto_ready()]
        if not pend:
            return
        total = len(pend)
        state = {"done": 0}

        def work():
            for p in pend:
                try:
                    p.auto_found()
                except Exception:
                    pass
                state["done"] += 1

        self._pf_thread = threading.Thread(target=work, daemon=True)
        self._pf_thread.start()

        def poll():
            try:
                if self._pf_thread.is_alive():
                    self.set_status(f"Detecting page edges … {state['done']}/{total}")
                    self.after(200, poll)
                    return
                self.set_status(f"{len(self.cleans)} page(s) ready — press Clean & Open.")
                if self.mode == "clean":
                    left = [p for p in self.cleans if not p.auto_ready()]
                    self.refresh_clean_preview()
                    if left:
                        self._clean_prefetch()
            except Exception:
                pass

        self.after(200, poll)

    def refresh_clean_preview(self):
        if not self.cleans:
            pg = Image.new("RGB", (int(A4_W / 25.4 * 80), int(A4_H / 25.4 * 80)), "white")
            self.page_lbl.config(text="Page 0 / 0")
            self.draw_preview(pg, "Add a PDF or photo to clean it up")
            return
        self.sel = max(0, min(self.sel, len(self.cleans) - 1))
        it = self.cleans[self.sel]
        if self.clean_crop_var.get() and it.quad is None and not it.auto_ready():
            self.draw_preview(Image.new("RGB", (int(A4_W / 25.4 * 80), int(A4_H / 25.4 * 80)), "white"),
                              "Detecting page edges …  please wait")
            self.page_lbl.config(text=f"Page {self.sel + 1} / {len(self.cleans)}")
            self._clean_prefetch()
            return
        self.config(cursor="watch")
        try:
            pg = it.preview(CLEAN_MODES[self.clean_filter_var.get()], self.clean_crop_var.get(),
                            self.clean_bright_var.get(), self.clean_contrast_var.get())
        finally:
            self.config(cursor="")
        label = f"Page {self.sel + 1} / {len(self.cleans)}"
        if self.clean_compare_var.get():
            src = it.source_preview().convert("RGB")
            h = max(src.height, pg.height)
            side = Image.new("RGB", (src.width + pg.width + 30, h), (11, 18, 32))
            side.paste(src, (0, (h - src.height) // 2))
            side.paste(pg.convert("RGB"), (src.width + 30, (h - pg.height) // 2))
            pg = side
            label += "  •  left: original  |  right: cleaned"
        self.page_lbl.config(text=label)
        self.draw_preview(pg.convert("RGB"), None)
