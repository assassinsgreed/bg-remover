"use strict";

const $ = (id) => document.getElementById(id);
const all = (selector) => [...document.querySelectorAll(selector)];
const token = document.querySelector("meta[name=token]").content;
const canvas = $("canvas");
const ctx = canvas.getContext("2d");

const CARD = [142, 190];
const WINDOW = { x: 6, y: 6, w: 130, h: 178 }; // the open area inside a card's border
const HINTS = {
  touch: "Drag to brush. Scroll to zoom, hold Space or the right button to pan. [ and ] change the brush size.",
  fit: "Drag to move, pull a corner or scroll to resize. Arrow keys nudge by 1 pixel, or 10 with Shift.",
};

const items = [];
let current = null;
let tab = "fit";
let tool = "erase";
let lastKind = "character";
let sheetList = [];
let models = {};
const templates = {};

// ---------- talking to the server ----------

async function api(path, { json, ...options } = {}) {
  const headers = { "X-Token": token };
  if (json !== undefined) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(json);
    options.method ??= "POST";
  }
  let response;
  try {
    response = await fetch("/api/" + path, { ...options, headers });
  } catch {
    throw new Error("The tool isn't running. Start bg-remover.bat again and reload this page.");
  }
  if (response.status === 403) throw new Error("The tool was restarted. Reload this page.");
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error || `Something went wrong (error ${response.status}).`);
  }
  return response;
}

const getImage = async (path, options) => createImageBitmap(await (await api(path, options)).blob());

let toastTimer;
function toast(message, error = false) {
  $("toast").textContent = message;
  $("toast").className = error ? "error" : "";
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("toast").hidden = true), error ? 9000 : 6000);
}

const guarded = (action) => async (...args) => {
  try {
    return await action(...args);
  } catch (error) {
    toast(error.message, true);
  }
};

// ---------- images and masks ----------

function newCanvas(width, height) {
  const result = document.createElement("canvas");
  result.width = width;
  result.height = height;
  return result;
}

function copyCanvas(source) {
  const copy = newCanvas(source.width, source.height);
  copy.getContext("2d").drawImage(source, 0, 0);
  return copy;
}

// Masks arrive as grayscale images, but brushes need them as transparency.
function maskFromGray(bitmap) {
  const mask = newCanvas(bitmap.width, bitmap.height);
  const c = mask.getContext("2d");
  c.drawImage(bitmap, 0, 0);
  const pixels = c.getImageData(0, 0, mask.width, mask.height);
  for (let i = 0; i < pixels.data.length; i += 4) {
    pixels.data[i + 3] = pixels.data[i];
    pixels.data[i] = pixels.data[i + 1] = pixels.data[i + 2] = 255;
  }
  c.putImageData(pixels, 0, 0);
  return mask;
}

// Sent as raw bytes. Encoding an image here can stall for a second while the browser waits to be idle.
function maskBytes(mask) {
  const { data } = mask.getContext("2d").getImageData(0, 0, mask.width, mask.height);
  const bytes = new Uint8Array(mask.width * mask.height);
  for (let i = 0; i < bytes.length; i++) bytes[i] = data[i * 4 + 3];
  return bytes;
}

function fullMask(item) {
  const mask = newCanvas(item.width, item.height);
  const c = mask.getContext("2d");
  c.fillStyle = "#fff";
  c.fillRect(0, 0, mask.width, mask.height);
  return mask;
}

function refreshCut(item) {
  const c = item.cut.getContext("2d");
  c.globalCompositeOperation = "copy";
  c.drawImage(item.source, 0, 0);
  c.globalCompositeOperation = "destination-in";
  c.drawImage(item.mask, 0, 0);
  item.exact = null;
}

// The part of the image that is still visible, as fractions of its size.
function findBounds(item) {
  const { width, height } = item.cut;
  const data = item.cut.getContext("2d").getImageData(0, 0, width, height).data;
  let left = width, right = -1, top = height, bottom = -1;
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      if (data[(y * width + x) * 4 + 3] > 127) {
        if (x < left) left = x;
        if (x > right) right = x;
        if (y < top) top = y;
        bottom = y;
      }
    }
  }
  item.bounds = right < 0
    ? { l: 0, t: 0, r: 1, b: 1 }
    : { l: left / width, t: top / height, r: (right + 1) / width, b: (bottom + 1) / height };
}

