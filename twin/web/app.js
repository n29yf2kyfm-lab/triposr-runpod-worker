/* The Stage 1 application: search the world, load real footprints,
 * select a property, read what is actually known about it.
 *
 * THE ONE RULE THIS FILE ENFORCES ON SCREEN: nothing is rendered as a
 * fact unless the API returned it with provenance. Every value carries
 * its classification badge, every absent layer renders DATA NOT
 * AVAILABLE with the reason the provider gave, and the provenance chain
 * is one disclosure click away on every single number.
 */
import { MapEngine, GeoJSONLayer, RasterLayer, TileLayer, scaleBar,
         bboxOf } from './engine.js';
import { openTwin, initTwinUI } from './twin.js';
import { StreetMap } from './street.js';
import { setupDrive } from './drive.js';

const $ = (id) => document.getElementById(id);
const map = new MapEngine($('map'), { centre: [-1.8476, 52.4856], zoom: 6.4 });

/* The street map is a picture beneath the canvas (street.js). Imagery sits
 * on top of it and UNDER the vectors. Two kinds: a surface render we make
 * ourselves from LIDAR (no licence to breach, no key), and keyed
 * commercial tiles proxied by our server when a key is configured. */
const street = new StreetMap(map, $('street'), (line) => credit('street', line));
const surface = map.addLayer(new RasterLayer('surface', { zIndex: 1 }));
let tiles = null;
const buildings = map.addLayer(new GeoJSONLayer('buildings', { zIndex: 10 }));
/* The selected building keeps ITS OWN classification. Styling the
 * selection layer as 'user' painted a verified OSM footprint in the
 * green reserved for geometry the user drew — mislabelling provenance
 * on screen, which is the one thing this product must never do. The
 * selection is shown by weight and fill, not by changing what the
 * colour means. */
const selection = map.addLayer(new GeoJSONLayer('selection', { zIndex: 20 }));

let lastBoundsKey = null;
let inflight = null;

