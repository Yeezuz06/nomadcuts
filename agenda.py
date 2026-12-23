"""
Agenda, disponibilidad y traslados (documento maestro · O2–O4).

Punto ÚNICO para decidir si una cita cabe en una franja. Lo usan la reserva web, el panel, la API, la
reasignación, la confirmación y la reprogramación, en lugar de repetir la regla en cada ruta.

· Modo global (por defecto, el de siempre): una sola agenda. `reservas.validar_franja` y el índice único
  `ux_citas_franja_activa` impiden dos citas a la vez.
· Logística (migración 0011): horario semanal por profesional con descansos, excepciones por fecha, zonas con
  identificador estable, matriz direccional de traslados y duración/preparación/limpieza por servicio.
  `evaluar()` comprueba que desde la cita anterior se llega a la nueva y que desde la nueva se llega a la
  siguiente, sin sumar dos veces el mismo margen. Si falta un traslado o la zona, NO hay confirmación automática:
  «Revisión manual» con su motivo.
· Agenda múltiple (O4, `config.AGENDA_MULTIPLE` + 0012): la misma hora para personas diferentes; una misma
  persona nunca en intervalos incompatibles.

Todas las horas son de Panamá; los minutos se cuentan desde las 00:00 del día de la cita.
"""

import db as dbmod
import reservas

DURACION, PREPARACION, LIMPIEZA = reservas.DURACION_MIN, 0, 0
PASO_MIN = 30                       # granularidad de las horas alternativas

MOTIVOS = {
    'sin_horario': 'Sin horario cargado ese día',
    'ausencia': 'Ausencia, vacaciones o bloqueo ese día',
    'fuera_de_disponibilidad': 'Fuera de su disponibilidad',
    'ocupado': 'Tiene otra cita a esa hora',
    'traslado_antes': 'No llega a tiempo desde la cita anterior',
    'traslado_despues': 'No llegaría a tiempo a la cita siguiente',
    'zona_desconocida': 'Revisión manual: la cita no tiene zona validada',
    'traslado_sin_dato': 'Revisión manual: falta el tiempo de traslado entre zonas',
    'zona_no_cubierta': 'No cubre esa zona',
    'retenida': 'Hay otra solicitud reteniendo esa franja',
    'sin_asignar': 'Hay una cita sin asignar a esa hora (ocupa a todo el equipo hasta asignarla)',
}


def _tabla(db, t):
    try:
        return dbmod.tiene_tabla(db, t)
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


def logistica(db):
    return _tabla(db, 'zonas') and _tabla(db, 'disponibilidad_semanal')


def modo_base(db):
    """Modo registrado en la base ('global' | 'multiple'), o None sin la migración 0012."""
    if not _tabla(db, 'agenda_modo'):
        return None
    f = db.execute('SELECT modo FROM agenda_modo WHERE id=1').fetchone()
    return f[0] if f else None


def multiple(db):
    """Agenda múltiple EFECTIVA: configuración AGENDA_MULTIPLE + migraciones 0011/0012 + modo 'multiple' en la base.
    Si la base está en 'multiple' pero la configuración se apaga, se valida como agenda global (más estricta:
    nunca acepta reservas incoherentes; las simultáneas ya existentes se conservan)."""
    import config
    return bool(getattr(config, 'AGENDA_MULTIPLE', False)) and modo_base(db) == 'multiple' and logistica(db)


def _min(hora):
    h = reservas.normalizar_hora(hora)
    if not h:
        return None
    a, b = h.split(':')
    return int(a) * 60 + int(b)


def _hhmm(m):
    return f'{m // 60:02d}:{m % 60:02d}'


# ── Parámetros ───────────────────────────────────────────────

def parametros_servicio(db, servicio):
    """(duración, preparación, limpieza) del servicio del catálogo; sin fila → 60/0/0 (valor heredado)."""
    import profesionales as PR
    nombre = PR.servicio_corto(servicio)
    if logistica(db) and _tabla(db, 'servicio_parametros'):
        f = db.execute('SELECT * FROM servicio_parametros WHERE servicio=?', (nombre,)).fetchone()
        if f:
            return f['duracion_min'], f['preparacion_min'], f['limpieza_min']
    return DURACION, PREPARACION, LIMPIEZA


def tiempos_cita(db, cita):
    """Duración ACORDADA (copiada en la cita) o la del servicio; preparación y limpieza del servicio."""
    dur, prep, limp = parametros_servicio(db, cita.get('servicio'))
    try:
        acordada = int(cita.get('duracion_min') or 0)
    except (TypeError, ValueError):
        acordada = 0
    return (acordada if acordada > 0 else dur), prep, limp


def traslado(db, origen, destino):
    """Minutos de origen a destino (direccional). Misma zona → 0. Sin dato → None (revisión manual)."""
    if origen is None or destino is None:
        return None
    if origen == destino:
        return 0
    f = db.execute('SELECT minutos FROM zona_traslados WHERE origen_id=? AND destino_id=?', (origen, destino)).fetchone()
    return f[0] if f else None


def zonas(db, activas=True):
    if not logistica(db):
        return []
    sql = 'SELECT * FROM zonas' + (' WHERE activa=1' if activas else '') + ' ORDER BY nombre'
    return [dict(f) for f in db.execute(sql).fetchall()]


def zona(db, zona_id):
    if not zona_id or not logistica(db):
        return None
    f = db.execute('SELECT * FROM zonas WHERE id=?', (zona_id,)).fetchone()
    return dict(f) if f else None


def zonas_de(db, pid):
    if not logistica(db):
        return set()
    return {f[0] for f in db.execute('SELECT zona_id FROM profesional_zonas WHERE profesional_id=?', (pid,)).fetchall()}


def zona_por_texto(db, texto):
    """Equivalencia revisada de un texto heredado: (zona_id | None, revisado). Sin fila → no revisado."""
    t = ' '.join((texto or '').split()).lower()
    if not t or not logistica(db):
        return None, False
    f = db.execute('SELECT zona_id, revisado_en FROM zona_alias WHERE texto=?', (t,)).fetchone()
    if f is None:
        z = db.execute('SELECT id FROM zonas WHERE lower(nombre)=? OR clave=?', (t, t)).fetchone()
        return (z[0], True) if z else (None, False)
    return f['zona_id'], f['revisado_en'] is not None