function maskChanged(item) {
  refreshCut(item);
  findBounds(item);
  item.dirty = true;
  item.saved = false;
  drawThumb(item);
  changed(item);
}

// Send the newest mask if needed. Everything that reads the mask waits for this first.
function syncMask(item) {
  if (item.dirty) {
    item.dirty = false;
    item.sync = item.sync.catch(() => {}).then(async () => {
      try {
        await api(`items/${item.id}/mask`, { method: "PUT", body: maskBytes(item.mask) });
      } catch (error) {
        item.dirty = true;
        throw error;
      }
    });
  }
  return item.sync;
}

// ---------- adding images ----------

async function addSource(options, label) {
  const item = {
    name: label, status: "Loading…", ready: false, saved: true, history: [], future: [],
    kind: lastKind, canvasSize: [...CARD], trim: 0, dirty: false, sync: Promise.resolve(), view: null,
  };
  items.push(item);
  if (!current) select(item);
  renderList();
  try {
    Object.assign(item, await (await api("items", options)).json());
    item.source = await getImage(`items/${item.id}/source`);
    item.mask = fullMask(item);
    item.cut = newCanvas(item.width, item.height);
    refreshCut(item);
    if (item.transparent) {
      item.status = "Already transparent";
    } else {
      await cutOut(item, "manga");
      item.status = "Cutout ready";
    }
    findBounds(item);
    fitWidth(item);
    item.ready = true;
    item.saved = false;
  } catch (error) {
    if (item.source) { // the image loaded but the cutout failed, so it can still be edited by hand
      item.status = "Not cut out";
      findBounds(item);
      fitWidth(item);
      item.ready = true;
    } else {
      discard(item);
    }
    toast(`${label}: ${error.message}`, true);
  }
  if (items.includes(item)) drawThumb(item);
  renderList();
  if (item === current) select(item);
  updateActions();
}

async function cutOut(item, model) {
  item.busy = models[model]
    ? "Removing the background…"
    : "Downloading the cutout model. This only happens once and can take a few minutes.";
  item.status = "Removing background…";
  renderList();
  showBusy();
  try {
    await syncMask(item);
    item.mask = maskFromGray(await getImage(`items/${item.id}/cutout`, { json: { model } }));
    models[model] = true;
    refreshCut(item);
  } finally {
    item.busy = null;
    showBusy();
  }
}

let queue = Promise.resolve();
const enqueue = (job) => (queue = queue.then(job));

function addFiles(files) {
  const images = [...files].filter((file) => file.type.startsWith("image/"));
  if (files.length && !images.length) toast("Those files aren't images.", true);
  for (const file of images) {
    const body = new FormData();
    body.append("file", file, file.name || "pasted.png");
    enqueue(() => addSource({ method: "POST", body }, file.name || "pasted"));
  }
}

const addUrl = (url) => enqueue(() => addSource({ json: { url } }, "Web image"));

function discard(item) {
  const index = items.indexOf(item);
  if (index < 0) return;
  items.splice(index, 1);
  if (item.id) api(`items/${item.id}`, { method: "DELETE" }).catch(() => {});
  if (item === current) select(items[Math.min(index, items.length - 1)] || null);
  renderList();
  updateActions();
}

// ---------- image list ----------

function drawThumb(item) {
  item.thumb ??= newCanvas(88, 112);
  const c = item.thumb.getContext("2d");
  c.clearRect(0, 0, 88, 112);
  if (!item.cut) return;
  const scale = Math.min(88 / item.width, 112 / item.height);
  const [w, h] = [item.width * scale, item.height * scale];
  c.imageSmoothingQuality = "high";
  c.drawImage(item.cut, (88 - w) / 2, (112 - h) / 2, w, h);
}

function renderList() {
  $("list").replaceChildren(...items.map((item) => {
    const row = document.createElement("li");
    row.className = item === current ? "current" : "";
    const pick = document.createElement("button");
    pick.className = "pick";
    pick.setAttribute("aria-current", item === current);
    const text = document.createElement("span");
    const status = document.createElement("small");
    status.textContent = item.placed || item.status;
    text.append(item.name, status);
    item.thumb ??= newCanvas(88, 112);
    pick.append(item.thumb, text);
    pick.onclick = () => select(item);
    const remove = document.createElement("button");
    remove.className = "remove";
    remove.textContent = "✕";
    remove.title = `Remove ${item.name}`;
    remove.setAttribute("aria-label", remove.title);
    remove.onclick = () => {
      if (item.saved || confirm(`Remove ${item.name}? Your edits haven't been saved.`)) discard(item);
    };
    row.append(pick, remove);
    return row;
  }));
}

