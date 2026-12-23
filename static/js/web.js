/* NomadCuts · web nueva (W1/W3). Sin terceros. 1) registra el service worker solo en páginas públicas;
   2) contador AGREGADO de visitas a la portada (sin cookies ni identificadores) cuando está habilitado. */
(function () {
  var s = document.currentScript;
  if ('serviceWorker' in navigator && location.protocol !== 'file:') {
    navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(function () {});
  }
  var paso = s && s.getAttribute('data-contar');
  if (paso && navigator.sendBeacon) {
    try {
      if (!sessionStorage.getItem('nc_paso_' + paso)) {           // deduplica recargas de la misma pestaña
        sessionStorage.setItem('nc_paso_' + paso, '1');
        var d = new FormData(); d.append('paso', paso);
        navigator.sendBeacon('/m/paso', d);
      }
    } catch (e) {}
  }
})();

/* Perfil del barbero: «Volver» regresa a los horarios que se estaban mirando; si se llegó de fuera, va al buscador. */
(function () {
  var v = document.querySelector('[data-volver]');
  if (v && document.referrer.indexOf(location.origin + '/') === 0 && history.length > 1) {
    v.addEventListener('click', function (e) { e.preventDefault(); history.back(); });
  }
})();

/* UX-03 · buscador de sector. Convierte la lista normal en un combobox accesible con las MISMAS opciones: sin peticiones;
   lo que se escribe no se envía (el texto no tiene «name»). Tolera tildes, mayúsculas y espacios. */
