/* Service worker do app instalavel (R4).
 * Estrategia honesta e minima:
 * - NUNCA intercepta /api/ (dados com sessao, audio com auth): passa direto.
 * - NUNCA intercepta metodos que nao sejam GET.
 * - Navegacoes: network-first; sem rede, cai para a pagina offline simples.
 * - Assets estaticos (css/js/icones/manifest/offline): network-first com
 *   atualizacao do cache; sem rede, serve o que esta no cache.
 * - Cache versionado; versoes antigas sao apagadas na ativacao. */
var CACHE_NAME = "mia-shell-v4";
var PRECACHE = [
  "/static/style.css",
  "/static/app.js",
  "/static/manifest.webmanifest",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/static/icons/icon-maskable-512.png",
  "/static/icons/apple-touch-icon.png",
  "/offline.html"
];

self.addEventListener("install", function (event) {
  event.waitUntil(
    caches.open(CACHE_NAME).then(function (cache) {
      return cache.addAll(PRECACHE);
    }).then(function () { return self.skipWaiting(); })
  );
});

self.addEventListener("activate", function (event) {
  event.waitUntil(
    caches.keys().then(function (nomes) {
      return Promise.all(nomes.map(function (nome) {
        if (nome !== CACHE_NAME) return caches.delete(nome);
        return undefined;
      }));
    }).then(function () { return self.clients.claim(); })
  );
});

function ehEstaticoElegivel(request, url) {
  if (url.pathname.indexOf("/api/") === 0) return false;
  if (request.destination === "audio" || request.destination === "video") return false;
  if (url.pathname === "/sw.js" || url.pathname === "/manifest.webmanifest") return true;
  return url.pathname.indexOf("/static/") === 0 || url.pathname === "/offline.html";
}

self.addEventListener("fetch", function (event) {
  var request = event.request;
  if (request.method !== "GET") return;
  var url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.indexOf("/api/") === 0) return; /* nunca cacheia API */

  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request).catch(function () {
        return caches.match("/offline.html");
      })
    );
    return;
  }

  if (!ehEstaticoElegivel(request, url)) return;

  event.respondWith(
    fetch(request).then(function (resposta) {
      if (resposta.ok) {
        var copia = resposta.clone();
        caches.open(CACHE_NAME).then(function (cache) { cache.put(request, copia); });
      }
      return resposta;
    }).catch(function () {
      return caches.match(request);
    })
  );
});