function select(item) {
  current = item;
  const ready = !!item?.ready;
  $("empty").hidden = !!item;
  $("toolbar").hidden = $("output").hidden = !ready;
  if (ready) {
    $("name").value = item.name;
    $("trim").value = item.trim;
    [$("canvas-w").value, $("canvas-h").value] = item.canvasSize;
  }
  renderList();
  showBusy();
  showTab();
  if (ready) changed(item);
}

function showBusy() {
  const message = current && (current.busy || (!current.ready && current.status));
  $("busy").hidden = !message;
  $("busy").textContent = message || "";
}

// ---------- placement ----------

// Placement covers the whole source image. The box on screen hugs only its visible part.
function boxOf(item) {
  const { x, y, w, h, flip } = item.placement;
  const { t, b } = item.bounds;
  const [l, r] = flip ? [1 - item.bounds.r, 1 - item.bounds.l] : [item.bounds.l, item.bounds.r];
  return { x: x + l * w, y: y + t * h, w: (r - l) * w, h: (b - t) * h };
}

function setBox(item, box) {
  const old = boxOf(item);
  scaleFrom(item, old.x, old.y, box.w / old.w, box.h / old.h);
  item.placement.x += box.x - old.x;
  item.placement.y += box.y - old.y;
}

function scaleFrom(item, x, y, sx, sy) {
  const p = item.placement;
  item.placement = { ...p, x: x - (x - p.x) * sx, y: y - (y - p.y) * sy, w: p.w * sx, h: p.h * sy };
}

const cardSize = (item) => (item.kind === "none" ? item.canvasSize : CARD);
const openArea = (item) =>
  item.kind === "none" ? { x: 0, y: 0, w: item.canvasSize[0], h: item.canvasSize[1] } : WINDOW;

function resetPlacement(item, scale) {
  item.placement = {
    x: 0, y: 0, w: item.width * scale, h: item.height * scale, flip: item.placement?.flip || false,
  };
}

function visibleSize(item) {
  const { l, t, r, b } = item.bounds;
  return [(r - l) * item.width, (b - t) * item.height];
}

// Fill the card's width. Tall art starts at the top, short art sits at the bottom.
function fitWidth(item) {
  const area = openArea(item);
  const [w, h] = visibleSize(item);
  const scale = area.w / w;
  resetPlacement(item, scale);
  setBox(item, {
    x: area.x, y: h * scale >= area.h ? area.y : area.y + area.h - h * scale, w: w * scale, h: h * scale,
  });
}

function fitAll(item) {
  const area = openArea(item);
  const [w, h] = visibleSize(item);
  const scale = Math.min(area.w / w, area.h / h);
  resetPlacement(item, scale);
  setBox(item, {
    x: area.x + (area.w - w * scale) / 2, y: area.y + area.h - h * scale, w: w * scale, h: h * scale,
  });
}

// ---------- undo ----------

const snapshot = (item, kind) =>
  kind === "mask" ? { kind, mask: copyCanvas(item.mask) } : { kind, placement: { ...item.placement } };

function remember(item, kind) {
  item.history.push(snapshot(item, kind));
  // Masks of large images use a lot of memory, so keep fewer of those.
  const limit = Math.min(50, Math.max(5, Math.floor(60e6 / (item.width * item.height))));
  while (item.history.length > limit) item.history.shift();
  item.future = [];
}

function step(from, to) {
  const item = current;
  const entry = item?.ready && !item.busy && item[from].pop();
  if (!entry) return;
  item[to].push(snapshot(item, entry.kind));
  if (entry.kind === "mask") {
    item.mask = entry.mask;
    setTab("touch");
    maskChanged(item);
  } else {
    item.placement = entry.placement;
    setTab("fit");
    changed(item);
  }
}

let nudging = 0;
function edit(change, { group = false } = {}) {
  const item = current;
  if (!item?.ready) return;
  // Treat a quick run of scrolls or nudges as one undo step.
  if (!group || Date.now() - nudging > 600) remember(item, "place");
  nudging = group ? Date.now() : 0;
  change(item);
  item.saved = false;
  changed(item);
}

// ---------- drawing ----------

