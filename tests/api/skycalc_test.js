// web/skycalc.js against known dates (fixed instants, no clock, no network).   node tests/api/skycalc_test.js
// Sun reference values are the published sunrise and sunset times for the place and date (to the minute); the tolerance is
// 3 minutes, the accuracy a NOAA-style calculator promises. Moon reference values are the published instants of the phases.
'use strict';
const assert = require('assert');
const path = require('path');
const sky = require(path.join(__dirname, '..', '..', 'web', 'skycalc.js'));

let pass = 0, fail = 0;
function check(name, fn) { try { fn(); pass++; } catch (e) { fail++; console.log('FAIL ' + name + ': ' + String(e.message).split('\n')[0]); } }
const MIN = 60000;
const utc = (s) => Date.parse(s);
const within = (got, want, minutes, label) => assert.ok(Math.abs(got - want) <= minutes * MIN, `${label}: off by ${((got - want) / MIN).toFixed(1)} min`);

check('julian day of known dates', () => {
  assert.strictEqual(sky.julianDay(2000, 1, 1), 2451544.5);
  assert.strictEqual(sky.julianDay(2024, 3, 20), 2460389.5);
  assert.strictEqual(sky.julianDay(1999, 12, 31), 2451543.5);
});

// New York (40.7128 N, 74.0060 W), UTC-4 in summer and UTC-5 in winter
check('New York, 2024-06-21 (solstice): sunrise 05:25 EDT, sunset 20:31 EDT', () => {
  const s = sky.sunTimes(2024, 6, 21, 40.7128, -74.0060);
  within(s.rise, utc('2024-06-21T09:25:00Z'), 3, 'sunrise');
  within(s.set, utc('2024-06-22T00:31:00Z'), 3, 'sunset');
  assert.strictEqual(s.polar, null);
});
check('New York, 2024-12-21 (solstice): sunrise 07:17 EST, sunset 16:32 EST', () => {
  const s = sky.sunTimes(2024, 12, 21, 40.7128, -74.0060);
  within(s.rise, utc('2024-12-21T12:17:00Z'), 3, 'sunrise');
  within(s.set, utc('2024-12-21T21:32:00Z'), 3, 'sunset');
});
check('Greenwich, 2024-03-20 (equinox): about 12 h 07 min of daylight, noon just after 12:00 UTC', () => {
  const s = sky.sunTimes(2024, 3, 20, 51.4769, 0);
  within(s.rise, utc('2024-03-20T06:03:00Z'), 4, 'sunrise');
  within(s.set, utc('2024-03-20T18:15:00Z'), 4, 'sunset');
  within(s.noon, utc('2024-03-20T12:09:00Z'), 3, 'noon');
});
check('the equator at lon 0 on the equinox: sunrise about 06:07 and sunset about 18:13 UTC', () => {
  const s = sky.sunTimes(2024, 3, 20, 0, 0);
  within(s.rise, utc('2024-03-20T06:07:00Z'), 3, 'sunrise');
  within(s.set, utc('2024-03-20T18:13:00Z'), 3, 'sunset');
});
check('Sydney (southern hemisphere, east longitude), 2024-12-21: sunrise 05:41 AEDT, sunset 20:05 AEDT', () => {
  const s = sky.sunTimes(2024, 12, 21, -33.8688, 151.2093);
  within(s.rise, utc('2024-12-20T18:41:00Z'), 3, 'sunrise');
  within(s.set, utc('2024-12-21T09:05:00Z'), 3, 'sunset');
});
check('polar day and polar night give no rise or set, and say which', () => {
  const day = sky.sunTimes(2024, 6, 21, 78, 15), night = sky.sunTimes(2024, 12, 21, 78, 15);
  assert.deepStrictEqual([day.rise, day.set, day.polar], [null, null, 'day']);
  assert.deepStrictEqual([night.rise, night.set, night.polar], [null, null, 'night']);
});
check('invariants at a mid-latitude site: sunset after sunrise, noon between them, days grow from December to June', () => {
  let prev = 0;
  for (const [m, d] of [[12, 21], [1, 21], [2, 21], [3, 21], [4, 21], [5, 21], [6, 21]]) {
    const s = sky.sunTimes(2025, m, d, 44.0, -85.0), len = s.set - s.rise;
    assert.ok(s.rise < s.noon && s.noon < s.set, `${m}/${d}`);
    assert.ok(Math.abs((s.noon - s.rise) - (s.set - s.noon)) < 6 * MIN, 'noon is the middle of the day');
    assert.ok(len > prev, `${m}/${d} is longer than the month before`);
    prev = len;
  }
  assert.ok(prev > 15 * 3600000 && prev < 16 * 3600000, 'about 15 h 20 at 44 N in June');
});

