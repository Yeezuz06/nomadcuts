"""
Auditoría de la entrega integral · acuerdos que se respetan (migración 0017).

· Remuneración pactada (hallazgo 5): al ASIGNAR a un profesional se fija su acuerdo para esa versión de la
  asignación (tarifa, puntos básicos y base). Una tarifa registrada después —aunque sea retroactiva— no lo cambia.
  Si no hay regla acreditada en ese momento, el acuerdo queda «Por definir» y la liquidación lo bloquea.
· Evidencias de servicio (hallazgo 2): cada llegada, lista y cierre guarda profesional y versión de la asignación.
  Un relevo con un cierre pendiente se bloquea hasta resolverlo con motivo; un relevo autorizado archiva las
  evidencias anteriores (historial) y el sustituto debe registrar las suyas.
· Prestador efectivo (hallazgo 2): se fija al completar. Reseña y liquidación se vinculan a esa identidad; si no
  coincide con el responsable vigente, la cita queda para conciliación.

Todo se escribe DENTRO de la transacción de quien llama (sin commits propios). Sin 0017: no hace nada.
"""
import db as dbmod
import reservas

BASE = 'precio_sin_recargo'
EVIDENCIAS = ('cita_hitos', 'cita_checklist', 'cita_cierres')


def disponible(db):
    return dbmod.tiene_tabla(db, 'cita_prestador')


def _txt(ahora):
    return ahora.isoformat(timespec='seconds')


def _version(db, cita_id):
    f = db.execute('SELECT version FROM cita_responsables WHERE cita_id=?', (cita_id,)).fetchone()
    return f[0] if f else 0


# ── Remuneración pactada ─────────────────────────────────────

