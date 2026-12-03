// Layover-Pi departure board: renders live state pushed by the Pi (Server-Sent Events).
const $ = s => document.querySelector(s);

// Write text into an element as split-flap tiles; only changed characters flip.
function flaps(el, text, width = text.length) {
  const chars = text.toUpperCase().padEnd(width).slice(0, width).split('');
  while (el.children.length < chars.length) el.append(Object.assign(document.createElement('span'), { className: 'flap' }));
  while (el.children.length > chars.length) el.lastChild.remove();
  chars.forEach((c, i) => {
    const tile = el.children[i];
    const next = c === ' ' ? ' ' : c;
    if (tile.textContent === next) return;
    tile.textContent = next;
    tile.classList.remove('flip'); void tile.offsetWidth; tile.classList.add('flip');
  });
}

// Card states → board words and colours.
const STATUS = {
  checkin:  ['CHECK-IN', 'amber'],
  boarding: ['BOARDING', 'amber'],
  onboard:  ['ON BOARD', 'green'],
  departed: ['DEPARTED', 'green'],
  delayed:  ['DELAYED',  'red'],
};

const DEST = { photos: 'PHOTOS', drive: 'DRIVE', both: 'PHOTOS + DRIVE' };

// One board row per card. Rows are kept and updated in place, so only characters that change flip.
function row(card, li = $(`#rows .row[data-id="${card.id}"]`)) {
  if (!li) {
    li = Object.assign(document.createElement('li'), { className: 'row', onclick: () => openSheet(card.id) });
    li.dataset.id = card.id;
    li.innerHTML = `<div class="top"><span class="card"></span><span class="status"></span></div>
                    <div class="detail"></div><div class="dest"></div><div class="safe">✓ SAFE TO REMOVE</div>`;
  }
  const [word, colour] = STATUS[card.state] || [card.state, 'amber'];
  flaps(li.querySelector('.card'), card.label);
  flaps(li.querySelector('.status'), word, 8);
  li.querySelector('.status').className = `status ${colour}`;
  li.querySelector('.detail').textContent = card.detail || '';
  li.querySelector('.dest').textContent = `→ ${DEST[card.dest]} · ${card.trip}`;
  li.querySelector('.safe').hidden = card.state !== 'onboard' && card.state !== 'departed';
  return li;
}

let board = { cards: [] };  // the latest state, for the card sheet

function render(s) {
  board = s;
  const rows = $('#rows');
  if (!s.cards.length) {
    if (!rows.querySelector('.none')) {
      const li = Object.assign(document.createElement('li'), { className: 'row none' });
      li.innerHTML = '<div class="top"><span class="muted"></span></div><div class="detail">Plug in an SD card or USB drive</div>';
      flaps(li.querySelector('span'), 'NO FLIGHTS');
      rows.replaceChildren(li);
    }
  } else {
    rows.replaceChildren(...s.cards.map(c => row(c)));
  }
  if (!$('#sheet').hidden) fillSheet();
  const g = s.gate;
  $('#gate').innerHTML = g.home
    ? `<span class="green">● OPEN</span> · ${escape(s.wifi || '')}`
    : `<span class="amber">● CLOSED</span>${s.wifi ? ` · ${escape(s.wifi)} isn't home` : ''}`;
  $('#to-google').innerHTML = escape(
      !g.signed_in ? 'Sign in first (⚙)'
    : !g.total ? 'Nothing yet'
    : !g.waiting ? '✓ All uploaded'
    : g.home && g.rate_mbps ? `${g.done.toLocaleString()} of ${g.total.toLocaleString()} · ${g.rate_mbps} MB/s · ${g.eta}`
    : g.home ? `${g.waiting.toLocaleString()} waiting · starting…`
    : `${g.waiting.toLocaleString()} waiting for home`) + (g.failed ? ` <span class="red">· ${g.failed} failed</span>` : '');
  $('#storage').textContent = `${s.storage_free_gb} GB FREE`;
  $('#phones').textContent = s.phones === 1 ? '1 PHONE' : `${s.phones} PHONES`;
}

const escape = t => t.replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

// Live connection to the Pi. The browser reconnects by itself; we just show when it's lost.
function connect() {
  const es = new EventSource('/api/events');
  es.onmessage = e => { $('#signal').hidden = true; render(JSON.parse(e.data)); };
  es.onerror = () => { $('#signal').hidden = !$('#off').hidden; };  // no "signal lost" once it's powering off
}

