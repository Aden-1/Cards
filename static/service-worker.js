// Flask supplies the same content hashes used by the public pages.
const CACHE_NAME = 'cards-public-assets-' + VERSION;
const PAGE_CACHE_NAME = 'cards-public-pages-' + VERSION;
const MAX_PUBLIC_PAGES = 40;
const offlinePage = CORE_ASSETS.find(path => path.includes('/offline.html?'));
const offlineStyle = CORE_ASSETS.find(path => path.includes('/app.css?'));

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(CORE_ASSETS)));
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(
    keys.filter((key) => key.startsWith('cards-public-') && ![CACHE_NAME, PAGE_CACHE_NAME].includes(key)).map((key) => caches.delete(key))
  )));
  self.clients.claim();
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') { return; }
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) { return; }

  // The static fallback page has no template engine to append a style hash.
  const path = url.pathname + url.search;
  const asset = path === '/static/app.css' ? offlineStyle : path;
  if (CORE_ASSETS.includes(asset)) {
    event.respondWith(caches.match(asset, { cacheName: CACHE_NAME })
      .then(cached => cached || fetch(request)));
    return;
  }
  if (request.mode !== 'navigate') { return; }

  const network = fetch(request);
  // A redirected response can be public even when its original URL was private.
  event.waitUntil(network.then(async response => {
    if (!response.ok || response.redirected || response.headers.get('X-Cards-Public') !== '1') { return; }
    const copy = response.clone();
    const cache = await caches.open(PAGE_CACHE_NAME);
    await cache.put(request, copy);
    const keys = await cache.keys();
    await Promise.all(keys.slice(0, Math.max(0, keys.length - MAX_PUBLIC_PAGES)).map(key => cache.delete(key)));
  }, () => {}));
  event.respondWith(network.catch(async () => {
    const cached = await caches.match(request, { cacheName: PAGE_CACHE_NAME });
    return cached || caches.match(offlinePage, { cacheName: CACHE_NAME });
  }));
});
