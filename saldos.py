"""
UX-03 · Saldo por entregar del profesional (migración 0022, piloto local `UX03_PILOTO`).

Regla de Jesús: desde el primer centavo EXIGIBLE, las solicitudes nuevas quedan en pausa hasta entregarlo. La pausa no
toca lo comprometido: agenda firme, atención, cierres, relevo, soporte y el propio pago siguen disponibles.

· El importe sale SIEMPRE de `liquidaciones.evaluar_cita` (saldo = neto − cobrado por el profesional). Negativo = debe
  entregar. Aquí no se vuelve a calcular ninguna comisión.
· Nace una obligación cuando coinciden: cierre validado (posterior a 0022), prestador acreditado, pago completo
  verificado y reparto sin disputa. Nada de estimaciones, borradores, pagos declarados ni historial incompleto.
· Un ABONO (dinero del profesional a NomadCuts) no es un pago del servicio: nunca se escribe en `pagos`. Cerrar una
  liquidación tampoco salda nada.
· Lo que NomadCuts debe al profesional se muestra aparte y NO compensa su deuda.

Orden de bloqueos: (día →) asignaciones → persona → fila de la cita. SQLite serializa con BEGIN IMMEDIATE.
"""

import hashlib
from datetime import datetime, timedelta

import config
import db as dbmod
import reservas

MENSAJES = {
    'sin_migracion': 'El control de saldos necesita la migración 0022 y el piloto UX-03.',
    'importe': 'Escribe un importe mayor que cero, con hasta dos decimales.',
    'metodo': 'Elige cómo entregaste el dinero.',
    'referencia': 'Escribe la referencia del comprobante.',
    'referencia_usada': 'Esa referencia ya está registrada en otro movimiento.',
    'clave': 'Este formulario ya se usó con otros datos. Actualiza la página.',
    'abono_excede': 'El importe supera lo que falta por entregar (contando lo que ya está en revisión).',
    'no_encontrado': 'No encontramos ese registro.',
    'motivo': 'Indica el motivo.',
    'estado': 'Ese registro ya cambió. Revisa la página actualizada.',
    'revision_usada': 'Ya pediste revisar esta cita. NomadCuts respondió; si algo sigue mal, usa soporte.',
    'causa_automatica': 'Está en revisión por un dato de la cita (pago, devolución o soporte). Resuélvelo en la cita y se '
                        'recalcula solo.',
}
METODOS = {'yappy': 'Yappy', 'transferencia': 'Transferencia', 'efectivo': 'Efectivo en mano'}
CAUSAS = {'solicitada': 'El profesional pidió revisarla', 'abono_excedente': 'Lo entregado supera el nuevo importe',
          'sin_saldo': 'Ya no hay nada que entregar', 'resuelta': 'Anulada por NomadCuts tras revisarla'}
ETAPAS = {'sin_respuesta': 'Sin respuesta', 'respondida': 'Respondida, falta el cliente',
          'aceptada_por_ambos': 'Aceptada por ambos, sin confirmar'}
MANUALES = ('solicitada', 'abono_excedente')          # causas que decide una persona


class SaldoInvalido(Exception):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(MENSAJES.get(codigo, codigo))


def disponible(db):
    try:
        return dbmod.tiene_tabla(db, 'prof_obligaciones')
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


def activo(db):
    return bool(getattr(config, 'UX03_PILOTO', False)) and disponible(db)


def _exigir(db):
    if not activo(db):
        raise SaldoInvalido('sin_migracion')


def _txt(ahora):
    return ahora.isoformat(timespec='seconds') if hasattr(ahora, 'isoformat') else str(ahora)


def _norm(t, n=300):
    return ' '.join((t or '').split())[:n]


def bloquear(db, pid=None):
    """PostgreSQL: asignaciones y, si se conoce, la persona. Se toma ANTES de la fila de la cita."""
    if reservas.es_postgres(db):
        import agenda
        db.execute("SELECT pg_advisory_xact_lock(hashtext('nomadcuts:asignaciones'))")
        if pid is not None:
            agenda.bloquear_personas(db, [pid])


def _transaccion(db, pid, fn):
    _exigir(db)
    dbmod.iniciar_transaccion(db)
    try:
        bloquear(db, pid)
        r = fn()
        db.commit()
        return r
    except Exception:
        db.rollback()
        raise


# ── Pausa ────────────────────────────────────────────────────

def pendiente(db, pid):
    """Centavos exigibles que faltan por entregar."""
    if not disponible(db):
        return 0
    f = db.execute("SELECT COALESCE(SUM(importe_centavos - abonado_centavos), 0) FROM prof_obligaciones "
                   "WHERE profesional_id=? AND estado='exigible'", (pid,)).fetchone()
    return int(f[0])


