/* Sports Bug control center, v2.

   No build step and no framework: one script, the same as v1, so it runs
   from the Pi over its own hotspot. State comes from one poll of /api/state
   every two seconds; every screen is a function of that snapshot.

   Two rules keep it usable while the poll keeps landing:
     - a section is only rebuilt when what it shows has changed (a key),
     - never while you're typing in it or dragging a slider.               */
'use strict';

let S = null;
let tab = 'now';
let picksPane = 'bets';
let dragging = false;
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const esc = v => String(v ?? '').replace(/[&<>"']/g, c =>
  ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const clone = o => JSON.parse(JSON.stringify(o));
const SPORT = {mlb: 'MLB', nfl: 'NFL', cfb: 'College football', nba: 'NBA'};
const SPORT_SHORT = {mlb: 'MLB', nfl: 'NFL', cfb: 'CFB', nba: 'NBA'};

/* ---- talking to the panel ------------------------------------------- */
async function call(method, url, body) {
  // The header marks a request as coming from this page: the panel refuses
  // changes without it, so other websites can't send it commands.
  const opts = {method, headers: {'X-SportsBug': '1'}};
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const r = await fetch(url, opts);
  let data = null;
  try { data = await r.json(); } catch (e) { /* PNGs and empty bodies */ }
  if (!r.ok) {
    const msg = data && typeof data.detail === 'string' ? data.detail : `That didn't work (${r.status})`;
    toast(msg.charAt(0).toUpperCase() + msg.slice(1));
    throw new Error(msg);
  }
  return data;
}
const GET = u => call('GET', u);
const POST = (u, b) => call('POST', u, b);
const PUT = (u, b) => call('PUT', u, b);
const DEL = u => call('DELETE', u);
async function act(p, done) {
  let r = null;
  try { r = await p; if (done) toast(done); } catch (e) { /* toasted */ }
  // Settings and mode changes answer with the whole new state -- use it,
  // rather than asking the Pi for the same thing a second time.
  if (r && r.games && r.wall) { stateSeq++; appliedSeq = stateSeq; S = r; render(); } else await refresh();
}
const save = (patch, done) => act(POST('/api/settings', patch), done);

let toastTimer = null;
function toast(msg) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.add('in');
  clearTimeout(toastTimer);
  // Long enough to read: a sentence about a failed join needs more than "Saved".
  toastTimer = setTimeout(() => t.classList.remove('in'), Math.max(2400, String(msg).length * 55));
}

/* ---- icons ------------------------------------------------------------ */
const I = (d, extra = '') => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" ${extra}>${d}</svg>`;
const ICON = {
  chev: I('<path d="m9 6 6 6-6 6"/>', 'class="chev"'),
  plus: I('<path d="M12 5v14M5 12h14"/>'),
  more: I('<circle cx="5" cy="12" r="1.3" fill="currentColor"/><circle cx="12" cy="12" r="1.3" fill="currentColor"/><circle cx="19" cy="12" r="1.3" fill="currentColor"/>'),
  play: I('<path d="M7 5v14l12-7z"/>'),
  skip: I('<path d="M5 5v14l10-7zM19 5v14"/>'),
  close: I('<path d="M6 6l12 12M18 6 6 18"/>'),
  trash: I('<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>'),
  sports: I('<circle cx="12" cy="12" r="9"/><path d="M3.6 9h16.8M3.6 15h16.8"/>'),
  wall: I('<rect x="3" y="3" width="8" height="8" rx="2"/><rect x="13" y="3" width="8" height="8" rx="2"/><rect x="3" y="13" width="18" height="8" rx="2"/>'),
  pin: I('<path d="M9 4h6l-1 6 4 3H6l4-3zM12 13v7"/>'),
  clock: I('<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>'),
  date: I('<rect x="4" y="5" width="16" height="15" rx="2.5"/><path d="M4 10h16M9 3v4M15 3v4"/><text x="12" y="18" font-size="6.5" text-anchor="middle" fill="currentColor" stroke="none" font-weight="700">3</text>'),
  calendar: I('<rect x="4" y="5" width="16" height="15" rx="2.5"/><path d="M4 10h16M8 13.5h.01M12 13.5h.01M16 13.5h.01M8 17h.01M12 17h.01"/>'),
  weather: I('<path d="M7 18a4 4 0 0 1-.6-7.95A5.5 5.5 0 0 1 17 9.5a3.75 3.75 0 0 1 .25 8.5z"/>'),
  countdown: I('<path d="M7 3h10M7 21h10M8 3c0 5 8 5 8 9s-8 4-8 9M16 3c0 5-8 5-8 9"/>'),
  message: I('<path d="M5 5h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-8l-5 4v-4H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z"/>'),
  team: I('<path d="M12 3 4 6v6c0 4.5 3.4 8 8 9 4.6-1 8-4.5 8-9V6z"/>'),
};

/* ---- the LED look ----------------------------------------------------- */
// The panel's own picture (a 128x64 PNG from the server) drawn as dots in a
// bezel. Done in a handful of whole-canvas operations rather than one per
// LED: the picture is scaled up, cut into dots by a repeating dot pattern,
// given a soft glow, and laid over a grid of unlit dots. The old way drew
// ten thousand circles per picture on every refresh, and that was the lag.
const PANEL_W = 128, PANEL_H = 64;
const scratch = document.createElement('canvas');
scratch.width = PANEL_W; scratch.height = PANEL_H;
const sctx = scratch.getContext('2d', {willReadFrequently: true});
const patterns = new Map();   // dot pitch -> {lit, unlit} canvases

function dotTiles(p) {
  if (patterns.has(p)) return patterns.get(p);
  const make = color => {
    const t = document.createElement('canvas');
    t.width = t.height = p;
    const c = t.getContext('2d');
    c.fillStyle = color;
    c.beginPath(); c.arc(p / 2, p / 2, p * 0.42, 0, 6.2832); c.fill();
    return t;
  };
  const tiles = {lit: make('#fff'), unlit: make('#17181C')};
  patterns.set(p, tiles);
  return tiles;
}

function drawLED(cv, data) {
  if (!cv || !data) return;
  cv._data = data;
  const dpr = window.devicePixelRatio || 1;
  const cssW = cv.getBoundingClientRect().width || 300;
  // A whole number of device pixels per LED, so the dot pattern lines up.
  const p = Math.max(1, Math.round(cssW * dpr / PANEL_W));
  const W = p * PANEL_W, H = p * PANEL_H;
  if (cv.width !== W) { cv.width = W; cv.height = H; }
  const c = cv.getContext('2d');
  sctx.putImageData(data, 0, 0);
  c.globalCompositeOperation = 'source-over';
  c.clearRect(0, 0, W, H);
  c.imageSmoothingEnabled = false;
  c.drawImage(scratch, 0, 0, W, H);
  if (p < 3) {                       // a thumbnail: dots would just read as grey
    c.globalCompositeOperation = 'destination-over';
    c.fillStyle = '#000'; c.fillRect(0, 0, W, H);
    c.globalCompositeOperation = 'source-over';
    return;
  }
  const tiles = dotTiles(p);
  c.globalCompositeOperation = 'destination-in';
  c.fillStyle = c.createPattern(tiles.lit, 'repeat');
  c.fillRect(0, 0, W, H);
  // Under the dots: a soft glow (the same picture, scaled smoothly), then
  // the unlit LEDs, then black.
  c.globalCompositeOperation = 'destination-over';
  c.globalAlpha = 0.32; c.imageSmoothingEnabled = true;
  c.drawImage(scratch, 0, 0, W, H);
  c.globalAlpha = 1;
  c.fillStyle = c.createPattern(tiles.unlit, 'repeat');
  c.fillRect(0, 0, W, H);
  c.fillStyle = '#000'; c.fillRect(0, 0, W, H);
  c.globalCompositeOperation = 'source-over';
}

function imageData(src) {
  return new Promise((res, rej) => {
    const img = new Image();
    img.onload = () => {
      sctx.clearRect(0, 0, PANEL_W, PANEL_H);
      sctx.drawImage(img, 0, 0);
      res(sctx.getImageData(0, 0, PANEL_W, PANEL_H));
    };
    img.onerror = rej;
    img.src = src;
  });
}

const thumbCache = new Map();   // url -> ImageData
async function paintThumb(cv) {
  const url = cv.dataset.src;
  if (!url) return;
  if (thumbCache.has(url)) { drawLED(cv, thumbCache.get(url)); return; }
  try {
    const data = await imageData(url);
    if (thumbCache.size > 60) thumbCache.clear();
    thumbCache.set(url, data);
    drawLED(cv, data);
  } catch (e) { /* the face was deleted mid-load */ }
}
let resizeTimer = null;
window.addEventListener('resize', () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => $$('canvas').forEach(cv => cv._data && drawLED(cv, cv._data)), 120);
});

/* ---- painting sections without fighting the user ---------------------- */
function busy(el) {
  const a = document.activeElement;
  return dragging || (a && el.contains(a) && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName)
                      && a.type !== 'checkbox' && a.type !== 'range');
}
function paint(el, key, build) {
  if (!el || el._key === key || busy(el)) return false;
  el._key = key;
  el.innerHTML = build();
  hydrate(el);
  return true;
}
function hydrate(el) {
  $$('canvas[data-src]', el).forEach(paintThumb);
  $$('input[type="range"]', el).forEach(fillRange);
}
function fillRange(r) {
  const pct = (r.value - r.min) / (r.max - r.min) * 100;
  r.style.setProperty('--fill-pct', pct + '%');
}

/* ---- small builders --------------------------------------------------- */
const sw = (checked, attrs) => `<label class="switch"><input type="checkbox" ${checked ? 'checked' : ''} ${attrs}><i></i></label>`;
function seg(options, current, attrs, wide) {
  return `<div class="seg${wide ? ' wide' : ''}" role="group">${options.map(([v, label]) =>
    `<button type="button" aria-pressed="${String(v) === String(current)}" data-val="${esc(v)}" ${attrs}>${esc(label)}</button>`).join('')}</div>`;
}
function range(value, min, max, step, attrs) {
  return `<input type="range" min="${min}" max="${max}" step="${step}" value="${value}" ${attrs}>`;
}
const row = (label, right, attrs = '') =>
  `<div class="row" ${attrs}><div class="label">${label}</div>${right}</div>`;
const navRow = (label, value, attrs) =>
  `<button class="row" type="button" ${attrs}><div class="label">${label}</div>${value != null ? `<span class="value">${value}</span>` : ''}${ICON.chev}</button>`;
const UNIT = {secs: 's', pct: '%', times: '×', delay: 's'};
// A slider for getting close, a number box for getting it exact. Both send
// the same setting; whichever you touch updates the other.
function slider(value, min, max, step, attrs, unit, label) {
  return `<div class="slide">${range(value, min, max, step, attrs)}
    <input class="num-in" type="number" inputmode="decimal" min="${min}" max="${max}" step="${step}"
      value="${value}" ${attrs} data-num="1" aria-label="${esc(label)}"><span class="unit">${unit}</span></div>`;
}
function sliderRow(label, value, fmt, min, max, step, attrs) {
  return `<div class="row stack"><div class="top"><span>${label}</span></div>
    ${slider(value, min, max, step, attrs, UNIT[fmt.name] || '', label)}</div>`;
}

/* ---- collapsible groups, remembered per phone -------------------------- */
const FOLD_KEY = 'sportsbug.v2.fold.';
function isFolded(id, dflt) {
  try { const v = localStorage.getItem(FOLD_KEY + id); return v === null ? !!dflt : v === '1'; }
  catch (e) { return !!dflt; }
}
function fold(id, title, sub, body, closedByDefault) {
  const closed = isFolded(id, closedByDefault);
  return `<button class="fold" type="button" data-act="fold" data-fold="${esc(id)}" aria-expanded="${!closed}">
      <span>${title}</span><span class="fold-sub">${sub}</span>${ICON.chev}</button>
    <div class="fold-body" ${closed ? 'hidden' : ''}>${body}</div>`;
}
const FMT = {
  secs: v => `${v}s`,
  pct: v => `${v}%`,
  times: v => `${v}×`,
  delay: v => +v <= 0 ? 'Off' : +v < 60 ? `${Math.round(v)}s`
    : `${Math.floor(v / 60)}m${Math.round(v % 60) ? ' ' + Math.round(v % 60) + 's' : ''}`,
};
Object.entries(FMT).forEach(([k, f]) => Object.defineProperty(f, 'name', {value: k}));

/* ---- tabs ------------------------------------------------------------- */
function setTab(name) {
  tab = name;
  $$('nav.tabs button').forEach(b => b.setAttribute('aria-selected', String(b.dataset.tab === name)));
  $$('main > section').forEach(s => { s.hidden = s.id !== 'tab-' + name; });
  try { localStorage.setItem('sportsbug.v2.tab', name); } catch (e) { /* private mode */ }
  window.scrollTo(0, 0);
  render();
  updateTopbar();
}
$$('nav.tabs button').forEach(b => b.addEventListener('click', () => setTab(b.dataset.tab)));

