"""
Solicitudes de barberos: formulario público → revisión de NomadCuts → perfil en evaluación.

· Apagado por defecto (`POSTULACIONES`; necesita la web nueva, el piloto de profesionales y la migración 0026).
· Enviar el formulario no crea ningún profesional ni publica nada. Sus fotos solo se ven en el panel.
· Con la 0028 el barbero crea su perfil completo él mismo (fotos, zonas, días, horas y contraseña), lo ve como lo verá el
  cliente en /mi-perfil y puede corregirlo hasta que se revise. `publicar` lo deja listo en un solo paso.
· Aprobar crea un invitado EN EVALUACIÓN y su ficha en borrador, con las fotos que Jesús marcó. Para salir en la web faltan los
  pasos de siempre: revisión en persona, evaluación de calidad, habilitar y publicar la ficha.
· Rechazar borra las fotos.
"""
import json
import os
import re
import secrets
import unicodedata

from datetime import timedelta

from werkzeug.security import check_password_hash, generate_password_hash

import agenda
import config
import crm
import db as dbmod
import imagenes as IM
import operacion
import portal
import profesionales as PR
import reservas
import seguimiento
import sugerencias
import web

MIN_TRABAJOS, MAX_TRABAJOS = 3, 8
DIAS = ('Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo')
VIGENCIA_DIAS = 180                              # la verificación se repite a los seis meses
ERRORES = {
    'nombre': 'Escribe tu nombre y apellido.',
    'telefono': 'Escribe un WhatsApp válido, por ejemplo 6000-0000.',
    'sectores': 'Dinos en qué sectores puedes atender.',
    'experiencia': 'Escribe tus años de experiencia, de 0 a 60.',
    'servicios': 'Marca al menos un servicio.',
    'instagram': 'Escribe solo tu usuario de Instagram.',
    'foto': 'Sube tu foto de perfil: JPG, PNG o WEBP de hasta 3 MB.',
    'trabajos': f'Sube entre {MIN_TRABAJOS} y {MAX_TRABAJOS} fotos de tus trabajos: JPG, PNG o WEBP de hasta 3 MB cada una.',
    'zonas': 'Marca al menos una zona.',
    'horario': 'Marca tus días y una hora de salida posterior a la de entrada.',
    'contrasena': f'Escribe la misma contraseña dos veces, de {portal.CLAVE_MINIMA} caracteres o más.',
    'clientes': 'Dinos si se reconoce a algún cliente. Sin su permiso, no subas esa foto.',
    'autoriza': 'Necesitamos tu autorización para revisar y publicar tu perfil.',
}
MENSAJES = {
    'no_existe': 'Esa solicitud no existe.', 'ya_revisada': 'Esa solicitud ya se revisó.',
    'verificado': 'Para publicarlo, confirma que viste su trabajo en persona.',
    'sin_foto': 'Para publicarlo, marca su foto de perfil y al menos un trabajo.',
    'incompleta': 'Se aprobó, pero no se pudo publicar. Revisa los pasos pendientes.',
    'confirmar': 'Marca la casilla para confirmar que se borrarán las fotos.',
}
ESTADOS = {'enviada': 'Por revisar', 'aprobada': 'Aprobada', 'rechazada': 'Rechazada'}


class PostulacionInvalida(Exception):
    def __init__(self, codigo, errores=None):
        self.codigo, self.errores = codigo, errores or {}
        super().__init__(MENSAJES.get(codigo, codigo))


def disponible(db):
    return web.disponible(db) and dbmod.tiene_tabla(db, 'postulaciones')


def activa(db):
    return bool(config.POSTULACIONES) and web.activa(db) and disponible(db) and PR.activo(db)


def con_perfil(db):
    """0028: el barbero elige zonas y horario y crea su acceso en el mismo formulario."""
    return dbmod.tiene_tabla(db, 'postulacion_perfiles') and bool(agenda.zonas(db))


def zonas(db):
    """Zonas que puede elegir, con los nombres de sus sectores (también los que aún no están abiertos a clientes)."""
    todos = sugerencias.sectores(db, todos=True)
    return [dict(z, sectores=[s for s in todos if s['zona_id'] == z['id']]) for z in agenda.zonas(db)]


