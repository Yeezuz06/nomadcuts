"""
UX-05 · Medición del piloto. Funciones de lectura con numerador, denominador y casos sin dato; nunca un 0 % inventado.

«Visita pagada» aquí es estricta: completada, con total positivo y con ingreso neto verificado (después de devoluciones) que
cubre ese total. Un anticipo parcial, una visita gratuita o lo que el profesional entrega a NomadCuts no cuentan. Las métricas
históricas de visitas completadas y los sellos no cambian. Dos servicios del mismo día son una visita.

UX-05.1 · La repetición se mide con cuatro razones distintas. «Sin correcciones» habla de lo que VE EL SERVIDOR (no hubo
revisión con cambios, conflicto ni dato añadido): no cuenta toques físicos ni las casillas voluntarias.
"""
import csv
import io
from datetime import timedelta

import db as dbmod
import liquidaciones as LQ
import reservas

CATEGORIAS = {'cobro': 'Cobro', 'operacion': 'Operación', 'captacion': 'Captación', 'promocion': 'Promociones',
              'tiempo': 'Tiempo imputado'}
TIEMPOS = {'gestion': 'Gestión', 'intento_fallido': 'Intento fallido', 'incidencia': 'Incidencia', 'traslado': 'Traslado'}
SIN_DATOS = 'Aún sin datos'
SIN_MEDICION = 'sin medición suficiente'


# ── Reglas puras ─────────────────────────────────────────────

def regreso(fechas, corte, dias=45):
    """(evaluable, volvió). `fechas`: días pagados del cliente. Evaluable cuando la primera ya cumplió `dias` en `corte`."""
    ds = sorted({f for f in fechas if f <= corte})
    if not ds or (corte - ds[0]).days < dias:
        return False, None
    return True, any(1 <= (d - ds[0]).days <= dias for d in ds[1:])


def tercera(fechas, corte, dias=90):
    ds = sorted({f for f in fechas if f <= corte})
    if not ds or (corte - ds[0]).days < dias:
        return False, None
    return True, sum((d - ds[0]).days <= dias for d in ds) >= 3


def contribucion(precio, puntos_basicos, proceso=0, credito=0, operacion=0, tiempo=0):
    """Comisión menos costes variables de UNA visita, en centavos. El redondeo es el de las liquidaciones: una sola regla."""
    return LQ.comision(precio, puntos_basicos) - proceso - credito - operacion - tiempo


