import numpy as np
import pytest
from PIL import Image

from bgremover import saving, sheets


@pytest.fixture(autouse=True)
def backups(monkeypatch, tmp_path):
    monkeypatch.setattr(sheets, "BACKUPS", tmp_path / "backups")
    return tmp_path / "backups"


def card(color):
    return {s: Image.new("RGBA", (71 * s, 95 * s), color) for s in (1, 2)}


def make(tmp_path, used, rows=1, columns=5):
    paths = []
    for s in (1, 2):
        image = Image.new("RGBA", (71 * s * columns, 95 * s * rows))
        for i in used:
            image.paste((i + 1, 50, 60, 255), (i % columns * 71 * s, i // columns * 95 * s,
                                               (i % columns + 1) * 71 * s, (i // columns + 1) * 95 * s))
        path = tmp_path / f"{s}x" / "Atlas.png"
        path.parent.mkdir(exist_ok=True)
        image.save(path)
        paths.append(path)
    return sheets.Pair(*paths)


def cell(path, scale, x, y):
    return Image.open(path).getpixel((x * 71 * scale + 5, y * 95 * scale + 5))


def test_uses_the_next_free_slot_without_resizing(tmp_path):
    pair = make(tmp_path, [0, 1])
    assert sheets.append(pair, [card("red")]) == [{"x": 2, "y": 0, "new_row": False}]
    assert Image.open(pair.small).size == (355, 95) and Image.open(pair.big).size == (710, 190)
    for path, scale in ((pair.small, 1), (pair.big, 2)):
        assert cell(path, scale, 2, 0) == (255, 0, 0, 255) and cell(path, scale, 1, 0) == (2, 50, 60, 255)


def test_a_batch_grows_both_sheets_and_keeps_old_pixels(tmp_path, backups):
    pair = make(tmp_path, range(4))
    before = np.asarray(Image.open(pair.big))
    slots = sheets.append(pair, [card("red"), card("blue"), card("lime")])
    assert [(s["x"], s["y"], s["new_row"]) for s in slots] == [(4, 0, False), (0, 1, True), (1, 1, True)]
    assert Image.open(pair.small).size == (355, 190) and Image.open(pair.big).size == (710, 380)
    after = np.asarray(Image.open(pair.big))
    assert (after[:190, :568] == before[:, :568]).all()
    assert cell(pair.big, 2, 1, 1) == (0, 255, 0, 255)
    assert len(list(backups.rglob("Atlas.png"))) == 2


def test_gaps_are_not_filled_and_the_sheets_agree(tmp_path):
    pair = make(tmp_path, [0, 2])
    image = Image.open(pair.small)
    image.paste("white", (71 * 3, 0, 71 * 4, 95))  # slot 3 is used at 1x only
    image.save(pair.small)
    assert sheets.next_slot(pair)["x"] == 4


def test_mismatched_or_odd_sheets_are_refused_untouched(tmp_path):
    pair = make(tmp_path, [0])
    Image.new("RGBA", (300, 100)).save(pair.small)
    before = pair.small.read_bytes(), pair.big.read_bytes()
    with pytest.raises(sheets.SheetError):
        sheets.append(pair, [card("red")])
    pair = sheets.Pair(*[p for p in (pair.small, pair.big)])
    assert (pair.small.read_bytes(), pair.big.read_bytes()) == before


def test_wrong_card_size_is_refused(tmp_path):
    pair = make(tmp_path, [0])
    before = pair.small.read_bytes()
    with pytest.raises(sheets.SheetError, match="142x190"):
        sheets.append(pair, [{1: Image.new("RGBA", (50, 50)), 2: Image.new("RGBA", (100, 100))}])
    assert pair.small.read_bytes() == before


def test_a_failed_2x_write_restores_the_1x_sheet(tmp_path, monkeypatch):
    pair = make(tmp_path, [0])
    before = pair.small.read_bytes()
    real = saving.write

    def write(path, data):
        if path == pair.big:
            raise PermissionError("in use")
        real(path, data)

    monkeypatch.setattr(saving, "write", write)
    with pytest.raises(PermissionError):
        sheets.append(pair, [card("red")])
    assert pair.small.read_bytes() == before


def test_partner_and_pair_order(tmp_path):
    pair = make(tmp_path, [0])
    assert sheets.find_partner(pair.big) == pair.small and sheets.find_partner(pair.small) == pair.big
    assert sheets.make_pair(pair.big, pair.small) == pair
    lone = tmp_path / "lone.png"
    Image.new("RGBA", (71, 95)).save(lone)
    assert sheets.find_partner(lone) is None