def _txt(ahora):
    return ahora.isoformat(timespec='seconds')


def _linea(v, tope):
    return ' '.join((v or '').split())[:tope]


def _foto(contenido):
    if not contenido or len(contenido) > web.MAX_BYTES:
        raise IM.ImagenInvalida('tamano')
    return IM.limpiar(contenido)


def _horario(db, f, e):
    """(zonas, semana) elegidas; anota en `e` lo que falte."""
    validas = {z['id'] for z in agenda.zonas(db)}
    zs = sorted({int(z) for z in f.getlist('zonas') if z.isdigit() and int(z) in validas})
    dias = sorted({int(d) for d in f.getlist('dias') if d in tuple('0123456')})
    i, h = reservas.normalizar_hora(f.get('desde')), reservas.normalizar_hora(f.get('hasta'))
    if not zs:
        e['zonas'] = 1
    if not dias or not i or not h or i >= h:
        e['horario'] = 1
    return zs, [[d, i, h] for d in dias]


def _nombres(db, ids):
    return ', '.join(z['nombre'] for z in agenda.zonas(db) if z['id'] in ids)[:200]


def validar(f, servicios, foto, trabajos, db=None):
    """(datos, fotos limpias) o PostulacionInvalida con un mensaje por campo."""
    e, d = {}, {
        'nombre': _linea(f.get('nombre'), 80), 'telefono': crm.normalizar_tel(f.get('telefono')), 'sectores': _linea(f.get('sectores'), 200),
        'especialidades': _linea(f.get('especialidades'), 80), 'descripcion': (f.get('descripcion') or '').strip()[:600],
        'instagram': _linea(f.get('instagram'), 80).lstrip('@'),
        'servicios': [s for s in PR.CATALOGO if s in set(servicios)],
    }
    if len(d['nombre']) < 2:
        e['nombre'] = 1
    if not seguimiento.tel_valido(d['telefono']):
        e['telefono'] = 1
    if db is not None and con_perfil(db):
        d['zonas'], d['semana'] = _horario(db, f, e)
        d['sectores'] = _nombres(db, d['zonas'])
        c = f.get('contrasena') or ''
        if not portal.CLAVE_MINIMA <= len(c) <= 200 or c != f.get('contrasena2'):
            e['contrasena'] = 1
        if 'telefono' not in e and _ocupado(db, d['telefono']):
            e['telefono'] = 'Ya hay un perfil con este WhatsApp. Entra con tu contraseña.'
    elif not d['sectores']:
        e['sectores'] = 1
    x = (f.get('experiencia') or '').strip()
    if re.fullmatch(r'[0-9]{1,2}', x) and int(x) <= 60:
        d['experiencia'] = int(x)
    else:
        e['experiencia'] = 1
    if not d['servicios']:
        e['servicios'] = 1
    if d['instagram'] and not re.fullmatch(r'[A-Za-z0-9._]{1,30}', d['instagram']):
        e['instagram'] = 1
    if f.get('clientes') not in ('no', 'con_permiso'):
        e['clientes'] = 1
    if f.get('autoriza') != '1':
        e['autoriza'] = 1
    fotos = []
    try:
        fotos.append(('perfil', *_foto(foto)))
    except IM.ImagenInvalida:
        e['foto'] = 1
    try:
        if not MIN_TRABAJOS <= len(trabajos) <= MAX_TRABAJOS:
            raise IM.ImagenInvalida('cantidad')
        fotos += [('trabajo', *_foto(t)) for t in trabajos]
    except IM.ImagenInvalida:
        e['trabajos'] = 1
    if e:
        raise PostulacionInvalida('datos', {k: ERRORES[k] if v == 1 else v for k, v in e.items()})
    d['con_clientes'] = 1 if f.get('clientes') == 'con_permiso' else 0
    return d, fotos


def _ocupado(db, tel):
    return bool(db.execute('SELECT 1 FROM postulacion_perfiles WHERE usuario=?', (tel,)).fetchone()
                or db.execute('SELECT 1 FROM portal_cuentas WHERE usuario=?', (tel,)).fetchone())


