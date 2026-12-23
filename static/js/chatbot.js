/* NomadCuts — asistente virtual (chatbot de reglas, sin servidor) */
(function () {
  var WA = 'https://wa.me/50769061127?text=' + encodeURIComponent('Hola NomadCuts, vengo del asistente de la web y quiero hablar con el barbero.');
  var IG = 'https://www.instagram.com/nomadcutspty/';

  var R = {
    saludo: '¡Hola! 👋 Bienvenido a NomadCuts, la barbería que llega a tu puerta en Ciudad de Panamá.\nSoy Nomi, el asistente virtual. ¿En qué te ayudo?',
    precios: 'Nuestra carta:\n• Corte: $20\n• Corte fade: $25\n• Barba: $12\n• Corte y barba: $30\nPrecio fijo, sin cargos sorpresa. ¿Quieres reservar?',
    zonas: 'Trabajamos por sectores de Ciudad de Panamá y los abrimos poco a poco. Dinos el tuyo antes de reservar y te confirmamos si llegamos.\nMira la <a href="/#zona">zona de servicio</a>.',
    agendar: 'Reservar toma menos de 2 minutos:\n1. Eliges servicio\n2. Escoges fecha, hora y dirección\n3. Te confirmamos la cita\n👉 <a href="/agendar">Reservar ahora</a>',
    pago: 'No pagas nada al reservar. Pagas el total al terminar, en efectivo o por Yappy.',
    horario: 'Atendemos de lunes a domingo, de 9:00 a. m. a 6:00 p. m.\nPara otro horario o eventos escríbenos por WhatsApp.',
    promos: 'Beneficios activos:\n• Primera cita: cupón BIENVENIDO = $3 de descuento\n• Tarjeta Nómada: $5 de descuento en tu 6º corte\n• Refiere a un amigo: $3 para ti y $3 para él\n👉 <a href="/promociones">Ver todos los beneficios</a>',
    duracion: 'Un corte toma de 30 a 45 minutos. Corte con barba, alrededor de 1 hora.',
    necesito: 'Solo un espacio con buena luz (baño, sala o balcón). Nosotros llevamos máquinas, tijeras, capa y todo el equipo.',
    humano: 'Claro, te paso con el barbero 💈\n👉 <a href="' + WA + '" target="_blank" rel="noopener">Abrir WhatsApp</a>',
    redes: 'Síguenos en Instagram para ver cortes, antes y después, y promos exclusivas:\n👉 <a href="' + IG + '" target="_blank" rel="noopener">@nomadcutspty</a>',
    gracias: '¡Con gusto! Te esperamos. ✂️',
    nose: 'No estoy seguro de entenderte 🤔. Prueba con una de estas opciones o habla directo con el barbero.'
  };

  var REGLAS = [
    ['precios', /precio|cu[aá]nto|cuesta|costo|tarifa|vale|carta|servicio/],
    ['promos',  /promo|descuento|cup[oó]n|oferta|gratis|refer|beneficio|fidel/],
    ['zonas',   /zona|d[oó]nde|llegan|ubicaci|[aá]rea|sector|barrio|mapa|vienen/],
    ['agendar', /agend|reserv|cita|turno|apart/],
    ['pago',    /pag|yappy|efectivo|dep[oó]sito|tarjeta/],
    ['horario', /hora|abren|cierran|d[ií]a|domingo|s[aá]bado|horario/],
    ['duracion',/dura|tarda|demora|tiempo/],
    ['necesito',/necesit|traer|llevan|equipo|espacio/],
    ['redes',   /instagram|redes|ig\b|insta/],
    ['humano',  /humano|persona|barbero|whatsapp|hablar|asesor|llamar/],
    ['gracias', /gracias|genial|perfecto|ok\b|listo/],
    ['saludo',  /^(hola|buenas|hey|saludos|buenos)/]
  ];

  var CHIPS = [['💲 Precios','precios'],['📍 Zonas','zonas'],['📅 Reservar','agendar'],['🎁 Promociones','promos'],['🕒 Horario','horario'],['💬 Hablar con el barbero','humano']];

  function el(tag, cls, html) { var e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; }

  function init() {
    if (location.pathname.indexOf("/admin") === 0) return;
    var fab = el('button', 'ncb-fab');
    fab.type = 'button';
    fab.setAttribute('aria-label', 'Abrir asistente virtual');
    fab.innerHTML = '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20.5l1.4-4.9A8 8 0 1 1 21 12z"/><path d="M8.5 11h.01M12 11h.01M15.5 11h.01" stroke-width="2.6" stroke-linecap="round"/></svg><span class="ncb-fab-label">Asistente</span><span class="ncb-dot"></span>';

    var panel = el('div', 'ncb-panel');
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', 'Asistente virtual NomadCuts');
    panel.innerHTML =
      '<div class="ncb-head"><div class="ncb-avatar">N</div><div><strong>Nomi · NomadCuts</strong><small>Asistente virtual · responde al instante</small></div><button type="button" class="ncb-close" aria-label="Cerrar">×</button></div>' +
      '<div class="ncb-body" aria-live="polite"></div>' +
      '<form class="ncb-form"><input type="text" placeholder="Escribe tu pregunta…" aria-label="Escribe tu pregunta" maxlength="200" /><button type="submit">Enviar</button></form>';

    document.body.appendChild(panel);
    document.body.appendChild(fab);

    var body = panel.querySelector('.ncb-body');
    var input = panel.querySelector('input');
    var started = false;

    function bot(key) {
      var m = el('div', 'ncb-msg ncb-bot', R[key]);
      body.appendChild(m);
      if (key === 'saludo' || key === 'nose') chips();
      body.scrollTop = body.scrollHeight;
      try { (window.dataLayer = window.dataLayer || []).push({ event: 'chatbot_respuesta', tema: key }); } catch (e) {}
    }
    function user(t) { var m = el('div', 'ncb-msg ncb-user'); m.textContent = t; body.appendChild(m); }
    function chips() {
      var c = el('div', 'ncb-chips');
      CHIPS.forEach(function (ch) {
        var b = el('button', null); b.type = 'button'; b.textContent = ch[0];
        b.onclick = function () { user(ch[0].replace(/^\S+\s/, '')); setTimeout(function () { bot(ch[1]); }, 350); };
        c.appendChild(b);
      });
      body.appendChild(c);
    }
    function responder(t) {
      var n = t.toLowerCase();
      for (var i = 0; i < REGLAS.length; i++) if (REGLAS[i][1].test(n)) return REGLAS[i][0];
      return 'nose';
    }
    function open() {
      panel.classList.add('open');
      if (!started) { started = true; bot('saludo'); }
      if (!window.matchMedia('(max-width: 680px)').matches) setTimeout(function () { input.focus(); }, 50);
    }
    function close() { panel.classList.remove('open'); }

    fab.onclick = function () { panel.classList.contains('open') ? close() : open(); };
    panel.querySelector('.ncb-close').onclick = close;
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') close(); });
    panel.querySelector('form').onsubmit = function (e) {
      e.preventDefault();
      var t = input.value.trim(); if (!t) return;
      user(t); input.value = '';
      setTimeout(function () { bot(responder(t)); }, 400);
    };

    // Mensaje de bienvenida automático (una vez por sesión).
    // En celular no abre la ventana encima del contenido: muestra una burbuja pequeña.
    var small = window.matchMedia('(max-width: 680px)').matches;
    try {
      if (!sessionStorage.getItem('ncb_saludo') && !document.querySelector('[data-ruta]')) {   // en la portada no tapa la animación
        setTimeout(function () {
          if (panel.classList.contains('open') || document.body.classList.contains('menu-open')) return;
          sessionStorage.setItem('ncb_saludo', '1');
          if (!small) { open(); return; }
          var tease = el('div', 'ncb-tease', '¡Hola! 👋 ¿Te ayudo con precios o a reservar?');
          document.body.appendChild(tease);
          requestAnimationFrame(function () { tease.classList.add('show'); });
          tease.onclick = function () { tease.remove(); open(); };
          setTimeout(function () { tease.classList.remove('show'); setTimeout(function () { tease.remove(); }, 400); }, 7000);
        }, 9000);
      }
    } catch (e) {}
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
