/* Stages 2-5 in one workspace: map, 3D, floor plan, editor.
 *
 * The three views are windows on ONE project. Every edit — a wall
 * dragged in the plan, a button, a typed sentence — goes to
 * /api/project/<id>/command and the whole state comes back; all three
 * views then redraw from it. That is why 2D and 3D cannot drift apart:
 * neither of them owns anything.
 */
import { Viewer3D } from './render3d.js';
import { PlanView } from './plan.js';

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

let project = null;      // last full state payload
let viewer = null;
let plan = null;
let baseline = null;     // as-found massing, for before/after
let showBaseline = false;
let selectedRoom = null;

function status(msg, ms = 4000) {
  const el = $('tstatus');
  if (!msg) { el.style.display = 'none'; return; }
  el.textContent = msg;
  el.style.display = 'block';
  clearTimeout(status._t);
  if (ms) status._t = setTimeout(() => (el.style.display = 'none'), ms);
}

async function api(path, opts) {
  const r = await fetch(path, opts);
  const body = await r.json().catch(() => ({}));
  return { ok: r.ok, status: r.status, body };
}

async function post(path, payload) {
  return api(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload || {}),
  });
}

/* --- opening a twin --------------------------------------------------- */
export async function openTwin(lat, lon, house) {
  status('Building the twin…', 0);
  const { body } = await post('/api/project', house || { lat, lon });
  if (!body.available) {
    status(`Cannot build a twin here — ${body.reason || 'no building'}`, 8000);
    return null;
  }
  project = body;
  $('workspace').style.display = 'flex';
  $('rendWrap').hidden = true;           // that picture was another house
  ensureViews();
  const b = await api(`/api/project/${body.project_id}/baseline`);
  baseline = b.body && b.body.available ? b.body.massing : null;
  render();
  status('');
  refreshAssessment();
  loadGround();                       // slow, and not worth waiting for
  return body;
}

function ensureViews() {
  if (!viewer) {
    try {
      viewer = new Viewer3D($('view3d'));
    } catch (e) {
      $('view3d').replaceWith(Object.assign(document.createElement('div'), {
        className: 'na', textContent: '3D unavailable: ' + e.message }));
    }
  }
  if (!plan) {
    plan = new PlanView($('viewplan'));
    plan.onPick = (wall) => {
      $('selInfo').textContent =
        `${wall.edge} wall · ${wall.length_m} m · ` +
        `${wall.external ? 'external' : 'internal'}`;
    };
    /* THE DIRECT-MANIPULATION PATH. A dragged wall becomes the same
     * validated command a typed instruction would produce. */
    plan.onDrag = (wall, by) => {
      // A partition carries `room`; an envelope wall carries `block`.
      // Same gesture, different command, one write path.
      if (wall.room) {
        applyCommand({ kind: 'move_partition', room_id: wall.room,
                       edge: wall.edge, by_m: by,
                       label: `partition ${by > 0 ? '+' : ''}${by} m` });
      } else {
        applyCommand({ kind: 'move_wall', block_id: wall.block,
                       edge: wall.edge, by_m: by,
                       label: `${wall.edge} wall ${by > 0 ? '+' : ''}${by} m` });
      }
    };
    plan.onRoom = (room) => {
      selectedRoom = room;
      $('roomName').value = room.name;
      $('roomKind').value = room.kind;
      $('roomPanel').style.display = 'block';
      $('roomArea').textContent =
        `${room.area_m2} m² · ${room.width.toFixed(2)} × ${room.depth.toFixed(2)} m`;
    };
  }
}

/* --- real ground under the model -------------------------------------- */
/* Fetched AFTER the twin is on screen, never before. The LIDAR service
 * takes seconds on a cold box, and a blank screen while it thinks is a
 * worse first impression than a grey plane that improves a moment
 * later. Failure is reported in words and the grey plane stays. */
let groundToken = 0;

