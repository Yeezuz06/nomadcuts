"""
Estándar de servicio, incidencias, soporte y reseñas verificadas (documento maestro · N2).

· El profesional marca «En camino», «Llegué», completa la lista de verificación y SOLICITA el cierre; Jesús lo
  VALIDA (la cita pasa a completada en la misma transacción) o lo rechaza con motivo. Hasta validarlo, la cita no
  se liquida.
· Llegar más de TOLERANCIA_MIN minutos tarde registra un retraso automáticamente (con los minutos).
· Cancelaciones tipificadas, relevos y otras incidencias quedan con actor y momento. Los casos de soporte que
  afectan dinero bloquean la liquidación hasta resolverse.
· Reseñas verificadas: como máximo una por cita completada, y nada se publica sin moderación.
· Los ítems de la lista son de demostración y configurables aquí (no son una norma definitiva de NomadCuts).
"""

from datetime import datetime, timedelta

import db as dbmod
import reservas

TOLERANCIA_MIN = 10
CHECKLIST = {
    'antes': ('Herramientas desinfectadas', 'Capa y cuello limpios', 'Servicio y precio confirmados con el cliente'),
    'despues': ('Zona de trabajo limpia', 'Residuos retirados', 'El cliente revisó el resultado'),
}
TIPOS_INCIDENCIA = {'retraso': 'Retraso', 'relevo': 'Relevo', 'cancelacion_cliente': 'Cancelación del cliente',
                    'cancelacion_profesional': 'Cancelación del profesional',
                    'cancelacion_nomadcuts': 'Cancelación de NomadCuts', 'no_asistio': 'El cliente no asistió',
                    'otro': 'Otra'}
TIPOS_CASO = {'calidad': 'Calidad del servicio', 'pago': 'Pago o cobro', 'conducta': 'Conducta',
              'danos': 'Daños', 'otro': 'Otro'}
ABIERTAS = frozenset({'pendiente_pago', 'por_revisar', 'confirmada'})

MENSAJES = {
    'sin_migracion': 'El estándar de servicio necesita la migración 0014.',
    'no_es_tuya': 'Esta cita no está asignada a tu perfil.',
    'estado': 'La cita no está en un estado que permita esta acción.',
    'antes_de_tiempo': 'El servicio todavía no ha empezado.',
    'sin_llegada': 'Marca «Llegué» antes de solicitar el cierre.',
    'checklist': 'Completa la lista de verificación de después del servicio.',
    'cierre_abierto': 'Ya hay una solicitud de cierre esperando a NomadCuts.',
    'cierre_de_otro': 'La solicitud de cierre es de otra persona o de una asignación anterior: recházala con motivo y pide una nueva.',
    'sin_solicitud': 'No hay una solicitud de cierre pendiente.',
    'motivo': 'Indica el motivo.',
    'tipo': 'Tipo no válido.',
    'estrellas': 'Las estrellas van de 1 a 5.',
    'ya_resenada': 'Esta cita ya tiene una reseña.',
    'no_completada': 'Solo se reseñan citas completadas.',
    'item': 'Ítem de la lista no válido.',
    'caso': 'Caso inexistente o ya resuelto.',
}


class ServicioInvalido(Exception):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(MENSAJES.get(codigo, codigo))


def disponible(db):
    try:
        return dbmod.tiene_tabla(db, 'cita_cierres')
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


def _exigir(db):
    if not disponible(db):
        raise ServicioInvalido('sin_migracion')


def _txt(ahora):
    return ahora.isoformat(timespec='seconds')


def _norm(t, n=300):
    return ' '.join((t or '').split())[:n]


def _transaccion(db, fn):
    dbmod.iniciar_transaccion(db)
    try:
        if reservas.es_postgres(db):
            db.execute("SELECT pg_advisory_xact_lock(hashtext('nomadcuts:asignaciones'))")
        r = fn()
        db.commit()
        return r
    except Exception:
        db.rollback()
        raise


def _cita(db, cita_id):
    f = db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone()
    if f is None:
        raise ServicioInvalido('estado')
    return dict(f)