(function () {
  function crear(caja) {
    var sel = caja.querySelector('select'), etiqueta = caja.querySelector('label');
    var ops = Array.prototype.map.call(sel.options, function (o) {
      return { v: o.value, n: o.dataset.nombre || o.text, d: o.dataset.detalle || '', x: o.dataset.extra || '',
               otros: (o.dataset.otros || '') + (/ · /.test(o.dataset.detalle || '') ? ',' + o.dataset.detalle.split(' · ').slice(1).join(' ') : ''),
               cerrado: 'cerrado' in o.dataset };
    }).filter(function (o) { return o.v; });
    var otro = ops.pop(), lista = [], activo = -1;                              // «No encuentro mi sector» va siempre al final
    var inp = document.createElement('input'), ul = document.createElement('ul'), msg = document.createElement('p');
    inp.type = 'text'; inp.id = 'b-sector-texto'; inp.autocomplete = 'off'; inp.placeholder = 'Escribe tu barrio o corregimiento';
    inp.setAttribute('role', 'combobox'); inp.setAttribute('aria-autocomplete', 'list'); inp.setAttribute('aria-expanded', 'false');
    inp.setAttribute('aria-controls', 'b-sector-lista'); inp.setAttribute('aria-describedby', 'b-sector-msg');
    ul.id = 'b-sector-lista'; ul.setAttribute('role', 'listbox'); ul.setAttribute('aria-label', 'Sectores'); ul.hidden = true;
    msg.id = 'b-sector-msg'; msg.className = 'w-sector-ok'; msg.setAttribute('role', 'status');
    etiqueta.htmlFor = inp.id; sel.hidden = true; sel.required = false;
    caja.appendChild(inp); caja.appendChild(ul); caja.appendChild(msg);
    function cerrar() { ul.hidden = true; activo = -1; inp.setAttribute('aria-expanded', 'false'); inp.removeAttribute('aria-activedescendant'); }
    function marcar(i) {
      activo = i;
      Array.prototype.forEach.call(ul.children, function (li, k) { li.setAttribute('aria-selected', k === i ? 'true' : 'false'); });
      if (i >= 0) { inp.setAttribute('aria-activedescendant', ul.children[i].id); ul.children[i].scrollIntoView({ block: 'nearest' }); }
    }
    function abrir() {
      var hay = window.ncLugares.buscar(ops, inp.value), vacio = !inp.value.trim();
      var quiza = hay.length && hay[0].puntos >= 2.9;
      if (vacio) { hay = ops.filter(function (o) { return !o.cerrado; }).map(function (o) { return { o: o, por: '' }; }); }
      hay = vacio ? hay : hay.slice(0, quiza ? 4 : 8);
      lista = hay.map(function (h) { return h.o; }).concat([otro]);
      msg.textContent = quiza ? '¿Quisiste decir ' + hay[0].o.n + '?' : !vacio && !hay.length ? 'No lo reconocemos. Prueba con el corregimiento o una avenida cercana.' : '';
      ul.textContent = '';
      lista.forEach(function (o, i) {
        var li = document.createElement('li'), s = document.createElement('small');
        li.id = 'b-sector-op' + i; li.setAttribute('role', 'option'); li.setAttribute('aria-selected', 'false');
        li.appendChild(document.createTextNode(o.n)); s.textContent = o.cerrado ? 'Aún no llegamos · dinos que te interesa' : hay[i] && hay[i].por ? 'Por ' + hay[i].por : o.d; if (o.cerrado) { li.className = 'cerrado'; }
        if (s.textContent) { li.appendChild(s); }
        li.addEventListener('mousedown', function (e) { e.preventDefault(); elegir(o); });
        ul.appendChild(li);
      });
      ul.hidden = false; activo = -1; inp.setAttribute('aria-expanded', 'true'); inp.removeAttribute('aria-activedescendant');
    }
    function elegir(o, nota) {
      sel.value = o.v; inp.value = o.v === 'otro' ? o.n : o.n + (o.d.indexOf(' · ') > 0 ? ' · ' + o.d.split(' · ').slice(1).join(' · ') : '');
      inp.setCustomValidity('');
      msg.textContent = o.v === 'otro' || o.cerrado ? 'Aún no lo atendemos: puedes decirnos que te interesa.' : (nota || 'Elegiste ') + o.n + ' · ' + o.d + '. ' + o.x + '.';
      cerrar();
    }
    inp.addEventListener('input', function () { sel.value = ''; msg.textContent = ''; inp.setCustomValidity(''); abrir(); });
    inp.addEventListener('focus', function () { if (!sel.value) { abrir(); } else { inp.select(); } });
    inp.addEventListener('blur', cerrar);
    inp.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault(); if (ul.hidden) { abrir(); }
        marcar((activo + (e.key === 'ArrowDown' ? 1 : -1) + lista.length + (activo < 0 && e.key === 'ArrowUp' ? 1 : 0)) % lista.length);
      } else if (e.key === 'Enter' && !ul.hidden && (activo >= 0 || inp.value.trim())) { e.preventDefault(); elegir(lista[Math.max(activo, 0)]); }
      else if (e.key === 'Escape' && !ul.hidden) { e.preventDefault(); cerrar(); }
    });
    sel.form.addEventListener('submit', function (e) {
      if (!sel.value) { e.preventDefault(); inp.setCustomValidity('Elige una opción de la lista o «No encuentro mi sector».'); inp.reportValidity(); }
    });
    var ini = ops.concat([otro]).filter(function (o) { return o.v === sel.value; })[0];
    if (ini) { elegir(ini); }
    if (caja.dataset.mapa && navigator.geolocation) { ubicacion(caja, ops, elegir, msg); }
  }
  function dentro(x, y, a) {
    var d = false;
    for (var i = 0, j = a.length - 1; i < a.length; j = i++) {
      if ((a[i][1] > y) !== (a[j][1] > y) && x < (a[j][0] - a[i][0]) * (y - a[i][1]) / (a[j][1] - a[i][1]) + a[i][0]) { d = !d; }
    }
    return d;
  }
  /* Solo si hay cartografía verificada: se pide al tocar, se calcula aquí y la posición se descarta. */
  function ubicacion(caja, ops, elegir, msg) {
    var b = document.createElement('button'); b.type = 'button'; b.className = 'w-sector-gps'; b.textContent = 'Usar mi ubicación';
    b.addEventListener('click', function () {
      msg.textContent = 'Buscando tu sector…';
      fetch(caja.dataset.mapa).then(function (r) { if (!r.ok) { throw 0; } return r.json(); }).then(function (m) {
        navigator.geolocation.getCurrentPosition(function (p) {
          var x = p.coords.longitude, y = p.coords.latitude, ids = Object.keys(m.sectores).filter(function (k) {
            return m.sectores[k].some(function (a) { return dentro(x, y, a); }); });
          var o = ids.length === 1 && ops.filter(function (q) { return q.v === ids[0]; })[0];
          if (o) { elegir(o, 'Parece que estás en '); msg.textContent += ' Puedes corregirlo.'; }
          else { msg.textContent = 'No pudimos ubicar tu sector. Búscalo por su nombre.'; }
        }, function () { msg.textContent = 'Sin acceso a tu ubicación. Busca tu sector por su nombre.'; }, { maximumAge: 0, timeout: 10000 });
      }).catch(function () { msg.textContent = 'No pudimos ubicar tu sector. Búscalo por su nombre.'; });
    });
    caja.insertBefore(b, msg);
  }
  Array.prototype.forEach.call(document.querySelectorAll('[data-sector]'), crear);
})();

