"""AI tools: photo operations (enhance, background colour, ...), command understanding
(offline keywords or any OpenAI-compatible chat API such as Groq / Gemini / OpenAI)."""
import base64
import io
import json
import os
import re
import uuid
import urllib.error
import urllib.request

from PIL import ImageEnhance, ImageFilter

from printshop.config import Image, RESAMPLE, cv2, np

CFG_PATH = os.path.join(os.path.expanduser("~"), ".printshop_ai.json")

PROVIDERS = {
    "Offline (no AI key - simple commands)": ("", ""),
    "Groq  (free tier)": ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile"),
    "Google Gemini  (free tier)": ("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.0-flash"),
    "OpenAI / ChatGPT  (paid API)": ("https://api.openai.com/v1", "gpt-4o-mini"),
    "Custom (OpenAI-compatible)": ("", ""),
}


def load_config():
    cfg = {"provider": list(PROVIDERS)[0], "api_key": "", "model": "", "base_url": ""}
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as fh:
            cfg.update(json.load(fh))
    except Exception:
        pass
    return cfg


def save_config(cfg):
    try:
        with open(CFG_PATH, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        return True
    except Exception:
        return False


# ------------------------------------------------------------------ colours
COLORS = {
    "white": (255, 255, 255), "off white": (245, 245, 245), "cream": (255, 248, 220),
    "light blue": (135, 185, 235), "sky blue": (135, 185, 235), "dark blue": (0, 51, 140),
    "navy": (0, 32, 96), "blue": (30, 100, 200), "red": (200, 30, 30), "maroon": (128, 0, 32),
    "green": (30, 140, 60), "light grey": (220, 220, 220), "light gray": (220, 220, 220),
    "grey": (170, 170, 170), "gray": (170, 170, 170), "black": (0, 0, 0), "yellow": (250, 220, 40),
    "pink": (245, 160, 190), "orange": (245, 140, 30),
}


def parse_color(text):
    t = (text or "").lower()
    m = re.search(r"#([0-9a-f]{6})\b", t)
    if m:
        h = m.group(1)
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    for name in sorted(COLORS, key=len, reverse=True):
        if re.search(r"\b" + re.escape(name) + r"\b", t):
            return COLORS[name]
    return None


# --------------------------------------------------------------- image ops
def crop_ratio(img, w_mm=35.0, h_mm=45.0):
    """Crop (no resize) to the passport ratio, keeping a little more headroom."""
    im = img.convert("RGB")
    w, h = im.size
    target = w_mm / h_mm
    if w / h > target:
        nw = int(round(h * target))
        x0 = (w - nw) // 2
        return im.crop((x0, 0, x0 + nw, h))
    nh = int(round(w / target))
    y0 = int((h - nh) * 0.25)
    return im.crop((0, y0, w, y0 + nh))


def _grabcut_alpha(img):
    rgb = np.array(img.convert("RGB"))
    H, W = rgb.shape[:2]
    s = min(1.0, 640.0 / max(H, W))
    small = cv2.resize(rgb, (max(8, int(W * s)), max(8, int(H * s))), interpolation=cv2.INTER_AREA)
    h, w = small.shape[:2]
    bgr = cv2.cvtColor(small, cv2.COLOR_RGB2BGR)
    mask = np.full((h, w), cv2.GC_PR_BGD, np.uint8)
    mask[int(h * 0.10):, int(w * 0.16):int(w * 0.84)] = cv2.GC_PR_FGD
    mask[int(h * 0.50):, :] = cv2.GC_PR_FGD              # shoulders and clothes reach the sides
    mask[int(h * 0.93):, int(w * 0.14):int(w * 0.86)] = cv2.GC_FGD   # clothes at the bottom edge
    b = max(2, int(min(h, w) * 0.03))
    mask[:max(b, int(h * 0.07)), :] = cv2.GC_BGD
    mask[:, :b] = cv2.GC_BGD
    mask[:, w - b:] = cv2.GC_BGD
    # plain backdrop connected to the top / left / right edges is certainly background
    edge = np.concatenate([small[:b * 2, :].reshape(-1, 3), small[:, :b * 2].reshape(-1, 3),
                           small[:, w - b * 2:].reshape(-1, 3)]).astype(np.float32)
    bgc = np.median(edge, axis=0)
    close = (np.linalg.norm(small.astype(np.float32) - bgc, axis=2) < 16).astype(np.uint8)
    n, lab = cv2.connectedComponents(close, connectivity=4)
    touch = set(np.unique(lab[:b + 1, :])) | set(np.unique(lab[:, :b + 1])) | set(np.unique(lab[:, w - b - 1:]))
    touch.discard(0)
    if touch:
        mask[np.isin(lab, list(touch))] = cv2.GC_BGD
    bgd = np.zeros((1, 65), np.float64)
    fgd = np.zeros((1, 65), np.float64)
    cv2.grabCut(bgr, mask, None, bgd, fgd, 4, cv2.GC_INIT_WITH_MASK)
    fg = ((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD)).astype(np.uint8)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, k)
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, k)
    cnts, _ = cv2.findContours(fg, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return np.ones((H, W), np.float32)
    big = max(cnts, key=cv2.contourArea)
    filled = np.zeros_like(fg)
    cv2.drawContours(filled, [big], -1, 1, thickness=-1)
    filled = cv2.erode(filled, np.ones((3, 3), np.uint8))
    a = cv2.resize(filled.astype(np.float32), (W, H), interpolation=cv2.INTER_LINEAR)
    sigma = max(1.0, 0.003 * max(H, W))
    return np.clip(cv2.GaussianBlur(a, (0, 0), sigma), 0.0, 1.0)


def person_alpha(img):
    """Soft cut-out mask of the person. Uses rembg when installed, else a built-in method."""
    try:
        from rembg import remove                      # optional, much better edges
        rgba = remove(img.convert("RGB"))
        return np.array(rgba.convert("RGBA"))[:, :, 3].astype(np.float32) / 255.0
    except Exception:
        return _grabcut_alpha(img)


def _estimate_bg(rgb, a0):
    """Colour of the plain backdrop: median of the pixels the coarse mask calls background."""
    H, W = a0.shape
    out = a0 < 0.02
    out[int(H * 0.85):, :] = False                       # the person usually touches the bottom
    if out.sum() < 200:
        b = max(2, int(min(H, W) * 0.03))
        px = np.concatenate([rgb[:b].reshape(-1, 3), rgb[:, :b].reshape(-1, 3), rgb[:, W - b:].reshape(-1, 3)])
    else:
        px = rgb[out]
    return np.median(px.astype(np.float32), axis=0)


def _whiten_backdrop(img, color, bgc):
    """Backdrop is already about the wanted colour: only clean it to the exact colour.
    Pixels very close to the backdrop colour move to `color`; the person is not touched."""
    rgb = np.array(img.convert("RGB")).astype(np.float32)
    lab = cv2.cvtColor(rgb.astype(np.uint8), cv2.COLOR_RGB2LAB).astype(np.float32)
    lab_bg = cv2.cvtColor(np.array(bgc, np.uint8).reshape(1, 1, 3), cv2.COLOR_RGB2LAB).astype(np.float32)[0, 0]
    d = np.sqrt(((lab - lab_bg) ** 2).sum(axis=2))
    w = np.clip((14.0 - d) / 8.0, 0.0, 1.0)                 # 1 when within 6 of the backdrop, 0 beyond 14
    w = cv2.GaussianBlur(w, (0, 0), 0.8)[:, :, None]
    out = rgb * (1 - w) + np.array(color, np.float32)[None, None, :] * w
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))