def _de_profesional(db, cita_id, pid):
    import profesionales as PR
    r = PR.responsable(db, cita_id)
    if r is None or r['profesional_id'] != pid:
        raise ServicioInvalido('no_es_tuya')


def inicio_cita(cita):
    d, h = reservas.leer_fecha(cita['fecha']), reservas.leer_hora(cita['hora'])
    if d is None or h is None:
        return None
    import profesionales as PR
    return datetime.combine(d, h, tzinfo=PR.PANAMA)


def _insertar(db, tabla, campos, valores, cita_id, pid):
    """Evidencia con profesional y versión de la asignación que la registra (0017). Sin 0017: como antes."""
    import acuerdos
    if acuerdos.disponible(db):
        r = db.execute('SELECT profesional_id, version FROM cita_responsables WHERE cita_id=?', (cita_id,)).fetchone()
        campos = campos + ('profesional_id', 'version')
        valores = tuple(valores) + ((pid if pid is not None else (r[0] if r else None)), (r[1] if r else None))
    return db.execute(f"INSERT INTO {tabla} ({', '.join(campos)}) VALUES ({', '.join('?' * len(campos))})", valores)


# ── Profesional (portal) ─────────────────────────────────────

def marcar_hito(db, pid, cita_id, hito, ahora, actor):
    """«En camino» / «Llegué». Idempotente. Devuelve (creado, minutos_de_retraso | None)."""
    _exigir(db)
    if hito not in ('en_camino', 'llegue'):
        raise ServicioInvalido('tipo')

    def op():
        c = _cita(db, cita_id)
        _de_profesional(db, cita_id, pid)
        if reservas.normalizar(c['estado']) not in ABIERTAS:
            raise ServicioInvalido('estado')
        if db.execute('SELECT 1 FROM cita_hitos WHERE cita_id=? AND hito=?', (cita_id, hito)).fetchone():
            return False, None
        _insertar(db, 'cita_hitos', ('cita_id', 'hito', 'actor', 'en'), (cita_id, hito, actor, _txt(ahora)), cita_id, pid)
        retraso = None
        ini = inicio_cita(c)
        if hito == 'llegue' and ini is not None:
            minutos = int((ahora - ini).total_seconds() // 60)
            if minutos > TOLERANCIA_MIN:
                retraso = minutos
                db.execute("INSERT INTO cita_incidencias (cita_id, tipo, minutos, detalle, actor, en) VALUES "
                           "(?, 'retraso', ?, 'Registrado al marcar «Llegué»', 'sistema', ?)",
                           (cita_id, minutos, _txt(ahora)))
        import avisos
        avisos.encolar_en_transaccion(db, hito, cita_id, ahora)
        if retraso:
            avisos.encolar_en_transaccion(db, 'retraso', cita_id, ahora)
        return True, retraso
    return _transaccion(db, op)


def marcar_checklist(db, pid, cita_id, momento, items, ahora, actor):
    _exigir(db)
    if momento not in CHECKLIST or any(i not in CHECKLIST[momento] for i in items):
        raise ServicioInvalido('item')

    def op():
        _cita(db, cita_id)
        if pid is not None:
            _de_profesional(db, cita_id, pid)
        hechos = {f[0] for f in db.execute('SELECT item FROM cita_checklist WHERE cita_id=? AND momento=?',
                                           (cita_id, momento)).fetchall()}
        nuevos = [i for i in items if i not in hechos]
        for i in nuevos:
            _insertar(db, 'cita_checklist', ('cita_id', 'momento', 'item', 'actor', 'en'),
                      (cita_id, momento, i, actor, _txt(ahora)), cita_id, pid)
        return len(nuevos)
    return _transaccion(db, op)


def solicitar_cierre(db, pid, cita_id, nota, ahora, actor):
    """El profesional pide cerrar. No cambia el estado de la cita: lo valida Jesús."""
    _exigir(db)

    def op():
        c = _cita(db, cita_id)
        _de_profesional(db, cita_id, pid)
        if reservas.normalizar(c['estado']) not in ABIERTAS:
            raise ServicioInvalido('estado')
        ini = inicio_cita(c)
        if ini is not None and ahora < ini:
            raise ServicioInvalido('antes_de_tiempo')
        abierta = db.execute("SELECT nota FROM cita_cierres WHERE cita_id=? AND estado='solicitado'", (cita_id,)).fetchone()
        if abierta:
            if abierta[0] == _norm(nota):
                return False                                       # reintento
            raise ServicioInvalido('cierre_abierto')
        if not db.execute("SELECT 1 FROM cita_hitos WHERE cita_id=? AND hito='llegue'", (cita_id,)).fetchone():
            raise ServicioInvalido('sin_llegada')
        hechos = {f[0] for f in db.execute("SELECT item FROM cita_checklist WHERE cita_id=? AND momento='despues'",
                                           (cita_id,)).fetchall()}
        if set(CHECKLIST['despues']) - hechos:
            raise ServicioInvalido('checklist')
        _insertar(db, 'cita_cierres', ('cita_id', 'estado', 'solicitado_por', 'solicitado_en', 'nota'),
                  (cita_id, 'solicitado', actor, _txt(ahora), _norm(nota)), cita_id, pid)
        import avisos
        avisos.encolar_en_transaccion(db, 'cierre_solicitado', cita_id, ahora)
        return True
    return _transaccion(db, op)


# ── Administrador ────────────────────────────────────────────

def validar_cierre(db, cita_id, usuario, ahora):
    """Jesús valida: la cita pasa a completada (si no lo estaba) y el cierre queda validado, en UNA transacción."""
    _exigir(db)
    import profesionales as PR

    def op():
        import saldos
        if saldos.activo(db):
            r = db.execute('SELECT profesional_id FROM cita_responsables WHERE cita_id=?', (cita_id,)).fetchone()
            saldos.bloquear(db, r[0] if r else None)
        if reservas.es_postgres(db):
            db.execute('SELECT id FROM citas WHERE id=? FOR UPDATE', (cita_id,))
        import acuerdos
        con17 = acuerdos.disponible(db)
        sol = db.execute("SELECT id" + (", profesional_id, version" if con17 else "") +
                         " FROM cita_cierres WHERE cita_id=? AND estado='solicitado'", (cita_id,)).fetchone()
        if sol is not None and con17 and sol[1] is not None:
            r = db.execute('SELECT profesional_id, version FROM cita_responsables WHERE cita_id=?', (cita_id,)).fetchone()
            if r is None or (r[0], r[1]) != (sol[1], sol[2]):
                raise ServicioInvalido('cierre_de_otro')          # otra persona/versión: no se valida por inercia
        if sol is None:
            if db.execute("SELECT 1 FROM cita_cierres WHERE cita_id=? AND estado='validado'", (cita_id,)).fetchone():
                return False                                       # reintento
            raise ServicioInvalido('sin_solicitud')
        c = _cita(db, cita_id)
        if reservas.normalizar(c['estado']) != 'completada':
            bloqueo = PR.verificar_cierre(db, cita_id) if PR.activo(db) else None
            if bloqueo:
                raise PR.AsignacionInvalida(bloqueo)
            cambiado, _ = reservas.cambiar_estado(db, cita_id, 'completada', ahora=ahora, confirmar=False)
            if not cambiado:
                raise ServicioInvalido('estado')
            if PR.activo(db):
                PR._dejar_sin_efecto(db, cita_id, 'La cita se completó', usuario, ahora)
                PR._resolver_relevos(db, cita_id, 'La cita se completó', usuario, ahora)
        db.execute("UPDATE cita_cierres SET estado='validado', resuelto_por=?, resuelto_en=? WHERE id=?",
                   (usuario, _txt(ahora), sol[0]))
        if con17:
            acuerdos.registrar_prestador(db, cita_id, 'cierre_validado', usuario, ahora,
                                         pid=sol[1] if sol[1] is not None else None)
        import saldos
        saldos.reevaluar(db, cita_id, usuario, ahora)              # UX-03: una sola obligación, en esta transacción
        import avisos
        avisos.encolar_en_transaccion(db, 'cierre_validado', cita_id, ahora)
        return True
    return _transaccion(db, op)


def rechazar_cierre(db, cita_id, motivo, usuario, ahora):
    _exigir(db)
    motivo = _norm(motivo, 200)
    if not motivo:
        raise ServicioInvalido('motivo')

    def op():
        cur = db.execute("UPDATE cita_cierres SET estado='rechazado', resuelto_por=?, resuelto_en=?, motivo=? "
                         "WHERE cita_id=? AND estado='solicitado'", (usuario, _txt(ahora), motivo, cita_id))
        if cur.rowcount != 1:
            raise ServicioInvalido('sin_solicitud')
        return True
    return _transaccion(db, op)


def registrar_incidencia(db, cita_id, tipo, minutos, detalle, actor, ahora):
    _exigir(db)
    if tipo not in TIPOS_INCIDENCIA:
        raise ServicioInvalido('tipo')
    m = int(minutos) if str(minutos or '').isdigit() else None

    def op():
        _cita(db, cita_id)
        return db.execute('INSERT INTO cita_incidencias (cita_id, tipo, minutos, detalle, actor, en) VALUES (?, ?, ?, ?, ?, ?)',
                          (cita_id, tipo, m, _norm(detalle), actor, _txt(ahora))).lastrowid
    return _transaccion(db, op)


def abrir_caso(db, cita_id, tipo, descripcion, actor, ahora, bloquea=True):
    _exigir(db)
    if tipo not in TIPOS_CASO:
        raise ServicioInvalido('tipo')
    d = _norm(descripcion, 500)
    if not d:
        raise ServicioInvalido('motivo')

    def op():
        _cita(db, cita_id)
        _bloquear_saldo(db, cita_id)
        nuevo = db.execute("INSERT INTO casos_soporte (cita_id, tipo, estado, bloquea_liquidacion, descripcion, abierto_por, "
                           "abierto_en) VALUES (?, ?, 'abierto', ?, ?, ?, ?)",
                           (cita_id, tipo, 1 if bloquea else 0, d, actor, _txt(ahora))).lastrowid
        _saldo(db, cita_id, actor, ahora)
        return nuevo
    return _transaccion(db, op)


def resolver_caso(db, caso_id, resolucion, usuario, ahora):
    _exigir(db)
    r = _norm(resolucion, 500)
    if not r:
        raise ServicioInvalido('motivo')

    def op():
        cur = db.execute("UPDATE casos_soporte SET estado='resuelto', resolucion=?, resuelto_por=?, resuelto_en=? "
                         "WHERE id=? AND estado <> 'resuelto'", (r, usuario, _txt(ahora), caso_id))
        if cur.rowcount != 1:
            raise ServicioInvalido('caso')
        _saldo(db, db.execute('SELECT cita_id FROM casos_soporte WHERE id=?', (caso_id,)).fetchone()[0], usuario, ahora)
        return True
    return _transaccion(db, op)


def _bloquear_saldo(db, cita_id):
    import saldos
    if saldos.activo(db):
        r = db.execute('SELECT profesional_id FROM cita_prestador WHERE cita_id=?', (cita_id,)).fetchone()
        saldos.bloquear(db, r[0] if r else None)


def _saldo(db, cita_id, actor, ahora):
    """UX-03: un caso abierto suspende la exigibilidad de esa cita; al resolverlo se recalcula."""
    import saldos
    _bloquear_saldo(db, cita_id)
    saldos.reevaluar(db, cita_id, actor, ahora)


# ── Reseñas verificadas ──────────────────────────────────────

def crear_resena(db, cita_id, estrellas, comentario, nombre_publico, origen, ahora):
    """Una por cita completada. Devuelve (id, creada). Reintento idéntico → (id, False)."""
    _exigir(db)
    try:
        e = int(estrellas)
    except (TypeError, ValueError):
        raise ServicioInvalido('estrellas')
    if not 1 <= e <= 5:
        raise ServicioInvalido('estrellas')
    com, nom = _norm(comentario, 600), _norm(nombre_publico, 40)

    def op():
        c = _cita(db, cita_id)
        if reservas.normalizar(c['estado']) != 'completada':
            raise ServicioInvalido('no_completada')
        previa = db.execute('SELECT * FROM resenas_verificadas WHERE cita_id=?', (cita_id,)).fetchone()
        if previa:
            if (previa['estrellas'], previa['comentario']) == (e, com):
                return previa['id'], False
            raise ServicioInvalido('ya_resenada')
        return db.execute("INSERT INTO resenas_verificadas (cita_id, estrellas, comentario, nombre_publico, estado, origen, "
                          "creada_en) VALUES (?, ?, ?, ?, 'pendiente', ?, ?)",
                          (cita_id, e, com, nom, origen, _txt(ahora))).lastrowid, True
    try:
        return _transaccion(db, op)
    except Exception as exc:
        if 'resenas_verificadas' in str(exc) and ('UNIQUE' in str(exc) or 'unique' in str(exc)):
            raise ServicioInvalido('ya_resenada') from exc
        raise


def moderar(db, resena_id, estado, motivo, usuario, ahora):
    _exigir(db)
    if estado not in ('publicada', 'rechazada'):
        raise ServicioInvalido('tipo')
    if estado == 'rechazada' and not _norm(motivo):
        raise ServicioInvalido('motivo')

    def op():
        cur = db.execute("UPDATE resenas_verificadas SET estado=?, motivo=?, moderada_por=?, moderada_en=? WHERE id=?",
                         (estado, _norm(motivo, 200), usuario, _txt(ahora), resena_id))
        return cur.rowcount == 1
    return _transaccion(db, op)


def resenas(db, estado=None):
    if not disponible(db):
        return []
    sql = 'SELECT r.*, c.servicio FROM resenas_verificadas r JOIN citas c ON c.id=r.cita_id'
    params = ()
    if estado:
        sql += ' WHERE r.estado=?'
        params = (estado,)
    return [dict(f) for f in db.execute(sql + ' ORDER BY r.id DESC', params).fetchall()]


def publicadas(db, limite=12):
    """Para la web pública: solo moderadas, sin datos personales (nombre público elegido por el cliente)."""
    return [{'estrellas': r['estrellas'], 'comentario': r['comentario'], 'nombre': r['nombre_publico'] or 'Cliente verificado',
             'servicio': r['servicio']} for r in resenas(db, 'publicada')[:limite]]


# ── Lectura para fichas ──────────────────────────────────────

def estado_servicio(db, cita_id):
    if not disponible(db):
        return None
    hitos = {f['hito']: f['en'] for f in db.execute('SELECT hito, en FROM cita_hitos WHERE cita_id=?', (cita_id,)).fetchall()}
    check = {m: {f[0] for f in db.execute('SELECT item FROM cita_checklist WHERE cita_id=? AND momento=?',
                                          (cita_id, m)).fetchall()} for m in CHECKLIST}
    cierre = db.execute('SELECT * FROM cita_cierres WHERE cita_id=? ORDER BY id DESC LIMIT 1', (cita_id,)).fetchone()
    inc = [dict(f) for f in db.execute('SELECT * FROM cita_incidencias WHERE cita_id=? ORDER BY id', (cita_id,)).fetchall()]
    casos = [dict(f) for f in db.execute('SELECT * FROM casos_soporte WHERE cita_id=? ORDER BY id', (cita_id,)).fetchall()]
    resena = db.execute('SELECT * FROM resenas_verificadas WHERE cita_id=?', (cita_id,)).fetchone()
    cierre = dict(cierre) if cierre else None
    quien = None
    if cierre and cierre['estado'] == 'solicitado':
        quien = 'administrador'
    elif 'llegue' in hitos and set(CHECKLIST['despues']) - check['despues']:
        quien = 'profesional'
    return {'hitos': hitos, 'checklist': check, 'CHECKLIST': CHECKLIST, 'cierre': cierre, 'incidencias': inc,
            'casos': casos, 'resena': dict(resena) if resena else None, 'quien_actua': quien,
            'TIPOS_INCIDENCIA': TIPOS_INCIDENCIA, 'TIPOS_CASO': TIPOS_CASO}