def _borrar(archivos):
    for a in archivos:
        try:
            os.remove(os.path.join(web.carpeta(), a))
        except FileNotFoundError:
            pass


def enviar(db, clave, f, servicios, foto, trabajos, ahora):
    """Guarda la solicitud completa o nada. Reenviar el mismo formulario devuelve la que ya existe."""
    if not re.fullmatch(r'[\w-]{20,64}', clave or ''):
        raise PostulacionInvalida('datos', {'autoriza': 'La página expiró. Vuelve a abrir el formulario.'})
    ya = db.execute('SELECT id FROM postulaciones WHERE clave=?', (clave,)).fetchone()
    if ya:
        return ya[0]
    d, fotos = validar(f, servicios, foto, trabajos, db)
    cifrada = generate_password_hash(f['contrasena'], method=portal.METODO_HASH) if 'semana' in d else ''
    escritos = []
    try:
        for tipo, b, ext in fotos:
            escritos.append(f'sol-{secrets.token_hex(12)}{ext}')
        dbmod.iniciar_transaccion(db)
        for a, (_, b, _) in zip(escritos, fotos):
            web.guardar_foto(db, a, b, ahora)
        pid = db.execute('INSERT INTO postulaciones (clave, nombre, telefono, sectores, experiencia, servicios, especialidades, '
                         'descripcion, instagram, autoriza_en, creada_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                         (clave, d['nombre'], d['telefono'], d['sectores'], d['experiencia'], '|'.join(d['servicios']),
                          d['especialidades'], d['descripcion'], d['instagram'], _txt(ahora), _txt(ahora))).lastrowid
        for a, (tipo, _, _) in zip(escritos, fotos):
            c = d['con_clientes'] if tipo == 'trabajo' else 0
            db.execute('INSERT INTO postulacion_imagenes (postulacion_id, tipo, archivo, aparece_cliente, autoriza_cliente) '
                       'VALUES (?, ?, ?, ?, ?)', (pid, tipo, a, c, c))
        if cifrada:
            db.execute('INSERT INTO postulacion_perfiles (postulacion_id, zonas, semana, usuario, clave_hash, actualizado_en) '
                       'VALUES (?, ?, ?, ?, ?, ?)', (pid, json.dumps(d['zonas']), json.dumps(d['semana']), d['telefono'], cifrada, _txt(ahora)))
        db.commit()
        return pid
    except Exception:
        db.rollback()
        _borrar(escritos)
        ya = db.execute('SELECT id FROM postulaciones WHERE clave=?', (clave,)).fetchone()      # doble envío simultáneo
        if ya:
            return ya[0]
        if cifrada and _ocupado(db, d['telefono']):                                              # mismo WhatsApp, dos envíos a la vez
            raise PostulacionInvalida('datos', {'telefono': 'Ya hay un perfil con este WhatsApp. Entra con tu contraseña.'})
        raise


# ── El perfil visto y corregido por el propio barbero ────────

def _perfil(db, sid):
    f = db.execute('SELECT * FROM postulacion_perfiles WHERE postulacion_id=?', (sid,)).fetchone() \
        if dbmod.tiene_tabla(db, 'postulacion_perfiles') else None
    return dict(f, zonas=json.loads(f['zonas']), semana=json.loads(f['semana'])) if f else None


def autenticar(db, usuario, clave):
    """Solicitud de quien entra con su WhatsApp y su contraseña, o None. Mismo trabajo exista o no."""
    if not activa(db) or not con_perfil(db):
        return None
    f = db.execute('SELECT * FROM postulacion_perfiles WHERE usuario=?', (crm.normalizar_tel(usuario) or '-',)).fetchone()
    valido = check_password_hash(f['clave_hash'] if f else portal._hash_falso(), clave or '')
    return f['postulacion_id'] if f and valido else None


