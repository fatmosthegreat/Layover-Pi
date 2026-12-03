// "See it in action": a copy of the Pi's departure board. Nothing moves until you press the button,
// which always names what you'd do next on a real trip.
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

// Each state: what the board shows, where it is on the strip above (stage), and the button.
// A state with an action waits for a press; a busy one (copying, uploading) runs, then moves on by itself.
const COPY = n => { $('#d-detail').textContent = `${n}/980 · 38 MB/s · ${Math.max(1, Math.ceil((980 - n) / 300))} min`;
                    $('#d-google').textContent = `${n} waiting for home`; };
const UPLOAD = n => { $('#d-google').textContent = `${n} of 980 · 9.8 MB/s · ${Math.max(1, Math.ceil((980 - n) / 30))} min`; };
const ONBOARD = { card: 'SD-A7', status: 'ON BOARD', colour: 'green', detail: '980 files · 21.4 GB', safe: true };
const HOME = { ...ONBOARD, gate: green('● OPEN') + ' · Home Wi-Fi' };

const STATES = [
  { stage: 0, card: '', status: '', colour: 'muted', clock: '22:40', detail: 'No cards yet.',
    gate: amber('● CLOSED'), google: 'Nothing yet', action: 'PLUG IN SD CARD',
    caption: '<b>In the hotel.</b> The Pi runs off a power bank. Your phone joins the Pi\'s own Wi-Fi and opens this board. No internet needed.' },
  { stage: 1, card: 'SD-A7', status: 'BOARDING', colour: 'amber', clock: '22:41', detail: '',
    gate: amber('● CLOSED'), google: '', busy: 'COPYING…', count: COPY,
    caption: '<b>Boarding.</b> The Pi starts copying by itself. Each file is copied, re-read and checked byte-for-byte against the card.' },
  { stage: 2, ...ONBOARD, clock: '22:45', gate: amber('● CLOSED'), google: '980 waiting for home', action: 'BACK HOME · JOIN WI-FI',
    caption: '<b>On board.</b> All 980 files are safe on the Pi. Unplug the card, tap ⏻ to power off, and enjoy the trip.' },
  { stage: 3, ...HOME, clock: '18:05', google: '0 of 980 · starting…', busy: 'OPENING THE GATE…', wait: 1800,
    caption: '<b>Back home.</b> Power the Pi on. It sees your home Wi-Fi (name <i>and</i> router must match) and opens the gate.' },
  { stage: 4, ...HOME, clock: '18:31', google: '', busy: 'UPLOADING…', count: UPLOAD,
    caption: '<b>Uploading.</b> By itself, into a "Japan 2026" album in Google Photos and/or a Drive folder, in original quality.' },
  { stage: 6, ...HOME, status: 'DEPARTED', clock: '19:02', google: green('✓ All uploaded'), action: '↺ START OVER',
    caption: '<b>Departed.</b> Everything is in Google with its original dates. Your phone never used a byte of mobile data.' },
];

let at = 0, timer = null;

function show(i) {
  const s = STATES[at = i];
  clearInterval(timer); clearTimeout(timer);
  flaps($('#d-card'), s.card, 5);
  flaps($('#d-status'), s.status, 8);
  $('#d-status').className = s.colour;
  flaps($('#d-clock'), s.clock, 5);
  $('#d-detail').textContent = s.detail;
  $('#d-safe').hidden = !s.safe;
  $('#d-gate').innerHTML = s.gate;
  $('#d-google').innerHTML = s.google;
  $('#d-caption').innerHTML = s.caption;
  document.querySelectorAll('#d-flow li').forEach((li, n) => { li.className = n < s.stage ? 'done' : n === s.stage ? 'now' : ''; });
  const button = $('#d-next');
  button.textContent = s.action || s.busy;
  button.disabled = !s.action;
  if (s.wait) timer = setTimeout(() => show(i + 1), s.wait);
  if (s.count) {  // make the numbers run, so it feels live; then on to the next state
    let n = 0;
    timer = setInterval(() => {
      s.count(n = Math.min(980, n + 37));
      if (n === 980) { clearInterval(timer); timer = setTimeout(() => show(i + 1), 700); }
    }, 120);
  }
}

$('#d-next').onclick = () => show(at === STATES.length - 1 ? 0 : at + 1);
document.querySelectorAll('[data-flap]').forEach(el => flaps(el, el.dataset.flap));
show(0);