async function loadGround() {
  if (!project || !viewer) return;
  const want = $('ground').value;
  const note = $('groundNote');
  const credit = $('groundCredit');
  const mine = ++groundToken;

  if (want === 'off') {
    viewer.clearGround();
    credit.style.display = 'none';
    note.textContent = 'No imagery — the model stands on a plain plane.';
    return;
  }
  note.textContent = 'Fetching the ground…';
  const q = want === 'auto' ? '' : `?source=${encodeURIComponent(want)}`;
  const { body } = await api(`/api/project/${project.project_id}/ground${q}`);
  if (mine !== groundToken) return;          // a newer request won
  if (!body.available) {
    viewer.clearGround();
    credit.style.display = 'none';
    note.innerHTML = `<span style="color:#e2a33a">${esc(body.reason
      || 'no imagery here')}</span>` + (body.note ? `<br>${esc(body.note)}` : '');
    return;
  }
  try {
    await viewer.setGround(body.image, body.corners_m, body);
  } catch (e) {
    note.textContent = `The imagery would not draw: ${e.message}`;
    return;
  }
  if (mine !== groundToken) return;
  credit.textContent = body.attribution || '';
  credit.style.display = body.attribution ? 'block' : 'none';
  note.textContent = `${body.source} · ${body.resolution_m} m per pixel`
    + ` · ${body.licence}`;
}

/* --- the one write path ----------------------------------------------- */
async function applyCommand(payload) {
  if (!project) return;
  status('Applying…', 0);
  const { body, status: code } = await post(
    `/api/project/${project.project_id}/command`, payload);
  if (code === 422 || !body.available) {
    status(`REFUSED — ${body.reason || 'that edit is not possible'}`, 9000);
    render();                       // put the ghost away
    return;
  }
  project = body;
  status('');
  render();
  refreshAssessment();
}

async function historyAction(what) {
  if (!project) return;
  const { body, status: code } = await post(
    `/api/project/${project.project_id}/${what}`);
  /* ANY error body must never become `project`. A 400 for an expired
   * project id used to be stored as the state, and the next render()
   * died reading .building off an error object — workspace dead, no
   * message. Same guard applyCommand always had. */
  if (code === 422 || !body.available) {
    status(body.reason || 'that is not possible right now', 5000);
    return;
  }
  project = body;
  render();
  refreshAssessment();
}

/* --- rendering all three views from one state ------------------------- */
function render() {
  if (!project) return;
  const massing = showBaseline && baseline ? baseline : project.massing;
  if (viewer) {
    viewer.plain = $('plainView').checked;
    viewer.setMassing(massing, {
      frame: !render._framed,
      look: showBaseline && baseline ? null : project.look });
  }
  render._framed = true;
  if (plan) plan.set(project.plan, project.building.anchor.bearing_deg);
  drawLevels();
  drawHistory();
  drawSummary();
  syncRoomPanel();
}

/* The room panel must describe the room AS IT NOW IS. Selection used to
 * survive merges, drags and level switches with its captured geometry,
 * so "Knock through" matched against a rectangle that no longer existed
 * and the panel showed stale areas. Re-resolve by id on every render:
 * gone or off-level means deselected, present means refreshed. */
function syncRoomPanel() {
  if (!selectedRoom || !plan) return;
  const L = (project.plan.levels || [])[plan.level];
  const live = L && (L.rooms || []).find((r) => r.id === selectedRoom.id);
  if (!live) {
    selectedRoom = null;
    $('roomPanel').style.display = 'none';
    return;
  }
  selectedRoom = live;
  $('roomName').value = live.name;
  $('roomKind').value = live.kind;
  $('roomArea').textContent =
    `${live.area_m2} m² · ${live.width.toFixed(2)} × ${live.depth.toFixed(2)} m`;
}

/* THE CONFIRMATION BAR. Two facts drive every number and neither is
 * measured: the storey count and the fitted rectangle. Until a person
 * who has seen the house says yes to both, the price and the take-off
 * are withheld server-side; this is where they say yes — with the value
 * in front of them and where it came from, so it is a decision and not
 * a click. Confirming goes through the same command path as every edit,
 * so it is in the history and undo takes it back. */