# ── Disponibilidad ───────────────────────────────────────────

def _restar(ventanas, ini, fin):
    res = []
    for a, b in ventanas:
        if fin <= a or ini >= b:
            res.append((a, b))
            continue
        if a < ini:
            res.append((a, ini))
        if fin < b:
            res.append((fin, b))
    return res


def ventanas(db, pid, fecha):
    """Franjas disponibles del profesional ese día (minutos). Devuelve (ventanas, motivo_si_vacío)."""
    d = reservas.leer_fecha(fecha)
    if d is None:
        return [], 'sin_horario'
    filas = db.execute('SELECT inicio, fin FROM disponibilidad_semanal WHERE profesional_id=? AND dia=? ORDER BY inicio',
                       (pid, d.weekday())).fetchall()
    vs = [(_min(f['inicio']), _min(f['fin'])) for f in filas]
    vs = [(a, b) for a, b in vs if a is not None and b is not None and a < b]
    motivo = None if vs else 'sin_horario'
    iso = d.isoformat()
    for e in db.execute('SELECT * FROM disponibilidad_excepciones WHERE profesional_id=? AND fecha_desde<=? AND '
                        'fecha_hasta>=? ORDER BY id', (pid, iso, iso)).fetchall():
        ini, fin = _min(e['inicio']), _min(e['fin'])
        if e['tipo'] == 'extra' and ini is not None and fin is not None and ini < fin:
            vs = sorted(vs + [(ini, fin)])
            motivo = None
        elif e['tipo'] in ('ausencia', 'vacaciones') or ini is None or fin is None:
            vs, motivo = [], 'ausencia'
            break
        else:
            vs = _restar(vs, ini, fin)
            if not vs:
                motivo = 'ausencia'
    return vs, (motivo if not vs else None)


def compromisos(db, pid, fecha, excluir_id=None, ahora=None):
    """Citas activas del día de las que el profesional es responsable (y, con agenda múltiple, las retenciones
    provisionales a su nombre). Solo hora, duración, márgenes y zona: sin datos del cliente.
    UX-04.1: con `ahora`, lo del piloto que YA caducó no ocupa a nadie aunque ningún proceso lo haya limpiado. Lo
    heredado, lo confirmado y los relevos conservan la protección de siempre. Sin `ahora`, criterio conservador."""
    fecha_c = reservas.normalizar_fecha(fecha)
    if fecha_c is None:
        return []
    variantes = reservas.variantes_fecha(fecha_c)
    marcas = ', '.join('?' * len(variantes))
    filas = db.execute(f"SELECT c.* FROM citas c JOIN cita_responsables r ON r.cita_id = c.id "
                       f"WHERE r.profesional_id=? AND c.estado <> 'rechazada' AND c.fecha IN ({marcas})",
                       (pid, *variantes)).fetchall()
    res, vistos = [], set()
    for f in filas:
        c = dict(f)
        ini = _min(c['hora'])
        if c['id'] == excluir_id or ini is None or c['hora'] == reservas.SIN_HORA or \
                reservas.normalizar(c['estado']) in ('completada', 'no_asistio'):
            continue
        dur, prep, limp = tiempos_cita(db, c)
        res.append({'cita_id': c['id'], 'ini': ini, 'fin': ini + dur, 'prep': prep, 'limp': limp,
                    'zona_id': c.get('zona_id'), 'tipo': 'cita'})
        vistos.add(c['id'])
    if multiple(db):
        # Criterio conservador para citas heredadas o sin asignar y sin retención: ocupan a TODOS hasta que
        # Jesús las asigne (no se adivina quién las atiende).
        for f in db.execute(f"SELECT c.* FROM citas c WHERE c.estado <> 'rechazada' AND c.fecha IN ({marcas}) "
                            "AND NOT EXISTS (SELECT 1 FROM cita_responsables r WHERE r.cita_id = c.id) "
                            "AND NOT EXISTS (SELECT 1 FROM agenda_retenciones h WHERE h.cita_id = c.id AND "
                            "h.estado = 'activa')", variantes).fetchall():
            c = dict(f)
            ini = _min(c['hora'])
            if c['id'] == excluir_id or ini is None or c['hora'] == reservas.SIN_HORA or \
                    reservas.normalizar(c['estado']) in ('completada', 'no_asistio') or _espera_eleccion(db, c):
                continue
            dur, prep, limp = tiempos_cita(db, c)
            res.append({'cita_id': c['id'], 'ini': ini, 'fin': ini + dur, 'prep': prep, 'limp': limp,
                        'zona_id': c.get('zona_id'), 'tipo': 'sin_asignar'})
    if _tabla(db, 'agenda_retenciones'):
        for f in db.execute("SELECT r.*, c.hora, c.servicio, c.duracion_min, c.zona_id, c.estado, c.fecha "
                            "FROM agenda_retenciones r JOIN citas c ON c.id = r.cita_id "
                            f"WHERE r.profesional_id=? AND r.estado='activa' AND c.fecha IN ({marcas})",
                            (pid, *variantes)).fetchall():
            c = dict(f)
            if c['cita_id'] in vistos or c['cita_id'] == excluir_id or c['estado'] == 'rechazada' or \
                    not retencion_vigente(db, c, ahora):
                continue
            ini = _min(c['hora'])
            if ini is None:
                continue
            dur, prep, limp = tiempos_cita(db, c)
            res.append({'cita_id': c['cita_id'], 'ini': ini, 'fin': ini + dur, 'prep': prep, 'limp': limp,
                        'zona_id': c.get('zona_id'), 'tipo': 'retencion'})
    return sorted(res, key=lambda x: x['ini'])