// POWER OFF: two taps, so a stray tap doesn't shut it down. Warns if a card is copying or uploads are running.
let powerArmed = 0;
$('#power').onclick = async () => {
  if (Date.now() - powerArmed > 4000) {
    powerArmed = Date.now();
    const copying = board.cards.some(c => c.state === 'checkin' || c.state === 'boarding');
    const uploading = board.gate?.home && board.gate?.waiting > 0 && board.gate?.rate_mbps > 0;
    return toast(copying ? 'A card is still copying. Tap ⏻ again to power off anyway.'
               : uploading ? 'Uploads are running. Tap ⏻ again to power off anyway.'
               : 'Tap ⏻ again to power off.');
  }
  const r = await fetch('/api/poweroff', { method: 'POST' }).catch(() => null);
  if (!r?.ok) return toast("Couldn't power off. Try again.");
  $('#toast').hidden = true;
  $('#off').hidden = false;
  document.querySelectorAll('#off [data-flap]').forEach(el => flaps(el, el.dataset.flap, +el.dataset.w));
};

// Views: one page, switched by the URL hash, so moving around is instant.
// #departures, #arrivals, #settings, and #photo/<id> (the viewer, over Arrivals).
function show() {
  const [view, id] = (location.hash.slice(1) || 'departures').split('/');
  const page = view === 'photo' ? 'arrivals' : view;
  document.querySelectorAll('.view').forEach(v => v.hidden = v.id !== page);
  document.querySelectorAll('.actions [data-for]').forEach(b => b.hidden = !b.dataset.for.split(' ').includes(page));
  if (view === 'settings') {
    loadHotspot();
    loadUploads();
    loadGoogle(id && decodeURIComponent(id));  // #settings/<message> after a Google sign-in
  }
  if (page !== 'arrivals' && selecting) setSelecting(false);
  if (view === 'arrivals' || (view === 'photo' && !photos.length)) loadPhotos().then(() => view === 'photo' && openPhoto(+id));
  else if (view === 'photo') openPhoto(+id);
  $('#viewer').hidden = view !== 'photo';
  document.documentElement.classList.toggle('viewing', view === 'photo');  // locks the page underneath
  if (view !== 'photo') $('#stage').replaceChildren();  // stops a playing video
}

