/* Typing an address opens that house; the Render button gives a picture.
 *
 * Drives the real page. The address register and the renderer are stubbed
 * at the network edge, because one needs a key and the other two minutes;
 * both have their own tests in test_house.py. What is under test here is
 * the page: does it send the right thing, and does it show what came back.
 *
 *   TWIN_BASE=http://127.0.0.1:8000 node twin/e2e_house.js
 */
const { chromium } = require('playwright');
const BASE = process.env.TWIN_BASE || 'http://127.0.0.1:8000';
const HOUSE = { lat: 52.485590875, lon: -1.8474998 };
let pass = 0, total = 0;
function check(name, ok, detail) {
  total += 1; pass += ok ? 1 : 0;
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? '  — ' + detail : ''}`);
}
const json = (o) => ({ contentType: 'application/json', body: JSON.stringify(o) });
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk'
  + 'YPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==', 'base64');

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
  const errs = [];
  page.on('pageerror', (e) => errs.push(e.message));

  let search = { available: true, value: [{ type: 'house', label: '9, AB1 2CD',
    postcode: 'AB1 2CD', number: '9', ...HOUSE }] };
  await page.route('**/api/search?**', (r) => r.fulfill(json(search)));
  let asked = null;
  await page.route('**/api/project', (r) => {
    asked = JSON.parse(r.request().postData());
    r.continue({ postData: JSON.stringify(HOUSE) });
  });
  await page.goto(BASE + '/');
  await page.fill('#q', '9 High St AB1 2CD');
  await page.click('#go');
  await page.waitForFunction(() => window.__twinUI && window.__twinUI.project,
                             null, { timeout: 60000 });
  check('a typed address opens that house with no second click',
        asked && asked.postcode === 'AB1 2CD' && asked.number === '9',
        JSON.stringify(asked));

  // The app remembers what it was told about a house. Start from a clean one.
  const forget = async () => {
    await page.waitForSelector('#hist .hrow', { state: 'attached' });
    for (let i = 0; i < 12 && !await page.isDisabled('#undo'); i += 1) {
      await Promise.all([page.waitForResponse((r) => /\/undo$/.test(r.url())),
                         page.evaluate(() => document.getElementById(
                           'undo').click())]);
      await page.waitForTimeout(150);
    }
  };
  await forget();

  await page.click('#tabs button[data-tab="3d"]');
  await page.waitForTimeout(500);
  const count = () => page.evaluate(() => window.__twinUI.viewer.vertices);
  const real = await count();
  await page.check('#plainView');
  const plain = await count();
  await page.uncheck('#plainView');
  check('the live 3D is a house, and Plain is the bare blocks',
        real > 20 * plain && plain > 0 && await count() === real,
        `${real} v ${plain} vertices`);
  const kept = await page.evaluate(() => {
    const v = window.__twinUI.viewer;
    const before = [v.yaw, v.pitch, v.dist, v.vertices].join();
    v.capture();
    return before === [v.yaw, v.pitch, v.dist, v.vertices].join();
  });
  check('capturing for the picture check leaves the view as it was', kept);

  // What no record says, somebody looking at the house can.
  const row = (k) => page.evaluate((name) => {
    const s = document.querySelector(`[data-look="${name}"]`);
    return { value: s.value, guess: /guess/.test(s.parentNode.textContent) };
  }, k);
  const wall = await row('wall_material');
  check('a brick colour nobody has seen is marked as a guess', wall.guess,
        JSON.stringify(wall));
  const pick = async (k, v) => {
    await Promise.all([
      page.waitForResponse((r) => /\/command$/.test(r.url()),
                           { timeout: 8000 }),
      page.selectOption(`[data-look="${k}"]`, v)]);
    await page.waitForFunction(([name, want]) => {
      const s = document.querySelector(`[data-look="${name}"]`);
      return s && s.value === want && !/guess/.test(s.parentNode.textContent);
    }, [k, v], { timeout: 8000 }).catch(() => {});
    return row(k);
  };
  const render = await pick('wall_material', 'render');
  check('choosing it sticks, and it is no longer a guess',
        render.value === 'render' && !render.guess, JSON.stringify(render));
  const hip = await pick('roof_kind', 'hipped');
  const kind = await page.evaluate(
    () => window.__twinUI.project.building.blocks[0].roof.kind);
  check('a hipped roof stays hipped', hip.value === 'hipped'
        && kind === 'hipped' && !hip.guess, `${kind} ${JSON.stringify(hip)}`);

  await pick('front', 'slabs');
  const steps = await pick('side_steps', '6');
  const mats = await page.evaluate(
    () => window.__twinUI.project.look.meshes.map((m) => m.mat));
  check('a slabbed front is slabbed on screen too', steps.value === '6'
        && mats.includes('slab') && !mats.includes('drive'), mats.join());

  const again = await page.evaluate(async (h) => (await fetch('/api/project', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(h) })).json(), HOUSE);
  check('opening the same house again remembers what it was told',
        again.building.materials.front === 'slabs'
        && again.building.blocks[0].roof.kind === 'hipped',
        JSON.stringify(again.building.materials));

  let sent = null, polls = 0, reply = { available: true, state: 'running' };
  await page.route('**/api/project/*/render', (r) => {
    if (r.request().method() === 'POST') {
      sent = JSON.parse(r.request().postData());
      return r.fulfill(json(reply));
    }
    polls += 1;
    return r.fulfill(json(polls < 2 ? { state: 'running', seconds: 2 }
      : { available: true, state: 'done', seconds: 4, image: '/fake.png',
          report: { caption: 'MEASURED GEOMETRY', assumed: ['roof type and pitch'],
                    sun_at: '21 June, 15:30 UTC' } }));
  });
  await page.route('**/fake.png', (r) => r.fulfill(
    { contentType: 'image/png', body: PNG }));
  await page.click('#rendBtn');
  await page.waitForTimeout(300);
  check('the button cannot be pressed twice', await page.isDisabled('#rendBtn'));
  await page.waitForSelector('#rendWrap:not([hidden])', { timeout: 15000 });
  const cap = await page.textContent('#rendCap');
  check('the picture says what was assumed', /roof type and pitch/.test(cap), cap);
  check('street view sends no camera', sent.view === 'street' && !('yaw' in sent));
  check('and the button is ready again', await page.isEnabled('#rendBtn'));

  await page.selectOption('#rendView', 'screen');
  polls = 0;
  await page.click('#rendBtn');
  await page.waitForTimeout(400);
  const cam = await page.evaluate(() => {
    const v = window.__twinUI.viewer; return [v.yaw, v.pitch, v.dist, v.target[1]];
  });
  check('"as on screen" sends the camera on screen',
        JSON.stringify([sent.yaw, sent.pitch, sent.dist, sent.look_z])
          === JSON.stringify(cam), JSON.stringify(sent));
  await page.waitForFunction(() => !document.getElementById('rendBtn').disabled,
                             null, { timeout: 15000 });

  reply = { available: false, reason: 'Blender is not on PATH' };
  await page.click('#rendBtn');
  await page.waitForFunction(() => /not on PATH/.test(
    document.getElementById('rendNote').textContent), null, { timeout: 5000 })
    .then(() => check('a machine without Blender says so', true))
    .catch(() => check('a machine without Blender says so', false));

  await forget();
  await page.click('#close').catch(() => {});
  search = { available: true, house: { reason: 'no certificate for number 9' },
             value: [{ type: 'postcode', label: 'AB1 2CD', ...HOUSE }] };
  asked = null;
  await page.evaluate(() => {
    document.getElementById('workspace').style.display = 'none';
  });
  await page.fill('#q', '9 High St AB1 2CD');
  await page.click('#go');
  await page.waitForFunction(() => /no certificate for number 9/.test(
    document.body.innerText), null, { timeout: 8000 })
    .then(() => check('a door that is not on record is explained', !asked))
    .catch(() => check('a door that is not on record is explained', false));
  check('no page errors', !errs.length, errs.join(' | '));
  console.log(`${pass}/${total} passed`);
  await browser.close();
  process.exit(pass === total ? 0 : 1);
})().catch((e) => { console.error('FAIL', e.message); process.exit(1); });
