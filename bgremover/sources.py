"""Get images from uploaded files or the web."""

import io
import re
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_BYTES = 40 * 1024 * 1024
MAX_PIXELS = 40_000_000


class SourceError(Exception):
    """A problem the user can fix. The message is shown on the page."""


def open_image(data: bytes) -> Image.Image:
    try:
        image = Image.open(io.BytesIO(data))
        if image.width * image.height > MAX_PIXELS:
            raise SourceError("That image is too large. The limit is 40 megapixels.")
        return ImageOps.exif_transpose(image).convert("RGBA")
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise SourceError("That file isn't an image this tool can read.") from None


def fetch(url: str) -> tuple[bytes, str]:
    """Download an image. Returns its bytes and a name taken from the URL."""
    url = url.strip()
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise SourceError("Enter a full web address that starts with http:// or https://.")
    safe = urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%~")
    request = urllib.request.Request(safe, headers={
        "User-Agent": "Mozilla/5.0 (compatible; bg-remover)", "Accept": "image/*,*/*;q=0.5"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            if response.headers.get_content_type() == "text/html":
                raise SourceError("That link opens a web page, not an image. "
                                  "Right-click the image, copy its address, and use that.")
            data = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        raise SourceError(f"The website refused the download (error {error.code}). "
                          "Save the image and add the file instead.") from None
    except (OSError, ValueError):
        raise SourceError("Couldn't reach that address. Check it and try again.") from None
    if len(data) > MAX_BYTES:
        raise SourceError("That image is too large. The limit is 40 MB.")
    return data, name_from_url(parts.path)


def name_from_url(path: str) -> str:
    # Wiki image links look like /images/a/ab/Rikiel.png/revision/latest
    pieces = [urllib.parse.unquote(piece) for piece in path.split("/") if piece]
    for piece in reversed(pieces):
        if re.search(r"\.(png|jpe?g|webp|gif|bmp|avif)$", piece, re.I):
            return piece
    return pieces[-1] if pieces else "image"


def safe_name(name: str) -> str:
    """Keep the name as typed, minus characters Windows doesn't allow in file names."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .") or "image"


def file_stem(name: str) -> str:
    """A tidy default file name in the mod's style: `Diver Down (1).png` becomes `diver_down_1`."""
    stem = re.sub(r"\.\w{2,5}$", "", name.replace("\\", "/").split("/")[-1])
    return re.sub(r"[^a-z0-9]+", "_", stem.lower()).strip("_") or "image"