def fijar(db, cita_id, pid, usuario, ahora, origen='asignacion'):
    """Acuerdo de la asignación VIGENTE (versión actual). Reintento → sin cambios."""
    if not disponible(db) or not dbmod.tiene_tabla(db, 'comision_tarifas'):
        return None
    import liquidaciones as LQ
    import profesionales as PR
    p = PR.obtener(db, pid)
    if p is None or p.get('rol') == 'titular':
        return None                                       # el titular no tiene comisión interna
    version = _version(db, cita_id)
    if db.execute('SELECT 1 FROM cita_acuerdos WHERE cita_id=? AND version=?', (cita_id, version)).fetchone():
        return None
    c = db.execute('SELECT fecha, servicio FROM citas WHERE id=?', (cita_id,)).fetchone()
    fecha = reservas.normalizar_fecha(c[0]) or c[0]
    of = oferta_vigente(db, cita_id, pid)
    if of is not None:                                    # revisión 0018 · D: se conserva la oferta que aceptó
        t = {'id': of['tarifa_id'], 'puntos_basicos': of['puntos_basicos']} if of['puntos_basicos'] is not None else None
        origen = f'{origen} · oferta #{of["id"]}'
        destino = of.get('recargo_destino')               # 0019 · 3: el destino que vio (NULL = no acreditado)
    else:
        t = LQ.tarifa_para(db, pid, c[1], fecha)
        destino = destino_recargo()                       # asignación directa: el ajuste vigente al aceptar
    cols, vals = ['cita_id', 'profesional_id', 'version', 'tarifa_id', 'puntos_basicos', 'base', 'origen', 'fijado_por',
                  'fijado_en'], [cita_id, pid, version, t['id'] if t else None, t['puntos_basicos'] if t else None,
                                 BASE, origen, usuario, _txt(ahora)]
    if con_destino(db):
        cols.append('recargo_destino'); vals.append(destino)
    db.execute(f"INSERT INTO cita_acuerdos ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)
    return t


def acuerdo(db, cita_id, pid):
    """Acuerdo vigente de `pid` en la cita (el de la versión más reciente en la que fue responsable) o None."""
    if not disponible(db):
        return None
    f = db.execute('SELECT * FROM cita_acuerdos WHERE cita_id=? AND profesional_id=? ORDER BY version DESC LIMIT 1',
                   (cita_id, pid)).fetchone()
    return dict(f) if f else None


# ── Revisión 0018 · D: REGLA ÚNICA de remuneración (estimación, oferta, acuerdo, liquidación, tablero, exportación) ──
DESTINOS_RECARGO = {'': 'Por definir', 'plataforma': 'NomadCuts', 'profesional': 'El profesional'}


def destino_recargo():
    """Quién recibe el recargo de zona. Decisión comercial pendiente: por defecto «Por definir» ('')."""
    import config
    v = (getattr(config, 'RECARGO_DESTINATARIO', '') or '').strip().lower()
    return v if v in ('plataforma', 'profesional') else ''


def partes(cita):
    """(base del servicio, recargo de zona) en centavos. `citas.precio` incluye el recargo."""
    import profesionales as PR
    recargo = max(int(cita.get('recargo_centavos') or 0), 0)
    return max(PR.precio_centavos(cita) - recargo, 0), recargo


AJUSTE = object()   # «usa el ajuste global»: solo para ofertas NUEVAS (estimaciones antes de aceptar)


def con_destino(db):
    """0020: el destino del recargo se conserva por oferta, acuerdo y conciliación."""
    return dbmod.tiene_columna(db, 'cita_acuerdos', 'recargo_destino') and \
        dbmod.tiene_columna(db, 'remuneracion_ofertas', 'huella')


def calculo(base, recargo, puntos_basicos, destino=AJUSTE):
    """La comisión se calcula SOLO sobre el servicio; el recargo se identifica aparte y va a su destinatario (si está
    por definir, no se suma a nadie). Ejemplo: $30 + $5 de zona al 20 % → comisión $6, servicio $24, recargo $5.
    Revisión 0019 · 3: `destino` es el ACEPTADO (oferta, acuerdo o conciliación); None = no acreditado. Solo una
    oferta nueva usa el ajuste global (`AJUSTE`)."""
    import liquidaciones as LQ
    destino = destino_recargo() if destino is AJUSTE else destino
    if puntos_basicos is None:
        return {'base': base, 'recargo': recargo, 'puntos_basicos': None, 'comision': None, 'neto': None,
                'recargo_destino': destino}
    com = LQ.comision(base, puntos_basicos)
    return {'base': base, 'recargo': recargo, 'puntos_basicos': puntos_basicos, 'comision': com,
            'neto': base - com + (recargo if destino == 'profesional' else 0), 'recargo_destino': destino}


def _tarifa_hoy(db, cita, pid):
    import liquidaciones as LQ
    return LQ.tarifa_para(db, pid, cita.get('servicio'), reservas.normalizar_fecha(cita.get('fecha')) or cita.get('fecha'))


def estimacion(db, cita, pid):
    """Remuneración propia ESTIMADA antes de aceptar (regla única; tarifa vigente hoy o la oferta ya aceptada).
    None = por definir."""
    if not dbmod.tiene_tabla(db, 'comision_tarifas'):
        return None
    r = remuneracion_actual(db, cita, pid)
    return r['neto'] if r else None


def con_ofertas(db):
    return dbmod.tiene_tabla(db, 'remuneracion_ofertas')


def oferta_vigente(db, cita_id, pid):
    """Última oferta económica que el profesional VIO y aceptó en esta cita (respuesta o reconfirmación)."""
    if not con_ofertas(db):
        return None
    f = db.execute('SELECT * FROM remuneracion_ofertas WHERE cita_id=? AND profesional_id=? ORDER BY id DESC LIMIT 1',
                   (cita_id, pid)).fetchone()
    return dict(f) if f else None


def remuneracion_actual(db, cita, pid):
    """Remuneración de `pid` con el precio ACTUAL: con el porcentaje del acuerdo (si ya es responsable), si no el de
    la oferta que aceptó (se conserva aunque la tarifa cambie) y, si no, la tarifa vigente hoy. None sin tablas."""
    if not dbmod.tiene_tabla(db, 'comision_tarifas'):
        return None
    import profesionales as PR
    p = PR.obtener(db, pid)
    if p is None or p.get('rol') == 'titular':
        return None
    base, recargo = partes(cita)
    pacto = acuerdo(db, cita['id'], pid) if cita.get('id') else None
    if pacto is not None and pacto.get('version') == _version(db, cita['id']):
        return dict(calculo(base, recargo, pacto['puntos_basicos'], destino_acordado(db, cita['id'], pid, pacto)),
                    tarifa_id=pacto['tarifa_id'], fuente='acuerdo')
    of = oferta_vigente(db, cita['id'], pid) if cita.get('id') else None
    if of is not None:
        return dict(calculo(base, recargo, of['puntos_basicos'], of.get('recargo_destino')), tarifa_id=of['tarifa_id'],
                    fuente='oferta')
    t = _tarifa_hoy(db, cita, pid)
    return dict(calculo(base, recargo, t['puntos_basicos'] if t else None), tarifa_id=t['id'] if t else None,
                fuente='tarifa')


def destino_acordado(db, cita_id, pid, pacto=None):
    """Destino del recargo ACEPTADO para la asignación vigente de `pid`: el de una conciliación explícita (ajuste
    posterior acreditado) o el del acuerdo de esa versión. None = no acreditado (p. ej. acuerdo anterior a 0020):
    nunca se toma del ajuste global."""
    if not con_destino(db):
        return None
    conc = conciliacion(db, cita_id)
    if conc is not None and conc['profesional_id'] == pid and conc.get('recargo_destino') is not None:
        return conc['recargo_destino']
    pacto = pacto if pacto is not None else acuerdo(db, cita_id, pid)
    return pacto.get('recargo_destino') if pacto else None


def huella_oferta(propuesta_id, pid, revision, r):
    """Representación verificable de una oferta económica: propuesta, profesional, revisión, servicio base, tarifa,
    recargo, su destino y neto. El formulario la devuelve; el servidor la recalcula (no confía en importes)."""
    import hashlib
    import json
    datos = [propuesta_id, pid, revision, r['base'], r['tarifa_id'], r['puntos_basicos'], r['recargo'],
             r['recargo_destino'], r['neto']]
    return hashlib.sha256(json.dumps(datos, default=str).encode()).hexdigest()[:20]


def oferta_mostrada(db, cita, pid, propuesta_id=None):
    """La oferta económica que se MUESTRA ahora al profesional (con su huella), o None sin remuneración."""
    import liquidaciones as LQ
    import profesionales as PR
    if not LQ.activo(db):
        return None
    r = remuneracion_actual(db, cita, pid)
    if r is None:
        return None
    return dict(r, huella=huella_oferta(propuesta_id, pid, PR.revision_vigente(db, cita), r))


def registrar_oferta(db, cita, pid, origen, usuario, ahora, propuesta_id=None, mostrada=None):
    """Dentro de la transacción de la respuesta/reconfirmación: guarda lo que el profesional vio y aceptó.
    `mostrada`: la oferta ya verificada en esa transacción (se guarda tal cual, sin volver a leer la tarifa)."""
    if not con_ofertas(db):
        return None
    import profesionales as PR
    r = mostrada if mostrada is not None else remuneracion_actual(db, cita, pid)
    if r is None:
        return None
    revision = PR.revision_vigente(db, cita)
    cols = ['cita_id', 'propuesta_id', 'profesional_id', 'revision', 'tarifa_id', 'puntos_basicos', 'base_centavos',
            'recargo_centavos', 'neto_centavos', 'origen', 'registrada_por', 'registrada_en']
    vals = [cita['id'], propuesta_id, pid, revision, r['tarifa_id'], r['puntos_basicos'], r['base'], r['recargo'],
            r['neto'], origen, usuario, _txt(ahora)]
    if con_destino(db):
        cols += ['recargo_destino', 'huella']
        vals += [r['recargo_destino'], r.get('huella') or huella_oferta(propuesta_id, pid, revision, r)]
    return db.execute(f"INSERT INTO remuneracion_ofertas ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                      vals).lastrowid


def remuneracion_cambiada(db, cita, pid):
    """True si el neto que aceptó el profesional (su última oferta) ya no coincide con el que cobraría ahora.
    Sin oferta registrada (asignación directa o anterior a 0019): no hay base para comparar → False."""
    of = oferta_vigente(db, cita['id'], pid)
    if of is None:
        return False
    r = remuneracion_actual(db, cita, pid)
    return r is not None and r['neto'] != of['neto_centavos']


# ── Conciliación explícita (0019) ────────────────────────────

def conciliacion(db, cita_id):
    if not con_ofertas(db):
        return None
    f = db.execute('SELECT * FROM cita_conciliaciones WHERE cita_id=?', (cita_id,)).fetchone()
    return dict(f) if f else None


def conciliar(db, cita_id, pid, porcentaje, motivo, evidencia, usuario, ahora, recargo_destino=None):
    """Jesús acredita quién prestó el servicio y la remuneración de una cita sin acuerdo/prestador (p. ej. anterior a
    0017), con motivo y evidencia. No reescribe cierres ni acuerdos existentes. Devuelve False si ya estaba."""
    import liquidaciones as LQ
    motivo, evidencia = ' '.join((motivo or '').split())[:300], ' '.join((evidencia or '').split())[:300]
    if not motivo or not evidencia:
        raise LQ.LiquidacionInvalida('conciliacion_incompleta')
    pb = LQ.puntos_basicos(porcentaje) if str(porcentaje or '').strip() else None
    destino = recargo_destino if recargo_destino in ('plataforma', 'profesional') else None   # vacío = no acreditado

    def op():
        if conciliacion(db, cita_id):
            return False
        cols, vals = ['cita_id', 'profesional_id', 'puntos_basicos', 'tarifa_id', 'motivo', 'evidencia',
                      'conciliado_por', 'conciliado_en'], [cita_id, int(pid), pb, None, motivo, evidencia, usuario,
                                                           _txt(ahora)]
        if con_destino(db):
            cols.append('recargo_destino'); vals.append(destino)
        db.execute(f"INSERT INTO cita_conciliaciones ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)
        import saldos
        if saldos.activo(db):
            saldos.bloquear(db, int(pid))
            saldos.reevaluar(db, cita_id, usuario, ahora)
        return True
    return LQ._transaccion(db, op)


# ── Evidencias y relevo ──────────────────────────────────────

def cierre_pendiente(db, cita_id):
    return dbmod.tiene_tabla(db, 'cita_cierres') and db.execute(
        "SELECT 1 FROM cita_cierres WHERE cita_id=? AND estado='solicitado'", (cita_id,)).fetchone() is not None


def al_cambiar_responsable(db, cita_id, anterior, nuevo, usuario, ahora):
    """Antes de cambiar de responsable (misma transacción). Con un cierre pendiente → bloqueo. Si había evidencias
    de otra persona, se archivan (historial) y el sustituto no las hereda."""
    import profesionales as PR
    if anterior is None or anterior == nuevo or not dbmod.tiene_tabla(db, 'cita_hitos'):
        return 0
    if cierre_pendiente(db, cita_id):
        raise PR.AsignacionInvalida('cierre_pendiente')
    if not disponible(db):
        return 0
    n = 0
    for tabla, tipo, detalle in (('cita_hitos', 'hito', 'hito'), ('cita_checklist', 'checklist', "momento || ':' || item"),
                                 ('cita_cierres', 'cierre', "estado || ':' || nota")):
        en = 'en' if tabla != 'cita_cierres' else 'solicitado_en'
        filas = db.execute(f'SELECT id, profesional_id, version, {detalle}, {en} FROM {tabla} WHERE cita_id=?',
                           (cita_id,)).fetchall()
        for f in filas:
            db.execute('INSERT INTO servicio_evidencias_hist (cita_id, profesional_id, version, tipo, detalle, '
                       'registrado_en, archivado_por, archivado_en, motivo) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                       (cita_id, f[1] if f[1] is not None else anterior, f[2], tipo, f[3], f[4], usuario, _txt(ahora),
                        'Relevo autorizado: evidencias de la persona anterior'))
            db.execute(f'DELETE FROM {tabla} WHERE id=?', (f[0],))
            n += 1
    return n


def historial_evidencias(db, cita_id):
    if not disponible(db):
        return []
    return [dict(f) for f in db.execute('SELECT * FROM servicio_evidencias_hist WHERE cita_id=? ORDER BY id',
                                        (cita_id,)).fetchall()]


# ── Prestador efectivo ───────────────────────────────────────

def registrar_prestador(db, cita_id, origen, usuario, ahora, pid=None):
    """Al completar. Por defecto, el responsable vigente en ese instante (misma transacción)."""
    if not disponible(db) or db.execute('SELECT 1 FROM cita_prestador WHERE cita_id=?', (cita_id,)).fetchone():
        return None
    r = db.execute('SELECT profesional_id, version FROM cita_responsables WHERE cita_id=?', (cita_id,)).fetchone()
    if r is None and pid is None:
        return None
    pid = pid if pid is not None else r[0]
    db.execute('INSERT INTO cita_prestador (cita_id, profesional_id, version, origen, registrado_por, registrado_en) '
               'VALUES (?, ?, ?, ?, ?, ?)', (cita_id, pid, r[1] if r else 0, origen, usuario, _txt(ahora)))
    return pid


def prestador(db, cita_id):
    if not disponible(db):
        return None
    f = db.execute('SELECT * FROM cita_prestador WHERE cita_id=?', (cita_id,)).fetchone()
    return dict(f) if f else None


def join_quien_presto(db, alias_cita='v'):
    """(JOIN, expresión) para atribuir una reseña/servicio a quien lo PRESTÓ: el prestador registrado al completar
    (0017) o, si no hay, el responsable vigente. Auditoría · H2."""
    if disponible(db):
        return (f" JOIN cita_responsables r ON r.cita_id={alias_cita}.cita_id "
                f"LEFT JOIN cita_prestador cp ON cp.cita_id={alias_cita}.cita_id ",
                'COALESCE(cp.profesional_id, r.profesional_id)')
    return f" JOIN cita_responsables r ON r.cita_id={alias_cita}.cita_id ", 'r.profesional_id'