def change_background(img, color):
    """Cut the person out with a soft, full-resolution edge and place them on `color`.
    Coarse mask (rembg or GrabCut) -> per-pixel 'mix' matting in a band around the edge
    (pixel = a * person + (1 - a) * backdrop) -> backdrop colour removed from the edge."""
    rgb = np.array(img.convert("RGB"))
    H, W = rgb.shape[:2]
    # plain backdrop already close to the wanted colour (e.g. white photo -> white): just clean it
    b = max(3, int(min(H, W) * 0.04))
    top = int(H * 0.4)                                   # shoulders reach the lower sides, so look at the top only
    edge = np.concatenate([rgb[:b].reshape(-1, 3), rgb[:top, :b].reshape(-1, 3), rgb[:top, W - b:].reshape(-1, 3)])
    bg_guess = np.median(edge, axis=0)
    if np.linalg.norm(bg_guess - np.array(color, np.float32)) < 70 and edge.std(axis=0).max() < 25:
        return _whiten_backdrop(img, color, bg_guess.astype(np.uint8))
    a0 = person_alpha(img).astype(np.float32)
    rgbf = rgb.astype(np.float32)
    R = max(5.0, 0.04 * max(H, W))
    solid = (a0 > 0.5).astype(np.uint8)
    sd = cv2.distanceTransform(solid, cv2.DIST_L2, 5) - cv2.distanceTransform(1 - solid, cv2.DIST_L2, 5)
    sig = max(3.0, R * 0.8)

    def local_colour(mask):
        num = cv2.GaussianBlur(rgbf * mask[:, :, None], (0, 0), sig)
        den = cv2.GaussianBlur(mask, (0, 0), sig)[:, :, None]
        return np.where(den > 1e-3, num / np.maximum(den, 1e-3), rgbf), den[:, :, 0]

    out_m = (sd < -R * 0.5).astype(np.float32)
    out_m[int(H * 0.9):, :] = 0
    if out_m.sum() < 100:
        bgc = _estimate_bg(rgb, a0)
        B = np.broadcast_to(bgc, rgbf.shape).copy()
    else:
        B, _ = local_colour(out_m)                          # backdrop colour (follows shadows / gradients)
        B = np.where(cv2.GaussianBlur(out_m, (0, 0), sig)[:, :, None] > 1e-3, B,
                     np.median(B[out_m > 0], axis=0))
    out_m_big = cv2.dilate((sd < 0).astype(np.uint8), np.ones((3, 3), np.uint8))
    F, _ = local_colour((sd > R * 0.6).astype(np.float32))  # person colour next to the edge
    FB = F - B
    nrm = (FB ** 2).sum(axis=2)
    proj = np.clip(((rgbf - B) * FB).sum(axis=2) / np.maximum(nrm, 1.0), 0.0, 1.0)
    coarse = np.clip(cv2.GaussianBlur(a0, (0, 0), 1.5), 0.0, 1.0)
    est = np.where(nrm > 45.0 ** 2, proj, coarse)         # person colour like the backdrop: keep the coarse mask
    near_bg = np.sqrt(((rgbf - B) ** 2).sum(axis=2)) < 20.0
    est = np.where(near_bg & (sd < 0), 0.0, est)          # still backdrop colour
    alpha = np.where(sd >= R, 1.0, np.where(sd <= -R, 0.0, est)).astype(np.float32)
    alpha = np.where(near_bg & (sd < 2 * R) & (nrm > 60.0 ** 2) & (out_m_big > 0), 0.0, alpha)   # backdrop patches
    alpha = cv2.GaussianBlur(alpha, (0, 0), 0.7)
    alpha = np.clip((alpha - 0.04) / 0.92, 0.0, 1.0)
    a3 = alpha[:, :, None]
    fg = np.clip((rgbf - (1 - a3) * B) / np.maximum(a3, 0.05), 0, 255)   # remove backdrop from edge pixels
    fg = np.where((a3 > 0.02) & (a3 < 0.98), fg, rgbf)
    bg = np.array(color, np.float32)[None, None, :]
    out = fg * a3 + bg * (1 - a3)
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))