def pausado(db, pid):
    """¿Las solicitudes NUEVAS de esta persona están en pausa? Con el piloto apagado, nunca."""
    return activo(db) and pendiente(db, pid) > 0


def pausados(db):
    if not activo(db):
        return set()
    return {f[0] for f in db.execute("SELECT DISTINCT profesional_id FROM prof_obligaciones WHERE estado='exigible'").fetchall()}


def motivo_no_nueva(db, cita, prof):
    """Regla ÚNICA para generar o aceptar algo nuevo (propuesta, respuesta, aceptación, asignación directa).
    None = adelante. Lo ya asignado a esa persona no se toca y la titular no rinde saldo a sí misma."""
    if prof is None or prof.get('rol') == 'titular' or not activo(db):
        return None
    r = db.execute('SELECT profesional_id FROM cita_responsables WHERE cita_id=?', (cita['id'],)).fetchone()
    if r and r[0] == prof['id']:
        return None
    if sin_subsidio(cita):
        return 'subsidio_por_definir'
    if pendiente(db, prof['id']) > 0 and not _autorizada(db, cita['id'], prof['id']):
        return 'saldo_pendiente'
    return None


def sin_subsidio(cita):
    """Canje de la Tarjeta Nómada (servicio a $0): falta decidir quién paga al profesional invitado."""
    import profesionales as PR
    recargo = int(cita.get('recargo_centavos') or 0)
    return PR.precio_centavos(cita) - recargo <= 0


def _autorizada(db, cita_id, pid):
    """Jesús revisó expresamente una cita ya aceptada por ambos y decidió mantenerla pese a la pausa."""
    f = db.execute("SELECT s.estado, s.resolucion FROM solicitudes_afectadas s JOIN propuestas p ON p.id=s.propuesta_id "
                   "WHERE s.cita_id=? AND s.profesional_id=? AND p.estado='pendiente' ORDER BY s.id DESC LIMIT 1",
                   (cita_id, pid)).fetchone()
    return bool(f) and f[0] == 'resuelta' and (f[1] or '').startswith('mantener:')


def _etapa(db, prop):
    import profesionales as PR
    c = dict(db.execute('SELECT * FROM citas WHERE id=?', (prop['cita_id'],)).fetchone())
    if PR.es_cerrada(c):
        return None
    if PR.estado_respuesta(db, prop, c) != 'por_confirmar':
        return 'sin_respuesta'
    conf = PR.conformidad_propuesta(db, prop, c)
    return 'aceptada_por_ambos' if conf and conf['estado'] == 'vigente' else 'respondida'


CAUSAS_FIN = {'abono_verificado': 'reactivado: abono verificado', 'devolucion': 'sin saldo exigible: devolución en revisión',
              'revision': 'sin saldo exigible: importe en revisión, sin entrega registrada',
              'correccion': 'sin saldo exigible: importe corregido', 'anulacion': 'sin saldo exigible: obligación anulada'}


def en_disputa(db, pid):
    """UX-04.1 · el profesional reclamó un importe: no es una deuda vencida, pero mientras se decide sus invitaciones
    NUEVAS las revisa una persona (no se ofrecen solas en la web)."""
    return activo(db) and db.execute("SELECT 1 FROM prof_obligaciones WHERE profesional_id=? AND estado='en_revision' AND "
                                     "causa='solicitada' LIMIT 1", (pid,)).fetchone() is not None


def _sincronizar(db, pid, actor, ahora, causa='revision', importe=0):
    """Abre o cierra la pausa según el saldo ACTUAL, en la misma transacción que lo cambió. UX-04.1: al cerrarla guarda
    la causa real, su importe y quién actuó; solo un abono verificado cuenta como dinero entregado."""
    debe = pendiente(db, pid) > 0
    abierta = db.execute('SELECT id FROM prof_pausas WHERE profesional_id=? AND fin IS NULL', (pid,)).fetchone()
    if debe and not abierta:
        db.execute('INSERT INTO prof_pausas (profesional_id, inicio) VALUES (?, ?)', (pid, _txt(ahora)))
        for f in db.execute("SELECT * FROM propuestas WHERE profesional_id=? AND estado='pendiente'", (pid,)).fetchall():
            etapa = _etapa(db, dict(f))
            if etapa:
                db.execute("INSERT INTO solicitudes_afectadas (propuesta_id, cita_id, profesional_id, etapa, estado, "
                           "creada_en) VALUES (?, ?, ?, ?, 'abierta', ?)", (f['id'], f['cita_id'], pid, etapa, _txt(ahora)))
    elif not debe and abierta:
        db.execute('UPDATE prof_pausas SET fin=? WHERE id=?', (_txt(ahora), abierta[0]))
        db.execute("UPDATE solicitudes_afectadas SET estado='resuelta', resolucion=?, resuelta_por=?, resuelta_en=? "
                   "WHERE profesional_id=? AND estado='abierta'", (CAUSAS_FIN[causa], actor, _txt(ahora), pid))
        if dbmod.tiene_tabla(db, 'pausa_cierres'):
            db.execute('INSERT INTO pausa_cierres (pausa_id, causa, importe_centavos, actor, en) VALUES (?, ?, ?, ?, ?)',
                       (abierta[0], causa, max(int(importe), 0), actor, _txt(ahora)))
    return debe


