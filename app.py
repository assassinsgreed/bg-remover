"""bg-remover: a local page for cutting out manga panels and fitting them onto joker cards."""

import io
import json
import secrets
import socket
import sys
import threading
import urllib.request
import uuid
import webbrowser
from pathlib import Path

from flask import Flask, Response, abort, jsonify, request
from PIL import Image

from bgremover import aseprite, cutout, dialogs, render, saving, sheets, sources

HERE = Path(__file__).parent
SETTINGS = HERE / "settings.json"
PORT = 5178
OUTPUTS = {
    "aseprite": (".aseprite", "Aseprite file"),
    "card": (".png", "PNG image"),
    "art": (".png", "PNG image"),
    "full": (".png", "PNG image"),
}


class UserError(Exception):
    """Shown on the page as is."""


class Item:
    def __init__(self, source: Image.Image):
        self.source = source
        self.mask = Image.new("L", source.size, 255)
        self._cut = None

    def set_mask(self, mask: Image.Image):
        self.mask = mask
        self._cut = None

    def cut(self, trim: int) -> Image.Image:
        cached = self._cut
        if cached is None or cached[0] != trim:
            cached = self._cut = (trim, render.cut(self.source, self.mask, trim))
        return cached[1]


def load_folder() -> str:
    try:
        folder = json.loads(SETTINGS.read_text(encoding="utf-8"))["folder"]
        if Path(folder).is_dir():
            return folder
    except (OSError, ValueError, KeyError):
        pass
    return str(Path.home() / "Downloads")


def save_folder(folder: Path):
    SETTINGS.write_text(json.dumps({"folder": str(folder)}), encoding="utf-8")