def enhance(img):
    """Clean a low-quality / scanned photo: remove noise at native size, even out light and colour,
    enlarge with a sharp filter and restore edge detail on the brightness channel only."""
    a = np.array(img.convert("RGB"))
    h, w = a.shape[:2]
    g = cv2.cvtColor(a, cv2.COLOR_RGB2GRAY).astype(np.float32)
    grain = float(np.mean(np.abs(g - cv2.GaussianBlur(g, (0, 0), 1.0))))      # print dots / dither / noise
    st = float(np.clip((grain - 2.5) / 4.0, 0.0, 1.0))                        # 0 = clean photo, 1 = very grainy
    if st > 0:                                           # remove print-screen dots before they get enlarged
        a = cv2.GaussianBlur(a, (0, 0), 0.5 + 0.9 * st)
        a = cv2.bilateralFilter(a, 7, 25 + 35 * st, 5)
    a = cv2.fastNlMeansDenoisingColored(a, None, 3 + 4 * st, 3 + 4 * st, 7, 21)
    ycc = cv2.cvtColor(a, cv2.COLOR_RGB2YCrCb)
    y = ycc[:, :, 0].astype(np.float32)
    lo, hi = np.percentile(y, (0.5, 99.5))
    if hi - lo > 40:
        y = np.clip((y - lo) / (hi - lo), 0, 1) * 255.0
    y = y.astype(np.uint8)
    ycc[:, :, 0] = y
    a = cv2.cvtColor(ycc, cv2.COLOR_YCrCb2RGB)
    f = 1.0 if max(h, w) >= 1700 else min(4.0, 1700.0 / max(h, w))
    while f > 1.05:                                      # enlarge in steps of at most 2x
        step = min(2.0, f)
        a = cv2.resize(a, (int(a.shape[1] * step), int(a.shape[0] * step)), interpolation=cv2.INTER_LANCZOS4)
        f /= step
    ycc = cv2.cvtColor(a, cv2.COLOR_RGB2YCrCb)
    y = ycc[:, :, 0].astype(np.float32)
    sig = max(0.8, 0.0009 * max(a.shape[:2]))
    blur = cv2.GaussianBlur(y, (0, 0), sig)
    y = np.clip(y + (1.3 - 0.8 * st) * (y - blur), 0, 255)           # sharpen brightness only: no colour fringes
    ycc[:, :, 0] = y.astype(np.uint8)
    a = cv2.cvtColor(ycc, cv2.COLOR_YCrCb2RGB)
    hsv = cv2.cvtColor(a, cv2.COLOR_RGB2HSV).astype(np.float32)
    hsv[:, :, 1] = np.clip(hsv[:, :, 1] * 1.08, 0, 255)  # a touch more natural colour
    return Image.fromarray(cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB))


