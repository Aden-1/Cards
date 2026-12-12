// Exercise the real worker without relying on an ordinary browser HTTP cache.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const origin = 'https://cards.example';
const listeners = {};
const assets = ['/static/app.css?v=123', '/static/app.js?v=456', '/static/offline.html?v=789'];
const context = {
  URL, CORE_ASSETS: assets, VERSION: 'test',
  self: { location: { origin }, addEventListener: (name, handler) => { listeners[name] = handler; } },
  caches: { match: async key => assets.includes(key) ? key : undefined },
  fetch: async () => { throw Error('offline'); },
};
vm.runInNewContext(fs.readFileSync('static/service-worker.js', 'utf8'), context);

async function request(url, mode = 'cors') {
  let result;
  listeners.fetch({
    request: { method: 'GET', url: new URL(url, origin).href, mode },
    respondWith(value) { result = value; },
    waitUntil() {},
  });
  return result;
}

require('node:test')('offline cache only handles known same-origin assets and navigation', async () => {
  assert.equal(await request(assets[1]), assets[1]);
  assert.equal(await request('/static/app.css'), assets[0]);
  assert.equal(await request('/static/app.js?v=old'), undefined);
  assert.equal(await request('https://other.example' + assets[1]), undefined);
  assert.equal(await request('/account', 'navigate'), assets[2]);
  assert.equal(await request('/api/v1/decks'), undefined);
});
