const CACHE_NAME = "palace-v93-performance";
const CACHE_PREFIX = "palace-";
const CRITICAL_ASSETS = [
  "./assets/icons/camera.svg",
  "./",
  "./index.html",
  "./web/styles.css?v=20261213-production-map-v1",
  "./web/app.js?v=20261213-mobile-pet-v2",
  "./web/visitor-replies.js?v=20261211-visitor-replies-v2",
  "./web/visitor-replies.css?v=20261211-visitor-replies-v3",
  "./web/liuguang.css?v=20261211-approved-gameplay-v1",
  "./web/visit-arrival.js?v=20261207-fact-coverage-v2",
  "./web/camera-observer.js?v=20261208-camera-v1",
  "./web/visit-room.js?v=20261212-summon-v2",
  "./web/visit-room.css?v=20261211-visitor-replies-v2",
  "./web/story-stage.js?v=20261213-performance-v3",
  "./web/story-stage.css?v=20261213-performance-v2",
  "./web/world-intro.js?v=20261213-performance-v2",
  "./web/world-intro.css?v=20261213-performance-v2",
  "./web/game-world.css?v=20261212-demo-v1",
  "./web/world-life.js?v=20261213-performance-v3",
  "./web/world-life.css?v=20261213-mobile-pet-v2",
  "./manifest.json",
  "./assets/icon-192.png",
];
const DEFERRED_ASSETS = [
  "./assets/liuguang-entry-fast.webp",
  "./assets/intro/palace-night-fast.webp",
  "./assets/intro/liuguang-realm-fast.webp",
  "./assets/intro/between-worlds-fast.webp",
  "./assets/palace-story-room-v1-fast.webp",
  "./assets/scenes/architecture-room-v1-fast.webp",
  "./assets/scenes/clocks-room-v1-fast.webp",
  "./assets/scenes/treasures-room-v1-fast.webp",
  "./assets/scenes/calligraphy-room-v1-fast.webp",
  "./assets/scenes/sculpture-room-v1-fast.webp",
  "./assets/scenes/bronzes-room-v1-fast.webp",
  "./assets/scenes/furniture-room-v1-fast.webp",
  "./assets/scenes/original_display-room-v1-fast.webp",
  "./assets/icon-512.png",
  "./assets/palace-map-generated.webp",
  "./assets/artifact-sprite-generated.webp",
  "./assets/characters/qianlong.svg",
  "./assets/characters/qianlong-front.webp",
  "./assets/characters/qianlong-side.webp",
  "./assets/characters/qianlong-back.webp",
  "./assets/characters/visitor-front.webp",
  "./assets/characters/visitor-side.webp",
  "./assets/characters/visitor-back.webp",
  "./assets/characters/stackchan.svg",
  "./assets/characters/tang-ying.svg",
  "./assets/characters/clockmaker.svg",
  "./assets/characters/neiwufu-manager.svg",
  "./assets/characters/zaobanchu-officer.svg",
  "./assets/characters/qianlong-approved.webp",
  "./assets/characters/tangying-approved.webp",
  "./assets/characters/visitor-approved.webp",
  "./assets/characters/stackchan-approved.webp",
  "./assets/characters/clockmaker-q-v1.webp",
  "./assets/characters/display_officer-q-v1.webp",
  "./assets/characters/treasure_keeper-q-v1.webp",
  "./assets/characters/yangshi_lei_craftsman-q-v1.webp",
  "./assets/characters/calligrapher_editor-q-v1.webp",
  "./assets/characters/sculptor-q-v1.webp",
  "./assets/characters/bronze_editor-q-v1.webp"
];
const OPTIONAL_ASSETS = [
  "./assets/liuguang-passage.jpg",
  "./assets/arch_beast.jpg",
  "./assets/original_view.jpg",
  "./assets/clock_item.jpg",
  "./assets/ceramics_main.jpg",
  "./assets/furniture_01.jpg",
  "./assets/gold_cup.jpg",
  "./assets/calligraphy-hall.jpg",
  "./assets/sculpture-hall.jpg",
  "./assets/bronzes-hall.jpg",
  "./assets/artifacts/calligraphy-jin-tang-song-yuan.jpg",
  "./assets/artifacts/calligraphy-ming.jpg",
  "./assets/artifacts/calligraphy-qing.jpg",
  "./assets/artifacts/han-tang-figurine.jpg",
  "./assets/artifacts/han-stone-relief.jpg",
  "./assets/artifacts/white-stone-guanyin.jpg",
  "./assets/artifacts/shang-bronze-ding.jpg",
  "./assets/artifacts/song-ding-inscription.jpg",
  "./assets/artifacts/xiqing-gujian-page.jpg"
];