def _hex(col):
    return "#%02x%02x%02x" % tuple(col)


def restore_with_openai(img, cfg, color_text="white"):
    """Studio-quality restore through the OpenAI image-edit API (the same engine ChatGPT uses).
    Needs an OpenAI key (paid).  Raises RuntimeError with a readable message on any problem."""
    prov = cfg.get("provider", "")
    base = (cfg.get("base_url") or "").rstrip("/")
    if prov.startswith("OpenAI"):
        base = "https://api.openai.com/v1"
    if not cfg.get("api_key") or not base or not (prov.startswith("OpenAI") or prov.startswith("Custom")):
        raise RuntimeError("AI restore needs an OpenAI key: open ⚙ AI settings, choose “OpenAI / ChatGPT”")
    col = parse_color(color_text) or (255, 255, 255)
    cname = "pure white" if col == (255, 255, 255) else _hex(col)
    w, h = img.size
    size = "1024x1536" if h > w * 1.1 else ("1536x1024" if w > h * 1.1 else "1024x1024")
    im = img.convert("RGB")
    im.thumbnail((2000, 2000), RESAMPLE)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    prompt = ("Restore this passport / ID photo to clean studio quality. Make it sharp, high resolution and "
              "naturally lit, remove noise, scan marks and colour cast. Keep the person's face, expression, hair, "
              "glasses, jewellery and clothes exactly the same - do not change identity or features. "
              f"Replace the background with a plain, evenly lit {cname} background with no shadows. "
              "Keep the same head-and-shoulders framing.")
    model = cfg.get("image_model") or "gpt-image-1"
    boundary = uuid.uuid4().hex
    parts = []

    def field(name, value):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())

    for k, v in (("model", model), ("prompt", prompt), ("size", size), ("quality", "high"),
                 ("input_fidelity", "high"), ("n", "1")):
        field(k, v)
    parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="photo.png"\r\n'
                  "Content-Type: image/png\r\n\r\n").encode() + buf.getvalue() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        base + "/images/edits", data=b"".join(parts),
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary,
                 "Authorization": "Bearer " + cfg["api_key"]})
    try:
        with urllib.request.urlopen(req, timeout=240) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(_api_error(exc))
    item = data["data"][0]
    if item.get("b64_json"):
        raw = base64.b64decode(item["b64_json"])
    elif item.get("url"):
        with urllib.request.urlopen(item["url"], timeout=120) as r:
            raw = r.read()
    else:
        raise RuntimeError("OpenAI returned no picture")
    return Image.open(io.BytesIO(raw)).convert("RGB")