/* UX-05.1 · elegir a otra persona vacía el permiso de estilo en el acto; el servidor aplica la misma regla sin JavaScript. */
(function () {
  var sel = document.querySelector('form select[name="profesional"]'), c = document.querySelector('input[name="compartir_estilo"]');
  if (sel && c && sel.form === c.form) { sel.addEventListener('change', function () { c.checked = false; }); }
})();

/* Día a un toque: siete botones que rellenan el MISMO campo de fecha; «Otro día» abre el calendario. */
(function () {
  Array.prototype.forEach.call(document.querySelectorAll('[data-dias]'), function (caja) {
    var inp = caja.querySelector('input[type=date]'), et = caja.querySelector('label'), fila = document.createElement('div'), botones = [];
    var hoy = inp.min.split('-').map(Number), nombres = ['Dom', 'Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb'];
    et.id = 'l-fecha'; fila.className = 'w-dias'; fila.setAttribute('role', 'group'); fila.setAttribute('aria-labelledby', 'l-fecha');
    function boton(texto, numero, valor) {
      var b = document.createElement('button'), n = document.createElement('b');
      b.type = 'button'; b.dataset.valor = valor; b.appendChild(document.createTextNode(texto)); n.textContent = numero; b.appendChild(n);
      b.addEventListener('click', function () {
        if (valor) { inp.value = valor; inp.hidden = true; pintar(); return; }
        inp.hidden = false; inp.focus(); try { inp.showPicker(); } catch (e) {}
      });
      fila.appendChild(b); botones.push(b);
    }
    function pintar() {
      var uno = false;
      botones.forEach(function (b) { var si = b.dataset.valor === inp.value; uno = uno || si; b.setAttribute('aria-pressed', si ? 'true' : 'false'); });
      botones[botones.length - 1].setAttribute('aria-pressed', uno ? 'false' : 'true');
      return uno;
    }
    for (var i = 0; i < 7; i++) {
      var d = new Date(Date.UTC(hoy[0], hoy[1] - 1, hoy[2] + i));
      boton(i === 0 ? 'Hoy' : i === 1 ? 'Mañana' : nombres[d.getUTCDay()], d.getUTCDate(), d.toISOString().slice(0, 10));
    }
    boton('Otro día', '+', '');
    caja.insertBefore(fila, inp); inp.hidden = pintar(); inp.addEventListener('change', pintar); inp.setAttribute('aria-labelledby', 'l-fecha');
  });
  var hoyFila = document.querySelector('nav.w-dias [aria-current]');
  if (hoyFila) { hoyFila.parentNode.scrollLeft = hoyFila.offsetLeft - 60; }
})();

/* Dirección con un toque: pone el enlace del mapa en el campo. La ubicación solo se pide al pulsar el botón. */
(function () {
  var b = document.querySelector('[data-mi-ubicacion]'), d = document.getElementById('r-dir'), e = document.querySelector('[data-ubicacion-estado]');
  if (!b || !d || !navigator.geolocation) { return; }
  b.hidden = false;
  b.addEventListener('click', function () {
    b.disabled = true; e.textContent = 'Buscando tu ubicación…';
    navigator.geolocation.getCurrentPosition(function (p) {
      var texto = d.value.replace(/\s*https:\/\/maps\.google\.com\/\?q=[-\d.,]+/g, '').trim();
      d.value = (texto ? texto + '\n' : '') + 'https://maps.google.com/?q=' + p.coords.latitude.toFixed(6) + ',' + p.coords.longitude.toFixed(6);
      d.dispatchEvent(new Event('input', { bubbles: true }));
      b.disabled = false; e.textContent = 'Ubicación añadida. Agrega el número de casa o apartamento.';
      d.focus(); d.setSelectionRange(0, 0);
    }, function () { b.disabled = false; e.textContent = 'No pudimos ver tu ubicación. Escribe la dirección.'; }, { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 });
  });
})();