// ---- Arrivals ---------------------------------------------------------------------------------------
let photos = [], card = 'ALL';
const day = d => new Date(d + 'T12:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }).toUpperCase();
const el = (tag, { dataset, ...props } = {}, ...kids) => {
  const e = Object.assign(document.createElement(tag), props);
  Object.assign(e.dataset, dataset);
  e.append(...kids);
  return e;
};

async function loadPhotos() {
  photos = await (await fetch('/api/photos')).json();
  renderGallery();
}

// What the grid and viewer show: the chosen card, or the bin. Binned photos only appear in the bin.
const visible = () => photos.filter(p => card === 'BIN' ? p.binned : !p.binned && (card === 'ALL' || p.card === card));

function renderGallery() {
  const binned = photos.filter(p => p.binned).length;
  const cards = ['ALL', ...new Set(photos.filter(p => !p.binned).map(p => p.card))];
  if (!cards.includes(card) && !(card === 'BIN' && binned)) card = 'ALL';
  const chips = (cards.length > 2 || binned ? cards : []).map(c =>
    el('button', { className: 'chip', textContent: c, ariaPressed: String(c === card), onclick: () => choose(c) }));
  if (binned) chips.push(el('button', { className: 'chip bin', textContent: `BIN · ${binned}`, ariaPressed: String(card === 'BIN'),
                                        onclick: () => choose('BIN') }));
  $('#chips').replaceChildren(...chips);

  const shown = visible();
  const days = Map.groupBy(shown, p => p.day);
  $('#no-photos').hidden = shown.length > 0;
  $('#no-photos').textContent = card === 'BIN' ? 'The bin is empty.' : 'No photos yet. They appear here once a card has been copied.';
  $('#gallery').replaceChildren(...[...days].flatMap(([d, items]) => [
    el('h2', { className: 'day', textContent: `${day(d)} · ${items.length}`,
               onclick: () => selecting && pick(items, !items.every(p => picked.has(p.id))) }),  // tick the whole day
    el('div', { className: 'grid' }, ...items.map(p =>
      el('a', { className: `tile${picked.has(p.id) ? ' picked' : ''}`, href: `#photo/${p.id}`, dataset: { id: p.id },
                onclick: e => { if (selecting) { e.preventDefault(); pick([p], !picked.has(p.id)); } } },
        el('img', { src: `/thumb/${p.id}`, loading: 'lazy', alt: p.name }),
        ...(p.kind === 'photo' ? [] : [el('span', { className: 'badge', textContent: p.kind === 'video' ? '▶' : 'RAW' })])))),
  ]));
}

// ---- Select several and save them to Photos ---------------------------------------------------------
const secure = location.protocol === 'https:';
document.documentElement.classList.toggle('secure', secure);
let selecting = false;
const picked = new Set();
const saveBtn = $('#save-selected');

function setSelecting(on) {
  selecting = on;
  picked.clear();
  document.documentElement.classList.toggle('selecting', on);
  $('#select').textContent = on ? 'CANCEL' : 'SELECT';
  document.querySelectorAll('.tile.picked').forEach(t => t.classList.remove('picked'));
  resetSave();
}

function pick(items, on) {
  for (const p of items) {
    on ? picked.add(p.id) : picked.delete(p.id);
    document.querySelector(`.tile[data-id="${p.id}"]`)?.classList.toggle('picked', on);
  }
  resetSave();
}

function choose(c) {
  card = c;
  if (selecting) setSelecting(false);
  renderGallery();
}

// The bottom bar in select mode: [🗑] [SAVE N TO PHOTOS], or [RESTORE N] inside the bin.
function resetSave() {
  const n = picked.size, inBin = card === 'BIN';
  const binBtn = $('#bin-selected');
  binBtn.disabled = !n;
  binBtn.hidden = inBin;
  binBtn.onclick = () => moveToBin([...picked], true);
  saveBtn.onclick = null;
  saveBtn.disabled = !n;
  if (!n) saveBtn.textContent = 'SELECT PHOTOS';
  else if (inBin) [saveBtn.textContent, saveBtn.onclick] = [`RESTORE ${n}`, () => moveToBin([...picked], false)];
  else if (secure) [saveBtn.textContent, saveBtn.onclick] = [`SAVE ${n} TO PHOTOS`, () => saveToPhotos(saveBtn, [...picked], () => setSelecting(false))];
  else [saveBtn.textContent, saveBtn.onclick] = ['SET UP SAVING FIRST', () => { location.hash = 'setup'; }];
}

// Bin or restore, with an UNDO bar instead of an "are you sure?" question.
async function moveToBin(ids, binned, { undo = true } = {}) {
  const r = await fetch('/api/bin', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                      body: JSON.stringify({ ids, binned }) }).catch(() => null);
  if (!r?.ok) return toast("Couldn't do that. Try again.");
  for (const p of photos) if (ids.includes(p.id)) p.binned = binned;
  if (selecting) setSelecting(false);
  renderGallery();
  const n = ids.length === 1 ? '1 photo' : `${ids.length} photos`;
  if (undo) toast(binned ? `${n} moved to Bin` : `${n} restored`, () => moveToBin(ids, !binned, { undo: false }));
}

let toastTimer;
function toast(text, onUndo) {
  const t = $('#toast');
  t.querySelector('span').textContent = text;
  t.querySelector('button').hidden = !onUndo;
  t.querySelector('button').onclick = () => { t.hidden = true; onUndo(); };
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 5000);
}

// iPhone only opens the share sheet straight from a tap, so it's two taps:
// the first fetches the originals, the second opens "Save N Images".
async function saveToPhotos(btn, ids, done) {
  btn.disabled = true;
  const files = [];
  try {
    for (const id of ids) {
      const p = photos.find(x => x.id === id);
      btn.textContent = `GETTING ${files.length + 1} OF ${ids.length}…`;
      const blob = await (await fetch(`/media/${id}`)).blob();
      const name = p.kind === 'raw' ? p.name.replace(/\.[^.]+$/, '.jpg') : p.name;  // RAW is saved as the camera's JPEG
      files.push(new File([blob], name, { type: blob.type }));
    }
  } catch {
    btn.textContent = "COULDN'T GET THE FILES · TRY AGAIN";
    btn.disabled = false;
    return;
  }
  if (!navigator.canShare?.({ files })) {
    btn.textContent = "THIS BROWSER CAN'T SAVE THESE";
    return;
  }
  btn.disabled = false;
  btn.textContent = files.length === 1 ? 'TAP TO SAVE' : `TAP TO SAVE ${files.length}`;
  btn.onclick = async () => {
    try {
      await navigator.share({ files });
      done?.();
    } catch (e) {
      if (e.name !== 'AbortError') btn.textContent = "COULDN'T SAVE · TRY AGAIN";
    }
  };
}

