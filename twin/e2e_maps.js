/* The street map and directions, in a real browser against the real server.
 * Needs the map file and the route planner (see README, "Street map"). */
const { chromium } = require('playwright');

const BASE = process.env.TWIN_BASE || 'http://127.0.0.1:8767';
const results = [];
const check = (name, cond, detail = '') =>
  results.push({ name, ok: !!cond, detail: String(detail).slice(0, 200) });

const settled = (page) => page.evaluate(() => new Promise((r) => {
  const g = window.__twin.street.gl;
  const t = setTimeout(() => r(false), 12000);
  const done = () => { clearTimeout(t); r(true); };
  if (g.loaded()) done(); else g.once('idle', done);
}));

/* How many colours the street map really painted: one means nothing did. */
const colours = (page) => page.evaluate(() => {
  const { gl } = window.__twin.street, c = gl.getCanvas();
  const t = document.createElement('canvas');
  t.width = t.height = 64;
  gl.redraw();
  t.getContext('2d').drawImage(c, 0, 0, 64, 64);
  const d = t.getContext('2d').getImageData(0, 0, 64, 64).data;
  const seen = new Set();
  for (let i = 0; i < d.length; i += 4) seen.add(d[i] << 16 | d[i + 1] << 8 | d[i + 2]);
  return seen.size;
});

(async () => {
  const browser = await chromium.launch({
    executablePath: '/opt/pw-browsers/chromium',
    args: ['--no-sandbox', '--use-gl=swiftshader'] });
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  const errors = [], offsite = [];
  let cut = false;
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.route('**', (route) => {
    const u = route.request().url();
    if (!u.startsWith(BASE) && !/^(data|blob):/.test(u)) {
      offsite.push(u); return route.abort();
    }
    if (cut && u.includes('/online/')) return route.abort();
    return route.continue();
  });
  await page.goto(BASE);
  await page.waitForFunction(() => window.__twin &&
    (window.__twin.street.gl || window.__twin.street.failed), null, { timeout: 20000 });
  const using = () => page.evaluate(() => window.__twin.street.using);
  const go = async (lon, lat, z) => {
    await page.evaluate(([a, b, c]) => window.__twin.map.setView([a, b], c), [lon, lat, z]);
    await page.waitForTimeout(100);
    await page.waitForFunction(() => !window.__twin.street.loading, null, { timeout: 15000 });
    return settled(page);
  };

  await settled(page);
  check('the country opens on the online map', await using() === 'online');
  check('and it is really drawn', await colours(page) > 8, await colours(page));

  await go(-1.8476, 52.4856, 17);
  check('close in, the file on this machine takes over', await using() === 'local');
  check('and it is really drawn', await colours(page) > 8, await colours(page));
  check('the credit names who made THIS map',
        /Protomaps/.test(await page.innerText('#attrib')) &&
        !/OpenFreeMap/.test(await page.innerText('#attrib')),
        await page.innerText('#attrib'));

  let worst = 0;
  for (const [lon, lat, z] of [[-1.8476, 52.4856, 19], [-1.9026, 52.4796, 16.37],
                               [-2.02, 52.5, 12.6], [-0.12, 51.5, 14.2]]) {
    await go(lon, lat, z);
    worst = Math.max(worst, await page.evaluate(([a, b]) => {
      const { map, street } = window.__twin, v = map.bounds();
      let w = 0;
      for (const p of [[v[0], v[1]], [v[2], v[3]], [a, b]]) {
        const s = map.toScreen(p[0], p[1]), g = street.gl.project(p);
        w = Math.max(w, Math.hypot(s[0] / map.pixelRatio - g.x,
                                   s[1] / map.pixelRatio - g.y));
      }
      return w;
    }, [lon, lat]));
  }
  check('houses sit on the streets to within half a pixel', worst < 0.5, worst);
  check('outside the file, the online map takes over', await using() === 'online');

  cut = true;
  await go(-1.8476, 52.4856, 18);
  check('with no signal the local streets still draw',
        await using() === 'local' && await colours(page) > 8);
  await go(-1.84, 52.48, 9);
  check('and it stays on them rather than going blank', await using() === 'local',
        await using());
  check('still crediting the map that is on screen',
        /Protomaps/.test(await page.innerText('#attrib')),
        await page.innerText('#attrib'));
  cut = false;

  await page.selectOption('#imagery', 'none');
  check('a plain background is still there to be chosen',
        await page.evaluate(() => !window.__twin.map.backdrop &&
          getComputedStyle(document.getElementById('street')).display === 'none') &&
        !/Protomaps|OpenFreeMap/.test(await page.innerText('#attrib')));
  await page.selectOption('#imagery', 'street');

  await page.fill('#q', 'B8 3AY');
  await page.click('#driveBtn');
  await page.fill('#from', 'B1 1BB');
  await page.press('#from', 'Enter');
  await page.waitForSelector('.driveHead', { timeout: 30000 });
  const head = await page.innerText('.driveHead');
  const mi = parseFloat(head.split('·')[1]);
  check('a drive across town is a sensible time and distance',
        /^\d+ min · \d/.test(head) && mi > 2.5 && mi < 8, head);
  check('it warns that it cannot see traffic',
        /traffic/.test(await page.innerText('#driveOut')));
  check('the line is drawn, and a tap still goes to the house',
        await page.evaluate(() => {
          const { map, drive } = window.__twin;
          const c = drive.line.data.geometry.coordinates;
          const p = c[c.length >> 1];
          const hit = map.hitTest(p[0], p[1]);
          return c.length > 20 && !(hit && /^route/.test(hit.layer));
        }));
  await page.click('#driveBtn');
  check('closing directions takes the line away',
        await page.evaluate(() => window.__twin.drive.line.data === null));

  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(300);
  check('nothing runs off the side of a phone', await page.evaluate(() =>
    ['go', 'driveBtn', 'q'].every((id) => {
      const r = document.getElementById(id).getBoundingClientRect();
      return r.left >= 0 && r.right <= innerWidth && r.width > 20;
    })));

  check('nothing was fetched from anybody else', !offsite.length, offsite[0]);
  check('no page errors', !errors.length, errors[0]);
  await browser.close();
  const bad = results.filter((r) => !r.ok);
  for (const r of results) {
    console.log(`${r.ok ? 'ok  ' : 'FAIL'} ${r.name}${r.ok ? '' : '  -> ' + r.detail}`);
  }
  console.log(`${results.length - bad.length}/${results.length} passed`);
  process.exit(bad.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
