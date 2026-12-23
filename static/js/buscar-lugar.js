/* NomadCuts · encuentra un sector aunque se escriba mal. Todo ocurre en el teléfono: no hace peticiones.
   Orden: exacto → empieza igual → contiene → suena igual (b/v, s/c/z, h, ll/y, qu/k) → una o dos letras cambiadas. */
(function (raiz) {
  var VACIAS = { de: 1, del: 1, la: 1, las: 1, el: 1, los: 1, y: 1, en: 1 };
  function norma(t) {
    return (t || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9 ]+/g, ' ').replace(/\s+/g, ' ').trim();
  }
  function suena(p) {
    return p.replace(/ch/g, 'x').replace(/ph/g, 'f').replace(/h/g, '').replace(/v/g, 'b').replace(/qu/g, 'k').replace(/c(?=[ei])/g, 's')
      .replace(/z/g, 's').replace(/[cq]/g, 'k').replace(/ll/g, 'y').replace(/g(?=[ei])/g, 'j').replace(/y$/, 'i').replace(/(.)\1+/g, '$1');
  }
  function distancia(a, b, max) {                                   // letras cambiadas, de más, de menos o intercambiadas
    if (Math.abs(a.length - b.length) > max) { return max + 1; }
    var d = [], i, j;
    for (i = 0; i <= a.length; i++) { d[i] = [i]; }
    for (j = 0; j <= b.length; j++) { d[0][j] = j; }
    for (i = 1; i <= a.length; i++) {
      for (j = 1; j <= b.length; j++) {
        d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
        if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) { d[i][j] = Math.min(d[i][j], d[i - 2][j - 2] + 1); }
      }
    }
    return d[a.length][b.length];
  }
  function permitido(n) { return n >= 7 ? 2 : n >= 4 ? 1 : 0; }
  function palabra(q, w) {
    if (w === q) { return 0; }
    if (w.indexOf(q) === 0) { return 1; }
    if (q.length >= 3 && w.indexOf(q) > 0) { return 2; }
    if (/\d/.test(q + w)) { return 99; }                            // un número distinto es otro lugar
    var sq = suena(q), sw = suena(w), m = permitido(q.length), d;
    if (sq === sw) { return 2.2; }
    if (sq.length >= 3 && sw.indexOf(sq) === 0) { return 2.5; }
    if (!m) { return 99; }
    d = distancia(sq, sw, m);
    if (d > m && sw.length > sq.length) { d = distancia(sq, sw.slice(0, sq.length), 1); if (d > 1) { return 99; } }   // aún escribiendo
    return d > m ? 99 : 3 + d;
  }
  function nombre(q, n) {
    var pal = n.split(' '), utiles = q.split(' ').filter(function (p) { return !VACIAS[p]; }), total = 0, peor = 0;
    if (!utiles.length) { utiles = q.split(' '); }
    for (var i = 0; i < utiles.length; i++) {
      var mejor = Math.min.apply(null, pal.map(function (w) { return palabra(utiles[i], w); }));
      if (mejor >= 99) { total = 99; break; }
      total += mejor; peor = Math.max(peor, mejor);
    }
    var r = total >= 99 ? 99 : Math.max(total / utiles.length, peor > 2.5 ? 3 : 0) + (n === q ? 0 : 0.1);
    var jq = q.replace(/ /g, ''), jn = n.replace(/ /g, '');          // «donbosco», «san fransisco», «bella bista»
    if (jq.length >= 4 && r > 2) {
      var x = jn.indexOf(jq) === 0 ? 1.5 : /\d/.test(jq + jn) ? 99 : distancia(suena(jq), suena(jn), permitido(jq.length));
      if (x === 1.5) { r = Math.min(r, x); } else if (x <= permitido(jq.length)) { r = Math.min(r, x ? 3 + x : 2.2); }
    }
    return r;
  }
  /* lugares: [{n: nombre, otros: 'a, b', cerrado: bool}] → [{o, puntos, por}] de mejor a peor; `por` = nombre alterno acertado */
  function buscar(lugares, texto) {
    var q = norma(texto), res = [];
    if (!q) { return []; }
    lugares.forEach(function (o) {
      var mejor = nombre(q, norma(o.n)), por = '';
      (o.otros || '').split(',').forEach(function (a) {
        var p = a.trim() ? nombre(q, norma(a)) + 0.3 : 99;
        if (p < mejor) { mejor = p; por = a.trim(); }
      });
      if (mejor < 50) { res.push({ o: o, puntos: mejor, por: por }); }
    });
    res.sort(function (a, b) { return a.puntos - b.puntos || (a.o.cerrado ? 1 : 0) - (b.o.cerrado ? 1 : 0) || a.o.n.localeCompare(b.o.n); });
    return res.length && res[0].puntos < 2.9 ? res.filter(function (r) { return r.puntos < 2.9; }) : res;    // con acierto claro, sin ruido
  }
  var api = { buscar: buscar, norma: norma };
  if (typeof module !== 'undefined' && module.exports) { module.exports = api; } else { raiz.ncLugares = api; }
})(typeof window !== 'undefined' ? window : this);
