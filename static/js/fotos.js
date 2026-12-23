/* NomadCuts · fotos del formulario de barberos. En el teléfono: reduce cada foto a 1600 px (se pierde la ubicación GPS), muestra
   miniaturas y permite añadir o quitar. Sin JavaScript, el formulario funciona igual con fotos de hasta 3 MB. */
(function () {
  var form = document.querySelector('form[data-postular]');
  if (!form || !window.DataTransfer || !HTMLCanvasElement.prototype.toBlob) return;
  var boton = form.querySelector('[data-enviar]'), texto = boton.textContent, ocupadas = 0;

  function ocupar(n) { ocupadas += n; boton.disabled = ocupadas > 0; boton.textContent = ocupadas > 0 ? 'Preparando fotos…' : texto; }

  function reducir(archivo) {
    return new Promise(function (bien, mal) {
      var url = URL.createObjectURL(archivo), img = new Image();
      img.onerror = function () { URL.revokeObjectURL(url); mal(); };
      img.onload = function () {
        var k = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight)), c = document.createElement('canvas');
        c.width = Math.max(1, Math.round(img.naturalWidth * k)); c.height = Math.max(1, Math.round(img.naturalHeight * k));
        var x = c.getContext('2d'); x.fillStyle = '#fff'; x.fillRect(0, 0, c.width, c.height); x.drawImage(img, 0, 0, c.width, c.height);
        URL.revokeObjectURL(url);
        c.toBlob(function (b) { if (b) bien(new File([b], 'foto.jpg', { type: 'image/jpeg' })); else mal(); }, 'image/jpeg', 0.86);
      };
      img.src = url;
    });
  }

  Array.prototype.forEach.call(form.querySelectorAll('input[data-fotos]'), function (inp) {
    var tope = +inp.dataset.fotos, minimo = +(inp.dataset.minimo || 1), lista = [];
    var caja = document.createElement('div'), msg = document.createElement('p');
    caja.className = 'w-fotos'; msg.className = 'w-nota'; msg.setAttribute('role', 'status');
    inp.after(caja, msg);

    function pintar(aviso) {
      var dt = new DataTransfer();
      caja.textContent = '';
      lista.forEach(function (a, i) {
        dt.items.add(a.archivo);
        var f = document.createElement('figure'), im = document.createElement('img'), q = document.createElement('button');
        im.src = a.url; im.alt = 'Foto ' + (i + 1); q.type = 'button'; q.textContent = '×'; q.setAttribute('aria-label', 'Quitar foto ' + (i + 1));
        q.onclick = function () { URL.revokeObjectURL(a.url); lista.splice(i, 1); pintar(); inp.focus(); };
        f.append(im, q); caja.append(f);
      });
      inp.files = dt.files;
      inp.setCustomValidity(lista.length < minimo ? (minimo > 1 ? 'Sube al menos ' + minimo + ' fotos.' : 'Sube tu foto de perfil.') : '');
      msg.textContent = aviso || (tope > 1 && lista.length ? lista.length + ' de ' + tope + ' fotos. Puedes añadir más.' : '');
    }

    inp.addEventListener('change', function () {
      var nuevas = Array.prototype.slice.call(inp.files), aviso = '';
      if (!nuevas.length) { pintar(); return; }
      if (tope === 1) { lista.forEach(function (a) { URL.revokeObjectURL(a.url); }); lista = []; nuevas = nuevas.slice(0, 1); }
      if (lista.length + nuevas.length > tope) { aviso = 'Solo caben ' + tope + ' fotos; no añadimos las últimas.'; nuevas = nuevas.slice(0, tope - lista.length); }
      ocupar(1);
      nuevas.reduce(function (p, a) {                                          // de una en una: menos memoria en el teléfono
        return p.then(function () { return reducir(a); }).then(function (r) { lista.push({ archivo: r, url: URL.createObjectURL(r) }); })
          .catch(function () { aviso = 'No pudimos leer una de las fotos. Prueba con JPG o PNG.'; });
      }, Promise.resolve()).then(function () { pintar(aviso); ocupar(-1); });
    });
    inp.setCustomValidity(minimo > 1 ? 'Sube al menos ' + minimo + ' fotos.' : 'Sube tu foto de perfil.');
  });

  form.addEventListener('submit', function () { boton.disabled = true; boton.textContent = 'Enviando…'; });
  window.addEventListener('pageshow', function () { if (!ocupadas) { boton.disabled = false; boton.textContent = texto; } });
})();
