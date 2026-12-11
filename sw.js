// Aluguel Seguro — service worker simples (cache das telas principais).
// Se falhar, o app continua funcionando online normalmente.
var CACHE = "aluguel-seguro-v1";
var TELAS = ["/", "/dashboard.html", "/login.html", "/pagamentos.html",
  "/contratos.html", "/vistoria.html", "/estilos.css", "/favicon.svg", "/manifest.json"];

self.addEventListener("install", function (e) {
  e.waitUntil(caches.open(CACHE).then(function (c) { return c.addAll(TELAS); }).catch(function () {}));
  self.skipWaiting();
});

self.addEventListener("activate", function (e) {
  e.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k !== CACHE; }).map(function (k) { return caches.delete(k); }));
  }));
});

self.addEventListener("fetch", function (e) {
  if (e.request.method !== "GET") return;
  // Nunca cachear a API: dados sempre frescos do Neon.
  if (new URL(e.request.url).pathname.indexOf("/api/") === 0) return;
  e.respondWith(
    caches.match(e.request).then(function (resposta) {
      return resposta || fetch(e.request).then(function (r) {
        var copia = r.clone();
        caches.open(CACHE).then(function (c) { c.put(e.request, copia); }).catch(function () {});
        return r;
      }).catch(function () { return caches.match("/dashboard.html"); });
    })
  );
});
