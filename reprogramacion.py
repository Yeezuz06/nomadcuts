"""
Reprogramación de citas (documento maestro · O2).

· Mismo id de cita: se conservan anticipo, pagos, cupón, canal, cliente, profesional e historial. Solo cambian
  fecha y hora; queda una fila en `cita_reprogramaciones` (antes → después, motivo, actor y momento).
· Solo estados abiertos compatibles (pendiente de pago, por revisar o confirmada); nunca una cita finalizada.
· Todo se valida de nuevo DENTRO de la transacción, tras bloquear los días de origen y destino en orden estable
  (PostgreSQL: bloqueos consultivos; SQLite: BEGIN IMMEDIATE). Si falla, la franja original queda intacta; si
  sale bien, la anterior se libera y la nueva queda protegida una sola vez (índice único de franjas o, con varias
  agendas, la comprobación por profesional de `agenda.py`).
· Con el piloto de profesionales registra la revisión de condiciones: la cobertura, las confirmaciones y los
  avisos pendientes se recalculan solos (la cita aparece «En revisión por NomadCuts» hasta regularizar).
· La SOLICITUD del cliente no mueve la franja: queda pendiente hasta que el administrador la aplica o la rechaza.
"""

import hashlib

import db as dbmod
import reservas

ESTADOS_REPROGRAMABLES = frozenset({'pendiente_pago', 'por_revisar', 'confirmada'})

MENSAJES = {
    'sin_migracion': 'La reprogramación necesita la migración 0010 (no aplicada en esta base).',
    'no_encontrada': 'La cita no existe.',
    'estado': 'Solo se reprograman citas abiertas (pendientes o confirmadas); una cita finalizada no se modifica.',
    'motivo': 'Indica el motivo del cambio.',
    'misma_franja': 'La nueva fecha y hora son las mismas que las actuales.',
    'formulario_obsoleto': 'La cita cambió desde que abriste esta página. No se guardó nada: revisa la ficha '
                           'actualizada y vuelve a intentarlo.',
    'solicitud_abierta': 'Ya hay una solicitud de cambio pendiente para esta cita.',
    'solicitud_no_pendiente': 'Esa solicitud ya no está pendiente.',
}
MENSAJES.update({k: v for k, v in reservas.MENSAJES.items() if k not in MENSAJES})


class ReprogramacionInvalida(Exception):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(MENSAJES.get(codigo, codigo))


def disponible(db):
    try:
        return dbmod.tiene_tabla(db, 'cita_reprogramaciones')
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


def _txt(ahora):
    return ahora.isoformat(timespec='seconds')


def _norm(t):
    return ' '.join((t or '').split())[:200]


def _cita(db, cita_id, bloquear=False):
    sql = 'SELECT * FROM citas WHERE id=?' + (' FOR UPDATE' if bloquear and reservas.es_postgres(db) else '')
    f = db.execute(sql, (cita_id,)).fetchone()
    if f is None:
        raise ReprogramacionInvalida('no_encontrada')
    return dict(f)


def huella(db, cita):
    """Huella de la ficha vista. Con el piloto de profesionales es la misma que usan las demás acciones de la ficha
    (responsable, propuesta, revisión de condiciones…); sin él, estado + fecha + hora + precio + solicitudes."""
    import profesionales as PR
    if PR.activo(db):
        return PR.huella_cita(db, cita)
    abierta = solicitud_abierta(db, cita['id']) if disponible(db) else None
    partes = (cita['id'], cita.get('estado'), cita.get('fecha'), cita.get('hora'), cita.get('precio'),
              abierta['id'] if abierta else '')
    return hashlib.sha256('|'.join(map(str, partes)).encode()).hexdigest()[:16]


def solicitud_abierta(db, cita_id):
    f = db.execute("SELECT * FROM cita_reprogramaciones WHERE cita_id=? AND estado='solicitada' ORDER BY id DESC LIMIT 1",
                   (cita_id,)).fetchone()
    return dict(f) if f else None


def historial(db, cita_id):
    if not disponible(db):
        return []
    return [dict(f) for f in db.execute('SELECT * FROM cita_reprogramaciones WHERE cita_id=? ORDER BY id DESC',
                                        (cita_id,)).fetchall()]


def _validar(db, cita, fecha, hora, ahora):
    """Problema de la nueva franja (clave de MENSAJES) o None. Global: horario + choque con otras citas; con
    agenda múltiple (O4), disponibilidad y traslados del responsable."""
    import agenda
    return agenda.validar_franja_cita(db, cita, fecha, hora, ahora)


def conflictos(db, cita, fecha, hora, ahora=None):
    """Citas activas que se cruzan con la nueva franja (para mostrar al administrador; sin datos del cliente)."""
    import agenda
    return agenda.conflictos(db, cita, fecha, hora, ahora)


