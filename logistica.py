"""
Administración de la logística (documento maestro · O3): zonas, traslados, disponibilidad por profesional,
excepciones y parámetros de servicio. Las LECTURAS y la regla de factibilidad viven en `agenda.py`.

· Todo con datos de demostración configurables y reversibles (no son decisiones comerciales definitivas).
· Cambiar la disponibilidad NO cancela citas: devuelve las afectadas para que el administrador decida.
· Las zonas tienen identificador estable (`clave`); renombrar no rompe referencias. Desactivar una zona no la borra.
· Los recargos son centavos ≥ 0 y se copian en la cita al reservarla (el total no cambia si luego se edita la zona).
"""

import re

import agenda
import db as dbmod
import reservas

MENSAJES = {
    'sin_migracion': 'La logística necesita la migración 0011 (no aplicada en esta base).',
    'clave': 'La clave de zona debe tener entre 2 y 40 caracteres: minúsculas, números y guiones.',
    'clave_repetida': 'Ya existe una zona con esa clave.',
    'nombre': 'Indica el nombre de la zona.',
    'recargo': 'El recargo debe ser un importe en dólares mayor o igual a cero.',
    'minutos': 'El traslado debe estar entre 0 y 600 minutos.',
    'zona': 'Zona inexistente.',
    'cerrada': 'La cita ya está finalizada: su zona no se cambia.',
    'franja': 'Cada franja necesita día, inicio y fin (el inicio antes del fin).',
    'solapadas': 'Las franjas de un mismo día no pueden solaparse.',
    'tipo': 'Tipo de excepción no válido.',
    'fechas': 'Revisa las fechas (desde ≤ hasta).',
    'servicio': 'Servicio fuera del catálogo.',
    'duracion': 'Duración entre 10 y 480 minutos; preparación y limpieza entre 0 y 120.',
    'profesional': 'Profesional inexistente.',
}
DIAS = ('Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo')
TIPOS_EXCEPCION = {'ausencia': 'Ausencia', 'vacaciones': 'Vacaciones', 'bloqueo': 'Bloqueo de horas',
                   'extra': 'Horas extra'}


class LogisticaInvalida(Exception):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(MENSAJES.get(codigo, codigo))


def _txt(ahora):
    return ahora.isoformat(timespec='seconds')


def _exigir(db):
    if not agenda.logistica(db):
        raise LogisticaInvalida('sin_migracion')


def _transaccion(db, fn):
    dbmod.iniciar_transaccion(db)
    try:
        r = fn()
        db.commit()
        return r
    except Exception:
        db.rollback()
        raise


def centavos(texto):
    """'5', '5.50', '5,5' → 500 / 550 / 550. Vacío → 0. Negativo o ilegible → LogisticaInvalida."""
    t = (str(texto) if texto is not None else '').strip().replace(',', '.').replace('$', '')
    if not t:
        return 0
    if not re.fullmatch(r'\d{1,5}(\.\d{1,2})?', t):
        raise LogisticaInvalida('recargo')
    entero, _, dec = t.partition('.')
    return int(entero) * 100 + int((dec + '00')[:2])


# ── Zonas y traslados ────────────────────────────────────────

def guardar_zona(db, clave, nombre, recargo, usuario, ahora, activa=True, zona_id=None):
    _exigir(db)
    nombre = ' '.join((nombre or '').split())[:60]
    if len(nombre) < 2:
        raise LogisticaInvalida('nombre')
    cents = centavos(recargo)

    def op():
        if zona_id:
            if db.execute('SELECT 1 FROM zonas WHERE id=?', (zona_id,)).fetchone() is None:
                raise LogisticaInvalida('zona')
            db.execute('UPDATE zonas SET nombre=?, recargo_centavos=?, activa=?, actualizada_por=?, actualizada_en=? '
                       'WHERE id=?', (nombre, cents, 1 if activa else 0, usuario, _txt(ahora), zona_id))
            return zona_id
        c = (clave or '').strip().lower()
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,39}', c):
            raise LogisticaInvalida('clave')
        if db.execute('SELECT 1 FROM zonas WHERE clave=?', (c,)).fetchone():
            raise LogisticaInvalida('clave_repetida')
        return db.execute('INSERT INTO zonas (clave, nombre, activa, recargo_centavos, actualizada_por, actualizada_en) '
                          'VALUES (?, ?, ?, ?, ?, ?)', (c, nombre, 1 if activa else 0, cents, usuario, _txt(ahora))).lastrowid
    return _transaccion(db, op)


