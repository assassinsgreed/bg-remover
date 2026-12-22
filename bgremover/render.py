"""Turn an image, its mask and a placement into card art. Previews and saved files both use this."""

import io
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageFilter
from scipy import ndimage

from . import aseprite

KINDS = ("character", "stand", "effect", "item")
CARD = (142, 190)  # 2x size; placements use these units
MAX_CANVAS = 4096
BUNDLED = Path(__file__).parent.parent / "templates"


def jojoker_dir() -> Path:
    default = Path(os.environ.get("APPDATA", "")) / "Balatro" / "Mods" / "JoJoker"
    return Path(os.environ.get("JOJOKER_DIR") or default)


def load_template(kind: str, scale: int) -> aseprite.Template:
    if kind not in KINDS:
        raise ValueError(f"Unknown card type: {kind}")
    name = f"{kind}_template.aseprite"
    live = jojoker_dir() / "assets" / f"{scale}x" / "templates" / name
    path = live if live.is_file() else BUNDLED / f"{scale}x" / name
    return aseprite.read_template(path.read_bytes())


@dataclass(frozen=True)
class Placement:
    """Where the whole source image lands on the canvas, in 2x pixels."""
    x: float
    y: float
    w: float
    h: float
    flip: bool = False


def cut(source: Image.Image, mask: Image.Image, trim: int = 0) -> Image.Image:
    """Apply the mask and stop the old background's color from showing along the edge."""
    alpha = ImageChops.multiply(source.getchannel("A"), mask)
    if trim:
        alpha = alpha.filter(ImageFilter.MinFilter(2 * trim + 1))
    a = np.asarray(alpha)
    rgb = np.asarray(source.convert("RGB")).copy()
    solid = a >= 250
    if solid.any() and not solid.all():
        # Edge pixels are a blend of the art and the background, so borrow the nearest solid color.
        near = ndimage.binary_dilation(solid, iterations=6) & ~solid & (a > 0)
        if near.any():
            rows, cols = ndimage.distance_transform_edt(~solid, return_distances=False, return_indices=True)
            rgb[near] = rgb[rows[near], cols[near]]
    result = Image.fromarray(rgb).convert("RGBA")
    result.putalpha(alpha)
    return result


def place(cutout: Image.Image, placement: Placement, size: tuple[int, int], scale: int) -> Image.Image:
    """Draw the cutout on an empty canvas. `size` is the canvas in output pixels."""
    canvas = Image.new("RGBA", size)
    k = scale / 2
    left, top = round(placement.x * k), round(placement.y * k)
    width, height = max(1, round(placement.w * k)), max(1, round(placement.h * k))
    if placement.flip:
        cutout = cutout.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    # Only resample what is visible, so zooming far in stays cheap.
    x0, y0 = max(left, 0), max(top, 0)
    x1, y1 = min(left + width, size[0]), min(top + height, size[1])
    if x0 >= x1 or y0 >= y1:
        return canvas
    sx, sy = cutout.width / width, cutout.height / height
    box = ((x0 - left) * sx, (y0 - top) * sy,
           min((x1 - left) * sx, cutout.width), min((y1 - top) * sy, cutout.height))
    art = cutout.resize((x1 - x0, y1 - y0), Image.Resampling.LANCZOS, box=box)
    # Sharp resizing leaves a barely visible ring around the art. Clear it.
    art.putalpha(art.getchannel("A").point(lambda alpha: 0 if alpha < 10 else alpha))
    canvas.paste(art, (x0, y0))
    return canvas


def inside_frame(template: aseprite.Template) -> Image.Image:
    """White wherever art may go: everything except the area outside the card's border."""
    empty = np.asarray(template.layer(aseprite.FRAME_LAYER).getchannel("A")) == 0
    labels, _ = ndimage.label(empty)
    edge = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    outside = np.isin(labels, edge[edge > 0])
    return Image.fromarray((~outside * 255).astype(np.uint8))


def art_layer(cutout, placement, kind, scale, canvas=CARD) -> Image.Image:
    """The placed art alone, clipped to the card if there is one."""
    if kind == "none":
        size = tuple(max(1, round(side * scale / 2)) for side in canvas)
        return place(cutout, placement, size, scale)
    template = load_template(kind, scale)
    art = place(cutout, placement, template.size, scale)
    art.putalpha(ImageChops.multiply(art.getchannel("A"), inside_frame(template)))
    return art


def _with_template_fill(template, art):
    # The 1x Item template keeps its green fill on the art layer, so art goes over it.
    return Image.alpha_composite(template.layer(aseprite.ART_LAYER), art)


def card(cutout, placement, kind, scale, canvas=CARD) -> Image.Image:
    art = art_layer(cutout, placement, kind, scale, canvas)
    if kind == "none":
        return art
    template = load_template(kind, scale)
    result = Image.new("RGBA", template.size)
    for name, image in template.layers:
        layer = _with_template_fill(template, art) if name == aseprite.ART_LAYER else image
        result = Image.alpha_composite(result, layer)
    return result


def aseprite_file(cutout, placement, kind, scale) -> bytes:
    template = load_template(kind, scale)
    art = art_layer(cutout, placement, kind, scale)
    return aseprite.write_art(template, _with_template_fill(template, art))


def png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()