def vista_previa(db, cita_id, fecha, hora, ahora):
    """Comparación antes/después, problema, conflictos y horas alternativas válidas del día elegido (lectura)."""
    cita = _cita(db, cita_id)
    fecha_c, hora_c = reservas.normalizar_fecha(fecha), reservas.normalizar_hora(hora)
    if not fecha_c or not hora_c:
        problema = 'fecha_invalida' if not fecha_c else 'hora_invalida'
        return {'cita': cita, 'fecha': fecha, 'hora': hora, 'problema': problema, 'conflictos': [], 'alternativas': []}
    problema = None
    if reservas.normalizar(cita.get('estado')) not in ESTADOS_REPROGRAMABLES:
        problema = 'estado'
    elif (fecha_c, hora_c) == (reservas.normalizar_fecha(cita['fecha']), reservas.normalizar_hora(cita['hora'])):
        problema = 'misma_franja'
    else:
        problema = _validar(db, cita, fecha_c, hora_c, ahora)
    import agenda
    return {'cita': cita, 'fecha': fecha_c, 'hora': hora_c, 'problema': problema,
            'conflictos': conflictos(db, cita, fecha_c, hora_c, ahora),
            'revision': not problema and agenda.trayecto_por_revisar(db, cita, fecha_c, hora_c, ahora),
            'alternativas': agenda.alternativas_cita(db, cita, fecha_c, ahora)}


def _bloquear(db, fechas):
    """Bloquea los días implicados en orden estable (evita interbloqueos entre reprogramaciones cruzadas)."""
    dbmod.iniciar_transaccion(db)
    if reservas.es_postgres(db):
        for f in sorted(set(fechas)):
            db.execute('SELECT pg_advisory_xact_lock(hashtext(?))', (f'citas:{f}',))


def reprogramar(db, cita_id, fecha, hora, motivo, usuario, ahora, *, vista=None, solicitud_id=None):
    """Cambio CONFIRMADO por el administrador. Devuelve True (aplicado) o False (reintento idéntico: la cita ya
    está en esa franja por esta misma solicitud o cambio). Lanza ReprogramacionInvalida sin tocar nada."""
    if not disponible(db):
        raise ReprogramacionInvalida('sin_migracion')
    motivo = _norm(motivo)
    if not motivo:
        raise ReprogramacionInvalida('motivo')
    fecha_c, hora_c = reservas.normalizar_fecha(fecha), reservas.normalizar_hora(hora)
    if not fecha_c:
        raise ReprogramacionInvalida('fecha_invalida')
    if not hora_c:
        raise ReprogramacionInvalida('hora_invalida')
    previa = _cita(db, cita_id)
    fecha_antes_c = reservas.normalizar_fecha(previa['fecha']) or previa['fecha']
    import profesionales as PR
    try:
        _bloquear(db, [fecha_antes_c, fecha_c])
        if PR.activo(db) and reservas.es_postgres(db):        # mismo orden que el resto: días → asignaciones
            db.execute("SELECT pg_advisory_xact_lock(hashtext('nomadcuts:asignaciones'))")
        c = _cita(db, cita_id, bloquear=True)
        actual = (reservas.normalizar_fecha(c['fecha']), reservas.normalizar_hora(c['hora']))
        if actual == (fecha_c, hora_c):
            ya = db.execute("SELECT 1 FROM cita_reprogramaciones WHERE cita_id=? AND estado='aplicada' AND "
                            'fecha_nueva=? AND hora_nueva=? AND motivo=?', (cita_id, fecha_c, hora_c, motivo)).fetchone()
            db.rollback()
            if ya:
                return False                                   # doble clic / reintento
            raise ReprogramacionInvalida('misma_franja')
        if vista is not None and vista != huella(db, c):
            raise ReprogramacionInvalida('formulario_obsoleto')
        if reservas.normalizar(c.get('estado')) not in ESTADOS_REPROGRAMABLES:
            raise ReprogramacionInvalida('estado')
        if PR.activo(db):                                     # UX-05.1: igual que al reservar, se suelta lo ya caducado
            import sugerencias
            sugerencias.limpiar(db, ahora)                    # tras comprobar la vista: quien mira no escribe
            c = _cita(db, cita_id, bloquear=True)
        problema = _validar(db, c, fecha_c, hora_c, ahora)
        if problema:
            raise ReprogramacionInvalida(problema)
        sol = None
        if solicitud_id:
            sol = db.execute('SELECT * FROM cita_reprogramaciones WHERE id=? AND cita_id=?',
                             (solicitud_id, cita_id)).fetchone()
            if sol is None or sol['estado'] != 'solicitada':
                raise ReprogramacionInvalida('solicitud_no_pendiente')
        if PR.activo(db):
            PR.asegurar_revision(db, c, usuario, ahora, 'Condiciones antes de reprogramar')
        cur = db.execute('UPDATE citas SET fecha=?, hora=? WHERE id=? AND fecha=? AND hora=? AND estado=?',
                         (fecha_c, hora_c, cita_id, c['fecha'], c['hora'], c['estado']))
        if cur.rowcount != 1:
            raise ReprogramacionInvalida('formulario_obsoleto')
        if PR.activo(db):
            PR.asegurar_revision(db, _cita(db, cita_id), usuario, ahora,
                                 f"Reprogramada {c['fecha']} {c['hora']} → {fecha_c} {hora_c}: {motivo}")
        rep = db.execute('INSERT INTO cita_reprogramaciones (cita_id, estado, origen, fecha_antes, hora_antes, fecha_nueva, '
                   "hora_nueva, motivo, solicitud_id, actor, registrada_en) VALUES (?, 'aplicada', 'administrador', "
                   '?, ?, ?, ?, ?, ?, ?, ?)',
                   (cita_id, c['fecha'], c['hora'], fecha_c, hora_c, motivo, solicitud_id, usuario, _txt(ahora)))
        if sol is not None:
            db.execute("UPDATE cita_reprogramaciones SET estado='aplicada', resolucion=?, resuelta_en=?, resuelta_por=? "
                       "WHERE id=? AND estado='solicitada'",
                       (f'Aplicada: {fecha_c} {hora_c}', _txt(ahora), usuario, solicitud_id))
        import avisos
        # Auditoría · H7: la clave lleva el id PERSISTENTE de esta reprogramación (14→16→17→16 = 3 avisos)
        avisos.encolar_en_transaccion(db, 'cambio', cita_id, ahora, detalle=f'rep {rep.lastrowid} · {fecha_c} {hora_c}')
        db.commit()
    except ReprogramacionInvalida:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if reservas.es_conflicto_de_franja(exc):
            raise ReprogramacionInvalida('ocupado') from exc
        raise
    return True


