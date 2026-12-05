const CACHE_PREFIX = "lagwatch-shell-";
// Change this version when the dashboard shell or its assets change.
const SHELL_CACHE = CACHE_PREFIX + "0.2.0";
const SHELL_PATHS = new Set([
  "/",
  "/manifest.webmanifest",
  "/static/app.js",
  "/static/browser-test.js",
  "/static/chart.js",
  "/static/i18n.js",
  "/static/pwa.js",
  "/static/styles.css",
  "/static/logo.svg",
  "/static/apple-touch-icon.png",
  "/static/icon-192.png",
  "/static/icon-512.png",
  "/static/maskable-512.png",
]);

self.addEventListener("install", (event) => {
  const requests = Array.from(SHELL_PATHS, (path) => new Request(
    new URL(path, self.location.origin),
    { cache: "reload", redirect: "error" },
  ));
  event.waitUntil(caches.open(SHELL_CACHE).then((cache) => cache.addAll(requests)));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then(async (names) => {
    await Promise.all(names.filter(
      (name) => name.startsWith(CACHE_PREFIX) && name !== SHELL_CACHE,
    ).map((name) => caches.delete(name)));
    await self.clients.claim();
  }));
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  // Only serve the shipped shell from cache. Leave APIs and mutations to the browser.
  if (request.method !== "GET" || url.origin !== self.location.origin
      || url.search || !SHELL_PATHS.has(url.pathname)) {
    return;
  }
  event.respondWith(caches.open(SHELL_CACHE).then(async (cache) => {
    return (await cache.match(request)) ?? fetch(request);
  }));
});