$('#select').onclick = () => setSelecting(!selecting);

// On plain http: once the phone trusts the Pi's certificate, move to the secure page by itself.
if (!secure) {
  fetch(`https://${location.hostname}/api/ping`)
    .then(r => r.ok && location.replace(`https://${location.hostname}/${location.hash}`))
    .catch(() => {});
}

function openPhoto(id) {
  const list = visible();
  const i = list.findIndex(p => p.id === id);
  const p = list[i];
  if (!p) return location.replace('#arrivals');
  $('#viewer-count').textContent = `${i + 1} / ${list.length}`;
  $('#stage').dataset.prev = list[i - 1]?.id ?? '';
  $('#stage').dataset.next = list[i + 1]?.id ?? '';

  if (p.kind === 'video') {
    $('#stage').replaceChildren(el('video', { src: `/media/${p.id}`, poster: `/thumb/${p.id}`, controls: true, playsInline: true, preload: 'metadata' }));
  } else {
    // Show the thumbnail at once, then swap in the original (that's what "Save to Photos" saves).
    const img = el('img', { src: `/thumb/${p.id}`, alt: p.name });
    const full = new Image();
    full.onload = () => { img.src = full.src; };
    full.src = `/media/${p.id}`;
    $('#stage').replaceChildren(img);
  }

  const actions = [];
  if (secure) {
    const btn = el('button', { className: 'btn primary', textContent: 'SAVE TO PHOTOS' });
    btn.onclick = () => saveToPhotos(btn, [p.id], () => { btn.textContent = 'SAVED ✓'; btn.onclick = null; });
    actions.push(btn);
  } else if (p.kind === 'video') {
    actions.push(el('a', { className: 'btn primary', href: `/media/${p.id}?download=1`, textContent: 'DOWNLOAD VIDEO' }),
                 el('div', { className: 'note', textContent: 'Saves to Files. For one-tap Save to Photos, do the one-time setup in Settings.' }));
  } else {
    actions.push(el('div', { textContent: 'Press and hold the photo → Save to Photos' }));
  }
  if (p.kind === 'raw') actions.push(el('a', { className: 'btn', href: `/media/${p.id}?download=1`, textContent: 'DOWNLOAD RAW FILE' }));
  // Bin or restore, then carry on to the neighbouring photo (or back to the grid if it was the last one).
  const neighbour = list[i + 1]?.id ?? list[i - 1]?.id;
  actions.push(el('button', { className: 'btn', textContent: p.binned ? 'RESTORE' : '🗑 MOVE TO BIN', onclick: async () => {
    await moveToBin([p.id], !p.binned);
    location.replace(neighbour ? `#photo/${neighbour}` : '#arrivals');
  } }));
  $('#viewer-action').replaceChildren(...actions);
  slideIn();
}

$('#viewer-close').onclick = () => location.replace('#arrivals');

// Swipe left/right in the viewer: the photo follows the finger, then slides out and the next slides in.
const stage = $('#stage');
const still = matchMedia('(prefers-reduced-motion: reduce)');
let startX = null, dx = 0, enterFrom = 0;

// On a video, swipes work anywhere except the bottom strip, which belongs to its play bar and scrubber.
const onVideoControls = (e, t) => e.target.tagName === 'VIDEO' && t.clientY > e.target.getBoundingClientRect().bottom - 72;

stage.addEventListener('touchstart', e => {
  const t = e.touches[0];
  startX = e.touches.length === 1 && !onVideoControls(e, t) ? t.clientX : null;
  dx = 0;
  if (startX !== null) stage.firstElementChild.style.transition = 'none';
}, { passive: true });