def _espera_eleccion(db, cita):
    """UX-04.1 · solicitud del piloto, sin confirmar, cuya petición a una persona terminó: espera que el cliente vuelva a
    elegir y NO conserva hora. Una cita heredada (sin solicitud del piloto) o ya confirmada no entra aquí."""
    if not _piloto(db) or reservas.normalizar(cita['estado']) not in ('por_revisar', 'pendiente_pago'):
        return False
    return db.execute('SELECT 1 FROM propuestas p JOIN propuesta_ventanas v ON v.propuesta_id=p.id WHERE p.cita_id=? '
                      'LIMIT 1', (cita['id'],)).fetchone() is not None


PROTEGIDA = 'Hora protegida mientras el cliente elige'


def retencion_vigente(db, r, ahora):
    """¿Esta retención activa ocupa de verdad? UX-04.1: la protección breve de una alternativa caduca sola, y la hora de
    quien no respondió a tiempo queda libre en ese instante. Si respondió, no caduca por esperar a Jesús."""
    if ahora is None or not _piloto(db):
        return True
    t = ahora.isoformat(timespec='seconds')
    if r['motivo_orden'] == PROTEGIDA:
        return r['expira_en'] > t
    return db.execute(
        "SELECT 1 FROM propuestas p JOIN propuesta_ventanas v ON v.propuesta_id=p.id WHERE p.cita_id=? AND "
        "p.profesional_id=? AND p.estado='pendiente' AND v.vence_en<=? AND NOT EXISTS (SELECT 1 FROM propuesta_respuestas x "
        'WHERE x.propuesta_id=p.id)', (r['cita_id'], r['profesional_id'], t)).fetchone() is None


def _piloto(db):
    import saldos
    return saldos.activo(db)                                # UX-03: interruptor + migración 0022


def _ruta(db, origen, destino):
    """(minutos para comprobar | None, minutos con dato | None). UX-03: dentro de la misma zona vale el tiempo MEDIDO
    (diagonal de la matriz). UX-04.1: entre dos compromisos sin ese dato, revisión del trayecto: nunca se supone 0."""
    import config
    t = traslado(db, origen, destino)
    # Sin medir: margen fijo (si está configurado) para poder ofrecer la hora. El segundo valor sigue en None: se muestra
    # «por confirmar» y nunca se guarda como un tiempo medido.
    margen = (config.MARGEN_SIN_MEDIR_MIN or None) if _piloto(db) else None
    if not _piloto(db) or origen is None or origen != destino:
        return (margen if t is None else t), t
    f = db.execute('SELECT minutos FROM zona_traslados WHERE origen_id=? AND destino_id=?', (origen, destino)).fetchone()
    if f and f[0]:
        return f[0], f[0]
    return margen, None


def _origen(db, r, pid, fecha, s, prep, previo, vs, zona_id, ahora):
    """UX-03 · solo para solicitudes NUEVAS: de dónde saldría y si llega. Con una cita anterior cercana, desde ella; en la
    primera cita o tras un hueco largo, desde la zona que el profesional confirmó para ese turno. Sin origen no se
    inventa: `minutos` queda en None («por confirmar»). Devuelve un motivo de exclusión o None."""
    import config
    import sugerencias
    llega = s - prep
    if previo and llega - (previo['fin'] + previo['limp']) <= config.INTERVALO_LARGO_MIN:
        r.update(origen='cita_anterior', minutos=r['traslado_antes'])
        return None
    zona, origen, desde = sugerencias.salida_de(db, pid, fecha, s, ahora)
    if zona is None or zona_id is None:
        return None
    t = _ruta(db, zona, zona_id)[1]
    if t is None:
        return None
    if desde is None and not previo:
        desde = vs[0][0]                                    # sale al empezar su turno
    if desde is not None and llega - t < desde:
        return 'traslado_antes'
    r.update(origen=origen, minutos=t)
    if not previo:
        r['salida'] = _hhmm(max(llega - t, 0))
    return None


def evaluar(db, pid, fecha, hora, dur, prep, limp, zona_id, excluir_id=None, nueva=False, ahora=None):
    """Factibilidad de que `pid` atienda en `zona_id` de `hora` a `hora + dur` el día `fecha`.
    Devuelve {'ok', 'manual', 'motivo', 'salida', 'traslado_antes', 'traslado_despues', 'margen_antes',
    'margen_despues'}. ok=True: se puede proponer; manual=True: falta un dato y la confirmación automática se
    bloquea (revisión manual con motivo); ok=False y manual=False: excluido con motivo.
    UX-03: `nueva=True` añade el origen estimado (solo solicitudes nuevas; nunca reevalúa citas firmes)."""
    r = {'profesional_id': pid, 'ok': False, 'manual': False, 'motivo': None, 'salida': None,
         'traslado_antes': None, 'traslado_despues': None, 'margen_antes': None, 'margen_despues': None,
         'origen': None, 'minutos': None}
    s = _min(hora)
    if s is None:
        r['motivo'] = 'fuera_de_disponibilidad'
        return r
    e = s + dur
    vs, sin = ventanas(db, pid, fecha)
    if not vs:
        r['motivo'] = sin or 'sin_horario'
        return r
    if not any(a <= s - prep and e + limp <= b for a, b in vs):
        r['motivo'] = 'fuera_de_disponibilidad'
        return r
    comp = compromisos(db, pid, fecha, excluir_id, ahora)
    for c in comp:
        if (s - prep) < (c['fin'] + c['limp']) and (c['ini'] - c['prep']) < (e + limp):
            r['motivo'] = {'retencion': 'retenida', 'sin_asignar': 'sin_asignar'}.get(c['tipo'], 'ocupado')
            return r
    ruta = [c for c in comp if c['tipo'] != 'sin_asignar']     # una cita sin persona no está en la ruta de nadie
    previo = max((c for c in ruta if c['fin'] <= s), key=lambda c: c['fin'], default=None)
    siguiente = min((c for c in ruta if c['ini'] >= e), key=lambda c: c['ini'], default=None)
    manual = None
    if zona_id is None and (previo or siguiente):
        manual = 'zona_desconocida'
    if previo:
        t, dato = _ruta(db, previo['zona_id'], zona_id)
        if t is None:
            manual = manual or ('zona_desconocida' if previo['zona_id'] is None or zona_id is None else 'traslado_sin_dato')
        else:
            libre_desde = previo['fin'] + previo['limp']           # termina y limpia en la cita anterior
            debe_llegar = s - prep                                 # prepara en la nueva antes de empezar
            r['traslado_antes'] = dato
            r['margen_antes'] = debe_llegar - (libre_desde + t)
            r['salida'] = _hhmm(debe_llegar - t)
            if r['margen_antes'] < 0:
                r['motivo'] = 'traslado_antes'
                return r
    else:
        r['salida'] = None
    if siguiente:
        t, dato = _ruta(db, zona_id, siguiente['zona_id'])
        if t is None:
            manual = manual or ('zona_desconocida' if siguiente['zona_id'] is None or zona_id is None else 'traslado_sin_dato')
        else:
            r['traslado_despues'] = dato
            r['margen_despues'] = (siguiente['ini'] - siguiente['prep']) - (e + limp + t)
            if r['margen_despues'] < 0:
                r['motivo'] = 'traslado_despues'
                return r
    if nueva and _piloto(db):
        import sugerencias
        if sugerencias.activo(db):
            fallo = _origen(db, r, pid, reservas.normalizar_fecha(fecha), s, prep, previo, vs, zona_id, ahora)
            if fallo:
                r['motivo'] = fallo
                return r
    if manual:
        r.update(manual=True, motivo=manual)
        return r
    r['ok'] = True
    return r


