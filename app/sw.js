// Offline support (SPEC section 11): the app shell is precached; built drills are cached as they
// are played. Indexes and timelines are network-first so new builds show up; audio, voice clips
// (content-addressed) and animation are cache-first.

const VERSION = "v7";
const SHELL = `shell-${VERSION}`;
const DATA = "data";
const SHELL_FILES = [
  "./",
  "index.html",
  "style.css",
  "app.js",
  "engine.js",
  "plan.js",
  "progress.js",
  "session.js",
  "motion.js",
  "couple.js",
  "vendor/three/build/three.module.js",
  "vendor/three/build/three.core.js",
  "vendor/three/examples/jsm/loaders/GLTFLoader.js",
  "vendor/three/examples/jsm/utils/BufferGeometryUtils.js",
  "vendor/three/examples/jsm/utils/SkeletonUtils.js",
  "vendor/three/examples/jsm/environments/RoomEnvironment.js",
  "manifest.webmanifest",
  "icons/icon.svg",
  "icons/icon-192.png",
  "icons/icon-512.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(SHELL).then((c) => c.addAll(SHELL_FILES)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith("shell-") && k !== SHELL).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

async function networkFirst(request, cacheName) {
  const cache = await caches.open(cacheName);
  try {
    const response = await fetch(request, { cache: "no-cache" });
    if (response.ok) cache.put(request, response.clone());
    return response;
  } catch (err) {
    const hit = await cache.match(request);
    if (hit) return hit;
    throw err;
  }
}

async function cacheFirst(request) {
  const cache = await caches.open(DATA);
  const hit = await cache.match(request);
  if (hit) return hit;
  const response = await fetch(request);
  if (response.ok) cache.put(request, response.clone());
  return response;
}

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin) return;
  const scope = new URL(self.registration.scope);
  const path = url.pathname.slice(scope.pathname.length);
  if (path.startsWith("out/")) {
    // JSON and the model keep their names when rebuilt: ask the network first. Audio and voice
    // clips are content-addressed, so the cache can answer.
    const fresh = path.endsWith(".json") || path.endsWith(".glb");
    event.respondWith(fresh ? networkFirst(event.request, DATA) : cacheFirst(event.request));
  } else {
    event.respondWith(networkFirst(event.request, SHELL));
  }
});
