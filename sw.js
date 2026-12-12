// The app keeps no cache any more: a page that showed old drills, texts or motion after a
// rebuild was worse than one that needs the computer. A browser that still has the old worker
// installed fetches this file on its next update check; it then removes every cache and itself,
// and reloads its pages. app.js also unregisters it on load.

self.addEventListener("install", () => self.skipWaiting());

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      for (const key of await caches.keys()) await caches.delete(key);
      await self.registration.unregister();
      for (const client of await self.clients.matchAll({ type: "window" })) client.navigate(client.url);
    })(),
  );
});