def _num(v, lo, hi, default):
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return default


def apply_op(img, name, args, cfg=None):
    args = args or {}
    if name == "local_restore":
        from printshop.features.ai_local import local_restore
        out = local_restore(img)
        c = args.get("color")
        return change_background(out, parse_color(c) or (255, 255, 255)) if c else out
    if name == "ai_restore":
        return restore_with_openai(img, cfg or {}, str(args.get("color") or "white"))
    if name == "enhance":
        return enhance(img)
    if name == "sharpen":
        return img.convert("RGB").filter(ImageFilter.UnsharpMask(radius=2, percent=160, threshold=2))
    if name == "denoise":
        return Image.fromarray(cv2.fastNlMeansDenoisingColored(np.array(img.convert("RGB")), None, 5, 5, 7, 21))
    if name == "upscale":
        f = _num(args.get("factor"), 1.1, 4.0, 2.0)
        f = min(f, 6000.0 / max(img.size))
        if f <= 1.02:
            return img
        return img.convert("RGB").resize((int(img.width * f), int(img.height * f)), RESAMPLE)
    if name == "brightness":
        return ImageEnhance.Brightness(img.convert("RGB")).enhance(1 + _num(args.get("value"), -80, 80, 20) / 100)
    if name == "contrast":
        return ImageEnhance.Contrast(img.convert("RGB")).enhance(1 + _num(args.get("value"), -80, 80, 20) / 100)
    if name == "bg_color":
        c = args.get("color")
        col = parse_color(c if isinstance(c, str) else "") or (255, 255, 255)
        return change_background(img, col)
    if name == "grayscale":
        return img.convert("L").convert("RGB")
    if name == "rotate":
        d = int(_num(args.get("degrees"), -360, 360, 90))
        return img.rotate(-d, expand=True)
    if name == "passport_crop":
        return crop_ratio(img)
    return img


IMAGE_OPS = {"local_restore", "ai_restore", "enhance", "sharpen", "denoise", "upscale", "brightness", "contrast",
             "bg_color", "grayscale", "rotate", "passport_crop"}
CONTROL = {"undo", "reset", "send_passport", "save"}
ALLOWED = IMAGE_OPS | CONTROL

LABELS = {"local_restore": "restored with the free local AI", "ai_restore": "restored to studio quality", "enhance": "quality enhanced", "sharpen": "sharpened", "denoise": "noise reduced",
          "upscale": "enlarged", "brightness": "brightness changed", "contrast": "contrast changed",
          "bg_color": "background changed", "grayscale": "turned black & white", "rotate": "rotated",
          "passport_crop": "cropped to 3.5 × 4.5 cm", "undo": "last change undone",
          "reset": "back to the original", "send_passport": "sent to the Passport Photos sheet",
          "save": "ready to save"}

HELP = ("I can do these on your photo:\n"
        "• “enhance the quality”  • “make the background blue / white / #1e5aa8”\n"
        "• “sharpen”, “remove noise”, “make it brighter”, “more contrast”, “black and white”\n"
        "• “crop to passport size”  • “make 8 passport copies” (sends it to the A4 sheet)\n"
        "• “undo”, “reset”, “save”   — add “all photos” to work on every photo.")