// Inside the viewer, one-finger moves never scroll the page (no pull-to-refresh); two fingers still zoom.
$('#viewer').addEventListener('touchmove', e => {
  if (e.touches.length === 1 && (startX !== null || e.target.tagName !== 'VIDEO')) e.preventDefault();
  if (startX === null || e.touches.length !== 1) return;
  dx = e.touches[0].clientX - startX;
  const end = (dx < 0 && !stage.dataset.next) || (dx > 0 && !stage.dataset.prev);
  stage.firstElementChild.style.transform = `translateX(${end ? dx / 4 : dx}px)`;  // stretch a little at the ends
}, { passive: false });

stage.addEventListener('touchend', () => {
  if (startX === null) return;
  startX = null;
  const to = dx < -60 ? stage.dataset.next : dx > 60 ? stage.dataset.prev : '';
  const media = stage.firstElementChild;
  media.style.transition = 'transform .18s ease-out';
  if (!to) return void (media.style.transform = '');  // not far enough: spring back
  media.style.transform = `translateX(${dx < 0 ? -100 : 100}vw)`;
  enterFrom = dx < 0 ? 1 : -1;
  setTimeout(() => location.replace(`#photo/${to}`), still.matches ? 0 : 160);
});

// Called after a new photo is put on the stage: slide it in from the side it came from.
function slideIn() {
  const media = stage.firstElementChild;
  if (!enterFrom || still.matches || !media) return void (enterFrom = 0);
  media.style.transition = 'none';
  media.style.transform = `translateX(${enterFrom * 30}vw)`;
  media.style.opacity = '0';
  requestAnimationFrame(() => requestAnimationFrame(() => {
    media.style.transition = 'transform .2s ease-out, opacity .2s ease-out';
    media.style.transform = '';
    media.style.opacity = '';
  }));
  enterFrom = 0;
}

// Settings → Uploads (trip + destination) and Home Wi-Fi.
const post = (url, body) => fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  .then(async r => r.ok ? r.json() : Promise.reject((await r.json().catch(() => ({}))).detail || "Couldn't save. Try again."));

function showUploads(u) {
  const form = $('#uploads');
  if (document.activeElement !== form.trip) form.trip.value = u.trip;
  $('#trip-chips').replaceChildren(...u.trips.filter(t => t !== u.trip).map(t =>
    el('button', { type: 'button', className: 'chip', textContent: t, onclick: () => post('/api/uploads', { trip: t }).then(showUploads) })));
  form.querySelectorAll('[data-dest]').forEach(b => b.ariaPressed = String(b.dataset.dest === u.dest));
  $('#dest-note').textContent = u.dest === 'both' ? 'Both uses your Google storage twice.' : '';

  $('#home-list').replaceChildren(...u.home.map(ssid => el('li', {}, el('span', { textContent: ssid }),
    el('button', { className: 'chip', textContent: 'REMOVE', onclick: () => post('/api/home', { ssid, add: false }).then(showUploads) }))));
  const add = $('#add-home');
  add.hidden = !u.wifi || u.home.includes(u.wifi);
  add.textContent = `USE "${u.wifi}" AS HOME`;
  add.onclick = () => post('/api/home', { ssid: u.wifi, add: true }).then(showUploads)
    .catch(e => Object.assign($('#home-note'), { textContent: e, className: 'note red' }));
  Object.assign($('#home-note'), { textContent: !u.home.length ? 'No home Wi-Fi yet: nothing will upload.' : u.at_home ? '✓ The Pi is home now.' : '',
                                   className: `note ${u.at_home ? 'green' : 'amber'}` });
}

async function loadUploads() {
  showUploads(await (await fetch('/api/uploads')).json());
}

$('#new-home').onsubmit = e => {
  e.preventDefault();
  const f = e.target;
  post('/api/home/new', { ssid: f.ssid.value.trim(), password: f.password.value })
    .then(u => {
      f.reset();
      showUploads(u);
      Object.assign($('#home-note'), { textContent: '✓ Saved. The Pi will join it when it\'s in range.', className: 'note green' });
    })
    .catch(err => Object.assign($('#home-note'), {
      textContent: typeof err === 'string' ? err : 'Password must be 8–63 characters, or empty for an open network.', className: 'note red' }));
};

// ---- Card sheet: tap a row on the board to change where that card's photos go ---------------------
let sheetCard = null, sheetTrips = [];

