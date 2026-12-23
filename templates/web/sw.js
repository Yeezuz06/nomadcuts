/* NomadCuts · service worker (W3). Versión {{ version }}.
   Solo guarda recursos PÚBLICOS ESTÁTICOS versionados y la página sin conexión. Nunca guarda HTML dinámico,
   sesiones, panel, portal, cuenta, enlaces privados, pagos, disponibilidad ni respuestas con datos personales.
   Sin conexión, una navegación muestra /offline. Nunca encola ni reenvía formularios. */
const CACHE = 'nomadcuts-{{ version }}';
const PRECACHE = {{ precache|list|tojson }};

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(PRECACHE)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys()
    .then((ks) => Promise.all(ks.filter((k) => k.startsWith('nomadcuts-') && k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;                       // formularios: siempre a la red, jamás en cola
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (req.mode === 'navigate') {                          // HTML: red; sin red → página sin conexión
    e.respondWith(fetch(req).catch(() => caches.match('/offline')));
    return;
  }
  if (PRECACHE.includes(url.pathname)) {                  // estáticos públicos versionados: caché primero
    e.respondWith(caches.match(url.pathname).then((r) => r || fetch(req)));
  }
});