def evaluar_cita(db, pid, cita, fecha=None, hora=None, zona_id='cita', nueva=False, ahora=None):
    dur, prep, limp = tiempos_cita(db, cita)
    z = cita.get('zona_id') if zona_id == 'cita' else zona_id
    return evaluar(db, pid, fecha or cita['fecha'], hora or cita['hora'], dur, prep, limp, z, excluir_id=cita['id'],
                   nueva=nueva, ahora=ahora)


def alternativas(db, pid, cita, fecha=None, limite=6, ahora=None):
    """Horas viables ese día para este profesional (pasos de 30 minutos dentro de sus ventanas)."""
    fecha = fecha or cita['fecha']
    dur, prep, limp = tiempos_cita(db, cita)
    vs, _ = ventanas(db, pid, fecha)
    res = []
    for a, b in vs:
        t = a + prep
        while t + dur + limp <= b and len(res) < limite:
            ev = evaluar(db, pid, fecha, _hhmm(t), dur, prep, limp, cita.get('zona_id'), excluir_id=cita['id'],
                         ahora=ahora)
            if ev['ok']:
                res.append(_hhmm(t))
            t += PASO_MIN
    return res


def candidatos(db, cita, fecha=None, hora=None, ahora=None, alternativas_=True):
    """Para cada profesional habilitado: aptitud + disponibilidad + traslados, con motivo de exclusión.
    Ordenados de forma explicable (ver `ordenar`). Sin datos del cliente."""
    import profesionales as PR
    profs = PR._perfiles(db)
    res = []
    for p in profs.values():
        if p['estado'] != 'habilitado':
            continue
        apto = PR.motivo_no_apto(p, cita, p['rev_ok'])
        fila = {'profesional_id': p['id'], 'nombre': p['nombre'], 'rol': p['rol'], 'apto': apto is None,
                'motivo_apto': PR.MENSAJES.get(apto, apto) if apto else None}
        if logistica(db):
            ev = evaluar_cita(db, p['id'], cita, fecha, hora, nueva=True, ahora=ahora)
            cobertura = zonas_de(db, p['id'])
            if cita.get('zona_id') and cobertura and cita['zona_id'] not in cobertura:
                ev = dict(ev, ok=False, manual=False, motivo='zona_no_cubierta')
            fila.update(ev)
            fila['motivo_txt'] = MOTIVOS.get(ev['motivo']) if ev['motivo'] else None
            fila['alternativas'] = alternativas(db, p['id'], cita, fecha, ahora=ahora) \
                if (alternativas_ and apto is None and not ev['ok']) else []
        else:
            fila.update(ok=apto is None, manual=False, motivo=None, motivo_txt=None, alternativas=[])
        fila['viable'] = fila['apto'] and fila['ok']
        if _piloto(db) and p['rol'] != 'titular':
            import saldos
            if saldos.pausado(db, p['id']):                  # UX-03: solo lo ve el panel; el cliente nunca el motivo
                fila.update(viable=False, pausado=True)
            elif saldos.en_disputa(db, p['id']):             # UX-04.1: solo una persona decide sus solicitudes nuevas
                fila['en_disputa'] = True
        res.append(fila)
    return ordenar(db, cita, res, ahora=ahora)


def carga(db, pid, fecha, ahora=None):
    return len(compromisos(db, pid, fecha, ahora=ahora))


def ordenar(db, cita, filas, preferido=None, ahora=None):
    """Orden explicable (O4): viables primero; luego preferencia del cliente compatible, menor traslado previo
    (sin cita anterior ese día = 0), menos carga ese día (reparto equilibrado) y, como desempate estable, el id."""
    fecha = cita.get('fecha')
    for f in filas:
        f['carga'] = carga(db, f['profesional_id'], fecha, ahora) if logistica(db) else 0
        f['razon_orden'] = []
        if preferido and f['profesional_id'] == preferido:
            f['razon_orden'].append('elegido por el cliente')
        if f.get('minutos') is not None:
            f['razon_orden'].append(f"{f['minutos']} min estimados")
        elif f.get('traslado_antes') is not None:
            f['razon_orden'].append(f"{f['traslado_antes']} min de traslado")
        f['razon_orden'].append(f"{f['carga']} cita(s) ese día")
    return sorted(filas, key=lambda f: (not f['viable'], f.get('manual', False) is True,
                                         0 if preferido and f['profesional_id'] == preferido else 1,
                                         *_clave_traslado(db, f),
                                         f['carga'], f['profesional_id']))


def _clave_traslado(db, f):
    """UX-03: sin dato va DESPUÉS de cualquier tiempo conocido. Con el piloto apagado, el orden de siempre."""
    if _piloto(db):
        return f.get('minutos') is None, f.get('minutos') or 0
    return False, f.get('traslado_antes') or 0


