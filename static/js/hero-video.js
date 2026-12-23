/* NomadCuts · hero en video. Elige el corte horizontal o vertical según la pantalla, se detiene fuera de vista y
   respeta «reducir movimiento» y el ahorro de datos (queda la imagen fija y el video solo arranca si se pide). */
(function () {
  var hero = document.querySelector('.hv');
  if (!hero) return;
  document.body.classList.add('hero-claro');            // menú oscuro mientras está sobre el video
  if (hero.getBoundingClientRect().bottom > 120) {       // desde el primer pintado; luego lo llevan script.js / portada.js
    document.querySelectorAll('.nav').forEach(function (n) { n.classList.add('transparent'); });
    document.querySelectorAll('.w-cab').forEach(function (n) { n.classList.add('sobre-hero'); });
  }
  var video = hero.querySelector('.hv-video'), boton = hero.querySelector('.hv-pausa');
  var vertical = matchMedia('(max-aspect-ratio: 4/5)');
  var quieto = matchMedia('(prefers-reduced-motion: reduce)').matches ||
    !!(navigator.connection && navigator.connection.saveData);
  var visible = true;

  function poner() { video.src = vertical.matches ? video.dataset.alto : video.dataset.ancho; }
  function pintar() {
    boton.classList.toggle('en-pausa', quieto);
    boton.setAttribute('aria-label', quieto ? 'Reproducir video' : 'Pausar video');
  }
  function aplicar() {
    if (quieto || !visible) { video.pause(); return; }
    if (!video.getAttribute('src')) poner();
    var p = video.play();
    if (p && p.catch) p.catch(function (e) { if (e.name === 'NotAllowedError') { quieto = true; pintar(); } });
  }
  video.muted = true;
  video.addEventListener('playing', function () { video.classList.add('listo'); });
  video.addEventListener('error', function () { video.classList.remove('listo'); boton.hidden = true; });
  boton.addEventListener('click', function () { quieto = !quieto; pintar(); aplicar(); });
  vertical.addEventListener('change', function () {
    if (!video.getAttribute('src')) return;
    video.classList.remove('listo'); poner(); aplicar();
  });
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(function (e) { visible = e[e.length - 1].isIntersecting; aplicar(); }).observe(hero);
  }
  boton.hidden = false; pintar(); aplicar();
})();