function drawTrust() {
  const t = (project.building.measurements || {}).trust;
  const box = $('trust');
  if (!t) { box.innerHTML = ''; return; }
  if (t.confirmed) {
    box.innerHTML = `<div class="verdict v-ok" style="margin-bottom:6px">` +
      `CONFIRMED — storeys and outline vouched for</div>`;
    return;
  }
  let html = `<div class="verdict v-massing" style="margin-bottom:6px">` +
    `PROVISIONAL — confirm before pricing</div>`;
  for (const a of t.asks || []) {
    if (a.what === 'storeys') {
      html += `<div class="ask"><div>${esc(a.question)}</div>` +
        `<div class="dim small">${esc(a.source)}</div>` +
        `<div class="row" style="margin-top:4px">` +
        `<button class="primary" data-confirm="storeys" data-n="${a.current}">` +
        `Yes, ${a.current}</button>` +
        `<select id="storeysPick">` +
        [1, 2, 3, 4].map((n) => `<option value="${n}"${n === a.current ? ' selected' : ''}>${n}</option>`).join('') +
        `</select><button data-confirm="storeys-pick">Set &amp; confirm</button>` +
        `</div></div>`;
    } else if (a.what === 'footprint') {
      const c = a.current || {};
      html += `<div class="ask"><div>${esc(a.question)}</div>` +
        `<div class="dim small">${esc(a.source)}` +
        (a.mismatch_pct != null
          ? ` · ${a.mismatch_pct}% off the surveyed outline (${a.traced_area_m2} m²)` : '') +
        `</div><div class="row" style="margin-top:4px">` +
        `<button class="primary" data-confirm="footprint">Yes, it matches</button>` +
        `<span class="dim small">or drag the walls on the plan until it does</span>` +
        `</div></div>`;
    }
  }
  box.innerHTML = html;
  for (const b of box.querySelectorAll('button[data-confirm]')) {
    b.onclick = () => {
      const what = b.dataset.confirm;
      if (what === 'storeys') {
        applyCommand({ kind: 'confirm_storeys', storeys: Number(b.dataset.n),
                       label: `confirmed ${b.dataset.n} storeys` });
      } else if (what === 'storeys-pick') {
        const n = Number($('storeysPick').value);
        applyCommand({ kind: 'confirm_storeys', storeys: n,
                       label: `confirmed ${n} storeys` });
      } else {
        applyCommand({ kind: 'confirm_footprint',
                       label: 'confirmed the outline' });
      }
    };
  }
}

/* What nobody recorded and only somebody looking at the house can say.
 * Each row shows the model's present answer, and whether it is a guess. */