def afectadas(db):
    """Solicitudes alcanzadas por una pausa que siguen esperando (sin datos del cliente)."""
    if not activo(db):
        return []
    return [dict(f, etapa_txt=ETAPAS[f['etapa']]) for f in map(dict, db.execute(
        "SELECT s.*, p.nombre, c.fecha, c.hora FROM solicitudes_afectadas s JOIN profesionales p ON p.id=s.profesional_id "
        "JOIN citas c ON c.id=s.cita_id JOIN propuestas pr ON pr.id=s.propuesta_id "
        "WHERE s.estado='abierta' AND pr.estado='pendiente' ORDER BY c.fecha, c.hora").fetchall())]


def afectada_de(db, prop_id):
    if not activo(db):
        return None
    f = db.execute("SELECT * FROM solicitudes_afectadas WHERE propuesta_id=? ORDER BY id DESC LIMIT 1", (prop_id,)).fetchone()
    return dict(f) if f else None


def mantener_afectada(db, prop_id, motivo, admin, ahora):
    """Revisión explícita: solo para lo que ambas partes ya habían aceptado antes de la pausa."""
    motivo = _norm(motivo, 200)
    if not motivo:
        raise SaldoInvalido('motivo')

    def op():
        f = db.execute("SELECT * FROM solicitudes_afectadas WHERE propuesta_id=? AND estado='abierta'", (prop_id,)).fetchone()
        p = db.execute('SELECT * FROM propuestas WHERE id=?', (prop_id,)).fetchone()
        if f is None or p is None or p['estado'] != 'pendiente' or _etapa(db, dict(p)) != 'aceptada_por_ambos':
            raise SaldoInvalido('estado')
        db.execute("UPDATE solicitudes_afectadas SET estado='resuelta', resolucion=?, resuelta_por=?, resuelta_en=? "
                   'WHERE id=?', ('mantener: ' + motivo, admin, _txt(ahora), f['id']))
        return True
    return _transaccion(db, None, op)


# ── Obligaciones ─────────────────────────────────────────────

def _mov(db, ob_id, tipo, importe, actor, ahora, detalle='', abono_id=None):
    db.execute('INSERT INTO prof_obligacion_movs (obligacion_id, tipo, importe_centavos, abono_id, detalle, actor, en) '
               'VALUES (?, ?, ?, ?, ?, ?, ?)', (ob_id, tipo, importe, abono_id, _norm(detalle), actor, _txt(ahora)))


def _estado_ob(db, ob, estado, causa, ahora, importe=None, evidencia=None):
    db.execute('UPDATE prof_obligaciones SET estado=?, causa=?, importe_centavos=?, evidencia=?, actualizada_en=? WHERE id=?',
               (estado, causa, ob['importe_centavos'] if importe is None else importe,
                evidencia or ob['evidencia'], _txt(ahora), ob['id']))