const TITLES = {now: 'Now', wall: 'Wall', sports: 'Sports', picks: 'Picks', settings: 'Settings'};
function updateTopbar() {
  const h = $(`#tab-${tab} h1`);
  $('#topbar-title').textContent = TITLES[tab];
  $('#topbar').classList.toggle('in', !!h && h.getBoundingClientRect().bottom < 4);
}
window.addEventListener('scroll', updateTopbar, {passive: true});

/* =====================================================================
   NOW
   ===================================================================== */
function nowShowing(s) {
  if (s.alert) {
    const a = s.alert;
    return {title: a.label || 'Alert', sub: [a.player || a.team, a.description || a.stat].filter(Boolean).join(' · ')};
  }
  if (s.lifestyle_mode) {
    const key = s.now_screen || '';
    const face = key.startsWith('wall:') && s.wall.faces.find(f => f.id === key.slice(5));
    if (face) return {title: face.name, sub: 'On the wall'};
    return {title: 'Switching to the wall', sub: ''};
  }
  const g = s.games.concat(s.recap_games || []).find(x => x.id === s.now_showing);
  if (g) {
    const pre = g.state === 'pre';
    const recap = (s.recap_games || []).includes(g);
    return {
      title: `${g.away.abbrev} ${pre ? '@' : g.away.score + ' – ' + g.home.score} ${g.home.abbrev}`,
      sub: (pre ? whenText(g.start_utc) : gameStatus(g)) + (recap ? ' · Last week' : '') +
           (s.pinned_id === g.id ? ' · Pinned' : ''),
    };
  }
  if ((s.now_screen || '').match(/^(props|parlay)/)) return {title: 'Your bets', sub: 'Bet tracker'};
  return {title: s.counts.total ? 'Rotating' : '', sub: s.last_error || ''};
}

// "3RD 7:41" live, "Final" or "Final/OT" after -- never a final's "0:00".
function gameStatus(g) {
  if (g.state === 'final') return (g.period || 'F').replace(/^F(INAL)?/i, 'Final');
  return [g.period, g.detail && g.detail.clock].filter(Boolean).join(' ');
}

function whenText(iso) {
  const d = new Date(iso);
  if (isNaN(d)) return '';
  const today = new Date().toDateString() === d.toDateString();
  return (today ? 'Today ' : d.toLocaleDateString([], {weekday: 'short'}) + ' ') +
    d.toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'});
}

function winnerOf(g) {
  if (g.state !== 'final' || g.away.score === g.home.score) return null;
  return g.away.score > g.home.score ? 'away' : 'home';
}

function boardHTML(s) {
  const g = s.games.concat(s.recap_games || []).find(x => x.id === s.now_showing);
  if (!g) {
    return `<div class="board empty">${s.counts.total ? 'Showing your bets' : 'Nothing on right now'}</div>`;
  }
  const pre = g.state === 'pre';
  const won = winnerOf(g);
  const line = (t, side) => `<div class="line ${won && won !== side ? 'lost' : ''}"><span class="bar" style="background:${esc(t.color)}"></span>
      <span class="ab">${esc(t.abbrev)}</span><span class="sc">${pre ? '' : esc(t.score)}</span></div>`;
  const status = pre ? whenText(g.start_utc) : g.state === 'final' ? `${gameStatus(g)} · ${dayText(g.start_utc)}` : gameStatus(g);
  return `<div class="board">${line(g.away, 'away')}${line(g.home, 'home')}<div class="st">${esc(status)}</div></div>`;
}

function dayText(iso) {
  const d = new Date(iso);
  if (isNaN(d)) return '';
  return new Date().toDateString() === d.toDateString() ? 'Today'
    : d.toLocaleDateString([], {weekday: 'short', month: 'short', day: 'numeric'});
}

// The live picture asks "has it changed?" first. A clock changes once a
// minute, so most polls come back 304 and nothing is downloaded or redrawn.
let nowTag = '', nowData = null, nowBusy = false;
async function refreshNowPanel() {
  const cv = $('#now-cv');
  if (!cv || nowBusy) return;
  if (!cv._data && nowData) drawLED(cv, nowData);
  nowBusy = true;
  try {
    const r = await fetch('/api/wall/now.png', {cache: 'no-store',
      headers: nowTag && cv._data ? {'If-None-Match': nowTag} : {}});
    if (r.status === 200) {
      nowTag = r.headers.get('ETag') || '';
      const url = URL.createObjectURL(await r.blob());
      nowData = await imageData(url);
      URL.revokeObjectURL(url);
      drawLED($('#now-cv'), nowData);
    } else if (r.status === 204 && !cv._data) {
      drawLED(cv, new ImageData(PANEL_W, PANEL_H));
    }
  } catch (e) { /* offline -- keep the last picture */ }
  nowBusy = false;
}

function renderNow(s) {
  const el = $('#tab-now');
  const wall = !!s.lifestyle_mode;
  const shown = nowShowing(s);
  const gameKey = g => [g.id, g.state, g.away.score, g.home.score, g.period, g.detail && g.detail.clock,
    g.id === s.now_showing, g.id === s.pinned_id];
  const key = JSON.stringify([wall, wall ? Math.floor(Date.now() / 60000) : boardHTML(s), shown, s.pinned_id,
    s.alert && s.alert.label, s.demo, s.brightness, wall ? s.wall.faces.map(f => [f.id, f.name, f.active, hashFace(f)]) : '',
    wall ? s.now_screen : s.games.map(gameKey), (s.recap_games || []).map(gameKey), s.active_sports]);
  paint(el, key, () => `
    <div class="head"><h1>Now</h1></div>
    <div class="split">
      <div class="sticky">
        <div class="mode" role="group" aria-label="What the panel shows" data-on="${wall ? 'wall' : 'sports'}">
          <button type="button" aria-pressed="${!wall}" data-act="mode" data-val="sports">${ICON.sports}Sports</button>
          <button type="button" aria-pressed="${wall}" data-act="mode" data-val="wall">${ICON.wall}Wall</button>
        </div>
        <div class="bezel">${wall ? '<canvas id="now-cv" width="256" height="128" aria-label="What the panel is showing"></canvas>' : boardHTML(s)}
          ${!wall && s.games.some(g => g.state === 'live') ? '<span class="tag"><span class="dot-live"></span>Live</span>' : ''}</div>
        <div class="now-meta">
          <div class="what">${esc(shown.title)}<small>${esc(shown.sub)}</small></div>
          <div class="btns">
            ${s.pinned_id && !wall ? `<button class="btn small" data-act="unpin">${ICON.pin}Unpin</button>` : ''}
            <button class="btn small quiet" data-act="next">${ICON.skip}Skip</button>
          </div>
        </div>
        ${s.alert ? `<div class="alertbar">${esc(s.alert.label || 'Alert')} on the panel
           <span style="flex:1"></span><button class="btn small" data-act="dismiss">Dismiss</button></div>` : ''}
        ${s.demo && s.demo.running ? `<div class="alertbar">Demo playing · ${esc(s.demo.step)}
           <span style="flex:1"></span><button class="btn small" data-act="demo">Stop</button></div>` : ''}
      </div>
      <div>
        <h2>Brightness</h2>
        <div class="group">${sliderRow('Panel brightness', s.brightness, FMT.pct, 5, 100, 5, 'data-set="brightness"')}</div>
        ${wall ? nowFaces(s) : nowGames(s)}
      </div>
    </div>`);
  if (wall) refreshNowPanel();
}

function nowFaces(s) {
  const faces = s.wall.faces;
  const minute = Math.floor(Date.now() / 60000);
  if (faces.length < 2) return '';
  return `<h2>Show now</h2><div class="strip">${faces.map(f => `
    <button class="tile" data-act="show-face" data-id="${esc(f.id)}" aria-current="${s.now_screen === 'wall:' + f.id}">
      <div class="bezel small"><canvas data-src="/api/wall/faces/${encodeURIComponent(f.id)}/preview.png?m=${minute}&v=${hashFace(f)}"></canvas></div>
      <div class="nm">${esc(f.name)}</div>
    </button>`).join('')}</div>`;
}

// Games come grouped by sport, each group folding away. A sport's earlier
// results (last week, or yesterday for baseball and basketball) sit just
// above it, in the order the panel shows them. College's start folded -- a
// full Saturday is fifty-odd rows.
function nowGames(s) {
  const by = {}, earlier = {};
  s.games.forEach(g => (by[g.sport] = by[g.sport] || []).push(g));
  (s.recap_games || []).forEach(g => (earlier[g.sport] = earlier[g.sport] || []).push(g));
  let html = '';
  for (const sp of s.active_sports) {
    const before = earlier[sp] || [];
    if (before.length) {
      const when = sp === 'mlb' || sp === 'nba' ? 'yesterday' : 'last week';
      html += `<div class="group games">${fold('games-recap-' + sp, `${SPORT[sp]} · ${when}`, String(before.length),
        before.map(g => gameRow(s, g)).join(''), sp === 'cfb')}</div>`;
    }
    const games = by[sp] || [];
    if (!games.length) continue;
    const live = games.filter(g => g.state === 'live').length;
    const sub = `${live ? live + ' live · ' : ''}${games.length}`;
    html += `<div class="group games">${fold('games-' + sp, SPORT[sp], sub, games.map(g => gameRow(s, g)).join(''))}</div>`;
  }
  if (!html) {
    return `<h2>Games</h2><div class="group"><div class="empty">${esc(s.last_error ||
      'Games show up here once they’re on the schedule. Turn on more sports in Sports.')}</div></div>`;
  }
  return `<h2>Games</h2>${html}<p class="foot">Tap a game to keep it on the panel.</p>`;
}

function gameRow(s, g) {
  const favs = (s.all_favorites || {})[g.sport] || [];
  const pre = g.state === 'pre';
  const won = winnerOf(g);
  const side = pre ? whenText(g.start_utc)
    : g.state === 'final' ? `${esc(gameStatus(g))}<div>${esc(dayText(g.start_utc))}</div>`
    : `<span class="live">${esc(gameStatus(g))}</span>`;
  const t = (team, which) => {
    const lost = won && won !== which ? 'lost' : '';
    return `<div class="t"><i style="background:${esc(team.color)}"></i>
      <b class="${favs.includes(team.abbrev) ? 'fav' : ''} ${lost}">${esc(team.abbrev)}</b>
      <span class="muted" style="font-size:13px">${pre ? esc(team.record || '') : ''}</span>
      <span class="s ${lost}">${pre ? '' : esc(team.score)}</span></div>`;
  };
  const badge = g.id === s.pinned_id ? '<span class="pill on">Pinned</span>'
    : g.id === s.now_showing ? '<span class="pill">On now</span>' : '';
  return `<div class="row" data-act="pin" data-id="${esc(g.id)}" role="button" tabindex="0">
      <div class="game-teams">${t(g.away, 'away')}${t(g.home, 'home')}</div>
      <div class="game-side">${side}<div>${badge}</div></div>
    </div>`;
}

/* =====================================================================
   WALL
   ===================================================================== */
function hashFace(f) {
  const str = JSON.stringify(f);
  let h = 0;
  for (let i = 0; i < str.length; i++) h = (h * 31 + str.charCodeAt(i)) | 0;
  return (h >>> 0).toString(36);
}