def mia(db, sid):
    """Lo que ve el barbero: su solicitud y cómo quedará su ficha. None si ya no existe (rechazada) o no tiene acceso."""
    if not activa(db) or not str(sid or '').isdigit():
        return None
    x = _perfil(db, sid)
    p = db.execute('SELECT * FROM postulaciones WHERE id=?', (sid,)).fetchone()
    if not x or not p or p['estado'] != 'enviada':
        return None
    fotos = [dict(i) for i in db.execute('SELECT id, tipo FROM postulacion_imagenes WHERE postulacion_id=? ORDER BY id', (sid,)).fetchall()]
    return dict(p, servicios=p['servicios'].split('|'), zonas=x['zonas'], semana=x['semana'], publico=p['nombre'].split()[0],
                nombres_zonas=[z['nombre'] for z in agenda.zonas(db) if z['id'] in x['zonas']],
                chips=[c.strip() for c in p['especialidades'].split(',') if c.strip()],
                foto=next((i['id'] for i in fotos if i['tipo'] == 'perfil'), None), trabajos=[i['id'] for i in fotos if i['tipo'] == 'trabajo'])


def cuenta_aprobada(db, sid):
    """Cuenta del portal nacida de esa solicitud, si ya la aprobaron y sigue activa."""
    if not sid or not activa(db) or not portal.activo(db):
        return None
    p = db.execute("SELECT profesional_id FROM postulaciones WHERE id=? AND estado='aprobada'", (sid,)).fetchone()
    c = portal.cuenta_de_prof(db, p[0]) if p else None
    return c if c and c['estado'] == 'activa' else None


def corregir(db, sid, f, ahora):
    """El barbero corrige textos, servicios, zonas y horario mientras su perfil está en revisión."""
    e = {}
    zs, sem = _horario(db, f, e)
    servicios = [s for s in PR.CATALOGO if s in set(f.getlist('servicios'))]
    if not servicios:
        e['servicios'] = 1
    if e:
        raise PostulacionInvalida('datos', {k: ERRORES[k] for k in e})
    dbmod.iniciar_transaccion(db)
    try:
        if db.execute("UPDATE postulaciones SET especialidades=?, descripcion=?, servicios=?, sectores=? WHERE id=? AND estado='enviada'",
                      (_linea(f.get('especialidades'), 80), (f.get('descripcion') or '').strip()[:600], '|'.join(servicios),
                       _nombres(db, zs), sid)).rowcount != 1:
            raise PostulacionInvalida('ya_revisada')
        db.execute('UPDATE postulacion_perfiles SET zonas=?, semana=?, actualizado_en=? WHERE postulacion_id=?',
                   (json.dumps(zs), json.dumps(sem), _txt(ahora), sid))
        db.commit()
    except Exception:
        db.rollback()
        raise


# ── Revisión ─────────────────────────────────────────────────

def pendientes(db):
    return db.execute("SELECT COUNT(*) FROM postulaciones WHERE estado='enviada'").fetchone()[0] if disponible(db) else 0


def listar(db):
    """Solicitudes con sus fotos: primero las que faltan por revisar, de la más antigua a la más nueva."""
    filas = [dict(x) for x in db.execute("SELECT * FROM postulaciones ORDER BY CASE estado WHEN 'enviada' THEN 0 ELSE 1 END, "
                                         "CASE estado WHEN 'enviada' THEN id ELSE -id END").fetchall()]
    fotos = [dict(x) for x in db.execute('SELECT * FROM postulacion_imagenes ORDER BY id').fetchall()]
    for p in filas:
        p['servicios'] = p['servicios'].split('|')
        p['fotos'] = [x for x in fotos if x['postulacion_id'] == p['id']]
        x = _perfil(db, p['id']) if p['estado'] == 'enviada' else None
        p['semana'] = x and x['semana']
        p['cerrados'] = [s for z in zonas(db) if x and z['id'] in x['zonas'] for s in z['sectores'] if not s['activo']]
        p['repetida'] = sum(q['telefono'] == p['telefono'] for q in filas) > 1
        p['pasos'] = _pasos(db, p['profesional_id']) if p['estado'] == 'aprobada' else None
    return filas


