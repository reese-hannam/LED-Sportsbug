/* First-time setup, and the Device section of Settings.

   Loaded after app.js and uses its helpers ($, esc, GET, POST, act, save,
   toast, sheet, row, sw, sliderRow, FMT, ICON, SPORT, favSheet, ACTIONS).

   The wizard covers the app until the owner finishes it once. It's built to
   survive the phone changing networks halfway through: the Wi-Fi step is
   usually done on the panel's own SportsBug Setup hotspot, and joining the home
   network kicks the phone off it. When the owner comes back on the home
   network, the wizard simply carries on from the step after Wi-Fi, because
   which steps are needed is worked out from the panel's state each time --
   not remembered on a phone that was just disconnected. */

let DEV = null;            // /api/device, refreshed while it matters
let devTimer = null;

async function loadDevice() {
  const before = DEV;
  try {
    const r = await fetch('/api/device', {cache: 'no-store'});
    if (r.ok) DEV = await r.json();
  } catch (e) { /* panel restarting, or offline -- keep what we had */ }
  // An update landed while this page was open (or restarting): the panel is
  // running new code, so this page should be too.
  const was = before && before.version && before.version.commit;
  const now = DEV && DEV.version && DEV.version.commit;
  if (was && now && was !== now) location.reload();
  return DEV;
}

/* ---------------------------------------------------------------------
   WIZARD
   --------------------------------------------------------------------- */
// `at` is the step by NAME: the Wi-Fi step comes and goes as the panel goes
// online and offline, so a position in the list would jump to another step.
const SETUP = {el: null, at: 'welcome', step: 0, nets: null, scanning: false, picked: null, joining: null,
               joinPrev: null, tz: null, dismissed: false, later: false};

function resetSetup() {
  Object.assign(SETUP, {at: 'welcome', step: 0, nets: null, scanning: false, picked: null, joining: null,
                        joinPrev: null, tz: null, dismissed: false});
}

const COMMON_TZ = [
  ['America/New_York', 'Eastern'], ['America/Chicago', 'Central'], ['America/Denver', 'Mountain'],
  ['America/Phoenix', 'Arizona'], ['America/Los_Angeles', 'Pacific'], ['America/Anchorage', 'Alaska'],
  ['Pacific/Honolulu', 'Hawaii']];

function phoneTimezone() {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || null; } catch (e) { return null; }
}

// Already set up, but the panel has lost its Wi-Fi -- a new router, a move, a
// changed password. Anyone on the SportsBug Setup network is there to fix
// exactly that, so the page opens straight onto picking a network instead of
// leaving them to find Settings -> Wi-Fi in the regular app.
function reconnecting(s) {
  return !!(s && DEV && DEV.setup_done !== false);
}

function setupNeeded(s) {
  if (!s || !DEV) return false;
  if (DEV.setup_done === false) return !SETUP.dismissed;
  const net = s.network || {};
  if (!net.hotspot) SETUP.later = false;   // next time it's back on the setup network, ask again
  // Stay up through a join (the "rejoin your Wi-Fi" instructions) until the
  // panel is back online.
  return !SETUP.later && (!!net.hotspot || (!!SETUP.joining && !net.online));
}

function setupSteps(s) {
  const net = s.network || {};
  if (reconnecting(s)) return ['wifi'];
  const steps = ['welcome'];
  // Wi-Fi first only while the panel is NOT online -- once it is, the phone
  // reaching this page over the home network is proof enough.
  if (net.supported && !net.online) steps.push('wifi');
  steps.push('time', 'sports', 'display', 'done');
  return steps;
}