def citas_afectadas(db, pid, ahora):
    """Citas futuras vigentes del profesional que su disponibilidad actual ya no cubre (no se cancelan)."""
    if not logistica(db):
        return []
    res = []
    for f in db.execute("SELECT c.* FROM citas c JOIN cita_responsables r ON r.cita_id=c.id WHERE r.profesional_id=? "
                        "AND c.estado NOT IN ('rechazada', 'completada', 'no_asistio')", (pid,)).fetchall():
        c = dict(f)
        if not reservas.es_servicio_futuro(c['fecha'], c['hora'], ahora):
            continue
        ev = evaluar_cita(db, pid, c, ahora=ahora)
        if ev['motivo'] in ('sin_horario', 'ausencia', 'fuera_de_disponibilidad'):
            res.append({'cita_id': c['id'], 'fecha': c['fecha'], 'hora': c['hora'], 'motivo': MOTIVOS[ev['motivo']]})
    return res


def fuera_de_disponibilidad(db, cita, pid, nueva=False):
    """Para la regla de cobertura compartida (tablero, ficha, agenda, detalle): solo con horario cargado."""
    if not logistica(db):
        return None
    if not db.execute('SELECT 1 FROM disponibilidad_semanal WHERE profesional_id=? LIMIT 1', (pid,)).fetchone():
        return None                                         # sin horario cargado: no se infiere nada
    ev = evaluar_cita(db, pid, cita, nueva=nueva)
    return ev['motivo'] if ev['motivo'] in ('sin_horario', 'ausencia', 'fuera_de_disponibilidad', 'ocupado',
                                             'retenida', 'sin_asignar', 'traslado_antes', 'traslado_despues') else None


# ── Validación de franjas (reserva, reasignación, confirmación, reprogramación) ──

def validar_franja_cita(db, cita, fecha, hora, ahora):
    """Problema (clave de reservas.MENSAJES) para mover `cita` a fecha/hora, o None.
    Global: horario del negocio + choque con cualquier otra cita. Múltiple: horario del negocio + la persona
    responsable (o retenida) no puede solaparse ni quedarse sin traslado."""
    if not multiple(db):
        return reservas.validar_franja(db, fecha, hora, ahora, excluir_id=cita['id'])
    personas = personas_de(db, cita['id'], ahora)
    problema = reservas.validar_franja(db, fecha, hora, ahora, comprobar_choque=False)
    if problema:
        return problema
    if not personas:
        return None if _franja_sin_persona(db, cita, reservas.normalizar_fecha(fecha), reservas.normalizar_hora(hora), ahora) else 'ocupado'
    bloquear_personas(db, personas)
    for pid in personas:
        ev = evaluar_cita(db, pid, cita, fecha, hora, ahora=ahora)
        if not ev['ok'] and not ev['manual']:
            return 'ocupado' if ev['motivo'] in ('ocupado', 'retenida', 'sin_asignar', 'traslado_antes',
                                                 'traslado_despues') else 'fuera_de_horario'
    return None


def _libera_hora(db, cita, ahora):
    """La MISMA regla que la consulta y el alta: una espera de elección del piloto sin retención vigente no ocupa a nadie."""
    return _espera_eleccion(db, cita) and not personas_de(db, cita['id'], ahora)


def _franja_sin_persona(db, cita, fecha, hora, ahora):
    """UX-05.1 · ¿cabe aquí una cita que aún no tiene persona? Si espera que el cliente elija, hace falta que alguien pueda
    atenderla (como en una reserva nueva; con trayecto sin dato queda a revisión). Una cita heredada o firme sin asignar sigue
    ocupando a todos, así que no puede cruzarse con ningún compromiso; solo se descartan las esperas ya liberadas."""
    if _piloto(db):
        import profesionales as PR
        bloquear_personas(db, [p['id'] for p in PR.listar(db) if p['estado'] == 'habilitado'])
        if _espera_eleccion(db, cita):
            return bool(_posibles(db, cita, fecha, hora, ahora))
    for r in reservas._citas_activas_del_dia(db, fecha):
        h = reservas.normalizar_hora(r['hora'])
        if r['id'] != cita['id'] and h and h != reservas.SIN_HORA and reservas.se_solapan(h, hora) and not _libera_hora(
                db, dict(db.execute('SELECT * FROM citas WHERE id=?', (r['id'],)).fetchone()), ahora):
            return False
    return True


def _posibles(db, cita, fecha, hora, ahora):
    """Personas a las que se podría pedir esta cita en otra franja, incluidas las que exigen revisar el trayecto."""
    import sugerencias
    c = dict(cita, fecha=fecha, hora=hora)
    filas = [f for f in candidatos(db, c, ahora=ahora, alternativas_=False) if f['apto'] and (f['ok'] or f['manual']) and
             not f.get('pausado')]
    return sugerencias.filtrar(db, c, filas, True) if sugerencias.activo(db) else filas


def trayecto_por_revisar(db, cita, fecha, hora, ahora):
    """True si nadie implicado tiene el trayecto comprobado para esa franja: el panel lo avisa y no se promete la llegada."""
    if not multiple(db):
        return False
    personas = personas_de(db, cita['id'], ahora)
    if personas:
        return any(evaluar_cita(db, p, cita, fecha, hora, ahora=ahora)['manual'] for p in personas)
    ps = _posibles(db, cita, fecha, hora, ahora) if _espera_eleccion(db, cita) else []
    return bool(ps) and not any(p['ok'] for p in ps)


def personas_de(db, cita_id, ahora=None):
    """Responsable firme y retenciones vigentes de la cita (recursos cuya agenda hay que proteger)."""
    ids = []
    r = db.execute('SELECT profesional_id FROM cita_responsables WHERE cita_id=?', (cita_id,)).fetchone()
    if r:
        ids.append(r[0])
    if _tabla(db, 'agenda_retenciones'):
        ids += [f['profesional_id'] for f in db.execute(
            "SELECT * FROM agenda_retenciones WHERE cita_id=? AND estado='activa'", (cita_id,)).fetchall()
            if f['profesional_id'] not in ids and retencion_vigente(db, f, ahora)]
    return ids