def _pasos(db, pid):
    prof = PR.obtener(db, pid)
    ficha = db.execute('SELECT estado FROM perfiles_publicos WHERE profesional_id=?', (pid,)).fetchone()
    return [('Revisión en persona', bool(PR.revision_completa(PR.ultima_revision(db, pid)))),
            ('Habilitado para recibir citas', bool(prof and prof['estado'] == 'habilitado')),
            ('Ficha publicada', bool(ficha and ficha[0] == 'aprobado' and prof and prof['estado'] == 'habilitado'))]


def foto(db, img_id, sid=None):
    """(ruta, tipo) para el panel, o para su dueño con `sid`; None si no existe o no es suya."""
    f = db.execute('SELECT archivo, postulacion_id FROM postulacion_imagenes WHERE id=?', (img_id,)).fetchone() if disponible(db) else None
    ruta = web.ruta_foto(db, f[0]) if f and sid in (None, f[1]) else None
    return (ruta, web.EXTENSIONES[os.path.splitext(f[0])[1]]) if ruta else None


def _slug(db, nombre):
    t = unicodedata.normalize('NFD', nombre.lower())
    base = re.sub(r'[^a-z0-9]+', '-', ''.join(c for c in t if not unicodedata.combining(c))).strip('-')[:30].strip('-')
    base = base if len(base) >= 3 else f'barbero-{base}'.strip('-')
    s, n = base, 1
    while db.execute('SELECT 1 FROM perfiles_publicos WHERE slug=?', (s,)).fetchone():
        n += 1
        s = f'{base}-{n}'
    return s


def _tomar(db, sid, estado, nota, usuario, ahora, pid=None):
    if db.execute("UPDATE postulaciones SET estado=?, nota=?, profesional_id=?, revisada_por=?, revisada_en=? WHERE id=? AND "
                  "estado='enviada'", (estado, _linea(nota, 300), pid, usuario, _txt(ahora), sid)).rowcount != 1:
        raise PostulacionInvalida('ya_revisada')


def aprobar(db, sid, elegidas, nota, usuario, ahora):
    """Crea el perfil EN EVALUACIÓN y la ficha en borrador. `elegidas`: fotos que podrán verse cuando se publique la ficha."""
    def op():
        p = db.execute('SELECT * FROM postulaciones WHERE id=?', (sid,)).fetchone()
        if not p:
            raise PostulacionInvalida('no_existe')
        if p['estado'] != 'enviada':
            raise PostulacionInvalida('ya_revisada')
        pid = PR.insertar(db, {'nombre': p['nombre'], 'especialidad': p['especialidades'], 'servicios': p['servicios'].split('|'),
                               'zonas': p['sectores'], 'contacto': p['telefono']}, 'invitado', usuario, ahora)
        _tomar(db, sid, 'aprobada', nota, usuario, ahora, pid)
        publico = p['nombre'].split()[0]
        db.execute('INSERT INTO perfiles_publicos (profesional_id, slug, nombre_publico, descripcion, especialidades, autoriza, '
                   'autoriza_en, actualizado_en) VALUES (?, ?, ?, ?, ?, 1, ?, ?)',
                   (pid, _slug(db, publico), publico, p['descripcion'], p['especialidades'], p['autoriza_en'], _txt(ahora)))
        for i in db.execute('SELECT * FROM postulacion_imagenes WHERE postulacion_id=? ORDER BY id', (sid,)).fetchall():
            img = db.execute(
                'INSERT INTO perfil_imagenes (profesional_id, archivo, descripcion, autoriza_profesional, aparece_cliente, '
                'autoriza_cliente, autorizacion_nota, estado, subida_por, subida_en, revisado_por, revisado_en) '
                'VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?)',
                (pid, i['archivo'], f"{'Foto' if i['tipo'] == 'perfil' else 'Trabajo'} de {publico}", i['aparece_cliente'],
                 i['autoriza_cliente'], f'Declarado en la solicitud {sid}', 'publicada' if i['id'] in elegidas else 'pendiente',
                 f'solicitud:{sid}', p['creada_en'], usuario, _txt(ahora))).lastrowid
            if i['tipo'] == 'perfil':
                db.execute('INSERT INTO perfil_fotos (profesional_id, imagen_id, elegida_por, elegida_en) VALUES (?, ?, ?, ?)',
                           (pid, img, usuario, _txt(ahora)))
        x = _perfil(db, sid)
        if x:                                                   # lo que él eligió: zonas, horario y su acceso al portal
            for z in x['zonas']:
                db.execute('INSERT INTO profesional_zonas (profesional_id, zona_id) VALUES (?, ?)', (pid, z))
            for d, i, h in x['semana']:
                db.execute('INSERT INTO disponibilidad_semanal (profesional_id, dia, inicio, fin) VALUES (?, ?, ?, ?)', (pid, d, i, h))
            if not db.execute('SELECT 1 FROM portal_cuentas WHERE usuario=? OR profesional_id=?', (x['usuario'], pid)).fetchone():
                db.execute("INSERT INTO portal_cuentas (profesional_id, usuario, clave_hash, estado, creada_en, creada_por, activada_en) "
                           "VALUES (?, ?, ?, 'activa', ?, ?, ?)", (pid, x['usuario'], x['clave_hash'], _txt(ahora), usuario, _txt(ahora)))
            db.execute('DELETE FROM postulacion_perfiles WHERE postulacion_id=?', (sid,))
        return pid
    return PR._transaccion(db, op)