def reevaluar(db, cita_id, actor, ahora):
    """Se llama DENTRO de la transacción que cambió algo de la cita (cierre, pago, reembolso, soporte, conciliación).
    Crea, ajusta, suspende o anula la obligación; cada paso deja movimiento. Repetirla no cambia nada."""
    if not activo(db):
        return None
    import acuerdos
    import liquidaciones as LQ
    import profesionales as PR
    f = db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone()
    prest = acuerdos.prestador(db, cita_id) if f else None
    if prest is None:
        return None
    pid = prest['profesional_id']
    antes = pendiente(db, pid)
    p = PR.obtener(db, pid)
    cierre = db.execute("SELECT id FROM cita_cierres WHERE cita_id=? AND estado='validado' ORDER BY id DESC LIMIT 1",
                        (cita_id,)).fetchone()
    corte = db.execute('SELECT ultimo_cierre_id FROM saldo_inicio WHERE id=1').fetchone()[0]
    if p is None or p.get('rol') == 'titular' or cierre is None or cierre[0] <= corte:
        return None                                                    # anterior a 0022 o sin cierre: nunca crea deuda
    cita = dict(f)
    pacto = acuerdos.acuerdo(db, cita_id, pid)
    version = pacto['version'] if pacto else prest['version']
    linea, bloqueo = LQ.evaluar_cita(db, cita, pid)
    if linea and linea['conciliada']:
        linea, bloqueo = None, 'conciliada'                            # acreditado a mano: se rinde a mano
    debe = max(-linea['saldo_centavos'], 0) if linea else None
    fila = db.execute("SELECT * FROM prof_obligaciones WHERE cita_id=? AND profesional_id=? AND acuerdo_version=? AND "
                      "moneda='USD'", (cita_id, pid, version)).fetchone()
    if fila is None:
        if not debe:
            return None
        ob_id = db.execute(
            'INSERT INTO prof_obligaciones (cita_id, profesional_id, acuerdo_version, importe_centavos, estado, procedencia, '
            "evidencia, creada_por, creada_en, actualizada_en) VALUES (?, ?, ?, ?, 'exigible', ?, ?, ?, ?, ?)",
            (cita_id, pid, version, debe, f"cierre #{cierre[0]} · acuerdo v{version} · {linea['puntos_basicos'] / 100:g} %",
             linea['huella'], actor, _txt(ahora), _txt(ahora))).lastrowid
        _mov(db, ob_id, 'alta', debe, actor, ahora, 'Cierre validado, pago completo y reparto verificados')
    else:
        _actualizar(db, dict(fila), linea, bloqueo, debe, actor, ahora)
    causa = 'correccion' if linea else ('devolucion' if db.execute(
        "SELECT 1 FROM pagos WHERE cita_id=? AND tipo='reembolso' LIMIT 1", (cita_id,)).fetchone() else 'revision')
    _sincronizar(db, pid, actor, ahora, causa, antes - pendiente(db, pid))
    return pid


def _actualizar(db, ob, linea, bloqueo, debe, actor, ahora):
    import liquidaciones as LQ
    if ob['causa'] == 'resuelta':                                      # decisión humana: un recálculo no la revive
        return
    if linea is None:
        if ob['estado'] == 'exigible':
            _estado_ob(db, ob, 'en_revision', bloqueo, ahora)
            _mov(db, ob['id'], 'revision', 0, actor, ahora, LQ.BLOQUEOS.get(bloqueo, bloqueo))
        return
    abonado, huella = ob['abonado_centavos'], linea['huella']
    cambia = debe != ob['importe_centavos']
    if ob['causa'] == 'solicitada':                                    # sigue en revisión, con el importe al día
        if cambia and debe >= max(abonado, 1):
            _estado_ob(db, ob, 'en_revision', 'solicitada', ahora, debe, huella)
            _mov(db, ob['id'], 'ajuste', debe - ob['importe_centavos'], actor, ahora, 'Recalculada durante la revisión')
        elif not debe and not abonado:
            _estado_ob(db, ob, 'anulada', 'sin_saldo', ahora, evidencia=huella)
            _mov(db, ob['id'], 'anulacion', -ob['importe_centavos'], actor, ahora, CAUSAS['sin_saldo'])
        elif debe < abonado:
            _estado_ob(db, ob, 'en_revision', 'abono_excedente', ahora, evidencia=huella)
            _mov(db, ob['id'], 'revision', 0, actor, ahora, CAUSAS['abono_excedente'])
        return
    if debe < abonado:                                                 # entregó de más tras un cambio: decide Jesús
        if ob['causa'] != 'abono_excedente':
            _estado_ob(db, ob, 'en_revision', 'abono_excedente', ahora, evidencia=huella)
            _mov(db, ob['id'], 'revision', 0, actor, ahora, CAUSAS['abono_excedente'])
        return
    if not debe:
        if ob['estado'] != 'anulada':
            _estado_ob(db, ob, 'anulada', 'sin_saldo', ahora, evidencia=huella)
            _mov(db, ob['id'], 'anulacion', -ob['importe_centavos'], actor, ahora, CAUSAS['sin_saldo'])
        return
    nuevo = 'saldada' if debe == abonado else 'exigible'
    if not cambia and ob['estado'] == nuevo:
        return
    _estado_ob(db, ob, nuevo, '', ahora, debe, huella)
    if cambia:
        _mov(db, ob['id'], 'ajuste', debe - ob['importe_centavos'], actor, ahora, 'Recalculada por un cambio en la cita')
    if ob['estado'] in ('en_revision', 'anulada'):
        _mov(db, ob['id'], 'exigible', debe - abonado, actor, ahora, 'Vuelve a ser exigible')


