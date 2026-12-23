/* NomadCuts · la ruta: un corto 3D que avanza con el scroll. Se confirma la cita en un teléfono, la cámara entra por la
   pantalla, el barbero cruza la ciudad mientras anochece, llega a la casa y corta: en la sala, en el portal y en el patio.
   Todo es geometría propia, sin modelos descargados. Sin WebGL o con «reducir movimiento» quedan la foto y los textos. */
import * as THREE from 'three';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

const sec = document.querySelector('[data-ruta]');
const reducido = matchMedia('(prefers-reduced-motion: reduce)').matches;
const { lerp, clamp } = THREE.MathUtils;
const tramo = (p, a, b) => { const t = clamp((p - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };
const hayWebgl = () => { try { return !!document.createElement('canvas').getContext('webgl2'); } catch (e) { return false; } };

// La altura se fija antes de construir la escena: así los enlaces a la reserva caen en su sitio.
if (sec && !reducido && hayWebgl()) {
  sec.classList.add('is-on');
  const arrancar = () => { try { iniciar(sec); } catch (e) { sec.classList.remove('is-on'); console.warn('Ruta 3D no disponible:', e); } };
  const io = new IntersectionObserver(([e]) => { if (e.isIntersecting) { io.disconnect(); arrancar(); } }, { rootMargin: '120% 0px' });
  io.observe(sec);
}

/* ═══════════ Taller: materiales, piezas suaves y utilidades ═══════════ */
const mate = (color, extra) => new THREE.MeshStandardMaterial({ color, roughness: 0.82, metalness: 0, ...extra });
const lienzo = (w, h, dibujo) => { const c = document.createElement('canvas'); c.width = w; c.height = h; dibujo(c.getContext('2d'), w, h); const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4; return t; };
const malla = (geo, mat, x = 0, y = 0, z = 0, padre) => { const m = new THREE.Mesh(geo, mat); m.position.set(x, y, z); m.castShadow = m.receiveShadow = true; if (padre) { padre.add(m); } return m; };
const redondo = (w, h, r, F = THREE.Shape) => { const s = new F(), x = w / 2, y = h / 2; r = Math.min(r, x, y); s.moveTo(-x + r, -y); s.lineTo(x - r, -y); s.absarc(x - r, -y + r, r, -Math.PI / 2, 0); s.lineTo(x, y - r); s.absarc(x - r, y - r, r, 0, Math.PI / 2); s.lineTo(-x + r, y); s.absarc(-x + r, y - r, r, Math.PI / 2, Math.PI); s.lineTo(-x, -y + r); s.absarc(-x + r, -y + r, r, Math.PI, Math.PI * 1.5); return s; };
const hechas = new Map();
function suave(w, h, d, r = Math.min(w, h, d) * 0.24) {                 // caja de cantos redondos
  const k = [w, h, d, r].join(); if (hechas.has(k)) { return hechas.get(k); }
  const b = Math.min(r, Math.min(w, h, d) * 0.49), n = b > 0.045 ? 5 : 3, g = new THREE.BoxGeometry(w, h, d, n, n, n), p = g.attributes.position, q = g.attributes.normal, v = new THREE.Vector3(), u = new THREE.Vector3();
  const pon = (x, l) => { const i = Math.round((x / l + 0.5) * n), m = l / 2; return n === 3 ? [-m, -m + b, m - b, m][i] : [-m, -m + b * 0.42, -m + b, m - b, m - b * 0.42, m][i]; };
  for (let i = 0; i < p.count; i++) { v.set(pon(p.getX(i), w), pon(p.getY(i), h), pon(p.getZ(i), d)); u.set(clamp(v.x, b - w / 2, w / 2 - b), clamp(v.y, b - h / 2, h / 2 - b), clamp(v.z, b - d / 2, d / 2 - b)); v.sub(u).normalize(); q.setXYZ(i, v.x, v.y, v.z); u.addScaledVector(v, b); p.setXYZ(i, u.x, u.y, u.z); }
  hechas.set(k, g); return g;
}
const cil = (a, b, h, n = 24) => new THREE.CylinderGeometry(a, b, h, n), bola = (r, n = 24) => new THREE.SphereGeometry(r, n, Math.round(n * 0.66)), caps = (r, l) => new THREE.CapsuleGeometry(r, l, 6, 16);
const torno = (pts, n = 32) => new THREE.LatheGeometry(pts.map(([x, y]) => new THREE.Vector2(x, y)), n);
const huevo = (mat, a, b, c, x, y, z, padre) => { const m = malla(bola(1, Math.max(a, b, c) > 0.12 ? 28 : 12), mat, x, y, z, padre); m.scale.set(a, b, c); return m; };
const mata = (() => { const g = new THREE.SphereGeometry(1, 18, 12), p = g.attributes.position, v = new THREE.Vector3(); for (let i = 0; i < p.count; i++) { v.fromBufferAttribute(p, i); const n = 1 + 0.09 * Math.sin(v.x * 5.1 + 1) * Math.sin(v.y * 4.7) + 0.07 * Math.sin(v.z * 7.3 + v.x * 3); p.setXYZ(i, v.x * n, v.y * n, v.z * n); } g.computeVertexNormals(); return g; })();

// Junta en una sola pieza todo lo que no se mueve: mismo dibujo, muchas menos órdenes a la tarjeta
function unir(piezas) {
  const pos = [], nor = [], uv = [];
  for (const [g0, m] of piezas) { const g = (g0.index ? g0.toNonIndexed() : g0.clone()).applyMatrix4(m); pos.push(g.attributes.position.array); nor.push(g.attributes.normal.array); uv.push(g.attributes.uv ? g.attributes.uv.array : new Float32Array(g.attributes.position.count * 2)); g.dispose(); }
  const junta = (l, n) => { const o = new Float32Array(l.reduce((a, b) => a + b.length, 0)); let i = 0; for (const a of l) { o.set(a, i); i += a.length; } return new THREE.BufferAttribute(o, n); };
  const g = new THREE.BufferGeometry(); g.setAttribute('position', junta(pos, 3)); g.setAttribute('normal', junta(nor, 3)); g.setAttribute('uv', junta(uv, 2)); return g;
}
function fundir(grupo) {
  grupo.updateMatrixWorld(true); const inv = grupo.matrixWorld.clone().invert(), por = new Map(), fuera = [];
  grupo.traverse((o) => { if (o.isMesh && !o.isInstancedMesh && o !== grupo) { const k = o.material.uuid + o.castShadow; if (!por.has(k)) { por.set(k, { mat: o.material, s: o.castShadow, l: [] }); } por.get(k).l.push([o.geometry, new THREE.Matrix4().multiplyMatrices(inv, o.matrixWorld)]); fuera.push(o); } });
  fuera.forEach((o) => o.removeFromParent()); for (const { mat, s, l } of por.values()) { const m = malla(unir(l), mat, 0, 0, 0, grupo); m.castShadow = s; } return grupo;
}

function iniciar(sec) {
  const caja = sec.querySelector('.rt-lienzo'), fijo = sec.querySelector('.rt-fijo'), textos = [...sec.querySelectorAll('.rt-texto')], boton = sec.querySelector('.rt-btn');
  const movil = matchMedia('(max-width: 760px)').matches;
  const renderer = new THREE.WebGLRenderer({ antialias: false, powerPreference: 'high-performance' });
  let nitidez = Math.min(devicePixelRatio || 1, movil ? 1.7 : 1.5); renderer.setPixelRatio(nitidez);
  renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap; renderer.autoClear = false; caja.appendChild(renderer.domElement);
  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(34, 1, 1, 260);
  const pm = new THREE.PMREMGenerator(renderer), entorno = pm.fromScene(new RoomEnvironment(), 0.04).texture; pm.dispose(); scene.environment = entorno;
  scene.fog = new THREE.Fog('#ffffff', 34, 100);
  let semilla = 11; const azar = () => { semilla = (semilla * 16807) % 2147483647; return semilla / 2147483647; };      // la ciudad es siempre la misma

  const M = {
    negro: mate('#171615', { roughness: 0.42 }), tela: mate('#24221F'), goma: mate('#121110', { roughness: 0.7 }), blanco: mate('#FBF8F2'), crema: mate('#F1E6D2', { roughness: 0.35 }),
    oro: new THREE.MeshPhysicalMaterial({ color: '#DDAF52', roughness: 0.3, metalness: 0.72, clearcoat: 0.8, clearcoatRoughness: 0.18 }), cromo: mate('#E9E6E0', { roughness: 0.14, metalness: 1 }),
    piel: mate('#B27A53', { roughness: 0.62 }), piel2: mate('#8E5E40', { roughness: 0.62 }), pelo: mate('#15100D', { roughness: 0.95 }), cuero: mate('#6A4329', { roughness: 0.48 }),
    madera: mate('#8F6A49'), hoja: mate('#6F8F62'), hoja2: mate('#87A072'), maceta: mate('#E8E0D2'), pared: mate('#F5EDDF'), luz: new THREE.MeshBasicMaterial({ color: new THREE.Color('#FFD48A').multiplyScalar(2.6) }),
  };
  M.hoja.side = THREE.DoubleSide;

  /* ═══════════ Cielo, luces ═══════════ */
  const COL = (h) => new THREE.Color(h), aire = { hor: { value: COL('#EDF1F1') }, alto: { value: COL('#9CC4DE') }, sol: { value: new THREE.Vector3(0.36, 0.13, 0.92).normalize() }, fs: { value: 0 }, est: { value: 0 } };
  const boveda = new THREE.Mesh(new THREE.SphereGeometry(200, 48, 32), new THREE.ShaderMaterial({ side: THREE.BackSide, depthWrite: false, fog: false, uniforms: aire,
    vertexShader: 'varying vec3 d; void main(){ d = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }',
    fragmentShader: `uniform vec3 hor, alto, sol; uniform float fs, est; varying vec3 d;
      float h3(vec3 p){ return fract(sin(dot(p, vec3(12.9, 78.2, 37.7))) * 43758.5); }
      void main(){ vec3 n = normalize(d); vec3 c = mix(hor, alto, pow(max(n.y, 0.), .6)); float s = max(dot(n, sol), 0.);
        c += vec3(1., .55, .22) * fs * (pow(s, 6.) * .28 + pow(s, 40.) * .5) + vec3(1., .82, .55) * fs * smoothstep(.9975, .9985, s) * 5.;
        vec3 q = n * 90., g = floor(q); float r = h3(g); c += vec3(1., .95, .85) * est * step(.988, r) * smoothstep(.32, .0, length(fract(q) - .5)) * (.4 + 1.6 * fract(r * 731.)) * smoothstep(.02, .3, n.y);
        float az = atan(n.x, n.z), m = .05 + .022 * sin(az * 5. + 1.) + .012 * sin(az * 11. + 2.) + .006 * sin(az * 29.); c = mix(c, mix(hor, alto * .55, .3), smoothstep(m + .003, m - .003, n.y) * .85); gl_FragColor = vec4(mix(c, hor, smoothstep(.03, -.01, n.y)), 1.); }` }));
  boveda.renderOrder = -10; boveda.frustumCulled = false; scene.add(boveda);
  const hemi = new THREE.HemisphereLight(0xffffff, 0xd9cfc0, 1), sol = new THREE.DirectionalLight(0xffffff, 2.2), lado0 = movil ? 1024 : 2048;
  sol.castShadow = true; sol.shadow.mapSize.set(lado0, lado0); Object.assign(sol.shadow.camera, { left: -22, right: 22, top: 22, bottom: -22, near: 1, far: 70 }); sol.shadow.normalBias = 0.05; sol.shadow.radius = 5; scene.add(hemi, sol, sol.target);
  const haciaSol = new THREE.Vector3(12, 24, 13), puntoSol = 44 / lado0, arriba = new THREE.Vector3(0, 1, 0);
  const giroSol = new THREE.Quaternion().setFromRotationMatrix(new THREE.Matrix4().lookAt(haciaSol, new THREE.Vector3(), arriba)), giroSolInv = giroSol.clone().invert();
  const cenital = new THREE.SpotLight('#FFE2B8', 0, 9, 0.62, 0.9, 1.1); cenital.castShadow = true; cenital.shadow.mapSize.set(1024, 1024); cenital.shadow.bias = -0.0006; cenital.shadow.normalBias = 0.03; cenital.shadow.camera.near = 0.6; cenital.shadow.radius = 6; scene.add(cenital, cenital.target);

  /* ═══════════ Suelo y vía ═══════════ */
  const suelo = malla(new THREE.PlaneGeometry(420, 420), mate('#DDD5C6'), 0, -0.03, -48, scene); suelo.rotation.x = -Math.PI / 2; suelo.castShadow = false;
  const V = (x, z) => new THREE.Vector3(x, 0, z);
  const ruta = new THREE.CatmullRomCurve3([V(0, 12), V(0, 0), V(3, -14), V(-5, -28), V(-4, -43), V(7, -56), V(8, -71), V(0, -84), V(-1, -96), V(-1, -112), V(6, -130)], false, 'centripetal');
  const S0 = 0.085, S1 = 0.78;                                   // tramo que recorre la moto
  const banda = (a, b, y, mat) => { const N = 260, pos = [], idx = []; for (let i = 0; i <= N; i++) { const c = ruta.getPointAt(i / N), l = ruta.getTangentAt(i / N).cross(arriba).normalize(); pos.push(c.x + l.x * a, y, c.z + l.z * a, c.x + l.x * b, y, c.z + l.z * b); if (i < N) { const k = i * 2; idx.push(k, k + 1, k + 2, k + 1, k + 3, k + 2); } } const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(idx); g.computeVertexNormals(); mat.side = THREE.DoubleSide; const m = malla(g, mat, 0, 0, 0, scene); m.castShadow = false; return m; };
  banda(-2.75, 2.75, 0.0, mate('#C9C0B0')); banda(-2.05, 2.05, 0.03, mate('#3D3B39', { roughness: 0.72 })); const mRaya = mate('#F1EFEA'); banda(-1.88, -1.82, 0.055, mRaya); banda(1.82, 1.88, 0.055, mRaya);
  const fila = (geo, mat, lista, sombra = true, tonos) => {              // muchas copias en un solo dibujo
    const im = new THREE.InstancedMesh(geo, mat, lista.length), o = new THREE.Object3D();
    lista.forEach((q, i) => { o.position.set(q.x, q.y, q.z); o.rotation.set(0, q.r || 0, 0); o.scale.set(q.a || 1, q.h || 1, q.f || 1); o.updateMatrix(); im.setMatrixAt(i, o.matrix); if (tonos) { im.setColorAt(i, COL(q.c || tonos[Math.floor(azar() * tonos.length)])); } });
    im.castShadow = sombra; im.receiveShadow = true; im.frustumCulled = false; scene.add(im); return im;
  };
  const rayas = []; for (let i = 2; i < 86; i++) { const c = ruta.getPointAt(i / 88), t = ruta.getTangentAt(i / 88); rayas.push({ x: c.x, y: 0.055, z: c.z, r: Math.atan2(t.x, t.z) }); } fila(new THREE.BoxGeometry(0.09, 0.012, 0.75), mRaya, rayas, false);

  /* ═══════════ Ciudad: torres redondeadas al salir, casas y palmeras al acercarse ═══════════ */
  const CASA = V(-9.2, -96), muestras = ruta.getSpacedPoints(160), lejos = (x, z) => Math.min(...muestras.map((m) => Math.hypot(m.x - x, m.z - z)));
  // Por la derecha de la vía, a mitad de camino, gira la cámara: ahí no se construye
  const estorba = (x, z, r = 12) => { if (z > -24 || z < -78) { return false; } let k = 0, d = 1e9; muestras.forEach((m, i) => { const q = Math.hypot(m.x - x, m.z - z); if (q < d) { d = q; k = i; } }); return d < r && x > muestras[k].x; };
  const libre = (x, z) => !(x > -19 && x < 12 && z > -107 && z < -72);
  const torres = [], tubos = [], losas = [], losasR = [], casas = [], techos = [], vid = [], enc = [], palmas = [], matas = [];
  const ventana = (q) => (azar() < 0.5 ? enc : vid).push(q);
  for (let gz = 14; gz > -128; gz -= 5.2) {
    for (let gx = -36; gx <= 36; gx += 5.2) {
      const x = gx + (azar() - 0.5) * 1.6, z = gz + (azar() - 0.5) * 1.6, d = lejos(x, z), barrio = tramo(-z, 30, 62), q = azar();
      if (d < 4.6 || !libre(x, z) || estorba(x, z) || q < 0.08) { continue; }
      if (d < 6.6 && q < 0.4) { if (azar() < 0.7) { palmas.push({ x, y: 0, z, r: azar() * 6.3, a: 1, h: 0.9 + azar() * 0.5 }); } else { matas.push({ x, y: 0.55, z, a: 0.8, h: 0.7, f: 0.8 }); } continue; }
      if (azar() > barrio) {
        const h = 3.4 + azar() * azar() * 13 * (1 - barrio * 0.6) + (d > 12 ? 3 : 0);
        if (azar() < 0.34) {                                              // torre circular
          const r = 1.25 + azar() * 0.45; tubos.push({ x, y: 0, z, a: r, h, f: r });
          for (let y = 0.95; y < h - 0.4; y += 0.95) { losasR.push({ x, y, z, a: r * 1.07, f: r * 1.07 }); for (let k = 0; k < 9; k++) { if (azar() < 0.62) { const a = k / 9 * 6.283; ventana({ x: x + Math.sin(a) * (r + 0.005), y: y + 0.47, z: z + Math.cos(a) * (r + 0.005), r: a, a: r * 0.5, h: 0.5 }); } } }
        } else {
          const a = 2.5 + azar() * 1.1, f = 2.5 + azar() * 1.1; torres.push({ x, y: 0, z, a, h, f });
          for (let y = 0.95; y < h - 0.4; y += 0.95) {
            losas.push({ x, y, z, a: a * 1.05, f: f * 1.05 });
            for (const l of [-0.25, 0.02, 0.27]) { if (azar() < 0.7) { ventana({ x: x + l * a, y: y + 0.47, z: z + f / 2 + 0.012, a: a * 0.2, h: 0.5 }); } if (azar() < 0.7) { const s = Math.sign(-x || 1); ventana({ x: x + s * (a / 2 + 0.012), y: y + 0.47, z: z + l * f, r: Math.PI / 2, a: f * 0.2, h: 0.5 }); } }
          }
        }
      } else {
        const r = azar() < 0.5 ? 0 : Math.PI / 2; casas.push({ x, y: 0.95, z }); techos.push({ x, y: 1.88, z, r }); if (azar() < 0.7) { matas.push({ x: x + 2.1, y: 0.35, z: z + 1.3, a: 0.55, h: 0.5, f: 0.55 }); }
        for (const l of [-0.75, 0.75]) { enc.push({ x: x + l, y: 1.02, z: z + 1.512, a: 0.62, h: 0.66 }); } enc.push({ x: x + Math.sign(-x || 1) * 1.612, y: 1.02, z, r: Math.PI / 2, a: 0.8, h: 0.66 });
      }
    }
  }
  const TONOS = ['#F6F2EA', '#EFE7DA', '#F3E3D3', '#E6E9E6', '#F1DCCB', '#E3E7EA'], mMuro = mate('#ffffff'), planta = (s) => { const g = new THREE.ExtrudeGeometry(s, { depth: 1, bevelEnabled: false, curveSegments: 6 }); g.rotateX(-Math.PI / 2); return g; };
  const gLosa = new THREE.ExtrudeGeometry(redondo(1, 1, 0.2), { depth: 0.09, bevelEnabled: false, curveSegments: 4 }); gLosa.rotateX(-Math.PI / 2); const mLosa = mate('#FFFFFF');
  const perfilT = new THREE.Shape(); perfilT.moveTo(-1.78, 0); perfilT.quadraticCurveTo(-1.86, 0.1, -1.74, 0.16); perfilT.lineTo(-0.12, 1.12); perfilT.quadraticCurveTo(0, 1.2, 0.12, 1.12); perfilT.lineTo(1.74, 0.16); perfilT.quadraticCurveTo(1.86, 0.1, 1.78, 0); perfilT.closePath();
  const gTecho = new THREE.ExtrudeGeometry(perfilT, { depth: 3.44, bevelEnabled: true, bevelSize: 0.05, bevelThickness: 0.08, bevelSegments: 2 }); gTecho.translate(0, 0, -1.72);
  const crecen = [fila(planta(redondo(1, 1, 0.18)), mMuro, torres, true, TONOS), fila(torno([[0, 1], [0.86, 1], [0.97, 0.99], [1, 0.97], [1, 0]].reverse(), 36), mMuro, tubos, true, TONOS), fila(gLosa, mLosa, losas, false), fila(cil(1, 1, 0.09, 36), mLosa, losasR, false),
    fila(suave(3.2, 1.9, 3, 0.16), mMuro, casas, true, TONOS), fila(gTecho, mMuro, techos, true, ['#C98A6B', '#B9785C', '#D3A184', '#A9705A']), fila(mata, mMuro, matas, true, ['#8BA67A', '#9DB189', '#7C9A70'])];
  const mVidrio = mate('#8FA6B2', { roughness: 0.12, metalness: 0.55 }), mVentana = new THREE.MeshBasicMaterial({ color: '#A9BAC2' }), gVent = new THREE.PlaneGeometry(1, 1); crecen.push(fila(gVent, mVidrio, vid, false), fila(gVent, mVentana, enc, false));
  // Palmeras
  for (let i = 6; i < 84; i += 3) { const u = i / 88, c = ruta.getPointAt(u), l = ruta.getTangentAt(u).cross(arriba).normalize(), s = i % 2 ? 1 : -1, x = c.x + l.x * 3.5 * s, z = c.z + l.z * 3.5 * s; if (!estorba(x, z, 6) && !(z < -84 && z > -106 && x < -1)) { palmas.push({ x, y: 0, z, r: azar() * 6.3, h: 0.85 + azar() * 0.45 }); } }
  const gTronco = new THREE.TubeGeometry(new THREE.CatmullRomCurve3([[0, 0], [0.05, 0.9], [0.16, 1.9], [0.36, 2.9]].map(([x, y]) => new THREE.Vector3(x, y, 0))), 10, 0.075, 8);
  const hojaP = (() => { const n = 8, pos = [], idx = []; for (let i = 0; i <= n; i++) { const t = i / n, r = t * 1.35, y = 0.34 * Math.sin(t * 2.2) - t * t * 0.75, w = 0.19 * Math.sin(Math.min(1, t * 1.15 + 0.12) * Math.PI) + 0.012; pos.push(r, y - w * 0.45, -w, r, y, 0, r, y - w * 0.45, w); if (i < n) { const k = i * 3; idx.push(k, k + 1, k + 3, k + 1, k + 4, k + 3, k + 1, k + 2, k + 4, k + 2, k + 5, k + 4); } } const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(idx); g.computeVertexNormals(); return g; })();
  const gCopa = unir(Array.from({ length: 11 }, (_, i) => [hojaP, new THREE.Matrix4().makeTranslation(0.36, 2.9, 0).multiply(new THREE.Matrix4().makeRotationY(i * 2.4)).multiply(new THREE.Matrix4().makeRotationZ(i % 3 === 0 ? 0.45 : i % 3 === 1 ? 0.05 : -0.25))]));
  crecen.push(fila(gTronco, mate('#A98C6C'), palmas), fila(gCopa, M.hoja, palmas));
  // La torre en espiral del centro de Panamá
  const espiral = new THREE.Group(); { const g = new THREE.ExtrudeGeometry(redondo(3.1, 3.1, 0.7), { depth: 17, steps: 90, bevelEnabled: false, curveSegments: 8 }), p = g.attributes.position; for (let i = 0; i < p.count; i++) { const h = p.getZ(i), a = h * 0.24, k = 1 - h * 0.022, x = p.getX(i) * k, y = p.getY(i) * k; p.setXY(i, x * Math.cos(a) - y * Math.sin(a), x * Math.sin(a) + y * Math.cos(a)); } g.computeVertexNormals(); g.rotateX(-Math.PI / 2); malla(g, mate('#9FC0BD', { roughness: 0.2, metalness: 0.5 }), -11, 0, -19, espiral);
    for (let i = 1; i < 26; i++) { const m = malla(gLosa, mLosa, -11, i * 0.65, -19, espiral), k = 3.22 * (1 - i * 0.65 * 0.022); m.scale.set(k, 0.7, k); m.rotation.y = i * 0.65 * 0.24; } fundir(espiral); } scene.add(espiral); crecen.push(espiral);
  // Faroles
  const postes = [], focos = []; for (let i = 13; i < 60; i += 4) { const u = i / 64, c = ruta.getPointAt(u), l = ruta.getTangentAt(u).cross(arriba).normalize(), s = i % 8 === 1 ? 1 : -1, x = c.x + l.x * 2.5 * s, z = c.z + l.z * 2.5 * s; if (!estorba(x, z)) { postes.push({ x, y: 1.6, z }); focos.push({ x, y: 3.25, z }); } }
  crecen.push(fila(cil(0.035, 0.06, 3.2, 10), M.negro, postes)); const mFoco = new THREE.MeshBasicMaterial({ color: '#E9E5DC' }); crecen.push(fila(bola(0.15), mFoco, focos, false));
  // Nubes bajas: la cámara las cruza al entrar
  const nubes = [], mNube = mate('#FFFFFF', { transparent: true, opacity: 0.94, roughness: 1 }); for (const [x, y, z, t] of [[-13, 9, -6, 1.5], [13, 8.5, -12, 1.7], [-17, 11, -30, 2.2], [18, 10, -34, 2], [-9, 13, 4, 1.1], [11, 13.5, 3, 1.2]]) { for (let i = 0; i < 6; i++) { nubes.push({ x: x + (i - 2.5) * t * 0.75, y: y + Math.sin(i * 2.1) * t * 0.22, z: z + Math.cos(i * 1.7) * t * 0.5, a: t * (0.95 - Math.abs(i - 2.5) * 0.18), h: t * (0.7 - Math.abs(i - 2.5) * 0.14), f: t * (0.85 - Math.abs(i - 2.5) * 0.15) }); } } const cumulos = fila(mata, mNube, nubes, false); cumulos.receiveShadow = false;

  /* ═══════════ Personas ═══════════ */
  const L1 = 0.24, L2 = 0.29, mOjo = mate('#0E0C0B', { roughness: 0.15 }), mBrillo = new THREE.MeshBasicMaterial({ color: '#ffffff' });
  function persona({ ropa, piel, filo }) {
    const g = new THREE.Group(), r = {}; r.torso = new THREE.Group(); r.torso.position.y = 0.86; g.add(r.torso); const T = new THREE.Group(); r.torso.add(T);
    malla(torno([[0, -0.07], [0.12, -0.06], [0.172, 0], [0.172, 0.1], [0.186, 0.26], [0.212, 0.4], [0.2, 0.49], [0.13, 0.56], [0.075, 0.585], [0.07, 0.62]]), ropa, 0, 0, 0, T).scale.set(1.14, 1, 0.8);
    const cu = malla(new THREE.TorusGeometry(0.077, 0.016, 8, 24), filo, 0, 0.595, 0.004, T); cu.rotation.x = Math.PI / 2; malla(cil(0.066, 0.074, 0.16), piel, 0, 0.66, 0, T); fundir(T); r.tronco = T;
    r.cabeza = new THREE.Group(); r.cabeza.position.y = 0.8; r.torso.add(r.cabeza); const c = new THREE.Group(); r.cabeza.add(c);
    huevo(piel, 0.178, 0.2, 0.188, 0, 0.12, 0, c); huevo(piel, 0.142, 0.135, 0.145, 0, 0.0, 0.03, c); for (const s of [-1, 1]) { huevo(piel, 0.022, 0.044, 0.034, s * 0.178, 0.085, -0.005, c); huevo(piel, 0.05, 0.035, 0.03, s * 0.08, 0.055, 0.145, c); }
    huevo(piel, 0.026, 0.034, 0.034, 0, 0.078, 0.19, c); fundir(c);
    r.ojos = new THREE.Group(); r.ojos.position.y = 0.118; r.cabeza.add(r.ojos); for (const s of [-1, 1]) { huevo(mOjo, 0.02, 0.027, 0.012, s * 0.066, 0, 0.176, r.ojos); huevo(mBrillo, 0.006, 0.007, 0.005, s * 0.066 + 0.007, 0.01, 0.187, r.ojos); } fundir(r.ojos);
    r.cejas = new THREE.Group(); r.cabeza.add(r.cejas); for (const s of [-1, 1]) { const m = malla(caps(0.0085, 0.05), M.pelo, s * 0.068, 0.168, 0.177, r.cejas); m.rotation.set(0, s * 0.3, Math.PI / 2 - s * 0.1); } fundir(r.cejas);
    r.boca = malla(new THREE.TorusGeometry(0.043, 0.0075, 8, 18, Math.PI), mate('#5A2B22'), 0, 0.012, 0.176, r.cabeza); r.boca.rotation.z = Math.PI; r.boca.rotation.x = 0.15; r.boca.scale.y = 0.5;
    const miembro = (x, y, padre, m1, m2, l1, l2, a, fin) => { const h = new THREE.Group(), k = new THREE.Group(); h.position.set(x, y, 0); padre.add(h); malla(caps(a, l1), m1, 0, -l1 / 2, 0, h); k.position.y = -l1 - a * 0.6; h.add(k); malla(caps(a * 0.84, l2), m2, 0, -l2 / 2, 0, k); fin(k, l2); return [h, k]; };
    const mano = (k, l) => { huevo(piel, 0.05, 0.062, 0.036, 0, -l - 0.055, 0, k); huevo(piel, 0.017, 0.036, 0.017, 0.03, -l - 0.03, 0.036, k); fundir(k); };
    const pie = (k) => { malla(suave(0.15, 0.055, 0.31, 0.027), M.blanco, 0, -0.425, 0.055, k); huevo(M.negro, 0.07, 0.066, 0.145, 0, -0.375, 0.05, k); fundir(k); };
    [r.bi, r.ci] = miembro(-0.255, 0.475, r.torso, ropa, piel, 0.2, 0.2, 0.062, mano); [r.bd, r.cd] = miembro(0.255, 0.475, r.torso, ropa, piel, 0.2, 0.2, 0.062, mano);
    [r.pi, r.ri] = miembro(-0.1, 0.86, g, M.tela, M.tela, 0.3, 0.3, 0.086, pie); [r.pd, r.rd] = miembro(0.1, 0.86, g, M.tela, M.tela, 0.3, 0.3, 0.086, pie); g.userData = r; return g;
  }
  const barbero = persona({ ropa: M.negro, piel: M.piel, filo: M.oro }), B = barbero.userData; scene.add(barbero);
  { const barba = new THREE.Group(); B.cabeza.add(barba); const g = new THREE.SphereGeometry(1, 28, 18, 0, Math.PI * 2, 1.45, 1.7); const m = malla(g, M.pelo, 0, 0.012, 0.026, barba); m.scale.set(0.152, 0.148, 0.156); m.rotation.x = -0.32; const b = malla(caps(0.0115, 0.055), M.pelo, 0, 0.042, 0.176, barba); b.rotation.z = Math.PI / 2; fundir(barba); B.boca.position.z = 0.186; B.boca.position.y = 0.008; B.boca.material = mate('#C98470');
    const d = new THREE.Group(); B.torso.add(d); const f = malla(new THREE.CylinderGeometry(0.215, 0.235, 0.62, 24, 1, true, -0.85, 1.7), mate('#3A2A1C', { side: THREE.DoubleSide, roughness: 0.6 }), 0, 0.08, 0, d); f.scale.z = 0.84; for (const s of [-1, 1]) { malla(suave(0.022, 0.24, 0.012, 0.005), M.oro, s * 0.1, 0.46, 0.166, d).rotation.x = -0.12; } malla(suave(0.2, 0.12, 0.014, 0.006), M.cuero, 0, 0.04, 0.19, d); malla(suave(0.012, 0.13, 0.012, 0.005), M.cromo, 0.04, 0.09, 0.2, d); fundir(d); }
  const gorra = new THREE.Group(); B.cabeza.add(gorra); { malla(new THREE.SphereGeometry(0.2, 32, 16, 0, 6.3, 0, 1.5), M.negro, 0, 0.14, -0.005, gorra).scale.set(0.95, 1, 1.02); const v = malla(cil(0.15, 0.15, 0.014, 32), M.negro, 0, 0.155, 0.15, gorra); v.scale.set(0.95, 1, 1.05); v.rotation.x = 0.12; const a = malla(new THREE.TorusGeometry(0.192, 0.009, 8, 40), M.oro, 0, 0.158, -0.004, gorra); a.rotation.x = Math.PI / 2; huevo(M.oro, 0.016, 0.01, 0.016, 0, 0.342, -0.005, gorra); huevo(M.oro, 0.03, 0.03, 0.01, 0, 0.225, 0.178, gorra); fundir(gorra); }
  const cascoM = new THREE.Group(); { malla(new THREE.SphereGeometry(0.25, 36, 20, 0, 6.3, 0, 1.95), M.crema, 0, 0.1, -0.01, cascoM); const f = malla(new THREE.TorusGeometry(0.252, 0.014, 8, 40, Math.PI), M.oro, 0, 0.1, -0.01, cascoM); f.rotation.y = Math.PI / 2; malla(new THREE.SphereGeometry(0.262, 28, 10, Math.PI * 0.18, Math.PI * 0.64, 1.18, 0.5), mate('#1B1D20', { roughness: 0.08, metalness: 0.7, side: THREE.DoubleSide }), 0, 0.12, -0.01, cascoM); fundir(cascoM); }

  /* ═══════════ La scooter, con su poste de barbería ═══════════ */
  const moto = new THREE.Group(), chasis = new THREE.Group(); scene.add(moto); moto.add(chasis);
  const ruedas = [-0.62, 0.62].map((z) => { const r = new THREE.Group(); r.position.set(0, 0.29, z); moto.add(r); const g = (geo, mat) => { const m = malla(geo, mat, 0, 0, 0, r); m.rotation.y = Math.PI / 2; return m; }; g(new THREE.TorusGeometry(0.205, 0.075, 14, 36), M.goma); g(new THREE.TorusGeometry(0.165, 0.05, 12, 36), M.blanco).scale.z = 0.9; malla(cil(0.13, 0.13, 0.11, 28), M.cromo, 0, 0, 0, r).rotation.z = Math.PI / 2; for (let i = 0; i < 5; i++) { const a = i * 1.2566; huevo(M.negro, 0.062, 0.022, 0.022, 0, Math.sin(a) * 0.085, Math.cos(a) * 0.085, r); } fundir(r); return r; });
  huevo(M.oro, 0.235, 0.27, 0.5, 0, 0.6, -0.42, chasis); for (const s of [-1, 1]) { huevo(M.oro, 0.12, 0.185, 0.3, s * 0.185, 0.5, -0.44, chasis); huevo(M.cromo, 0.016, 0.05, 0.13, s * 0.3, 0.52, -0.42, chasis); }
  malla(suave(0.42, 0.075, 0.72, 0.03), M.negro, 0, 0.36, 0.1, chasis); malla(suave(0.46, 0.035, 0.7, 0.015), M.oro, 0, 0.315, 0.1, chasis); huevo(M.oro, 0.115, 0.19, 0.34, 0, 0.44, 0.62, chasis);
  { M.oro.side = THREE.DoubleSide; const e = malla(new THREE.CylinderGeometry(0.4, 0.33, 0.76, 32, 1, true, -0.68, 1.36), M.oro, 0, 0.74, 0.06, chasis); e.rotation.x = -0.16; const p = malla(new THREE.CylinderGeometry(0.385, 0.315, 0.7, 32, 1, true, -0.6, 1.2), M.crema, 0, 0.74, 0.055, chasis); M.crema.side = THREE.DoubleSide; p.rotation.x = -0.16; const b = malla(new THREE.CylinderGeometry(0.42, 0.42, 0.035, 32, 1, true, -0.7, 1.4), M.cromo, 0, 1.115, 0.0, chasis); M.cromo.side = THREE.DoubleSide; b.rotation.x = -0.16; }
  malla(cil(0.035, 0.035, 0.8), M.cromo, 0, 0.76, 0.5, chasis).rotation.x = -0.2; huevo(M.oro, 0.15, 0.115, 0.15, 0, 1.16, 0.4, chasis); malla(cil(0.018, 0.018, 0.6), M.cromo, 0, 1.18, 0.35, chasis).rotation.z = Math.PI / 2;
  for (const s of [-1, 1]) { malla(caps(0.028, 0.1), M.goma, s * 0.28, 1.18, 0.35, chasis).rotation.z = Math.PI / 2; const t = malla(cil(0.009, 0.009, 0.26), M.cromo, s * 0.25, 1.31, 0.38, chasis); t.rotation.z = -s * 0.35; const e = malla(cil(0.062, 0.062, 0.018, 24), M.cromo, s * 0.3, 1.43, 0.38, chasis); e.rotation.x = Math.PI / 2; }
  const mFaro = new THREE.MeshBasicMaterial({ color: '#FFF3D6' }), mTras = new THREE.MeshBasicMaterial({ color: '#A8281A' }); { const l = malla(cil(0.078, 0.078, 0.03, 28), mFaro, 0, 1.165, 0.545, chasis); l.rotation.x = Math.PI / 2; malla(new THREE.TorusGeometry(0.084, 0.015, 10, 28), M.cromo, 0, 1.165, 0.55, chasis); huevo(mTras, 0.06, 0.035, 0.03, 0, 0.62, -0.92, chasis); }
  const asiento = malla(suave(0.29, 0.13, 0.66, 0.06), M.cuero, 0, 0.87, -0.3, chasis); asiento.rotation.x = 0.04; malla(caps(0.045, 0.34), M.cromo, 0.24, 0.27, -0.55, chasis).rotation.x = Math.PI / 2 - 0.12;
  malla(suave(0.48, 0.44, 0.42, 0.075), M.negro, 0, 1.12, -0.82, chasis); malla(suave(0.5, 0.035, 0.44, 0.015), M.oro, 0, 1.22, -0.82, chasis);
  const tLogo = lienzo(512, 160, (g) => { g.fillStyle = '#E2B65A'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.font = '800 78px system-ui, sans-serif'; g.fillText('NOMAD', 150, 84); g.font = '300 78px system-ui, sans-serif'; g.fillText('CUTS', 390, 84); }), mLogo = new THREE.MeshBasicMaterial({ map: tLogo, transparent: true, polygonOffset: true, polygonOffsetFactor: -2 });
  for (const [x, z, r] of [[0.243, -0.82, Math.PI / 2], [-0.243, -0.82, -Math.PI / 2], [0, -1.033, Math.PI]]) { const m = malla(new THREE.PlaneGeometry(0.36, 0.112), mLogo, x, 1.06, z, chasis); m.rotation.y = r; m.castShadow = false; }
  for (const y of [1.36, 1.86]) { malla(cil(0.1, 0.1, 0.06), M.oro, 0.12, y, -0.88, chasis); } huevo(M.oro, 0.065, 0.065, 0.065, 0.12, 1.93, -0.88, chasis); fundir(chasis);
  const tPoste = lienzo(64, 64, (g) => { ['#FFFFFF', '#D2A84E', '#FFFFFF', '#171615'].forEach((c, i) => { g.fillStyle = c; for (let y = -64; y < 128; y++) { g.fillRect(((y + 64) % 64) + i * 16 - 64, y, 16, 1); g.fillRect(((y + 64) % 64) + i * 16, y, 16, 1); } }); }); tPoste.wrapS = tPoste.wrapT = THREE.RepeatWrapping; tPoste.repeat.set(1, 1.6);
  const mPoste = new THREE.MeshBasicMaterial({ map: tPoste }); malla(cil(0.078, 0.078, 0.46), mPoste, 0.12, 1.61, -0.88, moto);
  const mHaz = new THREE.ShaderMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide, uniforms: { f: { value: 0 } }, vertexShader: 'varying vec2 u; varying float b; void main(){ u = uv; vec4 m = modelViewMatrix * vec4(position, 1.); b = abs(dot(normalize(normalMatrix * normal), normalize(-m.xyz))); gl_Position = projectionMatrix * m; }', fragmentShader: 'uniform float f; varying vec2 u; varying float b; void main(){ gl_FragColor = vec4(vec3(1., .82, .52) * pow(max(u.y, 0.), 1.8) * smoothstep(.0, .75, b) * f, 1.); }' });
  const gHaz = new THREE.ConeGeometry(1.15, 5.4, 36, 1, true); gHaz.translate(0, -2.7, 0); const haz = new THREE.Mesh(gHaz, mHaz); haz.position.set(0, 1.16, 0.56); haz.rotation.x = -Math.PI / 2 + 0.13; moto.add(haz);
  const faro = new THREE.PointLight('#FFD9A0', 0, 12, 1.5); faro.position.set(0, 2.4, 2); moto.add(faro);
  const polvo = new THREE.InstancedMesh(mata, new THREE.MeshBasicMaterial({ color: '#ffffff', transparent: true, opacity: 0.4, depthWrite: false }), 12); polvo.frustumCulled = false; scene.add(polvo); const oP = new THREE.Object3D();

  /* ═══════════ La casa ═══════════ */
  const casa = new THREE.Group(), obra = new THREE.Group(); casa.position.copy(CASA); scene.add(casa); casa.add(obra);
  const tablas = (n) => { const t = lienzo(512, 512, (g) => { for (let i = 0; i < 8; i++) { let y = -(i * 173) % 300; while (y < 512) { const l = 200 + ((i * 97 + y * 13) % 140 + 140) % 140, q = ((i * 31 + Math.round(y)) % 17 + 17) % 17; g.fillStyle = `hsl(${26 + q * 0.4} ${32 + q * 0.5}% ${42 + q * 0.75}%)`; g.fillRect(i * 64, y, 62, l - 2); g.fillStyle = 'rgba(40,20,8,.07)'; for (let k = 0; k < 5; k++) { g.fillRect(i * 64 + 6 + k * 11, y, 1.5, l - 2); } y += l; } } }); t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(n, n); return t; };
  const mTablas = mate('#ffffff', { map: tablas(2), roughness: 0.5 }), piso = malla(new THREE.PlaneGeometry(6.86, 7.1), mTablas, 0, 0.146, 0, casa); piso.rotation.x = -Math.PI / 2; piso.castShadow = false;
  malla(suave(7.4, 0.16, 7.8, 0.03), M.madera, 0, 0.06, 0, obra); malla(new THREE.BoxGeometry(0.16, 2.66, 7.06), M.pared, -3.42, 1.45, 0, obra); for (const z of [-3.62, 3.62]) { malla(suave(6.82, 2.68, 0.16, 0.02), M.pared, -0.1, 1.45, z, obra); }
  malla(new THREE.BoxGeometry(0.03, 0.14, 7), M.blanco, -3.325, 0.22, 0, obra); malla(new THREE.BoxGeometry(6.7, 0.14, 0.03), M.blanco, -0.1, 0.22, -3.525, obra);
  const fachada = new THREE.Group(); casa.add(fachada); const F1 = new THREE.Group(); fachada.add(F1); for (const z of [-2.25, 2.25]) { malla(suave(0.16, 2.7, 2.9, 0.02), M.pared, 3.42, 1.45, z, F1); } malla(suave(0.16, 0.5, 1.6, 0.02), M.pared, 3.42, 2.55, 0, F1);
  const mCasaV = new THREE.MeshBasicMaterial({ color: '#A9BAC2' });
  for (const z of [-2.25, 2.25]) { malla(suave(0.06, 1.26, 1.66, 0.02), M.blanco, 3.5, 1.55, z, F1); malla(new THREE.BoxGeometry(0.02, 1.1, 1.5), mCasaV, 3.535, 1.55, z, F1); malla(suave(0.05, 1.12, 0.05, 0.015), M.blanco, 3.55, 1.55, z, F1); malla(suave(0.05, 0.05, 1.52, 0.015), M.blanco, 3.55, 1.6, z, F1); malla(suave(0.24, 0.16, 1.5, 0.05), M.cuero, 3.64, 0.86, z, F1); for (let i = 0; i < 6; i++) { huevo(i % 2 ? M.hoja2 : M.hoja, 0.13, 0.13, 0.14, 3.66, 1.0, z - 0.6 + i * 0.24, F1); } } fundir(F1);
  const puerta = new THREE.Group(); puerta.position.set(3.42, 0.14, -0.8); fachada.add(puerta); malla(suave(0.09, 2.15, 1.58, 0.02), M.cuero, 0, 1.08, 0.79, puerta); for (const y of [0.6, 1.5]) { malla(suave(0.03, 0.7, 1.16, 0.012), M.madera, 0.045, y, 0.79, puerta); } huevo(M.oro, 0.05, 0.05, 0.05, 0.09, 1.05, 1.42, puerta); fundir(puerta);
  const techo = new THREE.Group(); casa.add(techo); { const pt = new THREE.Shape(); pt.moveTo(-4.2, 0); pt.lineTo(0, 2); pt.lineTo(4.2, 0); pt.closePath(); const g = new THREE.ExtrudeGeometry(pt, { depth: 8.2, bevelEnabled: false }); g.translate(0, 0, -4.1); const mT = mate('#8C4F3A', { roughness: 0.75 }); malla(g, mate('#EDE3D2'), 0, 2.84, 0, techo).scale.set(0.985, 0.98, 0.985); const l = Math.hypot(4.3, 2.05), a = Math.atan2(2, 4.2), t = new THREE.CylinderGeometry(0.115, 0.115, l, 10, 1, false); for (const s of [-1, 1]) { malla(new THREE.BoxGeometry(l, 0.05, 8.36), mT, s * 2.14, 3.85, 0, techo).rotation.z = -s * a; for (let i = 0; i < 32; i++) { malla(t, mT, s * 2.15, 3.885, -4.05 + i * 0.2613, techo).rotation.z = Math.PI / 2 - s * a; } } const c = malla(caps(0.14, 8.2), mT, 0, 4.9, 0, techo); c.rotation.x = Math.PI / 2; fundir(techo); }
  // Sala
  { const mR = mate('#ffffff', { map: lienzo(512, 512, (g) => { g.fillStyle = '#D9CBB0'; g.fillRect(0, 0, 512, 512); g.translate(256, 256); [['#3A332B', 236, 8], ['#C39A48', 214, 5], ['#3A332B', 130, 4], ['#C39A48', 60, 5]].forEach(([c, r, w]) => { g.strokeStyle = c; g.lineWidth = w; g.beginPath(); g.arc(0, 0, r, 0, 7); g.stroke(); }); g.fillStyle = '#B9A57F'; for (let i = 0; i < 24; i++) { g.save(); g.rotate(i * Math.PI / 12); g.beginPath(); g.ellipse(172, 0, 26, 9, 0, 0, 7); g.fill(); g.restore(); } }), roughness: 1 });
    const alf = malla(cil(1.8, 1.8, 0.03, 64), mR, 0, 0.162, 0, obra); alf.castShadow = false; const mS = mate('#3E4A45', { roughness: 0.95 });
    malla(suave(0.95, 0.3, 2.7, 0.09), mS, -2.72, 0.36, 0, obra); malla(suave(0.3, 0.72, 2.7, 0.13), mS, -3.1, 0.78, 0, obra); for (const z of [-1.3, 1.3]) { malla(suave(0.92, 0.5, 0.24, 0.1), mS, -2.72, 0.56, z, obra); } for (const z of [-0.6, 0.6]) { malla(suave(0.8, 0.2, 1.14, 0.08), mS, -2.66, 0.58, z, obra); } for (const [z, m] of [[-0.95, M.oro], [0.9, M.crema]]) { const c = malla(suave(0.16, 0.42, 0.42, 0.075), m === M.oro ? mate('#C9A050', { roughness: 0.9 }) : m, -2.84, 0.86, z, obra); c.rotation.z = 0.3; }
    malla(new THREE.TorusGeometry(0.72, 0.04, 14, 56), M.oro, -0.4, 1.75, -3.5, obra); malla(cil(0.71, 0.71, 0.02, 56), mate('#C9D3D6', { roughness: 0.04, metalness: 1 }), -0.4, 1.75, -3.515, obra).rotation.x = Math.PI / 2; malla(suave(1.9, 0.1, 0.5, 0.03), M.madera, -0.4, 0.86, -3.24, obra); for (const x of [-1.2, 0.4]) { malla(suave(0.07, 0.7, 0.4, 0.02), M.negro, x, 0.5, -3.24, obra); }
    for (const [x, c, h] of [[-0.95, '#C9A050', 0.22], [-0.75, '#20302C', 0.17], [-0.58, '#E9E1D2', 0.2], [0.2, '#7A4A32', 0.16]]) { const m = mate(c, { roughness: 0.25 }); malla(cil(0.045, 0.05, h, 18), m, x, 0.91 + h / 2, -3.22, obra); malla(cil(0.018, 0.018, 0.06, 12), M.oro, x, 0.94 + h, -3.22, obra); }
    for (const [z, t] of [[-1.35, '#C98A6B'], [0, '#20302C'], [1.35, '#C9A050']]) { malla(suave(0.04, 0.92, 0.72, 0.012), M.negro, -3.32, 1.86, z, obra); malla(new THREE.BoxGeometry(0.01, 0.8, 0.6), M.crema, -3.292, 1.86, z, obra); huevo(mate(t), 0.012, 0.2, 0.18, -3.284, 1.9, z, obra); }
    malla(cil(0.18, 0.2, 0.03), M.negro, -2.6, 0.17, 2.75, obra); malla(cil(0.018, 0.018, 1.75, 10), M.oro, -2.6, 1.02, 2.75, obra); const p = malla(new THREE.CylinderGeometry(0.17, 0.33, 0.38, 32, 1, true), new THREE.MeshBasicMaterial({ color: COL('#FFD9A0').multiplyScalar(1.25), side: THREE.DoubleSide }), -2.6, 2.0, 2.75, obra); p.castShadow = false;
    malla(cil(0.24, 0.17, 0.42), M.maceta, 2.5, 0.36, -2.9, obra); for (let i = 0; i < 9; i++) { const h = malla(hojaP, M.hoja, 2.5, 0.55, -2.9, obra); h.rotation.set(0, i * 2.4, 0.75 - (i % 3) * 0.2); h.scale.set(0.8, 1.3, 1.2); } }
  const silla = new THREE.Group(), butaca = new THREE.Group(); casa.add(silla); silla.add(butaca);
  malla(torno([[0, 0.09], [0.1, 0.09], [0.16, 0.07], [0.34, 0.045], [0.37, 0.02], [0.37, 0]].reverse(), 40), M.cromo, 0, 0, 0, butaca); malla(cil(0.055, 0.065, 0.42), M.cromo, 0, 0.26, 0, butaca); malla(suave(0.76, 0.17, 0.74, 0.07), M.cuero, 0.04, 0.52, 0, butaca); const esp = malla(suave(0.17, 0.82, 0.72, 0.075), M.cuero, -0.38, 0.95, 0, butaca); esp.rotation.z = 0.08; malla(suave(0.13, 0.2, 0.34, 0.06), M.cuero, -0.43, 1.48, 0, butaca);
  for (const z of [-0.45, 0.45]) { malla(suave(0.62, 0.07, 0.12, 0.032), M.cuero, 0.02, 0.86, z, butaca); malla(cil(0.024, 0.024, 0.32), M.oro, 0.26, 0.69, z, butaca); malla(cil(0.024, 0.024, 0.32), M.oro, -0.2, 0.69, z, butaca); malla(suave(0.6, 0.035, 0.04, 0.014), M.oro, 0.03, 0.53, z * 0.88, butaca); } malla(suave(0.3, 0.035, 0.52, 0.015), M.cromo, 0.76, 0.14, 0, butaca); for (const z of [-0.16, 0.16]) { malla(cil(0.02, 0.02, 0.52), M.cromo, 0.56, 0.3, z, butaca).rotation.z = 0.75; } fundir(butaca);
  // Portal y patio
  const luces = (padre, x0, z0, x1, z1, y, n) => { for (let i = 0; i < n; i++) { const k = i / (n - 1); malla(bola(0.045, 12), M.luz, lerp(x0, x1, k), y - Math.sin(k * Math.PI) * 0.32, lerp(z0, z1, k), padre).castShadow = false; } const c = new THREE.QuadraticBezierCurve3(new THREE.Vector3(x0, y + 0.05, z0), new THREE.Vector3((x0 + x1) / 2, y - 0.59, (z0 + z1) / 2), new THREE.Vector3(x1, y + 0.05, z1)); malla(new THREE.TubeGeometry(c, 24, 0.009, 5), M.negro, 0, 0, 0, padre).castShadow = false; };
  { for (let i = 0; i < 10; i++) { malla(suave(0.222, 0.1, 5.6, 0.02), i % 2 ? M.madera : mate('#9A7452'), 3.85 + i * 0.228, 0.05, 0, obra); } malla(torno([[0, 0], [0.17, 0], [0.22, 0.18], [0.2, 0.38], [0.17, 0.38]], 28), M.maceta, 4.15, 0.1, -2.25, obra); for (let i = 0; i < 5; i++) { malla(mata, i % 2 ? M.hoja : M.hoja2, 4.15 + Math.sin(i * 2.4) * 0.17, 0.68 + (i % 3) * 0.15, -2.25 + Math.cos(i * 2.4) * 0.17, obra).scale.setScalar(0.24); } }
  const pergola = new THREE.Group(); casa.add(pergola); for (const z of [-2.6, 2.6]) { malla(suave(0.12, 2.6, 0.12, 0.02), M.madera, 5.85, 1.4, z, pergola); } malla(suave(0.12, 0.13, 5.6, 0.02), M.madera, 5.85, 2.72, 0, pergola); for (let i = 0; i < 9; i++) { malla(suave(2.5, 0.09, 0.07, 0.015), M.madera, 4.8, 2.83, -2.5 + i * 0.625, pergola); } luces(pergola, 5.8, -2.5, 5.8, 2.5, 2.62, 13); fundir(pergola);
  const patio = new THREE.Group(); patio.position.set(-0.2, 0, 7.4); casa.add(patio);
  malla(suave(7.7, 0.1, 6.5, 0.03), mate('#7E9870', { roughness: 1 }), 0, 0.01, 0, patio); malla(cil(1.55, 1.55, 0.05, 56), mate('#CFC3AC'), 0.9, 0.085, 0.2, patio); malla(new THREE.TorusGeometry(1.5, 0.03, 8, 64), M.maceta, 0.9, 0.1, 0.2, patio).rotation.x = Math.PI / 2;
  for (let i = 0; i < 14; i++) { malla(suave(0.06, 1.15 + (i % 2) * 0.05, 0.47, 0.02), i % 3 ? M.madera : mate('#9A7452'), -3.74 - (i % 2) * 0.02, 0.6, -2.92 + i * 0.445, patio); } for (const y of [0.35, 0.95]) { malla(suave(0.05, 0.08, 6.2, 0.02), M.madera, -3.67, y, 0, patio); }
  malla(new THREE.TubeGeometry(new THREE.CatmullRomCurve3([[-2.6, 0, 1.7], [-2.5, 0.8, 1.7], [-2.35, 1.5, 1.6], [-2.4, 2.2, 1.6]].map((q) => new THREE.Vector3(...q))), 12, 0.13, 10), M.cuero, 0, 0, 0, patio); for (const [x, y, z, t] of [[-2.5, 2.7, 1.6, 1.05], [-3.2, 2.5, 1.2, 0.75], [-1.75, 2.5, 1.9, 0.8], [-2.4, 3.3, 1.3, 0.75], [-2.7, 2.6, 2.4, 0.7]]) { malla(mata, y > 2.6 ? M.hoja2 : M.hoja, x, y, z, patio).scale.set(t, t * 0.82, t); }
  for (let i = 0; i < 9; i++) { malla(mata, i % 2 ? M.hoja : M.hoja2, -3.35 + (i % 2) * 0.15, 0.25, -2.7 + i * 0.35, patio).scale.set(0.24, 0.26, 0.24); }
  malla(cil(0.03, 0.03, 2.5, 10), M.negro, 3.4, 1.25, -2.7, patio); luces(patio, -2.4, 1.6, 3.4, -2.7, 2.7, 16); luces(patio, -2.4, 1.6, -3.7, -2.8, 2.4, 9);
  malla(new THREE.SphereGeometry(0.4, 32, 14, 0, 6.3, 1.57, 1.57), M.negro, -1.7, 0.95, -2.1, patio); malla(new THREE.SphereGeometry(0.41, 32, 14, 0, 6.3, 0, 1.5), mate('#7A1F14', { roughness: 0.25 }), -1.7, 0.98, -2.1, patio); const as = malla(new THREE.TorusGeometry(0.4, 0.014, 8, 40), M.cromo, -1.7, 0.965, -2.1, patio); as.rotation.x = Math.PI / 2; for (const a of [0, 2.1, 4.2]) { malla(cil(0.02, 0.02, 0.78, 8), M.cromo, -1.7 + Math.cos(a) * 0.22, 0.42, -2.1 + Math.sin(a) * 0.22, patio); } fundir(patio); fundir(obra);
  const luzCasa = new THREE.PointLight('#FFD2A0', 0, 18, 1.15); luzCasa.position.set(0.8, 3, 0.6); casa.add(luzCasa); const luzFuera = new THREE.PointLight('#FFD2A0', 0, 12, 1.2); casa.add(luzFuera);
  const SALA = new THREE.Vector3(0, 0.17, 0), PORTAL = new THREE.Vector3(4.75, 0.12, 0.3), PATIO = new THREE.Vector3(0.7, 0.12, 7.6);
  // Luciérnagas del patio
  const bichos = new THREE.InstancedMesh(bola(0.018, 8), M.luz, 16); bichos.frustumCulled = false; casa.add(bichos);

  /* ═══════════ Cliente: llega con el pelo largo y cada rizo cae según se baja ═══════════ */
  const cliente = persona({ ropa: M.blanco, piel: M.piel2, filo: M.blanco }), C = cliente.userData; cliente.position.set(-0.08, -0.2, 0); cliente.rotation.y = Math.PI / 2; silla.add(cliente);
  for (const [h, k] of [[C.pi, C.ri], [C.pd, C.rd]]) { h.rotation.x = -1.45; k.rotation.x = 1.35; } for (const h of [C.bi, C.bd]) { h.visible = false; }
  { const pf = [[0.082, 0.6], [0.12, 0.57], [0.24, 0.5], [0.31, 0.38], [0.345, 0.2], [0.37, 0.02], [0.4, -0.12]], g = torno(pf, 72), p = g.attributes.position; for (let i = 0; i < p.count; i++) { const x = p.getX(i), y = p.getY(i), z = p.getZ(i), a = Math.atan2(x, z), k = 1 + 0.055 * Math.sin(a * 9) * clamp((0.5 - y) * 2, 0, 1), f = clamp((0.34 - y) * 2.1, 0, 1) * Math.max(0, Math.cos(a)); p.setXYZ(i, x * k, y + f * 0.13 * (1 - Math.abs(Math.sin(a * 9)) * 0.1), z * k * (0.84 + f * 0.55)); } g.computeVertexNormals(); const mC = mate('#F7F2E8', { side: THREE.DoubleSide, roughness: 0.55 }), t = new THREE.Group(); C.torso.add(t); malla(g, mC, 0, 0, 0, t); const f = malla(suave(0.62, 0.05, 0.42, 0.024), mC, 0, 0.0, 0.34, t); f.rotation.x = 0.05; const b = malla(new THREE.TorusGeometry(0.086, 0.014, 8, 28), M.oro, 0, 0.6, 0, t); b.rotation.x = Math.PI / 2; fundir(t); }
  { const g = new THREE.Group(); C.cabeza.add(g); const f = malla(new THREE.SphereGeometry(0.192, 32, 16, 0, 6.3, 0, 1.62), mate('#4B3224', { roughness: 1 }), 0, 0.118, -0.016, g); f.scale.set(0.95, 1.06, 1.0); f.rotation.x = -0.24; for (let i = 0; i < 64; i++) { const a = i * 2.4, h = 1 - (i / 64) * 0.56, s = Math.sqrt(1 - h * h); huevo(M.pelo, 0.035, 0.035, 0.035, Math.cos(a) * s * 0.18, 0.13 + h * 0.2, Math.sin(a) * s * 0.18 - 0.022, g); } fundir(g); }
  const NR = 210, rizos = new THREE.InstancedMesh(new THREE.SphereGeometry(1, 10, 7), M.pelo, NR), datos = []; rizos.castShadow = true; rizos.frustumCulled = false; C.cabeza.add(rizos);
  for (let i = 0; datos.length < NR; i++) { const a = i * 2.39996, h = 1 - (i / 250) * 1.45, s = Math.sqrt(Math.max(0, 1 - h * h)), x = Math.cos(a) * s, z = Math.sin(a) * s; if (z > 0.35 && h < 0.42) { if (i > 400) { break; } continue; } datos.push({ x: x * 0.235, y: 0.125 + h * 0.255, z: z * 0.235 - 0.02, t: 0.044 + azar() * 0.024, u: (Math.atan2(z, x) / 6.2832 + 0.5) * 0.8 + azar() * 0.12, d: 0.15 + azar() * 0.35, g: azar() * 6 }); } rizos.count = datos.length;
  // Herramientas: máquina en la derecha, peine en la izquierda
  const maquina = new THREE.Group(); maquina.position.set(0, -0.27, 0.05); B.cd.add(maquina); malla(suave(0.055, 0.17, 0.06, 0.024), M.negro, 0, 0, 0, maquina); malla(suave(0.06, 0.03, 0.065, 0.01), M.oro, 0, -0.07, 0, maquina); malla(suave(0.058, 0.03, 0.03, 0.006), M.cromo, 0, -0.105, 0.012, maquina); fundir(maquina);
  const peine = new THREE.Group(); peine.position.set(0, -0.29, 0.03); B.ci.add(peine); malla(suave(0.2, 0.022, 0.012, 0.005), M.oro, 0, 0, 0, peine); for (let i = 0; i < 14; i++) { malla(new THREE.BoxGeometry(0.005, 0.04, 0.006), M.oro, -0.09 + i * 0.0138, -0.026, 0, peine); } fundir(peine);

  /* ═══════════ El teléfono: la cámara entra por su pantalla ═══════════ */
  const escena2 = new THREE.Scene(), tel = new THREE.Group(); escena2.environment = entorno; escena2.environmentIntensity = 0.55; escena2.add(tel); { const l = new THREE.DirectionalLight('#FFE3B4', 2.4); l.position.set(-5, 6, 8); const r = new THREE.DirectionalLight('#9FB9FF', 1.2); r.position.set(7, -2, 3); escena2.add(l, l.target, r, r.target); }
  const AN = 4, AL = 8.3, aro = (w, h, r, g, d, mat, z) => { const s = redondo(w, h, r); s.holes.push(redondo(w - g * 2, h - g * 2, r - g, THREE.Path)); const e = new THREE.ExtrudeGeometry(s, { depth: d, bevelEnabled: true, bevelSize: 0.03, bevelThickness: 0.03, bevelSegments: 3, curveSegments: 20 }); return malla(e, mat, 0, 0, z, tel); };
  aro(AN, AL, 0.7, 0.07, 0.34, mate('#C9A75E', { metalness: 1, roughness: 0.24 }), -0.2); aro(AN - 0.13, AL - 0.13, 0.64, 0.12, 0.2, mate('#060606', { roughness: 0.2 }), -0.12); for (const [y, h] of [[1.7, 0.9], [0.5, 0.5]]) { malla(suave(0.07, h, 0.12, 0.03), mate('#C9A75E', { metalness: 1, roughness: 0.3 }), AN / 2 + 0.03, y, -0.03, tel); }
  const pw = AN - 0.38, ph = AL - 0.38, isla = malla(suave(1.0, 0.27, 0.03, 0.013), new THREE.MeshBasicMaterial({ color: '#000000' }), 0, ph / 2 - 0.32, 0.075, tel);
  const pantalla = (estado) => (g, w, h) => {                            // 0 abierta · 1 hora elegida · 2 confirmada
    const caja0 = (x, y, a, b, r, f, l) => { g.beginPath(); g.roundRect(x, y, a, b, r); if (f) { g.fillStyle = f; g.fill(); } if (l) { g.strokeStyle = l; g.lineWidth = 3; g.stroke(); } }, T = (t, x, y, f, c, al = 'left') => { g.font = f + ' system-ui, -apple-system, sans-serif'; g.fillStyle = c; g.textAlign = al; g.textBaseline = 'middle'; g.fillText(t, x, y); };
    const gr = g.createLinearGradient(0, 0, 0, h); gr.addColorStop(0, '#1B1813'); gr.addColorStop(1, '#0D0C0B'); g.fillStyle = gr; g.fillRect(0, 0, w, h); T('NOMAD', w / 2 + 4, 178, '800 44px', '#fff', 'right'); T('CUTS', w / 2 + 6, 178, '300 44px', '#fff');
    if (estado < 2) {
      T('Reserva tu corte', 52, 300, '700 58px', '#fff'); T('¿Qué te hacemos?', 52, 390, '500 30px', '#A9A296'); [['Corte', '$20'], ['Corte fade', '$25']].forEach(([a, b], i) => { const x = 52 + i * 316; caja0(x, 424, 296, 132, 26, i ? '#211E19' : '#3A3223', i ? '#35302A' : '#E3B75B'); T(a, x + 28, 472, '650 34px', '#fff'); T(b, x + 28, 518, '500 30px', '#E3B75B'); });
      T('¿A qué hora?', 52, 632, '500 30px', '#A9A296'); ['10:00', '11:00', '2:00', '3:00', '4:00', '5:00'].forEach((t, i) => { const x = 52 + (i % 3) * 210, y = 668 + Math.floor(i / 3) * 112, on = estado === 1 && i === 5; caja0(x, y, 192, 92, 24, on ? '#E3B75B' : '#211E19', on ? null : '#35302A'); T(t, x + 96, y + 48, '650 36px', on ? '#14110B' : '#fff', 'center'); });
      T('Total', 52, 960, '500 32px', '#A9A296'); T('$20', w - 52, 960, '700 42px', '#fff', 'right'); T('Pagas al terminar', 52, 1008, '400 28px', '#8A8377'); caja0(52, 1180, w - 104, 124, 34, estado ? '#E3B75B' : '#4A402B'); T('Confirmar cita', w / 2, 1243, '700 40px', estado ? '#14110B' : '#A39678', 'center');
    } else { g.beginPath(); g.arc(w / 2, 640, 118, 0, 7); g.fillStyle = '#E3B75B'; g.fill(); g.strokeStyle = '#14110B'; g.lineWidth = 20; g.lineCap = g.lineJoin = 'round'; g.beginPath(); g.moveTo(w / 2 - 48, 644); g.lineTo(w / 2 - 12, 682); g.lineTo(w / 2 + 54, 604); g.stroke(); T('Cita confirmada', w / 2, 850, '700 58px', '#fff', 'center'); T('Hoy, 5:00 p. m.', w / 2, 926, '500 38px', '#E3B75B', 'center'); }
  };
  const vistas = [0, 1, 2].map((e) => { const t = lienzo(720, 1552, pantalla(e)); t.anisotropy = 8; return t; });
  const mPant = new THREE.ShaderMaterial({ transparent: true, uniforms: { t: { value: vistas[0] }, r: { value: 0 }, b: { value: new THREE.Vector2(0, 0.7) }, forma: { value: new THREE.Vector2(pw / 2, ph / 2) } }, vertexShader: 'varying vec2 u, q; void main(){ u = uv; q = position.xy; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }',
    fragmentShader: `uniform sampler2D t; uniform float r; uniform vec2 b, forma; varying vec2 u, q; void main(){ vec2 k = abs(q) - forma + .5; if (length(max(k, 0.)) > .5) discard; float d = distance(q, b) + .1 * sin(atan(q.y - b.y, q.x - b.x) * 5. + r * 3.) * min(1., r);
      float a = smoothstep(r - .03, r + .03, d), f = r > .01 ? exp(-abs(d - r) * 7.) : 0.; vec3 c = texture2D(t, u).rgb + vec3(.05) * smoothstep(.3, 1., u.x * .5 + u.y * .6) + vec3(1., .72, .3) * f * 2.2; gl_FragColor = vec4(c, max(a, f * .9)); }` });
  const cristal = new THREE.Mesh(new THREE.PlaneGeometry(pw, ph), mPant); cristal.position.z = 0.06; tel.add(cristal);
  { const s = new THREE.Shape(); s.moveTo(-90, -90); s.lineTo(90, -90); s.lineTo(90, 90); s.lineTo(-90, 90); s.closePath(); s.holes.push(redondo(AN - 0.1, AL - 0.1, 0.66, THREE.Path)); const m = new THREE.Mesh(new THREE.ShapeGeometry(s, 20), new THREE.ShaderMaterial({ side: THREE.DoubleSide, vertexShader: 'varying vec2 q; void main(){ q = position.xy; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }', fragmentShader: 'varying vec2 q; void main(){ vec2 k = max(abs(q) - vec2(1.6, 3.7), 0.); gl_FragColor = vec4(vec3(.0033, .0033, .0037) + vec3(.3, .19, .06) * exp(-length(k) * .85) * .32, 1.); }' })); m.position.z = -0.21; tel.add(m); }
  const dedo = new THREE.Mesh(new THREE.PlaneGeometry(1.3, 1.3), new THREE.ShaderMaterial({ transparent: true, depthWrite: false, uniforms: { f: { value: 0 }, o: { value: 0 } }, vertexShader: 'varying vec2 u; void main(){ u = uv * 2. - 1.; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }', fragmentShader: 'uniform float f, o; varying vec2 u; void main(){ float d = length(u), a = smoothstep(.34, .28, d) * .5 + smoothstep(.05, .0, abs(d - mix(.3, .95, f))) * (1. - f) * step(.01, f); gl_FragColor = vec4(1.2, 1.15, 1., a * o); }' })); dedo.position.z = 0.12; tel.add(dedo);

  /* ═══════════ Acabado de cine: resplandor, desenfoque de maqueta, viñeta y grano ═══════════ */
  const RT = (s = 0) => new THREE.WebGLRenderTarget(4, 4, { type: THREE.HalfFloatType, samples: s, depthBuffer: s > 0, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter });
  const toma0 = RT(4), brillos = [0, 1, 2, 3, 4].map(() => RT()), medio = [RT(), RT()], camP = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1), cuadro = new THREE.Mesh(new THREE.PlaneGeometry(2, 2)), escP = new THREE.Scene(); escP.add(cuadro); cuadro.frustumCulled = false;
  const pase = (frag, u, extra) => new THREE.ShaderMaterial({ depthTest: false, depthWrite: false, uniforms: { t: { value: null }, px: { value: new THREE.Vector2() }, ...u }, vertexShader: 'varying vec2 u; void main(){ u = uv; gl_Position = vec4(position.xy, 0., 1.); }', fragmentShader: 'uniform sampler2D t; uniform vec2 px; varying vec2 u;' + frag, ...extra });
  const pBaja = pase('uniform float umbral; void main(){ vec3 c = texture2D(t, u).rgb * 4.; c += texture2D(t, u + px).rgb + texture2D(t, u - px).rgb + texture2D(t, u + vec2(px.x, -px.y)).rgb + texture2D(t, u + vec2(-px.x, px.y)).rgb; c = min(c / 8., vec3(6.)); if (umbral > 0.) { float m = max(c.r, max(c.g, c.b)); c *= smoothstep(umbral, umbral * 1.7, m); } gl_FragColor = vec4(c, 1.); }', { umbral: { value: 0 } });
  const pSube = pase('uniform float k; void main(){ vec3 c = texture2D(t, u + vec2(-px.x * 2., 0.)).rgb + texture2D(t, u + vec2(px.x * 2., 0.)).rgb + texture2D(t, u + vec2(0., px.y * 2.)).rgb + texture2D(t, u - vec2(0., px.y * 2.)).rgb + 2. * (texture2D(t, u + px).rgb + texture2D(t, u - px).rgb + texture2D(t, u + vec2(px.x, -px.y)).rgb + texture2D(t, u + vec2(-px.x, px.y)).rgb); gl_FragColor = vec4(c / 12., k); }', { k: { value: 0.62 } }, { transparent: true });
  const pFin = pase(`uniform sampler2D luz, vago; uniform float mini, seg, vi, asp; void main(){ float y = abs(u.y - .46), k = smoothstep(.2, .56, y) * mini; vec3 c = mix(texture2D(t, u).rgb, texture2D(vago, u).rgb, k) + texture2D(luz, u).rgb * .75;
      float g = dot(c, vec3(.2126, .7152, .0722)); c = max(mix(vec3(g), c, 1.08), 0.); float p = max(c.r, max(c.g, c.b)); if (p > .78) { float n = 1. - .0484 / (p + .22 - .78); c = mix(c * n / p, vec3(n), .35 * (1. - 1. / (.25 * (p - n) + 1.))); }
      vec2 q = (u - .5) * vec2(min(asp, 1.2), 1.); c *= 1. - vi * smoothstep(.35, .95, length(q)); gl_FragColor = vec4(c, 1.); #include <colorspace_fragment>
      gl_FragColor.rgb += (fract(sin(dot(gl_FragCoord.xy + fract(seg) * 91., vec2(12.9898, 78.233))) * 43758.5453) - .5) * .012; }`.replace('; #include', ';\n#include'), { luz: { value: null }, vago: { value: null }, mini: { value: 1 }, seg: { value: 0 }, vi: { value: 0.3 }, asp: { value: 1 } });
  const pasar = (mat, de, a) => { mat.uniforms.t.value = de.texture; mat.uniforms.px.value.set(0.5 / de.width, 0.5 / de.height); cuadro.material = mat; renderer.setRenderTarget(a); renderer.render(escP, camP); };
  function revelar(seg) {
    pBaja.uniforms.umbral.value = 0; pasar(pBaja, toma0, medio[0]); pasar(pBaja, medio[0], medio[1]); pSube.uniforms.k.value = 1; pasar(pSube, medio[1], medio[0]);
    pBaja.uniforms.umbral.value = 0.96; pasar(pBaja, toma0, brillos[0]); pBaja.uniforms.umbral.value = 0; for (let i = 1; i < 5; i++) { pasar(pBaja, brillos[i - 1], brillos[i]); } pSube.uniforms.k.value = 0.6; for (let i = 4; i > 0; i--) { pasar(pSube, brillos[i], brillos[i - 1]); }
    pFin.uniforms.luz.value = brillos[0].texture; pFin.uniforms.vago.value = medio[0].texture; pFin.uniforms.seg.value = seg; pasar(pFin, toma0, null);
  }

  /* ═══════════ Cámara e interacción ═══════════ */
  // [progreso, distancia, altura, giro en grados alrededor de la moto; 0 = detrás, 180 = de frente]
  const TOMAS = [[0, 19, 11, 9], [0.13, 8.6, 3.3, 12], [0.25, 13, 8.6, 22], [0.37, 6.4, 1.75, 112], [0.47, 6.6, 1.8, 158], [0.57, 11, 4.4, 10], [0.68, 12, 6.5, 10]];
  const toma = (p) => { let i = 0; while (i < TOMAS.length - 2 && p > TOMAS[i + 1][0]) { i++; } const a = TOMAS[i], b = TOMAS[i + 1], t = tramo(p, a[0], b[0]); return [1, 2, 3].map((k) => lerp(a[k], b[k], t)); };
  const m = { x0: 0, giro: 0, meta: 0, activo: false, movido: 0, salto: 0, px: 0, py: 0, mx: 0, my: 0 }; let avance = 0;
  fijo.addEventListener('pointerdown', (e) => { if (e.target.closest('a,button')) { return; } m.activo = true; m.x0 = e.clientX; m.movido = 0; });
  addEventListener('pointermove', (e) => { if (e.pointerType === 'mouse') { m.mx = e.clientX / innerWidth - 0.5; m.my = e.clientY / innerHeight - 0.5; } if (!m.activo) { return; } const d = e.clientX - m.x0; m.x0 = e.clientX; m.movido += Math.abs(d); m.meta = clamp(m.meta - d * 0.005, -0.9, 0.9); });
  addEventListener('pointerup', () => { if (!m.activo) { return; } m.activo = false; m.meta = 0; if (m.movido < 6) { m.salto = 1; } }); addEventListener('pointercancel', () => { m.activo = false; m.meta = 0; });
  const medir = () => {
    const w = caja.clientWidth, h = caja.clientHeight; if (!w || !h) { return; } renderer.setSize(w, h, false); camera.aspect = w / h; camera.fov = w < h ? 46 : 34; camera.updateProjectionMatrix(); pFin.uniforms.asp.value = w / h;
    const W = Math.round(w * nitidez), H = Math.round(h * nitidez), n = (k) => [Math.max(2, W >> k), Math.max(2, H >> k)]; toma0.setSize(W, H); brillos.forEach((r, i) => r.setSize(...n(i + 1))); medio.forEach((r, i) => r.setSize(...n(i + 1)));
  };
  new ResizeObserver(medir).observe(caja); medir();

  const foco = new THREE.Vector3(), ojo = new THREE.Vector3(), aux = new THREE.Vector3(), aux2 = new THREE.Vector3(), mundo = new THREE.Vector3(), eje = arriba, aux3 = new THREE.Color(), _iz = new THREE.Vector3(), izq0 = (t) => _iz.copy(t).cross(eje).normalize(), oR = new THREE.Object3D();
  const rot = (o, x, k) => { o.rotation.x = lerp(o.rotation.x, x, k); };
  const D = ['#EDF1F1', '#F2C6A0', '#14161F'].map(COL), Z = ['#9CC4DE', '#8E88A8', '#05060B'].map(COL), apagada = COL('#A9BAC2'), encendida = COL('#FFC873').multiplyScalar(1.75);
  const cu = new THREE.Vector3(), di = new THREE.Vector3(), co = new THREE.Vector3(), po = new THREE.Vector3(), ex = new THREE.Vector3(), ey = new THREE.Vector3(), ez = new THREE.Vector3(), mt = new THREE.Matrix4(), qt = new THREE.Quaternion();
  // Lleva la mano a un punto (en coordenadas del torso) doblando el codo hacia `polo`
  function alcanza(h, c, meta, px, py, pz, k) {
    di.copy(meta).sub(h.position); const d = clamp(di.length(), 0.08, L1 + L2 - 0.004); di.normalize(); const a = (L1 * L1 - L2 * L2 + d * d) / (2 * d), s = Math.sqrt(Math.max(0, L1 * L1 - a * a)); po.set(px, py, pz).addScaledVector(di, -po.dot(di)).normalize();
    co.copy(di).multiplyScalar(a).addScaledVector(po, s); cu.copy(di).multiplyScalar(d).sub(co).normalize(); ey.copy(co).normalize(); const giro = Math.acos(clamp(ey.dot(cu), -1, 1)); ez.copy(cu).addScaledVector(ey, -cu.dot(ey)).normalize(); ey.negate(); ex.crossVectors(ey, ez); mt.makeBasis(ex, ey, ez); qt.setFromRotationMatrix(mt); h.quaternion.slerp(qt, k); c.rotation.set(lerp(c.rotation.x, -giro, k), 0, 0);
  }
  const mI = new THREE.Vector3(), mD = new THREE.Vector3(), aTorso = (v) => B.torso.worldToLocal(v);
  let velocidad = 0, dentro = false;

  function pintar(dt, seg) {
    const marco = sec.getBoundingClientRect(), alto0 = fijo.clientHeight, meta = clamp(-marco.top / (marco.height - alto0), 0, 1), al = camera.aspect < 1;
    const llega = tramo(-marco.top / alto0, -0.9, 0), sale = tramo(marco.bottom / alto0, 0.25, 1), cc = 1 - sale;           // al final la escena se recoge en una ventana
    fijo.style.clipPath = cc > 0.001 ? `inset(${(cc * 16).toFixed(2)}% ${(cc * (movil ? 9 : 24)).toFixed(2)}% round ${(cc * 30).toFixed(1)}px)` : 'none'; fijo.style.setProperty('--rt-velo', (0.75 * cc).toFixed(3));
    const antes0 = avance; avance += (meta - avance) * Math.min(1, dt * 7); if (Math.abs(meta - avance) < 0.0002) { avance = meta; } velocidad = lerp(velocidad, clamp(Math.abs(avance - antes0) / Math.max(dt, 0.004) * 22, 0, 1), Math.min(1, dt * 6));
    const p = clamp((avance - 0.1) / 0.62, 0, 1), alPortal = tramo(avance, 0.79, 0.86), alPatio = tramo(avance, 0.9, 0.97), final = tramo(avance, 0.965, 0.995), k = Math.min(1, dt * 12);
    m.giro += (m.meta - m.giro) * Math.min(1, dt * 5); m.salto = Math.max(0, m.salto - dt * 2.2); m.px += (m.mx - m.px) * Math.min(1, dt * 3); m.py += (m.my - m.py) * Math.min(1, dt * 3);
    const sube = tramo(avance, 0.05, 0.19); crecen.forEach((o, i) => { o.scale.y = Math.max(0.001, i < 5 ? sube : sube * sube); });

    // Hora del día
    const tarde = tramo(p, 0.14, 0.38), noche = tramo(p, 0.42, 0.66), n = tramo(p, 0.22, 0.64);
    aire.hor.value.copy(D[0]).lerp(D[1], tarde).lerp(D[2], noche); aire.alto.value.copy(Z[0]).lerp(Z[1], tarde).lerp(Z[2], noche); aire.fs.value = tarde * (1 - tramo(p, 0.46, 0.6)); aire.est.value = noche; scene.fog.color.copy(aire.hor.value);
    hemi.intensity = lerp(0.62, 0.34, n); scene.environmentIntensity = lerp(0.34, 0.13, n); sol.intensity = lerp(2.05, 0.5, n); sol.color.set('#FFF6E8').lerp(aux3.set('#FF9A55'), tarde * (1 - noche)).lerp(aux3.set('#7F97D6'), noche);
    const prende = tramo(p, 0.28, 0.52); mVentana.color.copy(apagada).lerp(encendida, prende); mCasaV.color.copy(mVentana.color); mFoco.color.set('#E9E5DC').lerp(aux3.copy(encendida).multiplyScalar(1.5), prende); mVidrio.color.set('#8FA6B2').lerp(aux3.set('#1D2430'), n);
    mHaz.uniforms.f.value = 0.5 * tramo(p, 0.3, 0.52) * (1 - tramo(p, 0.67, 0.71)); faro.intensity = 9 * tramo(p, 0.32, 0.56); mFaro.color.set('#FFF3D6').multiplyScalar(lerp(1, 3, prende)); mTras.color.set('#C22A18').multiplyScalar(lerp(1, 3.2, prende)); mPoste.color.setScalar(lerp(0.92, 1.25, prende)); mNube.opacity = 0.94 * (1 - tramo(p, 0.3, 0.42)); cumulos.visible = mNube.opacity > 0.01; cumulos.position.x = Math.sin(seg * 0.05) * 1.5;

    // La moto sobre la vía
    const s = lerp(S0, S1, clamp((p - 0.03) / 0.65, 0, 1) ** 1.05), t = ruta.getTangentAt(s), hop = Math.sin(m.salto * Math.PI) * 0.5 * (p < 0.68 ? 1 : 0); ruta.getPointAt(s, aux);
    const orilla = lerp(0.95, -0.95, tramo(p, 0.62, 0.68)), izq = aux2.copy(t).cross(eje).normalize(); moto.position.set(aux.x + izq.x * orilla, 0.03 + hop + Math.sin(s * 900) * 0.008 * velocidad, aux.z + izq.z * orilla); moto.rotation.y = Math.atan2(t.x, t.z);
    const curva = ruta.getTangentAt(Math.min(s + 0.015, 1)).cross(t).y; moto.rotation.z = clamp(curva * 1.7, -0.27, 0.27) * (1 - tramo(p, 0.62, 0.68)); moto.rotation.x = -hop * 0.5; ruedas.forEach((r) => { r.rotation.x = s * 420; }); tPoste.offset.y = -seg * 0.35;
    for (let i = 0; i < 12; i++) { const e = ((i + (s * 260) % 1) / 12), q = Math.max(0, s - e * 0.022), c = ruta.getPointAt(q); oP.position.set(c.x + izq.x * orilla + Math.sin(i * 3.1) * 0.18 * e, 0.12 + e * 0.38, c.z + izq.z * orilla + Math.cos(i * 2.3) * 0.18 * e); oP.scale.setScalar(Math.max(0.0001, (0.05 + e * 0.2) * (1 - e) * 1.6 * velocidad)); oP.updateMatrix(); polvo.setMatrixAt(i, oP.matrix); } polvo.instanceMatrix.needsUpdate = true; polvo.visible = velocidad > 0.03 && p > 0.03 && p < 0.68; polvo.material.color.copy(aire.hor.value).multiplyScalar(0.92);

    // La silla se muda como una pieza de la maqueta: sala → portal → patio, rodeando la esquina de la casa
    silla.position.lerpVectors(SALA, PORTAL, alPortal).lerp(PATIO, alPatio); silla.position.y += Math.sin(alPortal * Math.PI) * 1.1 + Math.sin(alPatio * Math.PI) * 0.9; const rodea = Math.sin(alPatio * Math.PI) * 2.1; silla.position.x += rodea; silla.position.z += rodea;
    silla.rotation.y = alPortal * -0.35 - alPatio * 0.35; silla.rotation.z = Math.sin(alPortal * Math.PI * 2) * 0.09 - Math.sin(alPatio * Math.PI * 2) * 0.09; silla.updateMatrixWorld(true); const cierra = tramo(avance, 0.838, 0.88);

    // El corte: cada rizo se suelta cuando le toca y cae al piso
    const q = clamp((avance - 0.655) / 0.115, 0, 1.12); rizos.visible = avance > 0.5 && avance < 0.79; if (rizos.visible) { datos.forEach((r, i) => { const e = clamp((q - r.u) / 0.17, 0, 1), y = Math.max(-1.5, r.y - e * e * 2.1), en = y <= -1.49; oR.position.set(r.x * (1 + Math.sqrt(e) * (1.1 + r.d * 2)) + (r.z > 0 ? (r.x < 0 ? -1 : 1) * Math.sqrt(e) * 0.24 : 0), y, r.z * (1 + Math.sqrt(e) * (1.1 + r.d * 2))); oR.rotation.set(e * r.g, e * r.g * 0.7, 0); const z = r.t * (1 - e * 0.35) * (1 - tramo(avance, 0.772, 0.79)); oR.scale.set(z, en ? z * 0.4 : z, z); oR.updateMatrix(); rizos.setMatrixAt(i, oR.matrix); }); rizos.instanceMatrix.needsUpdate = true; }
    const cerca0 = p > 0.76; if (cerca0 !== dentro) { dentro = cerca0; crecen.forEach((o) => { if (o.isInstancedMesh && o.userData.s === undefined) { o.userData.s = o.castShadow; } if (o.isInstancedMesh) { o.castShadow = o.userData.s && !dentro; } }); }        // ya en la casa, la ciudad no necesita sombra

    // El barbero: maneja → camina a la puerta → corta
    const camina = clamp((p - 0.69) / 0.13, 0, 1), parpadea = (o, f) => { const x = (seg * 0.27 + f) % 1; o.scale.y = x > 0.965 ? 0.12 : 1; };
    parpadea(B.ojos, 0.1); parpadea(C.ojos, 0.55); gorra.visible = camina > 0.02; maquina.visible = peine.visible = camina >= 1; if (camina > 0.02) { if (cascoM.parent !== moto) { moto.add(cascoM); cascoM.position.set(0, 1.0, -0.2); cascoM.rotation.set(-0.15, 0.3, 0); } } else if (cascoM.parent !== B.cabeza) { B.cabeza.add(cascoM); cascoM.position.set(0, 0.02, 0); cascoM.rotation.set(0, 0, 0); }
    if (camina <= 0) {
      moto.updateMatrixWorld(); barbero.position.set(0, 0.05, -0.2).applyMatrix4(moto.matrixWorld); barbero.quaternion.copy(moto.quaternion); B.torso.rotation.set(0.24 + velocidad * 0.08, 0, 0); B.cabeza.rotation.set(-0.2 - velocidad * 0.06, clamp(curva * 1.4, -0.35, 0.35), 0);
      rot(B.pi, -1.28, k); rot(B.pd, -1.28, k); rot(B.ri, 1.36, k); rot(B.rd, 1.36, k); barbero.updateMatrixWorld(true); mI.set(-0.28, 1.22, 0.33).applyMatrix4(moto.matrixWorld); mD.set(0.28, 1.22, 0.33).applyMatrix4(moto.matrixWorld); aTorso(mI); aTorso(mD); alcanza(B.bi, B.ci, mI, -0.7, -1, -0.2, 1); alcanza(B.bd, B.cd, mD, 0.7, -1, -0.2, 1);
    } else {
      const A = aux.set(moto.position.x - 0.9, 0.02, moto.position.z), P = aux2.set(CASA.x + 3.2, 0.15, CASA.z), F = mundo.set(0.1, 0, -0.66).applyAxisAngle(eje, silla.rotation.y).add(silla.position).add(CASA), c2 = camina * 1.6; if (c2 < 1) { barbero.position.lerpVectors(A, P, c2); } else { barbero.position.lerpVectors(P, F, (c2 - 1) / 0.6); }
      const corta = camina >= 1, giro = camina < 1 ? Math.atan2((c2 < 1 ? P.x - A.x : F.x - P.x), (c2 < 1 ? P.z - A.z : F.z - P.z)) : silla.rotation.y + final * 1.5, dif = ((giro - barbero.rotation.y + Math.PI * 5) % (Math.PI * 2)) - Math.PI; barbero.rotation.set(0, barbero.rotation.y + dif * k, 0);
      const paso = corta ? 0 : Math.sin(camina * 58) * 0.6; barbero.position.y += Math.abs(paso) * 0.04; rot(B.pi, paso, k); rot(B.pd, -paso, k); rot(B.ri, Math.max(0, -paso), k); rot(B.rd, Math.max(0, paso), k); B.torso.rotation.set(corta ? 0.07 * (1 - final) : 0.04, paso * 0.12, 0); B.cabeza.rotation.set(corta ? 0.16 * (1 - final) + Math.sin(seg * 0.9) * 0.03 : 0, corta ? -0.12 + Math.sin(seg * 0.6) * 0.12 : 0, 0);
      barbero.updateMatrixWorld(true);
      if (corta) {
        // La máquina recorre la cabeza del lado del barbero; el peine la acompaña. Al final se despide.
        const cab = C.cabeza.getWorldPosition(co.set(0, 0, 0)).clone(), a = Math.sin(seg * 0.8) * 0.9 + 0.2, y = 0.2 + Math.sin(seg * 1.7) * 0.07; mD.set(cab.x, cab.y, cab.z); mI.copy(mD); ex.set(Math.sin(barbero.rotation.y), 0, Math.cos(barbero.rotation.y)); ez.set(ex.z, 0, -ex.x);
        const fx = ex.clone(), fz = ez.clone(); mD.addScaledVector(fx, -0.3 * Math.cos(a)).addScaledVector(fz, -0.27 * Math.sin(a) - 0.06); mD.y += y + 0.1; mI.addScaledVector(fx, -0.24).addScaledVector(fz, 0.2 + Math.sin(seg * 0.8 + 1) * 0.05); mI.y += 0.22 + Math.sin(seg * 1.1) * 0.04; aTorso(mD); aTorso(mI);
        cu.set(0.42, 0.72 + Math.sin(seg * 5) * 0.03, 0.12 + Math.cos(seg * 5) * 0.05); mD.lerp(cu, final); cu.set(-0.3, 0.02, 0.14); mI.lerp(cu, final); alcanza(B.bd, B.cd, mD, 0.8, -0.9, 0, k); alcanza(B.bi, B.ci, mI, -0.8, -0.9, 0, k);
      } else { mI.set(-0.27, 0.0, 0.05 - paso * 0.3); mD.set(0.27, 0.0, 0.05 + paso * 0.3); alcanza(B.bi, B.ci, mI, -0.3, 0, -1, k); alcanza(B.bd, B.cd, mD, 0.3, 0, -1, k); }
    }
    C.cabeza.rotation.set(0.05 + Math.sin(seg * 0.7) * 0.02 - final * 0.1, Math.sin(seg * 0.43) * 0.05 + final * 0.25, 0); C.boca.scale.set(lerp(0.75, 1.15, tramo(q, 0.8, 1.05)), lerp(0.25, 0.85, tramo(q, 0.8, 1.05)), 1); C.cejas.position.y = tramo(q, 0.8, 1.05) * 0.008;

    // La casa se abre como una maqueta
    puerta.rotation.y = -1.9 * tramo(p, 0.71, 0.76); const abre = tramo(p, 0.78, 0.88) * (1 - cierra); techo.position.y = abre * 9; techo.rotation.z = abre * 0.25; techo.visible = abre < 0.98; fachada.position.y = -2.85 * tramo(p, 0.81, 0.89) * (1 - cierra); fachada.visible = fachada.position.y > -2.84;
    pergola.position.y = 9 * (1 - Math.max(1 - tramo(p, 0.78, 0.88), tramo(avance, 0.82, 0.88))); pergola.visible = pergola.position.y < 8.8; luzCasa.intensity = 6.5 * tramo(p, 0.58, 0.76) * (1 - 0.7 * cierra); luzFuera.intensity = 4.5 * alPortal; luzFuera.position.copy(silla.position); luzFuera.position.y = 2.5; luzFuera.position.x += 1.1; luzFuera.position.z += 0.9;
    cenital.intensity = 26 * tramo(p, 0.8, 0.92); cenital.target.position.copy(silla.position).add(CASA); cenital.target.position.y += 0.6; cenital.position.copy(cenital.target.position); cenital.position.x += 1.5; cenital.position.y += 4.6; cenital.position.z += 1.3; cenital.shadow.autoUpdate = p > 0.76;
    bichos.visible = alPatio > 0.02; if (bichos.visible) { for (let i = 0; i < 16; i++) { oR.position.set(-3 + (i * 1.37) % 6.4 + Math.sin(seg * 0.5 + i) * 0.3, 0.5 + (i * 0.61) % 1.7 + Math.sin(seg * 0.8 + i * 2) * 0.2, 5 + (i * 2.13) % 5.2 + Math.cos(seg * 0.4 + i * 3) * 0.3); oR.rotation.set(0, 0, 0); oR.scale.setScalar(Math.max(0.001, alPatio * Math.max(0, Math.sin(seg * 1.3 + i * 1.9)))); oR.updateMatrix(); bichos.setMatrixAt(i, oR.matrix); } bichos.instanceMatrix.needsUpdate = true; }

    // Cámara: sigue a la moto y termina junto a la silla
    const [dist, alto, grados] = toma(p), ang = grados * Math.PI / 180, atras = dist * Math.cos(ang), lado = -dist * Math.sin(ang), z = tramo(p, 0.66, 0.84), cerca = tramo(p, 0.85, 0.99), alarga = al ? 1.18 : 1;
    const delante = 3 * Math.max(0, Math.cos(ang)); foco.set(moto.position.x + t.x * delante, lerp(1.2, 1.9, Math.max(0, Math.cos(ang))), moto.position.z + t.z * delante); ojo.set(foco.x - t.x * atras * alarga - izq0(t).x * lado * alarga, alto * alarga, foco.z - t.z * atras * alarga - izq0(t).z * lado * alarga);
    const lc = (al ? 1.25 : 1) * lerp(1, 0.4, cerca); aux.set(CASA.x + 11.5 * lc, lerp(6.6, 3.05, cerca) * (al ? 1.1 : 1), CASA.z + 6.5 * lc); ojo.lerp(aux, z); aux.set(CASA.x + 0.1, lerp(1.5, 1.32, cerca), CASA.z + 0.25); foco.lerp(aux, z);
    const v = al ? 1.3 : 1; aux.set(CASA.x + PORTAL.x + 5.6 * v, 2.4 * v, CASA.z + PORTAL.z + 2.3 * v); ojo.lerp(aux, alPortal); aux.set(CASA.x + PATIO.x + 4.9 * v, 2.9 * v, CASA.z + PATIO.z + 5 * v); ojo.lerp(aux, alPatio); aux.copy(silla.position).add(CASA); aux.y += 1.2; foco.lerp(aux, tramo(alPortal, 0, 0.35)); ojo.y += Math.sin(alPortal * Math.PI) * 0.8 + Math.sin(alPatio * Math.PI) * 1.2;
    ojo.sub(foco).applyAxisAngle(eje, m.giro - m.px * 0.12 + Math.sin(seg * 0.35) * 0.02).add(foco); camera.position.copy(ojo); camera.lookAt(foco); const corre = tramo(avance, 0.1, 0.16);
    camera.setViewOffset(1000, 1000 / camera.aspect, camera.aspect > 1.2 ? -130 : 0, al ? -70 * corre : 0, 1000, 1000 / camera.aspect); camera.updateMatrixWorld(); boveda.position.copy(camera.position);
    // La sombra avanza a saltos de un punto exacto de su mapa: así los bordes no tiemblan al mover la cámara
    aux.copy(foco).applyQuaternion(giroSolInv); aux.x = Math.round(aux.x / puntoSol) * puntoSol; aux.y = Math.round(aux.y / puntoSol) * puntoSol; aux.applyQuaternion(giroSol); sol.target.position.copy(aux); sol.position.copy(aux).add(haciaSol);

    // El teléfono, siempre delante de la cámara; al avanzar, la cámara lo atraviesa
    tel.visible = avance < 0.165; if (tel.visible) {
      const e = clamp((avance - 0.066) / 0.075, 0, 1), D0 = al ? 17 : 17.5, d = D0 * Math.pow(1.05 / D0, e * e * (1.6 - 0.6 * e)), g = 1 - tramo(avance, 0.02, 0.075); tel.position.set(0, (al ? -1.5 : -0.1) * (1 - tramo(avance, 0.05, 0.1)) - (1 - llega) * 5 + Math.sin(seg * 0.9) * 0.07 * g, -d).applyMatrix4(camera.matrixWorld);
      tel.quaternion.copy(camera.quaternion).multiply(qt.setFromEuler(new THREE.Euler(g * 0.07 + m.py * 0.18 * g, (-0.42 + (1 - llega) * -0.5) * g + (m.px * 0.5 - m.giro) * g, g * 0.03)));
      const est = avance < 0.021 ? 0 : avance < 0.044 ? 1 : 2, toca = Math.max(tramo(avance, 0.019, 0.026) * (avance < 0.028), tramo(avance, 0.042, 0.049) * (avance < 0.052)); mPant.uniforms.t.value = vistas[est]; mPant.uniforms.r.value = 5.4 * tramo(avance, 0.057, 0.1); isla.visible = mPant.uniforms.r.value < 3.2;
      const Y = (y) => (0.5 - y / 1552) * ph, X = (x) => (x / 720 - 0.5) * pw, a1 = tramo(avance, 0.004, 0.018), a2 = tramo(avance, 0.028, 0.041); dedo.position.x = lerp(lerp(1.4, X(568), a1), X(360), a2); dedo.position.y = lerp(lerp(-3.4, Y(826), a1), Y(1243), a2); dedo.material.uniforms.f.value = toca; dedo.material.uniforms.o.value = tramo(avance, 0.002, 0.008) * (1 - tramo(avance, 0.049, 0.055));
    }
    // Texto: uno a la vez, con el color que se lee sobre ese cielo
    const claro = avance > 0.125 && p < 0.27; fijo.style.setProperty('--rt-tinta', claro ? '#141312' : '#FFFFFF'); fijo.style.setProperty('--rt-halo', claro ? 'rgba(237,237,236,.75)' : 'rgba(12,11,10,.6)'); textos.forEach((x) => { x.classList.toggle('is-ver', avance >= +x.dataset.de && avance < +x.dataset.a); }); if (boton) { boton.classList.toggle('is-ver', avance > 0.955); }
    pFin.uniforms.mini.value = (tel.visible ? tramo(avance, 0.12, 0.165) : 1) * lerp(0.85, 0.4, z); pFin.uniforms.vi.value = lerp(0.12, 0.42, n);
    renderer.setRenderTarget(toma0); renderer.clear(); if (!(tel.visible && mPant.uniforms.r.value < 0.001)) { renderer.render(scene, camera); } if (tel.visible) { renderer.clearDepth(); renderer.render(escena2, camera); } revelar(seg);
  }

  // Solo trabaja mientras está en pantalla; si el equipo no da, baja la nitidez antes que la fluidez
  let visible = false, raf = 0, antes = 0, lentos = 0;
  const bucle = (ahora) => { const crudo = ahora - antes, dt = Math.min(crudo / 1000, 0.05); antes = ahora; pintar(dt, ahora / 1000);
    lentos = clamp(lentos + (crudo > 26 && crudo < 200 ? 1 : -0.5), 0, 40); if (lentos >= 40 && nitidez > 0.9) { nitidez = Math.max(0.85, nitidez * 0.8); renderer.setPixelRatio(nitidez); medir(); lentos = 0; } raf = requestAnimationFrame(bucle); };
  const mover = () => { if (visible && !document.hidden && !raf) { antes = performance.now(); raf = requestAnimationFrame(bucle); } else if ((!visible || document.hidden) && raf) { cancelAnimationFrame(raf); raf = 0; } };
  new IntersectionObserver(([e]) => { visible = e.isIntersecting; mover(); }, { rootMargin: '10% 0px' }).observe(sec); document.addEventListener('visibilitychange', mover);
  // Todo se sube a la tarjeta ahora, para que nada dé un tirón a mitad del recorrido
  vistas.forEach((v) => renderer.initTexture(v)); const ocultos = [], recorte = []; [scene, escena2].forEach((e) => e.traverse((o) => { if (!o.visible) { ocultos.push(o); o.visible = true; } if (o.isMesh && o.frustumCulled) { recorte.push(o); o.frustumCulled = false; } }));
  renderer.setRenderTarget(toma0); renderer.render(scene, camera); renderer.render(escena2, camera); ocultos.forEach((o) => { o.visible = false; }); recorte.forEach((o) => { o.frustumCulled = true; });
  sec.dataset.dibujos = '0'; pintar(1, 0); renderer.setRenderTarget(toma0); renderer.render(scene, camera); sec.dataset.dibujos = renderer.info.render.calls + '/' + renderer.info.render.triangles; renderer.setRenderTarget(null); revelar(0); sec.classList.add('is-lista');
}