// Moon: published instants of the phases (UTC)
check('new moon 2000-01-06 18:14 and full moon 2000-01-21 04:40', () => {
  const nm = sky.moon(utc('2000-01-06T18:14:00Z')), fm = sky.moon(utc('2000-01-21T04:40:00Z'));
  assert.ok(nm.illumination < 0.01 && nm.name === 'New moon', JSON.stringify(nm));
  assert.ok(fm.illumination > 0.99 && fm.name === 'Full moon', JSON.stringify(fm));
});
check('April 2024: new 04-08 18:21, first quarter 04-15 19:13, full 04-23 23:49, last quarter 05-01 11:27', () => {
  const at = (s) => sky.moon(utc(s));
  assert.ok(at('2024-04-08T18:21:00Z').illumination < 0.01);
  const fq = at('2024-04-15T19:13:00Z'), lq = at('2024-05-01T11:27:00Z');
  assert.ok(Math.abs(fq.fraction - 0.25) < 0.01 && Math.abs(fq.illumination - 0.5) < 0.04 && fq.waxing, JSON.stringify(fq));
  assert.ok(Math.abs(lq.fraction - 0.75) < 0.01 && Math.abs(lq.illumination - 0.5) < 0.04 && !lq.waxing, JSON.stringify(lq));
  assert.ok(at('2024-04-23T23:49:00Z').illumination > 0.99);
});
check('names follow the cycle through a month', () => {
  const names = [];
  for (let d = 0; d < 30; d++) { const n = sky.moon(utc('2024-04-08T18:21:00Z') + d * 86400000).name; if (names[names.length - 1] !== n) names.push(n); }
  assert.deepStrictEqual(names.slice(0, 8), ['New moon', 'Waxing crescent', 'First quarter', 'Waxing gibbous', 'Full moon', 'Waning gibbous', 'Last quarter', 'Waning crescent']);
});
check('illumination and fraction stay in range for 400 days', () => {
  for (let d = 0; d < 400; d++) {
    const m = sky.moon(utc('2030-01-01T00:00:00Z') + d * 86400000);
    assert.ok(m.fraction >= 0 && m.fraction < 1 && m.illumination >= 0 && m.illumination <= 1, JSON.stringify(m));
  }
});

check('local dates and times use the time zone', () => {
  assert.deepStrictEqual(sky.localDate(utc('2024-06-22T02:00:00Z'), 'America/New_York'), { y: 2024, m: 6, d: 21 });
  assert.deepStrictEqual(sky.localDate(utc('2024-06-22T02:00:00Z'), 'UTC'), { y: 2024, m: 6, d: 22 });
  assert.strictEqual(sky.fmtTime(utc('2024-06-21T09:25:00Z'), 'America/New_York'), '05:25');
  assert.strictEqual(sky.fmtTime(utc('2024-12-21T12:17:00Z'), 'America/New_York'), '07:17');
  assert.strictEqual(sky.fmtTime(null, 'UTC'), '—');
});
check('today() for the card: formatted times, day length, phase of the day, no crash at the poles', () => {
  const noon = sky.today(utc('2024-06-21T16:00:00Z'), 40.7128, -74.0060, 'America/New_York');
  assert.deepStrictEqual([noon.date, noon.sunrise, noon.sunset, noon.phase], ['2024-06-21', '05:25', '20:31', 'daylight']);
  assert.ok(/^15 h \d\d min$/.test(noon.dayLength), noon.dayLength);
  assert.strictEqual(sky.today(utc('2024-06-21T05:00:00Z'), 40.7128, -74.0060, 'America/New_York').phase, 'before sunrise');
  const late = sky.today(utc('2024-06-22T03:00:00Z'), 40.7128, -74.0060, 'America/New_York');
  assert.deepStrictEqual([late.date, late.phase], ['2024-06-21', 'after sunset'], '23:00 EDT is still the 21st, and after sunset');
});
check('polar today() is labelled, not blank', () => {
  const p = sky.today(utc('2024-06-21T12:00:00Z'), 78, 15, 'Arctic/Longyearbyen');
  assert.deepStrictEqual([p.polar, p.sunrise, p.dayLength, p.phase], ['day', '—', null, 'polar day']);
});
check('the file has no network, storage or markup calls', () => {
  const src = require('fs').readFileSync(path.join(__dirname, '..', '..', 'web', 'skycalc.js'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
  ['fetch(', 'XMLHttpRequest', 'WebSocket', 'localStorage', 'innerHTML', 'eval(', 'document.'].forEach((b) => assert.ok(!src.includes(b), b));
});

console.log(pass + ' pass ' + fail + ' fail');
process.exit(fail ? 1 : 0);