# ----------------------------------------------------------- offline parser
def _copies(t):
    m = re.search(r"\b(\d{1,2})\b", t)
    n = int(m.group(1)) if m else 4
    n = max(4, min(20, n))
    return ((n + 3) // 4) * 4


def plan_offline(text):
    t = (text or "").lower()
    acts = []
    scope = "all" if re.search(r"\b(all|every|each)\b", t) else "selected"
    if re.search(r"\bundo\b|revert last|go back", t):
        acts.append({"name": "undo", "args": {}})
    if re.search(r"\breset\b|original", t):
        acts.append({"name": "reset", "args": {}})
    if re.search(r"passport|3\.5|35 ?x ?45|id photo|visa photo", t) and re.search(r"crop|size|fit|resize|align", t):
        acts.append({"name": "passport_crop", "args": {}})
    if re.search(r"restore|chatgpt|chat gpt|studio|regenerat|ai quality|gfpgan|free ai|local ai", t):
        col = parse_color(t)
        local = re.search(r"local|free|gfpgan|offline", t) is not None
        acts.append({"name": "local_restore" if local else "ai_restore", "args": {"color": _hex(col) if col else "#ffffff"}})
    elif re.search(r"enhanc|improv|quality|clearer|\bhd\b|restor|better|fix", t) and "background" not in t.replace("quality", ""):
        acts.append({"name": "enhance", "args": {}})
    elif re.search(r"enhanc|quality|\bhd\b", t):
        acts.append({"name": "enhance", "args": {}})
    if re.search(r"sharp", t):
        acts.append({"name": "sharpen", "args": {}})
    if re.search(r"noise|grain|smooth", t):
        acts.append({"name": "denoise", "args": {}})
    if re.search(r"upscale|enlarge|bigger|resolution|zoom in", t):
        acts.append({"name": "upscale", "args": {"factor": 2}})
    if re.search(r"bright|lighter", t):
        acts.append({"name": "brightness", "args": {"value": 25}})
    if re.search(r"darker|darken", t):
        acts.append({"name": "brightness", "args": {"value": -25}})
    if re.search(r"contrast", t):
        acts.append({"name": "contrast", "args": {"value": -25 if re.search(r"less|lower|reduce", t) else 25}})
    if re.search(r"black and white|black & white|b&w|grayscale|gray scale|greyscale", t):
        acts.append({"name": "grayscale", "args": {}})
    m = re.search(r"rotate\s*(left|right|180|90)?", t)
    if m:
        d = {"left": -90, "right": 90, "180": 180, "90": 90}.get(m.group(1) or "right", 90)
        acts.append({"name": "rotate", "args": {"degrees": d}})
    if re.search(r"background|backdrop|\bbg\b", t):
        col = parse_color(t)
        acts.append({"name": "bg_color", "args": {"color": "#%02x%02x%02x" % (col or (255, 255, 255))}})
    if re.search(r"copies|copy|a4|sheet|print|send", t) and re.search(r"passport|copies|copy|sheet|a4", t):
        if not any(a["name"] == "passport_crop" for a in acts):
            pass
        acts.append({"name": "send_passport", "args": {"copies": _copies(t)}})
    if re.search(r"\bsave\b|download|export", t):
        acts.append({"name": "save", "args": {}})
    if not acts:
        return HELP, [], scope
    return "", acts, scope


# --------------------------------------------------------------- LLM parser
SYSTEM = (
    "You are the assistant inside a print-shop photo tool. The user chats about the photo they loaded. "
    "Answer ONLY with one JSON object: {\"reply\": \"short friendly answer\", \"scope\": \"selected\" or \"all\", "
    "\"actions\": [{\"name\": ..., \"args\": {...}}]}. Allowed action names and args: "
    "local_restore {color} (same as ai_restore but with the free model on this computer - use when the user says free / local / offline restore); ai_restore {color: background colour} (best quality: regenerates a clean studio photo with the OpenAI image model - use when the user wants ChatGPT-like / best / restored quality); enhance (offline quality improve: denoise, contrast, sharpen, upscale); sharpen; denoise; "
    "upscale {factor 1.1-4}; brightness {value -80..80}; contrast {value -80..80}; "
    "bg_color {color: a colour name or #rrggbb} (change/remove the background colour); grayscale; "
    "rotate {degrees: 90|-90|180}; passport_crop (crop to 3.5x4.5 cm passport ratio); "
    "undo; reset; send_passport {copies: 4|8|12|16|20} (put the photo on an A4 sheet in the Passport Photos tab); save. "
    "Use scope \"all\" only if the user says all photos. Use an empty actions list for ordinary questions "
    "and just answer in reply. For a typical passport photo request you may chain: passport_crop, enhance, bg_color white. "
    "No text outside the JSON.")


def _api_error(exc):
    try:
        msg = json.loads(exc.read().decode("utf-8", "ignore")).get("error", {}).get("message", "")
    except Exception:
        msg = ""
    if exc.code == 429 and "credit" in msg.lower():
        return "your AI account has no credits left - add credits on the provider's billing page, or choose Offline / a free service in ⚙ AI settings"
    if exc.code in (401, 403):
        return "the AI key was refused - check the key and the SERVICE in ⚙ AI settings"
    return f"HTTP {exc.code} {msg[:160]}"


def plan_llm(cfg, history, text):
    base = (cfg.get("base_url") or PROVIDERS.get(cfg.get("provider"), ("", ""))[0]).rstrip("/")
    if not base and cfg.get("provider", "").startswith("Custom"):
        base = "https://api.openai.com/v1"
    model = cfg.get("model") or PROVIDERS.get(cfg.get("provider"), ("", ""))[1]
    if not model and cfg.get("provider", "").startswith("Custom"):
        model = "gpt-4o-mini"
    missing = [n for n, v in (("API key", cfg.get("api_key")), ("model", model), ("address", base)) if not v]
    if missing:
        raise RuntimeError("missing " + ", ".join(missing) + " - open ⚙ AI settings, choose "
                           "“OpenAI / ChatGPT” (or Groq / Gemini) and press Save")
    body = {"model": model, "temperature": 0.2,
            "messages": [{"role": "system", "content": SYSTEM}] + history[-8:] + [{"role": "user", "content": text}]}
    req = urllib.request.Request(
        base + "/chat/completions", data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + cfg["api_key"]})
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(_api_error(exc))
    content = data["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", content, re.S)
    obj = json.loads(m.group(0)) if m else {"reply": content, "actions": []}
    acts = []
    for a in obj.get("actions") or []:
        if isinstance(a, dict) and a.get("name") in ALLOWED:
            acts.append({"name": a["name"], "args": a.get("args") if isinstance(a.get("args"), dict) else {}})
    scope = "all" if obj.get("scope") == "all" else "selected"
    return str(obj.get("reply") or ""), acts, scope


