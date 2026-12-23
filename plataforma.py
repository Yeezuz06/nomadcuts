"""
Paso de la web anterior a la plataforma nueva, desde el panel y sin tocar claves.

· Nada ocurre al arrancar: Jesús lo pide en /admin/plataforma. `avanzar` trabaja por tramos cortos y se puede repetir.
· Orden: copia de TODAS las tablas dentro de la base → migraciones → carga inicial → encendido.
· El encendido es una marca en la base. Quitarla devuelve la web anterior al instante, sin borrar nada.
· Lo que esté escrito a mano en una variable de entorno manda sobre la marca.
"""
import base64
import gzip
import json
import os
import time

import config
import db as dbmod

INTERRUPTORES = ('WEB_NUEVA', 'AGENDA_MULTIPLE', 'PORTAL_PROFESIONALES', 'UX03_PILOTO', 'POSTULACIONES', 'EXIGIR_EVALUACION',
                 'LIQUIDACIONES_SIMULADAS', 'AVISOS_REALES')
AJUSTES = {'MARGEN_SIN_MEDIR_MIN': 45}                             # margen entre citas mientras no haya tiempos medidos
_ORIGINAL = {n: getattr(config, n) for n in (*INTERRUPTORES, *AJUSTES)}
_FIJADOS = {n for n in _ORIGINAL if (os.environ.get(n) or '').strip()}
_visto = {'en': None, 'lista': False}
CARPETA = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'inicial', 'jesus')
PERFIL = {
    'nombre': 'Jesús Vásquez', 'slug': 'jesus', 'especialidades': 'Fade, Texturas',
    'descripcion': 'Fundador de NomadCuts. Fades y cortes a domicilio en Don Bosco, Juan Díaz, Brisas del Golf y áreas cercanas.',
    'zonas_texto': 'Don Bosco, Juan Díaz, Brisas del Golf y áreas cercanas',
    'cubre': ('juan-diaz', 'panama-este', 'brisas'), 'abre': ('Juan Díaz', 'Don Bosco', 'Brisas del Golf', 'Brisas del Norte'),
    'fotos': (('perfil.jpg', 'Foto de Jesús Vásquez'), ('trabajo-1.jpg', 'Fade con volumen afro y contorno definido'),
              ('trabajo-2.jpg', 'Fade con textura natural arriba'), ('trabajo-3.jpg', 'Fade medio con cabello corto peinado')),
}
HORARIO = ('09:00', '18:00')                                       # lunes a domingo, indicado por Jesús (22/12/2026)


# ── Marca de encendido ───────────────────────────────────────
def _marca(db, clave):
    if not dbmod.tiene_tabla(db, 'plataforma_estado'):
        return None
    f = db.execute('SELECT valor FROM plataforma_estado WHERE clave=?', (clave,)).fetchone()
    return f[0] if f else None


def _marcar(db, clave, valor):
    db.execute('CREATE TABLE IF NOT EXISTS plataforma_estado (clave TEXT PRIMARY KEY, valor TEXT NOT NULL)')
    db.execute('DELETE FROM plataforma_estado WHERE clave=?', (clave,))
    db.execute('INSERT INTO plataforma_estado (clave, valor) VALUES (?, ?)', (clave, valor))
    db.commit()


def lista(db):
    return _marca(db, 'encendida') == '1'


def _poner(encendida):
    for n, original in _ORIGINAL.items():
        if n not in _FIJADOS:
            setattr(config, n, AJUSTES.get(n, True) if encendida else original)


def sincronizar(db, cada=15):
    """Antes de cada petición: aplica la marca (se relee como mucho cada `cada` segundos)."""
    ahora = time.monotonic()
    if _visto['en'] is not None and ahora - _visto['en'] < cada:
        return
    nueva = lista(db)
    if nueva or _visto['lista']:
        _poner(nueva)
    _visto.update(en=ahora, lista=nueva)


def encender(db, si=True):
    if si and pendientes(db):
        raise RuntimeError('faltan pasos')
    _marcar(db, 'encendida', '1' if si else '0')
    _poner(si)
    _visto.update(en=time.monotonic(), lista=si)


# ── Copia ────────────────────────────────────────────────────
def tablas(db):
    if hasattr(db, '_conn'):
        q = "SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY 1"
    else:
        q = "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'respaldo__%' ORDER BY 1"
    return [f[0] for f in db.execute(q).fetchall()]


def descargar(db):
    """Copia completa en JSON comprimido, para guardarla en la computadora de Jesús. Contiene datos de clientes."""
    def plano(v):
        if isinstance(v, (bytes, memoryview)):
            return {'base64': base64.b64encode(bytes(v)).decode()}
        return v if v is None or isinstance(v, (int, float, str, bool)) else str(v)
    todo = {}
    for t in tablas(db):
        cur = db.execute(f'SELECT * FROM "{t}"')
        todo[t] = [{k: plano(f[k]) for k in f.keys()} for f in cur.fetchall()]
    return gzip.compress(json.dumps({'formato': 1, 'tablas': todo}, ensure_ascii=False).encode())


