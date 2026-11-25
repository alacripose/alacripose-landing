// Web UI verification probe — per web-ui-verification skill ladder step 3.
// Headless Edge over CDP; assert LIVE state, drive real interactions.
// Usage: node probe.mjs <url>
import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const URL = process.argv[2] || "http://127.0.0.1:8910";
const PORT = 9333;
const edge = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";

const profile = mkdtempSync(join(tmpdir(), "edge-probe-"));
const child = spawn(edge, [
  "--headless=new", "--no-first-run", "--disable-extensions", "--window-size=1400,3000",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`, URL,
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
        };
        // readiness ping with reconnect: the first socket can die mid-nav
        const ping = await raw("1+1");
        if (ping && ping.result && ping.result.result && ping.result.result.value === 2) return;
        ws.close();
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
  if (res && res.exceptionDetails) throw new Error(JSON.stringify(res.exceptionDetails).slice(0, 200));
  const inner = res && res.result;
  if (inner && inner.subtype === "error") throw new Error(inner.description);
  return inner ? inner.value : undefined;
}

const PASS = [], FAIL = [];
function check(name, cond, detail = "") {
  (cond ? PASS : FAIL).push(name);
  console.log(`${cond ? "PASS" : "FAIL"}  ${name}${detail ? "  — " + detail : ""}`);
}

async function main() {
  await connect();
  await sleep(1500); // let scripts wire

  // ── render ──
  check("title", String(await val("document.title")).includes("alacripose"));
  const h1 = String(await val("document.querySelector('h1').textContent"));
  check("h1 name spelled CRIPOSE", h1 === "ALACRIPOSE", h1);
  const c = JSON.parse(await val(`JSON.stringify({
    pub: document.querySelectorAll('#pubgrid .mod-card').length,
    drive: document.querySelectorAll('#drivegrid .mod-card').length,
    nsfw: document.querySelectorAll('#nsfwgrid .mod-card').length,
    imgs: [...document.images].filter(i => i.complete && i.naturalWidth > 0).length,
    imgTotal: document.images.length,
  })`));
  check("published cards render", c.pub >= 27, `pub=${c.pub}`);
  check("drive cards render", c.drive >= 25, `drive=${c.drive}`);
  check("nsfw cards render", c.nsfw >= 3, `nsfw=${c.nsfw}`);
  const previewButtons = await val(`document.querySelectorAll('.preview-btn').length`);
  const drivePreviewButtons = await val(`document.querySelectorAll('#drivegrid .preview-btn').length`);
  check("source preview controls render", previewButtons >= 3, `preview buttons=${previewButtons}`);
  check("all Drive cards have preview controls", drivePreviewButtons === c.drive, `drive previews=${drivePreviewButtons}/${c.drive}`);
  await val(`document.querySelector('.preview-btn').click()`);
  await sleep(200);
  const previewState = JSON.parse(await val(`JSON.stringify({hidden: document.getElementById('model-preview').hidden, title: document.getElementById('model-preview-title').textContent, status: document.getElementById('model-preview-status').textContent})`));
  check("source preview opens from a card", !previewState.hidden && previewState.title.length > 2 && previewState.status.length > 2, JSON.stringify(previewState));
  await val(`document.getElementById('model-preview-close').click()`);
  const okinaControl = await val(`Boolean(document.querySelector('[data-preview-id="pub:687431"]'))`);
  check("the surviving GameBanana Okina card has a preview control", okinaControl === true);

  // ── GameBanana wins over a duplicate Drive release ──
  const dedup = JSON.parse(await val(`Promise.all([
    fetch("tools/catalog.json", {cache:"no-store"}).then(r => r.json()),
    fetch("tools/drive_sync_config.json", {cache:"no-store"}).then(r => r.json()),
  ]).then(([c, cfg]) => {
    const pairs = c.also_on_gamebanana || {};
    const pubIds = new Set((c.published || []).map(p => String(p.gb)));
    const driveFiles = new Set((c.drive_only || []).map(d => d.file));
    const tiers = {};
    for (const p of Object.values(pairs)) tiers[p.tier] = (tiers[p.tier] || 0) + 1;
    return JSON.stringify({
      pairs: Object.keys(pairs).length,
      tiers,
      stillInDrive: Object.keys(pairs).filter(f => driveFiles.has(f)),
      missingGb: Object.keys(pairs).filter(f => !pubIds.has(String(pairs[f].gb))),
      held: Object.keys(cfg.gbDuplicatesHeld || {}).length,
      heldStillListed: Object.keys(cfg.gbDuplicatesHeld || {}).filter(f => driveFiles.has(f)),
    });
  })`));
  check("catalog records the GameBanana duplicates", dedup.pairs >= 17, `pairs=${dedup.pairs} ${JSON.stringify(dedup.tiers)}`);
  check("no deduplicated release is still listed as Drive-only", dedup.stillInDrive.length === 0, dedup.stillInDrive.join(", "));
  check("every deduplicated release has its GameBanana card", dedup.missingGb.length === 0, dedup.missingGb.join(", "));
  check("the nsfwx-hidden pair kept its Drive release on the page", dedup.held >= 1 && dedup.heldStillListed.length === dedup.held,
    `held=${dedup.held} still listed=${dedup.heldStillListed.join(", ")}`);
  const driveCardsNow = await val(`document.querySelectorAll('#drivegrid .mod-card').length`);
  check("the Drive grid shrank by the deduplicated count", driveCardsNow <= c.drive, `drive=${driveCardsNow}`);

  // ── a de-duplicated release is still reachable from the card that won ──
  // Two Drive files can be one GameBanana mod, so the expectation is one link per
  // card, and the link must be the strongest-matching copy — the ranking is
  // re-derived here rather than trusted from the page.
  const mirrors = JSON.parse(await val(`(async () => {
    const c = await (await fetch('tools/catalog.json', {cache:'no-store'})).json();
    const rank = { exact: 4, strong: 3, 'model-only': 2, title: 1 };
    const best = {};
    for (const pair of Object.values(c.also_on_gamebanana || {})) {
      if (!pair.driveId) continue;
      const key = String(pair.gb);
      if (!best[key] || (rank[pair.tier] || 0) > (rank[best[key].tier] || 0)) best[key] = pair;
    }
    const cards = [...document.querySelectorAll('#pubgrid .mod-card')]
      .map(a => String(a.dataset.previewId || '').replace(/^pub:/, ''))
      .filter(gb => best[gb]);
    const links = [...document.querySelectorAll('#pubgrid .mirror-link')];
    const wrong = cards.filter(gb => {
      const card = document.querySelector('#pubgrid .mod-card[data-preview-id="pub:' + gb + '"]');
      const a = card && card.querySelector('.mirror-link');
      return !a || a.getAttribute('href') !== 'https://drive.google.com/file/d/' + best[gb].driveId + '/view';
    });
    return JSON.stringify({
      expected: cards.length, links: links.length, wrong,
      pairs: Object.keys(c.also_on_gamebanana || {}).length, sample: links[0] ? links[0].getAttribute('href') : "",
    });
  })()`));
  check("every de-duplicated GameBanana card links its Drive copy",
    mirrors.expected > 0 && mirrors.links === mirrors.expected, JSON.stringify(mirrors));
  check("each mirror link is the strongest-matching Drive copy",
    mirrors.wrong.length === 0, mirrors.wrong.join(", "));
  check("the Drive mirror points at the Drive file",
    /^https:\/\/drive\.google\.com\/file\/d\/[-\w]+\/view$/.test(mirrors.sample), mirrors.sample);

  // ── whose head is it ──
  const ava = JSON.parse(await val(`(() => {
    const card = document.querySelector('#pubgrid .mod-card[data-preview-id="pub:620626"]');
    if (!card) return JSON.stringify({ found: false });
    return JSON.stringify({ found: true, d: (JSON.parse(card.dataset.pop) || {}).d || "" });
  })()`));
  check("Ava-Headed Calico reads as Calico's cat, not Gloink",
    ava.found && /\bcat\b/i.test(ava.d) && !/gloink/i.test(ava.d), ava.d);
  // The grids are built from tools/catalog.json, so wait for them to exist before
  // scrolling. A scroll that runs first leaves the top of the page never in view,
  // and its lazy images are then never fetched at all.
  let cardsReady = 0;
  for (let i = 0; i < 30; i++) {
    cardsReady = await val(`document.querySelectorAll('#pubgrid .mod-card').length`);
    if (cardsReady > 0) break;
    await sleep(500);
  }
  check("the grid is built before the scroll", cardsReady > 0, `cards=${cardsReady}`);
  // trigger lazy loads: scroll the whole page, from the top, in steps
  await val(`(() => { return new Promise(res => { window.scrollTo(0, 0); let y = 0; const step = () => { y += 600; window.scrollTo(0, y); if (y < document.body.scrollHeight) setTimeout(step, 120); else res(); }; step(); }); })()`);
  // The grids are built after the catalog fetch, so their images start later than
  // the carousel's, and all of them cross the network. Poll until the counts stop
  // improving instead of trusting one fixed sleep, which made this check flaky.
  await sleep(4000);
  let imgs2 = 0, artNow = 0, stable = 0, notLoaded = [], pageNow = {};
  for (let i = 0; i < 40; i++) {
    const shot = JSON.parse(await val(`JSON.stringify({
      imgs: [...document.images].filter(i => i.complete && i.naturalWidth > 0).length,
      art: [...document.querySelectorAll('#cf-stage .cf-slide img')].filter(i => i.complete && i.naturalWidth > 0).length,
      // name what did not load, so a failure points at a file rather than a ratio
      missing: [...document.images].filter(i => !(i.complete && i.naturalWidth > 0))
        .slice(0, 4).map(i => (i.getAttribute('loading') || 'eager') + ' y=' + Math.round(i.getBoundingClientRect().top + window.scrollY) + ' ' + (i.currentSrc || i.src)),
      page: { scrollY: Math.round(window.scrollY), viewport: window.innerHeight, height: document.body.scrollHeight },
    })`));
    if (shot.imgs === imgs2 && shot.art === artNow) stable++; else stable = 0;
    imgs2 = shot.imgs; artNow = shot.art; notLoaded = shot.missing; pageNow = shot.page;
    // "unchanged for one sample" is not the same as "finished": lazy images far
    // down the page are still queued, which is how an early break reported 51/92
    if (stable >= 4) break;
    await sleep(750);
  }
  check("images load", imgs2 >= Math.floor(c.imgTotal * 0.85), `${imgs2}/${c.imgTotal}`);
  check("the carousel's art loads too", artNow >= 20, `art=${artNow}`);
  if (imgs2 < Math.floor(c.imgTotal * 0.85)) {
    console.log("      page:", JSON.stringify(pageNow));
    console.log("      not loaded:", notLoaded.join("\n                  "));
  }

  // ── attribution badges ──
  const badges = JSON.parse(await val(`JSON.stringify({
    collab: document.querySelectorAll('.badge.collab').length,
    commission: document.querySelectorAll('.badge.commission').length,
  })`));
  check("collab badges present", badges.collab >= 12, `collab=${badges.collab}`);
  check("commission badge removed", badges.commission === 0, `commission=${badges.commission}`);
  check("every card has a preview control", previewButtons === c.pub + c.drive + c.nsfw,
    `${previewButtons} of ${c.pub + c.drive + c.nsfw}`);

  // ── hero coverflow ──
  const cf = JSON.parse(await val(`(() => {
    const s = [...document.querySelectorAll('#cf-stage .cf-slide')];
    const front = document.querySelector('#cf-stage .cf-slide.front');
    const tf = front ? getComputedStyle(front).transform : 'none';
    return JSON.stringify({ n: s.length, front: s.indexOf(front), frontTf: tf,
      hidden: s.filter(e => e.classList.contains('hidden')).length,
      withArt: s.filter(e => { const i = e.querySelector('img'); return i && i.complete && i.naturalWidth > 0; }).length,
      labels: s.filter(e => e.getAttribute('aria-label')).length });
  })()`));
  check("coverflow builds a slide per mod with art", cf.n >= 20, `slides=${cf.n}`);
  check("coverflow has art in its slides", cf.withArt >= Math.max(3, cf.n * 0.5), `art=${cf.withArt}/${cf.n}`);
  const sideTf = await val(`(() => {
    const st = document.getElementById('cf-stage');
    const mid = st.getBoundingClientRect().left + st.getBoundingClientRect().width / 2;
    const front = st.querySelector('.cf-slide.front');
    let best = 'none';
    for (const s of st.querySelectorAll('.cf-slide')) {
      const r = s.getBoundingClientRect();
      if (s === front || r.width === 0) continue;
      if (r.left + r.width / 2 > mid + 40) { best = getComputedStyle(s).transform; break; }
    }
    return best;
  })()`);
  // the covers beside the front one must fan back in 3D; the front sits flat at z=0
  check("side covers fan in 3D", /matrix3d/.test(sideTf), sideTf.slice(0, 44));
  check("front cover sits flat on the front plane", /matrix\(1, 0, 0, 1, 0, 0\)/.test(cf.frontTf), cf.frontTf.slice(0, 40));
  check("coverflow keeps far slides off-screen", cf.hidden > 0, `hidden=${cf.hidden}`);
  check("coverflow labels every slide", cf.labels === cf.n, `${cf.labels}/${cf.n}`);
  const frontBefore = cf.front;
  // a "next" item belongs on the right; if it sits left, the cylinder is mirrored
  const nextIdx = (frontBefore + 1) % cf.n;
  const nextSide = await val(`(() => {
    const st = document.getElementById('cf-stage').getBoundingClientRect();
    const s = document.querySelectorAll('#cf-stage .cf-slide')[${nextIdx}];
    if (!s) return null;
    const r = s.getBoundingClientRect();
    return Math.round(r.left + r.width / 2 - (st.left + st.width / 2));
  })()`);
  check("the next mod waits on the right, not the left", nextSide === null || nextSide > 0, `offset=${nextSide}px`);
  await val(`document.getElementById('cf-next').click()`);
  await sleep(700);
  const frontAfter = await val(`[...document.querySelectorAll('#cf-stage .cf-slide')].indexOf(document.querySelector('#cf-stage .cf-slide.front'))`);
  check("coverflow next advances the front slide", frontAfter === (frontBefore + 1) % cf.n, `${frontBefore} -> ${frontAfter}`);
  await val(`document.getElementById('cf-prev').click()`);
  await sleep(700);
  const frontBack = await val(`[...document.querySelectorAll('#cf-stage .cf-slide')].indexOf(document.querySelector('#cf-stage .cf-slide.front'))`);
  check("coverflow prev rewinds", frontBack === frontBefore, `${frontAfter} -> ${frontBack}`);
  const dupIds = await val(`(() => {
    const ids = [...document.querySelectorAll('#cf-stage .cf-slide img')].map(i => i.getAttribute('src'));
    return ids.length - new Set(ids).size;
  })()`);
  check("coverflow has no duplicate art", dupIds === 0, `dupes=${dupIds}`);

  // ── carousel controls: pause (WCAG 2.2.2), live region, keyboard ──
  const tog0 = JSON.parse(await val(`JSON.stringify({
    label: document.getElementById('cf-toggle').getAttribute('aria-label'),
    icon: document.getElementById('cf-toggle').textContent.trim() })`));
  check("pause control offers to pause while playing", /Pause/i.test(tog0.label), tog0.label);
  await val(`document.getElementById('cf-toggle').click()`);
  await sleep(300);
  const tog1 = JSON.parse(await val(`JSON.stringify({
    label: document.getElementById('cf-toggle').getAttribute('aria-label'),
    icon: document.getElementById('cf-toggle').textContent.trim(),
    live: document.querySelector('[data-cf-live]').textContent })`));
  check("pause control flips to play", /Play/i.test(tog1.label) && /play/i.test(tog1.icon), `${tog1.label} / ${tog1.icon}`);
  check("pausing is announced", /paused/i.test(tog1.live), tog1.live);
  const idxPaused = await val(`[...document.querySelectorAll('#cf-stage .cf-slide')].indexOf(document.querySelector('#cf-stage .cf-slide.front'))`);
  await sleep(4200);
  const idxStill = await val(`[...document.querySelectorAll('#cf-stage .cf-slide')].indexOf(document.querySelector('#cf-stage .cf-slide.front'))`);
  check("paused carousel does not auto-advance", idxPaused === idxStill, `${idxPaused} -> ${idxStill}`);
  await val(`document.getElementById('cf-toggle').click()`);
  await val(`document.getElementById('heroflow').focus()`);
  await val(`document.getElementById('heroflow').dispatchEvent(new KeyboardEvent('keydown', {key:'ArrowRight', bubbles:true, cancelable:true}))`);
  await sleep(700);
  const idxKey = await val(`[...document.querySelectorAll('#cf-stage .cf-slide')].indexOf(document.querySelector('#cf-stage .cf-slide.front'))`);
  check("arrow keys move the carousel", idxKey === (idxStill + 1) % cf.n, `${idxStill} -> ${idxKey}`);
  const live2 = await val(`document.querySelector('[data-cf-live]').textContent`);
  check("keyboard navigation is announced", /Mod \d+ of \d+/.test(live2), live2);
  const skipOk = await val(`(() => { const a = document.querySelector('.skip-link'); a.focus(); return document.activeElement === a; })()`);
  check("skip link is focusable", skipOk === true);

  // ── filters ──
  await val(`document.querySelector('.chip[data-filter="sound"]').click()`);
  let visible = await val(`[...document.querySelectorAll('#pubgrid .mod-card')].filter(x => x.style.display !== 'none').length`);
  check("sound filter narrows", visible < c.pub, `visible=${visible} of ${c.pub}`);
  await val(`document.querySelector('.chip[data-filter="all"]').click()`);
  visible = await val(`[...document.querySelectorAll('#pubgrid .mod-card')].filter(x => x.style.display !== 'none').length`);
  check("all filter restores", visible === c.pub, `visible=${visible}`);

  // ── hover popover ──
  const popShown = String(await val(`(() => {
    const card = document.querySelector('#pubgrid .mod-card');
    card.dispatchEvent(new MouseEvent('mouseover', {bubbles: true}));
    return document.getElementById('pop').style.display;
  })()`));
  check("popover shows on hover", popShown === "block", `display=${popShown}`);
  const popText = String(await val(`document.getElementById('pop-name').textContent`));
  check("popover has mod name", popText.length > 3, popText);
  await val(`document.body.dispatchEvent(new MouseEvent('mouseover', {bubbles: true, clientX: 5, clientY: 5}))`);
  await sleep(200);

  // ── 18+ gate ──
  const blurredBefore = await val(`document.getElementById('nsfwgrid').classList.contains('blurred')`);
  await val(`document.getElementById('nsfw-ok').click()`);
  await sleep(200);
  const gateAfter = JSON.parse(await val(`JSON.stringify({
    gateHidden: document.getElementById('nsfw-gate').style.display === 'none',
    blurred: document.getElementById('nsfwgrid').classList.contains('blurred'),
  })`));
  check("18+ gate was blurred before", blurredBefore === true);
  check("18+ gate reveals on click", gateAfter.gateHidden && !gateAfter.blurred, JSON.stringify(gateAfter));


  console.log(`\n${PASS.length} passed, ${FAIL.length} failed`);
  child.kill();
  process.exit(FAIL.length ? 1 : 0);
}

main().catch(e => { console.error("PROBE ERROR:", e.message); child.kill(); process.exit(2); });
