# bg-remover

Cut manga panels out of their backgrounds, fit them onto Balatro joker cards, and save them or add
them to [JoJoker](https://github.com/assassinsgreed/JoJoker)'s spritesheets.

It opens in your browser but runs on your own computer, including the AI that removes backgrounds.
Your images are never uploaded.

## Set up

You need Windows and [uv](https://docs.astral.sh/uv/), which installs the right Python and packages
for you. To install uv, run this in a terminal:

```
winget install astral-sh.uv
```

Then download or clone this repo anywhere **outside** Balatro's `Mods` folder.

## Run

Double-click `bg-remover.bat`. The page opens by itself at <http://127.0.0.1:5178>. Keep the black
window open while you work, and close it when you're done.

To start it from a terminal instead:

```
uv run app.py
```

The first start installs the packages, and the first image downloads the AI model (176 MB). After
that it only goes online for image URLs you enter, or if you choose the General model for the first
time (224 MB).

## Use

### 1. Add images

Click **Add images**, drag files onto the page, paste a copied image, or paste an image URL. You can
add several at once. Backgrounds are removed automatically; images that are already transparent are
left as they are.

### 2. Touch up

Open **Touch up** if the cutout missed something.

| Control | What it does |
|---|---|
| Erase / Restore | Brush parts away or bring them back |
| Trim edge | Shaves pixels off the outline if a light edge shows |
| Show removed | Shows the removed parts faintly, so you can see what to restore |
| Redo cutout | Starts the cutout again. Try the General model for objects or photos |
| Keep all | Brings back the whole original image |

### 3. Fit to card

Pick **Character**, **Stand**, **Effect** or **Item**, then drag the art to move it and pull a corner
to resize it. Turn off **Keep proportions** to stretch it. The previews show the finished card at
both sizes.

**No frame** gives you a blank canvas of any size.

### 4. Save

Choose what to save, then **Save as…** to pick the name and folder. **Save all…** saves every image
into one folder, using each image's name.

| Option | What you get |
|---|---|
| Aseprite file | The JoJoker template with your art on the `Joker_Background` layer |
| Finished card | A PNG of the card with its frame |
| Placed art, no frame | A transparent PNG of the art, positioned for the card |
| Full-size cutout | The original image without its background |

With 2x and 1x both ticked, saving inside a `2x` folder puts the 1x file in the matching `1x` folder.
Anywhere else, the 1x file gets a `_1x` ending.

### 5. Add to a spritesheet

Choose a JoJoker sheet, or **Browse…** for another, then click **Add card** or **Add all**. Cards go
after the last used slot in both the 1x and 2x sheets, and a row is added when the sheet is full.

The page shows the `x` and `y` of the new slot. You still need to register the joker in the mod's
Lua with that position.

The sheets as they were before each change are kept in `backups/`. To undo, copy them back.

### Shortcuts

| Keys | Action |
|---|---|
| Ctrl+Z / Ctrl+Y | Undo / redo |
| E / R | Erase / Restore |
| [ / ] | Smaller / larger brush |
| Scroll | Zoom while touching up, resize on the card |
| Space + drag, or right-drag | Pan while touching up |
| Arrow keys | Nudge the art 1 pixel, or 10 with Shift |

## If something goes wrong

- **"This tool needs uv":** install uv as above, then open the file again.
- **The page says the tool isn't running, or was restarted:** start `bg-remover.bat` and reload the
  page. Images you hadn't saved need to be added again.
- **A URL won't load:** some websites block downloads. Copy the image and paste it, or save it and
  add the file.
- **JoJoker's sheets aren't listed:** the tool looks in `%APPDATA%\Balatro\Mods\JoJoker`. If yours is
  elsewhere, set the `JOJOKER_DIR` environment variable to that folder.

## Development

Run the tests with `uv run pytest`. They use Microsoft Edge and never touch your real mod files. The
design notes are in [docs/design.md](docs/design.md).