def solicitar(db, cita_id, fecha, hora, motivo, origen, actor, ahora):
    """Solicitud de cambio (cliente o profesional): NO mueve la franja ni promete el horario nuevo."""
    if not disponible(db):
        raise ReprogramacionInvalida('sin_migracion')
    motivo = _norm(motivo)
    if not motivo:
        raise ReprogramacionInvalida('motivo')
    fecha_c, hora_c = reservas.normalizar_fecha(fecha), reservas.normalizar_hora(hora)
    if not fecha_c or not hora_c:
        raise ReprogramacionInvalida('fecha_invalida' if not fecha_c else 'hora_invalida')
    dbmod.iniciar_transaccion(db)
    try:
        c = _cita(db, cita_id, bloquear=True)
        if reservas.normalizar(c.get('estado')) not in ESTADOS_REPROGRAMABLES:
            raise ReprogramacionInvalida('estado')
        abierta = solicitud_abierta(db, cita_id)
        if abierta:
            if (abierta['fecha_nueva'], abierta['hora_nueva'], abierta['origen']) == (fecha_c, hora_c, origen):
                db.rollback()
                return abierta['id'], False                    # reintento
            raise ReprogramacionInvalida('solicitud_abierta')
        cur = db.execute('INSERT INTO cita_reprogramaciones (cita_id, estado, origen, fecha_antes, hora_antes, '
                         "fecha_nueva, hora_nueva, motivo, actor, registrada_en) VALUES (?, 'solicitada', ?, ?, ?, ?, ?, ?, ?, ?)",
                         (cita_id, origen, c['fecha'], c['hora'], fecha_c, hora_c, motivo, actor, _txt(ahora)))
        nuevo = cur.lastrowid
        import avisos
        avisos.encolar_en_transaccion(db, 'solicitud_cambio', cita_id, ahora, detalle=f'rep {nuevo} · {fecha_c} {hora_c}')
        db.commit()
        return nuevo, True
    except Exception:
        db.rollback()
        raise


def resolver_solicitud(db, solicitud_id, resolucion, usuario, ahora):
    """Rechaza (o retira) una solicitud sin tocar la cita. Para aplicarla se usa reprogramar(solicitud_id=…)."""
    if resolucion not in ('rechazada', 'retirada'):
        raise ReprogramacionInvalida('solicitud_no_pendiente')
    dbmod.iniciar_transaccion(db)
    try:
        cur = db.execute("UPDATE cita_reprogramaciones SET estado=?, resuelta_en=?, resuelta_por=? "
                         "WHERE id=? AND estado='solicitada'", (resolucion, _txt(ahora), usuario, solicitud_id))
        db.commit()
        return cur.rowcount == 1
    except Exception:
        db.rollback()
        raise
