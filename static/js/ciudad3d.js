/* NomadCuts · la ciudad de noche hecha de luz: calles curvas que brillan, torres redondas, el tranque como un río rojo
   y los barberos como fichas doradas. Se toca un punto y sale el más cercano.
   Es una ilustración (no muestra barberos reales ni tiempos). Si nadie toca, la ciudad pide sola de vez en cuando. */
import * as THREE from 'three';

const sec = document.querySelector('[data-ciudad]');
const reducido = matchMedia('(prefers-reduced-motion: reduce)').matches;
const hayWebgl = () => { try { const c = document.createElement('canvas'); return !!(c.getContext('webgl2') || c.getContext('webgl')); } catch (e) { return false; } };
const { lerp, clamp } = THREE.MathUtils;
const tramo = (p, a, b) => { const t = clamp((p - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };

if (sec && !reducido && hayWebgl()) {
  sec.classList.add('is-on');
  const io = new IntersectionObserver(([e]) => {
    if (!e.isIntersecting) { return; } io.disconnect();
    try { iniciar(); } catch (err) { sec.classList.remove('is-on'); console.warn('Ciudad 3D no disponible:', err); }
  }, { rootMargin: '100% 0px' });
  io.observe(sec);
}

function iniciar() {
  const caja = sec.querySelector('.cd-lienzo'), estado = sec.querySelector('.cd-estado'), textos = [...sec.querySelectorAll('.cd-texto')];
  const movil = matchMedia('(max-width: 760px)').matches;
  const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' });
  let nitidez = Math.min(devicePixelRatio || 1, movil ? 1.7 : 1.75); renderer.setPixelRatio(nitidez); caja.appendChild(renderer.domElement);
  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(34, 1, 0.5, 160);
  scene.background = new THREE.Color('#0B0B0C');
  let semilla = 23; const azar = () => { semilla = (semilla * 16807) % 2147483647; return semilla / 2147483647; };
  const comun = { seg: { value: 0 }, escala: { value: 1 }, denso: { value: 1 } };

  // ── Luz: puntos redondos que se desenfocan de cerca y se apagan a lo lejos ──
  const mPuntos = new THREE.ShaderMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, uniforms: comun,
    vertexShader: `attribute vec3 tinta; attribute vec2 dato; uniform float seg, escala, denso; varying vec3 c; varying float a;
      void main(){ vec4 m = modelViewMatrix * vec4(position, 1.); float d = -m.z, t = dato.x * escala / d, min0 = 1.7 * denso;
        a = min(1., (t * t) / (min0 * min0)) * (1. - smoothstep(38., 74., d)) * mix(1., .16, smoothstep(10. * denso, 46. * denso, t)) * smoothstep(.6, 1.6, d);
        a *= .8 + .2 * sin(seg * (.5 + dato.y) + dato.y * 40.); c = tinta; gl_PointSize = clamp(t, min0, 60. * denso); gl_Position = projectionMatrix * m; }`,
    fragmentShader: `varying vec3 c; varying float a; void main(){ float r = length(gl_PointCoord - .5) * 2.; float g = smoothstep(1., .0, r); gl_FragColor = vec4(c * a * (g * g * .75 + smoothstep(.5, .2, r) * .6), 1.); }` });
  const nube = (lista) => {                                                // lista: [x, y, z, color, tamaño]
    const g = new THREE.BufferGeometry(), n = lista.length, pos = new Float32Array(n * 3), col = new Float32Array(n * 3), dat = new Float32Array(n * 2);
    lista.forEach((q, i) => { pos.set([q[0], q[1], q[2]], i * 3); col.set(q[3], i * 3); dat.set([q[4], azar()], i * 2); });
    g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('tinta', new THREE.BufferAttribute(col, 3)); g.setAttribute('dato', new THREE.BufferAttribute(dat, 2));
    const m = new THREE.Points(g, mPuntos); m.frustumCulled = false; scene.add(m); return m;
  };
  const CALIDA = [1, 0.76, 0.42], BLANCA = [1, 0.93, 0.8], FRIA = [0.62, 0.76, 1], ORO = [1, 0.8, 0.4], ROJA = [1, 0.13, 0.07];
  const tono = () => { const q = azar(); return q < 0.62 ? CALIDA : q < 0.88 ? BLANCA : FRIA; };

  // Cinta de luz: brilla en el centro y se deshace en los bordes
  const VERT = 'attribute vec2 dato; varying vec2 v; varying float d; void main(){ v = dato; vec4 m = modelViewMatrix * vec4(position, 1.); d = -m.z; gl_Position = projectionMatrix * m; }';
  const mCinta = (color, fuerza) => new THREE.ShaderMaterial({ transparent: true, depthWrite: false, side: THREE.DoubleSide, blending: THREE.AdditiveBlending, uniforms: { col: { value: new THREE.Vector3(...color) }, f: { value: fuerza } }, vertexShader: VERT,
    fragmentShader: 'uniform vec3 col; uniform float f; varying vec2 v; varying float d; void main(){ float b = 1. - abs(v.y); gl_FragColor = vec4(col * f * (b * b * .5 + smoothstep(.55, 1., b) * .7) * (1. - smoothstep(36., 74., d)) * smoothstep(.8, 5., d), 1.); }' });
  function cinta(caminos, ancho, mat, y) {
    const pos = [], dat = [], idx = [];
    for (const pts of caminos) {
      let s = 0; const b = pos.length / 3;
      pts.forEach((q, i) => { const A = pts[Math.max(i - 1, 0)], B = pts[Math.min(i + 1, pts.length - 1)], l = Math.hypot(B.x - A.x, B.z - A.z) || 1, tx = (B.x - A.x) / l * ancho, tz = (B.z - A.z) / l * ancho; if (i) { s += q.distanceTo(pts[i - 1]); }
        pos.push(q.x - tz, y, q.z + tx, q.x + tz, y, q.z - tx); dat.push(s, -1, s, 1); if (i) { const k = b + i * 2; idx.push(k - 2, k - 1, k, k - 1, k + 1, k); } });
    }
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); g.setAttribute('dato', new THREE.Float32BufferAttribute(dat, 2)); g.setIndex(idx);
    const m = new THREE.Mesh(g, mat); m.frustumCulled = false; return m;
  }

  // ── La costa: bahía al frente, el Casco como una punta y el Corredor Sur sobre el mar ──
  const costa = (x) => 9.5 - 5 * Math.exp(-(((x - 3) / 10) ** 2)) + 4.2 * Math.exp(-(((x + 15) / 2.6) ** 2)) + 2.4 * Math.exp(-(((x + 5.5) / 2) ** 2));
  const orilla = []; for (let x = -46; x <= 46; x += 0.4) { orilla.push(new THREE.Vector3(x, 0, costa(x))); }
  const tierra = new THREE.Shape(); tierra.moveTo(-46, 60); orilla.forEach((q) => tierra.lineTo(q.x, -q.z)); tierra.lineTo(46, 60); tierra.closePath();
  const gt = new THREE.ShapeGeometry(tierra); gt.rotateX(-Math.PI / 2); gt.translate(0, -0.02, 0); scene.add(new THREE.Mesh(gt, new THREE.MeshBasicMaterial({ color: '#100F10' })));
  const mar = new THREE.Mesh(new THREE.PlaneGeometry(160, 100), new THREE.ShaderMaterial({ depthWrite: false, vertexShader: 'varying vec3 w; void main(){ w = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }',
    fragmentShader: 'varying vec3 w; void main(){ float c = exp(-pow((w.x - 1.) / 20., 2.)) * smoothstep(-14., 13., w.y); gl_FragColor = vec4(mix(vec3(.043,.043,.047), vec3(.035,.075,.11), c), 1.); }' }));
  mar.rotation.x = -Math.PI / 2; mar.position.set(0, -0.3, 18); mar.renderOrder = -1; scene.add(mar);
  scene.add(cinta([orilla], 0.5, mCinta(CALIDA, 0.4), 0));

  // ── Calles: una malla de curvas que sigue la costa ──
  const NX = 21, NZ = 10, PASO = 2.9, nodos = [], vecinos = [], id = (i, j) => j * NX + i;
  for (let j = 0; j < NZ; j++) {
    for (let i = 0; i < NX; i++) {
      const x = (i - (NX - 1) / 2) * PASO + Math.sin(j * 0.8 + i * 0.35) * 0.95, z = costa(x) * (1 - j / NZ) * 0.82 - 1.4 - j * PASO * 0.86 + Math.sin(i * 0.75 + j * 0.5) * 0.6;
      nodos.push(new THREE.Vector3(x, 0, z)); vecinos.push([]);
    }
  }
  const curvas = new Map(), avenidas = [[], []], calles = [], PARTES = 8;
  const filasC = Array.from({ length: NZ }, (_, j) => new THREE.CatmullRomCurve3(nodos.slice(j * NX, (j + 1) * NX), false, 'catmullrom')), colsC = Array.from({ length: NX }, (_, i) => new THREE.CatmullRomCurve3(Array.from({ length: NZ }, (_, j) => nodos[id(i, j)]), false, 'catmullrom'));
  const une = (a, b, curva, k, n) => { const pts = []; for (let s = 0; s <= PARTES; s++) { pts.push(curva.getPoint((k + s / PARTES) / n)); } vecinos[a].push(b); vecinos[b].push(a); curvas.set(a + '-' + b, pts); curvas.set(b + '-' + a, [...pts].reverse()); return pts; };
  for (let j = 0; j < NZ; j++) {
    for (let i = 0; i < NX; i++) {
      const av = j === 1 ? 0 : j === 5 ? 1 : -1;
      if (i < NX - 1 && (av >= 0 || azar() > 0.12)) { const c = une(id(i, j), id(i + 1, j), filasC[j], i, NX - 1); if (av >= 0) { avenidas[av].push(...(i ? c.slice(1) : c)); } else { calles.push(c); } }
      if (j < NZ - 1 && (i % 5 === 2 || azar() > 0.14)) { calles.push(une(id(i, j), id(i, j + 1), colsC[i], j, NZ - 1)); }
    }
  }
  scene.add(cinta(calles, 0.3, mCinta(CALIDA, 0.34), 0.01)); const mTranque = mCinta(ROJA, 0.5); scene.add(cinta(avenidas, 0.85, mTranque, 0.015));
  const puente = []; for (let i = 0; i <= 80; i++) { const k = i / 80; puente.push(new THREE.Vector3(lerp(-4.5, 23, k), 0.1, lerp(costa(-4.5), costa(23), k) + Math.sin(k * Math.PI) * 5.2)); } scene.add(cinta([puente], 0.32, mCinta(ORO, 0.42), 0.1));

  // ── Barrios de luz, torres redondas y reflejos en la bahía ──
  const luces = [], torres = [], v = new THREE.Vector3(), w = new THREE.Vector3();
  calles.forEach((c) => c.forEach((q, i) => { if (i % 2) { luces.push([q.x, 0.12, q.z, CALIDA, 0.2]); } }));
  puente.forEach((q, i) => { if (i % 3 === 0) { luces.push([q.x, 0.4, q.z, BLANCA, 0.24]); } });
  orilla.forEach((q, i) => { if (i % 2 === 0) { luces.push([q.x, 0.15, q.z - 0.15, BLANCA, 0.22]); } });
  for (let i = 0; i < (movil ? 700 : 1100); i++) { const x = (azar() - 0.45) * 44, f = -Math.log(1 - azar() * 0.97) * 1.5; luces.push([x, -0.2, costa(x) + 0.3 + f, tono().map((k) => k * 0.42 * Math.exp(-f * 0.3)), 0.2 + azar() * 0.12]); }
  for (let j = 0; j < NZ - 1; j++) {
    for (let i = 0; i < NX - 1; i++) {
      const A = nodos[id(i, j)], B = nodos[id(i + 1, j)], C = nodos[id(i, j + 1)], D = nodos[id(i + 1, j + 1)], en = (a, b) => { v.lerpVectors(A, B, a); w.lerpVectors(C, D, a); return v.lerp(w, b); };
      const m = en(0.5, 0.5).clone(), centro = Math.exp(-(((m.x + 3) / 9) ** 2) - (((m.z - 2) / 5.5) ** 2)), bosque = m.x < -17 && j > 2, paseo = (j === 0 && i > 3 && i < 15) || (j === 1 && i > 4 && i < 8);
      const n = bosque ? 5 : paseo ? 8 : Math.round((movil ? 34 : 46) * (0.55 + azar() * 0.7));
      for (let k = 0; k < n; k++) {                                        // casas: hileras suaves dentro de cada manzana
        const a = 0.1 + azar() * 0.8, b = (Math.floor(azar() * 4) + 0.6 + (azar() - 0.5) * 0.35) / 4.2, q = en(a, b), t = azar(), brillo = 0.5 + t * t * 0.5;
        luces.push([q.x, 0.08 + azar() * 0.25, q.z, tono().map((x) => x * brillo), 0.13 + t * 0.13]);
      }
      if (!bosque && !paseo && azar() < centro * 1.9) { for (let k = 0; k < 1 + Math.round(centro * 1.4); k++) { const q = en(0.24 + (k % 2) * 0.46 + azar() * 0.1, 0.25 + azar() * 0.5); torres.push({ x: q.x, z: q.z, r: 0.2 + azar() * azar() * 0.34, h: 0.9 + azar() * 1.6 + centro * (0.6 + azar() * 4) }); } }
    }
  }
  const tornillo = torres.reduce((a, b) => (Math.abs(b.x + 2) + Math.abs(b.z - 1) < Math.abs(a.x + 2) + Math.abs(a.z - 1) ? b : a)); tornillo.h = 6; tornillo.r = 0.46; tornillo.giro = true;      // guiño a la torre en espiral de la ciudad
  for (const t of torres) {
    if (t.giro) { for (let k = 0; k < 4; k++) { for (let y = 0.1; y < t.h; y += 0.075) { const a = y * 1.05 + k * Math.PI / 2, r = t.r * 1.04; luces.push([t.x + Math.cos(a) * r, y, t.z + Math.sin(a) * r, ORO, 0.15]); } } continue; }
    const vueltas = Math.round(t.r * 26); for (let y = 0.25; y < t.h - 0.12; y += 0.17) { for (let k = 0; k < vueltas; k++) { if (azar() < 0.58) { const a = k / vueltas * Math.PI * 2, f = 0.45 + azar() * 0.55; luces.push([t.x + Math.cos(a) * t.r * 1.03, y, t.z + Math.sin(a) * t.r * 1.03, tono().map((x) => x * f), 0.125]); } } }
    luces.push([t.x, t.h + 0.12, t.z, azar() < 0.4 ? ROJA : BLANCA, 0.22]);
  }
  const perfil = [[1, 0], [1, 0.9], [0.96, 0.95], [0.82, 0.985], [0.5, 1], [0, 1]].map(([x, y]) => new THREE.Vector2(x, y));
  const cristal = new THREE.ShaderMaterial({ vertexShader: 'varying float b, y, d; void main(){ vec4 m = modelViewMatrix * instanceMatrix * vec4(position, 1.); float h = length(normal.xz); vec3 n = normalize(normalMatrix * vec3(normal.x + 1e-4, 0., normal.z)); b = (1. - abs(dot(n, normalize(-m.xyz)))) * smoothstep(.2, .9, h); y = position.y; d = -m.z; gl_Position = projectionMatrix * m; }',
    fragmentShader: 'varying float b, y, d; void main(){ float l = 1. - smoothstep(38., 74., d); vec3 c = vec3(.05,.052,.06) + pow(b, 2.6) * mix(vec3(.62,.42,.17), vec3(.36,.48,.7), y) * .95; gl_FragColor = vec4(mix(vec3(.043,.043,.047), c, l), 1.); }' });
  const cuerpos = new THREE.InstancedMesh(new THREE.LatheGeometry(perfil, 28), cristal, torres.length), o = new THREE.Object3D(); torres.forEach((t, i) => { o.position.set(t.x, 0, t.z); o.scale.set(t.r, t.h, t.r); o.updateMatrix(); cuerpos.setMatrixAt(i, o.matrix); }); cuerpos.frustumCulled = false; scene.add(cuerpos);
  nube(luces);

  // ── El tranque: ríos de luces rojas que avanzan a tirones ──
  const rios = avenidas.map((pts) => { const ac = [0]; for (let i = 1; i < pts.length; i++) { ac.push(ac[i - 1] + pts[i].distanceTo(pts[i - 1])); } return { pts, ac, L: ac[ac.length - 1] }; }), carros = [];
  rios.forEach((r, k) => { for (let s = 0; s < r.L; s += 0.4 + azar() * 0.14) { for (const c of [-0.24, 0.04, 0.3]) { if (azar() < 0.88) { carros.push({ r, s: s + azar() * 0.12, c, i: 0, blanca: c > 0.2 && k === 1 }); } } } });
  const trafico = nube(carros.map((c) => [0, 0.14, 0, c.blanca ? BLANCA.map((x) => x * 0.8) : ROJA, 0.34])), posT = trafico.geometry.attributes.position; posT.setUsage(THREE.DynamicDrawUsage);
  const rodar = (dt, seg) => {
    carros.forEach((c, n) => {
      const r = c.r; c.s += dt * 0.55 * Math.max(0, Math.sin(seg * 0.6 - c.s * 0.35) + 0.25); if (c.s >= r.L) { c.s -= r.L; c.i = 0; } while (c.i < r.ac.length - 2 && r.ac[c.i + 1] < c.s) { c.i++; }
      const A = r.pts[c.i], B = r.pts[c.i + 1], l = r.ac[c.i + 1] - r.ac[c.i] || 1, k = (c.s - r.ac[c.i]) / l; posT.setXYZ(n, A.x + (B.x - A.x) * k - (B.z - A.z) / l * c.c, 0.14, A.z + (B.z - A.z) * k + (B.x - A.x) / l * c.c);
    }); posT.needsUpdate = true;
  };

  // ── Fichas: el barbero (poste de barbería) y la casa ──
  const ficha = (dibujo, fondo, aro) => {
    const c = document.createElement('canvas'); c.width = c.height = 192; const g = c.getContext('2d'); g.translate(96, 96); g.shadowColor = 'rgba(255,190,90,.75)'; g.shadowBlur = 20; g.fillStyle = aro; g.beginPath(); g.arc(0, 0, 72, 0, 7); g.fill(); g.shadowBlur = 0; g.fillStyle = fondo; g.beginPath(); g.arc(0, 0, 63, 0, 7); g.fill(); dibujo(g);
    const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4; return t;
  };
  const tBarbero = ficha((g) => {
    g.scale(1.16, 1.1); g.translate(0, 4);
    g.save(); g.beginPath(); g.roundRect(-15, -30, 30, 60, 6); g.clip(); g.fillStyle = '#F6F1E7'; g.fillRect(-20, -40, 40, 80); g.lineWidth = 9; for (let y = -70, k = 0; y < 90; y += 17, k++) { g.strokeStyle = k % 2 ? '#16130F' : '#D9A441'; g.beginPath(); g.moveTo(-24, y + 20); g.lineTo(24, y - 12); g.stroke(); } g.restore();
    g.fillStyle = '#E3B75B'; g.beginPath(); g.roundRect(-20, -40, 40, 12, 6); g.roundRect(-20, 28, 40, 12, 6); g.fill(); g.beginPath(); g.arc(0, -45, 7, 0, 7); g.fill();
  }, '#14120F', '#E9BE63');
  const tCasa = ficha((g) => { g.fillStyle = '#16130F'; g.lineJoin = 'round'; g.lineWidth = 10; g.strokeStyle = '#16130F'; g.beginPath(); g.moveTo(-34, -2); g.lineTo(0, -32); g.lineTo(34, -2); g.closePath(); g.fill(); g.stroke(); g.beginPath(); g.roundRect(-25, -4, 50, 38, 6); g.fill(); g.fillStyle = '#F0C66C'; g.beginPath(); g.roundRect(-8, 8, 16, 26, [8, 8, 0, 0]); g.fill(); }, '#FBF6EC', '#E9BE63');
  const cb = document.createElement('canvas'); cb.width = cb.height = 128; { const g = cb.getContext('2d'), gr = g.createRadialGradient(64, 64, 0, 64, 64, 64); gr.addColorStop(0, 'rgba(255,205,120,.9)'); gr.addColorStop(0.3, 'rgba(255,180,80,.32)'); gr.addColorStop(1, 'rgba(255,170,60,0)'); g.fillStyle = gr; g.fillRect(0, 0, 128, 128); }
  const tBrillo = new THREE.CanvasTexture(cb); tBrillo.colorSpace = THREE.SRGBColorSpace;
  const cromo = (mapa, orden) => { const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: mapa, transparent: true, depthTest: false, depthWrite: false })); s.renderOrder = orden; return s; };
  const planoB = new THREE.PlaneGeometry(1, 1); planoB.rotateX(-Math.PI / 2);
  const resplandor = (padre, t) => { const m = new THREE.Mesh(planoB, new THREE.MeshBasicMaterial({ map: tBrillo, transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending })); m.scale.setScalar(t); m.position.y = 0.05; m.renderOrder = 4; padre.add(m); return m; };
  const mRuta = () => new THREE.ShaderMaterial({ transparent: true, depthWrite: false, depthTest: false, side: THREE.DoubleSide, blending: THREE.AdditiveBlending, uniforms: { va: { value: 0 }, fin: { value: 1 }, seg: comun.seg }, vertexShader: VERT,
    fragmentShader: `uniform float va, fin, seg; varying vec2 v; void main(){ float b = 1. - abs(v.y), linea = b * b * .45 + smoothstep(.5, .8, b);
      float a = v.x > va ? .42 + .4 * smoothstep(.75, 1., sin(v.x * 1.6 - seg * 5.)) : max(.1, exp((v.x - va) * .35)); gl_FragColor = vec4(vec3(1., .74, .32) * a * linea * fin, 1.); }` });
  const barberos = [[4, 2], [8, 6], [11, 2], [14, 6], [17, 3]].map(([i, j]) => {
    const g = new THREE.Group(), s = cromo(tBarbero, 9); s.center.set(0.5, 0.1); const luz = resplandor(g, 4.2); g.add(s); g.position.copy(nodos[id(i, j)]); scene.add(g);
    const b = { nodo: id(i, j), g, s, luz, ruta: null, va: 0, cinta: new THREE.Mesh(new THREE.BufferGeometry(), mRuta()), pide: null, late: azar() * 6 }; b.cinta.frustumCulled = false; b.cinta.visible = false; b.cinta.renderOrder = 5; scene.add(b.cinta); return b;
  });

  function camino(desde, hasta) {                                       // Dijkstra sobre unas 200 esquinas
    const d = new Float32Array(nodos.length).fill(1e9), ant = new Int16Array(nodos.length).fill(-1), vistos = new Uint8Array(nodos.length); d[desde] = 0;
    for (;;) {
      let u = -1; for (let i = 0; i < d.length; i++) { if (!vistos[i] && d[i] < 1e9 && (u < 0 || d[i] < d[u])) { u = i; } }
      if (u < 0 || u === hasta) { break; } vistos[u] = 1;
      for (const k of vecinos[u]) { const n = d[u] + nodos[u].distanceTo(nodos[k]); if (n < d[k]) { d[k] = n; ant[k] = u; } }
    }
    if (d[hasta] >= 1e9) { return null; } const r = [hasta]; while (r[0] !== desde) { r.unshift(ant[r[0]]); } return { largo: d[hasta], nodos: r };
  }
  function trazar(b, c) {
    let pts = [nodos[c.nodos[0]].clone()]; for (let i = 1; i < c.nodos.length; i++) { curvas.get(c.nodos[i - 1] + '-' + c.nodos[i]).slice(1).forEach((q) => pts.push(q.clone())); }
    for (let k = 0; k < 5; k++) { pts = pts.map((q, i) => (i && i < pts.length - 1 ? q.clone().multiplyScalar(2).add(pts[i - 1]).add(pts[i + 1]).multiplyScalar(0.25) : q)); }      // esquinas redondas
    const ac = [0]; for (let i = 1; i < pts.length; i++) { ac.push(ac[i - 1] + pts[i].distanceTo(pts[i - 1])); }
    b.cinta.geometry.dispose(); b.cinta.geometry = cinta([pts], movil ? 0.42 : 0.34, b.cinta.material, 0.06).geometry; b.cinta.visible = true; b.ruta = { pts, ac, largo: ac[ac.length - 1], i: 0 }; b.va = 0;
  }

  // ── Pedidos: una casa que aparece con su onda ──
  const aroG = new THREE.RingGeometry(0.9, 1, 64); aroG.rotateX(-Math.PI / 2); const pedidos = [], cola = [];
  function pedir(n, deUsuario) {
    if (pedidos.some((q) => q.nodo === n)) { return; }
    const g = new THREE.Group(), s = cromo(tCasa, 8), onda = new THREE.Mesh(aroG, new THREE.MeshBasicMaterial({ color: '#FFD68A', transparent: true, depthWrite: false, depthTest: false })); s.center.set(0.5, 0.1); g.position.copy(nodos[n]); onda.position.y = 0.08; onda.renderOrder = 6; g.add(onda, s); resplandor(g, 3.4); scene.add(g);
    const q = { nodo: n, g, s, onda, t: 0, llego: 0, deUsuario }; pedidos.push(q); cola.push(q); repartir();
  }
  function repartir() {
    while (cola.length) {
      const q = cola[0]; let mejor = null; for (const b of barberos) { if (b.pide) { continue; } const c = camino(b.nodo, q.nodo); if (c && (!mejor || c.largo < mejor.c.largo)) { mejor = { b, c }; } }
      if (!mejor) { if (q.deUsuario) { decir('El próximo barbero libre va para allá.'); } return; }
      cola.shift(); const { b, c } = mejor; b.pide = q; q.b = b; if (q.deUsuario) { decir('Tu barbero va en camino.'); }
      if (c.nodos.length < 2) { llegar(b); } else { trazar(b, c); }
    }
  }
  function llegar(b) { const q = b.pide; b.nodo = q.nodo; b.ruta = null; q.llego = 0.001; if (q.deUsuario) { decir('Llegó. Tú no te moviste.'); } }
  let tDecir = 0; const decir = (x) => { estado.textContent = x; tDecir = 4.5; };

  // ── Tocar el mapa ──
  const rayo = new THREE.Raycaster(), plano = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0), punto = new THREE.Vector3(), raton = new THREE.Vector2(); let quieto = 0, p = 0;
  const cerca = (q) => { let k = 0; nodos.forEach((n, i) => { if (n.distanceToSquared(q) < nodos[k].distanceToSquared(q)) { k = i; } }); return k; };
  caja.addEventListener('click', (e) => {
    if (p < 0.4) { return; } const m = caja.getBoundingClientRect(); raton.set((e.clientX - m.left) / m.width * 2 - 1, 1 - (e.clientY - m.top) / m.height * 2); rayo.setFromCamera(raton, camera);
    if (rayo.ray.intersectPlane(plano, punto)) { quieto = -9; pedir(cerca(punto), true); }
  });
  const paralaje = { x: 0, meta: 0 }; if (matchMedia('(pointer: fine)').matches) { sec.addEventListener('pointermove', (e) => { paralaje.meta = e.clientX / innerWidth - 0.5; }); }

  const medir = () => { const a = caja.clientWidth, h = caja.clientHeight; if (!a || !h) { return; } renderer.setSize(a, h, false); camera.aspect = a / h; camera.fov = a < h ? 44 : 34; camera.updateProjectionMatrix(); comun.escala.value = h * nitidez / (2 * Math.tan(camera.fov * Math.PI / 360)); comun.denso.value = nitidez; };
  new ResizeObserver(medir).observe(caja); medir();
  const visibles = () => { const q = new THREE.Vector3(); return nodos.map((n, i) => i).filter((i) => { q.copy(nodos[i]).project(camera); return Math.abs(q.x) < 0.72 && q.y < 0.25 && q.y > -0.6 && vecinos[i].length > 1; }); };

  const ojo = new THREE.Vector3(), foco = new THREE.Vector3(), a = new THREE.Vector3(), b0 = new THREE.Vector3();
  function pintar(dt, seg) {
    comun.seg.value = seg; const r = sec.getBoundingClientRect(), meta = clamp(-r.top / (r.height - innerHeight), 0, 1); p += (meta - p) * Math.min(1, dt * 6); paralaje.x += (paralaje.meta - paralaje.x) * Math.min(1, dt * 3);
    const talla = lerp(0.32, 1, tramo(p, 0.06, 0.5)) * (movil ? 2.5 : 2.1); rodar(dt, seg); mTranque.uniforms.f.value = 0.5 + Math.sin(seg * 1.3) * 0.06;
    quieto += dt; if (quieto > 2.4 && pedidos.length < 4 && p > 0.2) { const l = visibles(); if (l.length) { pedir(l[Math.floor(azar() * l.length)], false); } quieto = 0; }      // si nadie toca, pide sola
    for (const b of barberos) {
      b.luz.scale.setScalar(talla * 2); b.s.scale.setScalar(talla * (b.ruta ? 1.12 : 1)); b.s.position.y = 0.12 + Math.abs(Math.sin(seg * (b.ruta ? 7 : 1.4) + b.late)) * (b.ruta ? 0.12 : 0.07);
      if (b.ruta) {
        const R = b.ruta; b.va = Math.min(R.largo, b.va + dt * 5.2 * Math.min(1, 0.35 + b.va, 0.3 + (R.largo - b.va))); while (R.i < R.ac.length - 2 && R.ac[R.i + 1] < b.va) { R.i++; }
        b.g.position.lerpVectors(R.pts[R.i], R.pts[R.i + 1], (b.va - R.ac[R.i]) / Math.max(1e-4, R.ac[R.i + 1] - R.ac[R.i]));
        b.cinta.material.uniforms.va.value = b.va; b.cinta.material.uniforms.fin.value = 1; if (b.va >= R.largo - 0.02) { llegar(b); }
      } else if (b.cinta.visible) { const f = b.cinta.material.uniforms.fin; f.value -= dt * 0.8; if (f.value <= 0) { b.cinta.visible = false; } }
    }
    for (let i = pedidos.length - 1; i >= 0; i--) {
      const q = pedidos[i]; q.t += dt; let e = Math.min(1, q.t * 3); e = 1 + 2.7 * (e - 1) ** 3 + 1.7 * (e - 1) ** 2;
      if (q.llego) { q.llego += dt; const f = Math.min(1, q.llego * 0.9); q.onda.scale.setScalar(1 + f * 4); q.onda.material.opacity = 1 - f; e *= Math.max(0, 1 - q.llego * 4); }       // la casa le cede el sitio al barbero
      else { const f = (q.t * 0.75) % 1; q.onda.scale.setScalar(0.4 + f * 1.9); q.onda.material.opacity = (1 - f) * (q.deUsuario ? 1 : 0.55); }
      q.s.scale.setScalar(Math.max(0.001, e * talla * (q.deUsuario ? 1.15 : 0.85)));
      if (q.llego > 2.2) { scene.remove(q.g); pedidos.splice(i, 1); if (q.b) { q.b.pide = null; } repartir(); }
    }
    // Cámara: del tranque, a nivel de calle, a toda la ciudad
    const z = tramo(p, 0.06, 0.5), al = camera.aspect < 1, n = nodos[id(9, 1)]; a.set(n.x - 4.5 + p * 6, 1.25, n.z + 3.1); b0.set(n.x + 1.5 + p * 6, 0.95, n.z - 1);
    ojo.set(paralaje.x * 5 + (al ? -1 : 0), al ? 25 : 18.5, al ? 26 : 26.5); foco.set(al ? -1 : 0, 0, al ? -3.5 : -3.8); ojo.lerpVectors(a, ojo, z); ojo.y += Math.sin(z * Math.PI) * 2; foco.lerpVectors(b0, foco, tramo(p, 0.04, 0.42));
    camera.position.copy(ojo); camera.lookAt(foco);
    textos.forEach((x) => x.classList.toggle('is-ver', p >= +x.dataset.de && p < +x.dataset.a)); sec.classList.toggle('is-tocar', p > 0.45);
    if (tDecir > 0) { tDecir -= dt; if (tDecir <= 0) { estado.textContent = ''; } }
    renderer.render(scene, camera);
  }

  let visible = false, raf = 0, antes = 0, lentos = 0;
  const bucle = (ahora) => {
    const crudo = ahora - antes, dt = Math.min(crudo / 1000, 0.05); antes = ahora; pintar(dt, ahora / 1000);
    lentos = clamp(lentos + (crudo > 26 && crudo < 200 ? 1 : -0.5), 0, 40); if (lentos >= 40 && nitidez > 0.9) { nitidez = Math.max(0.85, nitidez * 0.8); renderer.setPixelRatio(nitidez); medir(); lentos = 0; }
    raf = requestAnimationFrame(bucle);
  };
  const mover = () => { if (visible && !document.hidden && !raf) { antes = performance.now(); raf = requestAnimationFrame(bucle); } else if ((!visible || document.hidden) && raf) { cancelAnimationFrame(raf); raf = 0; } };
  new IntersectionObserver(([e]) => { visible = e.isIntersecting; mover(); }, { rootMargin: '5% 0px' }).observe(sec); document.addEventListener('visibilitychange', mover);
  pintar(1, 0); sec.classList.add('is-lista');
}
