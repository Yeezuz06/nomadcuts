"""
Comisiones y liquidaciones SIMULADAS por profesional (documento maestro · N1).

Reglas
· Todo en centavos (USD). Base = neto del servicio de una cita COMPLETADA (pagos.resumen_cita → base_comision:
  lo cobrado neto, limitado al precio; nunca descuenta un excedente devuelto).
· Tarifa por precedencia (profesional+servicio > profesional > servicio > general), vigente en la fecha de la cita.
  El titular no tiene comisión interna: sus citas no entran en liquidaciones (lo que cobra es de NomadCuts).
· Quién recibió el dinero se lee de los pagos (receptor + profesional_id identificado por una persona); nunca se
  infiere del responsable.
· saldo = neto_profesional − recibido_por_el_profesional.  Positivo: NomadCuts le debe; negativo: el profesional
  debe a NomadCuts. Controles del documento ($30, 20 % → $6 de comisión, $24 para el profesional):
      30/0 → NomadCuts debe $24 · 10/20 → debe $4 · 0/30 → el profesional debe $6 · $35 → bloqueada (excedente $5).
· No se liquida nada abierto o en disputa: pagos o devoluciones pendientes, excedente sin resolver, saldo por cobrar,
  cobro de profesional sin identificar o de otra persona, cita anterior al registro de pagos, cierre no validado o
  caso de soporte abierto (N2), o sin tarifa.
· Flujo: borrador → revisión → cierre simulado (inmutable). Ajustes con motivo solo antes de cerrar. Cambios en la
  cita después del cierre: se avisan y se corrigen con un ajuste en otra liquidación (no se reescribe la cerrada).
"""

import hashlib
import json

import db as dbmod
import pagos
import reservas

MENSAJES = {
    'sin_migracion': 'Las liquidaciones necesitan la migración 0013 y LIQUIDACIONES_SIMULADAS=1.',
    'profesional': 'Profesional inexistente o titular (el titular no tiene comisión interna).',
    'periodo': 'Revisa el periodo (desde ≤ hasta).',
    'porcentaje': 'El porcentaje debe estar entre 0 y 100 (hasta dos decimales).',
    'servicio': 'Servicio fuera del catálogo.',
    'motivo': 'Indica el motivo.',
    'vigencia': 'Revisa la vigencia (desde ≤ hasta).',
    'sin_lineas': 'No hay citas liquidables en ese periodo.',
    'estado': 'Esa acción no corresponde al estado actual de la liquidación.',
    'cambio_concurrente': 'La liquidación cambió mientras la revisabas. No se guardó nada: recarga la página.',
    'lineas_cambiaron': 'Alguna cita cambió desde el borrador (pagos, estado o tarifa). No se cerró: vuelve a generarla.',
    'monto': 'Importe no válido.',
    'ya_liquidada': 'Alguna cita ya está en otra liquidación.',
    'conciliacion_incompleta': 'Para conciliar indica el motivo y la evidencia revisada.',
}
BLOQUEOS = {
    'no_completada': 'La cita no está completada',
    'sin_responsable': 'Sin responsable firme',
    'otro_responsable': 'La atiende otra persona',
    'cobertura': 'Cita anterior al registro de pagos: no se afirma quién cobró',
    'pendientes': 'Hay pagos o devoluciones pendientes de verificar',
    'excedente': 'Cobro mayor que el precio: resuelve el excedente (devolución o ajuste) antes de liquidar',
    'saldo_pendiente': 'El cliente aún debe parte del servicio',
    'sin_identificar': 'Cobro de un profesional sin identificar',
    'cobro_de_otro': 'Cobro registrado a nombre de otro profesional',
    'sin_tarifa': 'No hay tarifa de comisión vigente',
    'por_definir': 'Remuneración por definir: no había regla acreditada al asignar',
    'en_revision': 'Asignación en revisión: cambiaron las condiciones y falta regularizar',
    'conciliar_prestador': 'Quien prestó el servicio no coincide con el responsable vigente: conciliar',
    'cierre': 'Cierre del servicio sin validar',
    'soporte': 'Caso de soporte abierto',
    'ya_liquidada': 'Ya está en otra liquidación',
    'sin_prestador': 'Falta identificar quién prestó el servicio (cita anterior al cierre registrado): conciliar',
    'revision_acuerdo': 'Sin acuerdo de remuneración acreditado para la asignación vigente: conciliar',
    'recargo_por_definir': 'Recargo de zona cobrado sin destinatario aceptado ni acreditado: requiere nueva aceptación '
                           'antes del servicio o una conciliación',
    'no_cuadra': 'Lo repartido no coincide con lo recibido: revisar pagos',
}
ESTADOS = {'borrador': 'Borrador', 'revision': 'En revisión', 'cerrada': 'Cerrada (simulada)', 'anulada': 'Anulada'}