def obligacion(db, ob_id):
    f = db.execute('SELECT * FROM prof_obligaciones WHERE id=?', (ob_id,)).fetchone()
    return dict(f) if f else None


def solicitar_revision(db, pid, ob_id, motivo, actor, ahora):
    """El profesional discute el importe: deja de ser exigible mientras Jesús lo revisa. Una vez por obligación."""
    motivo = _norm(motivo)
    if not motivo:
        raise SaldoInvalido('motivo')

    def op():
        ob = obligacion(db, ob_id)
        if ob is None or ob['profesional_id'] != pid:
            raise SaldoInvalido('no_encontrado')
        if ob['causa'] == 'solicitada':
            return False                                               # doble clic
        if ob['estado'] != 'exigible':
            raise SaldoInvalido('estado')
        if db.execute("SELECT 1 FROM prof_obligacion_movs WHERE obligacion_id=? AND tipo='revision_resuelta'", (ob_id,)).fetchone():
            raise SaldoInvalido('revision_usada')
        _estado_ob(db, ob, 'en_revision', 'solicitada', ahora)
        _mov(db, ob_id, 'revision', 0, actor, ahora, motivo)
        _sincronizar(db, pid, actor, ahora, 'revision', ob['importe_centavos'] - ob['abonado_centavos'])
        import avisos_cola
        avisos_cola.encolar(db, 'saldo_en_disputa', ob['cita_id'], ahora, detalle=f'obligacion {ob_id}')
        return True
    return _transaccion(db, pid, op)


def resolver_revision(db, ob_id, decision, motivo, admin, ahora):
    """'mantener' → vuelve a ser exigible lo que falte; 'anular' → no se debe (lo ya abonado se devuelve aparte)."""
    motivo = _norm(motivo)
    if not motivo or decision not in ('mantener', 'anular'):
        raise SaldoInvalido('motivo')
    base = obligacion(db, ob_id) if activo(db) else None
    if base is None:
        raise SaldoInvalido('no_encontrado')

    def op():
        ob = obligacion(db, ob_id)
        if ob['estado'] != 'en_revision':
            raise SaldoInvalido('estado')
        if ob['causa'] not in MANUALES:
            raise SaldoInvalido('causa_automatica')
        if decision == 'mantener' and ob['causa'] == 'abono_excedente':
            raise SaldoInvalido('estado')
        _mov(db, ob_id, 'revision_resuelta', 0, admin, ahora, f'{decision}: {motivo}')
        if decision == 'anular':
            _estado_ob(db, ob, 'anulada', 'resuelta', ahora)
            _mov(db, ob_id, 'anulacion', -(ob['importe_centavos'] - ob['abonado_centavos']), admin, ahora, motivo)
        else:
            falta = ob['importe_centavos'] - ob['abonado_centavos']
            _estado_ob(db, ob, 'exigible' if falta else 'saldada', '', ahora)
            reevaluar(db, ob['cita_id'], admin, ahora)                 # por si algo cambió durante la revisión
        _sincronizar(db, ob['profesional_id'], admin, ahora, 'anulacion' if decision == 'anular' else 'correccion',
                     ob['importe_centavos'] - ob['abonado_centavos'])
        return True
    return _transaccion(db, base['profesional_id'], op)


# ── Abonos ───────────────────────────────────────────────────

def _en_revision(db, pid):
    return int(db.execute("SELECT COALESCE(SUM(importe_centavos), 0) FROM prof_abonos WHERE profesional_id=? AND "
                          "estado='en_revision'", (pid,)).fetchone()[0])


