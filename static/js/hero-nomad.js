// ============================================================
//  NomadCuts — Hero: "NOMADCUTS" hecho de cabello (WebGL)
//  · Miles de mechones nacen dentro de las letras y se mecen solos.
//  · El cursor (o el dedo) peina el pelo y suelta herramientas de
//    barbería que suben flotando, giran y se desvanecen.
//  · Al hacer scroll los mechones salen volando y emergen las fotos
//    con una transición líquida.
// ============================================================
import * as THREE from 'three';

const WORD = 'NOMADCUTS';
const FONT = "400 200px Anton, Impact, 'Haettenschweiler', 'Arial Narrow Bold', sans-serif";

// ── Fondo: fotos con transición líquida ────────────────────
const BG_VERT = /* glsl */`
  varying vec2 vUv;
  void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }
`;
const BG_FRAG = /* glsl */`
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
    vec2 uv = (vUv - 0.5) / (1.0 + uZoom) + 0.5;
    vec2 asp = vec2(uRes.x / uRes.y, 1.0);
    vec2 d = (uv - uMouse) * asp;
    float dist = length(d);
    uv += normalize(d + 1e-5) / asp * sin(dist * 38.0 - uTime * 3.2) * 0.006 * exp(-dist * 6.0) * uHover;

    float n = fbm(uv * 2.6 + vec2(uTime * 0.04, -uTime * 0.03));
    float edge = uMix * 1.3 - 0.15;
    float t = smoothstep(edge - 0.12, edge + 0.12, n);
    float wave = sin(uMix * 3.14159);
    vec2 warp = (vec2(fbm(uv * 3.0 + 7.3), fbm(uv * 3.0 - 2.1)) - 0.5) * 0.16 * wave;
    vec4 a = texture2D(uA, cover(uv + warp * (1.0 - t), uAspA));
    vec4 b = texture2D(uB, cover(uv - warp * t, uAspB));
    vec3 col = mix(b.rgb, a.rgb, t);
    float rim = smoothstep(0.1, 0.0, abs(n - edge)) * wave;
    col += vec3(0.79, 0.66, 0.42) * rim * 0.35;

    col += (hash(vUv * uRes + uTime) - 0.5) * 0.035;
    float vig = smoothstep(1.15, 0.35, length((vUv - 0.5) * vec2(1.2, 1.0)));
    col *= mix(0.55, 1.0, vig);
    gl_FragColor = vec4(col, 1.0);
  }
`;