function status(msg, ms = 4200) {
  const el = $('status');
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

/* --- search --------------------------------------------------------- */
async function search() {
  const q = $('q').value.trim();
  if (!q) return;
  $('go').disabled = true;
  status('Searching…', 0);
  const { body } = await api('/api/search?q=' + encodeURIComponent(q));
  $('go').disabled = false;
  const box = $('results');
  box.innerHTML = '';
  if (!body.available) {
    status(`DATA NOT AVAILABLE — ${body.reason || 'no match'}` +
           (body.detail ? ` (${body.detail})` : ''), 8000);
    return;
  }
  status('');
  if (body.house) {
    // The postcode is real but that door was not found: say which, and
    // show the street so the house can be tapped instead.
    status(`${body.house.reason}. ${body.house.detail || ''}`, 12000);
  }
  if (body.value.length === 1 && body.value[0].type === 'house') {
    const h = body.value[0];
    map.setView([h.lon, h.lat], 19);
    loadBuildings(true);
    loadImagery(true);
    openTwin(h.lat, h.lon, { postcode: h.postcode, number: h.number });
    return;
  }
  for (const hit of body.value) {
    const div = document.createElement('div');
    div.className = 'res';
    div.innerHTML =
      `<b>${escapeHtml(hit.label || '')}</b>` +
      `<div class="sub">${escapeHtml(hit.type || '')} · ` +
      `±${Math.round(hit.accuracy_m)} m · ${hit.lat.toFixed(5)}, ` +
      `${hit.lon.toFixed(5)}</div>` +
      (hit.note ? `<div class="sub">${escapeHtml(hit.note)}</div>` : '');
    div.onclick = () => {
      box.innerHTML = '';
      // A postcode centroid is not a house: zoom to a level where the
      // user can see which building is theirs and pick it.
      const z = hit.accuracy_m <= 10 ? 19 : hit.accuracy_m <= 150 ? 18 : 15;
      map.setView([hit.lon, hit.lat], z);
      loadBuildings(true);
      loadImagery(true);
    };
    box.appendChild(div);
  }
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

/* --- footprints ------------------------------------------------------ */
async function loadBuildings(force, attempt = 0) {
  if (map.zoom < 16) {
    buildings.data = null;
    map.render();
    if (!drive.line.data) status('Zoom in to load building footprints', 2500);
    return;
  }
  const [w, s, e, n] = map.bounds();
  const key = [w, s, e, n].map((v) => v.toFixed(4)).join(',');
  if (!force && key === lastBoundsKey) return;
  lastBoundsKey = key;
  if (inflight) inflight.abort();
  inflight = new AbortController();
  try {
    const { body } = await api(
      `/api/buildings?west=${w}&south=${s}&east=${e}&north=${n}`,
      { signal: inflight.signal });
    if (!body.available) {
      // A COLD OVERPASS CALL CAN LOSE ITS FIRST MIRROR. That is a
      // transport failure, not "there are no buildings here", and the
      // two must not look the same to the user: retry the transport
      // once, and only then report it.
      const transport = /failed to reach/.test(body.reason || '');
      if (transport && attempt < 1) {
        status('Footprint server slow — retrying…', 0);
        lastBoundsKey = null;
        return loadBuildings(true, attempt + 1);
      }
      buildings.data = null;
      map.render();
      status(`DATA NOT AVAILABLE — ${body.reason}` +
             (body.detail ? ` ${body.detail}` : ''), 8000);
      return;
    }
    status('');
    buildings.data = body.value;
    map.render();
    attribution(body.provenance);
  } catch (err) {
    if (err.name !== 'AbortError') status('Footprint request failed: ' + err);
  }
}

/* Who made what is on screen NOW. One line per layer, so hiding a layer
 * takes its credit with it. */
const credits = new Map();
function credit(layer, line) {
  if (line) credits.set(layer, line); else credits.delete(layer);
  $('attrib').textContent = [...new Set(credits.values())].join('\n');
}

function attribution(prov) {
  credit('buildings', prov && prov.source_dataset === 'openstreetmap'
    ? '© OpenStreetMap contributors (ODbL)' : null);
}

/* --- imagery --------------------------------------------------------- */
let imagerySource = 'street';
let imagerySources = {};
let surfaceKey = null;

async function loadImagery(force) {
  /* Streets stay underneath everything but a blank page: imagery has edges,
   * and past them there should be a road name rather than a black hole. */
  if (street.on !== (imagerySource !== 'none')) {
    await street.show(imagerySource !== 'none');
    if (street.on && street.failed) {
      status('Street map unavailable: ' + street.failed, 6000);
    }
  }
  if (tiles) tiles.visible = false;
  if (imagerySource === 'none' || imagerySource === 'street') {
    surface.clear();
    surfaceKey = null;
    credit('imagery', null);
    map.render();
    return;
  }
  if (imagerySource !== 'lidar-hillshade') {
    surface.clear();
    if (!tiles) {
      tiles = map.addLayer(new TileLayer('tiles', { zIndex: 2 }));
    }
    tiles.urlTemplate = `/api/tiles/${imagerySource}/{z}/{x}/{y}`;
    tiles.visible = true;
    credit('imagery', (imagerySources[imagerySource] || {}).attribution);
    map.render();
    return;
  }
  // The LIDAR render covers a box, so it is refetched when the view
  // leaves what was rendered — not on every pan.
  if (map.zoom < 16) { surface.clear(); map.render(); return; }
  const [w, s, e, n] = map.bounds();
  const key = [w, s, e, n].map((v) => v.toFixed(4)).join(',');
  if (!force && key === surfaceKey) return;
  if (surface.bounds && !force) {
    const b = surface.bounds;
    if (w >= b[0] && s >= b[1] && e <= b[2] && n <= b[3]) return;  // covered
  }
  surfaceKey = key;
  status('Rendering LIDAR surface…', 0);
  const { body } = await api(
    `/api/surface?west=${w}&south=${s}&east=${e}&north=${n}`);
  if (!body.available) {
    surface.clear(); map.render();
    status(`Surface unavailable — ${body.reason}`, 6000);
    return;
  }
  status('');
  surface.set(body.image, body.bounds, () => map.render());
  credit('imagery', body.attribution);
}

async function buildImageryPicker() {
  const { body } = await api('/api/imagery?country=GB');
  const sel = $('imagery');
  sel.innerHTML = '<option value="street">Street map</option>' +
    '<option value="none">Plain background</option>';
  for (const s of body.sources) {
    imagerySources[s.key] = s;
    const o = document.createElement('option');
    o.value = s.key;
    o.textContent = `${s.name} — ${s.resolution_m} m/px` +
      (s.usable ? '' : '  (unavailable)');
    o.disabled = !s.usable;
    o.title = s.usable ? s.note : s.blocked_because.join('; ');
    sel.appendChild(o);
  }
  sel.value = imagerySource;
  sel.onchange = () => { imagerySource = sel.value; loadImagery(true); };
}

/* --- property panel -------------------------------------------------- */
function badge(cls) {
  return `<span class="badge b-${cls}">${cls}</span>`;
}

function provBlock(p) {
  if (!p) return '';
  const bits = [
    ['source', `${p.source_provider} / ${p.source_dataset}`],
    ['id', p.source_identifier],
    ['licence', p.licence],
    ['observed', p.observation_date || 'not published by the source'],
    ['retrieved', p.retrieval_date],
    ['accuracy', p.accuracy_m != null ? `±${p.accuracy_m} m` : null],
    ['confidence', p.confidence != null ? p.confidence.toFixed(2) : null],
    ['method', p.processing_method],
    ['chain', (p.chain || []).join(' ← ')],
  ].filter(([, v]) => v);
  return `<details><summary>Provenance</summary><div class="prov">` +
    bits.map(([k, v]) => `<div><code>${k}</code>: ${escapeHtml(v)}</div>`)
      .join('') + `</div></details>`;
}

function na(block) {
  return `<div class="na">DATA NOT AVAILABLE` +
    `<small>${escapeHtml(block.reason || '')}` +
    (block.detail ? `<br>${escapeHtml(block.detail)}` : '') +
    (block.asked && block.asked.length
      ? `<br>asked: ${block.asked.join(', ')}` : '') +
    `</small></div>`;
}

function kv(k, v) {
  return `<div class="kv"><span>${k}</span><span>${v}</span></div>`;
}

let lastPicked = null;
async function selectProperty(lon, lat) {
  lastPicked = [lat, lon];
  status('Reading the property…', 0);
  const { body } = await api(`/api/property?lat=${lat}&lon=${lon}`);
  status('');
  /* Elevation reads a LIDAR raster and can take tens of seconds. It is
   * fetched on its own so the panel appears immediately and gains the
   * height when it arrives, rather than the whole thing hanging. */
  fetchElevation(lat, lon);
  const el = $('prop');
  el.style.display = 'block';

  const b = body.building;
  selection.data = b.available
    ? { type: 'FeatureCollection', features: [b.value] } : null;
  if (b.available) {
    selection.selectedId = b.value.id;      // draws it as selected
    buildings.selectedId = b.value.id;
    map.fitBounds(bboxOf(b.value.geometry), 0.55);
  }
  map.render();

  const a = body.address;
  const m = body.measurements;
  const st = body.storeys;
  const el2 = body.elevation;

  let html = `<h2>${a.available
    ? escapeHtml(a.value.house_number
        ? `${a.value.house_number} ${a.value.road || ''}`
        : a.value.road || a.value.label.split(',')[0])
    : 'Unidentified location'}</h2>`;
  html += `<div class="addr">${a.available
    ? escapeHtml(a.value.label) : 'no address record'}</div>`;

  html += `<div class="sect"><h3>Location</h3>`;
  html += kv('Latitude', body.query.lat.toFixed(6));
  html += kv('Longitude', body.query.lon.toFixed(6));
  if (a.available) {
    html += kv('Postcode', escapeHtml(a.value.postcode || '—'));
    html += kv('Country', escapeHtml(a.value.country || '—'));
    html += provBlock(a.provenance);
  } else { html += na(a); }
  html += `</div>`;

  html += `<div class="sect"><h3>Building footprint ${
    b.available ? badge(b.classification) : ''}</h3>`;
  if (b.available && m.available) {
    html += kv('Footprint area', `${m.value.footprint_area_m2} m²`);
    html += kv('Perimeter', `${m.value.perimeter_m} m`);
    html += kv('Corners', m.value.vertices);
    html += kv('OSM id', escapeHtml(b.value.properties.osm_id));
    html += provBlock(m.provenance);
  } else { html += na(b.available ? m : b); }
  html += `</div>`;

  html += `<div class="sect"><h3>Storeys &amp; height</h3>`;
  if (st.available) {
    if (st.value.levels != null) html += kv('Storeys (OSM tag)', st.value.levels);
    if (st.value.height_m != null) html += kv('Height (OSM tag)', `${st.value.height_m} m`);
    html += provBlock(st.provenance);
  } else { html += na(st); }
  html += `</div>`;

  html += `<div class="sect"><h3>Elevation ${badge('derived')}</h3>` +
    `<div id="elevSlot"><div class="kv"><span>Ground</span>` +
    `<span>measuring…</span></div></div></div>`;

  if (body.height_cross_check) {
    const c = body.height_cross_check;
    html += `<div class="sect"><h3>Cross-check</h3>`;
    html += kv('LIDAR', `${c.lidar_m} m`);
    html += kv('OSM tag', `${c.osm_tag_m} m`);
    html += kv('Difference', `${c.difference_m} m`);
    html += kv('Agree', c.agree ? 'yes' : 'NO — treat both as unconfirmed');
    html += `</div>`;
  }

  if (b.available) {
    html += `<div class="sect"><button id="openTwinBtn" style="width:100%;
      background:var(--accent);color:#111;border:0;border-radius:9px;
      padding:10px;font:600 13px inherit;cursor:pointer">
      Open digital twin &amp; design</button></div>`;
  }

  html += `<div class="sect"><h3>Parcel</h3>`;
  html += body.parcel.available ? kv('Available', 'yes') : na(body.parcel);
  html += `</div>`;

  const caps = body.capabilities.layers;
  html += `<div class="sect"><h3>Data available in ${
    escapeHtml(body.capabilities.country || 'this country')}</h3>`;
  for (const [layer, c] of Object.entries(caps)) {
    const colour = c.level === 'AVAILABLE' ? 'var(--user)'
      : c.level === 'LIMITED' ? 'var(--accent)' : 'var(--bad)';
    html += `<div class="kv"><span>${layer}</span>` +
      `<span style="color:${colour}">${c.level}</span></div>`;
  }
  html += `<details><summary>Why</summary><div class="prov">` +
    Object.entries(caps).map(([l, c]) =>
      `<div><code>${l}</code>: ${escapeHtml(c.note || '')}</div>`).join('') +
    `</div></details></div>`;

  el.innerHTML = html;
  const btn = document.getElementById('openTwinBtn');
  if (btn) btn.onclick = () => openTwin(body.query.lat, body.query.lon);
}

async function fetchElevation(lat, lon) {
  const slot = () => document.getElementById('elevSlot');
  if (slot()) slot().innerHTML =
    '<div class="kv"><span>Ground</span><span>measuring…</span></div>';
  const { body } = await api(`/api/elevation?lat=${lat}&lon=${lon}`);
  const el = slot();
  if (!el) return;
  el.innerHTML = body.available
    ? kv('Ground', `${body.value.ground_m_aod} m AOD`) +
      kv('Surface', `${body.value.surface_m_aod} m AOD`) +
      kv('Height above ground', `${body.value.height_above_ground_m} m`) +
      provBlock(body.provenance)
    : na(body);
}

/* --- wiring ---------------------------------------------------------- */
$('go').onclick = search;
$('q').addEventListener('keydown', (e) => { if (e.key === 'Enter') search(); });

map.on('click', ({ lon, lat, hit }) => {
  if (hit) buildings.selectedId = hit.feature.id;
  selectProperty(lon, lat);
});

let moveTimer = null;
map.on('move', () => {
  clearTimeout(moveTimer);
  moveTimer = setTimeout(() => { loadBuildings(false); loadImagery(false); },
                         320);
  const sb = scaleBar(map.metresPerPixel());
  $('scaleTxt').textContent =
    `${sb.label} · ${map.metresPerPixel().toFixed(3)} m/px · z${map.zoom.toFixed(1)}`;
  $('bar').style.width = sb.px + 'px';
});

const drive = setupDrive({
  map, api, status, credit,
  target: () => $('q').value.trim() || (lastPicked && lastPicked.join(',')),
});

buildImageryPicker();
initTwinUI();
loadImagery(false);
map.emit('move', map.viewState());

/* Expose for the test harness — assertions run against the real engine
 * state, not against a screenshot. */
window.__twin = { map, buildings, selection, surface, street, drive,
                  loadBuildings,
                  loadImagery, selectProperty, scaleBar,
                  setImagery: (k) => { imagerySource = k; return loadImagery(true); } };