const OFFLINE_HTML = `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>故宫导览离线</title>
  <style>
    body{margin:0;min-height:100vh;display:grid;place-items:center;background:#201814;color:#fff3dc;font-family:"PingFang SC","Microsoft YaHei",sans-serif}
    main{width:min(520px,calc(100vw - 40px));padding:28px;border:1px solid #d4a017;border-radius:20px;background:#32211b}
    h1{margin:0 0 12px;color:#f0c96c} p{line-height:1.8} a{color:#f0c96c}
  </style>
</head>
<body>
  <main>
    <h1>暂时处于离线状态</h1>
    <p>地图和已访问的展馆可能仍可浏览。需要 AI 讲解或语音时，请恢复网络后重试。</p>
    <a href="./">返回导览</a>
  </main>
</body>
</html>`;

function offlinePageResponse() {
  return new Response(OFFLINE_HTML, {
    status: 200,
    headers: { "Content-Type": "text/html; charset=utf-8" }
  });
}

function offlineJsonResponse() {
  return new Response(JSON.stringify({ detail: "当前处于离线状态，请恢复网络后重试。" }), {
    status: 503,
    headers: { "Content-Type": "application/json; charset=utf-8" }
  });
}

function offlineAssetResponse() {
  const image = `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="420" viewBox="0 0 640 420">
    <rect width="640" height="420" fill="#f4e3c1"/>
    <text x="320" y="205" text-anchor="middle" fill="#6b0f14" font-family="sans-serif" font-size="32">内容尚未缓存</text>
    <text x="320" y="250" text-anchor="middle" fill="#786d61" font-family="sans-serif" font-size="20">请恢复网络后重试</text>
  </svg>`;
  return new Response(image, {
    status: 503,
    headers: { "Content-Type": "image/svg+xml; charset=utf-8" }
  });
}

async function cachedIndexOrOfflinePage() {
  return (await caches.match(new URL("./index.html", self.registration.scope).href))
    || offlinePageResponse();
}

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE_NAME);
    // Cache only the small application shell during install. Gallery scenes,
    // character art and maps are cached as they are used, so first paint is not
    // competing with a second download of the whole experience.
    await Promise.allSettled(CRITICAL_ASSETS.map((asset) => cache.add(asset)));
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(
      keys
        .filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME)
        .map((key) => caches.delete(key))
    );
    await self.clients.claim();
  })());
});

self.addEventListener("message", (event) => {
  if (event.data?.type === "SKIP_WAITING") {
    self.skipWaiting();
    return;
  }
  if (event.data?.type === "CACHE_PRIORITY_ASSETS" && Array.isArray(event.data.urls)) {
    event.waitUntil((async () => {
      const cache = await caches.open(CACHE_NAME);
      const urls = [...new Set(event.data.urls)]
        .filter((url) => typeof url === "string" && url.startsWith("/"))
        .slice(0, 8);
      for (const url of urls) {
        try {
          await cache.add(url);
        } catch {
          // A missing optional asset must not fail the active service worker.
        }
      }
    })());
  }
});

async function networkFirst(request, fallback) {
  const cache = await caches.open(CACHE_NAME);
  try {
    const response = await fetch(request);
    if (response.ok) await cache.put(request, response.clone());
    return response;
  } catch (error) {
    return (await cache.match(request)) || (fallback ? await fallback() : null) || offlinePageResponse();
  }
}

async function staleWhileRevalidate(request) {
  const cache = await caches.open(CACHE_NAME);
  const cached = await cache.match(request);
  const network = fetch(request)
    .then(async (response) => {
      if (response.status === 200) {
        try {
          await cache.put(request, response.clone());
        } catch {
          // Responses without cacheable bodies must still reach the browser.
        }
      }
      return response;
    })
    .catch(() => null);
  return cached || (await network) || (
    request.destination === "image" ? offlineAssetResponse() : offlinePageResponse()
  );
}

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname === "/api/palace") {
    event.respondWith(networkFirst(event.request, offlineJsonResponse));
    return;
  }
  if (url.pathname.startsWith("/api/")) {
    event.respondWith(fetch(event.request).catch(() => offlineJsonResponse()));
    return;
  }
  if (
    event.request.headers.has("range")
    || event.request.destination === "audio"
    || event.request.destination === "video"
  ) {
    event.respondWith(fetch(event.request));
    return;
  }
  if (event.request.mode === "navigate") {
    event.respondWith(networkFirst(event.request, cachedIndexOrOfflinePage));
    return;
  }
  event.respondWith(staleWhileRevalidate(event.request));
});