class LiquidacionInvalida(Exception):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(MENSAJES.get(codigo, codigo))


def disponible(db):
    try:
        return dbmod.tiene_tabla(db, 'liquidaciones')
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


def activo(db):
    import config
    return bool(getattr(config, 'LIQUIDACIONES_SIMULADAS', False)) and disponible(db)


def _exigir(db):
    if not activo(db):
        raise LiquidacionInvalida('sin_migracion')


def _txt(ahora):
    return ahora.isoformat(timespec='seconds')


def _transaccion(db, fn):
    dbmod.iniciar_transaccion(db)
    try:
        if reservas.es_postgres(db):
            db.execute("SELECT pg_advisory_xact_lock(hashtext('nomadcuts:liquidaciones'))")
        r = fn()
        db.commit()
        return r
    except Exception:
        db.rollback()
        raise


def puntos_basicos(texto):
    """'20' → 2000; '12.5' → 1250. Fuera de 0–100 o ilegible → LiquidacionInvalida."""
    t = str(texto if texto is not None else '').strip().replace(',', '.').replace('%', '')
    try:
        v = round(float(t) * 100)
    except ValueError:
        raise LiquidacionInvalida('porcentaje')
    if not 0 <= v <= 10000 or abs(float(t) * 100 - v) > 1e-6:
        raise LiquidacionInvalida('porcentaje')
    return v


def comision(base, pb):
    """Redondeo half-up al centavo."""
    return (base * pb + 5000) // 10000


# ── Tarifas ──────────────────────────────────────────────────