function renderWall(s) {
  const el = $('#tab-wall');
  const minute = Math.floor(Date.now() / 60000);
  const w = s.wall, st = w.settings;
  const design = w.designs.find(d => d.key === st.design) || w.designs[0];
  const look = encodeURIComponent([st.color, st.hour24, st.seconds, st.dial_time].join(','));
  const mine = w.faces.filter(f => w.custom.includes(f.id));
  const extrasOn = w.extras.some(x => st.show[x.key]) || mine.some(f => f.active);
  const key = JSON.stringify([minute, st, w.faces, w.rotate_seconds, s.lifestyle_alerts, s.lifestyle_mode,
    s.weather_location, s.weather_resolved_name, s.weather_units, s.weather && s.weather.temp,
    s.weather_failed, s.countdowns.map(c => [c.id, c.label, c.stale, Math.floor((c.remaining_seconds || 0) / 3600)])]);
  const usesWeather = st.show.weather || st.design === 'weather';
  const [teamSport, teamAbbrev] = (st.team || ':').split(':');
  const extraRow = x => {
    const on = st.show[x.key];
    let more = '';
    if (on && x.key === 'message') {
      more = `<div class="row stack"><textarea class="field" maxlength="200" data-ch="wall-msg"
        placeholder="What should it say?">${esc(st.message)}</textarea></div>`;
    }
    if (on && x.key === 'team') {
      more = navRow('Team', teamAbbrev ? `${SPORT_SHORT[teamSport] || ''} ${esc(teamAbbrev)}` : 'Choose', 'data-act="wall-team"');
    }
    if (on && x.key === 'countdowns') {
      more = s.countdowns.map(c => row(`${esc(c.label || 'Countdown')}<small>${esc(c.stale ? 'Passed' : untilText(c))}</small>`,
          `<button class="iconbtn" data-act="cd-del" data-id="${esc(c.id)}" aria-label="Delete countdown">${ICON.trash}</button>`)).join('') +
        `<button class="row" data-act="cd-new"><div class="label" style="color:var(--tint);font-weight:600">Add countdown</div>${ICON.plus}</button>`;
    }
    return row(`<span class="xlabel">${ICON[x.key === 'countdowns' ? 'countdown' : x.key] || ''}${esc(x.label)}</span>`,
      sw(on, `data-ch="wall-show" data-key="${x.key}"`)) + more;
  };
  paint(el, key, () => `
    <div class="head"><h1>Wall</h1></div>
    ${!s.lifestyle_mode ? `<div class="alertbar">The panel is showing sports.
       <span style="flex:1"></span><button class="btn small" data-act="mode" data-val="wall">Show the wall</button></div><div style="height:12px"></div>` : ''}

    <div class="wall-hero">
      <div class="bezel"><canvas data-src="/api/wall/faces/clock/preview.png?m=${minute}&v=${hashFace(st)}" aria-label="${esc(design.label)} clock"></canvas></div>
    </div>

    <h2>Clock</h2>
    <div class="designs">${w.designs.map(d => `
      <button class="design" data-act="wall-design" data-key="${d.key}" aria-pressed="${d.key === st.design}">
        <div class="bezel small"><canvas data-src="/api/wall/designs/${d.key}.png?m=${minute}&l=${look}"></canvas></div>
        <span>${esc(d.label)}</span></button>`).join('')}</div>

    <div class="group" style="margin-top:14px">
      <div class="row stack"><div class="top"><span>Color</span></div>
        <div class="swatches">${w.palette.map(c => `<button class="swatch" style="background:${c.hex}" data-act="wall-color" data-val="${c.hex}"
          aria-pressed="${c.hex === st.color}" title="${c.name}" aria-label="${c.name}"></button>`).join('')}</div></div>
      ${row('24-hour time', sw(st.hour24, 'data-ch="wall-set" data-key="hour24"'))}
      ${design.seconds ? row('Seconds', sw(st.seconds, 'data-ch="wall-set" data-key="seconds"')) : ''}
      ${st.design === 'analog' ? row('Digital time<small>The time in numbers beside the dial</small>', sw(st.dial_time, 'data-ch="wall-set" data-key="dial_time"')) : ''}
    </div>

    <h2>Take turns with the clock</h2>
    <div class="group">${w.extras.map(extraRow).join('')}</div>
    <div class="head-row"><h2>My faces</h2>
      <button class="btn small" data-act="new-face">${ICON.plus}New face</button></div>
    ${mine.length ? `<div class="faces">${mine.map(f => `
      <div class="face ${f.active ? '' : 'off'}">
        <button class="open" data-act="edit-face" data-id="${esc(f.id)}" aria-label="Edit ${esc(f.name)}">
          <div class="bezel small"><canvas data-src="/api/wall/faces/${encodeURIComponent(f.id)}/preview.png?m=${minute}&v=${hashFace(f)}"></canvas></div>
        </button>
        <div class="bar">
          <span class="nm">${esc(f.name)}</span>
          <button class="iconbtn" data-act="show-face" data-id="${esc(f.id)}" aria-label="Show now">${ICON.play}</button>
          <button class="iconbtn" data-act="face-menu" data-id="${esc(f.id)}" aria-label="More">${ICON.more}</button>
          ${sw(f.active, `data-ch="face-active" data-id="${esc(f.id)}" aria-label="In rotation"`)}
        </div>
      </div>`).join('')}</div>
    `
    : `<div class="group"><div class="empty"><b>Build your own</b>Lay out a clock, weather, a calendar, a countdown, a message or a team score however you like.</div></div>`}

    ${extrasOn ? `<div class="group" style="margin-top:12px">
      ${sliderRow('Time on each screen', w.rotate_seconds, FMT.secs, 5, 120, 5, 'data-set="wall_rotate_seconds"')}</div>` : ''}
    <p class="foot">${extrasOn ? 'The clock, the screens and the faces you switched on take turns on the wall.' : 'Only the clock is on the wall. Turn on a screen or one of your faces to have it take turns with the clock.'}</p>


    <h2>Game alerts</h2>
    <div class="group">
      ${row('Favorite team scores break in<small>A score takes over for a few seconds</small>',
            sw(s.lifestyle_alerts, 'data-ch="set" data-key="lifestyle_alerts"'))}
    </div>

    ${usesWeather ? `<h2>Weather</h2>
    <div class="group">
      <div class="row"><div class="inline" style="flex:1">
        <input class="field" id="wx-loc" placeholder="City, e.g. Cleveland, OH" value="${esc(s.weather_location)}" autocomplete="off">
        <button class="btn" data-act="wx-save">Save</button></div></div>
      ${row('Units', seg([['f', '°F'], ['c', '°C']], s.weather_units, 'data-act="set" data-key="weather_units"'))}
    </div>
    <p class="foot">${esc(weatherNote(s))}</p>` : ''}`);
}

const wallSave = (patch, done) => act(PUT('/api/wall', patch), done);

function weatherNote(s) {
  if (!s.weather_location) return 'Weather widgets need a place.';
  if (!s.weather) return s.weather_failed ? "Couldn't reach the weather service. Retrying." : 'Getting the forecast…';
  return `${s.weather_resolved_name || s.weather_location}: ${s.weather.temp}°, ` +
    String(s.weather.condition || '').toLowerCase().replace(/^./, c => c.toUpperCase());
}

