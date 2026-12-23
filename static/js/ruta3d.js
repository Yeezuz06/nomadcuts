/* NomadCuts · la ruta: una maqueta 3D que avanza con el scroll. El barbero cruza la ciudad en moto mientras anochece,
   llega a la casa, el techo se levanta y corta adentro. Todo es geometría propia, sin modelos descargados.
   Sin WebGL o con «reducir movimiento», la sección queda como fotos y texto (ver .rt en portada.css). */
import * as THREE from 'three';

const sec = document.querySelector('[data-ruta]');
const reducido = matchMedia('(prefers-reduced-motion: reduce)').matches;
const lerp = THREE.MathUtils.lerp, clamp = THREE.MathUtils.clamp;
const tramo = (p, a, b) => { const t = clamp((p - a) / (b - a), 0, 1);  // también sirve al revés (a > b)
  return t * t * (3 - 2 * t); };
const hayWebgl = () => { try { const c = document.createElement('canvas'); return !!(c.getContext('webgl2') || c.getContext('webgl')); } catch (e) { return false; } };

// La altura se fija antes de construir la escena: así los enlaces a la reserva caen en su sitio.
if (sec && !reducido && hayWebgl()) {
  sec.classList.add('is-on');
  const arrancar = () => { try { iniciar(sec); } catch (e) { sec.classList.remove('is-on'); console.warn('Ruta 3D no disponible:', e); } };
  const io = new IntersectionObserver(([e]) => { if (e.isIntersecting) { io.disconnect(); arrancar(); } }, { rootMargin: '100% 0px' });
  io.observe(sec);
}

function iniciar(sec) {
  const caja = sec.querySelector('.rt-lienzo'), fijo = sec.querySelector('.rt-fijo');
  const textos = [...sec.querySelectorAll('.rt-texto')], pista = sec.querySelector('.rt-toca');
  const sectores = [...sec.querySelectorAll('[data-sectores] li')].map((l) => l.textContent.trim()).slice(0, 4);
  const movil = matchMedia('(max-width: 760px)').matches;

  const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' });
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, movil ? 1.6 : 1.75));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  caja.appendChild(renderer.domElement);

  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(34, 1, 0.1, 160);
  const DIA = new THREE.Color('#EDEDEC'), TARDE = new THREE.Color('#E6C3A4'), NOCHE = new THREE.Color('#0C0B0A');
  const cielo = new THREE.Color().copy(DIA);
  scene.background = cielo;
  scene.fog = new THREE.Fog(cielo, 30, 92);

  // Azar repetible: la ciudad es siempre la misma
  let semilla = 11;
  const azar = () => { semilla = (semilla * 16807) % 2147483647; return semilla / 2147483647; };

  const mate = (color, extra) => new THREE.MeshStandardMaterial({ color, roughness: 0.85, metalness: 0, ...extra });
  const M = {
    papel: mate('#F4F2EE'), via: mate('#3A3835'), negro: mate('#171615', { roughness: 0.4 }), tela: mate('#22201E'),
    oro: new THREE.MeshStandardMaterial({ color: '#D2A84E', roughness: 0.32, metalness: 0.35, emissive: '#3a2a08' }),
    piel: mate('#A8714B'), piel2: mate('#8A5A3C'), pelo: mate('#15110F', { roughness: 1 }), blanco: mate('#FFFFFF'),
    madera: mate('#8F6F50'), verde: mate('#8E9C86'), luz: new THREE.MeshBasicMaterial({ color: '#FFE3A6' }),
  };
  const malla = (geo, mat, x = 0, y = 0, z = 0, padre) => {
    const m = new THREE.Mesh(geo, mat); m.position.set(x, y, z); m.castShadow = m.receiveShadow = true; if (padre) { padre.add(m); } return m;
  };
  const caja3 = (w, h, d) => new THREE.BoxGeometry(w, h, d), cil = (a, b, h, n = 20) => new THREE.CylinderGeometry(a, b, h, n);
  const bola = (r) => new THREE.SphereGeometry(r, 24, 16), caps = (r, l) => new THREE.CapsuleGeometry(r, l, 6, 14);

  // ── Luces ──
  const hemi = new THREE.HemisphereLight(0xffffff, 0xd9d3c9, 1.9);
  const sol = new THREE.DirectionalLight(0xffffff, 2.2);
  sol.castShadow = true; sol.shadow.mapSize.set(movil ? 1024 : 2048, movil ? 1024 : 2048);
  Object.assign(sol.shadow.camera, { left: -22, right: 22, top: 22, bottom: -22, near: 1, far: 70 });
  sol.shadow.normalBias = 0.05; sol.shadow.radius = 4;
  scene.add(hemi, sol, sol.target);

  // ── Suelo y vía ──
  const suelo = malla(new THREE.PlaneGeometry(260, 260), M.papel, 0, -0.02, -48, scene); suelo.rotation.x = -Math.PI / 2; suelo.castShadow = false;
  const V = (x, z) => new THREE.Vector3(x, 0, z);
  const ruta = new THREE.CatmullRomCurve3([V(0, 12), V(0, 0), V(3, -14), V(-5, -28), V(-4, -43), V(7, -56), V(8, -71), V(0, -84), V(-1, -96), V(-1, -112), V(6, -130)], false, 'centripetal');
  const S0 = 0.085, S1 = 0.78;                                   // tramo que recorre la moto
  const N = 260, pos = [], idx = [], arriba = new THREE.Vector3(0, 1, 0);
  for (let i = 0; i <= N; i++) {
    const c = ruta.getPointAt(i / N), l = ruta.getTangentAt(i / N).cross(arriba).normalize();
    pos.push(c.x - l.x * 1.7, 0.01, c.z - l.z * 1.7, c.x + l.x * 1.7, 0.01, c.z + l.z * 1.7);
    if (i < N) { const k = i * 2; idx.push(k, k + 1, k + 2, k + 1, k + 3, k + 2); }
  }
  const gv = new THREE.BufferGeometry(); gv.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); gv.setIndex(idx); gv.computeVertexNormals();
  M.via.side = THREE.DoubleSide; const via = malla(gv, M.via, 0, 0, 0, scene); via.castShadow = false;
  const fila = (geo, mat, lista, sombra = true) => {              // muchas copias en un solo dibujo
    const im = new THREE.InstancedMesh(geo, mat, lista.length), o = new THREE.Object3D();
    lista.forEach((q, i) => { o.position.set(q.x, q.y, q.z); o.rotation.set(0, q.r || 0, 0); o.scale.set(q.a || 1, q.h || 1, q.f || 1); o.updateMatrix(); im.setMatrixAt(i, o.matrix); });
    im.castShadow = sombra; im.receiveShadow = true; im.frustumCulled = false; scene.add(im); return im;
  };
  const rayas = [];
  for (let i = 2; i < 86; i++) { const c = ruta.getPointAt(i / 88), t = ruta.getTangentAt(i / 88); rayas.push({ x: c.x, y: 0.03, z: c.z, r: Math.atan2(t.x, t.z) }); }
  fila(caja3(0.09, 0.02, 0.75), mate('#F1EFEA'), rayas, false);

  // ── Ciudad: torres al salir, casas al acercarse ──
  const CASA = V(-9.2, -96), muestras = ruta.getSpacedPoints(160);
  const lejos = (x, z) => Math.min(...muestras.map((m) => Math.hypot(m.x - x, m.z - z)));
  // Por la derecha de la vía, a mitad de camino, gira la cámara: ahí no se construye
  const estorba = (x, z) => { if (z > -26 || z < -78) { return false; } let k = 0, d = 1e9; muestras.forEach((m, i) => { const q = Math.hypot(m.x - x, m.z - z); if (q < d) { d = q; k = i; } }); return d < 12 && x > muestras[k].x; };
  const libre = (x, z) => !(x > -17 && x < 12 && z > -107 && z < -85);
  const torres = [], bajas = [], techos = [], ventanas = [], troncos = [], copas = [];
  for (let gz = 14; gz > -128; gz -= 5.2) {
    for (let gx = -36; gx <= 36; gx += 5.2) {
      const x = gx + (azar() - 0.5) * 1.6, z = gz + (azar() - 0.5) * 1.6, d = lejos(x, z), barrio = tramo(-z, 30, 62), q = azar();
      if (d < 4.4 || !libre(x, z) || estorba(x, z) || q < 0.1) { continue; }
      if (d < 6.4 && q < 0.42) { troncos.push({ x, y: 0.7, z }); copas.push({ x, y: 1.9, z, a: 0.8 + azar() * 0.5, h: 0.9 + azar() * 0.5, f: 0.8 + azar() * 0.5 }); continue; }
      if (azar() > barrio) {
        const h = 3 + azar() * azar() * 13 * (1 - barrio * 0.6) + (d > 12 ? 3 : 0), a = 2.5 + azar() * 1.2, f = 2.5 + azar() * 1.2;
        torres.push({ x, y: h / 2, z, a, h, f });
        for (let y = 1.1; y < h - 0.6; y += 1.05) {
          for (const lado of [-0.27, 0.27]) {
            if (azar() < 0.45) { ventanas.push({ x: x + lado * a, y, z: z + f / 2 + 0.02, a: 0.55, h: 0.5 }); }
            if (azar() < 0.45) { ventanas.push({ x: x + Math.sign(-x || 1) * (a / 2 + 0.02), y, z: z + lado * f, r: Math.PI / 2, a: 0.55, h: 0.5 }); }
          }
        }
      } else {
        const r = azar() < 0.5 ? 0 : Math.PI / 2;
        bajas.push({ x, y: 0.95, z, a: 3.2, h: 1.9, f: 3 }); techos.push({ x, y: 1.9, z, r });
        ventanas.push({ x: x - 0.75, y: 1, z: z + 1.52, a: 0.6, h: 0.6 }, { x: x + 0.75, y: 1, z: z + 1.52, a: 0.6, h: 0.6 }, { x: x + Math.sign(-x || 1) * 1.62, y: 1, z, r: Math.PI / 2, a: 0.7, h: 0.6 });
      }
    }
  }
  fila(caja3(1, 1, 1), M.papel, torres); fila(caja3(1, 1, 1), M.papel, bajas);
  const perfil = new THREE.Shape(); perfil.moveTo(-1.85, 0); perfil.lineTo(0, 1.15); perfil.lineTo(1.85, 0); perfil.closePath();
  const gTecho = new THREE.ExtrudeGeometry(perfil, { depth: 3.6, bevelEnabled: false }); gTecho.translate(0, 0, -1.8);
  fila(gTecho, mate('#E2DDD4'), techos);
  fila(cil(0.09, 0.13, 1.5, 8), M.madera, troncos); fila(new THREE.IcosahedronGeometry(0.95, 1), M.verde, copas);
  const mVentana = new THREE.MeshBasicMaterial({ color: '#D9D6D0' }); fila(caja3(1, 1, 0.03), mVentana, ventanas, false);

  // La torre en espiral del centro de Panamá
  for (let i = 0; i < 26; i++) { const m = malla(caja3(3.1 - i * 0.045, 0.62, 3.1 - i * 0.045), M.papel, -11, 0.31 + i * 0.64, -19, scene); m.rotation.y = i * 0.15; }

  // ── Faroles ──
  const postes = [], focos = [];
  for (let i = 5; i < 60; i += 4) {
    const u = i / 64, c = ruta.getPointAt(u), l = ruta.getTangentAt(u).cross(arriba).normalize(), s = i % 8 === 1 ? 1 : -1;
    postes.push({ x: c.x + l.x * 2.3 * s, y: 1.6, z: c.z + l.z * 2.3 * s }); focos.push({ x: c.x + l.x * 2.3 * s, y: 3.25, z: c.z + l.z * 2.3 * s });
  }
  fila(cil(0.04, 0.06, 3.2, 8), M.negro, postes);
  const mFoco = new THREE.MeshBasicMaterial({ color: '#D9D6D0' }); fila(bola(0.15), mFoco, focos, false);

  // ── Letreros con las zonas que se atienden hoy ──
  const letreros = [], PASO = [0.24, 0.41, 0.8, 0.93];
  sectores.forEach((nombre, i) => {
    const u = lerp(S0, S1, PASO[i]), c = ruta.getPointAt(u), t = ruta.getTangentAt(u);
    const c2 = document.createElement('canvas'); c2.width = 1024; c2.height = 224;
    const g = c2.getContext('2d'); g.fillStyle = '#171615'; g.fillRect(0, 0, 1024, 224); g.strokeStyle = '#D2A84E'; g.lineWidth = 8; g.strokeRect(16, 16, 992, 192);
    g.fillStyle = '#FFFFFF'; g.textAlign = 'center'; g.textBaseline = 'middle';
    let px = 118; do { g.font = `700 ${px}px system-ui, -apple-system, "Segoe UI", sans-serif`; px -= 4; } while (g.measureText(nombre).width > 900);
    g.fillText(nombre, 512, 118);
    const tex = new THREE.CanvasTexture(c2); tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 8;
    const p = new THREE.Group(); p.position.copy(c); p.rotation.y = Math.atan2(-t.x, -t.z); scene.add(p);
    malla(cil(0.07, 0.07, 4.3, 10), M.negro, -2.45, 2.15, 0, p); malla(cil(0.07, 0.07, 4.3, 10), M.negro, 2.45, 2.15, 0, p);
    malla(caja3(5, 0.09, 0.09), M.negro, 0, 4.25, 0, p);
    const cara = new THREE.MeshBasicMaterial({ map: tex });
    p.scale.setScalar(1.12);
    letreros.push({ p, u });
    malla(caja3(4.5, 0.985, 0.08), [M.negro, M.negro, M.negro, M.negro, cara, cara], 0, 3.65, 0, p);
  });

  // ── Personas ──
  function persona({ ropa, piel, gorra }) {
    const g = new THREE.Group(), r = {};
    r.torso = new THREE.Group(); r.torso.position.y = 0.86; g.add(r.torso);
    malla(caps(0.2, 0.36), ropa, 0, 0.3, 0, r.torso).scale.set(1.1, 1, 0.8);
    r.cabeza = new THREE.Group(); r.cabeza.position.y = 0.8; r.torso.add(r.cabeza);
    malla(cil(0.07, 0.08, 0.14), piel, 0, -0.08, 0, r.cabeza);
    malla(bola(0.19), piel, 0, 0.1, 0, r.cabeza).scale.set(0.92, 1.1, 0.98);
    if (gorra) {
      malla(new THREE.SphereGeometry(0.215, 24, 12, 0, 6.3, 0, 1.5), M.negro, 0, 0.13, 0, r.cabeza);
      malla(caja3(0.26, 0.025, 0.2), M.oro, 0, 0.15, 0.24, r.cabeza);
    }
    const miembro = (x, y, padre, mat, l1, l2, a) => {
      const h = new THREE.Group(); h.position.set(x, y, 0); padre.add(h); malla(caps(a, l1), mat, 0, -l1 / 2, 0, h);
      const c = new THREE.Group(); c.position.y = -l1 - a * 0.6; h.add(c); malla(caps(a * 0.86, l2), mat === ropa && padre === r.torso ? piel : mat, 0, -l2 / 2, 0, c);
      return [h, c];
    };
    [r.bi, r.ci] = miembro(-0.27, 0.52, r.torso, ropa, 0.2, 0.22, 0.066); [r.bd, r.cd] = miembro(0.27, 0.52, r.torso, ropa, 0.2, 0.22, 0.066);
    [r.pi, r.ri] = miembro(-0.11, 0.86, g, M.tela, 0.3, 0.3, 0.085); [r.pd, r.rd] = miembro(0.11, 0.86, g, M.tela, 0.3, 0.3, 0.085);
    for (const k of [r.ri, r.rd]) { malla(caja3(0.14, 0.09, 0.27), M.blanco, 0, -0.41, 0.05, k); }
    g.userData = r; return g;
  }
  const barbero = persona({ ropa: M.negro, piel: M.piel, gorra: true }), B = barbero.userData;
  malla(caja3(0.34, 0.5, 0.03), M.oro, 0, 0.14, 0.19, B.torso);           // delantal
  scene.add(barbero);

  // ── Moto con el poste de barbería ──
  const moto = new THREE.Group(); scene.add(moto);
  const ruedas = [-0.62, 0.62].map((z) => { const r = malla(new THREE.TorusGeometry(0.24, 0.085, 12, 28), M.negro, 0, 0.32, z, moto); r.rotation.y = Math.PI / 2; malla(cil(0.13, 0.13, 0.08), M.oro, 0, 0.32, z, moto).rotation.z = Math.PI / 2; return r; });
  malla(caja3(0.34, 0.13, 0.85), M.oro, 0, 0.42, 0, moto); malla(caps(0.19, 0.5), M.oro, 0, 0.62, -0.38, moto).rotation.x = Math.PI / 2;
  malla(caps(0.14, 0.42), M.negro, 0, 0.82, -0.3, moto).rotation.x = Math.PI / 2;
  const frente = malla(caja3(0.4, 0.68, 0.09), M.oro, 0, 0.78, 0.46, moto); frente.rotation.x = -0.3;
  malla(cil(0.025, 0.025, 0.62), M.negro, 0, 1.13, 0.37, moto).rotation.z = Math.PI / 2;
  malla(bola(0.1), M.luz, 0, 1.0, 0.45, moto); malla(caja3(0.46, 0.4, 0.42), M.negro, 0, 1.02, -0.74, moto);
  const lona = document.createElement('canvas'); lona.width = lona.height = 64; const lc = lona.getContext('2d');
  ['#FFFFFF', '#D2A84E', '#FFFFFF', '#171615'].forEach((c, i) => { lc.fillStyle = c; for (let y = -64; y < 128; y++) { lc.fillRect(((y + 64) % 64) + i * 16 - 64, y, 16, 1); lc.fillRect(((y + 64) % 64) + i * 16, y, 16, 1); } });
  const tPoste = new THREE.CanvasTexture(lona); tPoste.colorSpace = THREE.SRGBColorSpace; tPoste.wrapS = tPoste.wrapT = THREE.RepeatWrapping; tPoste.repeat.set(1, 1.6);
  malla(cil(0.085, 0.085, 0.5), new THREE.MeshBasicMaterial({ map: tPoste }), 0.13, 1.5, -0.86, moto);
  malla(cil(0.11, 0.11, 0.06), M.oro, 0.13, 1.25, -0.86, moto); malla(cil(0.11, 0.11, 0.06), M.oro, 0.13, 1.77, -0.86, moto); malla(bola(0.07), M.oro, 0.13, 1.85, -0.86, moto);
  const cg = document.createElement('canvas'); cg.width = 2; cg.height = 64; const gg = cg.getContext('2d'), gr = gg.createLinearGradient(0, 0, 0, 64); gr.addColorStop(0, '#fff'); gr.addColorStop(0.85, '#000'); gg.fillStyle = gr; gg.fillRect(0, 0, 2, 64);
  const mHaz = new THREE.MeshBasicMaterial({ color: '#FFE3A6', alphaMap: new THREE.CanvasTexture(cg), transparent: true, opacity: 0, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide });
  const gHaz = new THREE.ConeGeometry(1.1, 5, 28, 1, true); gHaz.translate(0, -2.5, 0); const haz = new THREE.Mesh(gHaz, mHaz); haz.position.set(0, 1, 0.5); haz.rotation.x = -Math.PI / 2 + 0.12; moto.add(haz);
  const faro = new THREE.PointLight('#FFD9A0', 0, 11, 1.6); faro.position.set(0, 2.6, 1.6); moto.add(faro);

  // ── La casa (frente hacia la vía, +x) ──
  const casa = new THREE.Group(); casa.position.copy(CASA); scene.add(casa);
  const pared = mate('#F2EBDF');
  malla(caja3(7, 0.16, 7.4), M.madera, 0, 0.06, 0, casa);
  malla(caja3(0.16, 2.7, 7.4), pared, -3.42, 1.45, 0, casa); malla(caja3(7, 2.7, 0.16), pared, 0, 1.45, -3.62, casa); malla(caja3(7, 2.7, 0.16), pared, 0, 1.45, 3.62, casa);
  const fachada = new THREE.Group(); casa.add(fachada);
  malla(caja3(0.16, 2.7, 2.9), pared, 3.42, 1.45, -2.25, fachada); malla(caja3(0.16, 2.7, 2.9), pared, 3.42, 1.45, 2.25, fachada); malla(caja3(0.16, 0.5, 1.6), pared, 3.42, 2.55, 0, fachada);
  const mCasaV = new THREE.MeshBasicMaterial({ color: '#D9D6D0' });
  for (const z of [-2.25, 2.25]) { malla(caja3(0.05, 1.1, 1.5), mCasaV, 3.52, 1.55, z, fachada); malla(caja3(0.07, 0.07, 1.6), M.negro, 3.54, 1.55, z, fachada); }
  const puerta = new THREE.Group(); puerta.position.set(3.42, 0.14, -0.8); fachada.add(puerta); malla(caja3(0.09, 2.15, 1.58), M.oro, 0, 1.08, 0.79, puerta); malla(bola(0.06), M.negro, 0.08, 1.05, 1.4, puerta);
  const techo = new THREE.Group(); casa.add(techo);
  const pt = new THREE.Shape(); pt.moveTo(-4.2, 0); pt.lineTo(0, 2); pt.lineTo(4.2, 0); pt.closePath();
  const gt = new THREE.ExtrudeGeometry(pt, { depth: 8.2, bevelEnabled: false }); gt.translate(0, 0, -4.1); malla(gt, mate('#4A423C'), 0, 2.8, 0, techo);
  // Sala: alfombra, sofá, espejo, lámpara, planta y la silla
  malla(cil(1.75, 1.75, 0.03, 48), mate('#B9A888'), 0, 0.16, 0, casa);
  malla(caja3(0.9, 0.4, 2.6), M.tela, -2.7, 0.4, 0, casa); malla(caja3(0.28, 0.8, 2.6), M.tela, -3.1, 0.7, 0, casa);
  malla(caja3(1.7, 1.4, 0.05), M.oro, -0.4, 1.65, -3.5, casa); malla(caja3(1.56, 1.26, 0.06), mate('#DDE3E4', { roughness: 0.1 }), -0.4, 1.65, -3.49, casa); malla(caja3(1.9, 0.75, 0.5), M.madera, -0.4, 0.5, -3.2, casa);
  malla(cil(0.03, 0.03, 1.8, 8), M.negro, -2.6, 1, 2.7, casa); malla(cil(0.2, 0.36, 0.42, 20), M.luz, -2.6, 2.05, 2.7, casa); malla(cil(0.22, 0.16, 0.4), M.blanco, 2.5, 0.35, -2.9, casa); malla(new THREE.IcosahedronGeometry(0.52, 1), M.verde, 2.5, 1, -2.9, casa);
  const silla = new THREE.Group(); silla.position.set(0, 0.15, 0); casa.add(silla);
  malla(cil(0.3, 0.36, 0.07, 28), M.oro, 0, 0.04, 0, silla); malla(cil(0.06, 0.06, 0.5), M.oro, 0, 0.28, 0, silla); malla(caja3(0.74, 0.15, 0.78), M.negro, 0.04, 0.5, 0, silla); malla(caja3(0.15, 0.78, 0.78), M.negro, -0.38, 0.92, 0, silla); malla(caja3(0.12, 0.2, 0.36), M.negro, -0.4, 1.44, 0, silla);
  for (const z of [-0.45, 0.45]) { malla(caja3(0.66, 0.08, 0.12), M.oro, 0.02, 0.84, z, silla); malla(caja3(0.07, 0.3, 0.07), M.oro, 0.3, 0.68, z, silla); }
  malla(caja3(0.36, 0.05, 0.5), M.oro, 0.72, 0.14, 0, silla); malla(caja3(0.5, 0.05, 0.08), M.oro, 0.42, 0.24, 0, silla).rotation.z = -0.4;
  // Cliente con capa
  const cliente = persona({ ropa: M.blanco, piel: M.piel2 }), C = cliente.userData; cliente.position.set(-0.08, -0.2, 0); cliente.rotation.y = Math.PI / 2; silla.add(cliente);
  for (const [h, k] of [[C.pi, C.ri], [C.pd, C.rd]]) { h.rotation.x = -1.45; k.rotation.x = 1.45; }
  for (const h of [C.bi, C.bd]) { h.rotation.x = -0.5; }
  const capa = malla(new THREE.CylinderGeometry(0.14, 0.4, 0.62, 32, 1, true), mate('#FFFFFF', { side: THREE.DoubleSide }), 0, 0.36, 0.03, C.torso);
  const falda = malla(caps(0.25, 0.42), M.blanco, 0, 0.05, 0.26, C.torso); falda.rotation.x = Math.PI / 2; falda.scale.set(1.35, 1, 0.62);
  // Cortes para elegir: cada toque pone el siguiente
  const cortes = [], corte = () => { const g = new THREE.Group(); C.cabeza.add(g); cortes.push(g); return g; };
  const casco = (g, r, y, mat, corte2 = 1.35) => { const c = malla(new THREE.SphereGeometry(r, 28, 14, 0, 6.3, 0, corte2), mat, 0, y, -0.016, g); c.scale.y = 1.14; return c; };
  const rizos = (g, n, r, y, t, tope) => { for (let i = 0; i < n; i++) { const a = i * 2.4, h = 1 - (i / n) * tope, s = Math.sqrt(1 - h * h); malla(bola(t), M.pelo, Math.cos(a) * s * r, y + h * r, Math.sin(a) * s * r - 0.02, g); } };
  const degradado = mate('#4A3225', { roughness: 1 });
  let g = corte(); casco(g, 0.3, 0.14, M.pelo, 1.75); rizos(g, 46, 0.29, 0.14, 0.062, 1.15);                                    // largo, como llega
  g = corte(); casco(g, 0.206, 0.112, degradado, 1.4); rizos(g, 26, 0.17, 0.17, 0.052, 0.62);                                   // fade con rizos
  g = corte(); casco(g, 0.206, 0.112, degradado, 1.4); for (let i = 0; i < 9; i++) { const a = -0.75 + i * 0.27; malla(bola(0.068), M.pelo, 0, 0.12 + Math.cos(a) * 0.22, Math.sin(-a) * 0.21, g).scale.set(0.75, 1.5, 1); }   // mohawk
  g = corte(); casco(g, 0.206, 0.112, M.pelo, 1.42);                                                                                  // rapado
  g = corte(); casco(g, 0.206, 0.112, degradado, 1.4); malla(cil(0.195, 0.2, 0.15, 28), M.pelo, 0, 0.285, -0.016, g);                // flat top
  let elegido = 0;
  // Herramientas en la mano derecha
  malla(caja3(0.05, 0.2, 0.06), M.oro, 0, -0.34, 0.03, B.cd); malla(caja3(0.07, 0.04, 0.07), M.blanco, 0, -0.45, 0.03, B.cd);
  const luzCasa = new THREE.PointLight('#FFD9A8', 0, 18, 1.15); luzCasa.position.set(0.8, 3, 0.6); casa.add(luzCasa);

  // ── Cámara ── [progreso, distancia, altura, giro en grados alrededor de la moto; 0 = detrás, 180 = de frente]
  const TOMAS = [[0, 19, 11, 9], [0.14, 10.5, 4.4, 10], [0.27, 14, 10.5, 14], [0.42, 8, 2.9, 150], [0.55, 12, 5, 8], [0.68, 12, 6.5, 10]];
  const toma = (p) => { let i = 0; while (i < TOMAS.length - 2 && p > TOMAS[i + 1][0]) { i++; } const a = TOMAS[i], b = TOMAS[i + 1], t = tramo(p, a[0], b[0]); return [1, 2, 3].map((k) => lerp(a[k], b[k], t)); };

  // ── Interacción: arrastrar mueve la cámara; tocar hace saltar la moto o cambia el corte ──
  const m = { x0: 0, giro: 0, meta: 0, activo: false, movido: 0, salto: 0 };
  let p = 0;
  fijo.addEventListener('pointerdown', (e) => { if (e.target.closest('a,button')) { return; } m.activo = true; m.x0 = e.clientX; m.movido = 0; });
  addEventListener('pointermove', (e) => { if (!m.activo) { return; } const d = e.clientX - m.x0; m.x0 = e.clientX; m.movido += Math.abs(d); m.meta = clamp(m.meta - d * 0.005, -0.9, 0.9); });
  const cambiar = () => { elegido = elegido % (cortes.length - 1) + 1; m.salto = 1; };
  const suelta = () => { if (!m.activo) { return; } m.activo = false; m.meta = 0; if (m.movido < 6) { p > 0.86 ? cambiar() : (m.salto = 1); } };
  addEventListener('pointerup', suelta); addEventListener('pointercancel', () => { m.activo = false; m.meta = 0; });
  pista.addEventListener('click', cambiar);

  const medir = () => { const w = caja.clientWidth, h = caja.clientHeight; if (!w || !h) { return; } renderer.setSize(w, h, false); camera.aspect = w / h; camera.fov = w < h ? 46 : 34; camera.updateProjectionMatrix(); };
  new ResizeObserver(medir).observe(caja); medir();

  const foco = new THREE.Vector3(), ojo = new THREE.Vector3(), aux = new THREE.Vector3(), aux2 = new THREE.Vector3(), mundo = new THREE.Vector3(), eje = arriba;
  const apagada = new THREE.Color('#D9D6D0'), encendida = new THREE.Color('#FFD68A');
  const rot = (o, x, k) => { o.rotation.x = lerp(o.rotation.x, x, k); };

  function pintar(dt, seg) {
    const largo = sec.offsetHeight - innerHeight, meta = clamp(-sec.getBoundingClientRect().top / largo, 0, 1);
    p += (meta - p) * Math.min(1, dt * 7); if (Math.abs(meta - p) < 0.0002) { p = meta; }
    m.giro += (m.meta - m.giro) * Math.min(1, dt * 5); m.salto = Math.max(0, m.salto - dt * 2.2);

    // Hora del día
    const n = tramo(p, 0.2, 0.62), casi = tramo(p, 0.12, 0.38);
    cielo.copy(DIA).lerp(TARDE, casi).lerp(NOCHE, tramo(p, 0.34, 0.62)); scene.fog.color.copy(cielo);
    hemi.intensity = lerp(1.9, 0.5, n) - 0.12 * tramo(p, 0.8, 0.9); sol.intensity = lerp(1.35, 0.3, n);
    sol.color.set('#FFFFFF').lerp(aux3.set('#FF9D55'), casi * (1 - tramo(p, 0.45, 0.65))).lerp(aux3.set('#8FA4D8'), tramo(p, 0.5, 0.68));
    mVentana.color.copy(apagada).lerp(encendida, tramo(p, 0.26, 0.5)); mFoco.color.copy(mVentana.color); mCasaV.color.copy(mVentana.color);
    mHaz.opacity = 0.34 * tramo(p, 0.28, 0.5) * (1 - tramo(p, 0.66, 0.7)); faro.intensity = 7 * tramo(p, 0.3, 0.55);

    // La moto sobre la vía
    const s = lerp(S0, S1, clamp((p - 0.03) / 0.65, 0, 1) ** 1.05), t = ruta.getTangentAt(s);
    ruta.getPointAt(s, aux); const hop = Math.sin(m.salto * Math.PI) * 0.5 * (p < 0.68 ? 1 : 0);
    const orilla = tramo(p, 0.6, 0.68) * 1.0, izq = aux2.copy(t).cross(eje).normalize();
    moto.position.set(aux.x - izq.x * (orilla - 0.5), hop, aux.z - izq.z * (orilla - 0.5)); moto.rotation.y = Math.atan2(t.x, t.z);
    const curva = ruta.getTangentAt(Math.min(s + 0.015, 1)).cross(t).y; moto.rotation.z = clamp(curva * 1.6, -0.24, 0.24) * (1 - tramo(p, 0.62, 0.68)); moto.rotation.x = -hop * 0.5;
    ruedas.forEach((r) => { r.rotation.x = s * 420; }); tPoste.offset.y = -seg * 0.35;

    // Los letreros se levantan al acercarse la moto y se guardan al pasar
    letreros.forEach((l) => { const d = (l.u - s) * 160, v = tramo(d, 46, 26) * tramo(d, -3.5, 0.5); l.p.visible = v > 0.01; l.p.position.y = (v - 1) * 5.2; });

    // El barbero: maneja → camina a la puerta → corta
    const camina = clamp((p - 0.69) / 0.13, 0, 1), dentro = tramo(p, 0.8, 0.86), k = Math.min(1, dt * 12);
    if (camina <= 0) {
      moto.updateMatrixWorld(); barbero.position.set(0, 0.06, -0.24).applyMatrix4(moto.matrixWorld); barbero.quaternion.copy(moto.quaternion);
      rot(B.pi, -1.25, k); rot(B.pd, -1.25, k); rot(B.ri, 1.35, k); rot(B.rd, 1.35, k); rot(B.bi, -1.05, k); rot(B.bd, -1.05, k); rot(B.ci, -0.35, k); rot(B.cd, -0.35, k); B.torso.rotation.x = 0.12;
    } else {
      const A = aux.set(moto.position.x - 0.9, 0, moto.position.z), P = aux2.set(CASA.x + 3.2, 0.14, CASA.z), F = mundo.set(CASA.x + 0.12, 0.15, CASA.z + 0.78), c2 = camina * 1.6;
      if (c2 < 1) { barbero.position.lerpVectors(A, P, c2); } else { barbero.position.lerpVectors(P, F, (c2 - 1) / 0.6); }
      const giro = camina < 1 ? Math.atan2((c2 < 1 ? P.x - A.x : F.x - P.x), (c2 < 1 ? P.z - A.z : F.z - P.z)) : Math.PI;
      const dif = ((giro - barbero.rotation.y + Math.PI * 3) % (Math.PI * 2)) - Math.PI; barbero.rotation.set(0, barbero.rotation.y + dif * k, 0); B.torso.rotation.x = 0.04;
      const paso = camina < 1 ? Math.sin(camina * 58) * 0.6 : 0, corta = camina >= 1 ? 1 : 0, v = Math.sin(seg * 5) * 0.09;
      rot(B.pi, paso, k); rot(B.pd, -paso, k); rot(B.ri, Math.max(0, -paso), k); rot(B.rd, Math.max(0, paso), k);
      rot(B.bi, corta ? -1.35 : -paso, k); rot(B.bd, corta ? -1.6 + v : paso, k); rot(B.ci, corta ? -0.3 : -0.2, k); rot(B.cd, corta ? -0.35 - v * 2 : -0.2, k);
    }

    // La casa se abre como una maqueta
    puerta.rotation.y = -1.9 * tramo(p, 0.71, 0.76) ; const abre = tramo(p, 0.78, 0.88);
    techo.position.y = abre * 9; techo.rotation.z = abre * 0.25; techo.visible = abre < 0.98; fachada.position.y = -2.85 * tramo(p, 0.81, 0.89); fachada.visible = fachada.position.y > -2.84;
    luzCasa.intensity = 9.5 * tramo(p, 0.58, 0.76);
    const listo = elegido || (p > 0.95 ? 1 : 0); cortes.forEach((c, i) => { c.visible = i === listo; });
    const pop = 1 + Math.sin(m.salto * Math.PI) * 0.18 * dentro; cortes[listo].scale.setScalar(listo ? pop : lerp(1.12, 0.74, tramo(p, 0.87, 0.95)));
    if (p < 0.8) { elegido = 0; }

    // Cámara: sigue a la moto y termina frente a la casa abierta
    const [dist, alto, grados] = toma(p), ang = grados * Math.PI / 180, atras = dist * Math.cos(ang), lado = -dist * Math.sin(ang), z = tramo(p, 0.66, 0.84), cerca = tramo(p, 0.85, 0.97), alarga = camera.aspect < 1 ? 1.18 : 1;
    const delante = 3 * Math.max(0, Math.cos(ang)); foco.set(moto.position.x + t.x * delante, lerp(1.35, 1.9, Math.max(0, Math.cos(ang))), moto.position.z + t.z * delante);
    ojo.set(foco.x - t.x * atras * alarga - izq0(t).x * lado, alto * alarga, foco.z - t.z * atras * alarga - izq0(t).z * lado);
    const lejosCasa = (camera.aspect < 1 ? 1.25 : 1) * lerp(1, 0.52, cerca);
    aux.set(CASA.x + 11.5 * lejosCasa, lerp(6.6, 3.9, cerca) * (camera.aspect < 1 ? 1.12 : 1), CASA.z + 6.5 * lejosCasa); ojo.lerp(aux, z);
    aux.set(CASA.x + 0.1, lerp(1.5, 1.15, cerca), CASA.z + 0.3); foco.lerp(aux, z);
    ojo.sub(foco).applyAxisAngle(eje, m.giro + Math.sin(seg * 0.35) * 0.025).add(foco);
    camera.position.copy(ojo); camera.lookAt(foco);
    if (camera.aspect > 1.2) { camera.setViewOffset(1000, 1000 / camera.aspect, -130, 0, 1000, 1000 / camera.aspect); } else { camera.setViewOffset(1000, 1000 / camera.aspect, 0, -70, 1000, 1000 / camera.aspect); }
    sol.target.position.copy(foco); sol.position.set(foco.x + 12, 24, foco.z + 13);

    // Texto: uno a la vez, con el color que se lee sobre ese cielo
    fijo.style.setProperty('--rt-tinta', p < 0.36 ? '#141312' : '#FFFFFF');
    fijo.style.setProperty('--rt-halo', p < 0.36 ? 'rgba(237,237,236,.75)' : 'rgba(12,11,10,.5)');
    textos.forEach((x) => { x.classList.toggle('is-ver', p >= +x.dataset.de && p < +x.dataset.a); });
    pista.classList.toggle('is-ver', p > 0.93);
    renderer.render(scene, camera);
  }
  const aux3 = new THREE.Color(), _iz = new THREE.Vector3(); const izq0 = (t) => _iz.copy(t).cross(eje).normalize();

  // Solo trabaja mientras está en pantalla
  let visible = false, raf = 0, antes = 0;
  let lentos = 0, nitidez = renderer.getPixelRatio();          // si el equipo no da, baja la nitidez antes que la fluidez
  const bucle = (ahora) => { const crudo = ahora - antes, dt = Math.min(crudo / 1000, 0.05); antes = ahora; pintar(dt, ahora / 1000);
    lentos = clamp(lentos + (crudo > 26 && crudo < 200 ? 1 : -0.5), 0, 40); if (lentos >= 40 && nitidez > 0.9) { nitidez = Math.max(0.85, nitidez * 0.8); renderer.setPixelRatio(nitidez); medir(); lentos = 0; }
    raf = requestAnimationFrame(bucle); };
  const mover = () => { if (visible && !document.hidden && !raf) { antes = performance.now(); raf = requestAnimationFrame(bucle); } else if ((!visible || document.hidden) && raf) { cancelAnimationFrame(raf); raf = 0; } };
  new IntersectionObserver(([e]) => { visible = e.isIntersecting; mover(); }, { rootMargin: '10% 0px' }).observe(sec);
  document.addEventListener('visibilitychange', mover);
  pintar(1, 0); sec.classList.add('is-lista');
}
