# Property Digital Twin — platform

Worldwide, source-traceable property data with its own map engine.

    pip install flask requests pillow numpy
    python3 -m twin.api          # http://127.0.0.1:8000

### Address to house

Typing a house number and postcode needs three things set up once:

1. A free key from get-energy-performance-data.communities.gov.uk, in the
   environment as `BUILDING_EPC_API_KEY`. The register's measured room sizes
   are open data; its address lines are not, so they are compared and never
   stored or shown. Clear that use with Ordnance Survey before selling it.
2. The address-point index, from OS Open UPRN (a large download):

       python3 -m twin.uprn build --download --near 52.48,-1.90 --km 40

   Leave out `--near` and `--km` for the whole of Great Britain.
3. Blender 4.2 or newer on the PATH, for the Render button. Rendering is
   local and works with the network unplugged.

A house that is really several (a two-storey half of a pair, a flat-roofed
side extension, a kitchen across the back) is read in parts from the height
survey by `parts.py`, each with its own size, height and roof, good to about
half a metre. Next door counts as attached even when the map draws it as an
outline of its own.

What comes back measured: position, size, storeys, the slope of the ground
and the roof's shape, pitch and height. What does not: window and door
layout, brick, tiles, chimney and garden. No open source records those, so
they are drawn as typical, listed under every picture, and set by eye in
"Make it match the real house": bricks, tiles, sills, window openers,
curtains, the door and what is round it, chimneys, a slabbed front, steps
down the side and planters, a bay, a glazed porch and garage under a tiled
lean-to, render upstairs, brick-edged windows. `frontage.py` lays the slabs
and steps on the surveyed ground and `facade.py` builds the bay, porch and
garage; their sizes are ordinary ones, not measured ones. The
choices are kept in `~/.twin/looks.json` on this machine (`remember.py`), so
the same address opens looking right next time.

## What is real here

Every real-world value carries a `Provenance` record (provider, dataset,
identifier, licence, retrieval and observation dates, accuracy,
confidence, processing method, and the chain back to the measurement).
Anything absent is an explicit `Missing` rendering as DATA NOT AVAILABLE
with the reason and who was asked. Nothing is defaulted, estimated
silently, or invented.

Geometry is classified `verified` / `derived` / `estimated` / `user` and
coloured accordingly on screen; the four never look alike.

## Data sources (see licences.py for the full registry)

| source | layer | licence |
|---|---|---|
| postcodes.io | UK postcode -> centroid | OGL v3.0 |
| Nominatim (OSM) | worldwide geocoding | ODbL data / endpoint policy |
| Overpass (OSM) | worldwide building footprints | ODbL data / endpoint policy |
| EA National LIDAR | England elevation, 1 m DSM/DTM; read from the open copy converted by Rebalance Earth on Source Cooperative, then from the EA service | OGL v3.0 |
| EPC register | rooms measured on site, storeys, age, wall type | OGL v3.0 (address lines excluded) |
| OS Open UPRN | position of every address | OGL v3.0 |

`licences.check()` refuses a use the terms do not grant. Esri World
Imagery is in the registry precisely so it can be refused for export and
commercial use — see STAGE 0.

## Tests

    python3 -m unittest twin.test_twin          # 240 offline
    TWIN_LIVE=1 python3 -m unittest twin.test_twin.TestLive   # 6 live
    python3 -m unittest twin.test_house         # 98 offline: address, parts, roof, ground, render
    node twin/e2e.js                            # 19 browser E2E
    node twin/e2e_twin.js                       # 55 browser E2E, the editor
    node twin/e2e_house.js                      # 16 browser E2E, address and render
    python3 -m unittest twin.test_maps          # 33 offline: street map, outlines, directions
    node twin/e2e_maps.js                       # 18 browser E2E, street map, directions

## Street map and directions

Free tools, no key, no account. One command gets everything the app keeps on
your own machine, and leaves alone what is already there:

    pip install osmium
    python3 -m twin.offline           # about 235 MB, and 620 MB for addresses
    python3 -m twin.offline --fresh   # newer maps, every month or two

| part | on its own | needs |
|---|---|---|
| street map, 40 km round Birmingham | `python3 -m twin.streetmap get` | the `pmtiles` program, or Go to build it |
| house outlines and streets | `python3 -m twin.outlines build` | `pip install osmium` |
| directions | `python3 -m twin.routes get` | Java 17+ |
| address index | `python3 -m twin.uprn build --download` | |

| tool | what it does here |
|---|---|
| OpenStreetMap | the map data behind all of it, and the building outlines |
| MapLibre GL JS | draws the street map in the browser (`web/vendor`, `web/street.js`) |
| Protomaps | the streets as one file on this machine, so they work with no signal |
| OpenFreeMap | everywhere the file does not cover, over the net, through our server |
| GraphHopper | plans the drive to the job, on this machine (`routes.py`, needs Java 17+) |