function changed(item) {
  if (item !== current) return;
  updateActions();
  draw();
  schedulePreview();
}

let drawQueued = false;
function draw() {
  if (drawQueued) return;
  drawQueued = true;
  requestAnimationFrame(() => {
    drawQueued = false;
    const ratio = devicePixelRatio;
    const [w, h] = [canvas.clientWidth, canvas.clientHeight];
    if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(h * ratio)) {
      canvas.width = Math.round(w * ratio);
      canvas.height = Math.round(h * ratio);
    }
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, w, h);
    if (!current?.ready) return;
    if (tab === "touch") drawTouch(current, w, h);
    else drawFit(current, w, h);
  });
}

function touchView(item) {
  if (!item.view) {
    const [w, h] = [canvas.clientWidth, canvas.clientHeight];
    const scale = Math.min((w - 40) / item.width, (h - 40) / item.height);
    item.view = { scale, x: (w - item.width * scale) / 2, y: (h - item.height * scale) / 2 };
  }
  return item.view;
}

let pointer = null;

function drawTouch(item) {
  const { scale, x, y } = touchView(item);
  const [w, h] = [item.width * scale, item.height * scale];
  ctx.imageSmoothingEnabled = scale < 3;
  if ($("ghost").checked) {
    ctx.globalAlpha = 0.22;
    ctx.drawImage(item.source, x, y, w, h);
    ctx.globalAlpha = 1;
  }
  ctx.drawImage(item.cut, x, y, w, h);
  ctx.strokeStyle = "#fff6";
  ctx.lineWidth = 1;
  ctx.strokeRect(x, y, w, h);
  if (pointer && activeTool() !== "pan") {
    for (const [color, grow] of [["#000", 1], ["#fff", 0]]) {
      ctx.strokeStyle = color;
      ctx.beginPath();
      ctx.arc(pointer.x, pointer.y, $("brush").value / 2 + grow, 0, 7);
      ctx.stroke();
    }
  }
}

function fitView(item) {
  const [cw, ch] = cardSize(item);
  const [w, h] = [canvas.clientWidth, canvas.clientHeight];
  let scale = Math.min((w - 80) / cw, (h - 80) / ch);
  if (scale > 1) scale = Math.floor(scale * 2) / 2;
  return { scale, x: Math.round((w - cw * scale) / 2), y: Math.round((h - ch * scale) / 2), cw, ch };
}

function drawArt(item, view) {
  const { x, y, w, h, flip } = item.placement;
  ctx.save();
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.translate(view.x + (flip ? x + w : x) * view.scale, view.y + y * view.scale);
  ctx.scale(flip ? -1 : 1, 1);
  ctx.drawImage(item.exact || item.cut, 0, 0, w * view.scale, h * view.scale);
  ctx.restore();
}

function handlesOf(box, view) {
  const [l, t] = [view.x + box.x * view.scale, view.y + box.y * view.scale];
  const [w, h] = [box.w * view.scale, box.h * view.scale];
  const sides = $("lock").checked ? [0, 1] : [0, 0.5, 1];
  const handles = [];
  for (const fx of sides) {
    for (const fy of sides) if (fx !== 0.5 || fy !== 0.5) handles.push({ fx, fy, x: l + w * fx, y: t + h * fy });
  }
  return handles;
}

function drawFit(item) {
  const view = fitView(item);
  const { scale, x, y, cw, ch } = view;
  const layers = templates[item.kind];
  ctx.globalAlpha = 0.25; // art that hangs off the card
  drawArt(item, view);
  ctx.globalAlpha = 1;
  ctx.save();
  ctx.beginPath();
  ctx.rect(x, y, cw * scale, ch * scale);
  ctx.clip();
  ctx.imageSmoothingEnabled = false;
  if (layers) ctx.drawImage(layers.under, x, y, cw * scale, ch * scale);
  drawArt(item, view);
  ctx.imageSmoothingEnabled = false;
  if (layers) ctx.drawImage(layers.over, x, y, cw * scale, ch * scale);
  ctx.restore();
  if (item.kind === "none") {
    ctx.strokeStyle = "#fff8";
    ctx.strokeRect(x - 0.5, y - 0.5, cw * scale + 1, ch * scale + 1);
  }

  const box = boxOf(item);
  ctx.lineWidth = 1.5;
  ctx.strokeStyle = "#7ab8ff";
  ctx.strokeRect(x + box.x * scale, y + box.y * scale, box.w * scale, box.h * scale);
  ctx.fillStyle = "#fff";
  for (const handle of handlesOf(box, view)) {
    ctx.fillRect(handle.x - 5, handle.y - 5, 10, 10);
    ctx.strokeRect(handle.x - 5, handle.y - 5, 10, 10);
  }
  if (document.activeElement !== $("art-w")) $("art-w").value = Math.round(box.w);
  if (document.activeElement !== $("art-h")) $("art-h").value = Math.round(box.h);
}