def fijar_traslado(db, origen_id, destino_id, minutos, usuario, ahora):
    """Matriz DIRECCIONAL: Norte→Centro no implica Centro→Norte. minutos='' borra el dato (→ revisión manual)."""
    _exigir(db)
    for z in (origen_id, destino_id):
        if agenda.zona(db, z) is None:
            raise LogisticaInvalida('zona')
    texto = str(minutos if minutos is not None else '').strip()

    def op():
        if texto == '':
            db.execute('DELETE FROM zona_traslados WHERE origen_id=? AND destino_id=?', (origen_id, destino_id))
            return None
        if not texto.isdigit() or not 0 <= int(texto) <= 600:
            raise LogisticaInvalida('minutos')
        m = int(texto)
        cur = db.execute('UPDATE zona_traslados SET minutos=?, actualizado_por=?, actualizado_en=? '
                         'WHERE origen_id=? AND destino_id=?', (m, usuario, _txt(ahora), origen_id, destino_id))
        if cur.rowcount == 0:
            db.execute('INSERT INTO zona_traslados (origen_id, destino_id, minutos, actualizado_por, actualizado_en) '
                       'VALUES (?, ?, ?, ?, ?)', (origen_id, destino_id, m, usuario, _txt(ahora)))
        return m
    return _transaccion(db, op)


def matriz(db):
    """{(origen, destino): minutos} para la pantalla de traslados."""
    if not agenda.logistica(db):
        return {}
    return {(f['origen_id'], f['destino_id']): f['minutos']
            for f in db.execute('SELECT origen_id, destino_id, minutos FROM zona_traslados').fetchall()}


def revisar_alias(db, texto, zona_id, usuario, ahora):
    """Equivalencia humana de un texto heredado (p. ej. una zona escrita a mano en un perfil). zona_id=None deja
    constancia de que no hay equivalencia: «Revisión manual»."""
    _exigir(db)
    t = ' '.join((texto or '').split()).lower()[:80]
    if zona_id is not None and agenda.zona(db, zona_id) is None:
        raise LogisticaInvalida('zona')

    def op():
        cur = db.execute('UPDATE zona_alias SET zona_id=?, revisado_por=?, revisado_en=? WHERE texto=?',
                         (zona_id, usuario, _txt(ahora), t))
        if cur.rowcount == 0:
            db.execute('INSERT INTO zona_alias (texto, zona_id, revisado_por, revisado_en) VALUES (?, ?, ?, ?)',
                       (t, zona_id, usuario, _txt(ahora)))
    _transaccion(db, op)


def alias_pendientes(db):
    """Textos de zona de perfiles y propuestas sin equivalencia revisada (no se convierten solos)."""
    if not agenda.logistica(db):
        return []
    textos = set()
    for f in db.execute('SELECT zonas FROM profesionales').fetchall():
        for z in (f[0] or '').split(','):
            if z.strip():
                textos.add(' '.join(z.split()).lower())
    for f in db.execute('SELECT zona FROM propuestas').fetchall():
        if (f[0] or '').strip():
            textos.add(' '.join(f[0].split()).lower())
    res = []
    for t in sorted(textos):
        zid, revisado = agenda.zona_por_texto(db, t)
        if not revisado:
            res.append(t)
    return res


def fijar_cobertura(db, pid, zona_ids):
    _exigir(db)
    if db.execute('SELECT 1 FROM profesionales WHERE id=?', (pid,)).fetchone() is None:
        raise LogisticaInvalida('profesional')
    ids = sorted({int(z) for z in zona_ids})
    for z in ids:
        if agenda.zona(db, z) is None:
            raise LogisticaInvalida('zona')

    def op():
        db.execute('DELETE FROM profesional_zonas WHERE profesional_id=?', (pid,))
        for z in ids:
            db.execute('INSERT INTO profesional_zonas (profesional_id, zona_id) VALUES (?, ?)', (pid, z))
    _transaccion(db, op)