def conflictos(db, cita, fecha, hora, ahora=None):
    """Citas activas que se cruzan con la franja (solo id, hora y, con agenda múltiple, el responsable)."""
    res = []
    personas = personas_de(db, cita['id'], ahora) if multiple(db) else None
    for r in reservas._citas_activas_del_dia(db, fecha):
        h = reservas.normalizar_hora(r['hora'])
        if r['id'] == cita['id'] or not h or h == reservas.SIN_HORA or not reservas.se_solapan(h, hora):
            continue
        if personas is not None:
            otros = personas_de(db, r['id'], ahora)
            if personas and not set(otros) & set(personas):
                continue
            if not personas and _libera_hora(db, dict(db.execute('SELECT * FROM citas WHERE id=?', (r['id'],)).fetchone()), ahora):
                continue
        res.append({'id': r['id'], 'hora': h})
    return res


def alternativas_cita(db, cita, fecha, ahora, limite=6):
    """Horas válidas del día para esta cita (excluida ella misma)."""
    horario = reservas.horario_del_dia(db, fecha)
    if not horario or not horario['activo']:
        return []
    res = []
    for h in reservas.generar_horas(horario['hora_inicio'], horario['hora_fin']):
        if validar_franja_cita(db, cita, fecha, h, ahora) is None:
            res.append(h)
        if len(res) >= limite:
            break
    return res


# ── Agenda múltiple (O4): bloqueos, retenciones, recomendación y cambio de modo ──

class ModoBloqueado(Exception):
    def __init__(self, codigo, simultaneas=()):
        self.codigo, self.simultaneas = codigo, list(simultaneas)
        super().__init__(codigo)


def bloquear_personas(db, pids):
    """PostgreSQL: un bloqueo consultivo por profesional, SIEMPRE en orden ascendente (sin interbloqueos).
    Orden global de bloqueos: días → asignaciones → personas. SQLite ya serializa con BEGIN IMMEDIATE."""
    if reservas.es_postgres(db):
        for pid in sorted({int(p) for p in pids}):
            db.execute('SELECT pg_advisory_xact_lock(hashtext(?))', (f'agenda:{pid}',))


def _cita_hipotetica(fecha, hora, servicio, zona_id):
    z = int(zona_id) if str(zona_id or '').isdigit() else None
    return {'id': None, 'fecha': fecha, 'hora': hora, 'servicio': servicio, 'zona_id': z, 'duracion_min': None,
            'estado': 'pendiente_pago'}


def recomendar(db, fecha, hora, servicio, zona_id=None, preferido=None, ahora=None, publico=True):
    """«Primera opción disponible»: candidatos viables ordenados de forma explicable. Lectura pura.
    UX-03: con el piloto, además ficha pública, cobertura explícita y sin pausa (la MISMA regla en todos los caminos)."""
    cita = _cita_hipotetica(fecha, hora, servicio, zona_id)
    if _piloto(db):
        import sugerencias
        if sugerencias.activo(db):
            return sugerencias.opciones(db, cita, ahora, preferido, publico)
    filas = candidatos(db, cita)
    if preferido:
        filas = ordenar(db, cita, filas, preferido=int(preferido))
    return [f for f in filas if f['viable']]


def validar_reserva(db, fecha, hora, servicio, zona_id, ahora, preferido=None, publico=True):
    """Dentro de la transacción (tras el bloqueo del día). Devuelve (problema, elegido | None)."""
    problema = reservas.validar_franja(db, fecha, hora, ahora, comprobar_choque=False)
    if problema:
        return problema, None
    import profesionales as PR
    bloquear_personas(db, [p['id'] for p in PR.listar(db) if p['estado'] == 'habilitado'])
    fecha_c, hora_c = reservas.normalizar_fecha(fecha), reservas.normalizar_hora(hora)
    viables = recomendar(db, fecha_c, hora_c, servicio, zona_id, preferido, ahora, publico)
    if publico and not preferido:                          # niveles: sin elegir a nadie se paga (y se asigna) el nivel base
        import niveles
        viables = niveles.solo_base(db, viables)
    if preferido and not any(v['profesional_id'] == int(preferido) for v in viables):
        return ('profesional_no_disponible' if viables and _piloto(db) else 'ocupado'), None
    if not viables:
        return 'ocupado', None
    return None, viables[0]


def retener(db, cita_id, elegido, ahora, usuario, tipo='provisional', expira=None):
    """Reserva provisional de capacidad (dentro de la transacción de la reserva). Ocupa el carril de esa persona.
    tipo='candidato' (0019): protege la hora del candidato de relevo SIN tocar el carril del responsable vigente."""
    import config
    from datetime import timedelta
    expira = (expira or ahora + timedelta(hours=getattr(config, 'RETENCION_HORAS', 24))).isoformat(timespec='seconds')
    cols, vals = '', ()
    if con_candidatos(db):
        cols, vals = ', tipo', (tipo,)
    db.execute("INSERT INTO agenda_retenciones (cita_id, profesional_id, estado, motivo_orden, expira_en, creada_por, "
               f"creada_en{cols}) VALUES (?, ?, 'activa', ?, ?, ?, ?{', ?' * len(vals)})",
               (cita_id, elegido['profesional_id'], ' · '.join(elegido.get('razon_orden', []))[:200], expira, usuario,
                ahora.isoformat(timespec='seconds'), *vals))
    if tipo != 'candidato':
        db.execute('UPDATE citas SET carril=? WHERE id=?', (elegido['profesional_id'], cita_id))


def al_asignar(db, cita_id, pid, ahora):
    """Al fijar responsable: la retención de esa persona se convierte; la de otra se libera. En modo múltiple el
    carril pasa a ser el del responsable (el índice impide dos inicios simultáneos de la misma persona)."""
    if not _tabla(db, 'agenda_retenciones'):
        return
    t = ahora.isoformat(timespec='seconds')
    db.execute("UPDATE agenda_retenciones SET estado = CASE WHEN profesional_id=? THEN 'convertida' ELSE 'liberada' END, "
               "resuelta_en=? WHERE cita_id=? AND estado='activa'", (pid, t, cita_id))
    if modo_base(db) == 'multiple':
        db.execute('UPDATE citas SET carril=? WHERE id=?', (pid, cita_id))


