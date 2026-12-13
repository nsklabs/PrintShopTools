"""Free local AI restore: GFPGAN (face restoration) + Real-ESRGAN (sharp enlargement).
Runs on this computer, no key, no cost.  Needs a one-time install (see install_hint)."""
import importlib.util
import os
import sys
import types
import urllib.request

from printshop.config import Image, cv2, np

MODEL_DIR = os.path.join(os.path.expanduser("~"), ".printshop_models")
GFPGAN_URL = "https://github.com/TencentARC/GFPGAN/releases/download/v1.3.0/GFPGANv1.3.pth"
ESRGAN_URL = "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.1/RealESRGAN_x2plus.pth"
PACKAGES = ["torch", "torchvision", "gfpgan", "realesrgan"]

_RESTORER = None


def available():
    """True when the free local AI packages are installed (nothing heavy is imported here)."""
    return all(importlib.util.find_spec(n) is not None for n in ("torch", "torchvision", "gfpgan", "realesrgan"))


def install_hint():
    return ("The free local AI is not installed yet. In the AI tab press “⬇ Install free AI” "
            "(one time, about 1-2 GB), or run:  pip install " + " ".join(PACKAGES))


def _shim_torchvision():
    """basicsr (used by GFPGAN) imports a module that new torchvision versions renamed."""
    name = "torchvision.transforms.functional_tensor"
    if name in sys.modules:
        return
    try:
        importlib.import_module(name)
    except ImportError:
        import torchvision.transforms.functional as F
        mod = types.ModuleType(name)
        mod.rgb_to_grayscale = F.rgb_to_grayscale
        sys.modules[name] = mod


def _download(url):
    os.makedirs(MODEL_DIR, exist_ok=True)
    path = os.path.join(MODEL_DIR, url.rsplit("/", 1)[-1])
    if os.path.isfile(path) and os.path.getsize(path) > 1_000_000:
        return path
    tmp = path + ".part"
    with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as fh:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
    os.replace(tmp, path)
    return path


def _restorer():
    global _RESTORER
    if _RESTORER is not None:
        return _RESTORER
    if not available():
        raise RuntimeError(install_hint())
    _shim_torchvision()
    import torch
    from basicsr.archs.rrdbnet_arch import RRDBNet
    from gfpgan import GFPGANer
    from realesrgan import RealESRGANer
    gpu = torch.cuda.is_available()
    try:
        gfp_path, esr_path = _download(GFPGAN_URL), _download(ESRGAN_URL)
    except Exception as exc:
        raise RuntimeError(f"could not download the AI model files ({exc}). Check the internet connection once; "
                           f"they are then kept in {MODEL_DIR}")
    bg = RealESRGANer(scale=2, model_path=esr_path, tile=256, tile_pad=10, pre_pad=0, half=gpu,
                      model=RRDBNet(num_in_ch=3, num_out_ch=3, num_feat=64, num_block=23, num_grow_ch=32, scale=2))
    _RESTORER = GFPGANer(model_path=gfp_path, upscale=2, arch="clean", channel_multiplier=2, bg_upsampler=bg)
    return _RESTORER


def local_restore(img):
    """Return the photo with the face restored and the rest enlarged 2x (RGB PIL image)."""
    rest = _restorer()
    bgr = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2BGR)
    if max(bgr.shape[:2]) > 1400:                        # keep CPU time reasonable
        f = 1400.0 / max(bgr.shape[:2])
        bgr = cv2.resize(bgr, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    _, _, out = rest.enhance(bgr, has_aligned=False, only_center_face=True, paste_back=True)
    if out is None:
        raise RuntimeError("no face found in the photo")
    return Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB))