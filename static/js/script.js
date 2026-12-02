// ============================================================
//  NomadCuts — JS (editorial)
//  Movimiento sobrio: aparición al hacer scroll + leve zoom del hero.
// ============================================================

var REDUCED_MOTION = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

if (typeof gsap !== 'undefined' && typeof ScrollTrigger !== 'undefined') {
  gsap.registerPlugin(ScrollTrigger);
}

// ── Toast ─────────────────────────────────────────────────────
function mostrarToast(msg) {
  var t = document.getElementById('toast');
  if (!t) {
    t = document.createElement('div');
    t.id = 'toast';
    t.className = 'toast';
    t.setAttribute('role', 'status');
    t.setAttribute('aria-live', 'polite');
    document.body.appendChild(t);
  }
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(t._timer);
  t._timer = setTimeout(function() { t.classList.remove('show'); }, 2800);
}

// ── Video del hero (iOS a veces necesita play() explícito) ────
(function initHeroVideo() {
  var video = document.querySelector('.hero-video');
  if (!video) return;
  if (REDUCED_MOTION) { video.removeAttribute('autoplay'); video.pause(); return; }
  var p = video.play();
  if (p && p.catch) p.catch(function() {});
})();

// ── Navegación ────────────────────────────────────────────────
(function initNav() {
  var nav      = document.getElementById('main-nav');
  var toggle   = document.getElementById('nav-toggle');
  var overlay  = document.getElementById('nav-overlay');
  var closeBtn = document.getElementById('nav-overlay-close');
  if (!nav) return;

  // Transparente solo sobre el hero de inicio
  if (document.querySelector('.ed-hero')) {
    var heroEl = document.querySelector('.ed-hero');
    var update = function() {
      var box = (heroEl.parentElement && heroEl.parentElement.classList.contains('pin-spacer')) ? heroEl.parentElement : heroEl;
      nav.classList.toggle('transparent', box.getBoundingClientRect().bottom > nav.offsetHeight + 40);
    };
    update();
    window.addEventListener('scroll', update, { passive: true });
  }

  if (!toggle || !overlay) return;
  function open() {
    overlay.classList.add('open');
    document.body.style.overflow = 'hidden';
    toggle.setAttribute('aria-expanded', 'true');
  }
  function close() {
    overlay.classList.remove('open');
    document.body.style.overflow = '';
    toggle.setAttribute('aria-expanded', 'false');
  }
  toggle.setAttribute('aria-expanded', 'false');
  toggle.addEventListener('click', open);
  if (closeBtn) closeBtn.addEventListener('click', close);
  overlay.querySelectorAll('a').forEach(function(a) { a.addEventListener('click', close); });
  document.addEventListener('keydown', function(e) { if (e.key === 'Escape') close(); });
})();

// ── Aparición al hacer scroll ([data-reveal]) ─────────────────
(function initReveal() {
  var els = document.querySelectorAll('[data-reveal]');
  if (!els.length) return;
  if (REDUCED_MOTION || !('IntersectionObserver' in window)) {
    els.forEach(function(el) { el.classList.add('is-in'); });
    return;
  }
  var io = new IntersectionObserver(function(entries) {
    entries.forEach(function(entry) {
      if (entry.isIntersecting) {
        entry.target.classList.add('is-in');
        io.unobserve(entry.target);
      }
    });
  }, { rootMargin: '0px 0px -8% 0px', threshold: 0.08 });
  els.forEach(function(el) { io.observe(el); });
})();

// ── Pantalla de carga (primera visita de la sesión) ──────────
(function initLoader() {
  var root = document.documentElement;
  var el = document.getElementById('nc-loader');
  if (!el) return;
  if (!root.classList.contains('is-loading')) { el.remove(); return; }

  function done() {
    root.classList.remove('is-loading');
    try { sessionStorage.setItem('nc_loaded', '1'); } catch (e) {}
    el.remove();
    if (typeof ScrollTrigger !== 'undefined') ScrollTrigger.refresh();
  }
  if (typeof gsap === 'undefined') { setTimeout(done, 900); return; }

  var letters = el.querySelectorAll('.nc-loader-word span');
  var bar = el.querySelector('.nc-loader-bar i');
  var meta = el.querySelector('.nc-loader-meta');

  var intro = gsap.timeline();
  intro.to(letters, { y: 0, yPercent: 0, duration: 0.9, ease: 'expo.out', stagger: 0.05 })
       .to(bar, { scaleX: 1, duration: 1.2, ease: 'power2.inOut' }, 0.15)
       .to(meta, { opacity: 1, duration: 0.6 }, 0.45);
  gsap.set(letters, { yPercent: 110 });

  // Sale cuando la página cargó y la intro terminó (máximo ~2.6 s)
  var pageReady = new Promise(function(res) {
    if (document.readyState === 'complete') res();
    else window.addEventListener('load', res, { once: true });
    setTimeout(res, 2600);
  });
  Promise.all([pageReady, intro.then()]).then(function() {
    gsap.timeline({ onComplete: done })
      .to(letters, { yPercent: -110, duration: 0.5, ease: 'power2.in', stagger: 0.025 })
      .to(meta, { opacity: 0, duration: 0.3 }, 0)
      .to(el, { clipPath: 'inset(0% 0% 100% 0%)', duration: 0.85, ease: 'expo.inOut' }, '-=0.2');
  });
})();

// ── Partir texto en palabras (para animarlas una a una) ──────
function splitWords(el) {
  if (el.dataset.split) return [];
  el.dataset.split = '1';
  var walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  var nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  nodes.forEach(function(node) {
    var frag = document.createDocumentFragment();
    node.textContent.split(/(\s+)/).forEach(function(part) {
      if (!part) return;
      if (/^\s+$/.test(part)) { frag.appendChild(document.createTextNode(' ')); return; }
      var outer = document.createElement('span');
      outer.className = 'sw';
      var inner = document.createElement('span');
      inner.className = 'sw-i';
      inner.textContent = part;
      outer.appendChild(inner);
      frag.appendChild(outer);
    });
    node.parentNode.replaceChild(frag, node);
  });
  return el.querySelectorAll('.sw-i');
}

// ── Hero inmersivo (mismo patrón que el storytelling de Nasira) ──
function initStoryHero(hero) {
  var canvas = hero.querySelector('.hero-canvas');
  var video  = hero.querySelector('.hero-video');
  var chapters = gsap.utils.toArray(hero.querySelectorAll('.hero-ch'));
  var railNum = hero.querySelector('.hero-rail-num');
  var railBar = hero.querySelector('.hero-rail-bar i');
  var cue = hero.querySelector('.hero-cue');
  if (!canvas || !chapters.length) return;

  var mobile = window.matchMedia('(max-width: 767px)').matches;
  var set = mobile ? { dir: '/static/img/hero/m/', count: 48 } : { dir: '/static/img/hero/d/', count: 72 };
  var ctx = canvas.getContext('2d');
  var images = [], loaded = [];
  var state = { frame: 0 };

  function src(i) { return set.dir + 'f' + String(i + 1).padStart(3, '0') + '.webp'; }
  function draw(img) {
    var cw = canvas.width, ch = canvas.height;
    var sc = Math.max(cw / img.naturalWidth, ch / img.naturalHeight);
    var w = img.naturalWidth * sc, h = img.naturalHeight * sc;
    ctx.drawImage(img, (cw - w) / 2, (ch - h) / 2, w, h);
  }
  function render() {
    var t = Math.round(state.frame);
    for (var d = 0; d < set.count; d++) {
      var a = t - d, b = t + d;
      if (a >= 0 && loaded[a]) return draw(images[a]);
      if (b < set.count && loaded[b]) return draw(images[b]);
    }
  }
  function resize() {
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(canvas.clientWidth * dpr);
    canvas.height = Math.round(canvas.clientHeight * dpr);
    render();
  }

  // Carga escalonada: primero, último, luego 1 de cada 8, 4, 2 y el resto
  var order = [0, set.count - 1];
  [8, 4, 2, 1].forEach(function(step) {
    for (var i = 0; i < set.count; i += step) if (order.indexOf(i) < 0) order.push(i);
  });
  var next = 0;
  function loadNext() {
    if (next >= order.length) return;
    var i = order[next++];
    var img = images[i] = new Image();
    img.decoding = 'async';
    img.onload = function() {
      loaded[i] = true;
      if (i === 0) { hero.classList.add('hero-story-on'); if (video) video.pause(); resize(); }
      else if (Math.abs(i - state.frame) < 6) render();
      loadNext();
    };
    img.onerror = loadNext;
    img.src = src(i);
  }
  loadNext();
  function startRest() { for (var k = 0; k < 4; k++) loadNext(); }
  if (document.readyState === 'complete') startRest(); else window.addEventListener('load', startRest, { once: true });
  if (window.ResizeObserver) new ResizeObserver(resize).observe(canvas); else window.addEventListener('resize', resize);

  // Capítulos: [aparece, desaparece] dentro del recorrido (0–1)
  var spans = [[0, 0.2], [0.27, 0.48], [0.55, 0.74], [0.81, 1]];
  gsap.set(chapters.slice(1), { autoAlpha: 0, y: 40 });

  var tl = gsap.timeline({
    defaults: { ease: 'none' },
    scrollTrigger: {
      trigger: hero, start: 'top top', end: mobile ? '+=260%' : '+=340%',
      pin: true, scrub: 0.6, anticipatePin: 1, invalidateOnRefresh: true,
      onUpdate: function(self) {
        var p = self.progress, idx = 0;
        spans.forEach(function(s, i) { if (p >= s[0] - 0.03) idx = i; });
        if (railNum) railNum.textContent = '0' + idx;
        if (railBar) railBar.style.transform = 'scaleY(' + p.toFixed(3) + ')';
        if (cue) cue.style.opacity = p > 0.04 ? 0 : 1;
        chapters.forEach(function(c, i) {
          c.setAttribute('aria-hidden', i === idx ? 'false' : 'true');
          c.querySelectorAll('a').forEach(function(a) { a.tabIndex = i === idx ? 0 : -1; });
        });
      }
    }
  });
  tl.to(state, { frame: set.count - 1, duration: 1, onUpdate: render }, 0);
  tl.fromTo(canvas, { scale: 1.02 }, { scale: 1.14, duration: 1 }, 0);
  chapters.forEach(function(el, i) {
    var s = spans[i]; if (!s) return;
    if (i > 0) tl.to(el, { autoAlpha: 1, y: 0, duration: 0.06, ease: 'power2.out' }, s[0]);
    if (i < chapters.length - 1) tl.to(el, { autoAlpha: 0, y: -40, duration: 0.06, ease: 'power2.in' }, s[1]);
  });
}

// ── Efectos de scroll con GSAP (de arriba hacia abajo en la página) ──
(function initScrollFX() {
  if (REDUCED_MOTION || typeof gsap === 'undefined' || typeof ScrollTrigger === 'undefined') return;
  var NC3D = (window.NC3D = window.NC3D || {});

  // 1. Hero inmersivo: el video avanza fotograma a fotograma con el scroll
  var hero = document.querySelector('.ed-hero--story');
  if (hero) initStoryHero(hero);

  // 2. Títulos palabra por palabra
  gsap.utils.toArray('.js-split').forEach(function(el) {
    var words = splitWords(el);
    if (!words.length) return;
    gsap.from(words, {
      yPercent: 115, rotate: 4, duration: 1.15, ease: 'expo.out', stagger: 0.04,
      scrollTrigger: { trigger: el, start: 'top 86%', once: true }
    });
  });

  // 3. "El oficio": las tijeras avanzan y cortan mientras la sección cruza la pantalla
  //    (sin fijar la página: el scroll nunca se congela)
  var story = document.getElementById('oficio');
  if (story) {
    ScrollTrigger.create({
      trigger: story, start: 'top bottom', end: 'bottom top',
      onUpdate: function(self) { NC3D.scissors = self.progress; }
    });
    gsap.from(story.querySelectorAll('.ed-fact'), {
      y: 30, opacity: 0, duration: 1, ease: 'expo.out', stagger: 0.12,
      scrollTrigger: { trigger: story.querySelector('.ed-facts'), start: 'top 85%', once: true }
    });
  }

  // 4. Carta de servicios: entran en cascada
  var items = gsap.utils.toArray('.ed-menu-item');
  if (items.length) {
    gsap.set(items, { y: 46, opacity: 0 });
    ScrollTrigger.batch(items, {
      start: 'top 92%', once: true,
      onEnter: function(batch) {
        gsap.to(batch, { y: 0, opacity: 1, duration: 1.1, ease: 'expo.out', stagger: 0.09, overwrite: true });
      }
    });
  }

  // 5. Galería: la foto se descubre como cortina y luego tiene parallax
  gsap.utils.toArray('.ed-gallery figure').forEach(function(fig, i) {
    var img = fig.querySelector('img');
    gsap.fromTo(fig, { clipPath: 'inset(100% 0% 0% 0%)' }, {
      clipPath: 'inset(0% 0% 0% 0%)', duration: 1.5, ease: 'expo.inOut', delay: (i % 3) * 0.12,
      scrollTrigger: { trigger: fig, start: 'top 88%', once: true }
    });
    if (img) {
      gsap.fromTo(img, { scale: 1.28, yPercent: -6 }, {
        scale: 1.08, yPercent: 6, ease: 'none',
        scrollTrigger: { trigger: fig, start: 'top bottom', end: 'bottom top', scrub: true }
      });
    }
  });

  // 6. Pasos: los números giran y entran
  var steps = gsap.utils.toArray('.ed-step');
  if (steps.length) {
    gsap.from(steps, {
      y: 60, opacity: 0, duration: 1.2, ease: 'expo.out', stagger: 0.14,
      scrollTrigger: { trigger: steps[0].parentNode, start: 'top 82%', once: true }
    });
    gsap.from('.ed-step-num', {
      rotate: -25, xPercent: -30, duration: 1.4, ease: 'expo.out', stagger: 0.14,
      scrollTrigger: { trigger: steps[0].parentNode, start: 'top 82%', once: true }
    });
  }

  // 7. Cierre: parallax del fondo y el poste gira con el scroll
  var cta = document.querySelector('.ed-cta');
  if (cta) {
    var bg = cta.querySelector(':scope > img');
    if (bg) {
      gsap.fromTo(bg, { yPercent: -8 }, {
        yPercent: 8, ease: 'none',
        scrollTrigger: { trigger: cta, start: 'top bottom', end: 'bottom top', scrub: true }
      });
    }
  }

  // 8. Poste de barbería (en Preguntas): gira mientras la sección cruza la pantalla
  var faq = document.getElementById('preguntas');
  if (faq) {
    ScrollTrigger.create({
      trigger: faq, start: 'top bottom', end: 'bottom top',
      onUpdate: function(self) { NC3D.pole = self.progress; }
    });
  }

  // Recalcular cuando cargan fuentes e imágenes (cambian las alturas)
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(function() { ScrollTrigger.refresh(); });
  window.addEventListener('load', function() { ScrollTrigger.refresh(); });
})();