function showSetup(s) {
  if (!SETUP.el) {
    SETUP.el = document.createElement('div');
    SETUP.el.className = 'setup';
    SETUP.el.setAttribute('role', 'dialog');
    SETUP.el.setAttribute('aria-modal', 'true');
    SETUP.el.setAttribute('aria-label', 'Set up your SportsBug');
    document.body.append(SETUP.el);
    SETUP.el.addEventListener('click', setupClick);
    SETUP.el.addEventListener('change', setupChange);
    SETUP.el.addEventListener('keydown', e => {
      if (e.key === 'Enter' && e.target.matches('#su-pass, #su-ssid')) $('[data-su="join"]', SETUP.el).click();
    });
    document.body.classList.add('in-setup');
    // Back from joining the home network: the Wi-Fi part is done, so pick up
    // where it left off rather than at the welcome screen.
    if (SETUP.at === 'welcome' && (s.network || {}).just_joined) SETUP.at = 'time';
    drawSetup(s);
    enterStep();   // opening straight onto Wi-Fi: start the scan now
    return;
  }
  drawSetup(s);
}

function hideSetup() {
  if (SETUP.el) SETUP.el.remove();
  SETUP.el = null;
  setupKey = '';   // a new overlay starts empty, so it must draw even if nothing changed
  document.body.classList.remove('in-setup');
}

let setupKey = '';
function drawSetup(s, force) {
  const steps = setupSteps(s);
  const net = s.network || {};
  if (!steps.includes(SETUP.at)) SETUP.at = SETUP.at === 'wifi' ? 'time' : steps[0];
  SETUP.step = steps.indexOf(SETUP.at);
  const name = SETUP.at;
  // A join this page started has an outcome: the panel recorded a new result
  // (and, if it failed, put the hotspot back up so this page is reachable).
  const lj = net.last_join;
  if (SETUP.joining && !net.joining && lj && lj.ssid === SETUP.joining && lj.at !== SETUP.joinPrev && !lj.ok) {
    SETUP.joining = null;
  }
  if (name === 'time' && !SETUP.tz) SETUP.tz = phoneTimezone() || (DEV && DEV.timezone) || 'UTC';
  // Redraw only when something on THIS step changed: the app polls every two
  // seconds, and redrawing would wipe a half-typed password.
  const key = JSON.stringify([name, SETUP.step, steps.length, SETUP.nets, SETUP.scanning, SETUP.picked,
    SETUP.joining, name === 'wifi' ? [net.hotspot, net.online, net.joining, net.last_join] : null,
    name === 'sports' ? [s.active_sports, s.all_favorites] : null,
    name === 'display' ? [s.lifestyle_mode] : null, SETUP.tz]);
  if (!force && (key === setupKey || busy(SETUP.el))) return;
  setupKey = key;
  // Whatever was typed survives a redraw.
  const kept = $$('input[id], select[id]', SETUP.el).map(f => [f.id, f.value, f.checked]);
  const dots = steps.length < 2 ? '' :
    steps.map((_, i) => `<i class="${i === SETUP.step ? 'on' : i < SETUP.step ? 'done' : ''}"></i>`).join('');
  const body = STEP[name](s);
  SETUP.el.innerHTML = `<div class="setup-card">
      <div class="setup-dots" aria-hidden="true">${dots}</div>
      ${body}
    </div>`;
  kept.forEach(([id, value, checked]) => {
    const f = $('#' + id, SETUP.el);
    if (!f || f.tagName === 'SELECT') return;
    if (f.type === 'checkbox') f.checked = checked; else f.value = value;
  });
  const show = $('#su-show', SETUP.el), pass = $('#su-pass', SETUP.el);
  if (show && pass) pass.type = show.checked ? 'text' : 'password';
  hydrate(SETUP.el);
}

const nav = (back, next, nextLabel = 'Continue', nextAttrs = '') => `<div class="setup-nav">
    ${back ? '<button class="btn quiet" data-su="back">Back</button>' : '<span></span>'}
    ${next ? `<button class="btn primary" data-su="next" ${nextAttrs}>${nextLabel}</button>` : ''}</div>`;

