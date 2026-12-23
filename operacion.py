"""
Operación y calidad (auditoría de la entrega integral · prioridad 2). Requiere la migración 0018.

  · Hoja de evaluación de calidad del profesional (con evidencia, vigencia y revisor). «Pausa» lo pausa.
  · Alternativas de relevo factibles ante un retraso (la misma regla de agenda que usa el panel).
  · Cancelaciones e inasistencias POR PARTE, con quién avisó y el destino del anticipo, que siempre empieza
    «en revisión» para una persona. Nunca mueve dinero: un reembolso se registra a mano en pagos.
  · Demanda perdida (intentos sin hueco) sin datos del cliente.
  · Tablero operativo: cada indicador con numerador, denominador y los datos que faltan.
  · Exportación del resumen de una liquidación simulada (CSV) por profesional y periodo.
"""

import csv
import io
from datetime import date

import db as dbmod
import reservas

PARTES = {'cliente': 'Cliente', 'profesional': 'Profesional', 'plataforma': 'NomadCuts'}
TIPOS = {'cancelacion': 'Cancelación', 'no_asistio': 'No se presentó'}
DESTINOS = {'en_revision': 'En revisión', 'sin_anticipo': 'Sin anticipo', 'reembolso': 'Reembolso al cliente',
            'credito': 'Crédito para otra cita', 'retenido': 'Retenido según la política'}
RESULTADOS = {'apto': 'Apto', 'mejorar': 'Apto con mejoras', 'pausa': 'Pausar (no recibe propuestas nuevas)'}
CRITERIOS = ('herramientas', 'higiene', 'presentacion', 'puntualidad')

MENSAJES = {
    'sin_migracion': 'Esta función necesita la migración 0018.',
    'evidencia': 'Describe la evidencia revisada (foto, visita, prueba de servicio…).',
    'vigencia': 'La vigencia debe ser una fecha futura.',
    'resultado': 'Elige un resultado de la evaluación.',
    'motivo': 'Escribe el motivo.',
    'parte': 'Indica qué parte canceló o no se presentó.',
    'aviso_por': 'Indica quién avisó.',
    'estado': 'Esta cita ya no admite ese cambio.',
    'ya_registrada': 'Esta cita ya tiene una incidencia registrada.',
    'destino': 'Elige un destino válido para el anticipo.',
    'ya_revisada': 'Este anticipo ya fue revisado.',
    'concepto': 'Elige un concepto de coste.',
    'monto': 'Importe no válido.',
}


class OperacionInvalida(Exception):
    def __init__(self, codigo):
        super().__init__(MENSAJES.get(codigo, codigo))
        self.codigo = codigo


def disponible(db):
    return dbmod.tiene_tabla(db, 'cita_cancelaciones')


def _exigir(db):
    if not disponible(db):
        raise OperacionInvalida('sin_migracion')


def _txt(ahora):
    return ahora.isoformat(timespec='seconds')


def _norm(t, n=300):
    return ' '.join((t or '').split())[:n]


def _tx(db, op):
    dbmod.iniciar_transaccion(db)
    try:
        r = op()
        db.commit()
        return r
    except Exception:
        db.rollback()
        raise


# ── Revisión 0018 · A: excepciones al beneficio (0019) ───────

def excepciones_disponibles(db):
    return dbmod.tiene_tabla(db, 'beneficio_excepciones')


def registrar_excepcion_beneficio(db, cita_id, cupon, motivo_regla, motivo, usuario, ahora):
    """Dentro de la transacción de la reserva del panel: queda quién, cuándo, por qué y qué regla no se cumplía."""
    db.execute('INSERT INTO beneficio_excepciones (cita_id, cupon, motivo_regla, motivo, usuario, creada_en) '
               'VALUES (?, ?, ?, ?, ?, ?)', (cita_id, cupon, motivo_regla, _norm(motivo), usuario, _txt(ahora)))


def excepciones_beneficio(db):
    if not excepciones_disponibles(db):
        return []
    return [dict(f) for f in db.execute('SELECT * FROM beneficio_excepciones ORDER BY id DESC').fetchall()]


# ── Calidad ──────────────────────────────────────────────────

