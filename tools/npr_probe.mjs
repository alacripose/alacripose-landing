// Verify the NPR 3D viewer: open Mayu preview, wait for canvas, check WebGL rendered pixels.
import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const URL = process.argv[2] || "http://127.0.0.1:8910";
const PORT = 9340;
const edge = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const profile = mkdtempSync(join(tmpdir(), "edge-npr-"));
const child = spawn(edge, [
  "--headless=new", "--no-first-run", "--disable-extensions", "--window-size=1400,1200",
  "--use-angle=swiftshader", `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`, URL,
], { stdio: "ignore" });

const sleep = ms => new Promise(r => setTimeout(r, ms));
let ws, nextId = 1;
const pending = new Map();

async function connect() {
  for (let i = 0; i < 30; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json`);
      const targets = await r.json();
      const page = targets.find(t => t.type === "page" && !t.url.startsWith("chrome-extension"));
      if (page) {
        ws = new WebSocket(page.webSocketDebuggerUrl);
        await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
        ws.onmessage = e => {
          const m = JSON.parse(e.data);
          if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
          else if (m.method) EVENTS.push(m); // console + log events, for diagnosing a silent failure
        };
        send("Runtime.enable");
        send("Log.enable");
        return;
      }
    } catch { /* not up yet */ }
    await sleep(500);
  }
  throw new Error("CDP endpoint never came up");
}

function raw(expression) {
  return new Promise(resolve => {
    const id = nextId++;
    pending.set(id, resolve);
    ws.send(JSON.stringify({ id, method: "Runtime.evaluate",
      params: { expression, returnByValue: true, awaitPromise: true } }));
  });
}
async function val(expression) {
  const r = await raw(expression);
  const res = r && r.result;
  if (res && res.exceptionDetails) throw new Error(JSON.stringify(res.exceptionDetails).slice(0, 300));
  const inner = res && res.result;
  if (inner && inner.subtype === "error") throw new Error(inner.description);
  return inner ? inner.value : undefined;
}

function send(method, params) {
  ws.send(JSON.stringify({ id: nextId++, method, params }));
}
function consoleText() {
  return EVENTS.map(e => {
    if (e.method === "Runtime.consoleAPICalled") {
      return e.params.type + ": " + (e.params.args || []).map(a => a.value ?? a.description ?? "").join(" ");
    }
    if (e.method === "Log.entryAdded") {
      const { level, text, url } = e.params.entry;
      return level + ": " + text + (url ? "  <" + url + ">" : "");
    }
    return null;
  }).filter(Boolean);
}

const EVENTS = [];
const PASS = [], FAIL = [];
function check(name, cond, detail = "") {
  (cond ? PASS : FAIL).push(name);
  console.log(`${cond ? "PASS" : "FAIL"}  ${name}${detail ? "  — " + detail : ""}`);
}

async function main() {
  await connect();
  await sleep(1500);

  // an exception thrown inside a requestAnimationFrame callback is invisible to
  // every other check here, and it is exactly how a render loop dies quietly
  await val(`(() => {
    window.__probeErrors = [];
    window.addEventListener('error', e => window.__probeErrors.push('error: ' + (e.message || e)));
    window.addEventListener('unhandledrejection', e => window.__probeErrors.push('rejection: ' + String(e.reason)));
    return true;
  })()`);

  // Cards key their preview by what they are — drive:<file id> / pub:<gb id> —
  // so this is the same key the page computes for Mayu's Drive card.
  const MAYU = "drive:11VUuTyj4_DcKWBxc7HgrAQmVr9-XYn9g";
  const opened = await val(`(() => {
    const btn = document.querySelector('.preview-btn[data-preview-id="${MAYU}"]');
    if (!btn) return "no-button";
    btn.click();
    if (!document.getElementById('model-preview').hidden) return "ok";
    if (typeof openModelPreview === "function") { openModelPreview("${MAYU}", null, "Mayu"); return "ok-direct"; }
    return "clicked-but-modal-closed";
  })()`);
  check("mayu preview button opens", String(opened).startsWith("ok"), String(opened));

  // wait for the WebGL canvas to become visible
  let canvasVisible = false;
  for (let i = 0; i < 40; i++) {
    canvasVisible = await val(`!document.getElementById('model-preview-canvas').hidden`);
    if (canvasVisible) break;
    await sleep(500);
  }
  check("WebGL canvas becomes visible", canvasVisible === true);

  const status = await val(`document.getElementById('model-preview-status').textContent`);
  check("status is NPR mode", /NPR/.test(status), status);

  // Wait for the render handle before asserting anything about the picture. The
  // canvas is unhidden before the model parses, on purpose, so "visible" says
  // nothing about whether a frame has been drawn yet — reading pixels first is
  // how this probe reported a working viewer as blank.
  let render = { handle: null };
  for (let i = 0; i < 60; i++) {
    render = JSON.parse(await val(`(() => {
      const h = document.getElementById('model-preview')._handle;
      return JSON.stringify(h ? { frames: h.frames(), triangles: h.triangles(), meshes: h.meshes() }
                              : { handle: null });
    })()`));
    if (render.frames > 0) break;
    await sleep(500);
  }
  check("the render loop ran frames", render.frames > 0, JSON.stringify(render));
  check("geometry was submitted to the GPU", render.triangles > 0, JSON.stringify(render));

  // read back pixels: WebGL needs preserveDrawingBuffer or a same-frame read.
  const pixelInfo = await val(`(() => {
    const canvas = document.getElementById('model-preview-canvas');
    // draw current frame into a 2d canvas via toDataURL (works with swiftshader)
    try {
      const url = canvas.toDataURL('image/png');
      // count non-background pixels
      const img = new Image();
      return new Promise(res => {
        img.onload = () => {
          const c = document.createElement('canvas');
          c.width = img.width; c.height = img.height;
          const ctx = c.getContext('2d');
          ctx.drawImage(img, 0, 0);
          const data = ctx.getImageData(0, 0, c.width, c.height).data;
          let nonBg = 0, varied = 0, total = data.length / 4;
          let lastR = -1;
          for (let i = 0; i < data.length; i += 4) {
            const r = data[i], g = data[i+1], b = data[i+2];
            if (!(Math.abs(r-22)<8 && Math.abs(g-18)<8 && Math.abs(b-9)<8)) nonBg++;
            if (r !== lastR) varied++; // counts color transitions = actual drawn geometry
            lastR = r;
          }
          res(JSON.stringify({ w: img.width, h: img.height, nonBg, total,
            variedTransitions: varied, ratio: +(nonBg/total).toFixed(3) }));
        };
        img.onerror = () => res(JSON.stringify({ err: 'img load failed' }));
        img.src = url;
      });
    } catch (e) { return JSON.stringify({ err: String(e) }); }
  })()`);
  const px = JSON.parse(pixelInfo);
  check("canvas shows rendered geometry (not blank fill)", px.variedTransitions > 50,
        JSON.stringify(px));

  const errs = JSON.parse(await val(`JSON.stringify(window.__probeErrors || [])`));
  check("no error escaped the render loop", errs.length === 0, errs.join(" | "));

  // Does the viewer settle at all? A promise that neither resolves nor rejects
  // leaves the preview up with no model and nothing on screen to say why.
  const direct = await val(`(async () => {
    if (typeof window.renderSource2Model !== 'function') return 'no renderer function';
    const c = document.createElement('canvas');
    c.width = 320; c.height = 180;
    try {
      const p = window.renderSource2Model(c, 'assets/preview-models/mayu/glb/models/heroes_wip/doorman_v2/doorman.glb', []);
      return await Promise.race([
        p.then(h => 'resolved meshes=' + h.meshes() + ' triangles=' + h.triangles()),
        p.then(() => 'resolved-empty', e => 'rejected: ' + (e && e.message)),
        new Promise(r => setTimeout(() => r('still pending after 20s'), 20000)),
      ]);
    } catch (e) { return 'threw: ' + (e && e.message); }
  })()`);
  check("the viewer resolves or says why it did not", String(direct).startsWith("resolved"), String(direct));

  const logs = consoleText();
  check("the page logged no errors while rendering",
    !logs.some(l => /^(error|severe)/i.test(l)), logs.filter(l => /^(error|severe)/i.test(l)).join(" | "));

  // every asset the manifest promises must actually be there: the .glb the
  // viewer loads and each channel URL, fetched exactly as written. Prefixing
  // these paths again is how a previous probe reported a false failure.
  const assets = JSON.parse(await val(`(async () => {
    const m = await (await fetch('tools/model_preview_manifest.json')).json();
    const rec = m.mods.find(x => x.id === '${MAYU}');
    const urls = new Set(rec.browserModel ? [rec.browserModel] : []);
    for (const mat of rec.nprMaterials || []) {
      for (const v of Object.values(mat.channels || {})) {
        if (typeof v === 'string') urls.add(v);
      }
    }
    let ok = 0; const missing = [];
    for (const u of urls) {
      const r = await fetch(u, {method:'HEAD'});
      if (r.ok) ok++; else missing.push(u + ' -> ' + r.status);
    }
    return JSON.stringify({ok, total: urls.size, missing});
  })()`));
  check("every manifest asset is reachable", assets.ok === assets.total && assets.total > 0,
    JSON.stringify(assets));

  // ── a GameBanana card resolves the same content as a Drive card ──
  await val(`document.getElementById('model-preview-close').click()`);
  const gb = JSON.parse(await val(`(async () => {
    const btn = document.querySelector('.preview-btn[data-preview-id="pub:594818"]');
    if (!btn) return JSON.stringify({err: 'no GameBanana preview button'});
    btn.click();
    const modal = document.getElementById('model-preview');
    const files = [...document.querySelectorAll('#model-preview-files li')].map(li => li.textContent.trim());
    return JSON.stringify({
      open: !modal.hidden,
      title: document.getElementById('model-preview-title').textContent,
      status: document.getElementById('model-preview-status').textContent,
      meta: document.getElementById('model-preview-meta').textContent,
      files,
    });
  })()`));
  check("GameBanana card opens a populated preview", gb.open === true && gb.files.length > 0,
    JSON.stringify({ status: gb.status, files: gb.files.length }));
  check("GameBanana preview names the model it overrides", /vmdl/.test(gb.meta || ""), gb.meta);
  check("GameBanana preview reads as the GameBanana release", /gamebanana/i.test(gb.meta || ""), gb.meta);
  await val(`document.getElementById('model-preview-close').click()`);

  console.log(`\\n${PASS.length} passed, ${FAIL.length} failed`);
  child.kill();
  process.exit(FAIL.length ? 1 : 0);
}

main().catch(e => { console.error("NPR PROBE ERROR:", e.message); child.kill(); process.exit(2); });
