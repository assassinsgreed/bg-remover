import io
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bgremover import aseprite, render, saving, sources
from bgremover.render import Placement

FULL = Placement(0, 0, 142, 190)
MAGENTA = (255, 0, 255, 255)


@pytest.fixture(autouse=True, params=["bundled", "live"])
def templates(request, monkeypatch, tmp_path):
    if request.param == "bundled":
        monkeypatch.setenv("JOJOKER_DIR", str(tmp_path / "missing"))
    elif not render.jojoker_dir().is_dir():
        pytest.skip("JoJoker is not installed")


def solid(color=MAGENTA, size=(50, 50)):
    return Image.new("RGBA", size, color)


@pytest.mark.parametrize("kind", render.KINDS)
@pytest.mark.parametrize("scale", [1, 2])
def test_aseprite_file_keeps_every_template_layer(kind, scale):
    template = render.load_template(kind, scale)
    saved = aseprite.read_template(render.aseprite_file(solid(), Placement(40, 40, 40, 40), kind, scale))
    assert [name for name, _ in saved.layers] == [name for name, _ in template.layers]
    assert saved.size == template.size == (71 * scale, 95 * scale)
    for name, image in template.layers:
        if name != aseprite.ART_LAYER:
            assert saved.layer(name).tobytes() == image.tobytes()
    assert saved.layer(aseprite.ART_LAYER).getpixel((30 * scale, 30 * scale)) == MAGENTA


@pytest.mark.parametrize("kind", render.KINDS)
@pytest.mark.parametrize("scale", [1, 2])
def test_aseprite_file_looks_like_the_finished_card(kind, scale):
    place = Placement(-20, 10, 120, 300)
    saved = aseprite.read_template(render.aseprite_file(solid(), place, kind, scale))
    flat = Image.new("RGBA", saved.size)
    for _, image in saved.layers:
        flat = Image.alpha_composite(flat, image)
    assert flat.tobytes() == render.card(solid(), place, kind, scale).tobytes()


def test_header_sizes_match_the_file():
    data = render.aseprite_file(solid(), FULL, "stand", 2)
    assert int.from_bytes(data[:4], "little") == len(data)
    assert int.from_bytes(data[128:132], "little") == len(data) - 128


def test_empty_art_still_makes_a_valid_file():
    data = render.aseprite_file(solid((0, 0, 0, 0)), FULL, "stand", 2)
    assert len(aseprite.read_template(data).layers) == 4


def test_item_card_stays_green_at_1x():
    red, green, blue, _ = render.card(solid((0, 0, 0, 0)), FULL, "item", 1).getpixel((35, 30))
    assert green > blue and green > red


@pytest.mark.parametrize("kind", render.KINDS)
def test_oversized_art_stays_inside_the_card_border(kind):
    huge = Placement(-500, -500, 1200, 1200)
    card = render.card(solid(), huge, kind, 2)
    assert card.getpixel((0, 0))[3] == 0 and card.getpixel((141, 189))[3] == 0
    assert card.getpixel((70, 60)) == MAGENTA
    frame = render.load_template(kind, 2).layer(aseprite.FRAME_LAYER)
    assert card.getpixel((70, 150)) == frame.getpixel((70, 150))  # the label stays on top


@pytest.mark.parametrize("place", [Placement(500, 0, 50, 50), Placement(-50, 0, 50, 50), Placement(0, 0, 0.1, 0.1)])
def test_art_off_the_card_or_tiny_does_not_crash(place):
    assert render.card(solid(), place, "stand", 2).size == (142, 190)


def test_custom_canvas_and_flip():
    source = solid((255, 0, 0, 255), (10, 10))
    source.paste((0, 0, 255, 255), (5, 0, 10, 10))
    out = render.card(source, Placement(0, 0, 100, 60, flip=True), "none", 2, (100, 60))
    assert out.size == (100, 60)
    assert out.getpixel((10, 30))[:3] == (0, 0, 255)
    assert render.card(source, FULL, "none", 1, (100, 60)).size == (50, 30)


def test_partly_visible_art_is_cropped_not_squashed():
    ramp = Image.fromarray(np.tile(np.arange(200, dtype=np.uint8), (200, 1))).convert("RGBA")
    out = render.place(ramp, Placement(-50, 0, 200, 200), (142, 190), 2)
    assert abs(out.getpixel((0, 50))[0] - 50) <= 1 and abs(out.getpixel((100, 50))[0] - 150) <= 1