def crear_tarifa(db, porcentaje, desde, motivo, usuario, ahora, profesional_id=None, servicio=None, hasta=None):
    """Nueva tarifa (versión siguiente del mismo alcance). No modifica las anteriores: cierra la vigencia abierta del
    mismo alcance el día anterior a `desde`."""
    _exigir(db)
    import profesionales as PR
    pb = puntos_basicos(porcentaje)
    motivo = ' '.join((motivo or '').split())[:200]
    if not motivo:
        raise LiquidacionInvalida('motivo')
    d = reservas.normalizar_fecha(desde)
    h = reservas.normalizar_fecha(hasta) if hasta else None
    if not d or (hasta and (not h or h < d)):
        raise LiquidacionInvalida('vigencia')
    servicio = servicio or None
    if servicio and servicio not in PR.CATALOGO:
        raise LiquidacionInvalida('servicio')
    pid = int(profesional_id) if str(profesional_id or '').isdigit() else None

    def op():
        if pid and PR.obtener(db, pid) is None:
            raise LiquidacionInvalida('profesional')
        alcance = 'profesional_id IS NULL' if pid is None else 'profesional_id = ?'
        alc_s = 'servicio IS NULL' if servicio is None else 'servicio = ?'
        params = [x for x in (pid, servicio) if x is not None]
        previas = db.execute(f'SELECT * FROM comision_tarifas WHERE {alcance} AND {alc_s} ORDER BY version DESC',
                             params).fetchall()
        version = (previas[0]['version'] + 1) if previas else 1
        from datetime import date, timedelta
        dia_antes = (date.fromisoformat(d) - timedelta(days=1)).isoformat()
        for p in previas:
            if p['vigente_hasta'] is None and p['vigente_desde'] <= dia_antes:
                db.execute('UPDATE comision_tarifas SET vigente_hasta=? WHERE id=?', (dia_antes, p['id']))
        return db.execute('INSERT INTO comision_tarifas (profesional_id, servicio, puntos_basicos, vigente_desde, '
                          'vigente_hasta, version, motivo, creada_por, creada_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                          (pid, servicio, pb, d, h, version, motivo, usuario, _txt(ahora))).lastrowid
    return _transaccion(db, op)


def tarifas(db):
    if not disponible(db):
        return []
    return [dict(f) for f in db.execute('SELECT t.*, p.nombre FROM comision_tarifas t LEFT JOIN profesionales p '
                                        'ON p.id = t.profesional_id ORDER BY t.vigente_desde DESC, t.id DESC').fetchall()]


def tarifa_para(db, pid, servicio, fecha):
    """Tarifa aplicable (dict) o None, por precedencia y vigencia."""
    import profesionales as PR
    nombre = PR.servicio_corto(servicio)
    candidatas = [dict(f) for f in db.execute(
        'SELECT * FROM comision_tarifas WHERE vigente_desde <= ? AND (vigente_hasta IS NULL OR vigente_hasta >= ?) '
        'AND (profesional_id IS NULL OR profesional_id = ?) AND (servicio IS NULL OR servicio = ?)',
        (fecha, fecha, pid, nombre)).fetchall()]
    if not candidatas:
        return None

    def nivel(t):
        return (0 if t['profesional_id'] and t['servicio'] else 1 if t['profesional_id'] else
                2 if t['servicio'] else 3)
    candidatas.sort(key=lambda t: (t['vigente_desde'], t['id']), reverse=True)     # más reciente primero
    return sorted(candidatas, key=nivel)[0]                                        # orden estable por nivel


# ── Cálculo por cita ─────────────────────────────────────────

def _huella(datos):
    return hashlib.sha256(json.dumps(datos, sort_keys=True, default=str).encode()).hexdigest()[:24]


def evaluar_cita(db, cita, pid):
    """Línea liquidable de una cita para `pid` o el motivo que lo bloquea: ({…} | None, bloqueo | None)."""
    import profesionales as PR
    if (cita.get('estado') or '') != 'completada':
        return None, 'no_completada'
    import acuerdos
    resp = PR.responsable(db, cita['id'])
    if resp is None:
        return None, 'sin_responsable'
    prest = acuerdos.prestador(db, cita['id'])
    if prest is not None and prest['profesional_id'] != resp['profesional_id']:
        return (None, 'conciliar_prestador') if pid in (prest['profesional_id'], resp['profesional_id']) else \
            (None, 'otro_responsable')
    if resp['profesional_id'] != pid:
        return None, 'otro_responsable'
    if PR.activo(db) and PR.en_revision(db, cita['id'], resp):
        return None, 'en_revision'
    if _cierre_pendiente(db, cita['id']):
        return None, 'cierre'
    if _soporte_abierto(db, cita['id']):
        return None, 'soporte'
    movs = pagos.movimientos(db, cita['id'])
    r = pagos.resumen_cita(cita, movs, registro_desde=pagos.registro_desde(db))
    if r['saldo_desconocido']:
        return None, 'cobertura'
    if r['pendiente_de_confirmar'] or r['devolucion_pendiente']:
        return None, 'pendientes'
    if r['saldo_a_favor']:
        return None, 'excedente'
    if r['saldo_pendiente']:
        return None, 'saldo_pendiente'
    if pagos.profesional_sin_identificar(movs):
        return None, 'sin_identificar'
    recibidos = [m for m in movs if m['estado'] == 'recibido']
    if any(m['receptor'] == 'profesional' and m['profesional_id'] not in (None, pid) for m in recibidos):
        return None, 'cobro_de_otro'
    fecha = reservas.normalizar_fecha(cita['fecha']) or cita['fecha']
    conc = acuerdos.conciliacion(db, cita['id'])            # revisión 0018 · D: conciliación explícita (0019)
    if conc is not None and conc['profesional_id'] != pid:
        return None, 'conciliar_prestador'
    if acuerdos.disponible(db) and prest is None and conc is None:
        return None, 'sin_prestador'                       # con 0017+: nunca se infiere quién prestó
    pacto = acuerdos.acuerdo(db, cita['id'], pid)
    if acuerdos.disponible(db) and (pacto is None or pacto['version'] != resp['version']):
        if conc is None:
            return None, 'revision_acuerdo'                # sin acuerdo para la asignación vigente → revisión
        if conc['puntos_basicos'] is None:
            return None, 'por_definir'
        t = {'id': None, 'puntos_basicos': conc['puntos_basicos']}
        destino = conc.get('recargo_destino')              # revisión 0019 · 3: destino acreditado, nunca el global
    elif pacto is not None:                                # auditoría · hallazgo 5: lo pactado al asignar
        if pacto['puntos_basicos'] is None:
            return None, 'por_definir'
        t = {'id': pacto['tarifa_id'], 'puntos_basicos': pacto['puntos_basicos']}
        destino = acuerdos.destino_acordado(db, cita['id'], pid, pacto)   # el aceptado en esa versión
    else:                                                  # sin 0017 (flujo anterior): regla por fecha
        t = tarifa_para(db, pid, cita.get('servicio'), fecha)
        destino = acuerdos.AJUSTE
    if t is None:
        return None, 'sin_tarifa'

    def neto_por(receptor):
        cob = sum(m['monto_centavos'] for m in recibidos if m['tipo'] in pagos.TIPOS_COBRO and m['receptor'] == receptor)
        dev = sum(m['monto_centavos'] for m in recibidos if m['tipo'] == 'reembolso' and m['receptor'] == receptor)
        return cob - dev
    total = r['base_comision']                             # lo cobrado neto del servicio (incluye el recargo de zona)
    servicio_base, recargo = acuerdos.partes(cita)
    base = min(total, servicio_base)                       # lo cobrado cubre primero el servicio y después el recargo
    recargo_cobrado = total - base
    calc = acuerdos.calculo(base, recargo_cobrado, t['puntos_basicos'], destino)
    if recargo_cobrado and calc['recargo_destino'] not in ('plataforma', 'profesional'):
        return None, 'recargo_por_definir'
    com, neto_prof = calc['comision'], calc['neto']
    rp, rprof = neto_por('plataforma'), neto_por('profesional')
    if rp + rprof != total:                                # lo repartido debe cuadrar con lo recibido
        return None, 'no_cuadra'
    linea = {'cita_id': cita['id'], 'base_centavos': base, 'tarifa_id': t['id'], 'puntos_basicos': t['puntos_basicos'],
             'comision_centavos': com, 'neto_profesional': neto_prof, 'recibido_plataforma': rp,
             'recibido_profesional': rprof, 'saldo_centavos': neto_prof - rprof,
             'recargo_centavos': recargo_cobrado, 'recargo_destino': calc['recargo_destino'],
             'conciliada': conc is not None,
             'fecha': fecha, 'hora': cita.get('hora'), 'servicio': PR.servicio_corto(cita.get('servicio'))}
    linea['huella'] = _huella({k: linea[k] for k in ('base_centavos', 'tarifa_id', 'puntos_basicos', 'recibido_plataforma',
                                                     'recibido_profesional', 'recargo_centavos', 'recargo_destino')}
                              | {'movs': [(m['id'], m['estado']) for m in movs]})
    return linea, None


def _cierre_pendiente(db, cita_id):
    """N2: con la migración del estándar de servicio, una cita completada desde el flujo nuevo necesita el cierre
    validado por Jesús. Las citas cerradas antes (sin solicitud de cierre) no se bloquean retroactivamente."""
    if not dbmod.tiene_tabla(db, 'cita_cierres'):
        return False
    f = db.execute('SELECT estado FROM cita_cierres WHERE cita_id=? ORDER BY id DESC LIMIT 1', (cita_id,)).fetchone()
    return f is not None and f[0] != 'validado'


def _soporte_abierto(db, cita_id):
    if not dbmod.tiene_tabla(db, 'casos_soporte'):
        return False
    return db.execute("SELECT 1 FROM casos_soporte WHERE cita_id=? AND estado <> 'resuelto' AND bloquea_liquidacion=1",
                      (cita_id,)).fetchone() is not None


def _ya_liquidada(db, cita_id, excluir_liq=None):
    f = db.execute('SELECT l.liquidacion_id FROM liquidacion_lineas l WHERE l.cita_id=? AND l.vigente=1',
                   (cita_id,)).fetchone()
    return f is not None and f[0] != excluir_liq


def candidatas(db, pid, desde, hasta, excluir_liq=None):
    """(lineas, bloqueadas) del periodo: citas con responsable `pid` y fecha en [desde, hasta]."""
    lineas, bloqueadas = [], []
    filas = db.execute('SELECT c.* FROM citas c JOIN cita_responsables r ON r.cita_id=c.id WHERE r.profesional_id=? '
                       "AND c.estado <> 'rechazada' ORDER BY c.fecha, c.hora, c.id", (pid,)).fetchall()
    for f in filas:
        c = dict(f)
        fecha = reservas.normalizar_fecha(c['fecha'])
        if not fecha or not desde <= fecha <= hasta:
            continue
        if _ya_liquidada(db, c['id'], excluir_liq):
            bloqueadas.append({'cita_id': c['id'], 'fecha': fecha, 'motivo': BLOQUEOS['ya_liquidada'], 'clave': 'ya_liquidada'})
            continue
        linea, bloqueo = evaluar_cita(db, c, pid)
        if linea:
            lineas.append(linea)
        else:
            bloqueadas.append({'cita_id': c['id'], 'fecha': fecha, 'motivo': BLOQUEOS[bloqueo], 'clave': bloqueo})
    return lineas, bloqueadas


def _totales(lineas, ajustes=0):
    t = {'servicio_centavos': sum(x['base_centavos'] for x in lineas),
         'comision_centavos': sum(x['comision_centavos'] for x in lineas),
         'recibido_plataforma': sum(x['recibido_plataforma'] for x in lineas),
         'recibido_profesional': sum(x['recibido_profesional'] for x in lineas),
         'ajustes_centavos': ajustes}
    t['saldo_centavos'] = sum(x['saldo_centavos'] for x in lineas) + ajustes
    return t


# ── Flujo ────────────────────────────────────────────────────

def _liq(db, liq_id):
    f = db.execute('SELECT * FROM liquidaciones WHERE id=?', (liq_id,)).fetchone()
    if f is None:
        raise LiquidacionInvalida('estado')
    return dict(f)


def crear_borrador(db, pid, desde, hasta, usuario, ahora, nota=''):
    _exigir(db)
    import profesionales as PR
    d, h = reservas.normalizar_fecha(desde), reservas.normalizar_fecha(hasta)
    if not d or not h or d > h:
        raise LiquidacionInvalida('periodo')
    pid = int(pid)

    def op():
        p = PR.obtener(db, pid)
        if p is None or p['rol'] == 'titular':
            raise LiquidacionInvalida('profesional')
        lineas, _ = candidatas(db, pid, d, h)
        if not lineas:
            raise LiquidacionInvalida('sin_lineas')
        t = _totales(lineas)
        liq = db.execute('INSERT INTO liquidaciones (profesional_id, periodo_desde, periodo_hasta, estado, version, '
                         'servicio_centavos, comision_centavos, recibido_plataforma, recibido_profesional, '
                         "ajustes_centavos, saldo_centavos, nota, creada_por, creada_en) VALUES (?, ?, ?, 'borrador', 1, "
                         '?, ?, ?, ?, 0, ?, ?, ?, ?)',
                         (pid, d, h, t['servicio_centavos'], t['comision_centavos'], t['recibido_plataforma'],
                          t['recibido_profesional'], t['saldo_centavos'], ' '.join((nota or '').split())[:200],
                          usuario, _txt(ahora))).lastrowid
        for x in lineas:
            db.execute('INSERT INTO liquidacion_lineas (liquidacion_id, cita_id, vigente, base_centavos, tarifa_id, '
                       'puntos_basicos, comision_centavos, neto_profesional, recibido_plataforma, recibido_profesional, '
                       'saldo_centavos, huella) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                       (liq, x['cita_id'], x['base_centavos'], x['tarifa_id'], x['puntos_basicos'], x['comision_centavos'],
                        x['neto_profesional'], x['recibido_plataforma'], x['recibido_profesional'], x['saldo_centavos'],
                        x['huella']))
        return liq
    try:
        return _transaccion(db, op)
    except Exception as exc:
        if 'ux_liquidacion_cita_vigente' in str(exc) or 'UNIQUE constraint failed: liquidacion_lineas' in str(exc):
            raise LiquidacionInvalida('ya_liquidada') from exc
        raise


