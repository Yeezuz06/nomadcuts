"""
Web pública nueva (documento maestro · W1). Activable con WEB_NUEVA (apagada por defecto) + migración 0016.

· Fichas públicas: se muestran SOLO con autorización del profesional y aprobación administrativa. Nunca muestran
  teléfono, correo, notas internas, revisiones ni motivos de suspensión; un perfil pausado o suspendido desaparece.
· Portafolio: cada imagen con autorización registrada (y la del cliente si aparece alguien). Publicar exige ambas;
  retirar es inmediato. Los archivos viven en una carpeta local (PORTAFOLIO_DIR) y se sirven solo si están publicados.
· Disponibilidad pública: LECTURA PURA (nunca escribe en GET). Reutiliza la regla única de agenda/reservas.
"""

import os
import re
import secrets
from datetime import timedelta

import config
import db as dbmod
import imagenes as IM
import reservas

MENSAJES = {
    'sin_migracion': 'La web nueva necesita la migración 0016.',
    'slug': 'El enlace público solo admite minúsculas, números y guiones (3 a 40).',
    'slug_usado': 'Ese enlace público ya lo usa otro perfil.',
    'nombre': 'Escribe el nombre público.',
    'sin_autorizacion': 'Falta la autorización del profesional para publicar su ficha.',
    'perfil_no_habilitado': 'Solo se publican perfiles habilitados.',
    'imagen_autorizacion': 'Para publicar la imagen falta la autorización del profesional y, si aparece un cliente, '
                           'también la del cliente.',
    'archivo': 'Sube una imagen JPG, PNG o WEBP de hasta 3 MB.',
    'no_existe': 'No existe.',
}
EXTENSIONES = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp'}
MAX_BYTES = 3 * 1024 * 1024
SLUG_RE = re.compile(r'^[a-z0-9](?:[a-z0-9-]{1,38})[a-z0-9]$')
DIAS_ALTERNATIVOS = 6


class WebInvalida(Exception):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(MENSAJES.get(codigo, codigo))


def disponible(db):
    try:
        return dbmod.tiene_tabla(db, 'perfiles_publicos')
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


def activa(db):
    return bool(getattr(config, 'WEB_NUEVA', False)) and disponible(db)


def _exigir(db):
    if not disponible(db):
        raise WebInvalida('sin_migracion')


def _txt(ahora):
    return ahora.isoformat(timespec='seconds')


def carpeta():
    ruta = getattr(config, 'PORTAFOLIO_DIR', '') or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                   'instance', 'portafolio')
    os.makedirs(ruta, exist_ok=True)
    return ruta


def guardar_foto(db, archivo, contenido, ahora):
    """Escribe la foto en disco y en la base (0028), dentro de la transacción de quien llama. En el servidor el disco se
    vacía en cada publicación: la copia buena es la de la base."""
    with open(os.path.join(carpeta(), archivo), 'wb') as fh:
        fh.write(contenido)
    if dbmod.tiene_tabla(db, 'fotos_guardadas'):
        db.execute('INSERT INTO fotos_guardadas (archivo, contenido, creada_en) VALUES (?, ?, ?)', (archivo, contenido, _txt(ahora)))


def ruta_foto(db, archivo):
    """Ruta de la foto en disco (recuperada de la base si falta) o None."""
    ruta = os.path.join(carpeta(), archivo)
    if os.path.isfile(ruta):
        return ruta
    f = db.execute('SELECT contenido FROM fotos_guardadas WHERE archivo=?', (archivo,)).fetchone() \
        if dbmod.tiene_tabla(db, 'fotos_guardadas') else None
    if not f:
        return None
    tmp = f'{ruta}.{secrets.token_hex(4)}.tmp'                 # dos peticiones a la vez: nunca se sirve a medias
    with open(tmp, 'wb') as fh:
        fh.write(bytes(f[0]))
    os.replace(tmp, ruta)
    return ruta


# ── Perfiles públicos ────────────────────────────────────────

