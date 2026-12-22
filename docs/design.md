# bg-remover: design and build plan

**Why:** turn manga panel captures into art for JoJoker's Balatro cards without a web service,
upload limits, or hand-resizing in Aseprite.

## What it does
- Add several images at once: file picker, drag and drop, paste, or a web URL.
- Remove each background automatically. Images that already have transparency skip this step.
- Touch up with Erase and Restore brushes, with undo.
- Move and resize the art on a card, under the real Character, Stand, Effect or Item frame.
  "No frame" gives a custom canvas size.
- Save As with a chosen name and folder: Aseprite file, finished card PNG, placed cutout PNG,
  or full-size cutout PNG.

- Add finished cards to a chosen spritesheet, 1x and 2x together, growing the canvas when full.

**Not goals:** registering jokers in the mod's Lua, drawing tools beyond the two brushes.

## Approaches considered
| Approach | Result |
|---|---|
| Local page + AI model (chosen) | Private, quick on this GPU, handles white clothes |
| Remove white / flood fill | Speckled edges on the examples; useless on busy panels |
| Hosted remover | Uploads and limits |

Models compared on ungalo, rikiel and versus: `isnet-anime` was clean on all three, so it is the
default. `birefnet-lite` cut holes in pale clothes, so it is only an option for objects and photos.

## Constraints
- Separate repo, never inside the mod folder.
- Cards are 142x190 (2x) and 71x95 (1x). Placement is stored in 2x pixels.
- Templates are read live from the JoJoker folder (`JOJOKER_DIR` overrides it); copies in
  `templates/` are the fallback.
- Art goes on the `Joker_Background` layer, **over** anything the template already has there. The 1x
  Item template needs this: a green fill on that layer hides a blue `Background`.
- Preview and saved files come from the same render function.
- Files are written only where the Save dialog points. A second (1x or 2x) file never replaces an
  existing one without asking.
- Spritesheets: cards go after the last used slot of either sheet (gaps are left alone). Both sheets
  change or neither does, and copies of the originals go to `backups/` first.
- The server listens on 127.0.0.1 only and needs a per-run token.

## Parts, in build order
1. `aseprite.py`: read template layers, write art into a template
2. `render.py`: clean edges, place art, compose the card
3. `cutout.py`: models; `sources.py`: files and URLs
4. `saving.py` and `dialogs.py`: 2x/1x paths, native dialogs
5. `sheets.py`: add cards to 1x and 2x spritesheets
6. `app.py`: web server; `static/`: the page
7. Browser test of the whole flow

## Likely trouble, each with a test
- A URL that points to a web page instead of an image
- Art dragged partly or fully off the card
- Light halo from a white background around the cutout
- Saving over an existing 1x file by accident
- 1x and 2x spritesheets that don't match each other
- A saved `.aseprite` file that loses template layers