class SinCapacidad(Exception):
    def __init__(self, motivo):
        super().__init__(motivo)
        self.motivo = motivo


def con_candidatos(db):
    """Revisión 0018 · B: con 0019 una cita puede tener, además de su responsable, un CANDIDATO de relevo retenido."""
    return _tabla(db, 'agenda_retenciones') and dbmod.tiene_columna(db, 'agenda_retenciones', 'tipo')


def _solo_provisional(db):
    return " AND tipo='provisional'" if con_candidatos(db) else ''


def proteger(db, cita_id, pid, ahora, usuario, motivo='Aceptado para esta cita'):
    """Auditoría · hallazgo 3. Con agenda múltiple: revalida y protege la capacidad de `pid` en la MISMA transacción
    de quien llama (respuesta del profesional o aceptación del cliente). Si `pid` ya no tiene hueco → SinCapacidad
    (nada se escribe).
    · Cita SIN responsable: retención provisional de `pid` (ocupa su carril); libera la provisional de otra persona.
    · Cita CON responsable distinto (relevo · revisión 0018 · B, con 0019): retención de CANDIDATO. El responsable
      conserva su carril y su hora hasta que se confirme el relevo; el candidato queda protegido frente a otras
      reservas. Al confirmar, al_asignar convierte la del candidato y libera al anterior en la misma transacción."""
    if not multiple(db) or not _tabla(db, 'agenda_retenciones'):
        return False
    resp = db.execute('SELECT profesional_id FROM cita_responsables WHERE cita_id=?', (cita_id,)).fetchone()
    if resp:
        if resp[0] == pid or not con_candidatos(db):
            return False
        return _proteger_candidato(db, cita_id, pid, ahora, usuario, motivo)
    bloquear_personas(db, [pid])
    if _piloto(db):
        import sugerencias
        sugerencias.limpiar(db, ahora, salvo=cita_id)          # libera carriles caducados de otras solicitudes
    f = db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone()
    cita = dict(f)
    actual = db.execute("SELECT profesional_id, motivo_orden FROM agenda_retenciones WHERE cita_id=? AND estado='activa'"
                        + _solo_provisional(db), (cita_id,)).fetchone()
    r = evaluar_cita(db, pid, cita, nueva=True, ahora=ahora)
    if not r['ok'] and not r['manual']:
        raise SinCapacidad(r['motivo'] or 'ocupado')
    if actual and actual[0] == pid and actual[1] != PROTEGIDA:
        return False                                               # una protección breve sí se convierte en la suya
    t = ahora.isoformat(timespec='seconds')
    db.execute("UPDATE agenda_retenciones SET estado='liberada', resuelta_en=? WHERE cita_id=? AND estado='activa'"
               + _solo_provisional(db), (t, cita_id))
    try:
        retener(db, cita_id, {'profesional_id': pid, 'razon_orden': [motivo]}, ahora, usuario)
    except Exception as exc:
        if reservas.es_conflicto_de_franja(exc) or 'carril' in str(exc):
            raise SinCapacidad('ocupado') from exc
        raise
    return True


def _proteger_candidato(db, cita_id, pid, ahora, usuario, motivo):
    bloquear_personas(db, [pid])
    cita = dict(db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone())
    actual = db.execute("SELECT profesional_id FROM agenda_retenciones WHERE cita_id=? AND estado='activa' "
                        "AND tipo='candidato'", (cita_id,)).fetchone()
    r = evaluar_cita(db, pid, cita, nueva=True, ahora=ahora)
    if not r['ok'] and not r['manual']:
        raise SinCapacidad(r['motivo'] or 'ocupado')
    if actual and actual[0] == pid:
        return False
    liberar_candidato(db, cita_id, ahora)                      # otro candidato anterior de la misma cita
    retener(db, cita_id, {'profesional_id': pid, 'razon_orden': [f'Relevo · {motivo}']}, ahora, usuario,
            tipo='candidato')
    return True


def liberar_candidato(db, cita_id, ahora, pid=None):
    """Libera SOLO la retención de candidato (relevo retirado, rechazado o resuelto en contra). El responsable, su
    carril y el anticipo no cambian. Devuelve cuántas liberó."""
    if not con_candidatos(db):
        return 0
    sql = ("UPDATE agenda_retenciones SET estado='liberada', resuelta_en=? WHERE cita_id=? AND estado='activa' "
           "AND tipo='candidato'")
    args = [ahora.isoformat(timespec='seconds'), cita_id]
    if pid is not None:
        sql += ' AND profesional_id=?'
        args.append(pid)
    return db.execute(sql, args).rowcount


def candidato(db, cita_id):
    """Candidato de relevo con la hora protegida (o None)."""
    if not con_candidatos(db):
        return None
    f = db.execute("SELECT r.*, p.nombre FROM agenda_retenciones r JOIN profesionales p ON p.id=r.profesional_id "
                   "WHERE r.cita_id=? AND r.estado='activa' AND r.tipo='candidato'", (cita_id,)).fetchone()
    return dict(f) if f else None


def candidatos_vencidos(db, ahora):
    """Retenciones de candidato cuya vigencia terminó: NO se liberan solas; Jesús las revisa (operación)."""
    if not con_candidatos(db):
        return []
    t = ahora.isoformat(timespec='seconds')
    return [dict(f) for f in db.execute(
        "SELECT r.id, r.cita_id, r.profesional_id, r.expira_en, p.nombre, c.fecha, c.hora FROM agenda_retenciones r "
        "JOIN profesionales p ON p.id=r.profesional_id JOIN citas c ON c.id=r.cita_id "
        "WHERE r.estado='activa' AND r.tipo='candidato' AND r.expira_en < ? ORDER BY r.expira_en", (t,)).fetchall()]


