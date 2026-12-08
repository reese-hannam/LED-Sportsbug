/* Settings > Device: time zone, restart, power and temperature.

   Loaded after app.js and uses its helpers ($, esc, POST, toast, row, render,
   actionSheet, ACTIONS, S, tab). app.js draws deviceSection() into Settings
   and redraws when deviceKey() changes. */

let DEV = null;            // /api/device, refreshed while Settings is open

const COMMON_TZ = [
  ['America/New_York', 'Eastern'], ['America/Chicago', 'Central'], ['America/Denver', 'Mountain'],
  ['America/Phoenix', 'Arizona'], ['America/Los_Angeles', 'Pacific'], ['America/Anchorage', 'Alaska'],
  ['Pacific/Honolulu', 'Hawaii']];

async function loadDevice() {
  try {
    const r = await fetch('/api/device', {cache: 'no-store'});
    if (r.ok) DEV = await r.json();
  } catch (e) { /* panel restarting, or offline -- keep what we had */ }
  return DEV;
}

function deviceSection() {
  if (!DEV) return '<h2>Device</h2><div class="group"><div class="row"><div class="label">Loading…</div></div></div>';
  const p = DEV.power || {};
  const powerBad = p.known && (p.under_voltage_now || p.under_voltage_since_boot);
  const zones = [...COMMON_TZ, ...(COMMON_TZ.some(o => o[0] === DEV.timezone) ? [] : [[DEV.timezone, DEV.timezone]])];
  return `
    <h2>Device</h2>
    <div class="group">
      ${DEV.can_set_timezone ? row('Time zone', `<select class="field select compact" data-act-change="tz">${zones
        .map(([z, label]) => `<option value="${esc(z)}" ${z === DEV.timezone ? 'selected' : ''}>${esc(label)}</option>`).join('')}</select>`)
        : row('Time zone', `<span class="value">${esc(DEV.timezone)}</span>`)}
      ${powerBad ? row(`<span class="danger">Power problem detected</span><small>The power supply dipped below what the panel needs. Use a supply that can deliver enough current, plugged straight into the wall.</small>`, '') : ''}
      ${DEV.temp_c != null ? row('Temperature', `<span class="value">${S && S.weather_units === 'c'
        ? Math.round(DEV.temp_c) + '°C' : Math.round(DEV.temp_c * 9 / 5 + 32) + '°F'}</span>`) : ''}
      ${S && S.network && S.network.ip ? row('Address', `<span class="value">${esc(S.network.ip)}</span>`) : ''}
      ${DEV.can_restart ? `<button class="row" data-act="device-restart"><div class="label">Restart the panel</div></button>` : ''}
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
  for (let i = 0; i < 3; i++) { toast(msg); await wait(2000); }
  while (Date.now() - t0 < 240000) {
    toast(msg);
    try { const r = await fetch('/api/device', {cache: 'no-store'}); if (r.ok) { location.reload(); return; } } catch (e) { /* still down */ }
    await wait(2000);
  }
  restarting = false;
  toast("The panel hasn't come back yet. Check that it's plugged in, then reload this page.");
}

Object.assign(ACTIONS, {
  'device-restart': () => actionSheet('Restart the panel?', [
    {label: 'Restart', run: async () => {
      try { await POST('/api/device/restart'); } catch (e) { return; }
      waitForRestart('Restarting…');
    }}]),
});

document.addEventListener('change', async e => {
  if (e.target.dataset.actChange !== 'tz') return;
  e.target.blur();   // so the repaint below isn't held off by the focused select
  try { await POST('/api/device/timezone', {tz: e.target.value}); toast('Time zone saved'); }
  catch (err) { /* toasted */ }
  await loadDevice(); render(true);
});

loadDevice().then(() => { if (S) render(true); });
setInterval(() => {
  if (!document.hidden && tab === 'settings') loadDevice().then(() => render());
}, 15000);
