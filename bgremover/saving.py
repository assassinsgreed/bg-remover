"""Work out file paths and write files."""

import os
import tempfile
from pathlib import Path


def output_paths(chosen: Path, sizes: list[int]) -> dict[int, Path]:
    """Map each size to a path. The chosen name is the 2x file when saving both.

    If the folder is inside a `2x` folder with a matching `1x` one (or the reverse), as in JoJoker,
    the other size goes there under the same name. Otherwise it gets a `_1x` ending.
    """
    if len(sizes) == 1:
        return {sizes[0]: chosen}
    parts = chosen.parent.parts
    for index in range(len(parts) - 1, -1, -1):
        if parts[index] in ("1x", "2x"):
            here = int(parts[index][0])
            other = 3 - here
            folder = Path(*parts[:index], f"{other}x", *parts[index + 1:])
            if folder.is_dir():
                return {here: chosen, other: folder / chosen.name}
            break
    return {2: chosen, 1: chosen.with_name(f"{chosen.stem}_1x{chosen.suffix}")}


def with_extension(path: Path, extension: str) -> Path:
    return path if path.suffix.lower() == extension else path.with_name(path.name + extension)


def write(path: Path, data: bytes):
    """Write through a temporary file, so a failed save can't damage an existing one."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
