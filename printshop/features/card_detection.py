"""ID-card detection (GrabCut / edges) and perspective straightening."""
from printshop.config import Image, cv2, np
from printshop.utils import order_points


def _otsu(vals):
    t, _ = cv2.threshold(vals.reshape(-1, 1).astype(np.uint8), 0, 255,
                         cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return t


def _rect_ok(rect, img_area, lo=1.3, hi=2.1, min_frac=0.02, max_frac=0.85):
    rw, rh = rect[1]
    if min(rw, rh) <= 0:
        return False
    ratio = max(rw, rh) / min(rw, rh)
    return lo <= ratio <= hi and min_frac * img_area <= rw * rh <= max_frac * img_area


def _seed_rects(small):
    """Rough rectangles (x, y, w, h) that probably contain the card."""
    sh, sw = small.shape[:2]
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    seeds = []
    k = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    for t in range(150, 235, 10):
        mk = ((hsv[..., 2] > t) & (hsv[..., 1] < 55)).astype(np.uint8) * 255
        mk = cv2.morphologyEx(mk, cv2.MORPH_CLOSE, k, iterations=3)
        mk = cv2.morphologyEx(mk, cv2.MORPH_OPEN, k)
        cnts, _ = cv2.findContours(mk, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in cnts:
            hull = cv2.convexHull(c)
            r = cv2.minAreaRect(hull)
            if not _rect_ok(r, sw * sh, 1.3, 2.1, 0.02, 0.5):
                continue
            fill = cv2.contourArea(hull) / (r[1][0] * r[1][1])
            if fill < 0.75:
                continue
            ratio = max(r[1]) / min(r[1])
            score = fill * max(0.05, 1 - abs(ratio - 1.65)) * np.sqrt(r[1][0] * r[1][1])
            x, y, w, h = cv2.boundingRect(hull)
            seeds.append((score, (x, y, w, h)))
    seeds.sort(key=lambda s: -s[0])
    out = [r for _, r in seeds[:4]]
    out.append((int(sw * 0.1), int(sh * 0.1), int(sw * 0.8), int(sh * 0.8)))
    out.append((int(sw * 0.2), int(sh * 0.25), int(sw * 0.6), int(sh * 0.5)))
    return out


def _grabcut_quad(small, seed):
    sh, sw = small.shape[:2]
    x, y, w, h = seed
    px, py = int(w * 0.5), int(h * 0.5)
    x0, y0 = max(1, x - px), max(1, y - py)
    x1, y1 = min(sw - 2, x + w + px), min(sh - 2, y + h + py)
    rect = (x0, y0, x1 - x0, y1 - y0)
    if rect[2] < 20 or rect[3] < 20:
        return None
    mask = np.zeros((sh, sw), np.uint8)
    bgm, fgm = np.zeros((1, 65)), np.zeros((1, 65))
    cv2.grabCut(small, mask, rect, bgm, fgm, 3, cv2.GC_INIT_WITH_RECT)
    mk = ((mask == 1) | (mask == 3)).astype(np.uint8) * 255
    mk = cv2.morphologyEx(mk, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
    cnts, _ = cv2.findContours(mk, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return None
    c = max(cnts, key=cv2.contourArea)
    region = np.zeros_like(mk)
    cv2.drawContours(region, [c], -1, 255, -1)
    V = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)[..., 2]
    sel = region > 0
    if sel.sum() < 100:
        return None
    sel &= V > _otsu(V[sel])
    br = sel.astype(np.uint8) * 255
    br = cv2.morphologyEx(br, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8), iterations=2)
    br = cv2.morphologyEx(br, cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
    cnts, _ = cv2.findContours(br, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return None
    c = max(cnts, key=cv2.contourArea)
    rect = cv2.minAreaRect(cv2.convexHull(c))
    return order_points(cv2.boxPoints(rect))


def _snap_quad(small, quad, search=14, wide=44):
    """Nudge each edge onto the strongest dark-to-bright step (outside -> inside)."""
    gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_RGB2GRAY), (0, 0), 1.5).astype(np.float32)
    sh, sw = gray.shape
    centre = quad.mean(axis=0)
    lines = []
    for i in range(4):
        p0, p1 = quad[i], quad[(i + 1) % 4]
        d = p1 - p0
        L = float(np.linalg.norm(d))
        if L < 10:
            return quad
        d = d / L
        n = np.array([-d[1], d[0]], dtype="float32")
        if np.dot(centre - (p0 + p1) / 2, n) < 0:
            n = -n                                  # n points inward
        ss = np.arange(-wide, wide + 1)
        offs, bases = [], []
        for f in np.linspace(0.15, 0.85, 30):
            base = p0 + d * (L * f)
            xs = np.clip((base[0] + n[0] * ss).round().astype(int), 0, sw - 1)
            ys = np.clip((base[1] + n[1] * ss).round().astype(int), 0, sh - 1)
            prof = gray[ys, xs]
            grad = prof[4:] - prof[:-4]             # brighter further inside
            near = np.abs(ss[2:-2]) <= search       # gradient edge only searched close by
            gmasked = np.where(near, grad, -1e9)
            gmax = float(gmasked.max())
            cands = []
            if gmax > 10:
                cands.append(float(ss[int(np.argmax(gmasked)) + 2]))
            # walk outward from inside the card until the white stock ends (stays darker >= 4 px)
            ref_idx = np.where((ss >= 6) & (ss <= 16))[0]
            if len(ref_idx) > 0:
                ref = float(np.median(prof[ref_idx]))
                dark = prof < 0.9 * ref
                for idx in range(int(ref_idx[-1]), 7, -1):
                    if dark[idx - 7: idx + 1].all():
                        cands.append(float(ss[idx - 7]))
                        break
            if cands:
                offs.append(max(cands))
                bases.append(base)
        keep = None
        if len(offs) >= 8:
            med = float(np.median(offs))
            keep = [b + n * o for b, o in zip(bases, offs) if abs(o - med) <= 3]
        if keep is None or len(keep) < 8:
            lines.append((p0.astype("float32"), d.astype("float32")))
            continue
        vx, vy, x0, y0 = cv2.fitLine(np.array(keep, dtype="float32"), cv2.DIST_L2, 0, 0.01, 0.01).ravel()
        lines.append((np.array([x0, y0], dtype="float32"), np.array([vx, vy], dtype="float32")))
    out = []
    for i in range(4):
        (a, da), (b, db) = lines[i - 1], lines[i]
        M = np.array([[da[0], -db[0]], [da[1], -db[1]]], dtype="float32")
        if abs(np.linalg.det(M)) < 1e-3:
            return quad
        t = np.linalg.solve(M, b - a)
        out.append(a + da * t[0])
    snapped = np.array(out, dtype="float32")
    if np.linalg.norm(snapped - quad, axis=1).max() > wide * 1.3:
        return quad
    return order_points(snapped)


def _edge_strength(small, p0, p1, inward):
    gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_RGB2GRAY), (0, 0), 1.5).astype(np.float32)
    h, w = gray.shape
    vals = []
    for f in np.linspace(0.15, 0.85, 20):
        b = p0 + (p1 - p0) * f
        a = b - inward * 6
        c = b + inward * 6
        vals.append(gray[int(np.clip(c[1], 0, h - 1)), int(np.clip(c[0], 0, w - 1))]
                    - gray[int(np.clip(a[1], 0, h - 1)), int(np.clip(a[0], 0, w - 1))])
    return float(np.mean(vals))


