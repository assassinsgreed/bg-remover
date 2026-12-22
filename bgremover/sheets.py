"""Add finished cards to a pair of 1x and 2x spritesheets."""

import shutil
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from . import render, saving

CELL = (71, 95)  # at 1x
BACKUPS = Path(__file__).parent.parent / "backups"


class SheetError(Exception):
    """A problem with the chosen sheets. The message is shown on the page."""


@dataclass(frozen=True)
class Pair:
    small: Path
    big: Path

    @property
    def name(self):
        return self.big.stem


def jojoker_pairs() -> list[Pair]:
    assets = render.jojoker_dir() / "assets"
    return [Pair(assets / "1x" / big.name, big) for big in sorted((assets / "2x").glob("Atlas*.png"))
            if (assets / "1x" / big.name).is_file()]


def find_partner(path: Path) -> Path | None:
    """The same sheet in the neighboring 1x or 2x folder."""
    paths = saving.output_paths(path, [2, 1])
    other = next(p for p in paths.values() if p != path)
    return other if other.is_file() else None


def make_pair(first: Path, second: Path) -> Pair:
    small, big = sorted((first, second), key=lambda path: _open(path).width)
    pair = Pair(small, big)
    _load(pair)
    return pair


def _open(path: Path) -> Image.Image:
    try:
        with Image.open(path) as image:
            return image.convert("RGBA")
    except OSError:
        raise SheetError(f"Couldn't read {path}.") from None


def _load(pair: Pair) -> dict[int, Image.Image]:
    images = {1: _open(pair.small), 2: _open(pair.big)}
    width, height = images[1].size
    if images[2].size != (width * 2, height * 2):
        raise SheetError("The 2x sheet must be exactly twice the size of the 1x sheet.")
    if width % CELL[0] or height % CELL[1]:
        raise SheetError("That sheet isn't a grid of 71x95 cards.")
    return images


def _next_index(images) -> int:
    """The slot after the last one used in either sheet. Gaps in the middle are left alone."""
    columns = images[1].width // CELL[0]
    last = -1
    for scale, image in images.items():
        width, height = CELL[0] * scale, CELL[1] * scale
        rows = image.height // height
        used = np.asarray(image.getchannel("A")).reshape(rows, height, columns, width).any(axis=(1, 3))
        if used.any():
            last = max(last, int(np.flatnonzero(used)[-1]))
    return last + 1


def _describe(images, index):
    columns = images[1].width // CELL[0]
    return {"x": index % columns, "y": index // columns,
            "new_row": index // columns >= images[1].height // CELL[1]}


def next_slot(pair: Pair) -> dict:
    images = _load(pair)
    return _describe(images, _next_index(images))


def append(pair: Pair, cards: list[dict[int, Image.Image]]) -> list[dict]:
    """Add cards (each `{1: image, 2: image}`) and return the slot each one landed in."""
    images = _load(pair)
    start = _next_index(images)
    columns = images[1].width // CELL[0]
    slots = [_describe(images, start + offset) for offset in range(len(cards))]
    for scale, image in images.items():
        width, height = CELL[0] * scale, CELL[1] * scale
        rows = max(image.height // height, (start + len(cards) - 1) // columns + 1)
        sheet = Image.new("RGBA", (image.width, rows * height))
        sheet.paste(image, (0, 0))
        for slot, card in zip(slots, cards):
            if card[scale].size != (width, height):
                raise SheetError("Only card-sized images (142x190) fit in a spritesheet.")
            sheet.paste(card[scale], (slot["x"] * width, slot["y"] * height))
        images[scale] = sheet
    _replace(pair, images)
    return slots


def _replace(pair, images):
    folder = BACKUPS / f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1_000_000:06d}"
    for scale, path in ((1, pair.small), (2, pair.big)):
        (folder / f"{scale}x").mkdir(parents=True)
        shutil.copy2(path, folder / f"{scale}x" / path.name)
    encoded = {scale: render.png(image) for scale, image in images.items()}
    saving.write(pair.small, encoded[1])
    try:
        saving.write(pair.big, encoded[2])
    except BaseException:
        # Keep the two sheets in step: put the 1x sheet back if the 2x one can't be written.
        shutil.copy2(folder / "1x" / pair.small.name, pair.small)
        raise