# ── Disponibilidad ───────────────────────────────────────────

def fijar_semana(db, pid, franjas, ahora):
    """Reemplaza el horario semanal del profesional. franjas = [(dia 0-6, 'HH:MM', 'HH:MM'), …]; varias por día
    = descanso entre ellas. Devuelve las citas futuras que dejan de estar cubiertas (no se cancelan)."""
    _exigir(db)
    if db.execute('SELECT 1 FROM profesionales WHERE id=?', (pid,)).fetchone() is None:
        raise LogisticaInvalida('profesional')
    limpias = []
    for dia, ini, fin in franjas:
        i, f = reservas.normalizar_hora(ini), reservas.normalizar_hora(fin)
        if not str(dia).isdigit() or not 0 <= int(dia) <= 6 or not i or not f or i >= f:
            raise LogisticaInvalida('franja')
        limpias.append((int(dia), i, f))
    limpias.sort()
    for a, b in zip(limpias, limpias[1:]):
        if a[0] == b[0] and b[1] < a[2]:
            raise LogisticaInvalida('solapadas')

    def op():
        db.execute('DELETE FROM disponibilidad_semanal WHERE profesional_id=?', (pid,))
        for dia, i, f in limpias:
            db.execute('INSERT INTO disponibilidad_semanal (profesional_id, dia, inicio, fin) VALUES (?, ?, ?, ?)',
                       (pid, dia, i, f))
    _transaccion(db, op)
    return agenda.citas_afectadas(db, pid, ahora)


def semana(db, pid):
    if not agenda.logistica(db):
        return []
    return [dict(f) for f in db.execute('SELECT dia, inicio, fin FROM disponibilidad_semanal WHERE profesional_id=? '
                                        'ORDER BY dia, inicio', (pid,)).fetchall()]


def agregar_excepcion(db, pid, desde, hasta, tipo, inicio, fin, motivo, usuario, ahora):
    """Ausencia/vacaciones (día completo), bloqueo de horas o horas extra. Devuelve las citas afectadas."""
    _exigir(db)
    if tipo not in TIPOS_EXCEPCION:
        raise LogisticaInvalida('tipo')
    d, h = reservas.normalizar_fecha(desde), reservas.normalizar_fecha(hasta or desde)
    if not d or not h or d > h:
        raise LogisticaInvalida('fechas')
    i = reservas.normalizar_hora(inicio) if inicio else None
    f = reservas.normalizar_hora(fin) if fin else None
    if tipo in ('bloqueo', 'extra') and (not i or not f or i >= f):
        raise LogisticaInvalida('franja')
    if tipo in ('ausencia', 'vacaciones'):
        i = f = None

    def op():
        return db.execute('INSERT INTO disponibilidad_excepciones (profesional_id, fecha_desde, fecha_hasta, tipo, '
                          'inicio, fin, motivo, creada_por, creada_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                          (pid, d, h, tipo, i, f, ' '.join((motivo or '').split())[:200], usuario, _txt(ahora))).lastrowid
    _transaccion(db, op)
    return agenda.citas_afectadas(db, pid, ahora)


def excepciones(db, pid):
    if not agenda.logistica(db):
        return []
    return [dict(f) for f in db.execute('SELECT * FROM disponibilidad_excepciones WHERE profesional_id=? '
                                        'ORDER BY fecha_desde DESC, id DESC', (pid,)).fetchall()]


def quitar_excepcion(db, exc_id, pid):
    _exigir(db)
    _transaccion(db, lambda: db.execute('DELETE FROM disponibilidad_excepciones WHERE id=? AND profesional_id=?',
                                        (exc_id, pid)))


# ── Servicios ────────────────────────────────────────────────

def fijar_servicio(db, servicio, duracion, preparacion, limpieza, usuario, ahora):
    """Duración, preparación y limpieza de un servicio del catálogo. Solo afecta a citas NUEVAS: las existentes
    conservan la duración copiada al reservarlas."""
    _exigir(db)
    import profesionales as PR
    if servicio not in PR.CATALOGO:
        raise LogisticaInvalida('servicio')
    try:
        d, p, l = int(duracion), int(preparacion or 0), int(limpieza or 0)
    except (TypeError, ValueError):
        raise LogisticaInvalida('duracion')
    if not (10 <= d <= 480 and 0 <= p <= 120 and 0 <= l <= 120):
        raise LogisticaInvalida('duracion')

    def op():
        cur = db.execute('UPDATE servicio_parametros SET duracion_min=?, preparacion_min=?, limpieza_min=?, '
                         'actualizado_por=?, actualizado_en=? WHERE servicio=?', (d, p, l, usuario, _txt(ahora), servicio))
        if cur.rowcount == 0:
            db.execute('INSERT INTO servicio_parametros (servicio, duracion_min, preparacion_min, limpieza_min, '
                       'actualizado_por, actualizado_en) VALUES (?, ?, ?, ?, ?, ?)', (servicio, d, p, l, usuario, _txt(ahora)))
    _transaccion(db, op)


def copiar_en_cita(db, cita_id, servicio, zona_id=None):
    """Dentro de la transacción de reserva: copia la duración del servicio, la zona validada y su recargo."""
    if not agenda.logistica(db):
        return
    dur, _, _ = agenda.parametros_servicio(db, servicio)
    z = agenda.zona(db, int(zona_id)) if str(zona_id or '').isdigit() else None
    recargo = z['recargo_centavos'] if z and z['activa'] else 0
    db.execute('UPDATE citas SET duracion_min=?, zona_id=?, recargo_centavos=? WHERE id=?',
               (dur, z['id'] if z and z['activa'] else None, recargo, cita_id))
    if recargo:
        db.execute('UPDATE citas SET precio = COALESCE(precio, 0) + ? WHERE id=?', (recargo / 100, cita_id))


def fijar_zona_cita(db, cita_id, zona_id, usuario, ahora, vista=None):
    """Zona validada de una cita por el administrador. El recargo de la zona se aplica al total (diferencia
    respecto al recargo anterior), en centavos; con el piloto de profesionales queda una revisión de condiciones
    si el precio cambia. Ficha antigua → AsignacionInvalida('formulario_obsoleto')."""
    _exigir(db)
    import profesionales as PR
    z = None
    if zona_id not in (None, ''):
        z = agenda.zona(db, int(zona_id)) if str(zona_id).isdigit() else None
        if z is None or not z['activa']:
            raise LogisticaInvalida('zona')

    def op():
        if PR.activo(db) and reservas.es_postgres(db):
            db.execute("SELECT pg_advisory_xact_lock(hashtext('nomadcuts:asignaciones'))")
        fila = db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone()
        if fila is None:
            raise LogisticaInvalida('zona')
        cita = dict(fila)
        if vista is not None and PR.activo(db):
            PR.comprobar_ficha(db, cita, vista)
        nuevo = z['recargo_centavos'] if z else 0
        antes = cita.get('recargo_centavos') or 0
        if (cita.get('zona_id'), antes) == ((z['id'] if z else None), nuevo):
            return False
        if reservas.normalizar(cita.get('estado') or '') in ('completada', 'no_asistio', 'rechazada'):
            raise LogisticaInvalida('cerrada')                    # H4: nunca cambia en silencio una cita finalizada
        if PR.activo(db):
            PR.asegurar_revision(db, cita, usuario, ahora, 'Condiciones antes de cambiar la zona')
        precio = round(float(cita.get('precio') or 0) + (nuevo - antes) / 100, 2)
        db.execute('UPDATE citas SET zona_id=?, recargo_centavos=?, precio=? WHERE id=?',
                   (z['id'] if z else None, nuevo, precio, cita_id))
        nueva = dict(db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone())
        if PR.activo(db):
            resp = PR.responsable(db, cita_id)
            if resp is not None and z is not None:                # H4: cobertura y traslados antes y después
                PR._validar_agenda(db, PR.obtener(db, resp['profesional_id']), nueva)
            cand = agenda.candidato(db, cita_id)                  # revisión 0018 · B: también el candidato de relevo
            if cand is not None and z is not None:
                PR._validar_agenda(db, PR.obtener(db, cand['profesional_id']), nueva)
            PR.asegurar_revision(db, nueva, usuario, ahora,
                                 f"Zona {z['nombre'] if z else 'sin validar'}: recargo {nuevo / 100:.2f}")
        return True
    return _transaccion(db, op)