def _fix_aspect(small, q, max_ratio=1.8, target=1.65):
    """If the box is too elongated, pull in the long side whose edge is weaker."""
    q = order_points(q).astype("float32")
    tl, tr, br, bl = q
    width = (np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2
    height = (np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2
    if max(width, height) / max(1.0, min(width, height)) <= max_ratio:
        return q
    if width >= height:
        d = ((tr + br) / 2 - (tl + bl) / 2)
        d /= np.linalg.norm(d)
        delta = width - target * height
        s_left = _edge_strength(small, tl, bl, d)
        s_right = _edge_strength(small, tr, br, -d)
        if s_left <= s_right:
            tl, bl = tl + d * delta, bl + d * delta
        else:
            tr, br = tr - d * delta, br - d * delta
    else:
        d = ((bl + br) / 2 - (tl + tr) / 2)
        d /= np.linalg.norm(d)
        delta = height - target * width
        s_top = _edge_strength(small, tl, tr, d)
        s_bot = _edge_strength(small, bl, br, -d)
        if s_top <= s_bot:
            tl, tr = tl + d * delta, tr + d * delta
        else:
            bl, br = bl - d * delta, br - d * delta
    return np.array([tl, tr, br, bl], dtype="float32")


def _white_fraction(small, quad):
    """Share of the quad's interior that looks like white card stock."""
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    m = np.zeros(hsv.shape[:2], np.uint8)
    cv2.fillPoly(m, [np.round(quad).astype(np.int32)], 255)
    m = cv2.erode(m, np.ones((9, 9), np.uint8)) > 0
    if m.sum() == 0:
        return 0.0
    V, S = hsv[..., 2][m], hsv[..., 1][m]
    return float(((V > 110) & (S < 75)).mean())


def _edge_contrast(small, quad):
    """Brightness inside the quad minus a ring just outside it."""
    V = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)[..., 2]
    m = np.zeros(V.shape, np.uint8)
    cv2.fillPoly(m, [np.round(quad).astype(np.int32)], 255)
    inner = cv2.erode(m, np.ones((9, 9), np.uint8))
    ring = cv2.dilate(m, np.ones((21, 21), np.uint8)) - cv2.dilate(m, np.ones((5, 5), np.uint8))
    if inner.sum() == 0 or ring.sum() == 0:
        return -999.0
    return float(V[inner > 0].mean() - V[ring > 0].mean())


def _border_card_fraction(small, band=0.04):
    """Share of the picture's outer rim that looks like white card stock."""
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    H, W = hsv.shape[:2]
    b = max(2, int(min(H, W) * band))
    ring = np.ones((H, W), bool)
    ring[b:-b, b:-b] = False
    V, S = hsv[..., 2][ring], hsv[..., 1][ring]
    return float(((V > 110) & (S < 75)).mean())


def detect_card_quad(pil_img):
    """Return 4 corner points (original image coords) of the card, or None."""
    rgb = np.array(pil_img.convert("RGB"))
    H, W = rgb.shape[:2]
    k = min(1.0, 560.0 / max(H, W))
    small = cv2.resize(rgb, (int(W * k), int(H * k)), interpolation=cv2.INTER_AREA) if k < 1 else rgb
    sh, sw = small.shape[:2]
    best, best_score = None, -1e9
    for seed in _seed_rects(small):
        try:
            q = _grabcut_quad(small, seed)
            if q is None:
                continue
            q = _snap_quad(small, q)
            q = _fix_aspect(small, q)
            rect = cv2.minAreaRect(q.astype("float32"))
            if not _rect_ok(rect, sw * sh, 1.3, 2.1, 0.03, 0.4):
                continue
            ratio = max(rect[1]) / min(rect[1])
            if _white_fraction(small, q) < 0.72:
                continue
            score = _edge_contrast(small, q) - 40 * abs(ratio - 1.65)
            if score > best_score:
                best, best_score = q, score
            if best_score > 20:
                break                                  # clear winner, skip other seeds
        except Exception:
            continue
    # An already-cropped card photo: the card fills the whole picture, so there is no edge to find.
    # Use the whole picture instead of a piece of the card.
    aspect = max(sw, sh) / float(min(sw, sh))
    if 1.35 <= aspect <= 1.85 and _border_card_fraction(small) >= 0.85:
        if best is None or cv2.contourArea(best.astype("float32")) < 0.75 * sw * sh:
            e = 0.006
            x0, y0, x1, y1 = sw * e, sh * e, sw * (1 - e), sh * (1 - e)
            return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype="float32") / k
    if best is None:
        return None
    c = best.mean(axis=0)
    best = c + (best - c) * 0.99                       # trim 1% to drop edge fringe
    return best / k


def warp_card(pil_img, quad, out_w=1011, out_h=638):
    """Perspective-correct the quad into a landscape card image."""
    q = order_points(quad)
    if np.linalg.norm(q[3] - q[0]) > np.linalg.norm(q[1] - q[0]):
        q = np.roll(q, -1, axis=0)  # make the long side the top edge
    dst = np.array([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]], dtype="float32")
    M = cv2.getPerspectiveTransform(q, dst)
    out = cv2.warpPerspective(
        np.array(pil_img.convert("RGB")), M, (out_w, out_h),
        flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE,
    )
    return Image.fromarray(out)