// ---------- preview ----------

const specOf = (item) => ({
  id: item.id, name: item.name, kind: item.kind, placement: item.placement,
  canvas: cardSize(item), trim: item.trim,
});

let previewTimer, previewRun = 0;
function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(guarded(updatePreview), 100);
}

async function updatePreview() {
  const item = current;
  if (!item?.ready || item.busy) return;
  const run = ++previewRun;
  await syncMask(item);
  const load = async (scale) => (await api("preview", { json: { ...specOf(item), scale } })).blob();
  const blobs = await Promise.all([load(2), load(1)]);
  if (run !== previewRun) return;
  ["preview-2", "preview-1"].forEach((id, index) => {
    URL.revokeObjectURL($(id).src);
    $(id).src = URL.createObjectURL(blobs[index]);
  });
  if (!item.exact || item.exactTrim !== item.trim) {
    const trim = item.trim;
    const exact = await getImage(`items/${item.id}/cut?trim=${trim}`);
    if (run !== previewRun || item.dirty) return;
    item.exact = exact;
    item.exactTrim = trim;
    draw();
  }
}

// ---------- pointer and keyboard ----------

let drag = null;
let spaceDown = false;
const activeTool = () => (spaceDown ? "pan" : tool);

function toImage(item, point) {
  const view = touchView(item);
  return { x: (point.x - view.x) / view.scale, y: (point.y - view.y) / view.scale };
}

function brushLine(item, from, to) {
  const c = item.mask.getContext("2d");
  c.globalCompositeOperation = drag.tool === "erase" ? "destination-out" : "source-over";
  c.strokeStyle = "#fff";
  c.lineCap = c.lineJoin = "round";
  c.lineWidth = $("brush").value / touchView(item).scale;
  c.beginPath();
  c.moveTo(from.x, from.y);
  c.lineTo(to.x, to.y);
  c.stroke();
  refreshCut(item);
}

function handleAt(item, point) {
  return handlesOf(boxOf(item), fitView(item)).find(
    (handle) => Math.abs(handle.x - point.x) <= 10 && Math.abs(handle.y - point.y) <= 10);
}

canvas.addEventListener("pointerdown", (event) => {
  const item = current;
  if (!item?.ready || item.busy || drag) return;
  canvas.setPointerCapture(event.pointerId);
  const point = { x: event.offsetX, y: event.offsetY };
  if (tab === "touch") {
    if (event.button !== 0 || activeTool() === "pan") {
      drag = { item, mode: "pan", start: point, view: { ...touchView(item) } };
      return;
    }
    remember(item, "mask");
    const at = toImage(item, point);
    drag = { item, mode: "brush", tool, last: at };
    brushLine(item, at, { x: at.x + 0.01, y: at.y });
    draw();
  } else if (event.button === 0) {
    const handle = handleAt(item, point);
    drag = {
      item, mode: handle ? "resize" : "move", handle, start: point, moved: false,
      placement: { ...item.placement }, box: boxOf(item),
    };
  }
});

