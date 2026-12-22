"""Just enough of the Aseprite format to read a card template and put art into it.

Format reference: https://github.com/aseprite/aseprite/blob/main/docs/ase-file-specs.md
"""

import struct
import zlib
from dataclasses import dataclass

from PIL import Image

ART_LAYER = "Joker_Background"
FRAME_LAYER = "Frame and Joker Label"

HEADER = 128
FRAME_HEADER = 16
LAYER_CHUNK = 0x2004
CEL_CHUNK = 0x2005


@dataclass
class Template:
    data: bytes
    size: tuple[int, int]
    layers: list[tuple[str, Image.Image]]  # bottom to top, each the full canvas size

    def layer(self, name: str) -> Image.Image:
        return next(image for layer_name, image in self.layers if layer_name == name)


def _chunks(data):
    old_count, = struct.unpack_from("<H", data, HEADER + 6)
    new_count, = struct.unpack_from("<I", data, HEADER + 12)
    offset = HEADER + FRAME_HEADER
    for _ in range(new_count or old_count):
        size, kind = struct.unpack_from("<IH", data, offset)
        yield kind, data[offset:offset + size]
        offset += size


def _layer_name(chunk):
    length, = struct.unpack_from("<H", chunk, 6 + 16)
    return chunk[24:24 + length].decode("utf-8")


def _cel_layer(chunk):
    return struct.unpack_from("<H", chunk, 6)[0]


def read_template(data: bytes) -> Template:
    magic, frames, width, height, depth = struct.unpack_from("<HHHHH", data, 4)
    if magic != 0xA5E0 or frames != 1 or depth != 32:
        raise ValueError("Expected a one-frame RGBA Aseprite file")
    names, images = [], []
    for kind, chunk in _chunks(data):
        if kind == LAYER_CHUNK:
            names.append(_layer_name(chunk))
            images.append(Image.new("RGBA", (width, height)))
        elif kind == CEL_CHUNK:
            layer, x, y, _opacity, cel_type = struct.unpack_from("<HhhBH", chunk, 6)
            if cel_type != 2:
                raise ValueError("Expected compressed image cels")
            size = struct.unpack_from("<HH", chunk, 22)
            cel = Image.frombytes("RGBA", size, zlib.decompress(chunk[26:]))
            images[layer].paste(cel, (x, y))
    return Template(data, (width, height), list(zip(names, images)))


def _cel_chunk(layer: int, image: Image.Image) -> bytes:
    box = image.getchannel("A").getbbox()
    if box is None:
        return b""
    cel = image.crop(box)
    body = struct.pack("<HhhBHh5x", layer, box[0], box[1], 255, 2, 0)
    body += struct.pack("<HH", *cel.size) + zlib.compress(cel.tobytes())
    return struct.pack("<IH", len(body) + 6, CEL_CHUNK) + body


def write_art(template: Template, art: Image.Image) -> bytes:
    """Return the template file with `art` as the only content of the art layer."""
    if art.size != template.size:
        raise ValueError("Art must be the same size as the template")
    index = [name for name, _ in template.layers].index(ART_LAYER)
    before, after = [], []
    for kind, chunk in _chunks(template.data):
        if kind == CEL_CHUNK and _cel_layer(chunk) == index:
            continue
        # Aseprite stores cels in layer order, after all the layers.
        later = kind == CEL_CHUNK and _cel_layer(chunk) > index
        (after if later or after else before).append(chunk)
    cel = _cel_chunk(index, art.convert("RGBA"))
    chunks = before + ([cel] if cel else []) + after
    body = b"".join(chunks)

    frame = bytearray(template.data[HEADER:HEADER + FRAME_HEADER])
    struct.pack_into("<I", frame, 0, len(body) + FRAME_HEADER)
    struct.pack_into("<H", frame, 6, len(chunks))
    struct.pack_into("<I", frame, 12, len(chunks))
    header = bytearray(template.data[:HEADER])
    struct.pack_into("<I", header, 0, HEADER + FRAME_HEADER + len(body))
    return bytes(header + frame) + body
