/* NomadCuts · portada nueva: cabecera transparente sobre el hero y llegada correcta a «#disponibilidad» desde otras
   páginas (el hero fijado cambia la altura de la página después de cargar). */
const cab = document.querySelector('.w-cab'), hero = document.querySelector('.nx-hero');
if (cab && hero) {
  const pintar = () => {
    const caja = hero.parentElement.classList.contains('pin-spacer') ? hero.parentElement : hero;
    cab.classList.toggle('sobre-hero', caja.getBoundingClientRect().bottom > cab.offsetHeight + 40);
  };
  pintar();
  addEventListener('scroll', pintar, { passive: true });
  addEventListener('resize', pintar);
}
const destino = location.hash.length > 1 && document.getElementById(location.hash.slice(1));
if (destino) {
  let movido = false;
  ['wheel', 'touchstart', 'keydown'].forEach((e) => addEventListener(e, () => { movido = true; }, { once: true, passive: true }));
  const ir = () => { if (!movido) destino.scrollIntoView({ behavior: 'instant', block: 'start' }); };
  ir();
  addEventListener('load', () => { ir(); setTimeout(ir, 250); });
}
// Tocar un servicio de la carta lo deja elegido en el buscador.
document.querySelectorAll('[data-servicio]').forEach((a) => a.addEventListener('click', () => {
  document.querySelectorAll('#disponibilidad input[name=servicio]').forEach((r) => { r.checked = r.value === a.dataset.servicio; });
}));
// La tira de fotos también se arrastra con el mouse (con el dedo ya se desliza sola).
const tira = document.querySelector('.p-tira');
if (tira) {
  let x = null;
  tira.addEventListener('pointerdown', (e) => { if (e.pointerType === 'mouse') { x = e.clientX; tira.classList.add('is-mano'); } });
  addEventListener('pointermove', (e) => { if (x !== null) { tira.scrollLeft -= e.clientX - x; x = e.clientX; } });
  addEventListener('pointerup', () => { x = null; tira.classList.remove('is-mano'); });
}