def guardar_perfil(db, pid, slug, nombre, descripcion, especialidades, autoriza, usuario, ahora):
    """Crear/editar. Editar un perfil aprobado lo devuelve a borrador (vuelve a revisión)."""
    _exigir(db)
    import profesionales as PR
    if PR.obtener(db, pid) is None:
        raise WebInvalida('no_existe')
    slug = (slug or '').strip().lower()
    if not SLUG_RE.match(slug):
        raise WebInvalida('slug')
    nombre = ' '.join((nombre or '').split())[:60]
    if not nombre:
        raise WebInvalida('nombre')
    otro = db.execute('SELECT profesional_id FROM perfiles_publicos WHERE slug=?', (slug,)).fetchone()
    if otro and otro[0] != pid:
        raise WebInvalida('slug_usado')
    autoriza = 1 if autoriza else 0
    actual = db.execute('SELECT * FROM perfiles_publicos WHERE profesional_id=?', (pid,)).fetchone()
    datos = (slug, nombre, (descripcion or '').strip()[:600], (especialidades or '').strip()[:200], autoriza,
             (_txt(ahora) if autoriza and not (actual and actual['autoriza']) else (actual['autoriza_en'] if actual and autoriza else None)),
             _txt(ahora))
    if actual:
        db.execute("UPDATE perfiles_publicos SET slug=?, nombre_publico=?, descripcion=?, especialidades=?, autoriza=?, "
                   "autoriza_en=?, actualizado_en=?, estado='borrador', revisado_por=NULL, revisado_en=NULL "
                   "WHERE profesional_id=?", (*datos, pid))
    else:
        db.execute('INSERT INTO perfiles_publicos (slug, nombre_publico, descripcion, especialidades, autoriza, autoriza_en, '
                   'actualizado_en, profesional_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)', (*datos, pid))
    db.commit()


def revisar_perfil(db, pid, estado, usuario, ahora):
    """Aprobar (exige autorización y perfil habilitado) o retirar."""
    _exigir(db)
    import profesionales as PR
    f = db.execute('SELECT * FROM perfiles_publicos WHERE profesional_id=?', (pid,)).fetchone()
    if not f or estado not in ('aprobado', 'retirado'):
        raise WebInvalida('no_existe')
    if estado == 'aprobado':
        if not f['autoriza']:
            raise WebInvalida('sin_autorizacion')
        p = PR.obtener(db, pid)
        if not p or p['estado'] != 'habilitado':
            raise WebInvalida('perfil_no_habilitado')
    db.execute('UPDATE perfiles_publicos SET estado=?, revisado_por=?, revisado_en=? WHERE profesional_id=?',
               (estado, usuario, _txt(ahora), pid))
    db.commit()


def perfiles(db):
    if not disponible(db):
        return []
    return [dict(f) for f in db.execute('SELECT * FROM perfiles_publicos ORDER BY nombre_publico').fetchall()]


def _visibles(db):
    """Fichas aprobadas cuyo profesional sigue habilitado (si se pausa o suspende, desaparece sin explicar por qué)."""
    if not disponible(db):
        return []
    import profesionales as PR
    res = []
    for f in db.execute("SELECT * FROM perfiles_publicos WHERE estado='aprobado' AND autoriza=1 ORDER BY nombre_publico").fetchall():
        p = PR.obtener(db, f['profesional_id'])
        if p and p['estado'] == 'habilitado':
            res.append(dict(f))
    return res


def publicos(db):
    import agenda
    res, fotos = [], fotos_perfil(db)
    for f in _visibles(db):
        imgs = imagenes_publicadas(db, f['profesional_id'])
        foto = next((i['id'] for i in imgs if i['id'] == fotos.get(f['profesional_id'])), None)
        res.append({'slug': f['slug'], 'nombre': f['nombre_publico'], 'descripcion': f['descripcion'],
                    'especialidades': [e.strip() for e in f['especialidades'].split(',') if e.strip()],
                    'zonas': sorted(z['nombre'] for z in agenda.zonas(db) if z['id'] in agenda.zonas_de(db, f['profesional_id'])),
                    'foto': foto, 'imagenes': [i for i in imgs if i['id'] != foto], 'profesional_id': f['profesional_id']})
    return res