const LOOK = [
  ['roof_kind', 'Roof', [['gabled', 'Gable ends'], ['hipped', 'Hipped (slopes all round)'], ['flat', 'Flat']]],
  ['pitch_deg', 'Roof slope', [20, 25, 30, 35, 40, 45, 50].map((d) => [d, `${d}°`])],
  ['roof_material', 'Roof covering', [['tile', 'Brown tile'], ['clay', 'Red clay tile'], ['concrete', 'Grey tile'], ['old_tile', 'Old dark tile, buff ridge'], ['slate', 'Slate']]],
  ['wall_material', 'Walls', [['red_brick', 'Red brick'], ['brick', 'Dark brick'], ['yellow_brick', 'Yellow brick'], ['render', 'Render'], ['stone', 'Stone']]],
  ['upper_walls', 'Walls upstairs', [['same', 'Same as downstairs'], ['render_front', 'Cream render at the front'], ['render', 'Cream render all round']]],
  ['bay', 'Bay window', [['no', 'None'], ['two_storey', 'Both floors'], ['ground', 'Ground floor only']]],
  ['window_style', 'Window openers', [['side_vents', 'Small ones at the sides'], ['middle_vent', 'Small one in the middle'], ['top_lights', 'Along the top']]],
  ['window_surround', 'Round the windows', [['plain', 'Nothing'], ['quoins', 'Brick edging, on render']]],
  ['sills', 'Window sills', [['stone', 'Stone'], ['brick', 'Brick']]],
  ['door_side', 'Front door', [['left', 'On the left'], ['right', 'On the right']]],
  ['door_colour', 'Door colour', ['green', 'white', 'black', 'red', 'blue', 'brown', 'oak', 'grey'].map((c) => [c, c[0].toUpperCase() + c.slice(1)])],
  ['door_style', 'Door type', [['half_glass', 'Half glazed'], ['panelled', 'Panelled, small window'], ['fanlight', 'Panelled, half-moon window']]],
  ['porch', 'Round the door', [['none', 'Plain brick'], ['surround', 'White surround and canopy'], ['enclosed', 'Glazed porch under a tiled roof']]],
  ['garage', 'Garage door', [['no', 'No'], ['yes', 'Yes']]],
  ['chimney', 'Chimney', [['yes', 'One, shared'], ['ends', 'One at each end'], ['slopes', 'Own pair, front and back'], ['no', 'None']]],
  ['chimney_brick', 'Chimney brick', [['matching', 'Same as the walls'], ['weathered', 'Old and grey']]],
  ['curtains', 'Curtains', [['drapes', 'Drawn back'], ['nets', 'Nets']]],
  ['front', 'Front garden', [['drive_lawn', 'Drive and lawn'], ['slabs', 'All paved in slabs'], ['blocks', 'All block paving']]],
  ['side_gate', 'At the side', [['fence', 'Fence'], ['white', 'White double gates']]],
  ['side_steps', 'Steps at the side', [['no', 'No'], ['yes', 'Yes, you work out how many']].concat(
    [3, 4, 5, 6, 7, 8, 9, 10, 11, 12].map((n) => [String(n), `${n} steps`]))],
  ['planters', 'Planters at the front', [['no', 'No'], ['yes', 'Yes']]],
];
function drawLook() {
  const m = project.building.materials || {};
  const roof = (project.building.blocks[0] || {}).roof || {};
  const party = project.building.party_edges || [];
  const now = Object.assign({
    roof_material: 'tile', wall_material: 'red_brick', chimney: 'yes',
    window_style: 'side_vents', sills: 'stone', door_style: 'half_glass',
    porch: 'none', front: 'drive_lawn', side_steps: 'no',
    upper_walls: 'same', bay: 'no', window_surround: 'plain', garage: 'no',
    side_gate: 'fence', planters: 'no', chimney_brick: 'matching', curtains: 'drapes',
    door_colour: 'green', door_side: party.includes('left') ? 'right' : 'left',
  }, m, { roof_kind: roof.kind, pitch_deg: Math.round(roof.pitch_deg || 0) });
  const guess = (k) => (k === 'roof_kind' || k === 'pitch_deg'
    ? roof.classification === 'estimated' : !m[k]);
  $('look').innerHTML = LOOK.map(([k, name, opts]) => {
    const have = opts.some(([v]) => String(v) === String(now[k]));
    const all = have ? opts : [[now[k], String(now[k])], ...opts];
    return `<div class="kv"><span>${name}${guess(k)
      ? ' <span style="color:#e2a33a">guess</span>' : ''}</span>`
      + `<select data-look="${k}">` + all.map(([v, t]) =>
        `<option value="${esc(v)}"${String(v) === String(now[k])
          ? ' selected' : ''}>${esc(t)}</option>`).join('')
      + '</select></div>';
  }).join('');
  for (const s of $('look').querySelectorAll('select')) {
    s.onchange = () => applyCommand({
      kind: 'set_look',
      [s.dataset.look]: s.dataset.look === 'pitch_deg' ? +s.value : s.value });
  }
}

function drawSummary() {
  drawLook();
  drawTrust();
  const m = project.building.measurements;
  const rows = [
    ['Footprint', `${m.footprint_m2} m²`],
    ['Floor area inside', `${m.gia_m2} m²`],
    ['Eaves', `${m.eaves_height_m} m`],
    ['Ridge', `${m.ridge_height_m} m`],
  ];
  $('summary').innerHTML = rows.map(([k, v]) =>
    `<div class="kv"><span>${k}</span><span>${v}</span></div>`).join('') +
    (project.building.notes || []).map((n) =>
      `<div class="warn">${esc(n)}</div>`).join('');
}

function drawLevels() {
  const n = (project.plan.levels || []).length;
  const box = $('levels');
  box.innerHTML = '';
  for (let i = n - 1; i >= 0; i--) {
    const b = document.createElement('button');
    b.textContent = i === 0 ? 'Ground' : `Floor ${i}`;
    b.className = plan && plan.level === i ? 'on' : '';
    b.onclick = () => {
      plan.level = i; plan.fit(); drawLevels(); syncRoomPanel();
    };
    box.appendChild(b);
  }
}