Without the downloads the app still runs: the street map comes from
OpenFreeMap, outlines from a public Overpass server (seconds to half a minute
for a new address, instead of milliseconds), and Directions says what is
missing.

- **The street map is a picture.** Our own engine still decides which building
  was tapped, and nothing is measured off the map.
- **Nobody is told where you are looking** inside the downloaded area. Outside
  it, OpenFreeMap sees which squares are asked for, from this server.
- **Drive times are for clear roads.** There is no live traffic.
- **Outlines and roads cover Birmingham and the near Black Country** (52.38 to
  52.63 N, 2.20 to 1.70 W). For more, give `twin.outlines build --pbf` and
  `twin.routes get --roads` a bigger OpenStreetMap extract.
- **A house newer than the download is still found.** Outside the area, or
  where the stored map has no building at the address, the live server is
  asked instead.

Openrouteservice does the same job as GraphHopper and is not used. Organic
Maps, CoMaps and OsmAnd are phone apps on the same map data; there is nothing
in them to build in.

## Imagery

Free worldwide house-scale *photographic* imagery does not exist — every
provider that has it pays for it. So:

1. **We render our own** for England from Environment Agency LIDAR (OGL,
   no key, 1 m). Not a photo: a shaded surface model where every pixel
   has a height behind it. Roof planes, ridges, hips, dormers and garden
   levels read directly.
2. **Open photographic sources** where a country publishes them — USGS
   (US, public domain, sub-metre).
3. **Your own key** for the commercial providers, all of which have free
   developer tiers permitting commercial use:

   | env var | provider | resolution |
   |---|---|---|
   | `ARCGIS_API_KEY` | Esri World Imagery | 0.3 m |
   | `MAPBOX_TOKEN` | Mapbox Satellite | 0.3 m |
   | `MAPTILER_KEY` | MapTiler Satellite | 0.5 m |
   | `OS_DATA_HUB_KEY` | Ordnance Survey (GB) | 0.25 m |

Keys live on the server and are never sent to a browser; tiles are
proxied through `/api/tiles/<source>/{z}/{x}/{y}`. Sources whose licence
forbids the use are disabled in the picker with the reason shown.

## Stages 2-5: the editable twin

Tap a building on the map, press **Open digital twin**. One authoritative
model (`model.py`) drives three views; there is no second geometry to
keep in sync.

- **Stage 2 — property engine + the join.** A real footprint becomes a
  `Building`: minimum-area rectangle (not an axis-aligned bbox, which is
  25% too big on a rotated house), storeys from an OSM tag if there is
  one, else derived from LIDAR height, else flagged as a guess that must
  be corrected. `design.py` runs it through the existing building/
  engine for the regulations gate and the bill of quantities.
- **Stage 3 — 3D.** `render3d.js`: our own WebGL, no dependency. Orbit,
  pinch, six standard views, orthographic/perspective, and a real sun
  position (NOAA) for shadow studies. Geometry is coloured by
  classification, so a guessed storey never looks surveyed.
- **Stage 4 — the editor.** Every change is a validated `Command`:
  buttons, a dragged wall, or plain English all produce the same object.
  Undo/redo by REPLAY (not inverse), named versions, and refusals that
  say what is wrong and leave the model untouched.
- **Stage 5 — floor plans.** `plan.js` renders `design.floor_plan()` —
  the same blocks the 3D extrudes. Walls at real thickness, dimension
  strings, a north arrow that knows the building's true bearing, level
  switching, and drag-to-edit that goes through the same command path.

    node twin/e2e_twin.js      # 18 browser tests over stages 2-5

## Pricing

`building/estimate.py` turns a measured bill into a builder's estimate:
materials, labour by trade with hours, preliminaries, overhead and
profit, contingency, professional fees, VAT and a **range**.

Three things keep it honest:

1. **It declares its coverage.** Ten standard work packages; the
   estimate says which are priced and which are missing, and a partial
   bill is labelled PARTIAL with the exclusions listed.
2. **It declares its rate provenance.** Shipped rates are indicative and
   say so on every estimate. Your own rates, or invoice-derived rates
   through `prices.py`, replace them and the estimate reports the mix.
3. **It sanity-checks itself in £/m².** Small domestic work costs
   £1,800–£3,200/m²; an estimate landing outside that band says so in
   words, and tells you whether the cause is missing work or low rates.

**Calibration** is the feature that makes it yours:

    card, report = estimate.calibrate(bill, gia_m2, known_per_m2=2200)

One job you have really done, and every rate is scaled to your business.
Region (12 UK regions) and VAT basis (20% / 5% / 0%, per HMRC Notice
708) are selectable in the UI.