async function openSheet(id) {
  sheetCard = id;
  $('#sheet').hidden = false;
  fillSheet();
  const u = await (await fetch('/api/uploads')).json();
  sheetTrips = [...new Set([u.trip, ...u.trips])];
  fillSheet();
}

function fillSheet() {
  const card = board.cards.find(c => c.id === sheetCard);
  if (!card) return closeSheet();
  $('#sheet-title').textContent = card.label;
  $('#sheet-dest').querySelectorAll('[data-dest]').forEach(b => b.ariaPressed = String(b.dataset.dest === card.dest));
  $('#sheet-trips').replaceChildren(...[...new Set([card.trip, ...sheetTrips])].map(t =>
    el('button', { type: 'button', className: 'chip', textContent: t, ariaPressed: String(t === card.trip),
                   onclick: () => changeCard({ trip: t }) })));
}

async function changeCard(change) {
  const card = board.cards.find(c => c.id === sheetCard);
  await post(`/api/card/${sheetCard}`, change).catch(e => toast(e));
  Object.assign(card, change);  // show it now; the next board update confirms it
  fillSheet();
  row(card);
}

function closeSheet() { $('#sheet').hidden = true; sheetCard = null; }
$('#sheet-close').onclick = closeSheet;
$('#sheet').onclick = e => { if (e.target.id === 'sheet') closeSheet(); };  // tap outside the card to close
$('#sheet-dest').querySelectorAll('[data-dest]').forEach(b => b.onclick = () => changeCard({ dest: b.dataset.dest }));

$('#uploads').onsubmit = e => {
  e.preventDefault();
  post('/api/uploads', { trip: e.target.trip.value.trim() }).then(u => { e.target.trip.blur(); showUploads(u); });
};
$('#uploads').querySelectorAll('[data-dest]').forEach(b => b.onclick = () => post('/api/uploads', { dest: b.dataset.dest }).then(showUploads));

// Settings → Google account: paste the key, sign in, see who's signed in.
const gNote = (text, colour = '') => Object.assign($('#g-note'), { textContent: text, className: `note ${colour}` });

function showGoogle(g) {
  $('#google').dataset.state = g.email ? 'signedin' : 'signedout';
  $('#g-email').textContent = g.email || '';
  const missing = [!g.photos && 'Google Photos', !g.drive && 'Google Drive'].filter(Boolean);
  $('#g-missing').textContent = g.email && missing.length
    ? `Uploads to ${missing.join(' and ')} weren't allowed. Sign out and in again, and tick every box.` : '';
}

async function loadGoogle(message) {
  showGoogle(await (await fetch('/api/google')).json());
  if (message) {
    gNote(message === 'signed-in' ? '' : message, 'red');
    history.replaceState(null, '', '#settings');  // don't show it again on reload
  } else gNote('');
}

$('#g-signout').onclick = async () => {
  const r = await fetch('/api/google/signout', { method: 'POST' }).catch(() => null);
  if (r?.ok) showGoogle(await r.json());
};

// Settings → Hotspot name and password.
const hotspot = $('#hotspot');
const note = (text, colour = '') => Object.assign($('#hotspot-note'), { textContent: text, className: `note ${colour}` });

async function loadHotspot() {
  const h = await (await fetch('/api/hotspot')).json();
  hotspot.name.value = h.name;
  hotspot.password.value = h.password;
  note('');
}

hotspot.onsubmit = async e => {
  e.preventDefault();
  const body = { name: hotspot.name.value.trim(), password: hotspot.password.value };
  const r = await fetch('/api/hotspot', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    .catch(() => null);
  if (r?.ok) note(`Saved. In a few seconds your phone will drop off. Join "${body.name}" with the new password.`, 'green');
  else if (r?.status === 422) note('Name must be 1–32 characters; password 8–63 characters (no emoji).', 'red');
  else note("Couldn't save. Try again.", 'red');
};

function tick() {
  flaps($('#clock'), new Date().toTimeString().slice(0, 5), 5);
}

document.querySelectorAll('[data-flap]').forEach(el => flaps(el, el.dataset.flap, +el.dataset.w));
addEventListener('hashchange', show);
show(); tick(); setInterval(tick, 1000); connect();
post('/api/clock', { now: Date.now() }).catch(() => {});  // lend the Pi the phone's time (it has no clock battery)
