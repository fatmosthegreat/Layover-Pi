// "Play the trip": a small animated copy of the Pi's departure board, following one card through a trip.
const $ = s => document.querySelector(s);

// Same split-flap tiles as the real board: only characters that change flip.
function flaps(el, text, width = text.length) {
  const chars = text.toUpperCase().padEnd(width).slice(0, width).split('');
  while (el.children.length < chars.length) el.append(Object.assign(document.createElement('span'), { className: 'flap' }));
  while (el.children.length > chars.length) el.lastChild.remove();
  chars.forEach((c, i) => {
    const tile = el.children[i], next = c === ' ' ? ' ' : c;
    if (tile.textContent === next) return;
    tile.textContent = next;
    tile.classList.remove('flip'); void tile.offsetWidth; tile.classList.add('flip');
  });
}

const amber = t => `<span class="amber">${t}</span>`, green = t => `<span class="green">${t}</span>`;

// Each step: what the board shows, and a caption explaining it.
const STEPS = [
  { card: 'SD-A7', status: 'CHECK-IN', colour: 'amber', clock: '22:41', detail: 'Looking for photos and videos…',
    gate: amber('● CLOSED'), google: 'Nothing yet',
    caption: '<b>In the hotel.</b> You plug your camera\'s SD card into the Pi and start the copy. It finds 980 photos and videos.' },
  { card: 'SD-A7', status: 'BOARDING', colour: 'amber', clock: '22:42', detail: '412/980 · 38 MB/s · 2 min',
    gate: amber('● CLOSED'), google: '412 waiting for home',
    caption: '<b>Boarding.</b> Each file is copied, re-read and compared byte-for-byte. No internet needed.', count: [0, 980] },
  { card: 'SD-A7', status: 'ON BOARD', colour: 'green', clock: '22:45', detail: '980 files · 21.4 GB', safe: true,
    gate: amber('● CLOSED'), google: '980 waiting for home',
    caption: '<b>On board.</b> Every file is safe on the Pi. Unplug the card and go to bed.' },
  { card: 'SD-A7', status: 'ON BOARD', colour: 'green', clock: '18:05', detail: '980 files · 21.4 GB', safe: true,
    gate: green('● OPEN') + ' · Home Wi-Fi', google: '0 of 980 · starting…',
    caption: '<b>Back home.</b> The Pi sees your home Wi-Fi (name <i>and</i> router match) and opens the gate.' },
  { card: 'SD-A7', status: 'ON BOARD', colour: 'green', clock: '18:31', detail: '980 files · 21.4 GB', safe: true,
    gate: green('● OPEN') + ' · Home Wi-Fi', google: '520 of 980 · 9.8 MB/s · 31 min',
    caption: '<b>Uploading.</b> Into a "Japan 2026" album in Google Photos (and/or a Drive folder), in original quality.', upload: [0, 980] },
  { card: 'SD-A7', status: 'DEPARTED', colour: 'green', clock: '19:02', detail: '980 files · 21.4 GB', safe: true,
    gate: green('● OPEN') + ' · Home Wi-Fi', google: green('✓ All uploaded'),
    caption: '<b>Departed.</b> Everything is in Google, with original dates. Your phone never used a byte of mobile data.' },
];

let step = -1, timer = null, counter = null;

function show(i) {
  const s = STEPS[i];
  clearInterval(counter);
  flaps($('#d-card'), s.card);
  flaps($('#d-status'), s.status, 8);
  $('#d-status').className = s.colour;
  flaps($('#d-clock'), s.clock, 5);
  $('#d-detail').textContent = s.detail;
  $('#d-safe').hidden = !s.safe;
  $('#d-gate').innerHTML = s.gate;
  $('#d-google').innerHTML = s.google;
  $('#d-caption').innerHTML = s.caption;
  if (s.count) countUp(n => `${n}/980 · 38 MB/s · ${Math.max(1, Math.ceil((980 - n) / 300))} min`, $('#d-detail'), n => `${n} waiting for home`);
  if (s.upload) countUp(n => `${n} of 980 · 9.8 MB/s · ${Math.max(1, Math.ceil((980 - n) / 30))} min`, $('#d-google'));
}

// Make the numbers run during the busy steps, so it feels live.
function countUp(text, el, side) {
  let n = 0;
  counter = setInterval(() => {
    n = Math.min(980, n + 37);
    el.textContent = text(n);
    if (side) $('#d-google').textContent = side(n);
    if (n === 980) clearInterval(counter);
  }, 120);
}

function next() {
  step = (step + 1) % STEPS.length;
  show(step);
  return step;
}

function play() {
  clearTimeout(timer);
  $('#d-play').textContent = '■ STOP';
  const go = () => {
    const i = next();
    if (i === STEPS.length - 1) return stop();
    timer = setTimeout(go, i === 1 || i === 4 ? 4500 : 3500);
  };
  step = -1;
  go();
}

function stop() {
  clearTimeout(timer);
  $('#d-play').textContent = '▶ PLAY AGAIN';
}

$('#d-play').onclick = () => ($('#d-play').textContent === '■ STOP' ? stop() : play());
document.querySelector('a[href="#demo"]').addEventListener('click', () => play());  // the big button at the top
$('#d-step').onclick = () => { stop(); next(); };

document.querySelectorAll('[data-flap]').forEach(el => flaps(el, el.dataset.flap));
show(0);
step = 0;