def retencion(db, cita_id):
    if not _tabla(db, 'agenda_retenciones'):
        return None
    f = db.execute("SELECT r.*, p.nombre FROM agenda_retenciones r JOIN profesionales p ON p.id=r.profesional_id "
                   "WHERE r.cita_id=? ORDER BY r.id DESC LIMIT 1", (cita_id,)).fetchone()
    return dict(f) if f else None


def reservar_cita(db, fecha, hora, servicio, zona_id, ahora, validar_global, escribir, *, preferido=None,
                  usuario='web'):
    """Reserva con la regla de agenda vigente. Global: idéntica a la de siempre. Múltiple: valida por persona,
    elige la primera opción disponible (o la persona preferida si sigue libre) y crea la retención en la MISMA
    transacción. Devuelve lo que devuelva `escribir`."""
    if not multiple(db):
        return reservas.reservar(db, fecha, validar_global, escribir)
    elegido = {}

    def validar(db):
        if _piloto(db):
            import saldos
            saldos.bloquear(db)                           # UX-03: día → asignaciones → personas (habrá una solicitud)
            import sugerencias
            sugerencias.limpiar(db, ahora)                # UX-04.1: la misma regla que vio quien consultaba
        problema, e = validar_reserva(db, fecha, hora, servicio, zona_id, ahora, preferido, usuario == 'web')
        elegido['p'] = e
        return problema

    def escribir_y_retener(db):
        r = escribir(db)
        cita_id = r[0] if isinstance(r, tuple) else r
        if elegido.get('p'):
            retener(db, cita_id, elegido['p'], ahora, usuario)
            if _piloto(db) and usuario == 'web':
                import sugerencias
                sugerencias.tras_reservar(db, cita_id, elegido['p'], preferido, ahora, f'cliente:web#{cita_id}')
        return r
    return reservas.reservar(db, fecha, validar, escribir_y_retener)


def horas_formulario(db, fecha, ahora, servicio=None, zona_id=None):
    """/agendar/horas-tomadas. Global: la de siempre. Múltiple: una hora está tomada solo si no queda nadie viable."""
    base = reservas.horas_para_formulario(db, fecha, ahora)
    if not multiple(db) or base.get('cerrado') or base.get('vencido'):
        return base
    import profesionales as PR
    fecha_c = reservas.normalizar_fecha(fecha)
    servicio = servicio or PR.CATALOGO[0]
    horario = reservas.horario_del_dia(db, fecha_c)
    todas = reservas.generar_horas(horario['hora_inicio'], horario['hora_fin'])
    base['tomadas'] = [h for h in todas if not recomendar(db, fecha_c, h, servicio, zona_id, ahora=ahora)]
    return base


def simultaneas(db):
    """Pares de citas activas que se solapan en el tiempo (impiden volver a la agenda global)."""
    por_dia = {}
    for f in db.execute("SELECT id, fecha, hora, servicio, duracion_min FROM citas WHERE estado <> 'rechazada' "
                        "AND hora <> '00:00'").fetchall():
        c = dict(f)
        if reservas.normalizar(db.execute('SELECT estado FROM citas WHERE id=?', (c['id'],)).fetchone()[0]) in \
                ('completada', 'no_asistio'):
            continue
        ini = _min(c['hora'])
        if ini is None:
            continue
        dur, _, _ = tiempos_cita(db, c)
        por_dia.setdefault(reservas.normalizar_fecha(c['fecha']) or c['fecha'], []).append((ini, ini + dur, c['id']))
    pares = []
    for dia, lista in por_dia.items():
        lista.sort()
        for i, (a1, b1, id1) in enumerate(lista):
            for a2, b2, id2 in lista[i + 1:]:
                if a2 >= b1:
                    break
                pares.append((dia, id1, id2))
    return pares


def cambiar_modo(db, nuevo, usuario, ahora):
    """Transición protegida entre 'global' y 'multiple' (O4). Devuelve True si cambió.
    · → 'multiple': exige AGENDA_MULTIPLE y 0011; calcula el carril de cada cita activa (responsable o retención;
      0 si no tiene persona) y retira el índice global (el de carril sigue protegiendo).
    · → 'global': se NIEGA si hay citas simultáneas activas (ModoBloqueado con la lista); si no, pone todos los
      carriles a 0 y recrea el índice global. Mientras dura, nadie más reserva (bloqueo de tabla / BEGIN IMMEDIATE)."""
    import config
    from migraciones import m0001_franja_activa_unica as m0001
    actual = modo_base(db)
    if actual is None:
        raise ModoBloqueado('sin_migracion')
    if nuevo not in ('global', 'multiple'):
        raise ModoBloqueado('modo')
    if nuevo == actual:
        return False
    if nuevo == 'multiple' and not (getattr(config, 'AGENDA_MULTIPLE', False) and logistica(db)):
        raise ModoBloqueado('config')
    dbmod.iniciar_transaccion(db)
    try:
        if reservas.es_postgres(db):
            db.execute('LOCK TABLE citas IN SHARE ROW EXCLUSIVE MODE')
        if nuevo == 'multiple':
            db.execute("UPDATE citas SET carril = COALESCE((SELECT profesional_id FROM cita_responsables r "
                       "WHERE r.cita_id = citas.id), (SELECT profesional_id FROM agenda_retenciones h WHERE "
                       "h.cita_id = citas.id AND h.estado = 'activa'), 0)")
            db.execute(f'DROP INDEX IF EXISTS {m0001.INDICE}')
        else:
            pares = simultaneas(db)
            if pares:
                raise ModoBloqueado('simultaneas', pares)
            db.execute('UPDATE citas SET carril = 0')
            db.execute(f'CREATE UNIQUE INDEX IF NOT EXISTS {m0001.INDICE} ON citas ({", ".join(m0001.COLUMNAS)}) '
                       f'WHERE {m0001.CONDICION}')
        db.execute('UPDATE agenda_modo SET modo=?, cambiado_por=?, cambiado_en=? WHERE id=1',
                   (nuevo, usuario, ahora.isoformat(timespec='seconds')))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return True
