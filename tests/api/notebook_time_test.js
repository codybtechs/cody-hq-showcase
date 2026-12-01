// web/notebook.js parseTime24: forgiving typed times -> strict 24-hour HH:MM.   node tests/api/notebook_time_test.js
'use strict';
const assert = require('assert');
const path = require('path');
const { parseTime24 } = require(path.join(__dirname, '..', '..', 'web', 'notebook.js'));

let pass = 0, fail = 0;
function check(name, fn) { try { fn(); pass++; } catch (e) { fail++; console.log('FAIL ' + name + ': ' + String(e.message).split('\n')[0]); } }

const GOOD = {
  '6:00': '06:00', '6': '06:00', '600': '06:00', '0600': '06:00', '6am': '06:00', '6:30pm': '18:30', '18:05': '18:05',
  '06:00': '06:00', '06': '06:00', '630': '06:30', '1830': '18:30', '12am': '00:00', '12pm': '12:00', '12:30am': '00:30',
  '12:30 PM': '12:30', ' 9 a.m. ': '09:00', '5:45AM': '05:45', '11p': '23:00', '0': '00:00', '00:00': '00:00', '23:59': '23:59',
  '1am': '01:00', '730pm': '19:30', '6 30': '06:30'
};
Object.keys(GOOD).forEach((k) => check('accepts ' + JSON.stringify(k), () => assert.strictEqual(parseTime24(k), GOOD[k])));

['', '   ', 'abc', '24:00', '25:99', '6:60', '6:5', '13pm', '0am', '99', '2460', '6:00:00', '1:2:3', '-6', '6.5', 'noon', '123456', null, undefined]
  .forEach((k) => check('rejects ' + JSON.stringify(k), () => assert.strictEqual(parseTime24(k), null)));

check('every accepted result matches the server pattern', () => {
  const re = /^([01][0-9]|2[0-3]):[0-5][0-9]$/;
  Object.keys(GOOD).forEach((k) => assert.ok(re.test(parseTime24(k)), k));
});
check('exhaustive: all HH:MM round-trip, and 12-hour forms agree with 24-hour ones', () => {
  for (let h = 0; h < 24; h++) for (let m = 0; m < 60; m++) {
    const hh = String(h).padStart(2, '0'), mm = String(m).padStart(2, '0');
    assert.strictEqual(parseTime24(hh + ':' + mm), hh + ':' + mm);
    assert.strictEqual(parseTime24(hh + mm), hh + ':' + mm);
    const h12 = h % 12 === 0 ? 12 : h % 12;
    assert.strictEqual(parseTime24(h12 + ':' + mm + (h < 12 ? 'am' : 'pm')), hh + ':' + mm);
  }
});

console.log(pass + ' pass ' + fail + ' fail');
process.exit(fail ? 1 : 0);
