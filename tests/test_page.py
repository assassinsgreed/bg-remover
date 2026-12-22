"""Drives the real page in Edge. The cutout model and the Windows dialogs are replaced with stand-ins."""

import io
import shutil
import threading

import numpy as np
import pytest
from PIL import Image, ImageDraw
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

import app as server_app
from bgremover import aseprite, cutout, dialogs, render, sheets, sources

TOKEN = "test-token"


def picture(transparent=False):
    image = Image.new("RGBA", (200, 300), (0, 0, 0, 0) if transparent else "white")
    ImageDraw.Draw(image).rectangle((50, 60, 149, 299), fill=(200, 30, 30, 255))
    return render.png(image)


def fake_mask(image, model="manga"):
    return Image.fromarray(((np.asarray(image.convert("RGB")).min(2) < 200) * 255).astype(np.uint8))


@pytest.fixture
def world(tmp_path, monkeypatch):
    mod = tmp_path / "JoJoker"
    for scale in (1, 2):
        shutil.copytree(render.BUNDLED / f"{scale}x", mod / "assets" / f"{scale}x" / "templates")
        sheet = Image.new("RGBA", (355 * scale, 95 * scale), "navy")
        sheet.save(mod / "assets" / f"{scale}x" / "AtlasJokers_test.png")
    monkeypatch.setenv("JOJOKER_DIR", str(mod))
    monkeypatch.setattr(sheets, "BACKUPS", tmp_path / "backups")
    monkeypatch.setattr(server_app, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setattr(cutout, "make_mask", fake_mask)
    server = make_server("127.0.0.1", 0, server_app.create_app(TOKEN), threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield tmp_path, f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        yield browser
        browser.close()


@pytest.fixture
def page(world, browser):
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    problems = []
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.goto(world[1])
    yield page
    page.close()
    assert not problems


def upload(page, *names, transparent=False):
    page.set_input_files("#file", [{"name": n, "mimeType": "image/png", "buffer": picture(transparent)} for n in names])
    expect(page.locator("#list small", has_text="Already transparent" if transparent else "Cutout ready")).to_have_count(len(names))
    expect(page.locator("#output")).to_be_visible()


def test_edit_and_save_an_aseprite_pair(world, page, monkeypatch):
    folder = world[0] / "JoJoker" / "assets"
    target = folder / "2x" / "templates" / "my_stand.aseprite"
    asked = []
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *args: asked.append(args) or target)
    upload(page, "Diver Down (1).png")
    page.click("[data-kind=stand]")
    page.click("#save")
    expect(page.locator("#toast")).to_contain_text("my_stand")
    assert asked[0][1] == "diver_down_1.aseprite"
    for scale in (1, 2):
        saved = aseprite.read_template((folder / f"{scale}x/templates/my_stand.aseprite").read_bytes())
        art = saved.layer(aseprite.ART_LAYER)
        assert art.getpixel((35 * scale, 40 * scale)) == (200, 30, 30, 255)
        assert 3 * scale - 2 <= art.getbbox()[0] <= 3 * scale and art.getpixel((35 * scale, 1))[3] == 0


def test_an_existing_1x_file_is_only_replaced_after_asking(world, page, monkeypatch):
    target, small = world[0] / "a.png", world[0] / "a_1x.png"
    small.write_bytes(b"precious")
    asked = []
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *args: target)
    monkeypatch.setattr(dialogs, "confirm_replace", lambda paths: asked.append(paths) or False)
    upload(page, "a.png")
    page.select_option("#what", "card")
    with page.expect_response("**/api/save") as response:
        page.click("#save")
    assert response.value.json() == {"cancelled": True}
    assert asked == [[small]] and small.read_bytes() == b"precious" and not target.exists()