// ── Siluetas de barbería (atlas dibujado en canvas, 6 celdas) ──
const ICONS = 6;
function makeAtlas() {
  const S = 128;
  const c = document.createElement('canvas');
  c.width = S * ICONS; c.height = S;
  const g = c.getContext('2d');
  g.fillStyle = '#fff'; g.strokeStyle = '#fff'; g.lineCap = 'round'; g.lineJoin = 'round';
  const cell = (i, draw) => { g.save(); g.translate(i * S + S / 2, S / 2); draw(); g.restore(); };
  const ring = (x, y, r, w) => { g.lineWidth = w; g.beginPath(); g.arc(x, y, r, 0, Math.PI * 2); g.stroke(); };

  // 0 · Tijeras
  cell(0, () => {
    g.rotate(-Math.PI / 4);
    ring(-14, 30, 12, 7); ring(14, 30, 12, 7);
    g.beginPath(); g.moveTo(-9, 18); g.lineTo(6, -52); g.lineTo(10, -50); g.lineTo(0, 16); g.closePath(); g.fill();
    g.beginPath(); g.moveTo(9, 18); g.lineTo(-6, -52); g.lineTo(-10, -50); g.lineTo(0, 16); g.closePath(); g.fill();
    g.beginPath(); g.arc(0, 8, 4, 0, Math.PI * 2); g.fill();
  });
  // 1 · Peine
  cell(1, () => {
    g.rotate(-0.35);
    g.beginPath(); g.roundRect(-50, -20, 100, 14, 6); g.fill();
    g.lineWidth = 5;
    for (let x = -44; x <= 44; x += 9) { g.beginPath(); g.moveTo(x, -8); g.lineTo(x, x < 0 ? 22 : 16); g.stroke(); }
  });
  // 2 · Navaja
  cell(2, () => {
    g.rotate(-0.5);
    g.beginPath(); g.moveTo(-52, -6); g.lineTo(8, -16); g.quadraticCurveTo(24, -16, 24, -2); g.lineTo(24, 4); g.lineTo(-52, 6); g.closePath(); g.fill();
    g.beginPath(); g.roundRect(18, -4, 40, 12, 6); g.fill();
    ring(-52, 0, 5, 4);
  });
  // 3 · Máquina
  cell(3, () => {
    g.rotate(0.35);
    g.beginPath(); g.roundRect(-18, -30, 36, 80, 14); g.fill();
    g.beginPath(); g.roundRect(-22, -46, 44, 14, 3); g.fill();
    g.lineWidth = 3.5;
    for (let x = -18; x <= 18; x += 6) { g.beginPath(); g.moveTo(x, -46); g.lineTo(x, -56); g.stroke(); }
    g.globalCompositeOperation = 'destination-out';
    g.beginPath(); g.roundRect(-8, -14, 16, 6, 3); g.fill();
    g.globalCompositeOperation = 'source-over';
  });
  // 4 · Bigote
  cell(4, () => {
    g.beginPath();
    g.moveTo(0, -6);
    g.bezierCurveTo(14, -22, 34, -18, 44, -2);
    g.bezierCurveTo(52, 10, 60, 6, 58, -8);
    g.bezierCurveTo(66, 12, 50, 26, 34, 16);
    g.bezierCurveTo(22, 10, 10, 8, 0, 14);
    g.bezierCurveTo(-10, 8, -22, 10, -34, 16);
    g.bezierCurveTo(-50, 26, -66, 12, -58, -8);
    g.bezierCurveTo(-60, 6, -52, 10, -44, -2);
    g.bezierCurveTo(-34, -18, -14, -22, 0, -6);
    g.fill();
  });
  // 5 · Poste de barbero
  cell(5, () => {
    g.beginPath(); g.roundRect(-14, -40, 28, 80, 12); g.fill();
    g.beginPath(); g.roundRect(-20, -52, 40, 12, 6); g.fill();
    g.beginPath(); g.roundRect(-20, 40, 40, 12, 6); g.fill();
    g.globalCompositeOperation = 'destination-out';
    g.lineWidth = 7;
    for (let y = -54; y <= 50; y += 20) { g.beginPath(); g.moveTo(-16, y + 14); g.lineTo(16, y - 2); g.stroke(); }
    g.globalCompositeOperation = 'source-over';
    g.beginPath(); g.roundRect(-20, -52, 40, 12, 6); g.fill();
    g.beginPath(); g.roundRect(-20, 40, 40, 12, 6); g.fill();
  });
  const t = new THREE.CanvasTexture(c);
  t.minFilter = THREE.LinearMipmapLinearFilter;
  t.generateMipmaps = true;
  return t;
}

// ── Cabello: cada mechón es una cinta fina que nace dentro de la letra ──
const SEGS = 5;   // tramos por mechón

