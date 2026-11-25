// Bump this on every deploy that changes static assets or pages.
const CACHE_VERSION = 'v13';
const STATIC_CACHE = `mwalimu-ease-static-${CACHE_VERSION}`;
const PAGE_CACHE = `mwalimu-ease-pages-${CACHE_VERSION}`;
const IMAGE_CACHE = `mwalimu-ease-images-${CACHE_VERSION}`;

const PRECACHE_ASSETS = [
  '/',
  '/manifest.json',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
  '/static/icons/icon-512-maskable.png',
];

const STATIC_PATTERNS = [
  /\/static\/(js|css|vendor|fonts)\/.*/,
  /\/static\/icons\/.*/,
  /\/static\/manifest\.json/,
  /\.(ttf|woff2?|otf)$/i,
];

const IMAGE_PATTERNS = [
  /\/static\/(bg|screenshot|receipts|icons)\/.*/,
  // Only /static/ images — /media/ photos & signatures are session data.
  /\/static\/.*\.(png|jpe?g|gif|webp|avif)$/i,
];

// Page caching is whitelist-only — session-scoped pages (student portal,
// darasa learner, staff portal, admin) must NEVER be cached: a cached copy
// of one learner's document page can leak to another learner on a shared
// device, and PDF navigations were being stored as "pages".
const PUBLIC_PAGE_PREFIXES = [
  '/news/', '/about/', '/features/', '/pricing/', '/contact/',
  '/hub/', '/docs/', '/cbe-points-calculator/', '/verify/',
];

const isStatic = (url) => STATIC_PATTERNS.some(p => p.test(url.pathname));
const isImage = (url) => IMAGE_PATTERNS.some(p => p.test(url.pathname));
const isPage = (request) => {
  if (request.mode !== 'navigate') return false;
  const path = new URL(request.url).pathname;
  return path === '/' || PUBLIC_PAGE_PREFIXES.some(p => path.startsWith(p));
};

self.addEventListener('install', (event) => {
  self.skipWaiting();
  event.waitUntil(
    caches.open(STATIC_CACHE)
      .then(cache => cache.addAll(PRECACHE_ASSETS))
      .catch(() => {})
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then(keys =>
      Promise.all(
        keys
          .filter(key => key.startsWith('mwalimu-ease-') && !key.endsWith(CACHE_VERSION))
          .map(key => caches.delete(key))
      )
    ).then(() => self.clients.claim())
  );
});

async function cacheFirst(request, cacheName) {
  const cache = await caches.open(cacheName);
  const cached = await cache.match(request);

  if (cached) {
    fetch(request)
      .then(response => {
        if (response && response.status === 200) {
          cache.put(request, response.clone());
        }
        return response;
      })
      .catch(() => {});
    return cached;
  }

  try {
    const response = await fetch(request);
    if (response && response.status === 200) {
      cache.put(request, response.clone());
    }
    return response;
  } catch (error) {
    return new Response('Network error', { status: 408, statusText: 'Network error' });
  }
}

async function networkFirst(request, cacheName) {
  const cache = await caches.open(cacheName);

  try {
    const response = await fetch(request);
    if (response && response.status === 200) {
      cache.put(request, response.clone());
    }
    return response;
  } catch (error) {
    const cached = await cache.match(request);
    if (cached) return cached;

    const homePage = await caches.match('/');
    return homePage || new Response('You are offline.', { status: 503, statusText: 'Service Unavailable' });
  }
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);

  if (url.origin !== self.location.origin) return;

  if (request.method !== 'GET') return;

  if (isStatic(url)) {
    event.respondWith(cacheFirst(request, STATIC_CACHE));
  } else if (isImage(url)) {
    event.respondWith(cacheFirst(request, IMAGE_CACHE));
  } else if (isPage(request)) {
    event.respondWith(networkFirst(request, PAGE_CACHE));
  }
});