canvas.addEventListener("pointermove", (event) => {
  const point = (pointer = { x: event.offsetX, y: event.offsetY });
  const item = current;
  if (!item?.ready) return;
  if (!drag) {
    if (tab === "touch") {
      canvas.style.cursor = activeTool() === "pan" ? "grab" : "none";
      draw();
    } else {
      const handle = handleAt(item, point);
      canvas.style.cursor = !handle ? "move"
        : handle.fx === 0.5 ? "ns-resize" : handle.fy === 0.5 ? "ew-resize"
        : handle.fx === handle.fy ? "nwse-resize" : "nesw-resize";
    }
    return;
  }
  if (drag.item !== item) return;
  if (drag.mode === "pan") {
    item.view = { ...drag.view, x: drag.view.x + point.x - drag.start.x, y: drag.view.y + point.y - drag.start.y };
    draw();
    return;
  }
  if (drag.mode === "brush") {
    const at = toImage(item, point);
    brushLine(item, drag.last, at);
    drag.last = at;
    draw();
    return;
  }
  const { scale } = fitView(item);
  const dx = (point.x - drag.start.x) / scale;
  const dy = (point.y - drag.start.y) / scale;
  if (!drag.moved) {
    if (!dx && !dy) return;
    remember(item, "place");
    drag.moved = true;
  }
  item.placement = { ...drag.placement };
  if (drag.mode === "move") {
    item.placement.x += dx;
    item.placement.y += dy;
  } else {
    const { fx, fy } = drag.handle;
    const box = drag.box;
    let sx = fx === 0.5 ? 1 : Math.max(1 / box.w, 1 + (fx ? dx : -dx) / box.w);
    let sy = fy === 0.5 ? 1 : Math.max(1 / box.h, 1 + (fy ? dy : -dy) / box.h);
    if ($("lock").checked) sx = sy = Math.abs(sx - 1) > Math.abs(sy - 1) ? sx : sy;
    scaleFrom(item, box.x + box.w * (1 - fx), box.y + box.h * (1 - fy), sx, sy);
  }
  item.saved = false;
  changed(item);
});

function endDrag() {
  const finished = drag;
  drag = null;
  if (finished?.mode === "brush") maskChanged(finished.item);
}
canvas.addEventListener("pointerup", endDrag);
canvas.addEventListener("pointercancel", endDrag);
canvas.addEventListener("pointerleave", () => { pointer = null; draw(); });
canvas.addEventListener("contextmenu", (event) => event.preventDefault());

canvas.addEventListener("wheel", (event) => {
  event.preventDefault();
  const item = current;
  if (!item?.ready || drag) return;
  const factor = Math.exp(-event.deltaY * (event.deltaMode ? 0.03 : 0.001));
  if (tab === "touch") {
    const view = touchView(item);
    const scale = Math.min(40, Math.max(0.05, view.scale * factor));
    const k = scale / view.scale;
    item.view = { scale, x: event.offsetX - (event.offsetX - view.x) * k, y: event.offsetY - (event.offsetY - view.y) * k };
    draw();
  } else {
    const view = fitView(item);
    edit(() => scaleFrom(item, (event.offsetX - view.x) / view.scale, (event.offsetY - view.y) / view.scale, factor, factor),
      { group: true });
  }
}, { passive: false });

const typing = (target) => target.matches?.("input:not([type=range]):not([type=checkbox]), select");

addEventListener("keydown", (event) => {
  if (typing(event.target) || !current?.ready) return;
  const key = event.key.toLowerCase();
  if (event.ctrlKey || event.metaKey) {
    if (key === "z") event.shiftKey ? step("future", "history") : step("history", "future");
    else if (key === "y") step("future", "history");
    else return;
    event.preventDefault();
    return;
  }
  if (tab === "touch") {
    if (key === "e") setTool("erase");
    else if (key === "r") setTool("restore");
    else if (key === "[") $("brush").value -= 4;
    else if (key === "]") $("brush").value = +$("brush").value + 4;
    else if (key === " " && event.target === canvas || key === " " && event.target === document.body) {
      spaceDown = true;
      event.preventDefault();
    } else return;
    draw();
  } else if (event.target === canvas || event.target === document.body) {
    const move = { arrowleft: [-1, 0], arrowright: [1, 0], arrowup: [0, -1], arrowdown: [0, 1] }[key];
    if (!move) return;
    event.preventDefault();
    const by = event.shiftKey ? 10 : 1;
    edit((item) => {
      item.placement.x += move[0] * by;
      item.placement.y += move[1] * by;
    }, { group: true });
  }
});
addEventListener("keyup", (event) => {
  if (event.key === " ") { spaceDown = false; draw(); }
});

// ---------- controls ----------

const press = (selector, isOn) => all(selector).forEach((button) => button.setAttribute("aria-pressed", isOn(button)));

function setTool(name) {
  tool = name;
  press("[data-tool]", (button) => button.dataset.tool === tool);
}

function setTab(name) {
  tab = name;
  showTab();
}

function showTab() {
  press("[data-tab]", (button) => button.dataset.tab === tab);
  all(".tools").forEach((group) => (group.hidden = group.dataset.for !== tab));
  $("hint").textContent = current?.ready ? HINTS[tab] : "";
  canvas.style.cursor = "";
  draw();
}