def publicar(db, sid, elegidas, verificado, abrir, nota, usuario, ahora):
    """Un solo paso: aprobar, registrar que se vio su trabajo en persona, habilitar y publicar su ficha."""
    if not verificado:
        raise PostulacionInvalida('verificado')
    tipos = [i['tipo'] for i in db.execute('SELECT id, tipo FROM postulacion_imagenes WHERE postulacion_id=?', (sid,)).fetchall()
             if i['id'] in elegidas]
    if not {'perfil', 'trabajo'} <= set(tipos):
        raise PostulacionInvalida('sin_foto')
    cerrados = next((p['cerrados'] for p in listar(db) if p['id'] == sid), []) if abrir else []
    pid = aprobar(db, sid, elegidas, nota, usuario, ahora)
    try:
        p = PR.obtener(db, pid)
        PR.registrar_revision(db, pid, 1, 1, 1, nota or 'Verificado en persona', usuario, ahora)
        operacion.evaluar_calidad(db, pid, {
            'herramientas': 1, 'higiene': 1, 'presentacion': 1, 'puntualidad': 1, 'servicios': p['servicios'].split('|'),
            'evidencia': nota or 'Verificado en persona', 'resultado': 'apto', 'notas': '',
            'vigente_hasta': (ahora + timedelta(days=VIGENCIA_DIAS)).date().isoformat()}, usuario, ahora)
        PR.cambiar_estado_prof(db, pid, 'habilitado', p['version'], usuario, ahora)
        web.revisar_perfil(db, pid, 'aprobado', usuario, ahora)
        for s in cerrados:
            sugerencias.guardar_sector(db, s['nombre'], s['tipo'], s['referencia'], s['zona_id'], usuario, ahora, sector_id=s['id'], activo_=True)
    except (PR.AsignacionInvalida, operacion.OperacionInvalida, web.WebInvalida, sugerencias.SugerenciaInvalida):
        raise PostulacionInvalida('incompleta')
    return pid


def rechazar(db, sid, confirmo, nota, usuario, ahora):
    if not confirmo:
        raise PostulacionInvalida('confirmar')
    dbmod.iniciar_transaccion(db)
    try:
        _tomar(db, sid, 'rechazada', nota, usuario, ahora)
        archivos = [x[0] for x in db.execute('SELECT archivo FROM postulacion_imagenes WHERE postulacion_id=?', (sid,)).fetchall()]
        db.execute('DELETE FROM postulacion_imagenes WHERE postulacion_id=?', (sid,))
        if dbmod.tiene_tabla(db, 'postulacion_perfiles'):
            db.execute('DELETE FROM postulacion_perfiles WHERE postulacion_id=?', (sid,))
            for a in archivos:
                db.execute('DELETE FROM fotos_guardadas WHERE archivo=?', (a,))
        db.commit()
    except Exception:
        db.rollback()
        raise
    _borrar(archivos)
