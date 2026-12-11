// Aluguel Seguro — service worker.
// Regra: cache SÓ de assets estáticos (CSS, ícones, fontes, manifest).
// Páginas HTML: network-first (sempre tenta a rede, cache só como fallback offline).
// Rotas /api/*: NUNCA passam pelo cache — sempre rede, para o status da
// cobrança (pendente/atrasado/pago, comprovante enviado) nunca ficar velho.
var CACHE = "aluguel-seguro-v2";
var ESTATICOS = ["/estilos.css", "/favicon.svg", "/manifest.json"];

self.addEventListener("install", function (e) {
  e.waitUntil(caches.open(CACHE).then(function (c) { return c.addAll(ESTATICOS); }).catch(function () {}));
  self.skipWaiting();
});

self.addEventListener("activate", function (e) {
  e.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k !== CACHE; }).map(function (k) { return caches.delete(k); }));
  }));
  self.clients.claim();
});

self.addEventListener("fetch", function (e) {
  if (e.request.method !== "GET") return;
  var url = new URL(e.request.url);
  // 1) API: sem cache, sempre rede. Se a rede falhar, o erro vai para o app.
  if (url.pathname.indexOf("/api/") === 0) return;
  // 2) Assets estáticos: cache-first.
  if (ESTATICOS.indexOf(url.pathname) !== -1) {
    e.respondWith(
      caches.match(e.request).then(function (resposta) {
        return resposta || fetch(e.request).then(function (r) {
          var copia = r.clone();
          caches.open(CACHE).then(function (c) { c.put(e.request, copia); }).catch(function () {});
          return r;
        });
      })
    );
    return;
  }
  // 3) Páginas HTML e o resto: network-first, cache só como fallback offline.
  e.respondWith(
    fetch(e.request).then(function (r) { return r; }).catch(function () {
      return caches.match(e.request).then(function (resposta) {
        return resposta || caches.match("/dashboard.html");
      });
    })
  );
});