def copiar_en_base(db, ahora):
    """Duplica cada tabla dentro de la misma base y comprueba que tienen las mismas filas. Todo o nada."""
    sello, pg, total = ahora.strftime('%Y%m%d_%H%M%S'), hasattr(db, '_conn'), 0
    originales = tablas(db)
    try:
        if pg:
            db.execute('CREATE SCHEMA IF NOT EXISTS respaldo')
        for t in originales:
            copia = f'respaldo."{t}__{sello}"' if pg else f'"respaldo__{t}__{sello}"'
            db.execute(f'CREATE TABLE {copia} AS SELECT * FROM "{t}"')
            a, b = (db.execute(f'SELECT COUNT(*) FROM {x}').fetchone()[0] for x in (f'"{t}"', copia))
            if a != b:
                raise RuntimeError(f'la copia de {t} no coincide')
            total += a
        db.commit()
    except Exception:
        db.rollback()
        raise
    _marcar(db, 'copia', json.dumps({'en': ahora.isoformat(timespec='minutes'), 'tablas': len(originales), 'filas': total}))


def copia(db):
    v = _marca(db, 'copia')
    return json.loads(v) if v else None


# ── Pasos ────────────────────────────────────────────────────
def _migraciones(db):
    from migraciones import registro
    return [n for n in registro.ORDEN if not registro.modulo(n).aplicada(db)]


def pendientes(db):
    r = [] if copia(db) else ['copia']
    r += _migraciones(db)
    return r + ([] if _marca(db, 'carga') == '1' else ['carga'])


def _cargar(db, ahora):
    """Titular, zonas, horario, perfil y tarifa. Cada paso mira lo que ya hay: repetirla no duplica."""
    import agenda
    import cobertura_lanzamiento as CL
    import liquidaciones as LQ
    import logistica as LG
    import profesionales as PR
    import sugerencias as SG
    import web as WB
    u = 'admin'
    datos = {'nombre': PERFIL['nombre'], 'rol': 'titular', 'servicios': list(PR.CATALOGO), 'especialidad': PERFIL['especialidades'],
             'zonas': PERFIL['zonas_texto'], 'contacto': ''}
    t = PR.titular(db)
    pid = t['id'] if t else PR.crear(db, datos, u, ahora)
    agenda.cambiar_modo(db, 'multiple', u, ahora)
    zonas = CL.cargar(db, u, ahora)['zonas']
    LG.fijar_cobertura(db, pid, [zonas[c] for c in PERFIL['cubre']])
    LG.fijar_semana(db, pid, [(d, *HORARIO) for d in range(7)], ahora)
    db.execute('UPDATE horario SET activo=1, hora_inicio=?, hora_fin=?', HORARIO)
    db.commit()
    for nombre in PERFIL['abre']:
        CL.abrir(db, nombre, u, ahora)
    if not LQ.tarifas(db):
        LQ.crear_tarifa(db, '20', ahora.date().isoformat(), '20 % para NomadCuts, decidido por Jesús el 22/12/2026', u, ahora)
    if db.execute('SELECT 1 FROM perfiles_publicos WHERE profesional_id=?', (pid,)).fetchone() is None:
        WB.guardar_perfil(db, pid, PERFIL['slug'], PERFIL['nombre'], PERFIL['descripcion'], PERFIL['especialidades'], False, u, ahora)
    if not WB.imagenes(db, pid):
        for i, (archivo, texto) in enumerate(PERFIL['fotos']):
            with open(os.path.join(CARPETA, archivo), 'rb') as fh:
                img = WB.subir_imagen(db, pid, archivo, fh.read(), texto, u, ahora)
            if i == 0:
                WB.elegir_foto(db, img, u, ahora)
    WB.guardar_perfil(db, pid, PERFIL['slug'], PERFIL['nombre'], PERFIL['descripcion'], PERFIL['especialidades'], True, u, ahora)
    WB.revisar_perfil(db, pid, 'aprobado', u, ahora)
    for img in WB.imagenes(db, pid):
        WB.autorizar_imagen(db, img['id'], True, False, False, 'Fotos enviadas por Jesús para su perfil', u, ahora)
        WB.revisar_imagen(db, img['id'], 'publicada', u, ahora)
    # Las citas futuras ya reservadas las atiende Jesús: así su hora sigue ocupada en la agenda nueva
    for f in db.execute("SELECT id FROM citas WHERE fecha >= ? AND estado IN ('pendiente_pago','por_revisar','confirmada') ORDER BY id",
                        (ahora.date().isoformat(),)).fetchall():
        if PR.responsable(db, f[0]) is None:
            try:
                PR.asignar(db, f[0], pid, 0, u, ahora, zona_validada=True)
            except PR.AsignacionInvalida as e:
                print(f'[plataforma] cita #{f[0]} por asignar a mano: {e}')


def avanzar(db, ahora, limite=12):
    """Hace los pasos que quepan en `limite` segundos. Devuelve los que faltan."""
    from migraciones import registro
    motor, t0 = 'postgres' if hasattr(db, '_conn') else 'sqlite', time.monotonic()
    if not copia(db):
        copiar_en_base(db, ahora)
    for n in _migraciones(db):
        if time.monotonic() - t0 > limite:
            return pendientes(db)
        registro.aplicar_una(db, motor, n, ahora)
    if _marca(db, 'carga') != '1':
        if time.monotonic() - t0 > limite / 3:                       # la carga va sola en su petición
            return pendientes(db)
        antes = {n: getattr(config, n) for n in INTERRUPTORES}
        try:
            for n in INTERRUPTORES:
                setattr(config, n, n != 'AVISOS_REALES')              # durante la carga no sale ningún aviso
            _cargar(db, ahora)
        finally:
            for n, v in antes.items():
                setattr(config, n, v)
        _marcar(db, 'carga', '1')
    return pendientes(db)