const HAIR_VERT = /* glsl */`
  attribute vec2 aRoot;
  attribute vec2 aScatter;
  attribute vec4 aRand;
  attribute float aT;
  attribute float aSide;
  attribute float aLayer;
  uniform float uTime;
  uniform float uDisp;
  uniform float uW;
  uniform float uLen;
  uniform float uWidth;
  uniform vec2  uMouse;
  uniform float uMouseOn;
  uniform float uRadius;
  varying float vT;
  varying float vAlpha;
  varying float vTone;
  varying float vSide;
  varying float vLayer;
  varying vec2  vTan;
  varying float vBand;

  vec2 rot(vec2 p, float a) { float c = cos(a), s = sin(a); return mat2(c, -s, s, c) * p; }
  float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
  float noise(vec2 p) {
    vec2 i = floor(p), f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1, 0)), u.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), u.x), u.y);
  }

  // Forma del mechón en el punto t (0 = raíz, 1 = punta)
  vec2 strand(float t) {
    // campo de flujo: los vecinos se peinan en la misma dirección
    float flow = noise(aRoot * 0.006 + 3.1) - 0.5;
    float clump = noise(aRoot * 0.03 + 7.7) - 0.5;
    float ang = -1.5708 + flow * 1.1 + clump * 0.35 + (aRand.x - 0.5) * 0.12;
    vec2 dir = vec2(cos(ang), sin(ang));
    vec2 nrm = vec2(-dir.y, dir.x);
    float L = uLen * (aLayer > 0.5 ? (0.9 + aRand.y * 0.7) : (0.45 + aRand.y * 0.35));
    vec2 p = aRoot + dir * L * t;
    // ondulación del grupo + viento que recorre todo el pelo
    float curl = (noise(aRoot * 0.012 + 1.3) - 0.5) * 1.3;
    float wind = sin(uTime * 1.05 - aRoot.x * 0.006 + aRoot.y * 0.004) * 0.16
               + sin(uTime * 2.3 + aRoot.x * 0.02) * 0.04;
    p += nrm * (curl + wind) * L * t * t;
    p += nrm * sin(t * 6.2831 + aRand.z * 6.2831) * L * 0.04 * t;   // leve onda propia
    // el cursor peina: aparta el pelo hacia los lados
    vec2 d = aRoot - uMouse;
    float f = exp(-dot(d, d) / (uRadius * uRadius)) * uMouseOn;
    vec2 away = normalize(d + 0.001);
    p += (away * 1.2 + vec2(-away.y, away.x) * 0.3) * f * L * 1.5 * t * t;
    return p;
  }

  void main() {
    float t = aT;
    vec2 p = strand(t);
    vec2 q = strand(min(t + 0.04, 1.0)) - strand(max(t - 0.04, 0.0));
    vec2 tan = normalize(q + 1e-5);
    vec2 n = vec2(-tan.y, tan.x);
    float w = uWidth * (aLayer > 0.5 ? 1.0 : 1.6) * (1.0 - t * 0.85);   // se afina hacia la punta
    p += n * aSide * w;

    float k = clamp(uDisp * 1.7 - aRand.z * 0.45 - (aRoot.x / uW + 0.5) * 0.35, 0.0, 1.0);
    k = k * k * (3.0 - 2.0 * k);
    vec2 sc = rot(aScatter, k * (aRand.x - 0.5) * 3.0 + uTime * 0.05 * k) + vec2(0.0, k * k * 120.0 * aRand.y);
    p = mix(p, sc + rot(p - aRoot, k * (aRand.w - 0.5) * 6.0), k);

    gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 0.0, 1.0);
    vT = t;
    vTone = aRand.y;
    vSide = aSide;
    vLayer = aLayer;
    vTan = tan;
    // posición de la banda de brillo: varía suave entre grupos de mechones
    vBand = 0.32 + (noise(aRoot * 0.01 + 5.0) - 0.5) * 0.35;
    vAlpha = (1.0 - k * 0.8) * (1.0 - smoothstep(0.75, 1.0, uDisp));
  }
`;
const HAIR_FRAG = /* glsl */`
  precision highp float;
  varying float vT;
  varying float vAlpha;
  varying float vTone;
  varying float vSide;
  varying float vLayer;
  varying vec2  vTan;
  varying float vBand;
  void main() {
    // castaño natural: raíz oscura (sombra interna), medios cálidos, puntas algo más claras
    vec3 root = vec3(0.20, 0.13, 0.075);
    vec3 mid  = vec3(0.55, 0.37, 0.21);
    vec3 tip  = vec3(0.78, 0.58, 0.36);
    vec3 col = mix(root, mid, smoothstep(0.0, 0.5, vT));
    col = mix(col, tip, smoothstep(0.5, 1.0, vT));
    col *= 0.75 + vTone * 0.5;
    if (vLayer < 0.5) col *= 0.7;                              // capa de volumen, en sombra

    // brillo tipo Kajiya-Kay: reflejo blanco y uno secundario dorado
    vec2 L = normalize(vec2(1.0, 0.3));                        // luz lateral: cruza los mechones
    float dTL = dot(vTan, L);
    float sinTL = sqrt(max(0.0, 1.0 - dTL * dTL));
    float band = exp(-pow((vT - vBand) / 0.13, 2.0));
    float band2 = exp(-pow((vT - vBand - 0.2) / 0.18, 2.0));
    float spec  = pow(sinTL, 24.0) * band * (0.7 + vTone * 0.7);
    float spec2 = pow(sinTL, 8.0) * band2 * 0.45;
    col += vec3(1.0, 0.95, 0.86) * spec * (vLayer > 0.5 ? 1.1 : 0.4);
    col += vec3(0.85, 0.62, 0.32) * spec2;

    // bordes suaves del mechón y puntas que se desvanecen
    float edge = 1.0 - smoothstep(0.35, 1.0, abs(vSide));
    float a = vAlpha * edge * (1.0 - smoothstep(0.8, 1.0, vT) * 0.7) * (vLayer > 0.5 ? 0.92 : 1.0);
    gl_FragColor = vec4(col, a);
  }
`;

// ── Herramientas que brotan del cursor ──────────────────────
const TOOL_VERT = /* glsl */`
  attribute float aIcon;
  attribute float aAng;
  attribute float aAlpha;
  attribute float aScale;
  attribute float aTone;
  uniform float uDpr;
  uniform float uSize;
  varying float vIcon;
  varying float vAng;
  varying float vAlpha;
  varying float vTone;
  void main() {
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position.xy, 0.0, 1.0);
    gl_PointSize = uSize * aScale * uDpr;
    vIcon = aIcon; vAng = aAng; vAlpha = aAlpha; vTone = aTone;
  }
`;
const TOOL_FRAG = /* glsl */`
  precision highp float;
  uniform sampler2D uAtlas;
  varying float vIcon;
  varying float vAng;
  varying float vAlpha;
  varying float vTone;
  void main() {
    vec2 c = gl_PointCoord - 0.5;
    float ca = cos(vAng), sa = sin(vAng);
    c = mat2(ca, -sa, sa, ca) * c;
    if (abs(c.x) > 0.5 || abs(c.y) > 0.5) discard;
    float m = texture2D(uAtlas, vec2((vIcon + c.x + 0.5) / 6.0, 0.5 - c.y)).a;
    if (m < 0.02) discard;
    vec3 col = mix(vec3(0.79, 0.66, 0.42), vec3(0.95, 0.92, 0.86), vTone);
    gl_FragColor = vec4(col, m * vAlpha);
  }
`;

function webglOK() {
  try {
    const c = document.createElement('canvas');
    return !!(c.getContext('webgl2') || c.getContext('webgl'));
  } catch (e) { return false; }
}

// Dibuja la palabra en un canvas y devuelve las raíces de los mechones
function sampleWord(w, h, mobile) {
  const c = document.createElement('canvas');
  c.width = Math.round(w); c.height = Math.round(h);
  const ctx = c.getContext('2d');
  const lines = w < 640 ? ['NOMAD', 'CUTS'] : [WORD];
  ctx.font = FONT;
  const len = Math.max(...lines.map((l) => ctx.measureText(l).width)) || 1;
  let size = (200 * w * (lines.length > 1 ? 0.88 : 0.86)) / len;
  size = Math.min(size, (h * 0.5) / lines.length);
  const lh = size * 0.92;
  ctx.font = FONT.replace('200px', size.toFixed(1) + 'px');
  ctx.fillStyle = '#fff';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  lines.forEach((l, i) => ctx.fillText(l, w / 2, h / 2 + (i - (lines.length - 1) / 2) * lh));
  const half = size * 0.37 + ((lines.length - 1) * lh) / 2;
  const data = ctx.getImageData(0, 0, c.width, c.height).data;
  const W = c.width, H = c.height;

  let filled = 0, minY = H, maxY = 0;
  for (let i = 3; i < data.length; i += 16) if (data[i] > 128) filled++;
  const target = mobile ? 9000 : 22000;
  const step = Math.max(1.6, Math.sqrt((filled * 4) / target));
  const roots = [];
  // de arriba hacia abajo: los mechones de abajo se dibujan encima
  for (let y = 0; y < H; y += step) {
    for (let x = 0; x < W; x += step) {
      const jx = x + (Math.random() - 0.5) * step, jy = y + (Math.random() - 0.5) * step;
      const ix = Math.round(jx), iy = Math.round(jy);
      if (ix < 0 || iy < 0 || ix >= W || iy >= H) continue;
      if (data[(iy * W + ix) * 4 + 3] > 128) {
        roots.push(jx - w / 2, h / 2 - jy);
        if (iy < minY) minY = iy; if (iy > maxY) maxY = iy;
      }
    }
  }
  return { roots, size, half, step, top: h / 2 - minY, bottom: h / 2 - maxY };
}

