// ============================================================
//  NomadCuts — Hero: zoom a través de "NOMAD" + transiciones líquidas
//  · La palabra NOMAD es una máscara sobre un lienzo WebGL.
//  · Al hacer scroll la cámara entra por la O y cae dentro de las fotos.
//  · Las fotos cambian con un shader de ruido (efecto líquido) y
//    reaccionan al mouse con ondas suaves.
// ============================================================
import * as THREE from 'three';

// La palabra ocupa ~86% del ancho (o lo que permita la altura)
function layoutMask(svg, word) {
  const w = svg.clientWidth || window.innerWidth;
  const h = svg.clientHeight || window.innerHeight;
  svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
  word.setAttribute('font-size', 100);
  // Medimos con canvas: funciona aunque la máscara esté oculta (p. ej. recarga a mitad del scroll)
  let len = 0;
  try {
    const ctx = (layoutMask._c ||= document.createElement('canvas')).getContext('2d');
    ctx.font = "400 100px Anton, Impact, 'Arial Narrow', sans-serif";
    len = ctx.measureText('NOMAD').width * 0.99;   // letter-spacing -.01em
  } catch (e) {}
  const target = w * (w < 700 ? 0.9 : 0.84);
  let size = len ? (100 * target) / len : w * 0.3;
  size = Math.min(size, h * 0.62);
  word.setAttribute('font-size', size.toFixed(1));
  word.setAttribute('x', w / 2);
  word.setAttribute('y', h / 2);
  // Altura visible de las letras (Anton ≈ 0.74em) para colocar el texto de abajo
  svg.parentElement.style.setProperty('--nx-half', (size * 0.37).toFixed(0) + 'px');
}

// Punto sobre el trazo izquierdo de la "O" (índice 1): por ahí entra la cámara
function zoomOrigin(svg, word) {
  try {
    const r = word.getExtentOfChar(1);
    const sx = svg.clientWidth / svg.viewBox.baseVal.width || 1;
    return { x: (r.x + r.width * 0.16) * sx, y: (r.y + r.height * 0.5) * sx };
  } catch (e) {
    return { x: svg.clientWidth * 0.36, y: svg.clientHeight * 0.5 };
  }
}

function splitChars(el) {
  // "Tu casa" → <span class="ln"><span class="ch">T</span>…</span>
  const p = el.matches('p') ? el : el.querySelector('p');
  const text = p.textContent.trim();
  p.textContent = '';
  const ln = document.createElement('span');
  ln.className = 'ln';
  for (const c of text) {
    const s = document.createElement('span');
    s.className = 'ch';
    s.textContent = c === ' ' ? ' ' : c;
    ln.appendChild(s);
  }
  p.appendChild(ln);
  return ln.querySelectorAll('.ch');
}

const VERT = /* glsl */`
  varying vec2 vUv;
  void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }
`;

const FRAG = /* glsl */`
  precision highp float;
  varying vec2 vUv;
  uniform sampler2D uA;
  uniform sampler2D uB;
  uniform float uAspA;
  uniform float uAspB;
  uniform vec2  uRes;
  uniform float uMix;
  uniform float uTime;
  uniform float uZoom;
  uniform vec2  uMouse;
  uniform float uHover;

  float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
  float noise(vec2 p) {
    vec2 i = floor(p), f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1, 0)), u.x),
               mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), u.x), u.y);
  }
  float fbm(vec2 p) {
    float v = 0.0, a = 0.5;
    for (int i = 0; i < 5; i++) { v += a * noise(p); p *= 2.02; a *= 0.5; }
    return v;
  }
  vec2 cover(vec2 uv, float texAsp) {
    float scr = uRes.x / uRes.y;
    vec2 s = scr > texAsp ? vec2(1.0, texAsp / scr) : vec2(scr / texAsp, 1.0);
    return (uv - 0.5) * s + 0.5;
  }

  void main() {
    vec2 uv = vUv;
    // empuje lento hacia adelante
    uv = (uv - 0.5) / (1.0 + uZoom) + 0.5;

    // ondas alrededor del mouse
    vec2 asp = vec2(uRes.x / uRes.y, 1.0);
    vec2 d = (uv - uMouse) * asp;
    float dist = length(d);
    uv += normalize(d + 1e-5) / asp * sin(dist * 38.0 - uTime * 3.2) * 0.006 * exp(-dist * 6.0) * uHover;

    // transición líquida guiada por ruido
    float n = fbm(uv * 2.6 + vec2(uTime * 0.04, -uTime * 0.03));
    float edge = uMix * 1.3 - 0.15;
    float t = smoothstep(edge - 0.12, edge + 0.12, n);
    float wave = sin(uMix * 3.14159);
    vec2 warp = (vec2(fbm(uv * 3.0 + 7.3), fbm(uv * 3.0 - 2.1)) - 0.5) * 0.16 * wave;

    vec4 a = texture2D(uA, cover(uv + warp * (1.0 - t), uAspA));
    vec4 b = texture2D(uB, cover(uv - warp * t, uAspB));
    vec3 col = mix(b.rgb, a.rgb, t);

    // borde dorado en el frente de la transición
    float rim = smoothstep(0.1, 0.0, abs(n - edge)) * wave;
    col += vec3(0.79, 0.66, 0.42) * rim * 0.35;

    // grano y viñeta
    col += (hash(vUv * uRes + uTime) - 0.5) * 0.035;
    float vig = smoothstep(1.15, 0.35, length((vUv - 0.5) * vec2(1.2, 1.0)));
    col *= mix(0.55, 1.0, vig);
    gl_FragColor = vec4(col, 1.0);
  }
`;