function drawHistory() {
  const h = project.history;
  $('undo').disabled = !h.can_undo;
  $('redo').disabled = !h.can_redo;
  $('hist').innerHTML = h.applied.length
    ? h.applied.map((c, i) =>
        `<div class="hrow" data-v="${i + 1}">${i + 1}. ${esc(c.label)}</div>`
      ).join('')
    : '<div class="hrow dim">as found — no edits yet</div>';
  for (const el of $('hist').querySelectorAll('.hrow[data-v]')) {
    el.onclick = async () => {
      const { body } = await post(
        `/api/project/${project.project_id}/restore`,
        { version: Number(el.dataset.v) });
      if (body.available) { project = body; render(); refreshAssessment(); }
    };
  }
}

/* --- the real engine's answer ----------------------------------------- */
async function refreshAssessment() {
  if (!project) return;
  $('assess').innerHTML = '<div class="dim">checking…</div>';
  const region = $('region') ? $('region').value : '';
  const vat = $('vat') ? $('vat').value : 'standard';
  const cal = $('calRate') && $('calRate').value
    ? `&calibrate_per_m2=${encodeURIComponent($('calRate').value)}` : '';
  const { body } = await api(
    `/api/project/${project.project_id}/assess?region=${region}&vat=${vat}${cal}`);
  if (!body.available) {
    $('assess').innerHTML = `<div class="na">DATA NOT AVAILABLE<small>${
      esc(body.reason)}</small></div>`;
    return;
  }
  const c = body.compliance || {};
  let html = '';
  if (c.available === false) {
    html += `<div class="na">${esc(c.reason)}</div>`;
  } else {
    const massing = c.stage === 'massing';
    html += `<div class="verdict ${massing ? 'v-massing'
      : c.buildable ? 'v-ok' : 'v-no'}">` +
      (massing ? 'MASSING — rooms not drawn yet'
        : c.buildable ? 'PASSES the regulations gate'
        : `REFUSED — ${c.counts.refuse} issue(s)`) + '</div>';
    if (c.note) html += `<div class="dim small">${esc(c.note)}</div>`;
    if (!massing && (c.findings || []).length) {
      html += (c.findings || []).slice(0, 6).map((f) =>
        `<div class="finding f-${f.severity}"><b>${esc(f.code)}</b> ${
          esc(f.message).slice(0, 160)}</div>`).join('');
    }
  }
  const t = body.totals || {};
  html += `<div class="kv"><span>Engine GIA</span><span>${
    t.floor_area_m2 ?? '—'} m²</span></div>`;
  html += `<div class="kv"><span>Ridge</span><span>${
    t.ridge_height_m ?? '—'} m</span></div>`;

  const q = body.quantities;
  if ((q && q.status === 'PROVISIONAL') ||
      (body.estimate && body.estimate.status === 'PROVISIONAL')) {
    const held = q && q.status === 'PROVISIONAL' ? q : body.estimate;
    html += `<div class="na">PROVISIONAL — not priced<small>${esc(held.reason)}` +
      (held.asks || []).map((a) => `<br>· ${esc(a)}`).join('') +
      `<br>Answer above, under Measurements.</small></div>`;
  }
  if (q && q.groups) {
    html += '<details open><summary>Bill of quantities</summary>';
    for (const [trade, lines] of Object.entries(q.groups)) {
      if (!lines.length) continue;
      html += `<div class="trade">${esc(trade)}</div>`;
      html += lines.slice(0, 8).map((L) =>
        `<div class="kv"><span>${esc(L.item)}</span><span>${L.quantity} ${
          esc(L.unit)}</span></div>`).join('');
    }
    html += '</details>';
  } else if (q) {
    html += `<div class="na small">${esc(q.reason || '')}</div>`;
  }
  const e = body.estimate;
  if (e && e.available !== false) {
    const t = e.totals, pm = e.per_m2;
    html += `<div class="sect"><h3>Estimate</h3>`;
    html += `<div class="price">£${Math.round(t.gross).toLocaleString()}` +
      `<span class="dim small"> incl VAT</span></div>`;
    html += `<div class="dim small">realistic range £${
      Math.round(t.range_low).toLocaleString()} – £${
      Math.round(t.range_high).toLocaleString()}</div>`;
    if (pm) {
      const band = /inside/.test(pm.verdict) ? 'v-ok' : 'v-massing';
      html += `<div class="verdict ${band}" style="margin-top:7px">£${
        pm.gross_per_m2.toLocaleString()} / m²</div>`;
      html += `<div class="dim small">${esc(pm.verdict)}</div>`;
    }
    html += [['Materials', e.materials.total],
             [`Labour (${e.labour.hours} hrs)`, e.labour.total],
             ['Preliminaries', e.preliminaries.total],
             ['Overhead &amp; profit', e.overhead_profit.total],
             ['Contingency', e.contingency.total],
             ['Professional fees', e.professional_fees.total],
             [`VAT ${(t.vat_rate * 100).toFixed(0)}%`, t.vat]]
      .map(([k, v]) => `<div class="kv"><span>${k}</span><span>£${
        Math.round(v).toLocaleString()}</span></div>`).join('');
    if (e.status === 'PARTIAL') {
      html += `<div class="warn">PARTIAL PRICE — excludes ${
        esc(e.excludes.join('; '))}</div>`;
    }
    html += `<div class="warn">${esc(e.rate_provenance.confidence)}</div>`;
    html += `<details><summary>Rates &amp; VAT</summary><div class="prov">` +
      `${esc(e.rate_provenance.basis)}<br><br>${esc(e.vat_basis)}` +
      `<br><br>${esc(e.disclaimer)}</div></details>`;
    html += `</div>`;
  } else if (e) {
    html += `<div class="na small">${esc(e.reason || '')}</div>`;
  }
  $('assess').innerHTML = html;
}