function buildHair(w, h, mobile) {
  const { roots, size, half, step, top, bottom } = sampleWord(w, h, mobile);
  const n = roots.length / 2;
  const vPer = (SEGS + 1) * 2;
  const aRoot = new Float32Array(n * vPer * 2);
  const aScatter = new Float32Array(n * vPer * 2);
  const aRand = new Float32Array(n * vPer * 4);
  const aT = new Float32Array(n * vPer);
  const aSide = new Float32Array(n * vPer);
  const aLayer = new Float32Array(n * vPer);
  const index = new Uint32Array(n * SEGS * 6);
  const R = Math.hypot(w, h) * 0.55;
  let v = 0, ix = 0;
  // la capa de volumen (0) se dibuja primero, debajo de los mechones finos (1)
  const layers = Array.from({ length: n }, () => (Math.random() < 0.38 ? 0 : 1));
  const order = Array.from({ length: n }, (_, i) => i).sort((a, b) => layers[a] - layers[b]);
  for (const i of order) {
    const rx = roots[i * 2], ry = roots[i * 2 + 1];
    const a = Math.random() * Math.PI * 2;
    const rr = R * (0.25 + Math.pow(Math.random(), 0.6) * 0.95);
    const sx = Math.cos(a) * rr, sy = Math.sin(a) * rr * 0.62;
    const r0 = Math.random(), r1 = Math.random(), r2 = Math.random(), r3 = Math.random();
    const layer = layers[i];
    const base = v;
    for (let s = 0; s <= SEGS; s++) {
      for (const side of [-1, 1]) {
        aRoot[v * 2] = rx; aRoot[v * 2 + 1] = ry;
        aScatter[v * 2] = sx; aScatter[v * 2 + 1] = sy;
        aRand[v * 4] = r0; aRand[v * 4 + 1] = r1; aRand[v * 4 + 2] = r2; aRand[v * 4 + 3] = r3;
        aT[v] = s / SEGS; aSide[v] = side; aLayer[v] = layer;
        v++;
      }
    }
    for (let s = 0; s < SEGS; s++) {
      const a0 = base + s * 2, b0 = a0 + 1, a1 = a0 + 2, b1 = a0 + 3;
      index[ix++] = a0; index[ix++] = b0; index[ix++] = a1;
      index[ix++] = b0; index[ix++] = b1; index[ix++] = a1;
    }
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(n * vPer * 3), 3));
  g.setAttribute('aRoot', new THREE.BufferAttribute(aRoot, 2));
  g.setAttribute('aScatter', new THREE.BufferAttribute(aScatter, 2));
  g.setAttribute('aRand', new THREE.BufferAttribute(aRand, 4));
  g.setAttribute('aT', new THREE.BufferAttribute(aT, 1));
  g.setAttribute('aSide', new THREE.BufferAttribute(aSide, 1));
  g.setAttribute('aLayer', new THREE.BufferAttribute(aLayer, 1));
  g.setIndex(new THREE.BufferAttribute(index, 1));
  g.boundingSphere = new THREE.Sphere(new THREE.Vector3(), Math.max(w, h) * 2);
  return { geometry: g, fontSize: size, half, step, top, bottom };
}

function splitChars(el) {
  const p = el.matches('p') ? el : el.querySelector('p');
  const text = p.textContent.trim();
  p.textContent = '';
  const ln = document.createElement('span');
  ln.className = 'ln';
  for (const ch of text) {
    const s = document.createElement('span');
    s.className = 'ch';
    s.textContent = ch === ' ' ? ' ' : ch;
    ln.appendChild(s);
  }
  p.appendChild(ln);
  return ln.querySelectorAll('.ch');
}