function updateActions() {
  const item = current;
  const ready = items.filter((other) => other.ready);
  if (!item?.ready) return;
  press("[data-kind]", (button) => button.dataset.kind === item.kind);
  $("canvas-size").hidden = item.kind !== "none";
  $("undo").disabled = !item.history.length;
  $("redo").disabled = !item.future.length;
  const what = $("what").value;
  $("what").querySelector("[value=aseprite]").disabled = item.kind === "none";
  if (item.kind === "none" && what === "aseprite") $("what").value = "card";
  $("sizes").hidden = $("what").value === "full";
  $("save-all").disabled = $("append-all").disabled = ready.length < 2;
  const sheet = sheetList.find((entry) => entry.id === $("sheet").value);
  $("append").disabled = !sheet?.slot;
  $("append-all").disabled ||= !sheet?.slot;
  $("slot").textContent = !sheet ? "Choose the sheet to add to. Its 1x and 2x files are updated together."
    : sheet.error || `Next free slot: x = ${sheet.slot.x}, y = ${sheet.slot.y}`
      + (sheet.slot.new_row ? ". The sheet is full, so a row will be added." : "");
}

all("[data-tab]").forEach((button) => (button.onclick = () => setTab(button.dataset.tab)));
all("[data-tool]").forEach((button) => (button.onclick = () => setTool(button.dataset.tool)));
all("[data-kind]").forEach((button) => (button.onclick = () => {
  current.kind = lastKind = button.dataset.kind;
  current.saved = false;
  changed(current);
}));

$("add").onclick = () => $("file").click();
$("file").onchange = () => { addFiles($("file").files); $("file").value = ""; };
$("url-form").onsubmit = (event) => {
  event.preventDefault();
  if ($("url").value.trim()) addUrl($("url").value.trim());
  $("url").value = "";
};
$("undo").onclick = () => step("history", "future");
$("redo").onclick = () => step("future", "history");
$("ghost").onchange = $("lock").onchange = $("brush").oninput = draw;
$("trim").oninput = () => {
  current.trim = Math.min(10, Math.max(0, Math.round(+$("trim").value || 0)));
  current.saved = false;
  changed(current);
};
$("fill").onclick = () => edit(fitWidth);
$("contain").onclick = () => edit(fitAll);
$("flip").onclick = () => edit((item) => {
  const before = boxOf(item);
  item.placement.flip = !item.placement.flip;
  item.placement.x += before.x - boxOf(item).x;
});
for (const [id, side, other] of [["art-w", "w", "h"], ["art-h", "h", "w"]]) {
  $(id).onchange = () => {
    const value = +$(id).value;
    if (!(value >= 1 && value <= 10000)) return draw();
    edit((item) => {
      const box = boxOf(item);
      const next = { ...box, [side]: value };
      if ($("lock").checked) next[other] = box[other] * value / box[side];
      setBox(item, next);
    });
  };
}
for (const [id, index] of [["canvas-w", 0], ["canvas-h", 1]]) {
  $(id).onchange = () => {
    current.canvasSize[index] = Math.min(4096, Math.max(1, Math.round(+$(id).value || CARD[index])));
    $(id).value = current.canvasSize[index];
    current.saved = false;
    changed(current);
  };
}
$("name").oninput = () => { current.name = $("name").value; renderList(); };
$("what").onchange = updateActions;

const replaceMask = (makeMask) => guarded(async () => {
  const item = current;
  if (item.busy) return;
  const before = snapshot(item, "mask");
  await makeMask(item);
  item.history.push(before);
  item.future = [];
  maskChanged(item);
  renderList();
});
$("recut").onclick = replaceMask(async (item) => {
  const status = item.status;
  try {
    await cutOut(item, $("model").value);
    item.status = "Cutout ready";
  } catch (error) {
    item.status = status;
    renderList();
    throw error;
  }
});
$("keep-all").onclick = replaceMask((item) => { item.mask = fullMask(item); });

// ---------- saving ----------

async function working(button, action) {
  if (button.dataset.working) return;
  button.dataset.working = "1";
  try {
    await action();
  } catch (error) {
    toast(error.message, true);
  } finally {
    delete button.dataset.working;
  }
}