// ── Booking Wizard ────────────────────────────────────────────
(function initWizard() {
  var form   = document.getElementById('wizard-form');
  if (!form) return;

  // Pre-selección desde URL param ?s=s1…s6
  (function preSelectService() {
    var s = new URLSearchParams(window.location.search).get('s');
    if (!s) return;
    var radio = document.getElementById(s);
    if (radio) radio.checked = true;
  })();
  var panels = form.querySelectorAll('.wizard-panel');
  var steps  = document.querySelectorAll('.wizard-step');
  var conns  = document.querySelectorAll('.wizard-connector');
  if (!panels.length) return;

  var current = 0;

  function updateUI(idx) {
    steps.forEach(function(step, i) {
      step.classList.remove('active', 'done');
      var node = step.querySelector('.wizard-step-node');
      if (i < idx) {
        step.classList.add('done');
        if (node) node.textContent = '✓';
      } else if (i === idx) {
        step.classList.add('active');
        if (node) node.textContent = i + 1;
      } else {
        if (node) node.textContent = i + 1;
      }
    });
    conns.forEach(function(c, i) { c.classList.toggle('done', i < idx); });
  }

  function goTo(idx, dir) {
    var from = panels[current];
    var to   = panels[idx];

    if (typeof gsap === 'undefined') {
      from.classList.remove('active');
      to.classList.add('active');
      current = idx;
      updateUI(idx);
      return;
    }

    var container = document.getElementById('wizard');
    container.style.minHeight = from.offsetHeight + 'px';

    gsap.to(from, {
      x: dir * -70, opacity: 0, duration: 0.28, ease: 'power2.in',
      onComplete: function() {
        from.classList.remove('active');
        from.style.opacity = '';
        from.style.transform = '';
        to.classList.add('active');
        gsap.fromTo(to,
          { x: dir * 70, opacity: 0 },
          {
            x: 0, opacity: 1, duration: 0.32, ease: 'power2.out',
            onComplete: function() { container.style.minHeight = ''; }
          }
        );
        current = idx;
        updateUI(idx);
      }
    });
  }

  function fillSummary() {
    var sel = form.querySelector('.service-option:checked + label .service-option-name');
    function setEl(id, val) {
      var el = document.getElementById(id);
      if (el) el.textContent = val || '—';
    }
    setEl('summary-servicio',  sel ? sel.textContent : null);
    setEl('summary-fecha',     document.getElementById('fecha')     ? document.getElementById('fecha').value     : null);
    setEl('summary-hora',      document.getElementById('hora')      ? document.getElementById('hora').value      : null);
    setEl('summary-nombre',    document.getElementById('nombre')    ? document.getElementById('nombre').value    : null);
    setEl('summary-direccion', document.getElementById('direccion') ? document.getElementById('direccion').value : null);
  }

  function validateStep(idx) {
    if (idx === 0) {
      if (!form.querySelector('.service-option:checked'))       { mostrarToast('Selecciona un servicio'); return false; }
      var f = document.getElementById('fecha');
      if (!f || !f.value)                                       { mostrarToast('Selecciona una fecha');   return false; }
      var h = document.getElementById('hora');
      if (!h || !h.value)                                       { mostrarToast('Selecciona una hora');    return false; }
    }
    if (idx === 1) {
      var n  = document.getElementById('nombre');
      var em = document.getElementById('email');
      var t  = document.getElementById('telefono');
      var d  = document.getElementById('direccion');
      if (!n  || !n.value.trim())  { mostrarToast('Ingresa tu nombre');      return false; }
      if (!em || !em.value.trim()) { mostrarToast('Ingresa tu correo');      return false; }
      if (!t  || !t.value.trim())  { mostrarToast('Ingresa tu teléfono');   return false; }
      if (!d  || !d.value.trim())  { mostrarToast('Ingresa tu dirección');  return false; }
    }
    return true;
  }

  form.addEventListener('click', function(e) {
    var nextBtn = e.target.closest('[data-next]');
    var prevBtn = e.target.closest('[data-prev]');

    if (nextBtn) {
      var nextIdx = parseInt(nextBtn.dataset.next);
      if (!validateStep(current)) return;
      if (nextIdx === 2) fillSummary();
      goTo(nextIdx, 1);
    }
    if (prevBtn) {
      goTo(parseInt(prevBtn.dataset.prev), -1);
    }
  });

  updateUI(0);
})();

