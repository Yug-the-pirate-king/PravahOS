const CACHE_NAME = "swiftscan-shell-v1";
const SHELL_ASSETS = [
  "/static/courier/css/app.css",
  "/static/courier/js/app.js",
  "/static/courier/js/offline_db.js",
  "/static/courier/js/media_compress.js",
  "/static/courier/js/i18n.js",
  "/driver",
  "/hub"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS).catch(() => {}))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/s/")) {
    // Always network-first for live scan/tracking endpoints
    event.respondWith(
      fetch(req).catch(() => caches.match(req))
    );
    return;
  }
  event.respondWith(
    caches.match(req).then((cached) => cached || fetch(req))
  );
});