def create_app(token: str) -> Flask:
    app = Flask(__name__, static_folder="static")
    app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024
    items: dict[str, Item] = {}
    picked: list[sheets.Pair] = []  # sheets chosen with Browse
    dialog_lock = threading.Lock()
    write_lock = threading.Lock()

    @app.before_request
    def only_this_page():
        # Stops other websites open in the browser from using this server.
        if request.host.split(":")[0] not in ("127.0.0.1", "localhost"):
            abort(403)
        if request.path.startswith("/api/") and request.path != "/api/ping":
            if not secrets.compare_digest(request.headers.get("X-Token", ""), token):
                abort(403)

    @app.errorhandler(UserError)
    @app.errorhandler(sources.SourceError)
    @app.errorhandler(sheets.SheetError)
    def user_error(error):
        return jsonify(error=str(error)), 400

    @app.errorhandler(PermissionError)
    def locked(error):
        return jsonify(error=f"Windows wouldn't allow writing to {error.filename2 or error.filename}. "
                             "Close any app using it, or choose another folder."), 400

    @app.errorhandler(500)
    def crashed(error):
        original = getattr(error, "original_exception", None) or error
        return jsonify(error=f"Something went wrong: {original}"), 500

    def item(item_id) -> Item:
        if item_id not in items:
            raise UserError("The tool was restarted, so this image is no longer loaded. Add it again.")
        return items[item_id]

    def png(image):
        buffer = io.BytesIO()
        image.save(buffer, "PNG", compress_level=1)
        return Response(buffer.getvalue(), mimetype="image/png", headers={"Cache-Control": "no-store"})

    def layout(spec):
        """Read one image's card settings from the page."""
        try:
            place = spec["placement"]
            values = [float(place[key]) for key in ("x", "y", "w", "h")]
            canvas = tuple(int(side) for side in spec.get("canvas") or render.CARD)
            trim = int(spec.get("trim", 0))
            kind = spec["kind"]
        except (KeyError, TypeError, ValueError):
            raise UserError("The card settings aren't valid.") from None
        if not all(abs(value) < 1e6 for value in values) or kind not in (*render.KINDS, "none"):
            raise UserError("The card settings aren't valid.")
        if len(canvas) != 2 or not all(1 <= side <= render.MAX_CANVAS for side in canvas):
            raise UserError(f"The canvas must be 1 to {render.MAX_CANVAS} pixels on each side.")
        placement = render.Placement(*values, flip=bool(place.get("flip")))
        return item(spec["id"]).cut(max(0, min(trim, 10))), placement, kind, canvas

    def produce(what, spec, scale) -> bytes:
        cut, placement, kind, canvas = layout(spec)
        if what == "full":
            return render.png(cut)
        if what == "art":
            return render.png(render.art_layer(cut, placement, kind, scale, canvas))
        if what == "card":
            return render.png(render.card(cut, placement, kind, scale, canvas))
        if kind == "none":
            raise UserError("Aseprite files need a card type. Choose one, or save a PNG.")
        return render.aseprite_file(cut, placement, kind, scale)

    @app.get("/")
    def page():
        html = (HERE / "static" / "index.html").read_text(encoding="utf-8")
        return Response(html.replace("{{token}}", token), mimetype="text/html",
                        headers={"Cache-Control": "no-store"})

    @app.get("/api/ping")
    def ping():
        return "bg-remover"

    @app.get("/api/config")
    def config():
        return jsonify(models={name: cutout.is_downloaded(name) for name in cutout.MODELS})

    @app.post("/api/items")
    def add():
        if "file" in request.files:
            upload = request.files["file"]
            data, name = upload.read(), upload.filename or "image"
        else:
            data, name = sources.fetch((request.get_json(silent=True) or {}).get("url", ""))
        image = sources.open_image(data)
        item_id = uuid.uuid4().hex
        items[item_id] = Item(image)
        return jsonify(id=item_id, name=sources.file_stem(name), width=image.width, height=image.height,
                       transparent=cutout.has_transparency(image))

    @app.delete("/api/items/<item_id>")
    def remove(item_id):
        items.pop(item_id, None)
        return jsonify(ok=True)

    @app.get("/api/items/<item_id>/source")
    def source(item_id):
        return png(item(item_id).source)

    @app.post("/api/items/<item_id>/cutout")
    def cut_out(item_id):
        target, model = item(item_id), request.get_json()["model"]
        if model not in cutout.MODELS:
            raise UserError("Unknown cutout model.")
        # Transparent areas become white, or the model would see hidden leftover colors.
        flat = Image.alpha_composite(Image.new("RGBA", target.source.size, "white"), target.source)
        target.set_mask(cutout.make_mask(flat, model))
        return png(target.mask)

    @app.put("/api/items/<item_id>/mask")
    def put_mask(item_id):
        target = item(item_id)
        data, size = request.get_data(), target.source.size
        if len(data) != size[0] * size[1]:
            raise UserError("The mask doesn't match the image.")
        target.set_mask(Image.frombytes("L", size, data))
        return jsonify(ok=True)

    @app.get("/api/items/<item_id>/cut")
    def get_cut(item_id):
        return png(item(item_id).cut(max(0, min(request.args.get("trim", 0, int), 10))))

    @app.get("/api/templates/<kind>/<part>")
    def template_part(kind, part):
        if kind not in render.KINDS or part not in ("under", "over"):
            abort(404)
        template = render.load_template(kind, 2)
        names = [name for name, _ in template.layers]
        split = names.index(aseprite.ART_LAYER) + 1
        result = Image.new("RGBA", template.size)
        for _, image in template.layers[:split] if part == "under" else template.layers[split:]:
            result = Image.alpha_composite(result, image)
        return png(result)

    @app.post("/api/preview")
    def preview():
        spec = request.get_json()
        return png(_card(spec, spec["scale"]))

    def _card(spec, scale):
        cut, placement, kind, canvas = layout(spec)
        return render.card(cut, placement, kind, 1 if scale == 1 else 2, canvas)

    def show(dialog, *args):
        if not dialog_lock.acquire(blocking=False):
            raise UserError("A file window is already open. Look for it behind the browser.")
        try:
            return dialog(*args)
        finally:
            dialog_lock.release()

    @app.post("/api/save")
    def save():
        body = request.get_json()
        what, specs = body["what"], body["items"]
        if what not in OUTPUTS or not specs:
            raise UserError("There's nothing to save.")
        sizes = [2] if what == "full" else sorted({int(s) for s in body["sizes"]} & {1, 2}, reverse=True)
        if not sizes:
            raise UserError("Choose at least one size.")
        extension, label = OUTPUTS[what]
        confirmed = set()
        # Render first, so a problem shows up before the Save window does.
        rendered = [{size: produce(what, spec, size) for size in sizes} for spec in specs]
        if body.get("batch"):
            folder = show(dialogs.ask_folder, load_folder())
            if folder is None:
                return jsonify(cancelled=True)
            chosen, taken = [], set()
            for spec in specs:
                stem = base = sources.safe_name(str(spec.get("name", "")))
                number = 2
                while stem.lower() in taken:
                    stem, number = f"{base}_{number}", number + 1
                taken.add(stem.lower())
                chosen.append(folder / (stem + extension))
        else:
            name = sources.safe_name(str(specs[0].get("name", ""))) + extension
            path = show(dialogs.ask_save_path, load_folder(), name, extension, label)
            if path is None:
                return jsonify(cancelled=True)
            chosen = [saving.with_extension(path, extension)]
            confirmed.add(path)  # Windows already asked about this one
        files = {}
        for path, images in zip(chosen, rendered):
            for size, target in saving.output_paths(path, sizes).items():
                files[target] = images[size]
        existing = [path for path in files if path.exists() and path not in confirmed]
        if existing and not show(dialogs.confirm_replace, existing):
            return jsonify(cancelled=True)
        with write_lock:
            for path, data in files.items():
                saving.write(path, data)
        save_folder(chosen[0].parent)
        return jsonify(saved=[str(path) for path in files])

    def pairs():
        found = sheets.jojoker_pairs()
        return found + [pair for pair in picked if pair not in found]

    def describe(pair):
        result = {"id": str(pair.big), "name": pair.name}
        try:
            return result | {"slot": sheets.next_slot(pair)}
        except sheets.SheetError as error:
            return result | {"error": str(error)}

    @app.get("/api/sheets")
    def list_sheets():
        return jsonify([describe(pair) for pair in pairs()])

    @app.post("/api/sheets/browse")
    def browse_sheets():
        first = show(dialogs.ask_sheet, load_folder(), "Choose a spritesheet (1x or 2x)")
        if first is None:
            return jsonify(cancelled=True)
        second = sheets.find_partner(first) or show(
            dialogs.ask_sheet, str(first.parent), f"Now choose the other size of {first.name}")
        if second is None:
            return jsonify(cancelled=True)
        pair = sheets.make_pair(first, second)
        if pair not in picked:
            picked.append(pair)
        return jsonify(describe(pair))

    @app.post("/api/sheets/append")
    def append_to_sheet():
        body = request.get_json()
        pair = next((pair for pair in pairs() if str(pair.big) == body["sheet"]), None)
        if pair is None or not body["items"]:
            raise UserError("Choose a spritesheet first.")
        cards = [{scale: _card(spec, scale) for scale in (1, 2)} for spec in body["items"]]
        with write_lock:
            slots = sheets.append(pair, cards)
        return jsonify(slots=slots, files=[str(pair.small), str(pair.big)])

    return app


def main():
    url = f"http://127.0.0.1:{PORT}/"
    try:
        with urllib.request.urlopen(url + "api/ping", timeout=1) as response:
            if response.read() == b"bg-remover":
                print("bg-remover is already running. Opening it.")
                webbrowser.open(url)
                return
    except OSError:
        pass
    port = PORT
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", PORT)) == 0:  # another program has the port
            port = 0
    from werkzeug.serving import make_server
    import logging
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    server = make_server("127.0.0.1", port, create_app(secrets.token_urlsafe(24)), threaded=True)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"bg-remover is running at {url}\nClose this window to stop it.", flush=True)
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    server.serve_forever()


if __name__ == "__main__":
    main()