const STEP = {
  welcome: () => `
    <div class="setup-hero">${ICON_SETUP.panel}</div>
    <h1>Welcome to your SportsBug</h1>
    <p>Let's get it connected and showing your teams. This takes about two minutes.</p>
    ${nav(false, true, 'Get started')}`,

  wifi: s => {
    const net = s.network || {};
    const lj = net.last_join;
    if (SETUP.joining) {
      return `<div class="setup-hero">${ICON_SETUP.wifi}</div>
        <h1>Joining ${esc(SETUP.joining)}…</h1>
        <p>Your phone will now drop off the SportsBug Setup network. That's expected.</p>
        <ol class="setup-list">
          <li>Open your phone's Wi-Fi settings and join <b>${esc(SETUP.joining)}</b> again.</li>
          <li>${reconnecting(s) ? 'To change settings, open' : 'Come back to this page at'} <b>http://sportsbug.local</b>${reconnecting(s) ? '. The panel goes back to scores by itself.' : ' to finish setup.'}</li>
          <li>If that address doesn't open, use the address shown on the panel.</li>
        </ol>
        <p class="setup-note">If the panel says NOT JOINED, rejoin <b>SportsBug Setup</b> (no password) and try again.</p>
        <div class="setup-nav"><button class="btn quiet" data-su="rejoin">Try again</button><span></span></div>`;
    }
    if (SETUP.picked) {
      const p = SETUP.picked;
      return `<h1>${p.manual ? 'Other network' : esc(p.ssid)}</h1>
        <div class="group">
          ${p.manual ? `<div class="row"><input class="field" id="su-ssid" placeholder="Network name" maxlength="32" autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false"></div>` : ''}
          ${p.secured ? `<div class="row"><input class="field" id="su-pass" type="password" placeholder="${p.manual ? 'Wi-Fi password (if it has one)' : 'Wi-Fi password'}" autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false"></div>
          <div class="row setup-show"><span class="label">Show password</span>${sw(false, 'id="su-show" data-su-show="1" aria-label="Show password"')}</div>` : ''}
        </div>
        <p class="setup-note">Passwords are case-sensitive. The SportsBug works with 2.4 GHz Wi-Fi, which almost every home router provides. If your router is set to WPA3 only, switch it to WPA2/WPA3.</p>
        <div class="setup-nav"><button class="btn quiet" data-su="unpick">Back</button>
          <button class="btn primary" data-su="join">Join</button></div>`;
    }
    const failed = lj && lj.ok === false;
    const nets = SETUP.nets;
    const again = reconnecting(s);
    return `${again ? `<div class="setup-hero">${ICON_SETUP.wifi}</div>` : ''}<h1>Connect to Wi-Fi</h1>
      <p>${again ? 'Your SportsBug isn\u2019t connected to Wi-Fi. Pick your network to get scores back.'
        : 'Pick your home network so the SportsBug can get live scores.'}</p>
      ${failed ? `<div class="setup-alert">${esc(lj.detail || `Couldn't join ${lj.ssid}.`)}</div>` : ''}
      <div class="group">
        ${nets === null ? `<div class="row"><div class="label">Looking for networks…</div></div>` : ''}
        ${(nets || []).map((n, i) => `<button class="row" data-su="pick" data-i="${i}"><div class="label">${esc(n.ssid)}
          <small>${n.secured ? 'Secured' : 'Open'} · ${signalWord(n.signal)}</small></div>${ICON.chev}</button>`).join('')}
        ${nets && !nets.length ? `<div class="row"><div class="label">No networks found<small>Move the SportsBug closer to your router, then scan again.</small></div></div>` : ''}
        <button class="row" data-su="manual"><div class="label">Other network…<small>For a hidden network, or one not listed</small></div></button>
      </div>
      <div class="setup-nav">${again ? '<button class="btn quiet" data-su="later">Not now</button>'
          : '<button class="btn quiet" data-su="back">Back</button>'}
        <button class="btn" data-su="scan" ${SETUP.scanning ? 'disabled' : ''}>${SETUP.scanning ? 'Scanning…' : 'Scan again'}</button></div>`;
  },

  time: () => {
    const phone = phoneTimezone();
    const current = (DEV && DEV.timezone) || 'UTC';
    const opts = [...COMMON_TZ];
    [phone, current, SETUP.tz].forEach(z => { if (z && !opts.some(o => o[0] === z)) opts.unshift([z, z.replace(/_/g, ' ')]); });
    return `<div class="setup-hero">${ICON_SETUP.clock}</div>
      <h1>Time zone and weather</h1>
      <p>Game times and the clock use this time zone.</p>
      <div class="group">
        <div class="row"><div class="label">Time zone${SETUP.tz === phone ? '<small>Matches this phone</small>' : ''}</div>
          <select class="field select" id="su-tz">${opts.map(([z, label]) =>
            `<option value="${esc(z)}" ${z === SETUP.tz ? 'selected' : ''}>${esc(label)}</option>`).join('')}</select></div>
        <div class="row"><input class="field" id="su-loc" placeholder="City or ZIP code for weather (optional)" maxlength="100" autocomplete="postal-code"></div>
      </div>
      ${nav(true, true)}`;
  },

  sports: s => {
    const active = s.active_sports || [];
    const favs = s.all_favorites || {};
    return `<h1>Your sports and teams</h1>
      <p>Turn on the sports you follow, then pick your favorite teams. Their scores get priority, and they can flash an alert when they score.</p>
      <div class="group">
        ${['nfl', 'cfb', 'nba', 'mlb'].map(sp => row(`${SPORT[sp]}<small>${(favs[sp] || []).length ? esc((favs[sp] || []).join(', ')) : 'No favorites yet'}</small>`,
          `${active.includes(sp) ? `<button class="btn small" data-su="fav" data-sport="${sp}">Teams</button>` : ''}
           ${sw(active.includes(sp), `data-su-sport="${sp}"`)}`)).join('')}
      </div>
      ${nav(true, true, 'Continue', active.length ? '' : 'disabled')}
      ${active.length ? '' : '<p class="setup-note">Turn on at least one sport.</p>'}`;
  },

  display: s => `
    <h1>What should it show?</h1>
    <p>You can switch any time from the app.</p>
    <div class="setup-choice">
      <button class="choice ${!s.lifestyle_mode ? 'on' : ''}" data-su="mode" data-v="sports">${ICON_SETUP.score}
        <b>Sports</b><small>Live scores, schedules and final scores</small></button>
      <button class="choice ${s.lifestyle_mode ? 'on' : ''}" data-su="mode" data-v="wall">${ICON_SETUP.panel}
        <b>Wall</b><small>Clock, weather and calendar, with alerts when your team scores</small></button>
    </div>
    <div class="group">${sliderRow('Brightness', s.brightness, FMT.pct, 5, 100, 5, 'data-set="brightness"')}</div>
    ${nav(true, true)}`,

  done: () => `
    <div class="setup-hero">${ICON_SETUP.check}</div>
    <h1>You're all set</h1>
    <p>Your SportsBug will now show your games. A few tips:</p>
    <ul class="setup-list">
      <li><b>Add this page to your home screen</b> so it opens like an app. On iPhone, tap Share, then Add to Home Screen. On Android, tap the menu, then Add to Home screen.</li>
      <li>You can always reach it at <b>http://sportsbug.local</b> while you're on the same Wi-Fi.</li>
      <li>If you're ever told a fix is ready, open <b>Settings</b> and tap <b>Check now</b>.</li>
    </ul>
    ${nav(true, true, 'Finish')}`,
};

function signalWord(n) {
  return n >= 70 ? 'Strong signal' : n >= 40 ? 'Good signal' : 'Weak signal';
}

async function setupScan() {
  SETUP.scanning = true; if (SETUP.el) drawSetup(S);
  try { SETUP.nets = (await GET('/api/wifi/scan')).networks || []; } catch (e) { SETUP.nets = SETUP.nets || []; }
  SETUP.scanning = false; if (SETUP.el) drawSetup(S);
}

async function setupClick(e) {
  const b = e.target.closest('[data-su]');
  if (!b || b.disabled) return;
  const steps = setupSteps(S);
  const name = SETUP.at;
  const go = d => {
    const i = Math.max(0, Math.min(steps.length - 1, steps.indexOf(name) + d));
    SETUP.at = steps[i]; SETUP.picked = null;
    drawSetup(S, true); SETUP.el.scrollTop = 0; enterStep();
  };
  switch (b.dataset.su) {
    case 'back': return go(-1);
    case 'next':
      if (name === 'time') return setupSaveTime(b).then(ok => ok && go(1));
      if (name === 'done') return setupFinish(b);
      return go(1);
    case 'scan': return setupScan();
    case 'pick': SETUP.picked = (SETUP.nets || [])[+b.dataset.i] || null; return drawSetup(S, true);
    case 'manual': SETUP.picked = {ssid: '', secured: true, manual: true}; return drawSetup(S, true);
    case 'unpick': SETUP.picked = null; return drawSetup(S, true);
    case 'join': return setupJoin(b);
    case 'rejoin': SETUP.joining = null; return drawSetup(S, true);
    case 'later': SETUP.later = true; hideSetup(); return render(true);
    case 'fav': return favSheet(b.dataset.sport);
    case 'mode': return save({lifestyle_mode: b.dataset.v === 'wall'});
  }
}

async function setupChange(e) {
  const t = e.target;
  if (t.dataset.suShow) { const f = $('#su-pass', SETUP.el); if (f) f.type = t.checked ? 'text' : 'password'; }
  if (t.dataset.suSport) await act(POST('/api/sports/' + encodeURIComponent(t.dataset.suSport)));
  if (t.id === 'su-tz') SETUP.tz = t.value;
}

function enterStep() {
  if (SETUP.at === 'wifi' && SETUP.nets === null && !SETUP.scanning) setupScan();
}

async function setupJoin(b) {
  const p = SETUP.picked;
  if (!p) return;
  const ssid = p.manual ? (($('#su-ssid', SETUP.el) || {}).value || '').trim() : p.ssid;
  const pass = p.secured ? ($('#su-pass', SETUP.el) || {}).value || '' : '';
  if (!ssid) return toast('Enter the network name');
  if (p.secured && (!p.manual || pass) && (pass.length < 8 || pass.length > 63)) {
    return toast('Wi-Fi passwords are 8 to 63 characters');
  }
  b.disabled = true;
  // The panel's last join result before this one, so the outcome of THIS
  // join can be told apart from an old failure still on show.
  const lj = (S.network || {}).last_join;
  SETUP.joinPrev = lj ? lj.at : null;
  try {
    await POST('/api/wifi/connect', {ssid, password: pass || null});
  } catch (e) {
    // A dropped connection is expected: the hotspot goes down to make the
    // switch, often before the reply gets out. A real refusal from the panel
    // has already been toasted -- stay here so it can be fixed.
    if (!(e instanceof TypeError)) { b.disabled = false; return; }
  }
  SETUP.joining = ssid;
  SETUP.picked = null;
  drawSetup(S, true);
}

async function setupSaveTime(b) {
  b.disabled = true;
  const tz = ($('#su-tz', SETUP.el) || {}).value;
  const loc = (($('#su-loc', SETUP.el) || {}).value || '').trim();
  try {
    if (tz && DEV && tz !== DEV.timezone && DEV.can_set_timezone) {
      await POST('/api/device/timezone', {tz});
      await loadDevice();
    }
    if (loc) {
      // A place it can't find is toasted by POST; setup carries on, and it
      // can be fixed later under Wall.
      try { await POST('/api/weather/location', {location: loc}); } catch (e) { /* toasted */ }
    }
    return true;
  } catch (e) {
    b.disabled = false;  // already toasted by POST
    return false;
  }
}

async function setupFinish(b) {
  b.disabled = true;
  try {
    await POST('/api/setup/done', {done: true});
    // Known done now, even if the refresh below can't get through.
    DEV = {...DEV, setup_done: true};
    await loadDevice();
    hideSetup();
    resetSetup();
    if (typeof setTab === 'function') setTab('now');
    toast('Setup complete');
  } catch (e) { b.disabled = false; }
}

const ICON_SETUP = {
  panel: I('<rect x="2.5" y="5" width="19" height="11" rx="2"/><path d="M8 20h8M12 16v4"/>', 'class="hero-ic"'),
  wifi: I('<path d="M2 9a15 15 0 0 1 20 0M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0"/><circle cx="12" cy="19.5" r=".8" fill="currentColor"/>', 'class="hero-ic"'),
  clock: I('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>', 'class="hero-ic"'),
  check: I('<circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.7 2.7L16 9.8"/>', 'class="hero-ic"'),
  score: I('<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M8 10v4M16 10v4M12 9v.01M12 15v.01"/>', 'class="hero-ic"'),
};

/* ---------------------------------------------------------------------
   SETTINGS > DEVICE
   --------------------------------------------------------------------- */
function deviceSection() {
  if (!DEV) return '<h2>Device</h2><div class="group"><div class="row"><div class="label">Loading…</div></div></div>';
  const u = DEV.update || {};
  const v = DEV.version || {};
  const p = DEV.power || {};
  let updRow;
  if (u.installing) {
    updRow = row(`Installing update<small>${esc(u.step || 'Working')}… Don't unplug the SportsBug.</small>`, '<span class="spinner"></span>');
  } else if (u.available) {
    const notes = (u.notes || []).slice(0, 5).map(n => `<li>${esc(n)}</li>`).join('');
    updRow = `<div class="row"><div class="label">Update available
        <small>${u.behind > 1 ? `${u.behind} changes` : 'One change'}. Takes a minute or two; the panel restarts once.</small>
        ${notes ? `<ul class="notes">${notes}</ul>` : ''}</div>
        ${u.can_install ? '<button class="btn primary small" data-act="update-install">Install</button>' : ''}</div>`;
  } else {
    const when = u.checked_at ? `Checked ${new Date(u.checked_at * 1000).toLocaleString([], {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'})}` : 'Not checked yet';
    const head = u.error ? 'Couldn’t check for updates' : u.checked_at ? 'Software is up to date' : 'Check for updates';
    updRow = row(`${head}<small>${esc(u.error || (u.checked_at ? when : 'Only needed if you’ve been told a fix is ready'))}</small>`,
      `<button class="btn small" data-act="update-check" ${u.checking ? 'disabled' : ''}>${u.checking ? 'Checking…' : 'Check now'}</button>`);
  }
  const last = u.last_result;
  const lastNote = last && last.ok === false ? `<div class="setup-alert">${esc(last.message || 'The last update was undone.')}</div>` : '';
  const powerBad = p.known && (p.under_voltage_now || p.under_voltage_since_boot);
  return `
    <h2>Software update</h2>
    ${lastNote}
    <div class="group">${updRow}</div>

    <h2>Device</h2>
    <div class="group">
      ${row('Time zone', `<select class="field select compact" data-act-change="tz">${[...COMMON_TZ, ...(COMMON_TZ.some(o => o[0] === DEV.timezone) ? [] : [[DEV.timezone, DEV.timezone]])]
        .map(([z, label]) => `<option value="${esc(z)}" ${z === DEV.timezone ? 'selected' : ''}>${esc(label)}</option>`).join('')}</select>`)}
      ${powerBad ? row(`<span class="danger">Power problem detected</span><small>The power supply dipped below what the SportsBug needs. Use the supply it came with, plugged straight into the wall, and make sure the plug is pushed all the way in.</small>`, '') : ''}
      <button class="row" data-act="setup-again"><div class="label">Run setup again</div>${ICON.chev}</button>
      ${DEV.can_restart ? `<button class="row" data-act="device-restart"><div class="label">Restart the SportsBug</div></button>
      <button class="row" data-act="device-reset"><div class="label danger">Reset all settings<small>Keeps your Wi-Fi</small></div></button>` : ''}
    </div>

    <h2>About</h2>
    <div class="group">
      ${row('Version', `<span class="value">${esc(v.label || 'unknown')}</span>`)}
      ${DEV.temp_c != null ? row('Temperature', `<span class="value">${S && S.weather_units === 'c'
        ? Math.round(DEV.temp_c) + '°C' : Math.round(DEV.temp_c * 9 / 5 + 32) + '°F'}</span>`) : ''}
      ${S && S.network && S.network.ip ? row('Address', `<span class="value">${esc(S.network.ip)}</span>`) : ''}
    </div>`;
}

function deviceKey() {
  return JSON.stringify(DEV);
}

let restarting = false;
async function waitForRestart(msg) {
  if (restarting) return;
  restarting = true;
  const t0 = Date.now();
  const wait = ms => new Promise(r => setTimeout(r, ms));
  // The toast is re-shown while waiting, so there's always something on
  // screen saying what's going on.
  for (let i = 0; i < 3; i++) { toast(msg); await wait(2000); }
  while (Date.now() - t0 < 240000) {
    toast(msg);
    try { const r = await fetch('/api/device', {cache: 'no-store'}); if (r.ok) { location.reload(); return; } } catch (e) { /* still down */ }
    await wait(2000);
  }
  restarting = false;
  toast("The SportsBug hasn't come back yet. Check that it's plugged in, then reload this page.");
}

Object.assign(ACTIONS, {
  'update-check': async () => {
    if (!DEV) return;
    DEV.update = {...DEV.update, checking: true}; render(true);
    try { DEV.update = await POST('/api/update/check'); } catch (e) { DEV.update = {...DEV.update, checking: false}; }
    render(true);
  },
  'update-install': () => actionSheet('Install the update now? The panel restarts once.', [
    {label: 'Install update', run: async () => {
      try { await POST('/api/update/install'); } catch (e) { return; }
      pollUpdate();
    }}]),
  'setup-again': async () => {
    try { await POST('/api/setup/done', {done: false}); } catch (e) { return; }
    resetSetup();
    DEV = {...DEV, setup_done: false};
    await loadDevice(); render(true);
  },
  'device-restart': () => actionSheet('Restart the SportsBug?', [
    {label: 'Restart', run: async () => {
      try { await POST('/api/device/restart'); } catch (e) { return; }
      waitForRestart('Restarting…');
    }}]),
  'device-reset': () => actionSheet('Reset every setting to how it came? Your teams, bets and wall settings are erased. Wi-Fi stays connected.', [
    {label: 'Reset all settings', danger: true, run: async () => {
      try { await POST('/api/device/reset'); } catch (e) { return; }
      waitForRestart('Resetting…');
    }}]),
});

document.addEventListener('change', async e => {
  if (e.target.dataset.actChange !== 'tz') return;
  e.target.blur();   // so the repaint below isn't held off by the focused select
  try { await POST('/api/device/timezone', {tz: e.target.value}); toast('Time zone saved'); }
  catch (err) { /* toasted */ }
  await loadDevice(); render(true);
});

async function pollUpdate() {
  // While installing, watch progress; when the service exits to restart,
  // the requests fail, then the page reloads into the new version. Plain
  // fetch rather than GET: a failed poll here is expected, not worth a toast.
  let sawRestart = false, misses = 0;
  for (let i = 0; i < 450; i++) {
    try {
      const r = await fetch('/api/update', {cache: 'no-store'});
      if (!r.ok) throw new Error(String(r.status));
      DEV = {...DEV, update: await r.json()};
      misses = 0;
      render(true);
      if (!DEV.update.installing) { if (DEV.update.error) toast(DEV.update.error); return; }
      if (DEV.update.step === 'Restarting') sawRestart = true;
    } catch (e) {
      if (sawRestart || ++misses > 3) return waitForRestart('Restarting into the new version…');
    }
    await new Promise(r => setTimeout(r, 2000));
  }
}

/* ---------------------------------------------------------------------
   hooks into app.js
   --------------------------------------------------------------------- */
function setupHook(s) {
  if (setupNeeded(s)) { showSetup(s); return true; }
  if (SETUP.el) hideSetup();
  return false;
}

loadDevice().then(() => { if (S) render(true); });
// The device info changes rarely; refresh it slowly, faster on Settings.
devTimer = setInterval(() => {
  if (document.hidden) return;
  if (tab === 'settings' || setupNeeded(S)) loadDevice().then(() => render());
}, 15000);