def test_cut_removes_the_white_halo():
    source = solid((255, 255, 255, 255), (40, 40))
    source.paste((20, 20, 20, 255), (10, 10, 30, 30))
    source.paste((140, 140, 140, 255), (9, 10, 10, 30))  # anti-aliased edge
    mask = Image.new("L", (40, 40))
    mask.paste(255, (10, 10, 30, 30))
    mask.paste(128, (9, 10, 10, 30))
    assert render.cut(source, mask).getpixel((9, 20)) == (20, 20, 20, 128)


def test_trim_shrinks_the_cutout_and_existing_transparency_is_kept():
    source = solid((9, 9, 9, 255), (20, 20))
    source.paste((9, 9, 9, 0), (0, 0, 5, 20))
    result = render.cut(source, Image.new("L", (20, 20), 255), trim=1).getchannel("A")
    assert result.getpixel((4, 10)) == 0 and result.getpixel((5, 10)) == 0 and result.getpixel((6, 10)) == 255


def test_paths_follow_the_1x_and_2x_folders(tmp_path):
    for scale in ("1x", "2x"):
        (tmp_path / scale / "stands").mkdir(parents=True)
    big, small = tmp_path / "2x/stands/kiss.png", tmp_path / "1x/stands/kiss.png"
    assert saving.output_paths(big, [2, 1]) == {2: big, 1: small}
    assert saving.output_paths(small, [2, 1]) == {2: big, 1: small}
    assert saving.output_paths(small, [2]) == {2: small}


def test_paths_without_size_folders_get_a_suffix(tmp_path):
    chosen = tmp_path / "my card.png"
    assert saving.output_paths(chosen, [2, 1]) == {2: chosen, 1: tmp_path / "my card_1x.png"}
    assert saving.with_extension(tmp_path / "v1.5", ".png").name == "v1.5.png"
    assert saving.with_extension(tmp_path / "a.PNG", ".png").name == "a.PNG"


def test_write_replaces_without_leftovers(tmp_path):
    saving.write(tmp_path / "a.png", b"one")
    saving.write(tmp_path / "a.png", b"two")
    assert [p.name for p in tmp_path.iterdir()] == ["a.png"] and (tmp_path / "a.png").read_bytes() == b"two"


def test_names():
    assert sources.file_stem("Diver Down (1).png") == "diver_down_1"
    assert sources.file_stem("???.png") == "image"
    assert sources.safe_name("My Card v1.5") == "My Card v1.5"
    assert sources.safe_name('a/b:"c"') == "a_b_c_" and sources.safe_name(" . ") == "image"
    assert sources.name_from_url("/images/a/ab/Rikiel.png/revision/latest") == "Rikiel.png"
    assert sources.name_from_url("/") == "image"


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        routes = {"/art.png": ("image/png", render.png(solid())), "/page": ("text/html", b"<html>")}
        kind, body = routes.get(self.path, (None, b""))
        self.send_response(200 if kind else 404)
        self.send_header("Content-Type", kind or "text/plain")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def site():
    server = HTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_fetch_gets_an_image(site):
    data, name = sources.fetch(site + "/art.png")
    assert name == "art.png" and sources.open_image(data).size == (50, 50)


@pytest.mark.parametrize("path,words", [("/page", "web page"), ("/gone", "404")])
def test_fetch_explains_problems(site, path, words):
    with pytest.raises(sources.SourceError, match=words):
        sources.fetch(site + path)


@pytest.mark.parametrize("url", ["", "rikiel.png", "file:///C:/Windows/win.ini", "ftp://a/b.png"])
def test_fetch_only_accepts_web_addresses(url):
    with pytest.raises(sources.SourceError, match="http"):
        sources.fetch(url)


def test_open_image_rejects_non_images_and_reads_gray():
    with pytest.raises(sources.SourceError):
        sources.open_image(b"not an image")
    buffer = io.BytesIO()
    Image.new("L", (3, 4), 7).save(buffer, "WEBP", lossless=True)
    assert sources.open_image(buffer.getvalue()).mode == "RGBA"