def piloto(gastos_unicos, fijos_mes, visitas, antes_tiempo, despues_tiempo):
    """Escenario del primer mes y de un mes normal; el equilibrio reparte gasto inicial y fijos entre visitas."""
    return {'caja_neta_mes_uno': visitas * antes_tiempo - gastos_unicos - fijos_mes,
            'resultado_mes_uno': visitas * despues_tiempo - gastos_unicos - fijos_mes,
            'mes_normal': visitas * despues_tiempo - fijos_mes,
            'equilibrio_inicial_visitas': -(-(gastos_unicos + fijos_mes) // despues_tiempo) if despues_tiempo > 0 else None}


def ind(numerador, denominador, falta=0):
    return {'num': numerador, 'den': denominador, 'falta': falta,
            'txt': f'{numerador * 100 / denominador:.0f} %' if denominador else SIN_DATOS}


def recorridos(intentos):
    """Las cuatro razones de la repetición. `intentos`: filas con su medida (`causas_inicio` None = anterior a la 0025).
    Un intento es único: recargar, hacer doble clic o volver a entrar el mismo día no crea otro."""
    def directo(i):
        fin = tuple(i[k + '_fin'] for k in ('fecha', 'hora', 'sector', 'profesional'))
        return bool(i['elegible'] and i['cita_id'] and not i['pasos']) and \
            fin == tuple(i[k + '_ini'] for k in ('fecha', 'hora', 'sector', 'profesional'))
    eleg, creadas = [i for i in intentos if i['elegible']], [i for i in intentos if i['cita_id']]
    medidos = lambda xs: [i for i in xs if i['causas_inicio'] is not None]                                         # noqa: E731
    me, mc = medidos(eleg), medidos(creadas)
    return {'rapida': ind(len(creadas), len(intentos)), 'rapida_elegible': ind(sum(bool(i['cita_id']) for i in eleg), len(eleg)),
            'directa': _con_medicion(ind(sum(map(directo, me)), len(me), len(eleg) - len(me))),
            'con_ayuda': _con_medicion(ind(sum(not directo(i) for i in mc), len(mc), len(creadas) - len(mc)))}


def _con_medicion(i):
    return dict(i, txt=SIN_MEDICION.capitalize()) if not i['den'] and i['falta'] else i


# ── Lecturas ─────────────────────────────────────────────────

def pagada(db, cita):
    """True / False, o None si la cita es anterior al registro de pagos (no se afirma nada)."""
    import cobro
    r = cobro.resumen(db, cita)
    if r is None or r['saldo_desconocido'] or r['precio'] is None:
        return None
    return reservas.normalizar(cita['estado']) == 'completada' and r['precio'] > 0 and r['cobrado_neto'] >= r['precio']


def dias_pagados(db, citas):
    """({teléfono: {días}}, citas completadas sin dato de pago)."""
    res, sin_dato = {}, 0
    for c in citas:
        d = reservas.leer_fecha(c['fecha'])
        if not c['tel'] or not d or reservas.normalizar(c['estado']) != 'completada':
            continue
        p = pagada(db, c)
        if p is None:
            sin_dato += 1
        elif p:
            res.setdefault(c['tel'], set()).add(d)
    return res, sin_dato


def tablero(db, ahora, desde, hasta):
    import acuerdos
    import profesionales as PR
    import recurrencia as RC
    if not RC.disponible(db):
        return None
    d, h = desde.isoformat(), hasta.isoformat()
    corte = min(hasta, ahora.date())
    citas = [dict(f) for f in db.execute('SELECT * FROM citas ORDER BY id').fetchall()]
    por_id = {c['id']: c for c in citas}
    en_periodo = [c for c in citas if d <= (reservas.normalizar_fecha(c['fecha']) or '') <= h]
    hechas = [c for c in en_periodo if reservas.normalizar(c['estado']) == 'completada']
    pagados, sin_dato = dias_pagados(db, citas)
    r45 = [regreso(x, corte) for x in pagados.values()]
    r90 = [tercera(x, corte) for x in pagados.values()]

    medido = RC.completo(db)
    ints = [dict(f) for f in db.execute(
        'SELECT i.*, m.causas_inicio, m.pasos, m.fecha_ini, m.hora_ini, m.sector_ini, m.profesional_ini, m.fecha_fin, m.hora_fin, '
        'm.sector_fin, m.profesional_fin FROM repeticion_intentos i LEFT JOIN repeticion_medida m ON m.clave=i.clave' if medido else
        'SELECT i.*, NULL AS causas_inicio, NULL AS pasos FROM repeticion_intentos i').fetchall()
        if d <= f['iniciado_en'][:10] <= h]
    causas, pasos = {}, {}
    for i in ints:
        for destino, texto in ((causas, i['causas_inicio']), (pasos, i['pasos'])):
            for c in filter(None, (texto or '').split(',')):
                destino[c] = destino.get(c, 0) + 1

    mismo = conocidos = desconocidos = 0
    for i in db.execute('SELECT origen_cita_id, cita_id FROM repeticion_intentos WHERE cita_id IS NOT NULL').fetchall():
        c = por_id.get(i['cita_id'])
        if c not in hechas:
            continue
        a, b = acuerdos.prestador(db, i['origen_cita_id']), acuerdos.prestador(db, i['cita_id'])
        if a and b:
            conocidos += 1
            mismo += a['profesional_id'] == b['profesional_id']
        else:
            desconocidos += 1

    prefs = [dict(f) for f in db.execute('SELECT dias, aviso FROM cuenta_retorno').fetchall()]
    minutos = {f[0]: f[1] for f in db.execute('SELECT motivo, SUM(minutos) FROM gestion_tiempos WHERE registrado_en>=? AND '
                                              'registrado_en<? GROUP BY motivo', (d, (hasta + timedelta(days=1)).isoformat())).fetchall()}
    # Semana que termina en `corte`: turno ofrecido frente a trabajo real (respuesta, hito o cierre), nunca una sesión abierta.
    lunes = corte - timedelta(days=corte.weekday())
    inicio, fin = lunes.isoformat(), (lunes + timedelta(days=7)).isoformat()
    invitados = [p['id'] for p in PR.listar(db) if p['rol'] != 'titular' and p['estado'] == 'habilitado']
    con_turno = {f[0] for f in db.execute('SELECT DISTINCT profesional_id FROM disponibilidad_semanal').fetchall()} & set(invitados)
    activos = {f[0] for f in db.execute(
        'SELECT p.profesional_id FROM propuesta_respuestas r JOIN propuestas p ON p.id=r.propuesta_id WHERE r.respondida_en>=? AND '
        "r.respondida_en<? UNION SELECT profesional_id FROM propuestas WHERE estado='rechazada' AND respondida_en>=? AND "
        'respondida_en<? UNION SELECT s.profesional_id FROM cita_prestador s JOIN citas c ON c.id=s.cita_id WHERE c.fecha>=? AND '
        'c.fecha<?', (inicio, fin) * 3).fetchall()} & con_turno
    return {
        'desde': d, 'hasta': h, 'corte': corte.isoformat(), 'sin_pago': sin_dato,
        **recorridos(ints), 'causas': causas, 'pasos': pasos,
        'regreso45': dict(ind(sum(bool(v) for e, v in r45 if e), sum(e for e, _ in r45)), observacion=sum(not e for e, _ in r45)),
        'tercera90': dict(ind(sum(bool(v) for e, v in r90 if e), sum(e for e, _ in r90)), observacion=sum(not e for e, _ in r90)),
        'frecuencia': sum(bool(p['dias']) for p in prefs), 'permiso': sum(p['aviso'] for p in prefs),
        'avisos': RC.resumen_avisos(db, ahora) if RC.activo(db) else None,
        'mismo_profesional': ind(mismo, conocidos, desconocidos),
        'utilidad': dict(ind(len(activos), len(con_turno)), semana=inicio),
        'carga': {'minutos': minutos.get('gestion', 0) if minutos else None, 'servicios': len(hechas), 'aparte':
                  {k: v for k, v in minutos.items() if k != 'gestion'}},
        'margen': margen(db, hechas, en_periodo),
        'embudo': embudo(db, en_periodo),
    }


def embudo(db, citas):
    """Solicitud → aceptación → servicio completado → cobro completo. Son cosas distintas y se cuentan aparte."""
    ids = {c['id'] for c in citas}
    acept = {f[0] for f in db.execute('SELECT DISTINCT p.cita_id FROM propuestas p JOIN propuesta_respuestas r ON '
                                      'r.propuesta_id=p.id').fetchall()} & ids if dbmod.tiene_tabla(db, 'propuesta_respuestas') else set()
    # También cuenta quien aceptó fuera del portal: Jesús lo registró como responsable de la cita.
    acept |= {f[0] for f in db.execute('SELECT DISTINCT cita_id FROM cita_responsables').fetchall()} & ids
    return {'solicitudes': len(citas), 'aceptadas': len(acept),
            'completadas': sum(reservas.normalizar(c['estado']) == 'completada' for c in citas),
            'pagadas': sum(bool(pagada(db, c)) for c in citas)}


def costes_de(db, cita_id):
    """{categoría: centavos | None (no se sabe) | 'no_aplica'} de una cita, más 'sin_categoria' con lo anotado sin detalle.
    $0 es un importe confirmado: se registra como cualquier otro. Los minutos nunca se convierten en dinero."""
    res = dict.fromkeys(CATEGORIAS)
    if dbmod.tiene_tabla(db, 'coste_no_aplica'):
        res.update({f[0]: 'no_aplica' for f in db.execute('SELECT categoria FROM coste_no_aplica WHERE cita_id=?', (cita_id,)).fetchall()})
    res['sin_categoria'] = 0
    for monto, cat in db.execute('SELECT k.centavos, g.categoria FROM cita_costes k LEFT JOIN coste_categorias g ON g.coste_id=k.id '
                                 'WHERE k.cita_id=?', (cita_id,)).fetchall():
        cat = cat or 'sin_categoria'
        res[cat] = (res[cat] if isinstance(res[cat], int) else 0) + monto
    return res


def faltan_costes(costes):
    return [k for k in CATEGORIAS if costes[k] is None]


def margen(db, hechas, periodo=()):
    """Comisión COBRADA menos costes, solo en servicios de invitados. Es final cuando cada cita tiene comisión acreditada y las
    cinco categorías resueltas (importe, $0 o «no aplica»). `periodo`: para sumar aparte lo gastado en intentos sin servicio."""
    import acuerdos
    import profesionales as PR
    cobrada, por, incompletas, n = 0, dict.fromkeys((*CATEGORIAS, 'sin_categoria'), 0), 0, 0
    estados = {k: {'cero': 0, 'no_aplica': 0, 'falta': 0} for k in CATEGORIAS}
    for c in hechas:
        s = acuerdos.prestador(db, c['id'])
        p = PR.obtener(db, s['profesional_id']) if s else None
        if p and p['rol'] == 'titular':
            continue
        n += 1
        linea = LQ.evaluar_cita(db, c, p['id'])[0] if p and LQ.disponible(db) else None
        costes = costes_de(db, c['id'])
        for k, v in costes.items():
            if isinstance(v, int):
                por[k] += v
            if k in estados and not (isinstance(v, int) and v):
                estados[k]['falta' if v is None else 'cero' if v == 0 else v] += 1
        if linea is None or faltan_costes(costes):
            incompletas += 1
        if linea:
            ab = db.execute('SELECT COALESCE(SUM(abonado_centavos), 0) FROM prof_obligaciones WHERE cita_id=? AND profesional_id=?',
                            (c['id'], p['id'])).fetchone()[0]
            cobrada += min(linea['comision_centavos'], linea['recibido_plataforma'] + ab)
    fallidos = [c['id'] for c in periodo if reservas.normalizar(c['estado']) in ('rechazada', 'no_asistio')]
    gastos = [db.execute('SELECT COALESCE(SUM(centavos), 0) FROM cita_costes WHERE cita_id=?', (i,)).fetchone()[0] for i in fallidos]
    valor = cobrada - sum(por.values()) if n and not incompletas else None
    return {'cobrada': cobrada, 'costes': por, 'total_costes': sum(por.values()), 'estados': estados, 'servicios': n,
            'incompletas': incompletas, 'valor': valor, 'por_visita': (2 * valor + n) // (2 * n) if valor is not None else None,
            'fallidos': {'intentos': len(fallidos), 'costes': sum(gastos)}}


def registrar_coste(db, cita_id, categoria, monto, usuario, ahora, no_aplica=False):
    """Coste con categoría: usa el registro de costes existente (0019) y añade solo el detalle. `no_aplica`: esa categoría no
    corresponde a la cita; un importe posterior la sustituye."""
    import operacion
    if categoria not in CATEGORIAS:
        raise operacion.OperacionInvalida('concepto')
    if no_aplica:
        if not dbmod.tiene_tabla(db, 'coste_no_aplica') or str(monto or '').strip() or costes_de(db, cita_id)[categoria] not in (None, 'no_aplica'):
            raise operacion.OperacionInvalida('monto')
        db.execute('INSERT INTO coste_no_aplica (cita_id, categoria, registrado_por, registrado_en) VALUES (?, ?, ?, ?) ON CONFLICT '
                   '(cita_id, categoria) DO NOTHING', (int(cita_id), categoria, usuario, ahora.isoformat(timespec='seconds')))
        db.commit()
        return
    coste = operacion.registrar_coste(db, cita_id, 'otro', monto, CATEGORIAS[categoria], usuario, ahora)
    db.execute('INSERT INTO coste_categorias (coste_id, categoria) VALUES (?, ?)', (coste, categoria))
    if dbmod.tiene_tabla(db, 'coste_no_aplica'):
        db.execute('DELETE FROM coste_no_aplica WHERE cita_id=? AND categoria=?', (int(cita_id), categoria))
    db.commit()


def registrar_tiempo(db, cita_id, motivo, minutos, usuario, ahora):
    import operacion
    if motivo not in TIEMPOS or not str(minutos or '').isdigit() or not 1 <= int(minutos) <= 1440:
        raise operacion.OperacionInvalida('monto')
    db.execute('INSERT INTO gestion_tiempos (cita_id, motivo, minutos, registrado_por, registrado_en) VALUES (?, ?, ?, ?, ?)',
               (int(cita_id), motivo, int(minutos), usuario, ahora.isoformat(timespec='seconds')))
    db.commit()


def filas(t):
    """[(clave, nombre, valor, numerador, denominador, fórmula, falta)] para el panel y la exportación."""
    m, usd = t['margen'], lambda c: f'${c / 100:.2f}'
    r = lambda k, nombre, formula, falta='': (k, nombre, t[k]['txt'], t[k]['num'], t[k]['den'], formula, falta)   # noqa: E731
    obs = lambda k: f"{t[k]['observacion']} en observación" if t[k]['observacion'] else ''                         # noqa: E731
    sm = lambda k: f"{t[k]['falta']} {SIN_MEDICION}" if t[k]['falta'] else ''                                       # noqa: E731
    c = t['carga']
    falta = f"{m['incompletas']} con comisión o costes sin resolver" if m['incompletas'] else ''
    parcial = 'Incompleto' if m['servicios'] else SIN_DATOS
    return [
        r('rapida', 'Conversión de repetición', 'Intentos que crearon una solicitud / intentos únicos iniciados desde repetición'),
        r('rapida_elegible', 'Conversión de elegibles', 'Solicitudes creadas / intentos que empezaron con la información completa'),
        r('directa', 'Camino directo, sin correcciones', 'Elegibles solicitados en la primera revisión, sin cambio, conflicto ni dato añadido / '
          'intentos elegibles. Lo mide el servidor: no cuenta toques ni casillas voluntarias', sm('directa')),
        r('con_ayuda', 'Finalización con ayuda', 'Solicitudes que necesitaron correcciones, datos o alternativas / solicitudes creadas desde repetición',
          sm('con_ayuda')),
        r('regreso45', 'Volvieron en 45 días · acumulado', f"Clientes con otra visita pagada entre los días 1 y 45 / clientes con 45 días cumplidos. Todo el historial hasta {t['corte']}, no solo el periodo", obs('regreso45')),
        r('tercera90', 'Tercera visita en 90 días · acumulado', f"Clientes con 3 días pagados en 90 días / clientes con 90 días cumplidos. Todo el historial hasta {t['corte']}", obs('tercera90')),
        r('mismo_profesional', 'Volvieron con la misma persona', 'Repeticiones con el mismo prestador / repeticiones con ambos prestadores conocidos',
          f"{t['mismo_profesional']['falta']} sin prestador acreditado" if t['mismo_profesional']['falta'] else ''),
        ('frecuencia', 'Guardaron frecuencia', str(t['frecuencia']), t['frecuencia'], '', 'Clientes con una frecuencia elegida (hoy)', ''),
        ('permiso', 'Autorizaron recordatorio', str(t['permiso']), t['permiso'], '', 'Clientes que marcaron el permiso; es una decisión aparte', ''),
        r('utilidad', 'Profesionales activos en la semana', f"Invitados con respuesta o servicio / invitados con turno ofrecido (semana del {t['utilidad']['semana']})"),
        ('carga', 'Gestión por servicio', f"{c['minutos'] / c['servicios']:.1f} min" if c['minutos'] is not None and c['servicios'] else SIN_DATOS,
         c['minutos'] if c['minutos'] is not None else 'sin registrar', c['servicios'], 'Minutos de gestión registrados / servicios completados', ''),
        ('cobrada', 'Comisión cobrada a invitados', usd(m['cobrada']) if m['servicios'] else SIN_DATOS, m['cobrada'], '',
         'Centavos ya recibidos por NomadCuts en servicios completados del periodo', ''),
        ('costes', 'Costes registrados de esos servicios', usd(m['total_costes']) if m['servicios'] else SIN_DATOS, m['total_costes'], '',
         'Centavos anotados por categoría. El tiempo se imputa a mano en dinero; los minutos no se convierten', falta),
        ('margen', 'Margen de invitados', usd(m['valor']) if m['valor'] is not None else parcial,
         m['valor'] if m['valor'] is not None else '', '', 'Comisión cobrada − costes registrados, en centavos. Gastos comunes aparte', falta),
        ('margen_visita', 'Margen por visita', usd(m['por_visita']) if m['por_visita'] is not None else parcial,
         m['valor'] if m['valor'] is not None else '', m['servicios'], 'Margen de invitados / servicios de invitados', falta),
        ('fallidos', 'Gastado en intentos sin servicio', usd(m['fallidos']['costes']) if m['fallidos']['intentos'] else SIN_DATOS,
         m['fallidos']['costes'], m['fallidos']['intentos'], 'Costes de citas canceladas o sin asistencia / esas citas. No está restado del margen', ''),
    ]


def exportar(t):
    """CSV sin nombres, teléfonos, direcciones, enlaces ni textos personales."""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(['UX-05 · datos de ensayo', t['desde'], t['hasta'], 'Hora de Panamá'])
    w.writerow(['indicador', 'valor', 'numerador', 'denominador', 'fórmula', 'sin dato'])
    for f in filas(t):
        w.writerow(f[1:])
    for k, v in (t['avisos'] or {}).items():
        if k == 'omitidos':
            for m, n in v.items():
                w.writerow(['recordatorio omitido', '', n, '', m, ''])
        else:
            w.writerow([f'recordatorios {k}', '', v, '', 'Simulado: no es una entrega', ''])
    for k, v in t['margen']['estados'].items():
        w.writerow([f'coste {CATEGORIAS[k].lower()}', f"{t['margen']['costes'][k] / 100:.2f}", t['margen']['costes'][k], t['margen']['servicios'],
                    f"{v['cero']} en $0 confirmado · {v['no_aplica']} no aplica", v['falta']])
    for nombre, datos in (('motivo al empezar', t['causas']), ('paso posterior', t['pasos'])):
        for k, n in sorted(datos.items()):
            w.writerow([nombre, '', n, '', k, ''])
    for k, v in t['embudo'].items():
        w.writerow([f'embudo {k}', '', v, '', '', ''])
    return out.getvalue()


def periodo_por_defecto(hoy):
    return hoy - timedelta(days=6), hoy


