/* The street map: MapLibre GL JS drawing free OpenStreetMap maps, under
 * our own engine.
 *
 * It is a PICTURE. It takes no taps, owns no camera and answers no question
 * about which house is which; engine.js does all three and tells this file
 * where to look. So a fault in here costs the backdrop and nothing else, and
 * the page carries on without it.
 *
 * Everything it loads comes from this server: the libraries from vendor/,
 * the map from a file on this machine, or from OpenFreeMap by way of
 * /api/streetmap/online.
 */
'use strict';

const LIB = '/vendor/';
/* The file covers one area. Zoomed out past this the window is wider than
 * the area, and OpenFreeMap has the rest of the country. */
const LOCAL_FROM_ZOOM = 11;
/* MapLibre counts zoom in 512-pixel squares, our engine in 256. */
const ZOOM_STEP = 1;
/* The device's own letters: no font files to fetch, no signal needed. */
const FONT = ['-apple-system', 'Segoe UI', 'Roboto', 'Noto Sans', 'sans-serif'];

const here = (path) => new URL(path, location.origin).href;

function lettered(layers) {
  for (const l of layers) {
    if (l.type === 'symbol' && l.layout && l.layout['text-field']) {
      l.layout['text-font'] = FONT;
    }
  }
  return layers;
}

function script(src) {
  return new Promise((ok, bad) => {
    const s = document.createElement('script');
    s.src = src;
    s.onload = ok;
    s.onerror = () => bad(new Error('could not load ' + src));
    document.head.appendChild(s);
  });
}

export class StreetMap {
  /* engine: our MapEngine. box: the element under its canvas. onChange is
   * told which credit line belongs on screen, or null for none. */
  constructor(engine, box, onChange) {
    this.engine = engine;
    this.box = box;
    this.onChange = onChange || (() => {});
    this.on = false;
    this.using = null;             // 'local' | 'online': what is ON SCREEN
    this.loading = null;           // and what is on its way to replace it
    this.gl = null;
    this.failed = null;
    this.netDown = false;
    engine.on('render', () => this.follow());
  }

  async show(on) {
    this.on = on;
    this.box.style.display = on ? 'block' : 'none';
    if (on && !this.gl && !this.failed) {
      try {
        await (this._booting ||= this._boot());
      } catch (e) {
        this.failed = String(e && e.message || e);
        console.warn('street map unavailable:', this.failed);
      }
    }
    this.engine.backdrop = this.on && !!this.gl;
    this.onChange(this.engine.backdrop ? this.credit() : null);
    this.engine.render();
  }

  credit() {
    const s = this.using && this.sources[this.using];
    return s ? s.attribution : null;
  }

  async _boot() {
    const r = await fetch('/api/streetmap');
    this.sources = await r.json();
    const css = document.createElement('link');
    css.rel = 'stylesheet';
    css.href = LIB + 'maplibre-gl.css';
    document.head.appendChild(css);
    const [ml, base] = await Promise.all([
      import(LIB + 'maplibre-gl.mjs'),
      this.sources.local ? import(LIB + 'basemaps.mjs') : null,
      this.sources.local ? script(LIB + 'pmtiles.js') : null]);
    ml.setWorkerUrl(here(LIB + 'maplibre-gl-worker.mjs'));
    this.base = base;
    if (this.sources.local) {
      ml.addProtocol('pmtiles', new window.pmtiles.Protocol().tile);
    }
    const { which, style } = await this._load(this._wanted());
    this.using = which;
    const c = this.engine.centre;
    const gl = new ml.Map({
      container: this.box, style, center: [c[0], c[1]],
      zoom: Math.max(0, this.engine.zoom - ZOOM_STEP), maxZoom: 22,
      interactive: false, attributionControl: false, fadeDuration: 0,
      pixelRatio: this.engine.pixelRatio,
    });
    gl.on('error', (e) => {
      this.lastError = String(e.error && e.error.message || e.error || e);
      if (this.using === 'online' && this.sources.local && !this.netDown) {
        this._lostSignal();
        this.follow();
      }
    });
    this.gl = gl;
  }

  /* Ordinary on a building site. The file on this machine carries on, and
   * the online map is tried again in a minute. */
  _lostSignal() {
    this.netDown = true;
    setTimeout(() => { this.netDown = false; this.follow(); }, 60000);
  }

  async _load(which) {
    try {
      return { which, style: await this._style(which) };
    } catch (e) {
      if (which === 'local' || !this.sources.local) throw e;
      this._lostSignal();
      return { which: 'local', style: await this._style('local') };
    }
  }

  _wanted() {
    const l = this.sources.local, [x, y] = this.engine.centre;
    const inside = l && x >= l.bounds[0] && x <= l.bounds[2] &&
      y >= l.bounds[1] && y <= l.bounds[3];
    if (l && (this.netDown || inside && this.engine.zoom >= LOCAL_FROM_ZOOM)) {
      return 'local';
    }
    return 'online';
  }

  async _style(which) {
    if (which === 'online') {
      const r = await fetch(this.sources.online.url);
      if (!r.ok) throw new Error('no signal, and no map file on this machine');
      const s = await r.json();
      s.sprite = here(s.sprite);
      for (const src of Object.values(s.sources)) {
        /* Not new URL(): it would escape the {z}/{x}/{y} MapLibre fills in. */
        src.tiles = src.tiles.map((t) => location.origin + t);
      }
      lettered(s.layers);
      return s;
    }
    const flavour = this.base.namedFlavor('light');
    return {
      version: 8, sprite: here(LIB + 'sprite-light'),
      sources: { streets: {
        type: 'vector', url: 'pmtiles://' + here(this.sources.local.url) } },
      layers: lettered(this.base.layers('streets', flavour, { lang: 'en' })),
    };
  }

  /* Put the picture exactly under the engine's view, in the same frame:
   * a backdrop one frame late slides about under the houses. */
  follow() {
    if (!this.on || !this.gl) return;
    const want = this._wanted();
    if (want !== this.using && !this.loading) {
      this.loading = want;
      this._load(want).then(({ which, style }) => {
        if (which !== this.using) {
          this.gl.setStyle(style, { diff: false });
          this.using = which;
          if (this.on) this.onChange(this.credit());
        }
        this.loading = null;
        this.follow();             // the view may have moved on meanwhile
      }).catch((e) => { this.loading = null; this.lastError = String(e); });
    }
    const c = this.engine.centre;
    this.gl.jumpTo({ center: [c[0], c[1]],
                     zoom: Math.max(0, this.engine.zoom - ZOOM_STEP) });
    this.gl.redraw();
  }
}
