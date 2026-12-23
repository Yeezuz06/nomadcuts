/* UX-05.1 · una vista restaurada (volver atrás, adelante o pestaña suspendida) no enseña datos sin comprobar que siguen vigentes.
   1) Al salir o quedar en segundo plano se oculta lo sensible ([data-sensible]); al salir de la página, toda la vista.
   2) Al volver se pregunta quién tiene la sesión. Si es otra persona o ya no hay nadie, se abre la página de nuevo.
   3) Si es la misma, cada bloque sensible se sustituye por el actual. Sin conexión, sigue oculto. Lo escrito no se pierde. */
(function () {
  'use strict';
  var raiz = document.documentElement, cuerpo = document.body, titular = cuerpo.getAttribute('data-titular');
  if (titular === null) { return; }
  var turno = 0;
  function abrirDeNuevo() { location.replace(location.pathname + location.search); }
  function bloques(doc) { return Array.prototype.slice.call(doc.querySelectorAll('[data-sensible]')); }
  function mostrar() { raiz.classList.remove('nc-oculta', 'nc-tapada', 'nc-sin-comprobar'); }
  function editado(b) {
    return Array.prototype.some.call(b.querySelectorAll('input,textarea'), function (i) { return i.value !== i.defaultValue; });
  }
  function pedir(url) { return fetch(url, { credentials: 'same-origin', cache: 'no-store', redirect: 'follow' }); }
  function comprobar() {
    var yo = ++turno;
    raiz.classList.remove('nc-sin-comprobar');
    pedir('/vigencia').then(function (r) { if (!r.ok) { throw 0; } return r.json(); }).then(function (d) {
      if (yo !== turno) { return; }
      if (d.titular !== titular) { abrirDeNuevo(); return; }
      if (!bloques(document).length) { mostrar(); return; }
      if (cuerpo.getAttribute('data-metodo') !== 'GET') { mostrar(); return; }     // un formulario propio con errores: no se pierde
      return pedir(location.pathname + location.search).then(function (r) {
        if (yo !== turno) { return; }
        if (r.redirected || r.status === 404 || r.status === 403) { abrirDeNuevo(); return; }
        if (!r.ok) { throw 0; }
        return r.text().then(function (t) {
          if (yo !== turno) { return; }
          var nuevo = new DOMParser().parseFromString(t, 'text/html');
          if (nuevo.body.getAttribute('data-titular') !== titular) { abrirDeNuevo(); return; }
          bloques(document).forEach(function (b) {
            var k = b.getAttribute('data-sensible'), n = bloques(nuevo).filter(function (x) { return x.getAttribute('data-sensible') === k; })[0];
            if (!n) { b.remove(); return; }
            if (!editado(b) && n.innerHTML !== b.innerHTML) { b.innerHTML = n.innerHTML; }
          });
          mostrar();
        });
      });
    }).catch(function () { if (yo === turno) { raiz.classList.remove('nc-oculta'); raiz.classList.add('nc-tapada', 'nc-sin-comprobar'); } });
  }
  window.addEventListener('pagehide', function () { turno++; raiz.classList.add('nc-oculta', 'nc-tapada'); });
  window.addEventListener('pageshow', function (e) { if (e.persisted) { comprobar(); } });
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'hidden') { turno++; raiz.classList.add('nc-tapada'); } else { comprobar(); }
  });
  window.addEventListener('online', function () { if (raiz.classList.contains('nc-sin-comprobar')) { comprobar(); } });
})();