def ficha_publica(db, slug, ahora):
    """Ficha visible o None. Incluye próximos horarios (lectura) y reseñas verificadas publicadas."""
    f = next((x for x in publicos(db) if x['slug'] == slug), None)
    if not f:
        return None
    f['proximos'] = proximos_horarios(db, f['profesional_id'], ahora)
    f['resenas'] = resenas_de(db, f['profesional_id'])
    return f


def resenas_de(db, pid):
    if not dbmod.tiene_tabla(db, 'resenas_verificadas'):
        return []
    import profesionales as PR
    import acuerdos
    union, quien = acuerdos.join_quien_presto(db, 'v')          # H2: la reseña es de quien prestó el servicio
    filas = db.execute("SELECT v.estrellas, v.comentario, v.nombre_publico AS nombre, c.servicio FROM resenas_verificadas v "
                       f"JOIN citas c ON c.id=v.cita_id {union}"
                       f"WHERE v.estado='publicada' AND {quien}=? ORDER BY v.id DESC", (pid,)).fetchall()
    return [{'estrellas': x['estrellas'], 'comentario': x['comentario'], 'nombre': x['nombre'] or 'Cliente verificado',
             'servicio': PR.servicio_corto(x['servicio'])} for x in filas]


# ── Portafolio ───────────────────────────────────────────────

def subir_imagen(db, pid, nombre_archivo, contenido, descripcion, usuario, ahora):
    _exigir(db)
    if os.path.splitext(nombre_archivo or '')[1].lower() not in EXTENSIONES or not contenido or len(contenido) > MAX_BYTES:
        raise WebInvalida('archivo')
    try:
        contenido, ext = IM.limpiar(contenido)                 # sin ubicación GPS ni otros metadatos
    except IM.ImagenInvalida:
        raise WebInvalida('archivo')
    archivo = f'p{int(pid)}-{secrets.token_hex(8)}{ext}'
    guardar_foto(db, archivo, contenido, ahora)
    cur = db.execute('INSERT INTO perfil_imagenes (profesional_id, archivo, descripcion, subida_por, subida_en) '
                     'VALUES (?, ?, ?, ?, ?)', (pid, archivo, (descripcion or '').strip()[:160], usuario, _txt(ahora)))
    db.commit()
    return cur.lastrowid


def fotos_perfil(db):
    """{profesional: imagen elegida como foto de perfil}. Vacío sin la 0026."""
    if not dbmod.tiene_tabla(db, 'perfil_fotos'):
        return {}
    return {f['profesional_id']: f['imagen_id'] for f in db.execute('SELECT profesional_id, imagen_id FROM perfil_fotos').fetchall()}


def elegir_foto(db, img_id, usuario, ahora):
    f = db.execute('SELECT profesional_id FROM perfil_imagenes WHERE id=?', (img_id,)).fetchone()
    if not f or not dbmod.tiene_tabla(db, 'perfil_fotos'):
        raise WebInvalida('no_existe')
    db.execute('DELETE FROM perfil_fotos WHERE profesional_id=?', (f[0],))
    db.execute('INSERT INTO perfil_fotos (profesional_id, imagen_id, elegida_por, elegida_en) VALUES (?, ?, ?, ?)',
               (f[0], img_id, usuario, _txt(ahora)))
    db.commit()


def autorizar_imagen(db, img_id, autoriza_profesional, aparece_cliente, autoriza_cliente, nota, usuario, ahora):
    _exigir(db)
    if not db.execute('SELECT 1 FROM perfil_imagenes WHERE id=?', (img_id,)).fetchone():
        raise WebInvalida('no_existe')
    db.execute("UPDATE perfil_imagenes SET autoriza_profesional=?, aparece_cliente=?, autoriza_cliente=?, "
               "autorizacion_nota=?, estado=CASE WHEN estado='publicada' THEN 'pendiente' ELSE estado END, "
               "revisado_por=?, revisado_en=? WHERE id=?",
               (1 if autoriza_profesional else 0, 1 if aparece_cliente else 0, 1 if autoriza_cliente else 0,
                (nota or '').strip()[:200], usuario, _txt(ahora), img_id))
    db.commit()