_ORDER = {"local_restore": 2, "ai_restore": 2, "passport_crop": 0, "rotate": 1, "bg_color": 2, "denoise": 3, "enhance": 3, "upscale": 4,
          "sharpen": 5, "brightness": 6, "contrast": 6, "grayscale": 7}


def order_actions(acts):
    """Inside every run of picture edits: crop first, then background (on the original pixels),
    then quality, then tone. Undo / send / save keep their place."""
    out, run = [], []
    for a in acts + [None]:
        if a is not None and a["name"] in IMAGE_OPS:
            run.append(a)
            continue
        if any(x["name"] in ("ai_restore", "local_restore") for x in run):
            col = next((x["args"].get("color") for x in run if x["name"] == "bg_color" and x.get("args")), None)
            run = [x for x in run if x["name"] not in ("enhance", "denoise", "sharpen", "upscale", "bg_color")]
            for x in run:
                if x["name"] in ("ai_restore", "local_restore") and col:
                    x["args"] = dict(x.get("args") or {}, color=col)
        out += sorted(run, key=lambda x: _ORDER.get(x["name"], 9))
        run = []
        if a is not None:
            out.append(a)
    return out


def plan(cfg, history, text):
    """Return (reply, actions, scope, note)."""
    r, a, s, n = _plan(cfg, history, text)
    return r, order_actions(a), s, n


def _plan(cfg, history, text):
    if cfg.get("api_key") and not cfg.get("provider", "").startswith("Offline"):
        try:
            r, a, s = plan_llm(cfg, history, text)
            return r, a, s, ""
        except Exception as exc:
            r, a, s = plan_offline(text)
            return r, a, s, f"(AI service not reachable: {exc} — used offline commands)"
    r, a, s = plan_offline(text)
    return r, a, s, ""