/* --- wiring ------------------------------------------------------------ */
export function initTwinUI() {
  $('undo').onclick = () => historyAction('undo');
  $('redo').onclick = () => historyAction('redo');

  $('extendBtn').onclick = () => {
    const depth = parseFloat($('extDepth').value);
    if (!(depth > 0)) { status('Enter a depth in metres', 3000); return; }
    applyCommand({ kind: 'extend', block_id: 'existing',
                   edge: $('extEdge').value,
                   depth_m: depth,
                   storeys: parseInt($('extStoreys').value, 10),
                   label: `${depth} m ${$('extEdge').value} extension` });
  };

  $('askBtn').onclick = () => {
    const t = $('ask').value.trim();
    if (!t) return;
    applyCommand({ text: t });
    $('ask').value = '';
  };
  $('ask').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') $('askBtn').click();
  });

  for (const btn of document.querySelectorAll('#views button[data-view]')) {
    btn.onclick = () => {
      if (viewer) viewer.setView(btn.dataset.view);
      for (const b of document.querySelectorAll('#views button[data-view]')) {
        b.className = b === btn ? 'on' : '';
      }
    };
  }
  $('projBtn').onclick = () => {
    if (!viewer) return;
    const ortho = viewer.projection !== 'ortho';
    viewer.setProjection(ortho ? 'ortho' : 'perspective');
    $('projBtn').textContent = ortho ? 'Orthographic' : 'Perspective';
  };

  for (const id of ['region', 'vat', 'calRate']) {
    const el = $(id);
    if (el) el.onchange = () => refreshAssessment();
  }
  $('layoutBtn').onclick = () => applyCommand(
    { kind: 'auto_layout', label: 'lay out standard rooms' });
  $('roomApply').onclick = () => {
    if (!selectedRoom) return;
    applyCommand({ kind: 'set_room', room_id: selectedRoom.id,
                   name: $('roomName').value,
                   room_kind: $('roomKind').value,
                   label: `${$('roomName').value} (${$('roomKind').value})` });
    $('roomPanel').style.display = 'none';
  };
  $('roomMerge').onclick = () => {
    if (!selectedRoom || !project) return;
    // Merge with whichever neighbour shares a full wall — the knock
    // through. The server refuses anything that would leave an L.
    const L = project.plan.levels[plan.level];
    const a = selectedRoom;
    const mate = (L.rooms || []).find((r) => {
      if (r.id === a.id) return false;
      const sameX = Math.abs(r.x - a.x) < 1e-6 &&
                    Math.abs(r.width - a.width) < 1e-6;
      const sameY = Math.abs(r.y - a.y) < 1e-6 &&
                    Math.abs(r.depth - a.depth) < 1e-6;
      const touchY = Math.abs(a.y + a.depth - r.y) < 1e-6 ||
                     Math.abs(r.y + r.depth - a.y) < 1e-6;
      const touchX = Math.abs(a.x + a.width - r.x) < 1e-6 ||
                     Math.abs(r.x + r.width - a.x) < 1e-6;
      return (sameX && touchY) || (sameY && touchX);
    });
    if (!mate) { status('No neighbour shares a full wall with this room',
                        5000); return; }
    applyCommand({ kind: 'merge_rooms', room_id: a.id, other_id: mate.id,
                   label: `knock ${a.name} through to ${mate.name}` });
    $('roomPanel').style.display = 'none';
  };
  /* The drawing set. The manifest is fetched first so the sheet list and
   * anything that could NOT be drawn are on screen before a PDF opens in
   * another tab — a set with a missing elevation should say so here, not
   * be discovered by counting pages. */
  $('ground').onchange = () => loadGround();

  $('sheetsBtn').onclick = async () => {
    if (!project) return;
    const q = `paper=${encodeURIComponent($('paper').value)}` +
      ($('sheetScale').value ? `&scale=${$('sheetScale').value}` : '');
    status('Drawing the set…', 0);
    const { body } = await api(
      `/api/project/${project.project_id}/sheets?${q}`);
    if (!body.available) {
      status(`Cannot draw this set — ${body.reason}`, 9000);
      $('sheetList').textContent = body.reason || '';
      return;
    }
    status('');
    $('sheetList').innerHTML =
      body.manifest.map((m) =>
        `<div>${esc(m.number)} · ${esc(m.title)}` +
        `${m.scale ? ` · 1:${esc(m.scale)} @ ${esc(m.paper)}` : ''}</div>`)
        .join('') +
      (body.problems.length
        ? `<div style="color:#e2a33a;margin-top:6px">Not drawn: ` +
          esc(body.problems.join('; ')) + `</div>`
        : '');
    window.open(`/api/project/${project.project_id}/sheets.pdf?${q}`,
                '_blank');
  };

  /* PHOTOREAL IMPRESSION.
   *
   * The canvas the user is looking at is what gets sent, so the picture
   * that comes back is the same house at the same camera rather than a
   * generic pretty render of a different building. The 3D tab has to be
   * live for that: an unrendered canvas reads back transparent, and a
   * blank frame would come back as a beautiful house that is not this
   * one — the exact failure this whole product exists to avoid. */
  $('rendBtn').onclick = async () => {
    if (!project) return;
    const pid = project.project_id;
    const note = $('rendNote'), btn = $('rendBtn');
    const ask = { view: $('rendView').value };
    if (ask.view === 'screen') {
      const tab = document.querySelector('#tabs button[data-tab="3d"]');
      if (tab && !tab.classList.contains('on')) tab.click();
      if (!viewer) { note.textContent = 'The 3D view is not running.'; return; }
      Object.assign(ask, { yaw: viewer.yaw, pitch: viewer.pitch,
                           dist: viewer.dist, look_z: viewer.target[1],
                           hour: +$('sunTime').value });
    }
    const fail = (why) => {
      note.innerHTML = '<span style="color:#e2a33a">No picture</span>: '
        + esc(why || 'the renderer stopped');
    };
    btn.disabled = true;
    note.textContent = 'Rendering. You can keep working.';
    try {
      let { body } = await post(`/api/project/${pid}/render`, ask);
      if (body.state !== 'running') { fail(body.reason); return; }
      while (body.state === 'running') {
        await new Promise((r) => setTimeout(r, 2000));
        ({ body } = await api(`/api/project/${pid}/render`));
        if (body.state === 'running') {
          note.textContent = `Rendering, ${Math.round(body.seconds)} s so far. `
            + 'You can keep working.';
        }
      }
      if (body.state !== 'done') { fail(body.reason); return; }
      // Somebody may have opened another house while this one rendered.
      if (!project || project.project_id !== pid) return;
      $('rendImg').src = body.image;
      $('rendLink').href = body.image;
      $('rendWrap').hidden = false;
      $('rendCap').textContent = body.report.caption + ' Assumed: '
        + body.report.assumed.join('; ') + '.'
        + (body.report.sun_at ? ` Sun as it stands on ${body.report.sun_at}.` : '');
      note.textContent = `Done in ${Math.round(body.seconds)} s.`;
    } catch (e) {
      fail('the server could not be reached: ' + e.message);
    } finally {
      btn.disabled = false;
    }
  };

  $('imprBtn').onclick = async () => {
    if (!project) return;
    const note = $('imprNote');
    const tab = document.querySelector('#tabs button[data-tab="3d"]');
    if (tab && !tab.classList.contains('on')) tab.click();
    if (!viewer) { note.textContent = 'The 3D view is not running.'; return; }
    // Colour for the eye, depth to steer the image model, mask to
    // score the result against. One camera, one vertex buffer.
    let shots;
    try {
      shots = viewer.capture();
    } catch (e) {
      note.textContent = 'The 3D canvas could not be read back: ' + e.message;
      return;
    }
    const png = shots.colour;
    $('imprBtn').disabled = true;
    note.textContent = 'Rendering — usually under a minute, never more than three…';
    status('Rendering the impression…', 0);
    let body;
    try {
      ({ body } = await post(`/api/project/${project.project_id}/impression`,
                             { massing_png: png, depth_png: shots.depth,
                               mask_png: shots.mask }));
    } catch (e) {
      // fetch itself threw (server down, connection dropped): say so
      // rather than leaving the panel stuck on "Rendering".
      body = { available: false, reason: 'the server could not be reached: '
                                        + e.message };
    } finally {
      $('imprBtn').disabled = false;
    }
    if (!body.available) {
      status('No impression — ' + (body.reason || ''), 12000);
      note.innerHTML = `<span style="color:#e2a33a">DATA NOT AVAILABLE</span> — `
        + esc(body.reason || 'the image service refused');
      $('imprWrap').hidden = true;
      return;
    }
    status('');
    $('imprImg').src = body.image;
    $('imprWrap').hidden = false;
    const f = body.fidelity || {};
    note.innerHTML = `<span style="color:#e2a33a">${esc(body.caption)}</span>`
      + `<br>${esc(body.attribution)} · ${esc(body.model)}`
      + `<br>${body.geometry_locked
          ? 'Geometry locked by the depth map.'
          : 'Free-form model, asked to keep the geometry.'}`
      + (f.recall != null
          ? ` Kept ${Math.round(f.recall * 100)}% of the model's edges ` +
            `(needs ${Math.round(f.threshold * 100)}%).`
          : ' Fidelity not scored: no mask was sent.');
  };

  $('plainView').onchange = () => render();

  $('beforeAfter').onchange = (e) => {
    showBaseline = e.target.checked;
    render._framed = true;
    render();
  };

  $('sunTime').oninput = () => {
    if (!viewer || !project) return;
    const a = project.building.anchor;
    const d = new Date(Date.UTC(2026, 5, 21,
                                Math.floor($('sunTime').value), 0));
    const s = viewer.setSun(a.lat, a.lon, d, a.bearing_deg);
    $('sunLabel').textContent =
      `21 Jun ${String(Math.floor($('sunTime').value)).padStart(2, '0')}:00 · ` +
      `sun ${s.altitude_deg.toFixed(0)}° alt ${s.azimuth_deg.toFixed(0)}° az` +
      (s.above_horizon ? '' : ' (below horizon)');
  };

  $('closeTwin').onclick = () => {
    $('workspace').style.display = 'none';
  };

  for (const t of document.querySelectorAll('#tabs button')) {
    t.onclick = () => {
      for (const o of document.querySelectorAll('#tabs button')) {
        o.className = o === t ? 'on' : '';
      }
      $('pane3d').style.display = t.dataset.tab === '3d' ? 'block' : 'none';
      $('paneplan').style.display = t.dataset.tab === 'plan' ? 'block' : 'none';
      if (t.dataset.tab === '3d' && viewer) viewer.resize();
      if (t.dataset.tab === 'plan' && plan) { plan.resize(); plan.fit(); }
    };
  }
}

window.__twinUI = { openTwin, applyCommand, get project() { return project; },
                    get viewer() { return viewer; },
                    get plan() { return plan; }, render, refreshAssessment };
