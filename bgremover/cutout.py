"""Background removal with models that run on this computer."""

import hashlib
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

FOLDER = Path(__file__).parent.parent / "models"
RELEASE = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/"
SIDE = 1024
MEAN = np.array([0.485, 0.456, 0.406], np.float32)


@dataclass(frozen=True)
class Model:
    file: str
    url: str
    sha256: str
    std: tuple[float, float, float]
    sigmoid: bool


MODELS = {
    "manga": Model("isnet-anime.onnx", RELEASE + "isnet-anime.onnx",
                   "f15622d853e8260172812b657053460e20806f04b9e05147d49af7bed31a6e99",
                   (1, 1, 1), False),
    "general": Model("birefnet-lite.onnx", RELEASE + "BiRefNet-general-bb_swin_v1_tiny-epoch_232.onnx",
                     "5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333",
                     (0.229, 0.224, 0.225), True),
}

_lock = threading.Lock()  # one image at a time on the GPU
_sessions = {}


def is_downloaded(name: str) -> bool:
    return (FOLDER / MODELS[name].file).is_file()


def _download(model: Model, path: Path):
    print(f"Downloading {model.file} (first use only)...", flush=True)
    path.parent.mkdir(exist_ok=True)
    partial = path.with_suffix(".part")
    digest = hashlib.sha256()
    with urllib.request.urlopen(model.url, timeout=60) as response, partial.open("wb") as out:
        while block := response.read(1 << 20):
            digest.update(block)
            out.write(block)
    if digest.hexdigest() != model.sha256:
        partial.unlink()
        raise RuntimeError("The model download was damaged. Try again.")
    partial.replace(path)


def _session(name: str):
    if name not in _sessions:
        import onnxruntime as ort
        path = FOLDER / MODELS[name].file
        if not path.is_file():
            _download(MODELS[name], path)
        options = ort.SessionOptions()
        options.log_severity_level = 3
        _sessions[name] = ort.InferenceSession(
            str(path), options, providers=["DmlExecutionProvider", "CPUExecutionProvider"])
    return _sessions[name]


def make_mask(image: Image.Image, name: str = "manga") -> Image.Image:
    """Return a grayscale mask the size of `image`: white is kept, black is removed."""
    model = MODELS[name]
    small = image.convert("RGB").resize((SIDE, SIDE), Image.Resampling.LANCZOS)
    pixels = (np.asarray(small, np.float32) / 255 - MEAN) / np.array(model.std, np.float32)
    with _lock:
        session = _session(name)
        output = session.run(None, {session.get_inputs()[0].name: pixels.transpose(2, 0, 1)[None]})[0]
    result = output.squeeze().astype(np.float32)
    if model.sigmoid:
        result = 1 / (1 + np.exp(-result))
    result = np.clip(result, 0, 1)
    return Image.fromarray((result * 255).astype(np.uint8)).resize(image.size, Image.Resampling.LANCZOS)


def has_transparency(image: Image.Image) -> bool:
    """True if a real part of the image is already see-through."""
    return float((np.asarray(image.getchannel("A")) < 128).mean()) > 0.01
