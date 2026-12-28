/* Directions: from wherever the van is to the house in the search box.
 * Planned on this machine (see routes.py), drawn by our own engine. */
'use strict';

import { GeoJSONLayer, bboxOf } from './engine.js';

const KEEP = 'twin.driveFrom';

export function miles(m) {
  const mi = m / 1609.344;
  return mi < 0.1 ? `${Math.max(10, Math.round(m / 0.9144 / 10) * 10)} yd`
    : `${mi.toFixed(mi < 10 ? 1 : 0)} mi`;
}

export function minutes(s) {
  const m = Math.max(1, Math.round(s / 60));
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

export function setupDrive({ map, api, status, credit, target }) {
  const $ = (id) => document.getElementById(id);
  const casing = map.addLayer(new GeoJSONLayer('route-edge', {
    zIndex: 14, style: { stroke: '#ffffff', width: 9, halo: false } }));
  const line = map.addLayer(new GeoJSONLayer('route', {
    zIndex: 15, style: { stroke: '#1a66d6', width: 5.5, halo: false } }));
  /* A road past the house must never be what a tap on the house picks. */
  casing.hit = line.hit = () => null;

  function clear() {
    casing.data = line.data = null;
    $('driveOut').textContent = '';
    credit('route', null);
    map.render();
  }

  function open(on) {
    $('drive').hidden = !on;
    $('driveBtn').classList.toggle('on', on);
    $('driveBtn').setAttribute('aria-expanded', String(on));
    if (on) $('from').focus(); else clear();
  }

  async function plan() {
    const from = $('from').value.trim(), to = target();
    if (!from) { $('from').focus(); return; }
    if (!to) {
      status('Type where the job is in the search box, or tap a house', 5000);
      return;
    }
    $('driveGo').disabled = true;
    $('driveOut').textContent = 'Planning…';
    const { body } = await api('/api/route?from=' + encodeURIComponent(from) +
                               '&to=' + encodeURIComponent(to));
    $('driveGo').disabled = false;
    if (!body.available) {
      clear();
      $('driveOut').textContent = `No route: ${body.reason || 'no answer'}.` +
        (body.reason && /downloaded yet/.test(body.reason) && body.detail
          ? ` ${body.detail}` : '');
      return;
    }
    try { localStorage.setItem(KEEP, from); } catch (e) { /* private mode */ }
    const v = body.value;
    casing.data = line.data = { type: 'Feature', geometry: v.geometry,
                                properties: {} };
    credit('route', body.attribution);
    const out = $('driveOut');
    out.textContent = '';
    const head = document.createElement('div');
    head.className = 'driveHead';
    head.textContent = `${minutes(v.time_s)} · ${miles(v.distance_m)}`;
    const note = document.createElement('div');
    note.className = 'sub';
    note.textContent = body.note;
    const turns = document.createElement('details');
    const sum = document.createElement('summary');
    sum.textContent = `${v.steps.length} steps`;
    const list = document.createElement('ol');
    for (const s of v.steps) {
      const li = document.createElement('li');
      li.textContent = s.text + (s.distance_m ? ` · ${miles(s.distance_m)}` : '');
      list.appendChild(li);
    }
    turns.append(sum, list);
    out.append(head, note, turns);
    map.fitBounds(bboxOf(v.geometry) || v.bbox, 0.3);
  }

  try { $('from').value = localStorage.getItem(KEEP) || ''; } catch (e) { /* */ }
  $('driveBtn').onclick = () => open($('drive').hidden);
  $('driveGo').onclick = plan;
  $('from').addEventListener('keydown', (e) => { if (e.key === 'Enter') plan(); });
  return { plan, clear, open, line };
}