def registrar_abono(db, pid, importe, metodo, referencia, clave, actor, ahora):
    """El profesional declara lo que entregó. Queda EN REVISIÓN: no reduce la deuda ni reactiva hasta verificarlo.
    Devuelve (id, creado); la misma clave con los mismos datos es un reintento."""
    import pagos
    if metodo not in METODOS:
        raise SaldoInvalido('metodo')
    try:
        centavos = pagos.a_centavos(importe)
    except pagos.PagoInvalido:
        raise SaldoInvalido('importe')
    try:
        ref = pagos.normalizar_referencia(referencia)
    except pagos.PagoInvalido:
        raise SaldoInvalido('referencia')
    if metodo != 'efectivo' and not ref:
        raise SaldoInvalido('referencia')
    clave = (clave or '').strip()
    if not clave or len(clave) > 100:
        raise SaldoInvalido('clave')
    huella = hashlib.sha256(f'{pid}|{centavos}|{metodo}|{ref}'.encode()).hexdigest()

    def op():
        previo = db.execute('SELECT id, huella FROM prof_abonos WHERE clave_idempotencia=?', (clave,)).fetchone()
        if previo:
            if previo[1] != huella:
                raise SaldoInvalido('clave')
            return previo[0], False
        if centavos > pendiente(db, pid) - _en_revision(db, pid):
            raise SaldoInvalido('abono_excede')
        if ref and (db.execute("SELECT 1 FROM prof_abonos WHERE metodo=? AND referencia=? AND estado IN "
                               "('en_revision', 'verificado')", (metodo, ref)).fetchone() or
                    db.execute("SELECT 1 FROM pagos WHERE metodo=? AND referencia_externa=? AND estado IN "
                               "('pendiente', 'recibido')", (metodo, ref)).fetchone()):
            raise SaldoInvalido('referencia_usada')                    # el pago de un cliente no es un abono
        return db.execute(
            'INSERT INTO prof_abonos (profesional_id, importe_centavos, metodo, referencia, estado, clave_idempotencia, '
            "huella, registrado_por, registrado_en) VALUES (?, ?, ?, ?, 'en_revision', ?, ?, ?, ?)",
            (pid, centavos, metodo, ref, clave, huella, actor, _txt(ahora))).lastrowid, True
    return _transaccion(db, pid, op)


def _abono(db, abono_id):
    f = db.execute('SELECT * FROM prof_abonos WHERE id=?', (abono_id,)).fetchone()
    return dict(f) if f else None


def _sobre_abono(db, abono_id, fn):
    base = _abono(db, abono_id) if activo(db) else None                # se relee con bloqueo dentro
    if base is None:
        raise SaldoInvalido('no_encontrado')
    return _transaccion(db, base['profesional_id'], lambda: fn(_abono(db, abono_id)))


def verificar_abono(db, abono_id, admin, ahora):
    """Jesús comprobó que el dinero llegó. Aplica primero a lo más antiguo y, si ya no falta nada exigible, reactiva
    las solicitudes en ESTA transacción. False si ya estaba verificado (doble clic)."""
    def op(a):
        if a['estado'] == 'verificado':
            return False
        if a['estado'] != 'en_revision':
            raise SaldoInvalido('estado')
        pid, resta = a['profesional_id'], a['importe_centavos']
        if resta > pendiente(db, pid):
            raise SaldoInvalido('abono_excede')
        for f in db.execute("SELECT * FROM prof_obligaciones WHERE profesional_id=? AND estado='exigible' ORDER BY id",
                            (pid,)).fetchall():
            if not resta:
                break
            parte = min(resta, f['importe_centavos'] - f['abonado_centavos'])
            total = f['abonado_centavos'] + parte
            db.execute('UPDATE prof_obligaciones SET abonado_centavos=?, estado=?, actualizada_en=? WHERE id=?',
                       (total, 'saldada' if total == f['importe_centavos'] else 'exigible', _txt(ahora), f['id']))
            _mov(db, f['id'], 'abono', -parte, admin, ahora, 'Abono verificado', abono_id)
            resta -= parte
        db.execute("UPDATE prof_abonos SET estado='verificado', resuelto_por=?, resuelto_en=? WHERE id=?",
                   (admin, _txt(ahora), abono_id))
        _sincronizar(db, pid, admin, ahora, 'abono_verificado', a['importe_centavos'])
        return True
    return _sobre_abono(db, abono_id, op)


def rechazar_abono(db, abono_id, motivo, admin, ahora):
    motivo = _norm(motivo)
    if not motivo:
        raise SaldoInvalido('motivo')

    def op(a):
        if a['estado'] == 'rechazado':
            return False
        if a['estado'] != 'en_revision':
            raise SaldoInvalido('estado')
        db.execute("UPDATE prof_abonos SET estado='rechazado', motivo=?, resuelto_por=?, resuelto_en=? WHERE id=?",
                   (motivo, admin, _txt(ahora), abono_id))
        return True
    return _sobre_abono(db, abono_id, op)