def revisar_imagen(db, img_id, estado, usuario, ahora):
    _exigir(db)
    f = db.execute('SELECT * FROM perfil_imagenes WHERE id=?', (img_id,)).fetchone()
    if not f or estado not in ('publicada', 'retirada'):
        raise WebInvalida('no_existe')
    if estado == 'publicada' and not (f['autoriza_profesional'] and (not f['aparece_cliente'] or f['autoriza_cliente'])):
        raise WebInvalida('imagen_autorizacion')
    db.execute('UPDATE perfil_imagenes SET estado=?, revisado_por=?, revisado_en=? WHERE id=?',
               (estado, usuario, _txt(ahora), img_id))
    db.commit()


def imagenes(db, pid=None):
    if not disponible(db):
        return []
    sql, args = 'SELECT * FROM perfil_imagenes', ()
    if pid:
        sql, args = sql + ' WHERE profesional_id=?', (pid,)
    return [dict(f) for f in db.execute(sql + ' ORDER BY id DESC', args).fetchall()]


def imagenes_publicadas(db, pid):
    return [{'id': f['id'], 'descripcion': f['descripcion']} for f in db.execute(
        "SELECT id, descripcion FROM perfil_imagenes WHERE profesional_id=? AND estado='publicada' ORDER BY id",
        (pid,)).fetchall()]


def imagen_servible(db, img_id):
    """(ruta, mimetype) si la imagen está publicada Y su ficha es visible; si no, None."""
    if not activa(db):
        return None
    f = db.execute("SELECT * FROM perfil_imagenes WHERE id=? AND estado='publicada'", (img_id,)).fetchone()
    if not f or f['profesional_id'] not in {p['profesional_id'] for p in _visibles(db)}:
        return None
    ruta = ruta_foto(db, f['archivo'])
    if not ruta:
        return None
    return ruta, EXTENSIONES[os.path.splitext(f['archivo'])[1].lower()]


# ── Disponibilidad pública (solo lectura) ────────────────────

def horas_libres(db, fecha, servicio, zona_id, ahora, pid=None):
    """Horas en las que se puede solicitar. Con agenda múltiple: hay alguien viable (o la persona elegida)."""
    import agenda
    base = agenda.horas_formulario(db, fecha, ahora, servicio, zona_id)
    if base.get('cerrado') or base.get('vencido'):
        return []
    libres = [h for h in base.get('disponibles', []) if h not in set(base.get('tomadas', []))]
    if pid and agenda.multiple(db):
        fecha_c = reservas.normalizar_fecha(fecha)
        libres = [h for h in libres if any(c['profesional_id'] == pid for c in agenda.recomendar(
            db, fecha_c, h, servicio, zona_id, ahora=ahora))]
    return libres


def buscar(db, fecha, servicio, zona_id, ahora, pid=None):
    """Resultado para /disponibilidad: horas del día pedido y, si no hay, próximos días con oferta (salida útil)."""
    fecha_c = reservas.normalizar_fecha(fecha)
    if not fecha_c:
        return {'fecha': None, 'horas': [], 'alternativas': []}
    horas = horas_libres(db, fecha_c, servicio, zona_id, ahora, pid)
    alternativas = []
    if not horas:
        d = reservas.leer_fecha(fecha_c)
        for i in range(1, 15):
            otra = (d + timedelta(days=i)).isoformat()
            hs = horas_libres(db, otra, servicio, zona_id, ahora, pid)
            if hs:
                alternativas.append({'fecha': otra, 'horas': hs[:4]})
            if len(alternativas) >= 3:
                break
    return {'fecha': fecha_c, 'horas': horas, 'alternativas': alternativas}


def proximos_horarios(db, pid, ahora, dias=DIAS_ALTERNATIVOS):
    import agenda
    import profesionales as PR
    if not agenda.multiple(db):
        return []
    res = []
    for i in range(0, dias):
        f = (ahora.date() + timedelta(days=i)).isoformat()
        servicio = PR.CATALOGO[0] if PR.CATALOGO else None
        hs = horas_libres(db, f, servicio, None, ahora, pid)
        if hs:            # UX-02: mismo servicio y mismos filtros que la búsqueda de disponibilidad a la que enlaza
            res.append({'fecha': f, 'horas': hs[:3], 'servicio': servicio})
        if len(res) >= 3:
            break
    return res