function initHero(hero, svg, word) {
  const canvas = hero.querySelector('.nx-gl');
  const video = hero.querySelector('.nx-video');
  const kicker = hero.querySelector('.nx-kicker');
  const cue = hero.querySelector('.nx-cue');
  const words = [...hero.querySelectorAll('.nx-w')];
  const mobile = window.matchMedia('(max-width: 767px)').matches;

  // ── WebGL ──────────────────────────────────────────────
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: false, alpha: false, powerPreference: 'high-performance' });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, mobile ? 1.5 : 2));
  const scene = new THREE.Scene();
  const camera = new THREE.Camera();

  const black = new THREE.DataTexture(new Uint8Array([12, 11, 10, 255]), 1, 1);
  black.needsUpdate = true;

  const uniforms = {
    uA: { value: black }, uB: { value: black },
    uAspA: { value: 1 }, uAspB: { value: 1 },
    uRes: { value: new THREE.Vector2(1, 1) },
    uMix: { value: 0 }, uTime: { value: 0 }, uZoom: { value: 0 },
    uMouse: { value: new THREE.Vector2(0.5, 0.5) }, uHover: { value: 0 },
  };
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(2, 2),
    new THREE.ShaderMaterial({ uniforms, vertexShader: VERT, fragmentShader: FRAG }));
  scene.add(mesh);

  // Diapositivas: video de herramientas (dentro de NOMAD) → fotos
  const base = (document.querySelector('link[rel=stylesheet][href*="style.css"]')?.href || '/static/css/style.css')
    .replace(/css\/style\.css.*$/, '');
  const slides = [
    { tex: black, asp: 16 / 9 },
    { src: base + 'img/barbero-tijera.webp', tex: black, asp: 0.75 },
    { src: base + 'img/barbero-maquina.webp', tex: black, asp: 0.75 },
    { src: base + 'img/corte.jpg', tex: black, asp: 0.667 },
  ];

  const vtex = new THREE.VideoTexture(video);
  vtex.minFilter = THREE.LinearFilter;
  const useVideo = () => {
    slides[0].tex = vtex;
    slides[0].asp = (video.videoWidth / video.videoHeight) || 16 / 9;
    hero.classList.add('nx-on');
  };
  // El video puede haber cargado antes de que este módulo corra
  if (video.readyState >= 2) useVideo();
  else video.addEventListener('loadeddata', useVideo, { once: true });
  const playVideo = () => { const p = video.play(); if (p && p.catch) p.catch(() => {}); };
  video.addEventListener('canplay', playVideo, { once: true });
  playVideo();
  // iOS: si el autoplay se bloquea, arranca con el primer toque o scroll
  ['touchstart', 'scroll'].forEach((ev) => window.addEventListener(ev, () => { if (video.paused) playVideo(); }, { once: true, passive: true }));

  const loader = new THREE.TextureLoader();
  slides.slice(1).forEach((s) => {
    loader.load(s.src, (t) => {
      t.minFilter = THREE.LinearFilter;
      t.generateMipmaps = false;
      s.tex = t;
      s.asp = t.image.width / t.image.height;
    });
  });

  function resize() {
    const w = hero.clientWidth, h = hero.clientHeight;
    renderer.setSize(w, h, false);
    uniforms.uRes.value.set(w, h);
    layoutMask(svg, word);
  }
  resize();
  window.addEventListener('resize', () => { resize(); ScrollTrigger.refresh(); });

  // Mouse: ondas suaves
  const mouse = { x: 0.5, y: 0.5, hover: 0 };
  hero.addEventListener('pointermove', (e) => {
    const r = hero.getBoundingClientRect();
    mouse.x = (e.clientX - r.left) / r.width;
    mouse.y = 1 - (e.clientY - r.top) / r.height;
    mouse.hover = 1;
  });
  hero.addEventListener('pointerleave', () => { mouse.hover = 0; });

  // ── Estado guiado por el scroll ────────────────────────
  const state = { slide: 0, zoom: 0 };
  let visible = true;
  const clock = new THREE.Clock();

  function frame() {
    if (visible) {
      const i = Math.min(Math.floor(state.slide), slides.length - 1);
      const j = Math.min(i + 1, slides.length - 1);
      const f = Math.min(Math.max(state.slide - i, 0), 1);
      uniforms.uA.value = slides[i].tex; uniforms.uAspA.value = slides[i].asp;
      uniforms.uB.value = slides[j].tex; uniforms.uAspB.value = slides[j].asp;
      uniforms.uMix.value = f;
      uniforms.uZoom.value = state.zoom;
      uniforms.uTime.value = clock.getElapsedTime();
      uniforms.uMouse.value.x += (mouse.x - uniforms.uMouse.value.x) * 0.08;
      uniforms.uMouse.value.y += (mouse.y - uniforms.uMouse.value.y) * 0.08;
      uniforms.uHover.value += (mouse.hover - uniforms.uHover.value) * 0.05;
      renderer.render(scene, camera);
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);

  // ── Línea de tiempo ───────────────────────────────────
  const chars = words.map(splitChars);
  gsap.set(words, { autoAlpha: 1 });
  chars.forEach((c) => gsap.set(c, { yPercent: 110 }));
  const cta = hero.querySelector('.nx-cta');
  gsap.set(cta, { autoAlpha: 0, y: 20 });

  const o = { scale: 1 };
  const applyMask = () => {
    const p = zoomOrigin(svg, word);
    svg.style.transformOrigin = `${p.x}px ${p.y}px`;
    svg.style.transform = o.scale <= 1.001 ? 'none' : `scale(${o.scale})`;
  };
  applyMask();

  const tl = gsap.timeline({
    defaults: { ease: 'none' },
    scrollTrigger: {
      trigger: hero, start: 'top top', end: mobile ? '+=380%' : '+=460%',
      pin: true, scrub: 0.8, anticipatePin: 1, invalidateOnRefresh: true, refreshPriority: 10,
      onToggle: (self) => { visible = self.isActive || self.progress < 1; },
      onLeave: () => { visible = false; },
      onEnterBack: () => { visible = true; },
    },
  });

  // 0 → 0.24: entrar por la O
  tl.to([kicker, cue], { autoAlpha: 0, duration: 0.04 }, 0)
    .to(o, { scale: mobile ? 70 : 110, duration: 0.24, ease: 'power2.in', onUpdate: applyMask }, 0)
    .to(svg, { autoAlpha: 0, duration: 0.03 }, 0.22)
    .fromTo(state, { zoom: 0.18 }, { zoom: 0, duration: 0.26, ease: 'power2.out' }, 0)

  // capítulos
    .to(state, { slide: 1, duration: 0.14, ease: 'power1.inOut' }, 0.26)
    .to(chars[0], { yPercent: 0, stagger: 0.006, duration: 0.06, ease: 'power3.out' }, 0.34)
    .to(chars[0], { yPercent: -110, stagger: 0.004, duration: 0.05, ease: 'power2.in' }, 0.5)

    .to(state, { slide: 2, duration: 0.14, ease: 'power1.inOut' }, 0.52)
    .to(chars[1], { yPercent: 0, stagger: 0.006, duration: 0.06, ease: 'power3.out' }, 0.6)
    .to(chars[1], { yPercent: -110, stagger: 0.004, duration: 0.05, ease: 'power2.in' }, 0.74)

    .to(state, { slide: 3, duration: 0.14, ease: 'power1.inOut' }, 0.76)
    .to(chars[2], { yPercent: 0, stagger: 0.006, duration: 0.06, ease: 'power3.out' }, 0.86)
    .to(cta, { autoAlpha: 1, y: 0, duration: 0.05, ease: 'power2.out' }, 0.9)
    .to(state, { zoom: 0.06, duration: 0.24 }, 0.76);

  ScrollTrigger.sort();
  ScrollTrigger.refresh();
}

// ── Arranque (al final: los shaders ya están definidos) ──
const hero = document.querySelector('.nx-hero');
const REDUCED = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function webglOK() {
  try {
    const c = document.createElement('canvas');
    return !!(c.getContext('webgl2') || c.getContext('webgl'));
  } catch (e) { return false; }
}

if (hero) {
  const svg = hero.querySelector('.nx-mask');
  const word = hero.querySelector('.nx-word-svg');
  layoutMask(svg, word);
  if (document.fonts && document.fonts.load) {
    document.fonts.load('400 100px Anton').then(() => layoutMask(svg, word)).catch(() => {});
  }

  if (REDUCED || !webglOK() || typeof gsap === 'undefined' || typeof ScrollTrigger === 'undefined') {
    hero.classList.add('nx-static');
  } else {
    initHero(hero, svg, word);
  }
}