def anular_abono(db, abono_id, motivo, admin, ahora):
    """Se verificó por error (o el dinero se devolvió): restaura lo que faltaba, con su movimiento, y vuelve la pausa."""
    motivo = _norm(motivo)
    if not motivo:
        raise SaldoInvalido('motivo')

    def op(a):
        if a['estado'] == 'anulado':
            return False
        if a['estado'] != 'verificado':
            raise SaldoInvalido('estado')
        for m in db.execute("SELECT obligacion_id, importe_centavos FROM prof_obligacion_movs WHERE abono_id=? AND "
                            "tipo='abono' ORDER BY id", (abono_id,)).fetchall():
            ob, parte = obligacion(db, m[0]), -m[1]
            db.execute('UPDATE prof_obligaciones SET abonado_centavos=?, estado=?, actualizada_en=? WHERE id=?',
                       (ob['abonado_centavos'] - parte, 'exigible' if ob['estado'] == 'saldada' else ob['estado'],
                        _txt(ahora), ob['id']))
            _mov(db, ob['id'], 'abono_anulado', parte, admin, ahora, motivo, abono_id)
        db.execute("UPDATE prof_abonos SET estado='anulado', motivo=?, resuelto_por=?, resuelto_en=? WHERE id=?",
                   (motivo, admin, _txt(ahora), abono_id))
        for c in db.execute('SELECT DISTINCT o.cita_id FROM prof_obligacion_movs m JOIN prof_obligaciones o ON '
                            'o.id=m.obligacion_id WHERE m.abono_id=?', (abono_id,)).fetchall():
            reevaluar(db, c[0], admin, ahora)
        _sincronizar(db, a['profesional_id'], admin, ahora, 'correccion')
        return True
    return _sobre_abono(db, abono_id, op)


# ── Lecturas ─────────────────────────────────────────────────