def _revalidar(db, liq):
    """Cada línea debe seguir siendo liquidable con exactamente los mismos datos."""
    for l in lineas_de(db, liq['id']):
        c = db.execute('SELECT * FROM citas WHERE id=?', (l['cita_id'],)).fetchone()
        linea, _ = evaluar_cita(db, dict(c), liq['profesional_id'])
        if linea is None or linea['huella'] != l['huella']:
            raise LiquidacionInvalida('lineas_cambiaron')


def _transicion(db, liq_id, version, de, a, usuario, ahora, revalidar=False):
    _exigir(db)

    def op():
        liq = _liq(db, liq_id)
        if liq['estado'] == a and int(version) == liq['version'] - 1:
            return False                                             # reintento del mismo envío
        if liq['estado'] not in de:
            raise LiquidacionInvalida('estado')
        if int(version) != liq['version']:
            raise LiquidacionInvalida('cambio_concurrente')
        if revalidar:
            _revalidar(db, liq)
        extra = {'revision': ', revisada_por=?, revisada_en=?', 'cerrada': ', cerrada_por=?, cerrada_en=?'}.get(a, '')
        params = (usuario, _txt(ahora)) if extra else ()
        cur = db.execute(f'UPDATE liquidaciones SET estado=?, version=version+1{extra} WHERE id=? AND version=?',
                         (a, *params, liq_id, liq['version']))
        if cur.rowcount != 1:
            raise LiquidacionInvalida('cambio_concurrente')
        if a == 'anulada':
            db.execute('UPDATE liquidacion_lineas SET vigente=0 WHERE liquidacion_id=?', (liq_id,))
        if a == 'cerrada':
            import avisos
            avisos.encolar_en_transaccion(db, 'liquidacion_cerrada', None, ahora,
                                          detalle=f"liq {liq_id}: saldo {pagos.formatear(liq['saldo_centavos'])}",
                                          profesional_id=liq['profesional_id'])
        return True
    return _transaccion(db, op)


def enviar_a_revision(db, liq_id, version, usuario, ahora):
    return _transicion(db, liq_id, version, ('borrador',), 'revision', usuario, ahora, revalidar=True)


def cerrar(db, liq_id, version, usuario, ahora):
    """Cierre SIMULADO: no hay transferencia; queda constancia de lo que habría que pagar o cobrar."""
    return _transicion(db, liq_id, version, ('revision',), 'cerrada', usuario, ahora, revalidar=True)


def anular(db, liq_id, version, usuario, ahora):
    return _transicion(db, liq_id, version, ('borrador', 'revision'), 'anulada', usuario, ahora)


def ajustar(db, liq_id, version, monto, motivo, usuario, ahora, cita_id=None):
    """Ajuste firmado (+ NomadCuts debe más; − el profesional debe más). Solo en borrador o revisión."""
    _exigir(db)
    motivo = ' '.join((motivo or '').split())[:200]
    if not motivo:
        raise LiquidacionInvalida('motivo')
    t = str(monto or '').strip().replace(',', '.')
    signo = -1 if t.startswith('-') else 1
    try:
        cents = signo * pagos.a_centavos(t.lstrip('+-'))
    except pagos.PagoInvalido:
        raise LiquidacionInvalida('monto')

    def op():
        liq = _liq(db, liq_id)
        if liq['estado'] not in ('borrador', 'revision'):
            raise LiquidacionInvalida('estado')
        if int(version) != liq['version']:
            raise LiquidacionInvalida('cambio_concurrente')
        db.execute('INSERT INTO liquidacion_ajustes (liquidacion_id, monto_centavos, motivo, cita_id, creada_por, creada_en) '
                   'VALUES (?, ?, ?, ?, ?, ?)', (liq_id, cents, motivo, cita_id, usuario, _txt(ahora)))
        db.execute('UPDATE liquidaciones SET ajustes_centavos=ajustes_centavos+?, saldo_centavos=saldo_centavos+?, '
                   "version=version+1, estado='borrador' WHERE id=?", (cents, cents, liq_id))
        return True
    return _transaccion(db, op)