function initHero(hero) {
  const canvas = hero.querySelector('.nx-gl');
  const kicker = hero.querySelector('.nx-kicker');
  const cue = hero.querySelector('.nx-cue');
  const words = [...hero.querySelectorAll('.nx-w')];
  const mobile = window.matchMedia('(max-width: 767px)').matches;

  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false, powerPreference: 'high-performance' });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, mobile ? 1.5 : 2));
  renderer.autoClear = false;

  // Fondo (fotos con transición líquida)
  const bgScene = new THREE.Scene();
  const bgCam = new THREE.Camera();
  const bgColor = new THREE.DataTexture(new Uint8Array([12, 11, 10, 255]), 1, 1);
  bgColor.needsUpdate = true;
  const bgU = {
    uA: { value: bgColor }, uB: { value: bgColor }, uAspA: { value: 1 }, uAspB: { value: 1 },
    uRes: { value: new THREE.Vector2(1, 1) }, uMix: { value: 0 }, uTime: { value: 0 }, uZoom: { value: 0 },
    uMouse: { value: new THREE.Vector2(0.5, 0.5) }, uHover: { value: 0 },
  };
  bgScene.add(new THREE.Mesh(new THREE.PlaneGeometry(2, 2),
    new THREE.ShaderMaterial({ uniforms: bgU, vertexShader: BG_VERT, fragmentShader: BG_FRAG, depthTest: false })));

  const base = (document.querySelector('link[rel=stylesheet][href*="style.css"]')?.href || '/static/css/style.css')
    .replace(/css\/style\.css.*$/, '');
  const slides = [
    { tex: bgColor, asp: 1 },
    { src: base + 'img/barbero-tijera.webp', tex: bgColor, asp: 0.75 },
    { src: base + 'img/barbero-maquina.webp', tex: bgColor, asp: 0.75 },
    { src: base + 'img/corte.jpg', tex: bgColor, asp: 0.667 },
  ];
  const loader = new THREE.TextureLoader();
  slides.slice(1).forEach((s) => loader.load(s.src, (t) => {
    t.minFilter = THREE.LinearFilter; t.generateMipmaps = false;
    s.tex = t; s.asp = t.image.width / t.image.height;
  }));

  // Escena de la palabra (px, centro = 0,0)
  const fgScene = new THREE.Scene();
  const fgCam = new THREE.OrthographicCamera(-1, 1, 1, -1, -10, 10);

  const hairU = {
    uTime: { value: 0 }, uDisp: { value: 1 }, uW: { value: 1 }, uLen: { value: 20 }, uWidth: { value: 0.6 },
    uMouse: { value: new THREE.Vector2(9999, 9999) }, uMouseOn: { value: 0 }, uRadius: { value: 90 },
  };
  const hairMat = new THREE.ShaderMaterial({
    uniforms: hairU, vertexShader: HAIR_VERT, fragmentShader: HAIR_FRAG,
    transparent: true, depthTest: false, depthWrite: false, side: THREE.DoubleSide,
  });
  let hair = null;

  // Herramientas flotantes (pool fijo)
  const POOL = 70;
  const tg = new THREE.BufferGeometry();
  const tPos = new Float32Array(POOL * 3), tIcon = new Float32Array(POOL), tAng = new Float32Array(POOL);
  const tAlpha = new Float32Array(POOL), tScale = new Float32Array(POOL), tTone = new Float32Array(POOL);
  tg.setAttribute('position', new THREE.BufferAttribute(tPos, 3).setUsage(THREE.DynamicDrawUsage));
  tg.setAttribute('aIcon', new THREE.BufferAttribute(tIcon, 1).setUsage(THREE.DynamicDrawUsage));
  tg.setAttribute('aAng', new THREE.BufferAttribute(tAng, 1).setUsage(THREE.DynamicDrawUsage));
  tg.setAttribute('aAlpha', new THREE.BufferAttribute(tAlpha, 1).setUsage(THREE.DynamicDrawUsage));
  tg.setAttribute('aScale', new THREE.BufferAttribute(tScale, 1).setUsage(THREE.DynamicDrawUsage));
  tg.setAttribute('aTone', new THREE.BufferAttribute(tTone, 1).setUsage(THREE.DynamicDrawUsage));
  tg.boundingSphere = new THREE.Sphere(new THREE.Vector3(), 1e5);
  const toolU = { uAtlas: { value: makeAtlas() }, uDpr: { value: renderer.getPixelRatio() }, uSize: { value: 34 } };
  const tools = new THREE.Points(tg, new THREE.ShaderMaterial({
    uniforms: toolU, vertexShader: TOOL_VERT, fragmentShader: TOOL_FRAG,
    transparent: true, depthTest: false, depthWrite: false,
  }));
  tools.frustumCulled = false;
  const live = Array.from({ length: POOL }, () => ({ on: false }));
  let next = 0;
  let wordBox = { top: 0, bottom: 0, left: 0, right: 0 };

  function spawn(x, y, vx, vy) {
    const p = live[next]; next = (next + 1) % POOL;
    p.on = true; p.x = x; p.y = y;
    p.vx = vx * 0.15 + (Math.random() - 0.5) * 90;
    p.vy = 70 + Math.random() * 110 + Math.max(0, vy) * 0.1;
    p.ang = Math.random() * Math.PI * 2; p.spin = (Math.random() - 0.5) * 4;
    p.age = 0; p.life = 1.5 + Math.random() * 1.1;
    p.icon = Math.floor(Math.random() * ICONS); p.tone = Math.random();
    p.scale = 0.8 + Math.random() * 0.5;
  }

  function rebuild() {
    const w = hero.clientWidth, h = hero.clientHeight;
    renderer.setSize(w, h, false);
    bgU.uRes.value.set(w, h);
    fgCam.left = -w / 2; fgCam.right = w / 2; fgCam.top = h / 2; fgCam.bottom = -h / 2;
    fgCam.updateProjectionMatrix();
    hairU.uW.value = w;
    if (hair) { fgScene.remove(hair); hair.geometry.dispose(); }
    const built = buildHair(w, h, mobile);
    hair = new THREE.Mesh(built.geometry, hairMat);
    hair.frustumCulled = false;
    fgScene.add(hair);
    fgScene.add(tools);
    // mechones de ~1/5 del grosor del trazo; grosor de cinta según la densidad
    hairU.uLen.value = built.fontSize * 0.13;
    hairU.uWidth.value = Math.max(0.45, built.step * 0.36);
    hairU.uRadius.value = built.fontSize * 0.42;
    toolU.uSize.value = Math.max(26, built.fontSize * 0.26);
    wordBox = { top: built.top + 20, bottom: built.bottom - 20, left: -w * 0.47, right: w * 0.47 };
    hero.style.setProperty('--nx-half', built.half.toFixed(0) + 'px');
  }

  // Cursor / dedo: peina el pelo y suelta herramientas al moverse
  const mouse = { x: 9999, y: 9999, on: 0, u: 0.5, v: 0.5, lx: null, ly: null, acc: 0 };
  hero.addEventListener('pointermove', (e) => {
    const r = hero.getBoundingClientRect();
    const x = e.clientX - r.left - r.width / 2;
    const y = r.height / 2 - (e.clientY - r.top);
    mouse.u = (e.clientX - r.left) / r.width;
    mouse.v = 1 - (e.clientY - r.top) / r.height;
    mouse.on = 1;
    if (mouse.lx !== null && Math.max(state.disp, state.intro) < 0.3 &&
        y < wordBox.top && y > wordBox.bottom && x > wordBox.left && x < wordBox.right) {
      const dx = x - mouse.lx, dy = y - mouse.ly;
      mouse.acc += Math.hypot(dx, dy);
      const gap = mobile ? 34 : 46;
      while (mouse.acc > gap) { mouse.acc -= gap; spawn(x, y, dx * 30, dy * 30); }
    }
    mouse.x = x; mouse.y = y; mouse.lx = x; mouse.ly = y;
  });
  hero.addEventListener('pointerleave', () => { mouse.on = 0; mouse.lx = null; });
  const release = (e) => { if (e.pointerType !== 'mouse') { mouse.on = 0; mouse.lx = null; } };
  hero.addEventListener('pointerup', release);
  hero.addEventListener('pointercancel', release);   // el dedo empezó a hacer scroll

  const state = { slide: 0, zoom: 0, disp: 0, intro: 1 };
  let visible = true;
  const clock = new THREE.Clock();
  let last = 0;

  function frame() {
    if (visible) {
      const t = clock.getElapsedTime();
      const dt = Math.min(0.05, t - last); last = t;
      const i = Math.min(Math.floor(state.slide), slides.length - 1);
      const j = Math.min(i + 1, slides.length - 1);
      bgU.uA.value = slides[i].tex; bgU.uAspA.value = slides[i].asp;
      bgU.uB.value = slides[j].tex; bgU.uAspB.value = slides[j].asp;
      bgU.uMix.value = Math.min(Math.max(state.slide - i, 0), 1);
      bgU.uZoom.value = state.zoom;
      bgU.uTime.value = t;
      bgU.uMouse.value.x += (mouse.u - bgU.uMouse.value.x) * 0.08;
      bgU.uMouse.value.y += (mouse.v - bgU.uMouse.value.y) * 0.08;
      bgU.uHover.value += ((state.slide > 0.5 ? mouse.on : 0) - bgU.uHover.value) * 0.05;

      const disp = Math.max(state.disp, state.intro);
      hairU.uDisp.value = disp;
      hairU.uTime.value = t;
      hairU.uMouse.value.x += (mouse.x - hairU.uMouse.value.x) * 0.18;
      hairU.uMouse.value.y += (mouse.y - hairU.uMouse.value.y) * 0.18;
      hairU.uMouseOn.value += (mouse.on - hairU.uMouseOn.value) * 0.08;

      // herramientas: suben flotando, giran y se desvanecen
      for (let k = 0; k < POOL; k++) {
        const p = live[k];
        if (!p.on) { tAlpha[k] = 0; continue; }
        p.age += dt;
        if (p.age > p.life) { p.on = false; tAlpha[k] = 0; continue; }
        p.vy -= 25 * dt; p.vx *= 0.985;
        p.x += p.vx * dt; p.y += p.vy * dt + Math.sin(p.age * 3 + k) * 0.25;
        p.ang += p.spin * dt;
        const life = p.age / p.life;
        tPos[k * 3] = p.x; tPos[k * 3 + 1] = p.y;
        tIcon[k] = p.icon; tAng[k] = p.ang; tTone[k] = p.tone;
        tScale[k] = p.scale * Math.min(1, p.age * 6) * (1 - life * 0.25);
        tAlpha[k] = Math.min(1, p.age * 8) * (1 - life * life) * (1 - disp);
      }
      for (const name of ['position', 'aIcon', 'aAng', 'aAlpha', 'aScale', 'aTone']) tg.attributes[name].needsUpdate = true;

      renderer.clear();
      renderer.render(bgScene, bgCam);
      if (hair && disp < 0.999) renderer.render(fgScene, fgCam);
    }
    requestAnimationFrame(frame);
  }

  const start = () => {
    rebuild();
    requestAnimationFrame(frame);
    gsap.to(state, { intro: 0, duration: 2.6, ease: 'power3.out', delay: 0.15 });
  };
  (document.fonts && document.fonts.load ? document.fonts.load(FONT) : Promise.resolve())
    .catch(() => {}).then(start);

  let rt;
  window.addEventListener('resize', () => {
    clearTimeout(rt);
    rt = setTimeout(() => { rebuild(); ScrollTrigger.refresh(); }, 200);
  });

  // ── Línea de tiempo del scroll ─────────────────────────
  const chars = words.map(splitChars);
  gsap.set(words, { autoAlpha: 1 });
  chars.forEach((c) => gsap.set(c, { yPercent: 110 }));
  const cta = hero.querySelector('.nx-cta');
  gsap.set(cta, { autoAlpha: 0, y: 20 });

  const tl = gsap.timeline({
    defaults: { ease: 'none' },
    scrollTrigger: {
      trigger: hero, start: 'top top', end: mobile ? '+=380%' : '+=440%',
      pin: true, scrub: 0.8, anticipatePin: 1, invalidateOnRefresh: true, refreshPriority: 10,
      onLeave: () => { visible = false; },
      onEnterBack: () => { visible = true; },
    },
  });

  tl.to([kicker, cue], { autoAlpha: 0, duration: 0.04 }, 0)
    .to(state, { disp: 1, duration: 0.24, ease: 'power1.in' }, 0)
    .to(state, { slide: 1, duration: 0.16, ease: 'power1.inOut' }, 0.12)
    .fromTo(state, { zoom: 0.14 }, { zoom: 0, duration: 0.3, ease: 'power2.out' }, 0.1)

    .to(chars[0], { yPercent: 0, stagger: 0.006, duration: 0.06, ease: 'power3.out' }, 0.3)
    .to(chars[0], { yPercent: -110, stagger: 0.004, duration: 0.05, ease: 'power2.in' }, 0.48)

    .to(state, { slide: 2, duration: 0.14, ease: 'power1.inOut' }, 0.5)
    .to(chars[1], { yPercent: 0, stagger: 0.006, duration: 0.06, ease: 'power3.out' }, 0.58)
    .to(chars[1], { yPercent: -110, stagger: 0.004, duration: 0.05, ease: 'power2.in' }, 0.72)

    .to(state, { slide: 3, duration: 0.14, ease: 'power1.inOut' }, 0.74)
    .to(chars[2], { yPercent: 0, stagger: 0.006, duration: 0.06, ease: 'power3.out' }, 0.84)
    .to(cta, { autoAlpha: 1, y: 0, duration: 0.05, ease: 'power2.out' }, 0.88)
    .to(state, { zoom: 0.06, duration: 0.24 }, 0.76);

  ScrollTrigger.sort();
  ScrollTrigger.refresh();
}

// ── Arranque ───────────────────────────────────────────────
const hero = document.querySelector('.nx-hero');
if (hero) {
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reduced || !webglOK() || typeof gsap === 'undefined' || typeof ScrollTrigger === 'undefined') {
    hero.classList.add('nx-static');
  } else {
    initHero(hero);
  }
}