def _minutos(desde, hasta):
    try:
        return max(0, int((datetime.fromisoformat(hasta) - datetime.fromisoformat(desde)).total_seconds() // 60))
    except (TypeError, ValueError):
        return 0


ATENCION = (9, 18)                                                      # turno en el que Jesús verifica (hora de Panamá)


def proxima_revision(registrado_en):
    """Cuándo se espera revisar un abono: AVISO_ABONO_MIN dentro del turno; fuera de él, al abrir el siguiente."""
    t = datetime.fromisoformat(registrado_en)
    apertura = t.replace(hour=ATENCION[0], minute=0, second=0)
    if t.hour >= ATENCION[1]:
        apertura += timedelta(days=1)
    return (max(t, apertura) + timedelta(minutes=config.AVISO_ABONO_MIN)).isoformat(timespec='seconds')


def a_favor(db, pid):
    """Lo que NomadCuts debe al profesional por citas ya cerradas con el piloto. Informativo: no compensa su deuda."""
    import liquidaciones as LQ
    corte = db.execute('SELECT ultimo_cierre_id FROM saldo_inicio WHERE id=1').fetchone()[0]
    total = 0
    for f in db.execute("SELECT c.* FROM citas c JOIN cita_prestador p ON p.cita_id=c.id WHERE p.profesional_id=? AND "
                        "EXISTS (SELECT 1 FROM cita_cierres k WHERE k.cita_id=c.id AND k.estado='validado' AND k.id>?)",
                        (pid, corte)).fetchall():
        linea, _ = LQ.evaluar_cita(db, dict(f), pid)
        if linea and linea['saldo_centavos'] > 0:
            total += linea['saldo_centavos']
    return total


def resumen(db, pid, ahora):
    """Lo que ve el profesional (solo lo suyo; sin datos del cliente)."""
    if not activo(db):
        return None
    import profesionales as PR
    obs = []
    for f in db.execute('SELECT o.*, c.fecha, c.hora, c.servicio FROM prof_obligaciones o JOIN citas c ON c.id=o.cita_id '
                        'WHERE o.profesional_id=? ORDER BY o.id DESC LIMIT 60', (pid,)).fetchall():
        d = dict(f)
        d.update(servicio=PR.servicio_corto(d['servicio']), falta=d['importe_centavos'] - d['abonado_centavos'],
                 puede_revisar=d['estado'] == 'exigible' and not db.execute(
                     "SELECT 1 FROM prof_obligacion_movs WHERE obligacion_id=? AND tipo='revision_resuelta'",
                     (d['id'],)).fetchone())
        obs.append(d)
    abonos = [dict(f, espera=_minutos(f['registrado_en'], _txt(ahora)) if f['estado'] == 'en_revision' else None,
                   revision=proxima_revision(f['registrado_en']))
              for f in map(dict, db.execute('SELECT * FROM prof_abonos WHERE profesional_id=? ORDER BY id DESC LIMIT 30',
                                            (pid,)).fetchall())]
    debe, revisando = pendiente(db, pid), _en_revision(db, pid)
    p = db.execute('SELECT inicio FROM prof_pausas WHERE profesional_id=? AND fin IS NULL', (pid,)).fetchone()
    return {'pendiente': debe, 'pausado': debe > 0, 'por_verificar': revisando, 'puede_abonar': max(debe - revisando, 0),
            'abiertas': [o for o in obs if o['estado'] in ('exigible', 'en_revision')],
            'cerradas': [o for o in obs if o['estado'] in ('saldada', 'anulada')], 'abonos': abonos,
            'a_favor': a_favor(db, pid), 'pausa_desde': p[0] if p else None,
            'pausa_min': _minutos(p[0], _txt(ahora)) if p else 0, 'en_disputa': en_disputa(db, pid)}


def si_cobras_tu(db, cita, pid):
    """Aviso previo: cuánto habría que entregar si el profesional cobra en efectivo lo que falte. None sin regla."""
    import acuerdos
    import pagos
    if not activo(db):
        return None
    r = acuerdos.remuneracion_actual(db, cita, pid)
    if r is None or r['neto'] is None:
        return None
    movs = [m for m in pagos.movimientos(db, cita['id']) if m['receptor'] == 'plataforma' and m['estado'] == 'recibido']
    recibido = sum(m['monto_centavos'] * (-1 if m['tipo'] == 'reembolso' else 1) for m in movs)
    anticipo = max(recibido, int(cita.get('anticipo_exigido_centavos') or 0))
    return max(r['base'] + r['recargo'] - anticipo - r['neto'], 0)


def tablero(db, ahora):
    """Vista de Jesús: saldos por persona, abonos por verificar, revisiones, afectadas y tiempos de pausa."""
    if not activo(db):
        return None
    nombres = {f[0]: f[1] for f in db.execute('SELECT id, nombre FROM profesionales').fetchall()}
    filas = []
    for pid in sorted(nombres):
        n = db.execute('SELECT COUNT(*) FROM prof_obligaciones WHERE profesional_id=?', (pid,)).fetchone()[0]
        pausas = db.execute('SELECT inicio, fin FROM prof_pausas WHERE profesional_id=?', (pid,)).fetchall()
        favor = a_favor(db, pid)
        if n or favor:
            filas.append({'pid': pid, 'nombre': nombres[pid], 'pendiente': pendiente(db, pid),
                          'por_verificar': _en_revision(db, pid), 'a_favor': favor, 'pausas': len(pausas),
                          'pausa_min': sum(_minutos(x[0], x[1] or _txt(ahora)) for x in pausas)})
    abonos = [dict(f, nombre=nombres[f['profesional_id']], espera=_minutos(f['registrado_en'], _txt(ahora)),
                   revision=proxima_revision(f['registrado_en']))
              for f in map(dict, db.execute("SELECT * FROM prof_abonos WHERE estado='en_revision' ORDER BY id").fetchall())]
    verificados = [dict(f, nombre=nombres[f['profesional_id']]) for f in map(dict, db.execute(
        "SELECT * FROM prof_abonos WHERE estado='verificado' ORDER BY id DESC LIMIT 20").fetchall())]
    import liquidaciones as LQ
    obs = [dict(f, nombre=nombres[f['profesional_id']], falta=f['importe_centavos'] - f['abonado_centavos'],
                causa_txt=CAUSAS.get(f['causa']) or LQ.BLOQUEOS.get(f['causa'], f['causa']),
                manual=f['causa'] in MANUALES,
                motivo=(db.execute("SELECT detalle FROM prof_obligacion_movs WHERE obligacion_id=? AND tipo='revision' "
                                   'ORDER BY id DESC LIMIT 1', (f['id'],)).fetchone() or [''])[0])
           for f in map(dict, db.execute('SELECT * FROM prof_obligaciones ORDER BY id DESC LIMIT 100').fetchall())]
    corte = db.execute("SELECT aplicada_en FROM schema_migraciones WHERE version='0022'").fetchone()[0]
    sin_cierre = db.execute(
        "SELECT COUNT(*) FROM cita_prestador p JOIN profesionales x ON x.id=p.profesional_id WHERE x.rol<>'titular' AND "
        "p.registrado_en >= ? AND NOT EXISTS (SELECT 1 FROM cita_cierres k WHERE k.cita_id=p.cita_id AND "
        "k.estado='validado')", (corte,)).fetchone()[0]
    return {'filas': filas, 'abonos': abonos, 'verificados': verificados, 'afectadas': afectadas(db),
            'obligaciones': obs, 'sin_cierre': sin_cierre}


def movimientos(db, ob_id):
    return [dict(f) for f in db.execute('SELECT * FROM prof_obligacion_movs WHERE obligacion_id=? ORDER BY id',
                                        (ob_id,)).fetchall()]