async function save(targets, batch) {
  const what = $("what").value;
  if (what === "aseprite") {
    const bare = targets.find((item) => item.kind === "none");
    if (bare) throw new Error(`${bare.name} has no card type, so it can't be an Aseprite file. Choose a type, or save PNGs.`);
  }
  await Promise.all(targets.map(syncMask));
  const sizes = all("#sizes input:checked").map((box) => +box.value);
  const result = await (await api("save", { json: { what, sizes, batch, items: targets.map(specOf) } })).json();
  if (result.cancelled) return;
  targets.forEach((item) => (item.saved = true));
  toast("Saved:\n" + result.saved.join("\n"));
}

const readyItems = () => items.filter((item) => item.ready && !item.busy);
$("save").onclick = () => working($("save"), () => save([current], false));
$("save-all").onclick = () => working($("save-all"), () => save(readyItems(), true));

async function loadSheets(chosen) {
  sheetList = await (await api("sheets")).json();
  chosen ??= $("sheet").value;
  const options = sheetList.map((sheet) => new Option(sheet.name.replace("AtlasJokers_", ""), sheet.id));
  $("sheet").replaceChildren(new Option("Choose a sheet", ""), ...options);
  $("sheet").value = sheetList.some((sheet) => sheet.id === chosen) ? chosen : "";
  updateActions();
}

async function append(targets) {
  const odd = targets.find((item) => String(cardSize(item)) !== String(CARD));
  if (odd) throw new Error(`${odd.name} isn't card-sized. Choose a card type, or set its canvas to 142 × 190.`);
  const repeats = targets.filter((item) => item.placed).map((item) => item.name);
  if (repeats.length && !confirm(`Already added to a spritesheet: ${repeats.join(", ")}. Add again in a new slot?`)) return;
  await Promise.all(targets.map(syncMask));
  const sheet = sheetList.find((entry) => entry.id === $("sheet").value);
  const result = await (await api("sheets/append", { json: { sheet: sheet.id, items: targets.map(specOf) } })).json();
  const label = sheet.name.replace("AtlasJokers_", "");
  targets.forEach((item, index) => {
    const { x, y } = result.slots[index];
    item.placed = `${label}: x = ${x}, y = ${y}`;
    item.saved = true;
  });
  renderList();
  toast(targets.map((item) => `${item.name} → ${item.placed}`).join("\n") + "\nBoth the 1x and 2x sheets were updated.");
  await loadSheets();
}

$("sheet").onchange = updateActions;
addEventListener("focus", guarded(() => loadSheets())); // the sheets may have been edited in Aseprite
$("append").onclick = () => working($("append"), () => append([current]));
$("append-all").onclick = () => working($("append-all"), () => append(readyItems()));
$("browse").onclick = () => working($("browse"), async () => {
  const result = await (await api("sheets/browse", { method: "POST" })).json();
  if (!result.cancelled) await loadSheets(result.id);
});

// ---------- drop and paste ----------

addEventListener("dragover", (event) => { event.preventDefault(); document.body.classList.add("dropping"); });
addEventListener("dragleave", (event) => { if (!event.relatedTarget) document.body.classList.remove("dropping"); });
addEventListener("drop", (event) => {
  event.preventDefault();
  document.body.classList.remove("dropping");
  const url = event.dataTransfer.getData("text/uri-list").split("\n").find((line) => line && !line.startsWith("#"));
  if (event.dataTransfer.files.length) addFiles(event.dataTransfer.files);
  else if (url) addUrl(url.trim());
});
addEventListener("paste", (event) => {
  if (event.clipboardData.files.length) {
    event.preventDefault();
    addFiles(event.clipboardData.files);
  } else if (!typing(event.target)) {
    const text = event.clipboardData.getData("text").trim();
    if (/^https?:\/\/\S+$/.test(text)) addUrl(text);
  }
});

addEventListener("beforeunload", (event) => {
  if (items.some((item) => !item.saved)) event.preventDefault();
});
new ResizeObserver(() => {
  if (current && !drag) current.view = null;
  draw();
}).observe($("stage"));

guarded(async () => {
  setTool("erase");
  showTab();
  models = (await (await api("config")).json()).models;
  await Promise.all(["character", "stand", "effect", "item"].map(async (kind) => {
    const [under, over] = await Promise.all(["under", "over"].map((part) => getImage(`templates/${kind}/${part}`)));
    templates[kind] = { under, over };
  }));
  await loadSheets();
  draw();
})();
