/* Offline support: the app shell is cached; job lists come from the network, with the last copy as a fallback
   (useful on slow or cut connections). */
const SHELL = 'laqeet-shell-v71', DATA = 'laqeet-data-v71';
const FILES = ['./', 'index.html', 'app.css', 'ui.js', 'account.js', 'app.js', 'cv.html', 'page.css', 'pulse.html', 'employer.html', 'scam.html', 'sources.html', 'turkey-work.html', 'about.html', 'offline.html', '404.html', 'manifest.webmanifest', 'icons/icon.svg', 'icons/icon-192.png'];

// Keep only the newest API answers so the phone's storage doesn't fill up with every filter ever tried.
const DATA_MAX = 40;
const SLOW_MS = 3500;  // how long a page may take before the saved copy is shown instead
function trimCache(cache, max) {
  return cache.keys().then((keys) => Promise.all(keys.slice(0, Math.max(0, keys.length - max)).map((k) => cache.delete(k))));
}

self.addEventListener('install', (e) => {
  e.waitUntil(
    caches.open(SHELL)
      .then((c) => Promise.all(FILES.map((f) => fetch(f, { cache: 'reload' }).then((r) => (r.ok ? c.put(f, r) : undefined)).catch(() => undefined))))
      .then(() => self.skipWaiting())
  );
});
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => ![SHELL, DATA].includes(k)).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET') return;
  if (url.pathname.startsWith('/api/')) {
    e.respondWith(
      fetch(e.request, { cache: 'no-store' })
        .then((r) => {
          if (r.ok) {
            const copy = r.clone();
            caches.open(DATA).then((c) => c.put(e.request, copy).then(() => trimCache(c, DATA_MAX)));
          }
          return r;
        })
        .catch(() => caches.match(e.request))
    );
    return;
  }
  if (url.origin === location.origin) {
    // Pages and files: the network first. But the free server sleeps when nobody visits and can take most of a
    // minute to wake: rather than a white screen, after a few seconds show the copy saved last time (when there is
    // one). The fresh answer still replaces that copy for next time.
    const isHome = url.pathname === '/' || url.pathname.endsWith('index.html');
    const saved = () => caches.match(e.request, { ignoreSearch: isHome })
      .then((hit) => hit || (e.request.mode === 'navigate' ? caches.match(isHome ? 'index.html' : 'offline.html') : undefined));
    let store = Promise.resolve();
    const net = fetch(e.request, { cache: 'no-cache' }).then((r) => {
      if (r.ok) {
        const copy = r.clone();
        store = caches.open(SHELL).then((c) => c.put(e.request, copy)).catch(() => {});
      }
      return r;
    });
    e.waitUntil(net.then(() => store, () => {}));
    e.respondWith(new Promise((resolve) => {
      let done = false;
      const finish = (r) => { if (!done) { done = true; resolve(r); } };
      const timer = setTimeout(() => saved().then((hit) => { if (hit) finish(hit); }), SLOW_MS);
      net.then((r) => { clearTimeout(timer); finish(r); })
        .catch(() => { clearTimeout(timer); saved().then((hit) => finish(hit || Response.error())); });
    }));
  }
});