def lineas_de(db, liq_id):
    return [dict(f) for f in db.execute('SELECT * FROM liquidacion_lineas WHERE liquidacion_id=? ORDER BY cita_id',
                                        (liq_id,)).fetchall()]


def ajustes_de(db, liq_id):
    return [dict(f) for f in db.execute('SELECT * FROM liquidacion_ajustes WHERE liquidacion_id=? ORDER BY id',
                                        (liq_id,)).fetchall()]


def listar(db, pid=None):
    if not disponible(db):
        return []
    sql = 'SELECT l.*, p.nombre FROM liquidaciones l JOIN profesionales p ON p.id=l.profesional_id'
    params = ()
    if pid:
        sql += ' WHERE l.profesional_id=?'
        params = (pid,)
    return [dict(f) for f in db.execute(sql + ' ORDER BY l.id DESC', params).fetchall()]


def obtener(db, liq_id):
    f = db.execute('SELECT l.*, p.nombre FROM liquidaciones l JOIN profesionales p ON p.id=l.profesional_id '
                   'WHERE l.id=?', (liq_id,)).fetchone()
    return dict(f) if f else None


def cambios_tras_cierre(db, liq_id):
    """Citas de una liquidación cerrada cuyos datos cambiaron después (se corrigen con un ajuste en otra)."""
    liq = _liq(db, liq_id)
    res = []
    for l in lineas_de(db, liq_id):
        c = db.execute('SELECT * FROM citas WHERE id=?', (l['cita_id'],)).fetchone()
        linea, bloqueo = evaluar_cita(db, dict(c), liq['profesional_id'])
        if bloqueo == 'ya_liquidada':
            continue
        if linea is None or linea['huella'] != l['huella']:
            res.append({'cita_id': l['cita_id'], 'motivo': BLOQUEOS.get(bloqueo) or 'Cambiaron los pagos o la tarifa'})
    return res


def texto_saldo(cents):
    if cents > 0:
        return f'NomadCuts debe {pagos.formatear(cents)}'
    if cents < 0:
        return f'El profesional debe {pagos.formatear(-cents)}'
    return 'Sin saldo pendiente'