// ── Star Picker ───────────────────────────────────────────────
(function initStarPicker() {
  var starBtns    = document.querySelectorAll('.star-btn');
  var estrellaVal = document.getElementById('estrellas-val');
  if (!starBtns.length || !estrellaVal) return;

  starBtns.forEach(function(b) { b.classList.add('active'); });

  starBtns.forEach(function(btn) {
    btn.addEventListener('click', function() {
      var val = parseInt(btn.dataset.val);
      estrellaVal.value = val;
      starBtns.forEach(function(b) { b.classList.toggle('active', parseInt(b.dataset.val) <= val); });
    });
    btn.addEventListener('mouseenter', function() {
      var val = parseInt(btn.dataset.val);
      starBtns.forEach(function(b) { b.classList.toggle('active', parseInt(b.dataset.val) <= val); });
    });
  });

  var picker = document.getElementById('star-picker');
  if (picker) {
    picker.addEventListener('mouseleave', function() {
      var cur = parseInt(estrellaVal.value);
      starBtns.forEach(function(b) { b.classList.toggle('active', parseInt(b.dataset.val) <= cur); });
    });
  }
})();

// ── Cart badge ────────────────────────────────────────────────
function agregarAlCarrito(productoId, btn) {
  fetch('/carrito/agregar/' + productoId, { method: 'POST' })
    .then(function(r) { return r.json(); })
    .then(function(data) {
      if (data.exito) {
        var badge = document.getElementById('cart-badge');
        if (badge) { badge.textContent = data.total_items; badge.classList.remove('cart-badge--hidden'); }
        if (btn) {
          var orig = btn.innerHTML;
          btn.innerHTML = '✓ Agregado';
          btn.classList.add('added');
          btn.disabled = true;
          setTimeout(function() { btn.innerHTML = orig; btn.classList.remove('added'); btn.disabled = false; }, 1800);
        }
        mostrarToast('Producto agregado al carrito');
      }
    })
    .catch(function() { mostrarToast('Error al agregar. Intenta de nuevo.'); });
}