def test_brush_undo_and_resize(world, page):
    upload(page, "a.png")

    def pixel():
        page.wait_for_timeout(400)
        data = page.evaluate("""async () => {
            const b = await (await fetch(document.getElementById('preview-2').src)).arrayBuffer();
            return [...new Uint8Array(b)]; }""")
        return Image.open(io.BytesIO(bytes(data))).convert("RGBA").getpixel((71, 60))

    red = (200, 30, 30, 255)
    assert pixel() == red
    page.click("[data-tab=touch]")
    box = page.locator("#canvas").bounding_box()
    middle = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.fill("#brush", "150")
    page.mouse.move(middle[0], middle[1] - 250)
    page.mouse.down()
    page.mouse.move(middle[0], middle[1] + 350, steps=8)
    page.mouse.up()
    assert pixel() != red  # the card's background shows through
    page.keyboard.press("Control+z")
    assert pixel() == red

    page.click("[data-tab=fit]")
    width = lambda: int(page.input_value("#art-w"))
    assert width() == 130
    page.fill("#art-w", "65")
    page.press("#art-w", "Enter")
    expect(page.locator("#art-h")).to_have_value("156")
    assert width() == 65
    view = page.evaluate("(() => { const i = current, v = fitView(i), b = boxOf(i); return [v.x + (b.x+b.w)*v.scale, v.y + (b.y+b.h)*v.scale, v.scale] })()")
    x, y = box["x"] + view[0], page.locator("#canvas").bounding_box()["y"] + view[1]
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 20 * view[2], y - 48 * view[2], steps=4)
    page.mouse.up()
    page.wait_for_timeout(100)
    assert width() == pytest.approx(45, abs=1)
    page.click("#undo")
    page.wait_for_timeout(100)
    assert width() == 65


def test_transparent_images_skip_the_cutout(world, page, monkeypatch):
    monkeypatch.setattr(cutout, "make_mask", lambda *args: pytest.fail("should not run"))
    upload(page, "a.png", transparent=True)


def test_add_all_to_a_full_spritesheet(world, page):
    upload(page, "a.png", "b.png")
    page.select_option("#sheet", label="test")
    expect(page.locator("#slot")).to_contain_text("a row will be added")
    page.click("#append-all")
    expect(page.locator("#toast")).to_contain_text("x = 1, y = 1")
    expect(page.locator("#slot")).to_contain_text("x = 2, y = 1")
    for scale in (1, 2):
        sheet = Image.open(world[0] / f"JoJoker/assets/{scale}x/AtlasJokers_test.png")
        assert sheet.size == (355 * scale, 190 * scale)
        assert sheet.getpixel((106 * scale, 135 * scale)) == (200, 30, 30, 255)


def test_save_all_gives_every_image_its_own_file(world, page, monkeypatch):
    out = world[0] / "out"
    out.mkdir()
    monkeypatch.setattr(dialogs, "ask_folder", lambda folder: out)
    upload(page, "a.png", "a.png")
    page.select_option("#what", "art")
    page.click("#save-all")
    expect(page.locator("#toast")).to_contain_text("Saved")
    assert sorted(p.name for p in out.iterdir()) == ["a.png", "a_1x.png", "a_2.png", "a_2_1x.png"]


def test_url_and_its_errors(world, page, monkeypatch):
    page.fill("#url", "rikiel.png")
    page.press("#url", "Enter")
    expect(page.locator("#toast")).to_contain_text("http")
    expect(page.locator("#list li")).to_have_count(0)
    monkeypatch.setattr(sources, "fetch", lambda url: (picture(), "web.png"))
    page.fill("#url", "https://example.com/web.png")
    page.press("#url", "Enter")
    expect(page.locator("#list small", has_text="Cutout ready")).to_have_count(1)
    assert page.input_value("#name") == "web"


def test_other_websites_cannot_use_the_server():
    client = server_app.create_app(TOKEN).test_client()
    assert client.get("/api/sheets").status_code == 403
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 403
    assert client.get("/api/config", headers={"X-Token": TOKEN}).status_code == 200