def evaluar_calidad(db, pid, datos, revisor, ahora):
    """Registra una hoja de evaluación. `datos`: herramientas/higiene/presentacion/puntualidad (truthy), servicios
    (lista de nombres del catálogo), evidencia, resultado, vigente_hasta (AAAA-MM-DD), notas, version (del perfil,
    para pausar). Resultado «pausa» → el profesional queda pausado en la MISMA operación (no cancela citas)."""
    _exigir(db)
    import profesionales as PR
    evidencia = _norm(datos.get('evidencia'))
    if not evidencia:
        raise OperacionInvalida('evidencia')
    if datos.get('resultado') not in RESULTADOS:
        raise OperacionInvalida('resultado')
    vig = reservas.normalizar_fecha(datos.get('vigente_hasta') or '')
    if not vig or vig <= ahora.date().isoformat():
        raise OperacionInvalida('vigencia')
    servicios = [s for s in (datos.get('servicios') or []) if s in PR.CATALOGO]
    if datos['resultado'] == 'pausa':
        p = PR.obtener(db, pid)
        if p and p['estado'] != 'pausado':
            PR.cambiar_estado_prof(db, pid, 'pausado', datos.get('version', p.get('version', 0)), revisor, ahora,
                                   f'Evaluación de calidad: {evidencia[:120]}')
    return _tx(db, lambda: db.execute(
        'INSERT INTO profesional_evaluaciones (profesional_id, herramientas, higiene, presentacion, puntualidad, '
        'servicios, evidencia, resultado, vigente_hasta, notas, revisor, creada_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '
        '?, ?, ?)', (pid, *(1 if datos.get(k) else 0 for k in CRITERIOS), ', '.join(servicios), evidencia,
                     datos['resultado'], vig, _norm(datos.get('notas'), 500), revisor, _txt(ahora))).lastrowid)


def calidad(db, pid, hoy):
    """Última evaluación con su vigencia: {'evaluacion', 'vigente', 'servicios'} o None si no hay ninguna."""
    if not disponible(db):
        return None
    f = db.execute('SELECT * FROM profesional_evaluaciones WHERE profesional_id=? ORDER BY id DESC LIMIT 1',
                   (pid,)).fetchone()
    if not f:
        return None
    e = dict(f)
    return {'evaluacion': e, 'vigente': e['vigente_hasta'] >= hoy.isoformat() and e['resultado'] != 'pausa',
            'servicios': [s for s in e['servicios'].split(', ') if s]}


def alternativas_relevo(db, cita_id):
    """Ante un retraso: otras personas que PUEDEN atender la misma cita (misma regla de agenda, traslados y
    cobertura que la propuesta normal). Sin datos del cliente."""
    import agenda
    import profesionales as PR
    f = db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone()
    if f is None:
        return []
    cita = dict(f)
    resp = PR.responsable(db, cita_id)
    actual = resp['profesional_id'] if resp else None
    return [c for c in agenda.candidatos(db, cita) if c.get('viable') and c['profesional_id'] != actual]  # 0018 · E: aptitud


# ── Cancelaciones e inasistencias por parte ─────────────────

def _anticipo_recibido(db, cita_id):
    if not dbmod.tiene_tabla(db, 'pagos'):
        return False
    return db.execute("SELECT 1 FROM pagos WHERE cita_id=? AND tipo='deposito' AND estado='recibido'",
                      (cita_id,)).fetchone() is not None


