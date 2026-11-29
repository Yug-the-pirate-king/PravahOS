const CACHE_NAME = "pravah-courier-shell-v5";
const SHELL_ASSETS = [
  "/static/courier/css/workspace.css",
  "/static/courier/js/app.js",
  "/static/courier/js/csrf.js",
  "/static/courier/js/booking.js",
  "/static/courier/js/offline_db.js",
  "/static/courier/js/media_compress.js",
  "/static/courier/js/i18n.js",
  // Cache static assets only; authenticated pages contain user data.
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
      Promise.all(keys.filter((k) => (k.startsWith("swiftscan-") || k.startsWith("pravah-courier-")) && k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || !url.pathname.startsWith("/static/courier/")) return;
  event.respondWith(caches.match(req).then((cached) => cached || fetch(req)));
});
