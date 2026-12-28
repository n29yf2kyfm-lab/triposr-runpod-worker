# Bundled libraries

Served from here so the page never talks to anyone else and still works with
no signal. Files are exactly as published; do not edit them.

| file | what | version | licence |
|---|---|---|---|
| `maplibre-gl.mjs`, `maplibre-gl-worker.mjs`, `maplibre-gl.css` | MapLibre GL JS, draws the street map | 6.23.1 | BSD-3-Clause |
| `pmtiles.js` | reads the map file on this machine | 4.5.0 | BSD-3-Clause |
| `basemaps.mjs` | Protomaps' map style | 5.7.2 | BSD-3-Clause |
| `sprite-light*` | map symbols, from protomaps/basemaps-assets v4 | v4 | MIT (derived from tangrams/icons, © 2017 Mapzen) |

To update: `npm pack <name>`, copy the same files out of `dist/`, and run
`node twin/e2e_maps.js`.