def registrar_incidencia(db, cita_id, tipo, parte, motivo, aviso_por, usuario, ahora):
    """Cancela (o marca «no se presentó») registrando QUIÉN, por qué y quién avisó, en una transacción. El destino del
    anticipo queda «en revisión» (o «sin anticipo» si no hubo); jamás se decide ni se mueve dinero automáticamente."""
    _exigir(db)
    if tipo not in TIPOS:
        raise OperacionInvalida('estado')
    if parte not in PARTES:
        raise OperacionInvalida('parte')
    motivo, aviso_por = _norm(motivo), _norm(aviso_por, 80)
    if not motivo:
        raise OperacionInvalida('motivo')
    if not aviso_por:
        raise OperacionInvalida('aviso_por')

    def op():
        c = db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone()
        if c is None:
            raise OperacionInvalida('estado')
        if db.execute('SELECT 1 FROM cita_cancelaciones WHERE cita_id=?', (cita_id,)).fetchone():
            raise OperacionInvalida('ya_registrada')
        estado = reservas.normalizar(c['estado'])
        abiertos = ('pendiente_pago', 'por_revisar', 'confirmada', 'pendiente')
        if estado not in abiertos or (tipo == 'no_asistio' and estado != 'confirmada'):
            raise OperacionInvalida('estado')
        nuevo = 'rechazada' if tipo == 'cancelacion' else 'no_asistio'
        db.execute('UPDATE citas SET estado=? WHERE id=? AND estado=?', (nuevo, cita_id, c['estado']))
        if dbmod.tiene_tabla(db, 'agenda_retenciones'):            # la hora queda libre de verdad
            db.execute("UPDATE agenda_retenciones SET estado='liberada', resuelta_en=? WHERE cita_id=? AND "
                       "estado='activa'", (_txt(ahora), cita_id))
        destino = 'en_revision' if _anticipo_recibido(db, cita_id) else 'sin_anticipo'
        iid = db.execute('INSERT INTO cita_cancelaciones (cita_id, tipo, parte, motivo, aviso_por, destino_anticipo, '
                         'registrado_por, registrado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                         (cita_id, tipo, parte, motivo, aviso_por, destino, usuario, _txt(ahora))).lastrowid
        import avisos
        if tipo == 'cancelacion':
            resp = None
            if dbmod.tiene_tabla(db, 'cita_responsables'):
                r = db.execute('SELECT profesional_id FROM cita_responsables WHERE cita_id=?', (cita_id,)).fetchone()
                resp = r[0] if r else None
            avisos.encolar_en_transaccion(db, 'cancelacion', cita_id, ahora, detalle=f'inc {iid}', profesional_id=resp)
        return iid
    return _tx(db, op)


def revisar_anticipo(db, inc_id, destino, resolucion, usuario, ahora):
    """Decisión HUMANA sobre el anticipo de una incidencia. Solo registra la decisión: el reembolso o el crédito se
    ejecutan aparte (pagos), por una persona y con su comprobante."""
    _exigir(db)
    if destino not in DESTINOS or destino in ('en_revision',):
        raise OperacionInvalida('destino')
    resolucion = _norm(resolucion, 500)
    if not resolucion:
        raise OperacionInvalida('motivo')

    def op():
        cur = db.execute("UPDATE cita_cancelaciones SET destino_anticipo=?, resolucion=?, revisado_por=?, revisado_en=? "
                         "WHERE id=? AND destino_anticipo='en_revision'",
                         (destino, resolucion, usuario, _txt(ahora), inc_id))
        if cur.rowcount != 1:
            raise OperacionInvalida('ya_revisada')
        return True
    return _tx(db, op)


def incidencias(db, solo_revision=False):
    if not disponible(db):
        return []
    sql = 'SELECT * FROM cita_cancelaciones' + (" WHERE destino_anticipo='en_revision'" if solo_revision else '')
    return [dict(f) for f in db.execute(sql + ' ORDER BY id DESC').fetchall()]


def incidencia_de(db, cita_id):
    if not disponible(db):
        return None
    f = db.execute('SELECT * FROM cita_cancelaciones WHERE cita_id=?', (cita_id,)).fetchone()
    return dict(f) if f else None


# ── Demanda perdida ──────────────────────────────────────────

MOTIVOS_PERDIDA = {'traslado': 'Traslado insuficiente', 'zona_no_cubierta': 'Zona sin cobertura',
                   'ocupado': 'Agenda ocupada', 'fuera_de_horario': 'Fuera del horario', 'sin_apto': 'Sin persona apta',
                   'pausa_saldo': 'Única opción en pausa por saldo'}


def clasificar_perdida(db, fecha, hora, zona_id, servicio, motivo):
    """Revisión 0018 · tablero: separa la pérdida por TRASLADO (había hueco, pero no daba el tiempo de llegar) de la
    agenda OCUPADA y de la zona sin cobertura, con la misma regla de candidatos que la reserva. Lectura pura."""
    import agenda
    if motivo != 'ocupado' or not agenda.multiple(db):
        return motivo
    filas = agenda.candidatos(db, agenda._cita_hipotetica(reservas.normalizar_fecha(fecha), reservas.normalizar_hora(hora),
                                                         servicio, zona_id))
    aptos = [f for f in filas if f['apto']]
    if any(f.get('pausado') and f.get('ok') for f in aptos) and not any(f['viable'] and f['rol'] != 'titular' for f in aptos):
        return 'pausa_saldo'                              # UX-03: se mide cuánto se pierde por las pausas
    if not aptos:
        return 'sin_apto'
    motivos = {f.get('motivo') for f in aptos}
    if motivos & {'traslado_antes', 'traslado_despues'} and not motivos & {'ocupado', 'retenida', 'sin_asignar'}:
        return 'traslado'
    if motivos == {'zona_no_cubierta'}:
        return 'zona_no_cubierta'
    return 'ocupado'


def registrar_demanda_perdida(db, fecha, hora, zona_id, servicio, motivo, ahora, canal='web'):
    """Fuera de la transacción de la reserva (que ya hizo rollback). Sin datos del cliente."""
    if not disponible(db):
        return
    import profesionales as PR
    motivo = clasificar_perdida(db, fecha, hora, zona_id, servicio, motivo)
    z = int(zona_id) if str(zona_id or '').isdigit() else None
    dbmod.iniciar_transaccion(db)
    db.execute('INSERT INTO demanda_perdida (dia, hora, zona_id, servicio, motivo, canal, creado_en) '
               'VALUES (?, ?, ?, ?, ?, ?, ?)',
               (reservas.normalizar_fecha(fecha) or str(fecha)[:10], reservas.normalizar_hora(hora) or str(hora)[:5], z,
                PR.servicio_corto(servicio or ''), str(motivo)[:40], canal, _txt(ahora)))
    db.commit()


# ── Tablero operativo ────────────────────────────────────────

def _ind(numerador, denominador, falta=''):
    valor = round(100 * numerador / denominador, 1) if denominador else None
    return {'valor': valor, 'numerador': numerador, 'denominador': denominador,
            'falta': falta or ('' if denominador else 'Sin casos en el periodo')}


def tablero_operativo(db, ahora, desde, hasta):
    """Indicadores operativos con numerador, denominador y qué dato falta. Periodo [desde, hasta] por fecha de cita."""
    import agenda
    import metricas
    import profesionales as PR
    d, h = desde.isoformat(), hasta.isoformat()
    citas = [dict(f) for f in db.execute('SELECT * FROM citas').fetchall()]
    del_periodo = [c for c in citas if d <= (reservas.normalizar_fecha(c['fecha']) or '') <= h]
    t = {'desde': d, 'hasta': h}

    # Capacidad y demanda perdida por zona, hora y motivo (traslado/ocupado)
    perdida = []
    if disponible(db):
        perdida = [dict(f) for f in db.execute('SELECT * FROM demanda_perdida WHERE dia BETWEEN ? AND ?', (d, h)).fetchall()]
    zonas = {z['id']: z['nombre'] for z in agenda.zonas(db, activas=False)} if agenda.logistica(db) else {}
    por = {}
    for x in perdida:
        k = (zonas.get(x['zona_id'], 'Sin zona'), x['hora'][:2] + ':00', x['motivo'])
        por[k] = por.get(k, 0) + 1
    t['demanda_perdida'] = {'total': len(perdida), 'reservas': len(del_periodo),
                            'detalle': [{'zona': k[0], 'hora': k[1], 'motivo': k[2],
                                         'motivo_txt': MOTIVOS_PERDIDA.get(k[2], k[2]), 'n': n}
                                        for k, n in sorted(por.items(), key=lambda kv: -kv[1])],
                            'por_motivo': {m: sum(1 for x in perdida if x['motivo'] == m) for m in MOTIVOS_PERDIDA},
                            'falta': '' if disponible(db) else 'Requiere la migración 0018 (se cuenta desde entonces)'}
    t['capacidad'] = capacidad_libre(db, ahora, desde, hasta)

    # Aceptación de propuestas
    acept = resp = 0
    if dbmod.tiene_tabla(db, 'propuestas'):
        for f in db.execute("SELECT estado FROM propuestas WHERE substr(creada_en, 1, 10) BETWEEN ? AND ?",
                            (d, h)).fetchall():
            if f[0] in ('aceptada', 'rechazada'):
                resp += 1
                acept += f[0] == 'aceptada'
    t['aceptacion'] = _ind(acept, resp)

    # Puntualidad: llegada registrada ≤ 10 min después de la hora (solo citas con «Llegué»)
    punt = con_llegada = 0
    if dbmod.tiene_tabla(db, 'cita_hitos'):
        for f in db.execute("SELECT h.en AS registrado_en, c.fecha, c.hora FROM cita_hitos h JOIN citas c ON c.id=h.cita_id "
                            "WHERE h.hito='llegue'").fetchall():
            fecha = reservas.normalizar_fecha(f['fecha']) or ''
            if not d <= fecha <= h:
                continue
            con_llegada += 1
            try:
                hh, mm = map(int, f['hora'].split(':'))
                llegada = f['registrado_en'][11:16]
                lh, lm = map(int, llegada.split(':'))
                punt += (lh * 60 + lm) - (hh * 60 + mm) <= 10
            except (ValueError, AttributeError):
                pass
    sin_llegada = sum(1 for c in del_periodo if reservas.normalizar(c['estado']) == 'completada') - con_llegada
    t['puntualidad'] = _ind(punt, con_llegada, f'{max(sin_llegada, 0)} servicio(s) completado(s) sin «Llegué» registrado'
                            if sin_llegada > 0 else '')

    # Cancelaciones e inasistencias por parte
    inc = [i for i in incidencias(db) if any(c['id'] == i['cita_id'] for c in del_periodo)]
    canceladas = sum(1 for c in del_periodo if reservas.normalizar(c['estado']) in ('rechazada', 'no_asistio'))
    t['incidencias'] = {'por_parte': {p: sum(1 for i in inc if i['parte'] == p) for p in PARTES},
                        'por_tipo': {k: sum(1 for i in inc if i['tipo'] == k) for k in TIPOS},
                        'sin_parte': max(canceladas - len(inc), 0), 'reservas': len(del_periodo),
                        'anticipos_en_revision': sum(1 for i in inc if i['destino_anticipo'] == 'en_revision')}

    # Servicios propios (titular) frente a delegados
    tit = PR.titular(db) if dbmod.tiene_tabla(db, 'profesionales') else None
    hechas = [c for c in del_periodo if reservas.normalizar(c['estado']) == 'completada']
    propios = delegados = sin_resp = 0
    for c in hechas:
        r = PR.responsable(db, c['id']) if dbmod.tiene_tabla(db, 'cita_responsables') else None
        if r is None:
            sin_resp += 1
        elif tit and r['profesional_id'] == tit['id']:
            propios += 1
        else:
            delegados += 1
    t['servicios'] = {'propios': propios, 'delegados': delegados, 'sin_responsable': sin_resp, 'total': len(hechas)}

    # Comisión bruta, costes y margen (solo con liquidaciones simuladas)
    import liquidaciones as LQ
    com = n_com = 0
    bloq, delegadas = 0, []
    if LQ.disponible(db):
        for c in hechas:
            r = PR.responsable(db, c['id'])
            if r is None or (tit and r['profesional_id'] == tit['id']):
                continue
            delegadas.append(c['id'])
            linea, _ = LQ.evaluar_cita(db, c, r['profesional_id'])
            if linea:
                com += linea['comision_centavos']
                n_com += 1
            else:
                bloq += 1
    piloto = resumen_piloto(db, desde, hasta)
    costes = costes_periodo(db, delegadas)              # UX-04.1: la misma población que la comisión
    import config
    parciales = config.UX05_RECURRENCIA and sum(coste_incompleto(db, i, 1) for i in delegadas)
    t['piloto'] = piloto
    t['economia'] = {'comision_bruta': com, 'citas_con_comision': n_com, 'citas_bloqueadas': bloq,
                     'costes': costes['total'] if costes['n'] else None,
                     'margen': com - costes['total'] if costes['n'] and not parciales else None,
                     'citas_con_coste': costes['citas'], 'citas_sin_coste': max(len(delegadas) - costes['citas'], 0),
                     'falta': (f'{parciales} servicio(s) con categorías de coste sin resolver: el margen no se calcula.'
                               if costes['n'] and parciales else '' if costes['n'] and costes['citas'] >= len(delegadas) else
                               'Costes registrados solo en parte: el margen cubre únicamente lo registrado.'
                               if costes['n'] else
                               'Costes operativos no registrados: el margen no se calcula (no se inventa).')}

    # Adquisición (Google) separada del canal de reserva
    clientes = []
    if dbmod.tiene_columna(db, 'clientes', 'canal_adquisicion'):
        clientes = [dict(f) for f in db.execute('SELECT * FROM clientes').fetchall()]
    hoy = ahora.date()
    t['adquisicion'] = metricas.distribucion_por_canal_adquisicion(citas, hoy, clientes=clientes, desde=desde, hasta=hasta)
    t['canal_reserva'] = metricas.distribucion_por_canal_reserva(citas, hoy, desde=desde, hasta=hasta)
    return t


# ── Capacidad libre (medida en las agendas, nunca deducida de la falta de intentos) ──

CAPACIDAD_MAX_DIAS = 14


def capacidad_libre(db, ahora, desde, hasta):
    """Revisión 0018 · tablero: por zona y hora, cuántas personas APTAS tienen hueco real (agenda, descansos,
    traslados y cobertura) para el primer servicio del catálogo. Solo con agenda múltiple; se limita a 14 días
    desde el inicio del periodo. Que no haya intentos fallidos NO prueba capacidad: esto se mide en las agendas."""
    import agenda
    import profesionales as PR
    if not agenda.multiple(db):
        return {'filas': [], 'falta': 'Requiere agenda múltiple con disponibilidad cargada: sin ella no se afirma '
                                     'capacidad (la ausencia de intentos fallidos no la prueba).'}
    from datetime import timedelta
    inicio = max(desde, ahora.date())
    fin = min(hasta, inicio + timedelta(days=CAPACIDAD_MAX_DIAS - 1))
    servicio = PR.CATALOGO[0]
    zonas = agenda.zonas(db) or [{'id': None, 'nombre': 'Sin zona'}]
    acum = {}
    dia = inicio
    while dia <= fin:
        horario = reservas.horario_del_dia(db, dia.isoformat())
        horario = dict(horario) if horario else None
        if horario and horario.get('activo') and horario.get('hora_inicio'):
            for hora in reservas.generar_horas(horario['hora_inicio'], horario['hora_fin']):
                if not hora.endswith(':00'):
                    continue
                for z in zonas:
                    viables = sum(1 for f in agenda.candidatos(db, agenda._cita_hipotetica(dia.isoformat(), hora, servicio,
                                                                                          z['id'])) if f['viable'])
                    k = (z['nombre'], hora)
                    a = acum.setdefault(k, {'zona': z['nombre'], 'hora': hora, 'huecos': 0, 'franjas': 0})
                    a['huecos'] += viables
                    a['franjas'] += 1
        dia += timedelta(days=1)
    filas = sorted(acum.values(), key=lambda f: (f['zona'], f['hora']))
    return {'filas': filas, 'desde': inicio.isoformat(), 'hasta': fin.isoformat(), 'servicio': servicio,
            'falta': '' if filas else 'Sin horario abierto en el periodo.'}


# ── Costes opcionales (0019) ─────────────────────────────────

CONCEPTOS_COSTE = {'traslado': 'Traslado', 'insumos': 'Insumos', 'otro': 'Otro'}


def costes_disponibles(db):
    return dbmod.tiene_tabla(db, 'cita_costes')


def registrar_coste(db, cita_id, concepto, monto, nota, usuario, ahora):
    """Registro OPCIONAL de un coste operativo de una cita (simulado/local). Sin él, el margen no se calcula."""
    import pagos
    if not costes_disponibles(db):
        raise OperacionInvalida('sin_migracion')
    if concepto not in CONCEPTOS_COSTE:
        raise OperacionInvalida('concepto')
    if str(monto or '').strip().lstrip('$').strip() in ('0', '0.0', '0.00'):
        centavos = 0
    else:
        try:
            centavos = pagos.a_centavos(monto)
        except pagos.PagoInvalido:
            raise OperacionInvalida('monto')
    return _tx(db, lambda: db.execute(
        'INSERT INTO cita_costes (cita_id, concepto, centavos, nota, registrado_por, registrado_en) VALUES (?, ?, ?, ?, ?, ?)',
        (int(cita_id), concepto, centavos, _norm(nota, 200), usuario, _txt(ahora))).lastrowid)


def costes_periodo(db, cita_ids):
    if not costes_disponibles(db) or not cita_ids:
        return {'total': 0, 'n': 0, 'citas': 0}
    marcas = ','.join('?' * len(cita_ids))
    f = db.execute(f'SELECT COALESCE(SUM(centavos), 0), COUNT(*), COUNT(DISTINCT cita_id) FROM cita_costes '
                   f'WHERE cita_id IN ({marcas})', list(cita_ids)).fetchone()
    return {'total': int(f[0]), 'n': int(f[1]), 'citas': int(f[2])}


def coste_incompleto(db, cita_id, n):
    """UX-05.1: con la medición por categorías activa, una sola fila de coste no basta; antes, la regla era «alguna fila»."""
    import config
    import medicion
    import recurrencia
    if config.UX05_RECURRENCIA and recurrencia.completo(db):
        return bool(medicion.faltan_costes(medicion.costes_de(db, cita_id)))
    return not n


def resumen_piloto(db, desde, hasta):
    """UX-04.1 · resumen semanal por prestador EFECTIVO, sector y servicio (fecha local de la cita). Comisión generada,
    cobrada y pendiente por separado: un abono cumple una obligación, no es otra venta. Los costes de intentos que no
    terminaron en servicio van aparte. Lo que falta se declara «incompleto»; nunca se rellena con ceros."""
    import acuerdos
    import liquidaciones as LQ
    import profesionales as PR
    import sugerencias
    d, h = desde.isoformat(), hasta.isoformat()
    con_prestador = dbmod.tiene_tabla(db, 'cita_prestador')
    con_deuda = dbmod.tiene_tabla(db, 'prof_obligaciones')
    grupos, fallidos = {}, {'intentos': 0, 'costes': 0, 'con_coste': 0}
    for f in db.execute('SELECT * FROM citas ORDER BY id').fetchall():
        c = dict(f)
        if not d <= (reservas.normalizar_fecha(c['fecha']) or '') <= h:
            continue
        coste = costes_periodo(db, [c['id']])
        if reservas.normalizar(c['estado']) != 'completada':
            if reservas.normalizar(c['estado']) in ('rechazada', 'no_asistio'):
                fallidos['intentos'] += 1
                fallidos['costes'] += coste['total']
                fallidos['con_coste'] += bool(coste['n'])
            continue
        prest = acuerdos.prestador(db, c['id']) if con_prestador else None
        p = PR.obtener(db, prest['profesional_id']) if prest else None
        sec = sugerencias.sector_de_cita(db, c['id'])
        clave = ('titular' if p and p['rol'] == 'titular' else 'invitado' if p else 'sin_prestador',
                 p['nombre'] if p else 'Prestador sin acreditar', sec['etiqueta'] if sec else 'Sector sin registrar',
                 PR.servicio_corto(c['servicio']))
        g = grupos.setdefault(clave, {'tipo': clave[0], 'nombre': clave[1], 'sector': clave[2], 'servicio': clave[3], 'n': 0,
                                      'generada': 0, 'cobrada': 0, 'costes': 0, 'sin_coste': 0, 'sin_comision': 0})
        g['n'] += 1
        g['costes'] += coste['total']
        g['sin_coste'] += coste_incompleto(db, c['id'], coste['n'])
        if clave[0] == 'titular':
            continue                                                   # el titular no se cobra comisión a sí mismo
        linea = LQ.evaluar_cita(db, c, p['id'])[0] if p and LQ.disponible(db) else None
        if linea is None:
            g['sin_comision'] += 1
            continue
        abonado = db.execute('SELECT COALESCE(SUM(abonado_centavos), 0) FROM prof_obligaciones WHERE cita_id=? AND '
                             'profesional_id=?', (c['id'], p['id'])).fetchone()[0] if con_deuda else 0
        g['generada'] += linea['comision_centavos']
        g['cobrada'] += min(linea['comision_centavos'], linea['recibido_plataforma'] + abonado)
    filas = [grupos[k] for k in sorted(grupos)]
    for g in filas:
        g['pendiente'] = g['generada'] - g['cobrada']
        g['incompletas'] = max(g['sin_coste'], g['sin_comision'])
        g['margen'] = g['cobrada'] - g['costes'] if g['tipo'] == 'invitado' and not g['incompletas'] else None
    consultas = []
    if dbmod.tiene_tabla(db, 'consultas_cobertura'):
        consultas = [dict(f) for f in db.execute(
            'SELECT q.motivo, q.sector_id, s.nombre AS sector, COUNT(*) AS n FROM consultas_cobertura q LEFT JOIN zona_sectores s '
            'ON s.id=q.sector_id WHERE q.dia BETWEEN ? AND ? GROUP BY q.motivo, q.sector_id, s.nombre ORDER BY COUNT(*) DESC',
            (d, h)).fetchall()]
    inv = [g for g in filas if g['tipo'] == 'invitado']
    return {'desde': d, 'hasta': h, 'filas': filas, 'fallidos': fallidos, 'consultas': consultas,
            'invitados': {k: sum(g[k] for g in inv) for k in ('n', 'generada', 'cobrada', 'pendiente', 'costes', 'incompletas')}}


def exportar_piloto(db, desde, hasta):
    """CSV del resumen. Sin teléfono, dirección, coordenadas, enlaces ni referencias bancarias."""
    r = resumen_piloto(db, desde, hasta)
    out = io.StringIO()
    w = csv.writer(out)
    usd = lambda c: f'{c / 100:.2f}'                                   # noqa: E731
    w.writerow(['Periodo (hora de Panamá)', r['desde'], r['hasta'], 'Datos de ensayo'])
    w.writerow(['tipo', 'prestador', 'sector', 'servicio', 'completadas', 'comisión generada', 'comisión cobrada',
                'comisión pendiente', 'costes registrados', 'citas incompletas', 'margen'])
    for g in r['filas']:
        w.writerow([g['tipo'], g['nombre'], g['sector'], g['servicio'], g['n'], usd(g['generada']), usd(g['cobrada']),
                    usd(g['pendiente']), usd(g['costes']), g['incompletas'],
                    usd(g['margen']) if g['margen'] is not None else 'incompleto' if g['tipo'] == 'invitado' else 'no aplica'])
    w.writerow(['intentos sin servicio', '', '', '', r['fallidos']['intentos'], '', '', '', usd(r['fallidos']['costes']),
                r['fallidos']['intentos'] - r['fallidos']['con_coste'], ''])
    for q in r['consultas']:
        w.writerow(['consulta de cobertura', '', q['sector'] or 'Sector desconocido', q['motivo'], q['n']])
    return out.getvalue()


# ── Revisión humana pendiente (0019) ─────────────────────────

def por_conciliar(db):
    """Citas completadas que la liquidación manda a revisión por falta de prestador o de acuerdo acreditado
    (p. ej. citas anteriores a 0017). Jesús las concilia con motivo y evidencia; nada se asigna por inferencia."""
    import acuerdos
    import liquidaciones as LQ
    import profesionales as PR
    if not acuerdos.con_ofertas(db) or not LQ.disponible(db):
        return []
    tit = PR.titular(db)
    res = []
    for f in db.execute("SELECT * FROM citas WHERE estado='completada' ORDER BY fecha, hora").fetchall():
        c = dict(f)
        r = PR.responsable(db, c['id'])
        if r is None or (tit and r['profesional_id'] == tit['id']):
            continue
        _, motivo = LQ.evaluar_cita(db, c, r['profesional_id'])
        if motivo in ('sin_prestador', 'revision_acuerdo') or \
                (motivo == 'recargo_por_definir' and acuerdos.conciliacion(db, c['id']) is None):
            p = PR.obtener(db, r['profesional_id'])
            res.append({'cita_id': c['id'], 'fecha': c['fecha'], 'profesional_id': r['profesional_id'],
                        'nombre': p['nombre'] if p else '', 'motivo': motivo, 'motivo_txt': LQ.BLOQUEOS[motivo]})
    return res


# ── Exportación de liquidaciones ─────────────────────────────

def exportar_liquidacion(db, liq_id):
    """CSV del resumen de una liquidación SIMULADA (líneas, ajustes y totales). Sin datos del cliente."""
    import liquidaciones as LQ
    import pagos
    liq = LQ.obtener(db, liq_id)
    if liq is None:
        return None
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(['Liquidación simulada', liq_id, 'Profesional', liq.get('profesional_id'), 'Periodo',
                liq.get('periodo_desde'), liq.get('periodo_hasta'), 'Estado', liq.get('estado'),
                'Ajustes', pagos.formatear(liq.get('ajustes_centavos') or 0), 'Saldo', pagos.formatear(liq.get('saldo_centavos') or 0)])
    w.writerow(['cita', 'fecha', 'servicio', 'base del servicio (sin recargo)', '% comisión', 'comisión',
                'neto profesional', 'recargo de zona (aparte)', 'recibido plataforma', 'recibido profesional', 'saldo'])
    for l in LQ.lineas_de(db, liq_id):
        recibido = (l['recibido_plataforma'] or 0) + (l['recibido_profesional'] or 0)
        recargo = max(recibido - l['base_centavos'], 0)          # regla única: lo cobrado cubre primero el servicio
        w.writerow([l['cita_id'], l.get('fecha', ''), l.get('servicio', ''), pagos.formatear(l['base_centavos']),
                    f"{l['puntos_basicos'] / 100:.2f}", pagos.formatear(l['comision_centavos']),
                    pagos.formatear(l['neto_profesional']), pagos.formatear(recargo),
                    pagos.formatear(l['recibido_plataforma']),
                    pagos.formatear(l['recibido_profesional']), pagos.formatear(l['saldo_centavos'])])
    for a in LQ.ajustes_de(db, liq_id):
        w.writerow(['ajuste', (a.get('creada_en') or '')[:10], a.get('motivo', ''), '', '', '', '', '', '',
                    pagos.formatear(a['monto_centavos'])])
    w.writerow(['Simulación local: no se realizó ningún pago ni transferencia.'])
    return out.getvalue()


def hoy_iso(ahora):
    return (ahora.date() if hasattr(ahora, 'date') else date.today()).isoformat()
