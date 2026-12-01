// web/inbox.js pure helpers: relative time and link safety.   node tests/mailbox/inbox_test.js
'use strict';
const assert = require('assert');
const path = require('path');
const { ago, safeLink } = require(path.join(__dirname, '..', '..', 'web', 'inbox.js'));

let pass = 0, fail = 0;
function check(name, fn) { try { fn(); pass++; } catch (e) { fail++; console.log('FAIL ' + name + ': ' + String(e.message).split('\n')[0]); } }

const NOW = Date.parse('2030-01-10T12:00:00Z');
const at = (min) => new Date(NOW - min * 60000).toISOString();
const AGO = [[0, 'just now'], [0.9, 'just now'], [1, '1 min ago'], [7, '7 min ago'], [59, '59 min ago'], [60, '1 h ago'], [125, '2 h ago'],
  [60 * 47, '47 h ago'], [60 * 48, '2 d ago'], [60 * 24 * 9, '9 d ago'], [-5, 'just now']];
AGO.forEach(([m, want]) => check(`ago(${m} min) = ${want}`, () => assert.strictEqual(ago(at(m), NOW), want)));
[null, undefined, '', 'yesterday', 12345, {}].forEach((v) => check(`ago(${JSON.stringify(v)}) is "unknown time"`, () => assert.strictEqual(ago(v, NOW), 'unknown time')));

['#blind', '#', '/ledger', '/a/b?c=1#d', '/'].forEach((l) => check(`safeLink keeps ${l}`, () => assert.strictEqual(safeLink(l), l)));
['https://evil.example', 'http://x', '//evil.example', '/\\evil.example', 'javascript:alert(1)', ' #x', '#a b', '#"onclick=1', '/<x>', "/'", 'data:text/html,x',
  'blind', '', null, undefined, 5, '/' + 'a'.repeat(300), '#\u0000x', '\n#x']
  .forEach((l) => check(`safeLink drops ${JSON.stringify(l)}`, () => assert.strictEqual(safeLink(l), null)));

console.log(`inbox helper checks: ${pass} pass, ${fail} fail`);
process.exit(fail ? 1 : 0);