function untilText(c) {
  const sec = c.remaining_seconds;
  if (sec == null) return '';
  if (sec <= 0) return 'Today';
  const d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600);
  const when = new Date(c.target_iso).toLocaleString([], {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'});
  return `${d ? d + 'd ' : ''}${h}h to go · ${when}`;
}

/* ---- sheets ---------------------------------------------------------- */
function sheet({title, body, left, right, full, onClose}) {
  const scrim = document.createElement('div');
  scrim.className = 'scrim';
  const el = document.createElement('div');
  el.className = 'sheet' + (full ? ' full' : '');
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-modal', 'true');
  el.innerHTML = `<div class="grabber"></div><div class="sheet-head">
      <div class="side">${left || '<button class="btn quiet small" data-x="close">Close</button>'}</div>
      <h3>${esc(title)}</h3><div class="side r">${right || ''}</div></div>
    <div class="sheet-body"></div>`;
  document.body.append(scrim, el);
  const bodyEl = $('.sheet-body', el);
  const close = () => {
    el.classList.remove('in'); scrim.classList.remove('in');
    setTimeout(() => { el.remove(); scrim.remove(); }, 260);
    document.removeEventListener('keydown', onKey);
    if (onClose) onClose();
  };
  const onKey = e => { if (e.key === 'Escape') close(); };
  document.addEventListener('keydown', onKey);
  scrim.addEventListener('click', close);
  el.addEventListener('click', e => {
    if (e.target.closest('[data-x="close"]')) close();
    const f = e.target.closest('[data-act="fold"]');
    if (f) ACTIONS.fold(f);
  });
  if (typeof body === 'function') body(bodyEl, close); else bodyEl.innerHTML = body || '';
  requestAnimationFrame(() => { el.classList.add('in'); scrim.classList.add('in'); });
  return {el, body: bodyEl, close};
}

function actionSheet(title, actions) {
  const sh = sheet({title, body: `<div class="group">${actions.map((a, i) =>
    `<button class="row" data-i="${i}"><div class="label ${a.danger ? 'danger' : ''}">${esc(a.label)}</div></button>`).join('')}</div>`});
  sh.body.addEventListener('click', e => {
    const b = e.target.closest('[data-i]');
    if (!b) return;
    sh.close();
    actions[+b.dataset.i].run();
  });
}

/* ---- new face --------------------------------------------------------- */
function miniTemplate(t) {
  return `<span class="mini">${t.slots.map(sl =>
    `<i style="grid-column:${sl.x + 1}/span ${sl.w};grid-row:${sl.y + 1}/span ${sl.h}"></i>`).join('')}</span>`;
}
function newFace() {
  const sh = sheet({title: 'New face', body: `
    <p class="foot" style="margin:0 4px 12px">Pick a layout to start from. You can change everything after.</p>
    <div class="templates">${S.wall.templates.map(t =>
      `<button class="tpl" data-t="${t.key}">${miniTemplate(t)}${esc(t.label)}</button>`).join('')}</div>`});
  sh.body.addEventListener('click', async e => {
    const b = e.target.closest('[data-t]');
    if (!b) return;
    try {
      const r = await POST('/api/wall/faces', {template: b.dataset.t});
      sh.close();
      await refresh();
      editFace(r.face, true);
    } catch (err) { /* toasted */ }
  });
}

/* =====================================================================
   FACE EDITOR
   ===================================================================== */
const ED = {face: null, sel: 0, pane: 'widget', onPanel: true, timer: null, keepAlive: null, dirty: false,
            cancelled: false};
const SPEC = kind => S.wall.widgets.find(w => w.key === kind);
const COLS = 8, ROWS = 4;

function editFace(face, isNew) {
  ED.face = clone(face);
  ED.sel = 0;
  ED.pane = 'widget';
  ED.dirty = false;
  ED.isNew = !!isNew;
  ED.cancelled = false;
  // Done keeps the changes, Cancel throws them away -- and closing the sheet
  // any other way counts as Done, so nothing you built is ever lost by a
  // stray tap outside it.
  const sh = sheet({
    title: isNew ? 'New face' : 'Edit face', full: true,
    left: '<button class="btn quiet small" data-ed="cancel">Cancel</button>',
    right: '<button class="btn primary small" data-ed="done">Done</button>',
    body: body => {
      body.innerHTML = `<div class="editor">
        <div class="stage">
          <div class="bezel" id="ed-bezel"><canvas id="ed-cv" width="512" height="256"></canvas>
            <div class="overlay" id="ed-ov"></div></div>
          <div class="stage-actions">
            <div class="btns" id="ed-tools"></div>
            <label class="onpanel">On the panel ${sw(ED.onPanel, 'id="ed-onpanel"')}</label>
          </div>
        </div>
        <div id="ed-controls"></div></div>`;
    },
    onClose: async () => {
      clearTimeout(ED.timer); clearInterval(ED.keepAlive);
      POST('/api/wall/preview/stop').catch(() => {});
      const face = ED.face;
      ED.face = null;
      try {
        if (ED.cancelled) {
          if (ED.isNew) await DEL('/api/wall/faces/' + face.id);
        } else if (ED.dirty) {
          await PUT('/api/wall/faces/' + face.id, face);
          toast('Saved');
        }
      } catch (e) { /* toasted */ }
      refresh();
    },
  });
  ED.sheet = sh;
  wireEditor(sh.el);
  edRender();
  edPreview();
  ED.keepAlive = setInterval(edPreview, 8000);
}

function edRender() {
  if (!ED.face) return;
  edOverlay();
  edTools();
  edControls();
}

function edOverlay() {
  const ov = $('#ed-ov');
  const custom = !ED.face.template;
  ov.classList.toggle('edit', custom);
  ov.innerHTML = ED.face.widgets.map((w, i) =>
    `<div class="w ${i === ED.sel ? 'sel' : ''}" data-w="${i}" title="${esc(SPEC(w.kind).label)}"
       style="grid-column:${w.x + 1}/span ${w.w};grid-row:${w.y + 1}/span ${w.h}">
       <span class="handle" data-h="${i}"></span></div>`).join('');
}

function edTools() {
  const custom = !ED.face.template;
  $('#ed-tools').innerHTML = `
    <button class="btn small" data-ed="add">${ICON.plus}Add widget</button>
    ${ED.face.widgets.length > 1 ? `<button class="btn small danger" data-ed="remove" aria-label="Remove widget">${ICON.trash}</button>` : ''}`;
}

function edControls() {
  const box = $('#ed-controls');
  const f = ED.face;
  const tabs = seg([['widget', 'Widget'], ['layout', 'Layout'], ['colour', 'Colors']], ED.pane, 'data-ed="pane"', true);
  let pane = '';
  if (ED.pane === 'widget') pane = edWidgetPane();
  if (ED.pane === 'layout') pane = edLayoutPane();
  if (ED.pane === 'colour') pane = edColourPane();
  box.innerHTML = `
    <div class="group" style="margin-bottom:14px"><div class="row">
      <input class="field" id="ed-name" value="${esc(f.name)}" maxlength="28" aria-label="Face name" placeholder="Name"></div></div>
    <div class="tabs-mini">${tabs}</div>${pane}
    ${ED.isNew ? '' : `<div style="margin-top:22px"><button class="btn danger" data-ed="delete">${ICON.trash}Delete face</button></div>`}`;
  hydrate(box);
}

function visible(opt, opts) {
  if (!opt.when) return true;
  return Object.entries(opt.when).every(([k, v]) => Array.isArray(v) ? v.includes(opts[k]) : opts[k] === v);
}

function fits(kind, w) {
  const spec = SPEC(kind);
  return w.w >= spec.min[0] && w.h >= spec.min[1];
}

function edWidgetPane() {
  const w = ED.face.widgets[ED.sel];
  if (!w) return '<div class="group"><div class="empty">Tap a widget on the preview.</div></div>';
  const kinds = S.wall.widgets.map(k => {
    const ok = fits(k.key, w);
    return `<button class="kind" data-ed="kind" data-kind="${k.key}" aria-pressed="${k.key === w.kind}" ${ok ? '' : 'disabled title="Needs a bigger space"'}>
      ${ICON[k.key] || ''}${esc(k.label)}</button>`;
  }).join('');
  const spec = SPEC(w.kind);
  const opts = w.opts;
  const rows = spec.options.filter(o => visible(o, opts)).map(o => optionRow(o, opts[o.key])).join('');
  return `<div class="kinds">${kinds}</div><h2>${esc(spec.label)}</h2><div class="group opt-group">${rows}</div>`;
}

function optionRow(o, value) {
  const a = `data-opt="${o.key}"`;
  if (o.type === 'bool') return row(esc(o.label), sw(value, a + ' data-ch="opt"'));
  if (o.type === 'choice') {
    const choices = o.choices.map(c => [c.key, c.label]);
    return `<div class="row stack"><div class="top"><span>${esc(o.label)}</span></div>
      ${seg(choices, value, a + ' data-ed="opt"', choices.length <= 4)}</div>`;
  }
  if (o.type === 'color') {
    return `<div class="row stack"><div class="top"><span>${esc(o.label)}</span></div>
      ${swatches(value, a + ' data-ed="opt"', 'Face color')}</div>`;
  }
  if (o.type === 'text') {
    return `<div class="row stack"><textarea class="field" maxlength="200" ${a} data-ch="opt-text"
      placeholder="What should it say?">${esc(value)}</textarea></div>`;
  }
  if (o.type === 'countdown') {
    const opts = S.countdowns.map(c => `<option value="${esc(c.id)}" ${c.id === value ? 'selected' : ''}>${esc(c.label || 'Countdown')}</option>`).join('');
    return `<div class="row stack"><div class="top"><span>${esc(o.label)}</span>
        <button class="btn small quiet" data-ed="cd-new">${ICON.plus}New</button></div>
      ${S.countdowns.length ? `<select class="field" ${a} data-ch="opt-select"><option value="">Choose…</option>${opts}</select>`
        : '<span class="muted">No countdowns yet.</span>'}</div>`;
  }
  if (o.type === 'team') {
    const [sport, abbrev] = (value || ':').split(':');
    return navRow(esc(o.label), abbrev ? `${SPORT_SHORT[sport] || ''} ${esc(abbrev)}` : 'Choose', `data-ed="team"`);
  }
  return '';
}

function swatches(value, attrs, autoLabel) {
  const pal = S.wall.palette;
  const known = !value || pal.some(p => p.hex === value);
  return `<div class="swatches">
    ${autoLabel ? `<button class="swatch auto" data-val="" aria-pressed="${!value}" title="${esc(autoLabel)}" aria-label="${esc(autoLabel)}" ${attrs}></button>` : ''}
    ${pal.map(p => `<button class="swatch" style="background:${p.hex}" data-val="${p.hex}" aria-pressed="${p.hex === value}" title="${p.name}" aria-label="${p.name}" ${attrs}></button>`).join('')}
    <span class="swatch custom" aria-pressed="${!known}" title="Any color" aria-label="Any color"><input type="color" value="${value || '#FFFFFF'}" ${attrs.replace('data-ed=', 'data-color=')}></span>
  </div>`;
}

function edLayoutPane() {
  const f = ED.face;
  const tpls = S.wall.templates.map(t => `<button class="tpl" data-ed="tpl" data-t="${t.key}" aria-pressed="${f.template === t.key}">${miniTemplate(t)}${esc(t.label)}</button>`).join('');
  const custom = `<button class="tpl" data-ed="custom" aria-pressed="${!f.template}">
     <span class="mini" style="background-image:linear-gradient(#3A3F47 1px,transparent 1px),linear-gradient(90deg,#3A3F47 1px,transparent 1px);background-size:12.5% 25%"></span>Free layout</button>`;
  const secs = [['', 'Default'], ['10', '10s'], ['20', '20s'], ['30', '30s'], ['60', '1 min']];
  return `<div class="templates">${tpls}${custom}</div>
    <p class="foot">${f.template ? 'Templates keep everything lined up. Pick Free layout to move and resize widgets.'
      : 'Drag a widget to move it. Drag its corner to resize.'}</p>
    <h2>Time on screen</h2>
    <div class="group"><div class="row">${seg(secs, f.seconds || '', 'data-ed="secs"', true)}</div></div>`;
}

function edColourPane() {
  const f = ED.face;
  return `<h2>Main color</h2><div class="group"><div class="row">${swatches(f.color, 'data-ed="fcolor" data-k="color"')}</div></div>
    <h2>Second color</h2><div class="group"><div class="row">${swatches(f.accent, 'data-ed="fcolor" data-k="accent"', 'Automatic')}</div></div>
    <p class="foot">Used for labels, AM/PM and dates. Automatic picks a quieter version of the main color.</p>
    <h2>Highlight</h2><div class="group"><div class="row">${swatches(f.highlight, 'data-ed="fcolor" data-k="highlight"')}</div></div>
    <p class="foot">The seconds hand and live game status.</p>`;
}

/* preview: debounce while editing; re-send every few seconds so the panel
   keeps showing it (the server lets a preview lapse after 20s). */
function edChanged() {
  ED.dirty = true;
  clearTimeout(ED.timer);
  ED.timer = setTimeout(edPreview, 140);
}
async function edPreview() {
  if (!ED.face) return;
  try {
    const r = await fetch('/api/wall/preview', {
      method: 'POST', headers: {'Content-Type': 'application/json', 'X-SportsBug': '1'},
      body: JSON.stringify({face: ED.face, panel: ED.onPanel}),
    });
    if (!r.ok) return;
    const url = URL.createObjectURL(await r.blob());
    drawLED($('#ed-cv'), await imageData(url));
    URL.revokeObjectURL(url);
  } catch (e) { /* offline */ }
}

function applyTemplate(face, key) {
  const t = S.wall.templates.find(x => x.key === key);
  const old = face.widgets;
  face.widgets = t.slots.map((sl, i) => {
    const src = old[i];
    let kind = src ? src.kind : sl.kind;
    let opts = src ? clone(src.opts) : {};
    const box = {w: sl.w, h: sl.h};
    if (!fits(kind, box)) { kind = sl.kind; opts = {}; }
    return {id: src ? src.id : undefined, kind, x: sl.x, y: sl.y, w: sl.w, h: sl.h, opts: {...defaultsFor(kind), ...opts}};
  });
  face.template = key;
  ED.sel = Math.min(ED.sel, face.widgets.length - 1);
}

function defaultsFor(kind) {
  return Object.fromEntries(SPEC(kind).options.map(o => [o.key, o.default]));
}

const overlaps = (a, b) => !(a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y);
function free(cand, skip) {
  return cand.x >= 0 && cand.y >= 0 && cand.x + cand.w <= COLS && cand.y + cand.h <= ROWS &&
    ED.face.widgets.every((w, i) => i === skip || !overlaps(cand, w));
}

function addWidget(kind) {
  const spec = SPEC(kind);
  const sizes = [];
  for (let w = spec.size[0]; w >= spec.min[0]; w--) for (let h = spec.size[1]; h >= spec.min[1]; h--) sizes.push([w, h]);
  sizes.sort((a, b) => b[0] * b[1] - a[0] * a[1]);
  for (const [w, h] of sizes) for (let y = 0; y + h <= ROWS; y++) for (let x = 0; x + w <= COLS; x++) {
    if (free({x, y, w, h}, -1)) {
      ED.face.template = null;
      ED.face.widgets.push({kind, x, y, w, h, opts: defaultsFor(kind)});
      ED.sel = ED.face.widgets.length - 1;
      ED.pane = 'widget';
      edRender(); edChanged();
      return true;
    }
  }
  toast('No room left. Make a widget smaller first.');
  return false;
}

function wireEditor(root) {
  const ov = $('#ed-ov', root);

  root.addEventListener('click', async e => {
    const t = e.target.closest('[data-ed]');
    if (!t || t.disabled) return;
    const f = ED.face;
    const w = f.widgets[ED.sel];
    switch (t.dataset.ed) {
      case 'pane': ED.pane = t.dataset.val; edControls(); break;
      case 'kind':
        if (w && w.kind !== t.dataset.kind) {
          w.kind = t.dataset.kind; w.opts = defaultsFor(w.kind);
          edRender(); edChanged();
        }
        break;
      case 'opt': {
        const key = t.dataset.opt;
        let val = t.dataset.val;
        const spec = SPEC(w.kind).options.find(o => o.key === key);
        if (spec.type === 'color') val = val || null;
        w.opts[key] = val;
        edControls(); edChanged();
        break;
      }
      case 'tpl': applyTemplate(f, t.dataset.t); edRender(); edChanged(); break;
      case 'custom': f.template = null; edRender(); edChanged(); break;
      case 'secs': f.seconds = t.dataset.val ? +t.dataset.val : null; edControls(); edChanged(); break;
      case 'fcolor': f[t.dataset.k] = t.dataset.val || null; edControls(); edChanged(); break;
      case 'add': pickKind(); break;
      case 'remove':
        if (f.widgets.length > 1) {
          f.widgets.splice(ED.sel, 1); f.template = null; ED.sel = 0;
          edRender(); edChanged();
        }
        break;
      case 'team': pickTeam(w.opts.team, team => { w.opts.team = team; edControls(); edChanged(); }); break;
      case 'cd-new': newCountdown(id => { w.opts.countdown_id = id; edControls(); edChanged(); }); break;
      case 'done': ED.sheet.close(); break;
      case 'cancel': ED.cancelled = true; ED.sheet.close(); break;
      case 'delete':
        if (t.dataset.sure) {
          ED.cancelled = true; ED.isNew = false;
          await act(DEL('/api/wall/faces/' + f.id), 'Face deleted');
          ED.sheet.close();
        } else {
          t.dataset.sure = '1'; t.textContent = 'Tap again to delete';
          setTimeout(() => { if (t.isConnected) { delete t.dataset.sure; t.innerHTML = ICON.trash + 'Delete face'; } }, 3500);
        }
        break;
    }
  });

  root.addEventListener('change', e => {
    const t = e.target;
    const w = ED.face && ED.face.widgets[ED.sel];
    if (t.id === 'ed-onpanel') { ED.onPanel = t.checked; if (!t.checked) POST('/api/wall/preview/stop').catch(() => {}); else edPreview(); }
    else if (t.dataset.ch === 'opt') { w.opts[t.dataset.opt] = t.checked; edControls(); edChanged(); }
    else if (t.dataset.ch === 'opt-select') { w.opts[t.dataset.opt] = t.value || null; edChanged(); }
    else if (t.dataset.color === 'opt') { w.opts[t.dataset.opt] = t.value.toUpperCase(); edControls(); edChanged(); }
    else if (t.dataset.color === 'fcolor') { ED.face[t.dataset.k] = t.value.toUpperCase(); edControls(); edChanged(); }
  });
  root.addEventListener('input', e => {
    const t = e.target;
    if (t.id === 'ed-name') { ED.face.name = t.value; ED.dirty = true; }
    if (t.dataset.ch === 'opt-text') { ED.face.widgets[ED.sel].opts[t.dataset.opt] = t.value; edChanged(); }
  });

  // Selecting, moving and resizing on the preview itself.
  let drag = null;
  const cellAt = ev => {
    const r = ov.getBoundingClientRect();
    return {x: Math.floor((ev.clientX - r.left) / r.width * COLS), y: Math.floor((ev.clientY - r.top) / r.height * ROWS)};
  };
  ov.addEventListener('pointerdown', ev => {
    const handle = ev.target.closest('[data-h]');
    const box = ev.target.closest('[data-w]');
    if (!box) return;
    const i = +box.dataset.w;
    if (i !== ED.sel) {
      ED.sel = i; ED.pane = 'widget';
      edOverlay(); edControls();
      if (!ED.face.template) {
        // Re-grab the freshly drawn element so a drag can start right away.
        drag = {i, mode: 'move', start: cellAt(ev), orig: {...ED.face.widgets[i]}};
        dragging = true;
      }
      return;
    }
    if (ED.face.template) return;
    ev.preventDefault();
    ov.setPointerCapture(ev.pointerId);
    drag = {i, mode: handle ? 'resize' : 'move', start: cellAt(ev), orig: {...ED.face.widgets[i]}};
    dragging = true;
  });
  ov.addEventListener('pointermove', ev => {
    if (!drag) return;
    const c = cellAt(ev), o = drag.orig;
    const spec = SPEC(o.kind);
    let cand;
    if (drag.mode === 'move') {
      cand = {x: Math.max(0, Math.min(COLS - o.w, o.x + c.x - drag.start.x)),
              y: Math.max(0, Math.min(ROWS - o.h, o.y + c.y - drag.start.y)), w: o.w, h: o.h};
    } else {
      cand = {x: o.x, y: o.y, w: Math.max(spec.min[0], Math.min(COLS - o.x, c.x - o.x + 1)),
              h: Math.max(spec.min[1], Math.min(ROWS - o.y, c.y - o.y + 1))};
    }
    drag.cand = cand;
    drag.ok = free(cand, drag.i);
    let g = $('.ghost', ov);
    if (!g) { g = document.createElement('div'); g.className = 'ghost'; ov.append(g); }
    g.classList.toggle('bad', !drag.ok);
    g.style.gridColumn = `${cand.x + 1}/span ${cand.w}`;
    g.style.gridRow = `${cand.y + 1}/span ${cand.h}`;
  });
  const end = () => {
    if (!drag) return;
    if (drag.cand && drag.ok) {
      Object.assign(ED.face.widgets[drag.i], drag.cand);
      edChanged();
    }
    drag = null;
    dragging = false;
    edOverlay();
  };
  ov.addEventListener('pointerup', end);
  ov.addEventListener('pointercancel', end);
}

function pickKind() {
  const sh = sheet({title: 'Add a widget', body: `<div class="kinds">${S.wall.widgets.map(k =>
    `<button class="kind" data-k="${k.key}">${ICON[k.key] || ''}${esc(k.label)}</button>`).join('')}</div>`});
  sh.body.addEventListener('click', e => {
    const b = e.target.closest('[data-k]');
    if (!b) return;
    if (addWidget(b.dataset.k)) sh.close();
  });
}

let teamCache = {};
async function teamsFor(sport) {
  if (!teamCache[sport]) teamCache[sport] = (await GET('/api/wall/teams?sport=' + sport)).teams;
  return teamCache[sport];
}

function pickTeam(current, done) {
  let [sport] = (current || '').split(':');
  if (!SPORT[sport]) sport = Object.keys(S.all_favorites || {}).find(k => (S.all_favorites[k] || []).length) || 'nfl';
  const sh = sheet({title: 'Choose a team', body: '<div id="tp-seg"></div><div id="tp-list" style="margin-top:14px"></div>'});
  const draw = async () => {
    $('#tp-seg', sh.body).innerHTML = seg(Object.entries(SPORT_SHORT), sport, 'data-sp', true);
    const list = $('#tp-list', sh.body);
    list.innerHTML = '<div class="empty">Loading teams…</div>';
    let teams;
    try { teams = await teamsFor(sport); } catch (e) { list.innerHTML = '<div class="empty">Couldn’t load the teams. Try again.</div>'; return; }
    const favs = (S.all_favorites || {})[sport] || [];
    const groups = {};
    if (favs.length) groups['Your teams'] = teams.filter(t => favs.includes(t.abbrev));
    teams.forEach(t => (groups[t.group || ''] = groups[t.group || ''] || []).push(t));
    list.innerHTML = Object.entries(groups).map(([g, ts]) => `${g ? `<div class="pos">${esc(g)}</div>` : ''}
      <div class="chips" style="padding:8px 2px">${ts.map(t =>
        `<button class="chip" data-team="${esc(t.abbrev)}" aria-pressed="${current === sport + ':' + t.abbrev}" title="${esc(t.name)}">${esc(t.abbrev)}</button>`).join('')}</div>`).join('');
  };
  sh.body.addEventListener('click', e => {
    const s2 = e.target.closest('[data-sp]');
    if (s2) { sport = s2.dataset.val; draw(); return; }
    const b = e.target.closest('[data-team]');
    if (!b) return;
    sh.close();
    done(`${sport}:${b.dataset.team}`);
  });
  draw();
}

function faceMenu(id) {
  const f = S.wall.faces.find(x => x.id === id);
  if (!f) return;
  const faces = S.wall.custom.slice();
  const i = faces.indexOf(id);
  const move = d => {
    const j = i + d;
    if (j < 0 || j >= faces.length) return;
    [faces[i], faces[j]] = [faces[j], faces[i]];
    act(POST('/api/wall/order', {ids: faces}));
  };
  const acts = [
    {label: 'Edit', run: () => editFace(f)},
    {label: 'Show now', run: () => act(POST(`/api/wall/faces/${id}/show`), 'On the panel')},
    {label: 'Duplicate', run: () => act(POST('/api/wall/faces', {...clone(f), name: f.name + ' copy'}), 'Duplicated')},
  ];
  if (i > 0) acts.push({label: 'Move earlier', run: () => move(-1)});
  if (i < faces.length - 1) acts.push({label: 'Move later', run: () => move(1)});
  acts.push({label: 'Delete', danger: true, run: () => act(DEL('/api/wall/faces/' + id), 'Face deleted')});
  actionSheet(f.name, acts);
}

function newCountdown(done) {
  const sh = sheet({title: 'New countdown', right: '<button class="btn primary small" data-cd="add">Add</button>', body: `
    <div class="group">
      <div class="row"><input class="field" id="cd-label" maxlength="40" placeholder="What's it for? e.g. Kickoff"></div>
      <div class="row"><input class="field" id="cd-when" type="datetime-local"></div>
    </div>`});
  sh.el.addEventListener('click', async e => {
    if (!e.target.closest('[data-cd="add"]')) return;
    const when = $('#cd-when', sh.el).value;
    if (!when) { toast('Pick a date and time'); return; }
    try {
      const r = await POST('/api/countdowns', {label: $('#cd-label', sh.el).value.trim(), target_iso: new Date(when).toISOString()});
      sh.close();
      await refresh();
      toast('Countdown added');
      if (done) done(r.countdown);
    } catch (err) { /* toasted */ }
  });
  setTimeout(() => { const f = $('#cd-label', sh.el); if (f) f.focus(); }, 280);
}

/* =====================================================================
   SPORTS
   ===================================================================== */
function renderSports(s) {
  const el = $('#tab-sports');
  const tally = {};
  s.games.forEach(g => { const t = tally[g.sport] || (tally[g.sport] = {live: 0, total: 0}); t.total++; if (g.state === 'live') t.live++; });
  const key = JSON.stringify([s.active_sports, tally, s.all_favorites, s.favorites_only, s.schedule_mode,
    s.schedule_with_live, s.schedule_look, s.rotate_seconds, s.include_finished, s.show_logos, s.logo_counts,
    s.broadcast_delay, Math.round(s.broadcast_delay_actual || 0), s.cfb_filters, s.replay_id, s.replay_speed,
    s.recordings.length, !!s.last_poll, s.recap]);
  const sports = s.sports;
  paint(el, key, () => `
    <div class="head"><h1>Sports</h1></div>
    <h2>On the panel</h2>
    <div class="group">${sports.map(sp => {
      const on = s.active_sports.includes(sp);
      const t = tally[sp];
      const sub = !on ? 'Off' : t ? `${t.live ? t.live + ' live · ' : ''}${t.total} game${t.total === 1 ? '' : 's'}`
        : s.last_poll ? 'No games right now' : 'Loading';
      return row(`${SPORT[sp]}<small>${sub}</small>`, sw(on, `data-ch="sport" data-sport="${sp}" aria-label="${SPORT[sp]}"`));
    }).join('')}</div>
    ${s.active_sports.length > 1 ? `<p class="foot">Shown one league at a time: ${s.active_sports.map(x => SPORT_SHORT[x]).join(', then ')}.</p>` : ''}

    <h2>Favorite teams</h2>
    <div class="group">${sports.map(sp => {
      const favs = (s.all_favorites || {})[sp] || [];
      return navRow(SPORT[sp],
        favs.length ? esc(favs.slice(0, 3).join(', ') + (favs.length > 3 ? ` +${favs.length - 3}` : '')) : 'None',
        `data-act="favs" data-sport="${sp}"`);
    }).join('')}
      <div class="row stack"><div class="top"><span>Only my teams<small class="muted" style="display:block;font-size:13px">When one of your teams is playing, the panel shows just that game. Otherwise scores and upcoming games show only your teams.</small></span></div>
        <div class="chips">${sports.map(sp => `<button class="chip" data-act="map" data-key="favorites_only" data-sport="${sp}"
          aria-pressed="${!!(s.favorites_only || {})[sp]}">${SPORT_SHORT[sp]}</button>`).join('')}</div></div>
    </div>
    <p class="foot">Favorites get scoring alerts. NBA alerts when a team takes the lead in the 4th quarter or overtime.</p>

    <h2>When nothing is live</h2>
    <div class="group">
      ${row('Upcoming games<small>What’s on next, with start times and the spread</small>', sw(s.schedule_mode, 'data-ch="schedule"'))}
      <div class="row stack"><div class="top"><span>Last week’s results<small class="muted" style="display:block;font-size:13px">Football keeps showing this week’s scores until its last game ends, then moves to next week. Turn this on to keep showing the finished week’s scores too.${s.sports.includes('mlb') || s.sports.includes('nba') ? ' Baseball and basketball show yesterday’s.' : ''}</small></span></div>
        <div class="chips">${sports.map(sp => `<button class="chip" data-act="map" data-key="recap" data-sport="${sp}"
          aria-pressed="${!!(s.recap || {})[sp]}">${SPORT_SHORT[sp]}</button>`).join('')}</div></div>
      <div class="row stack"><div class="top"><span>Keep showing upcoming games during live games</span></div>
        <div class="chips">${sports.map(sp => `<button class="chip" data-act="map" data-key="schedule_with_live" data-sport="${sp}"
          aria-pressed="${!!(s.schedule_with_live || {})[sp]}">${SPORT_SHORT[sp]}</button>`).join('')}</div></div>
    </div>

    <h2>How upcoming games look</h2>
    <div class="group"><div class="row stack">
      <div class="looks">${s.schedule_looks.map(l => `
        <button class="look" data-act="set" data-key="schedule_look" data-val="${l.key}" aria-pressed="${l.key === s.schedule_look}">
          <div class="bezel small"><canvas data-src="/static/looks/${l.key}.png"></canvas></div>
          <div class="nm">${esc(l.label)}<small>${l.key === 'rows' ? 'Like a schedule' : 'Logos face off'}</small></div>
        </button>`).join('')}</div>
    </div></div>

    <h2>Display</h2>
    <div class="group">
      ${sliderRow('Time on each game', s.rotate_seconds, FMT.secs, 2, 60, 1, 'data-set="rotate_seconds"')}
      ${row('Include finished games<small>Adds games that already ended. Upcoming games follow the settings above.</small>', sw(s.include_finished, 'data-ch="set" data-key="include_finished"'))}
      <div class="row stack"><div class="top"><span>Team logos</span></div>
        <div class="chips">${sports.map(sp => `<button class="chip" data-act="map" data-key="show_logos" data-sport="${sp}"
          aria-pressed="${!!(s.show_logos || {})[sp]}" ${(s.logo_counts || {})[sp] ? '' : 'disabled title="No logos installed"'}>${SPORT_SHORT[sp]}</button>`).join('')}</div></div>
    </div>

    <h2>Broadcast delay</h2>
    <div class="group">${sliderRow('Hold the panel back', s.broadcast_delay, FMT.delay, 0, 300, 5, 'data-set="broadcast_delay"')}</div>
    <p class="foot">${s.broadcast_delay > 0
      ? `Showing what happened ${FMT.delay(Math.round(s.broadcast_delay_actual || s.broadcast_delay))} ago, so it never spoils your stream.`
      : 'Match it to how far your stream runs behind live.'}</p>

    ${s.active_sports.includes('cfb') ? `<h2>College football games</h2>
      <div class="group"><div class="row stack"><div class="chips">${cfbCats(s).map(c =>
        `<button class="chip" data-act="cfb" data-cat="${c.key}" title="${esc(c.title || c.label)}" aria-pressed="${s.cfb_filters.includes(c.key)}">${esc(c.label)}</button>`).join('')}</div></div></div>
      <p class="foot">${s.cfb_filters.length ? 'Your favorites always show too.' : 'Nothing picked shows every game.'}</p>` : ''}

    ${s.active_sports.includes('nfl') ? `<h2>NFL feed</h2>
      <div class="group">
        <div class="row"><select class="field" data-ch="replay">
          <option value="live">Live games</option>
          ${s.recordings.map(r => `<option value="${esc(r.id)}" ${r.id === s.replay_id ? 'selected' : ''}>Replay: ${esc(r.short_name)} ${esc(r.final_score || '')}</option>`).join('')}
        </select></div>
        ${s.replay_id ? sliderRow('Replay speed', s.replay_speed, FMT.times, 1, 40, 1, 'data-set="replay_speed"') : ''}
      </div>` : ''}`);
}

function cfbCats(s) {
  return [{key: 'top25', label: 'Top 25'}, {key: 'top50', label: 'Top 50'},
    ...(s.cfb_conferences || []).map(c => ({key: 'conf:' + c.id, label: c.short, title: c.name}))];
}

async function favSheet(sport) {
  const sh = sheet({title: `${SPORT[sport]} favorites`, body: '<div id="fv"><div class="empty">Loading teams…</div></div>'});
  let groups;
  try {
    if (sport === 'cfb') {
      groups = ((await GET('/api/cfb/teams')).conferences || []).map(c => [c.name, c.teams]);
    } else {
      const teams = await teamsFor(sport);
      const g = {};
      teams.forEach(t => (g[t.group] = g[t.group] || []).push(t));
      groups = Object.entries(g);
    }
  } catch (e) {
    $('#fv', sh.body).innerHTML = '<div class="empty">Couldn’t load the teams. Close this and try again.</div>';
    return;
  }
  const draw = () => {
    const favs = (S.all_favorites || {})[sport] || [];
    $('#fv', sh.body).innerHTML = `
      ${groups.map(([g, ts]) => {
        const chips = `<div class="chips" style="padding:10px 16px 14px">${ts.map(t =>
          `<button class="chip" data-fav="${esc(t.abbrev)}" aria-pressed="${favs.includes(t.abbrev)}" title="${esc(t.name)}">${esc(t.abbrev)}</button>`).join('')}</div>`;
        const picked = ts.filter(t => favs.includes(t.abbrev)).length;
        return `<div class="group">${fold(`fav-${sport}-${g}`, esc(g), picked ? `${picked} picked` : String(ts.length),
                                          chips, sport === 'cfb' && !picked)}</div>`;
      }).join('')}
      ${favs.length ? `<div style="margin-top:16px"><button class="btn quiet" data-clear="1">Clear all</button></div>` : ''}`;
  };
  sh.body.addEventListener('click', async e => {
    const b = e.target.closest('[data-fav]');
    if (b) { b.setAttribute('aria-pressed', String(b.getAttribute('aria-pressed') !== 'true'));
             await act(POST(`/api/favorite/${sport}/${encodeURIComponent(b.dataset.fav)}`)); draw(); }
    if (e.target.closest('[data-clear]')) { await act(POST(`/api/favorites/${sport}/clear`)); draw(); }
  });
  draw();
}

/* =====================================================================
   PICKS: bets and fantasy
   ===================================================================== */
let selecting = false;
const selected = new Set();

function renderPicks(s) {
  const el = $('#tab-picks');
  const key = JSON.stringify([picksPane, selecting, [...selected], s.bets, s.parlays, s.replay_id, s.bet_styles,
    s.bet_durations, s.bets_in_rotation, s.parlay_context, s.parlay_page_seconds, s.parlay_legs_per_page,
    s.bet_progress_pace, s.fantasy,
    s.fantasy_styles, s.fantasy_durations, s.active_sports, s.lifestyle_mode]);
  paint(el, key, () => `
    <div class="head"><h1>Picks</h1>
      ${picksPane === 'bets' ? `<button class="btn primary" data-act="bet-new">${ICON.plus}Add bet</button>`
        : `<button class="btn primary" data-act="ft-new">${ICON.plus}New team</button>`}</div>
    <div class="tabs-mini">${seg([['bets', 'Bets'], ['fantasy', 'Fantasy']], picksPane, 'data-act="picks-pane"', true)}</div>
    ${picksNotice(s)}
    ${picksPane === 'bets' ? betsPane(s) : fantasyPane(s)}`);
}

// The two ways picks go quiet without anything looking wrong: NFL plays are
// only followed while NFL is one of the panel's sports, and the wall (lifestyle
// mode) skips bet and fantasy alerts. Say so where the picks are.
function picksNotice(s) {
  const nflPicks = (s.bets || []).some(b => b.sport === 'nfl')
    || ((s.fantasy || {}).teams || []).some(t => t.starters > 0);
  if (nflPicks && !(s.active_sports || []).includes('nfl')) {
    return `<div class="alertbar">NFL is turned off, so NFL bets and fantasy players aren't being followed.
      <span style="flex:1"></span><button class="btn small primary" data-act="nfl-on">Turn on NFL</button></div>`;
  }
  if (s.lifestyle_mode && ((s.bets || []).length || nflPicks)) {
    return `<div class="alertbar">The panel is showing the wall, so bet and fantasy alerts are paused.
      <span style="flex:1"></span><button class="btn small" data-act="mode" data-val="sports">Show sports</button></div>`;
  }
  return '';
}

function betRow(b, selectable) {
  const pct = Math.round((b.fraction || 0) * 100);
  const status = b.stale ? '<span class="pill">Off the schedule</span>'
    : `<span class="pill ${b.status === 'hit' ? 'ok' : b.status === 'live' ? 'on' : b.status === 'busted' ? 'live' : ''}">${esc(b.status === 'busted' ? 'Lost' : b.status.charAt(0).toUpperCase() + b.status.slice(1))}</span>`;
  return `<div class="row">
    ${selectable ? `<input type="checkbox" class="check" data-ch="sel" data-id="${b.id}" ${selected.has(b.id) ? 'checked' : ''} aria-label="Select">` : ''}
    <div class="label"><b style="font-weight:600">${esc(titleCase(b.player_name))}</b>
      <small>${SPORT_SHORT[b.sport]} · ${esc(b.team)} · ${esc(b.goal_text)} ${esc(b.stat_label)}</small>
      <div class="bar-track"><i class="${b.status}" style="width:${pct}%"></i></div></div>
    <div style="text-align:right"><div class="num" style="font-weight:650">${esc(b.display || '–')}</div>${status}</div>
    <button class="iconbtn" data-act="bet-del" data-id="${b.id}" aria-label="Delete">${ICON.close}</button>
  </div>`;
}
// Bets saved by older versions are all capitals; newer ones keep the real
// spelling ("CeeDee Lamb"), which is left alone.
const titleCase = s => { s = String(s || ''); return s === s.toUpperCase()
  ? s.toLowerCase().replace(/\b[a-z]/g, c => c.toUpperCase()) : s; };

function betsPane(s) {
  const bets = s.bets || [];
  const grouped = new Set();
  let html = '';
  if (s.replay_id) html += `<div class="alertbar">Bet tracking pauses during a replay.
      <span style="flex:1"></span><button class="btn small" data-act="replay-live">Back to live</button></div><div style="height:12px"></div>`;
  for (const p of s.parlays || []) {
    const legs = bets.filter(b => b.parlay_id === p.id);
    if (!legs.length) continue;
    legs.forEach(l => grouped.add(l.id));
    const sub = p.status === 'hit' ? 'Hit' : p.status === 'busted' ? 'Lost' : `${p.hit} of ${p.total} in`;
    html += `<div class="group">${fold('pl-' + p.id, esc(p.name), sub,
      `${legs.map(l => betRow(l, false)).join('')}
       <button class="row" data-act="parlay-del" data-id="${p.id}"><div class="label" style="color:var(--tint)">Ungroup parlay</div></button>`)}</div>`;
  }
  const straight = bets.filter(b => !grouped.has(b.id));
  if (straight.length) html += `<div class="group">${straight.map(b => betRow(b, selecting)).join('')}</div>`;
  if (!bets.length) html += `<div class="group"><div class="empty"><b>No bets yet</b>Add a player prop and the panel tracks it play by play.</div></div>`;
  if (straight.length > 1) {
    html += selecting
      ? `<div class="group" style="margin-top:12px"><div class="row"><div class="inline" style="flex:1">
           <input class="field" id="pl-name" placeholder="Parlay name" maxlength="24">
           <button class="btn primary" data-act="parlay-make" ${selected.size < 2 ? 'disabled' : ''}>Group ${selected.size || ''}</button>
           <button class="btn quiet" data-act="select-off">Cancel</button></div></div></div>`
      : `<div style="margin-top:12px"><button class="btn" data-act="select-on">Group into a parlay</button></div>`;
  }
  html += `<h2>Bet alerts</h2><div class="group">
    ${row('Show bets between games', sw(s.bets_in_rotation, 'data-ch="set" data-key="bets_in_rotation"'))}
    <div class="row stack"><div class="top"><span>Legs per parlay screen<small class="muted" style="display:block;font-size:13px">${(s.parlay_legs_per_page || 4) < 4
      ? 'Bigger text, easier to read from across the room. Longer parlays take more screens.'
      : 'Fits the most on each screen. Pick 3 for bigger text.'}</small></span></div>
      ${seg((s.parlay_legs_choices || [3, 4]).map(n => [n, `${n} legs`]), s.parlay_legs_per_page || 4, 'data-act="set" data-key="parlay_legs_per_page"', true)}</div>
    ${row('Show the whole parlay after a leg', sw(s.parlay_context, 'data-ch="plctx"'))}
    ${s.parlay_context ? sliderRow('Each parlay screen', s.parlay_page_seconds, FMT.secs, 3, 20, 0.5, 'data-plpage="1"') : ''}
    <div class="row stack"><div class="top"><span>Progress alerts<small class="muted" style="display:block;font-size:13px">${s.bet_progress_pace === 'milestones'
      ? 'Only at 25%, 50% and 75% of the goal. Hits and losses always show.'
      : 'Every time the number goes up, like each basket or catch.'}</small></span></div>
      ${seg([['every', 'Every change'], ['milestones', 'Milestones']], s.bet_progress_pace || 'every', 'data-act="pace"', true)}</div>
  </div>${styleRows('bet', s.bet_categories, s.bet_styles, s.bet_durations, s.duration_range)}`;
  return html;
}

const STYLE_HINT = {
  parlay_hit: 'Every leg in', bet_hit: 'A straight bet lands', leg_hit: 'One leg of a parlay lands',
  bet_progress: 'The number moved', touchdown: 'Any TD', big_play: 'A gain of 25+ yards',
  touch: 'A catch or a run', kicking: 'Field goals and extra points', defense: 'Turnovers and defensive scores',
};
function styleRows(kind, cats, styles, durations, rangeLimits) {
  const [lo, hi] = rangeLimits || [3, 20];
  return `<h2>${kind === 'bet' ? 'How each bet alert looks' : 'How each fantasy alert looks'}</h2>
    <div class="group">${(cats || []).map(c => {
      const st = (styles || {})[c.key] || 'full';
      const secs = (durations || {})[c.key] ?? 6;
      return `<div class="row stack">
        <div class="top"><span>${esc(c.label)}<small class="muted" style="display:block;font-size:13px">${esc(STYLE_HINT[c.key] || '')}</small></span>
          <button class="btn small quiet" data-act="style-test" data-kind="${kind}" data-cat="${c.key}" ${st === 'off' ? 'disabled' : ''}>Test</button></div>
        ${seg([['full', 'Full screen'], ['banner', 'Bottom bar'], ['off', 'Off']], st, `data-act="style" data-kind="${kind}" data-cat="${c.key}"`, true)}
        ${st === 'off' ? '' : `<div class="top" style="margin:12px 0 2px"><span class="muted" style="font-size:14px">On screen for</span></div>
          ${slider(secs, lo, hi, 0.5, `data-dur="${kind}" data-cat="${c.key}"`, 's', c.label + ' time')}`}
      </div>`;
    }).join('')}</div>`;
}

function fantasyPane(s) {
  const f = s.fantasy || {teams: []};
  let html = f.teams.map(t => `<div class="group">${fold('ft-' + t.id, esc(t.name), `${t.starters} of ${t.total} starting`,
      `${t.groups.map(g => `<div class="pos">${esc(g.position)}</div>${g.players.map(p => row(
        `${esc(p.name)}<small>${esc(p.team || '')}${p.starting ? '' : ' · Bench'}</small>`,
        `${sw(p.starting, `data-ch="starting" data-id="${p.id}" aria-label="Starting"`)}
         <button class="iconbtn" data-act="fp-del" data-id="${p.id}" aria-label="Remove">${ICON.close}</button>`)).join('')}`).join('')}
      <button class="row" data-act="fp-new" data-id="${t.id}"><div class="label" style="color:var(--tint);font-weight:600">Add player</div>${ICON.plus}</button>
      <button class="row" data-act="ft-menu" data-id="${t.id}"><div class="label">Rename or delete team</div>${ICON.chev}</button>`)}
    </div>`).join('');
  if (!f.teams.length) html = `<div class="group"><div class="empty"><b>No fantasy teams yet</b>Add your starters and the panel calls out their big plays.</div></div>`;
  return html + `<p class="foot">Switched-on players are tracked. Bench players stay quiet.</p>` +
    styleRows('fantasy', s.fantasy_categories, s.fantasy_styles, s.fantasy_durations, s.duration_range);
}

/* ---- add a bet: a short guided form ---------------------------------- */
async function betSheet() {
  const sports = ['nfl', 'nba', 'mlb'].filter(sp => S.games.some(g => g.sport === sp));
  if (!sports.length) { toast('Turn on NFL, NBA or MLB to bet on their games'); return; }
  const B = {sport: sports[0], game: '', team: '', player: '', stat: '', dir: 'over', allPlayers: false, allStats: false,
             catalog: [], players: [], curated: false};
  const sh = sheet({title: 'Add bet', right: '<button class="btn primary small" data-b="add">Add</button>', body: '<div id="bf"></div>'});
  const box = () => $('#bf', sh.body);
  let seq = 0;

  const loadCatalog = async () => { B.catalog = (await GET('/api/bets/catalog?sport=' + B.sport)).stats || []; };
  const loadPlayers = async () => {
    const mine = ++seq;
    B.players = null; draw();
    try {
      const r = await GET(`/api/bets/roster?sport=${B.sport}&team=${encodeURIComponent(B.team)}&full=${B.allPlayers}`);
      if (mine !== seq) return;
      // The full roster comes in roster order, which opens on offensive
      // linemen. Put the positions props are actually on first.
      const rank = pos => { const i = ['QB', 'RB', 'FB', 'WR', 'TE', 'PK', 'K'].indexOf(pos); return i < 0 ? 99 : i; };
      B.players = (r.players || []).map((p, i) => [p, i])
        .sort((x, y) => rank(x[0].position) - rank(y[0].position) || x[1] - y[1]).map(x => x[0]);
      B.curated = !!r.curated;
      B.player = B.players[0] ? B.players[0].id + '|' + B.players[0].name : '';
    } catch (e) { B.players = []; }
    draw();
  };
  const order = {live: 0, pre: 1, final: 2};
  const games = () => S.games.filter(g => g.sport === B.sport)
    .sort((a, b) => (order[a.state] ?? 3) - (order[b.state] ?? 3));
  const posOf = () => { const p = (B.players || []).find(x => x.id + '|' + x.name === B.player); return p ? p.position : ''; };
  const stats = () => {
    const pos = posOf();
    const known = new Set(B.catalog.flatMap(st => st.positions || []));
    return !B.allStats && pos && known.has(pos) ? B.catalog.filter(st => (st.positions || []).includes(pos)) : B.catalog;
  };
  const pickGame = id => {
    B.game = id;
    const g = games().find(x => x.id === id);
    B.team = g ? g.away.abbrev : '';
    loadPlayers();
  };

  function draw() {
    const g = games().find(x => x.id === B.game);
    const st = stats();
    if (!st.some(x => x.key === B.stat)) B.stat = st[0] ? st[0].key : '';
    const market = B.catalog.find(x => x.key === B.stat);
    const fixed = market && market.fixed_goal != null;
    const byPos = {};
    (B.players || []).forEach(p => (byPos[p.position || 'Other'] = byPos[p.position || 'Other'] || []).push(p));
    const goalEl = $('#bf-goal', sh.body);
    const goal = goalEl ? goalEl.value : '';
    box().innerHTML = `
      ${sports.length > 1 ? `<div style="margin-bottom:12px">${seg(sports.map(x => [x, SPORT_SHORT[x]]), B.sport, 'data-b="sport"', true)}</div>` : ''}
      <div class="group">
        <div class="row"><select class="field" data-bc="game" aria-label="Game">${games().map(x =>
          `<option value="${esc(x.id)}" ${x.id === B.game ? 'selected' : ''}>${esc(x.away.abbrev)} @ ${esc(x.home.abbrev)} · ${esc(x.state === 'pre' ? whenText(x.start_utc) : gameStatus(x))}</option>`).join('')}</select></div>
        ${g ? `<div class="row">${seg([[g.away.abbrev, g.away.abbrev], [g.home.abbrev, g.home.abbrev]], B.team, 'data-b="team"', true)}</div>` : ''}
        <div class="row">${B.players === null ? '<span class="muted">Loading players…</span>'
          : `<select class="field" data-bc="player" aria-label="Player">${Object.entries(byPos).map(([pos, ps]) =>
            `<optgroup label="${esc(pos)}">${ps.map(p => `<option value="${esc(p.id + '|' + p.name)}" ${p.id + '|' + p.name === B.player ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</optgroup>`).join('')}</select>`}</div>
        ${B.curated || B.allPlayers ? row('Show every player', sw(B.allPlayers, 'data-bc="allp"')) : ''}
        <div class="row"><select class="field" data-bc="stat" aria-label="Stat">${st.map(x =>
          `<option value="${esc(x.key)}" ${x.key === B.stat ? 'selected' : ''}>${esc(x.label)}</option>`).join('')}</select></div>
        ${row('Show every market', sw(B.allStats, 'data-bc="alls"'))}
      </div>
      ${fixed ? `<p class="foot">${esc(market.label)} is a yes-or-no bet. It hits the moment it happens.</p>` : `
      <h2>Goal</h2>
      <div class="group">
        <div class="row">${seg([['over', 'Over'], ['under', 'Under']], B.dir, 'data-b="dir"', true)}</div>
        <div class="row"><input class="field" id="bf-goal" type="number" inputmode="decimal" min="0" step="1"
          placeholder="${B.dir === 'over' ? 'e.g. 80 means 80 or more' : 'e.g. 1 means 1 or fewer'}" value="${esc(goal)}"></div>
      </div>
      <p class="foot">A sportsbook line like 4.5 works too. It's rounded to the goal it means.</p>`}`;
  }

  sh.el.addEventListener('click', async e => {
    const t = e.target.closest('[data-b]');
    if (!t) return;
    const k = t.dataset.b;
    if (k === 'sport') {
      B.sport = t.dataset.val;
      try { await loadCatalog(); } catch (err) { B.catalog = []; }
      pickGame((games()[0] || {}).id || '');
    }
    if (k === 'team') { B.team = t.dataset.val; loadPlayers(); }
    if (k === 'dir') { B.dir = t.dataset.val; draw(); }
    if (k === 'add') {
      const market = B.catalog.find(x => x.key === B.stat);
      const fixed = market && market.fixed_goal != null;
      const goal = parseFloat(($('#bf-goal', sh.body) || {}).value);
      if (!B.game || !B.player || (!fixed && isNaN(goal))) { toast(fixed ? 'Pick a player' : 'Enter a goal'); return; }
      const [pid, pname] = B.player.split('|');
      try {
        await POST('/api/bets', {sport: B.sport, game_id: B.game, player_id: pid, player_name: pname, team: B.team,
          stat: B.stat, direction: fixed ? 'over' : B.dir, goal: fixed ? null : goal});
        sh.close(); toast('Bet added'); refresh();
      } catch (err) { /* toasted */ }
    }
  });
  sh.el.addEventListener('change', e => {
    const k = e.target.dataset.bc;
    if (k === 'game') pickGame(e.target.value);
    if (k === 'player') { B.player = e.target.value; draw(); }
    if (k === 'stat') { B.stat = e.target.value; draw(); }
    if (k === 'allp') { B.allPlayers = e.target.checked; loadPlayers(); }
    if (k === 'alls') { B.allStats = e.target.checked; draw(); }
  });
  try { await loadCatalog(); } catch (e) { sh.close(); return; }   // toasted
  pickGame((games()[0] || {}).id || '');
}

/* ---- fantasy sheets --------------------------------------------------- */
function teamNameSheet(title, current, onSave) {
  const sh = sheet({title, right: '<button class="btn primary small" data-f="ok">Save</button>',
    body: `<div class="group"><div class="row"><input class="field" id="ft-name" maxlength="24" value="${esc(current || '')}" placeholder="Team name"></div></div>`});
  sh.el.addEventListener('click', async e => {
    if (!e.target.closest('[data-f="ok"]')) return;
    const name = $('#ft-name', sh.el).value.trim();
    if (!name) { toast('Give it a name'); return; }
    await onSave(name); sh.close();
  });
  setTimeout(() => { const f = $('#ft-name', sh.el); if (f) f.focus(); }, 280);
}

async function fantasyPlayerSheet(teamId) {
  let nfl;
  try { nfl = await teamsFor('nfl'); } catch (e) { return; }   // toasted
  const P = {team: nfl[0] ? nfl[0].abbrev : '', pos: 'QB', players: null, pick: ''};
  const CODES = {QB: ['QB'], RB: ['RB', 'FB'], WR: ['WR'], TE: ['TE'], K: ['PK', 'K'], DEF: []};
  const sh = sheet({title: 'Add player', right: '<button class="btn primary small" data-p="add">Add</button>', body: '<div id="fp"></div>'});
  const load = async () => {
    if (P.pos === 'DEF') { P.players = [{id: 'DEF:' + P.team, name: P.team + ' D/ST'}]; P.pick = P.players[0].id + '|' + P.players[0].name; draw(); return; }
    P.players = null; draw();
    try {
      const q = `/api/bets/roster?sport=nfl&team=${encodeURIComponent(P.team)}`;
      // The full roster isn't in depth order, so put the depth chart's
      // starters first: the player someone wants is nearly always at the top.
      const [full, top] = await Promise.all([GET(q + '&full=true'), GET(q).catch(() => ({}))]);
      const all = full.players || [];
      const rank = new Map(((top && top.curated && top.players) || []).map((p, i) => [p.id, i]));
      const match = all.filter(p => CODES[P.pos].includes(p.position))
        .sort((a, b) => (rank.has(a.id) ? rank.get(a.id) : 999) - (rank.has(b.id) ? rank.get(b.id) : 999));
      P.players = match.length ? match : all;
    } catch (e) { P.players = []; }
    P.pick = P.players[0] ? P.players[0].id + '|' + P.players[0].name : '';
    draw();
  };
  const draw = () => {
    $('#fp', sh.body).innerHTML = `<div class="group">
      <div class="row"><select class="field" data-pc="team" aria-label="NFL team">${nfl.map(t =>
        `<option value="${esc(t.abbrev)}" ${t.abbrev === P.team ? 'selected' : ''}>${esc(t.name)}</option>`).join('')}</select></div>
      <div class="row">${seg(['QB', 'RB', 'WR', 'TE', 'K', 'DEF'].map(x => [x, x]), P.pos, 'data-p="pos"', true)}</div>
      <div class="row">${P.players === null ? '<span class="muted">Loading…</span>' : `<select class="field" data-pc="pick" aria-label="Player">${P.players.map(p =>
        `<option value="${esc(p.id + '|' + p.name)}">${esc(p.name)}</option>`).join('')}</select>`}</div></div>`;
  };
  sh.el.addEventListener('click', async e => {
    const t = e.target.closest('[data-p]');
    if (!t) return;
    if (t.dataset.p === 'pos') { P.pos = t.dataset.val; load(); }
    if (t.dataset.p === 'add') {
      if (!P.pick) return;
      const [id, name] = P.pick.split('|');
      try {
        await POST('/api/fantasy/players', {team_id: teamId, athlete_id: id, name, position: P.pos, team: P.team});
        sh.close(); toast(`${name} added and starting`); refresh();
      } catch (err) { /* toasted */ }
    }
  });
  sh.el.addEventListener('change', e => {
    if (e.target.dataset.pc === 'team') { P.team = e.target.value; load(); }
    if (e.target.dataset.pc === 'pick') P.pick = e.target.value;
  });
  load();
}

/* =====================================================================
   SETTINGS
   ===================================================================== */
let wifiNets = null, scanning = false;

function renderSettings(s) {
  const el = $('#tab-settings');
  const net = s.network || {};
  let theme = 'auto';
  try { theme = localStorage.getItem('sportsbug.theme') || 'auto'; } catch (e) { /* private mode */ }
  const dev = typeof deviceKey === 'function' ? deviceKey() : '';
  const key = JSON.stringify([net, wifiNets, scanning, s.alerts_enabled, s.alert_seconds, s.demo, s.brightness, theme, dev]);
  paint(el, key, () => `
    <div class="head"><h1>Settings</h1></div>
    ${net.supported ? `<h2>Wi-Fi</h2><div class="group">
      ${row(`${esc(net.hotspot ? 'Setup hotspot is on' : net.online ? net.ssid || 'Connected' : 'Not connected')}
        <small>${esc(wifiDetail(net))}</small>`, `<button class="btn small" data-act="wifi-scan" ${scanning ? 'disabled' : ''}>${scanning ? 'Scanning…' : 'Scan'}</button>`)}
      ${(wifiNets || []).map((n, i) => navRow(`${esc(n.ssid)}<small>${n.secured ? 'Secured' : 'Open'} · ${esc(n.signal)}%</small>`, null, `data-act="wifi-pick" data-i="${i}"`)).join('')}
      ${wifiNets && !wifiNets.length ? '<div class="empty">No networks found. Try again.</div>' : ''}
      </div>
      ${(net.known || []).length ? `<h2>Saved networks</h2><div class="group">${net.known.map((n, i) =>
        row(esc(n), `<button class="iconbtn" data-act="wifi-forget" data-i="${i}" aria-label="Forget">${ICON.trash}</button>`)).join('')}</div>` : ''}` : ''}

    <h2>Panel</h2>
    <div class="group">${sliderRow('Brightness', s.brightness, FMT.pct, 5, 100, 5, 'data-set="brightness"')}</div>

    <h2>Alerts</h2>
    <div class="group">
      ${row('Scoring alerts<small>Favorite teams take over the panel when they score</small>', sw(s.alerts_enabled, 'data-ch="set" data-key="alerts_enabled"'))}
      ${sliderRow('Alert length', s.alert_seconds, FMT.secs, 2, 30, 1, 'data-set="alert_seconds"')}
      <button class="row" data-act="alert-test"><div class="label">Show a test alert</div>${ICON.play}</button>
    </div>

    <h2>Demo</h2>
    <div class="group"><button class="row" data-act="demo"><div class="label">${s.demo && s.demo.running ? 'Stop the demo' : 'Run the demo'}
      <small>${s.demo && s.demo.running ? esc(s.demo.step) : 'Two minutes of games, alerts and a parlay landing. Your settings come back after.'}</small></div>${ICON.play}</button></div>

    <h2>This page</h2>
    <div class="group"><div class="row"><div class="label">Appearance</div>
      ${seg([['auto', 'Auto'], ['light', 'Light'], ['dark', 'Dark']], theme, 'data-act="theme"')}</div></div>

    ${typeof deviceSection === 'function' ? deviceSection() : ''}`);
}

function wifiDetail(net) {
  const lj = net.last_join;
  if (net.joining) return 'Joining now…';
  if (lj && !lj.ok) return "Last try didn't work: " + lj.detail;
  if (net.hotspot) return 'Pick your network below to get the panel online.';
  if (net.online) return `${net.ip} · sportsbug.local`;
  return 'The setup hotspot starts if this lasts.';
}

function wifiJoin(n) {
  const sh = sheet({title: n.ssid, right: '<button class="btn primary small" data-w="join">Join</button>',
    body: `${n.secured ? `<div class="group"><div class="row"><input class="field" id="wf-pass" type="password" placeholder="Wi-Fi password" autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false"></div>
      <div class="row"><span class="label">Show password</span>${sw(false, 'id="wf-show" aria-label="Show password"')}</div></div>
      <p class="foot">Passwords are case-sensitive.</p>` : ''}
      <p class="foot">If you're on the SportsBug Setup network, your phone will disconnect while the panel switches. Rejoin your Wi-Fi and open sportsbug.local.</p>`});
  sh.el.addEventListener('change', e => {
    if (e.target.id === 'wf-show') $('#wf-pass', sh.el).type = e.target.checked ? 'text' : 'password';
  });
  sh.el.addEventListener('click', async e => {
    const b = e.target.closest('[data-w="join"]');
    if (!b || b.disabled) return;
    const pass = n.secured ? $('#wf-pass', sh.el).value : '';
    if (n.secured && (pass.length < 8 || pass.length > 63)) { toast('Wi-Fi passwords are 8 to 63 characters'); return; }
    b.disabled = true;
    try {
      await POST('/api/wifi/connect', {ssid: n.ssid, password: pass || null});
      sh.close(); toast('Joining ' + n.ssid);
    } catch (err) {
      // A dropped connection is expected while the panel switches networks;
      // a refusal from the panel has been toasted, so stay to fix it.
      if (err instanceof TypeError) { toast('Lost the connection while the panel switches. That’s normal.'); sh.close(); }
      else b.disabled = false;
    }
  });
  if (n.secured) setTimeout(() => { const f = $('#wf-pass', sh.el); if (f) f.focus(); }, 280);
}

function applyTheme() {
  let t = 'auto';
  try { t = localStorage.getItem('sportsbug.theme') || 'auto'; } catch (e) { /* private mode */ }
  if (t === 'auto') document.documentElement.removeAttribute('data-theme');
  else document.documentElement.dataset.theme = t;
}

/* =====================================================================
   events: one listener per type, routed by data attributes
   ===================================================================== */
const ACTIONS = {
  fold: t => {
    const body = t.nextElementSibling;
    const open = t.getAttribute('aria-expanded') !== 'true';
    t.setAttribute('aria-expanded', String(open));
    body.hidden = !open;
    try { localStorage.setItem(FOLD_KEY + t.dataset.fold, open ? '0' : '1'); } catch (e) { /* private mode */ }
    if (open) hydrate(body);
  },
  mode: t => save({lifestyle_mode: t.dataset.val === 'wall'}, t.dataset.val === 'wall' ? 'Showing the wall' : 'Showing sports'),
  next: () => act(POST('/api/next')),
  unpin: () => act(POST('/api/pin')),
  pin: t => act(POST('/api/pin/' + encodeURIComponent(t.dataset.id))),
  dismiss: () => act(POST('/api/alert/dismiss')),
  demo: () => act(POST(S.demo && S.demo.running ? '/api/demo/stop' : '/api/demo/start')),
  'alert-test': () => act(POST('/api/alert/test'), 'Test alert sent'),
  set: t => save({[t.dataset.key]: t.dataset.val}),
  map: t => save({[t.dataset.key]: {...S[t.dataset.key], [t.dataset.sport]: !(S[t.dataset.key] || {})[t.dataset.sport]}}),
  favs: t => favSheet(t.dataset.sport),
  cfb: t => {
    const next = new Set(S.cfb_filters);
    next.has(t.dataset.cat) ? next.delete(t.dataset.cat) : next.add(t.dataset.cat);
    act(POST('/api/cfb/filters', {filters: [...next]}));
  },
  'new-face': () => newFace(),
  'edit-face': t => { const f = S.wall.faces.find(x => x.id === t.dataset.id); if (f) editFace(f); },
  'face-menu': t => faceMenu(t.dataset.id),
  'show-face': t => act(POST(`/api/wall/faces/${encodeURIComponent(t.dataset.id)}/show`), 'On the panel'),
  'wall-design': async t => {
    await wallSave({design: t.dataset.key});
    // On the wall already? Put the clock up so the change is seen there too.
    if (S.lifestyle_mode) POST('/api/wall/faces/clock/show').catch(() => {});
  },
  'wall-color': t => wallSave({color: t.dataset.val}),
  'wall-team': () => pickTeam(S.wall.settings.team, team => wallSave({team})),
  'wx-save': async () => {
    const loc = $('#wx-loc').value.trim();
    if (!loc) return;
    $('#wx-loc').blur();
    await act(POST('/api/weather/location', {location: loc}), 'Location saved');
  },
  'cd-new': () => newCountdown(),
  'cd-del': t => act(DEL('/api/countdowns/' + t.dataset.id), 'Countdown removed'),
  'picks-pane': t => { picksPane = t.dataset.val; render(); },
  'bet-new': () => betSheet(),
  'bet-del': t => act(DEL('/api/bets/' + t.dataset.id)),
  'parlay-del': t => act(DEL('/api/parlays/' + t.dataset.id)),
  'select-on': () => { selecting = true; selected.clear(); render(); },
  'select-off': () => { selecting = false; selected.clear(); render(); },
  'parlay-make': async () => {
    const name = ($('#pl-name') || {}).value || 'Parlay';
    await act(POST('/api/parlays', {name, bet_ids: [...selected]}), 'Parlay made');
    selecting = false; selected.clear(); render();
  },
  'replay-live': () => act(POST('/api/replay/live')),
  style: t => {
    const url = t.dataset.kind === 'bet' ? '/api/bets/styles' : '/api/fantasy/styles';
    act(POST(url, {styles: {[t.dataset.cat]: t.dataset.val}}));
  },
  'style-test': t => act(POST(`${t.dataset.kind === 'bet' ? '/api/bets/alert-test' : '/api/fantasy/test'}?category=${t.dataset.cat}`), 'Sent to the panel'),
  'ft-new': () => teamNameSheet('New fantasy team', '', name => act(POST('/api/fantasy/teams', {name}), 'Team added')),
  'ft-menu': t => {
    const team = S.fantasy.teams.find(x => x.id === t.dataset.id);
    if (!team) return;
    actionSheet(team.name, [
      {label: 'Rename', run: () => teamNameSheet('Rename team', team.name, name => act(POST(`/api/fantasy/teams/${team.id}/rename`, {name})))},
      {label: 'Delete team', danger: true, run: () => act(DEL('/api/fantasy/teams/' + team.id), 'Team deleted')},
    ]);
  },
  'fp-new': t => fantasyPlayerSheet(t.dataset.id),
  'nfl-on': () => act(POST('/api/sports/nfl'), 'NFL is on'),
  pace: t => act(POST('/api/bets/progress-pace', {pace: t.dataset.val})),
  'fp-del': t => act(DEL('/api/fantasy/players/' + t.dataset.id)),
  'wifi-scan': async () => {
    scanning = true; render();
    try { wifiNets = (await GET('/api/wifi/scan')).networks; } catch (e) { wifiNets = []; }
    scanning = false; render();
  },
  'wifi-pick': t => wifiJoin(wifiNets[+t.dataset.i]),
  'wifi-forget': t => act(POST('/api/wifi/forget/' + encodeURIComponent(S.network.known[+t.dataset.i])), 'Forgotten'),
  theme: t => {
    try { localStorage.setItem('sportsbug.theme', t.dataset.val); } catch (e) { /* private mode */ }
    applyTheme(); render(true);
  },
};

document.addEventListener('click', e => {
  if (e.target.closest('.sheet')) return;   // sheets wire their own
  const t = e.target.closest('[data-act]');
  if (!t || t.disabled) return;
  const fn = ACTIONS[t.dataset.act];
  if (fn) fn(t, e);
});
document.addEventListener('keydown', e => {
  if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('[role="button"][data-act]')) {
    e.preventDefault(); e.target.click();
  }
  if (e.key === 'Enter' && e.target.id === 'wx-loc') ACTIONS['wx-save']();
});

document.addEventListener('change', e => {
  const t = e.target;
  if (t.closest('.sheet')) return;
  const ch = t.dataset.ch;
  if (ch === 'set') save({[t.dataset.key]: t.checked});
  if (ch === 'sport') act(POST('/api/sports/' + t.dataset.sport));
  if (ch === 'schedule') act(POST('/api/schedule_mode/' + (t.checked ? '1' : '0')));
  if (ch === 'face-active') act(POST(`/api/wall/faces/${t.dataset.id}/active?active=${t.checked}`));
  if (ch === 'wall-set') wallSave({[t.dataset.key]: t.checked});
  if (ch === 'wall-show') {
    const show = {[t.dataset.key]: t.checked};
    // A team screen with no team, or a message with no words, shows nothing --
    // ask for the missing piece straight away.
    if (t.checked && t.dataset.key === 'team' && !S.wall.settings.team) {
      pickTeam('', team => wallSave({show, team}));
      wallSave({show});
    } else wallSave({show});
  }
  if (ch === 'wall-msg') wallSave({message: t.value}, 'Message saved');
  if (ch === 'replay') act(POST('/api/replay/' + encodeURIComponent(t.value)));
  if (ch === 'plctx') act(POST('/api/bets/parlay-context', {enabled: t.checked}));
  if (ch === 'starting') act(POST(`/api/fantasy/players/${t.dataset.id}/starting`));
  if (ch === 'sel') { t.checked ? selected.add(t.dataset.id) : selected.delete(t.dataset.id); render(); }
  if (t.type === 'range' || t.dataset.num) {
    dragging = false;
    let v = parseFloat(t.value);
    if (isNaN(v)) { t.value = t.closest('.slide').querySelector('input[type="range"]').value; return; }
    v = Math.min(+t.max, Math.max(+t.min, v));
    t.value = v;
    const pair = t.closest('.slide');
    if (pair) pair.querySelectorAll('input').forEach(i => { if (i !== t) { i.value = v; if (i.type === 'range') fillRange(i); } });
    if (t.dataset.set) save({[t.dataset.set]: v});
    if (t.dataset.plpage) act(POST('/api/bets/parlay-context', {page_seconds: v}));
    if (t.dataset.dur) {
      const url = t.dataset.dur === 'bet' ? '/api/bets/styles' : '/api/fantasy/styles';
      act(POST(url, {durations: {[t.dataset.cat]: v}}));
    }
  }
});
document.addEventListener('input', e => {
  const t = e.target;
  if (t.type !== 'range') return;
  dragging = true;
  fillRange(t);
  const box = t.closest('.slide') && t.closest('.slide').querySelector('.num-in');
  if (box) box.value = t.value;
});
document.addEventListener('keydown', e => {
  // Return in a number box applies it, like the slider letting go.
  if (e.key === 'Enter' && e.target.classList && e.target.classList.contains('num-in')) e.target.blur();
});
['pointerup', 'pointercancel'].forEach(ev => document.addEventListener(ev, () => {
  // A drag that ends without a value change still has to release the guard.
  setTimeout(() => { if (!$('.overlay .ghost')) dragging = false; }, 0);
}));

/* =====================================================================
   render + poll
   ===================================================================== */
function render(force) {
  if (!S) return;
  // First-time setup covers everything until it's finished -- see setup.js.
  if (typeof setupHook === 'function' && setupHook(S)) return;
  if (force) $$('main > section').forEach(s => { s._key = null; });
  const sub = $('#brand-sub');
  if (sub) sub.textContent = S.lifestyle_mode ? 'Showing the wall' : 'Showing sports';
  ({now: renderNow, wall: renderWall, sports: renderSports, picks: renderPicks, settings: renderSettings})[tab](S);
}

let offline = false;
let stateSeq = 0, appliedSeq = 0;
// How many state requests are still waiting on the panel. The timed refresh
// below skips a turn while one is out: on a busy Pi a slow answer used to
// have the next two queued behind it, each making the others slower.
let inFlight = 0;

async function refresh() {
  const mine = ++stateSeq;
  inFlight++;
  // A phone that loses the panel (it's restarting, or the phone changed
  // networks) can sit on a request for a minute; give up well before that.
  const ctl = typeof AbortController === 'function' ? new AbortController() : null;
  const timer = ctl && setTimeout(() => ctl.abort(), 8000);
  try {
    const r = await fetch('/api/state', {cache: 'no-store', signal: ctl ? ctl.signal : undefined});
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const data = await r.json();
    if (mine < appliedSeq) return;   // an answer that started earlier than the one on show
    appliedSeq = mine;
    S = data;
    if (offline) { offline = false; toast('Back online'); }
    render();
  } catch (e) {
    if (!offline) { offline = true; toast("Can't reach the SportsBug. Is this phone on the same Wi-Fi?"); }
  } finally {
    clearTimeout(timer);
    inFlight--;
  }
}

applyTheme();
try { const t = localStorage.getItem('sportsbug.v2.tab'); if (t) tab = t; } catch (e) { /* private mode */ }
setTab(['now', 'wall', 'sports', 'picks', 'settings'].includes(tab) ? tab : 'now');
refresh();
setInterval(() => { if (!document.hidden && !inFlight) refresh(); }, 2000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
