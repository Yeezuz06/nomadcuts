"""
NomadCuts — Motor de métricas de negocio (Sprint 01 · Fase 01A).

Funciones PURAS: reciben listas de citas (y opcionalmente clientes) como dicts y una fecha de
referencia `hoy` (date de Panamá). No leen la base, no dependen de Flask y no modifican nada.
`cargar(db)` es el único punto que lee datos, y solo hace SELECT.

Convenciones (ver docs/sprint-01/diccionario-indicadores.md):
  · Cliente           = teléfono normalizado (crm.normalizar_tel). Sin teléfono → no se cuenta como cliente.
  · Servicio realizado = cita en estado 'completada' con fecha <= hoy. Nunca 'confirmada'.
  · Visita            = (cliente, día). Dos servicios del mismo día son UNA visita.
  · Periodo           = [desde, hasta] inclusivo, por FECHA DE LA CITA (no por fecha de creación).
  · Tasas             → None cuando el denominador es 0 (nunca 0 % "inventado").
  · Canal de reserva  ≠ canal de adquisición: el de adquisición solo se afirma con evidencia.
"""

from collections import Counter, defaultdict
from datetime import date, timedelta

import crm
import reservas

REALIZADA = 'completada'
FINALES = frozenset({'completada', 'no_asistio', 'rechazada'})
ABIERTAS = frozenset({'pendiente_pago', 'por_revisar', 'confirmada', 'pendiente'})
VENTANA_RETENCION = 45
DESCONOCIDO = 'desconocido'


# ── Utilidades ───────────────────────────────────────────────

def _fecha(cita):
    c = reservas.normalizar_fecha(cita.get('fecha'))
    return date.fromisoformat(c) if c else None


def _cliente(cita):
    return crm.normalizar_tel(cita.get('tel') or cita.get('telefono') or '') or None


def _estado(cita):
    return reservas.normalizar(cita.get('estado') or '')


def _en_periodo(d, desde, hasta):
    return d is not None and (desde is None or d >= desde) and (hasta is None or d <= hasta)


def _tasa(numerador, denominador):
    return round(numerador / denominador, 4) if denominador else None


def _resultado(valor, numerador=None, denominador=None, **extra):
    r = {'valor': valor, 'numerador': numerador, 'denominador': denominador}
    r.update(extra)
    return r


def _periodo(desde, hasta):
    return {'desde': desde.isoformat() if desde else None, 'hasta': hasta.isoformat() if hasta else None}


def realizadas(citas, hoy, desde=None, hasta=None):
    """Citas completadas, con fecha válida, no futura y dentro del periodo."""
    tope = min(hasta, hoy) if hasta else hoy
    return [c for c in citas
            if _estado(c) == REALIZADA and _en_periodo(_fecha(c), desde, tope)]


def visitas_por_cliente(citas, hoy, hasta=None):
    """{cliente: [días de visita ordenados, sin repetir]} con TODAS las completadas hasta `hasta`."""
    dias = defaultdict(set)
    for c in realizadas(citas, hoy, None, hasta):
        cl = _cliente(c)
        if cl:
            dias[cl].add(_fecha(c))
    return {cl: sorted(ds) for cl, ds in dias.items()}


# ── Clientes ─────────────────────────────────────────────────

def clientes_unicos_atendidos(citas, hoy, desde=None, hasta=None):
    """Clientes distintos con al menos un servicio completado en el periodo."""
    clientes = {_cliente(c) for c in realizadas(citas, hoy, desde, hasta)} - {None}
    sin_tel = sum(1 for c in realizadas(citas, hoy, desde, hasta) if not _cliente(c))
    return _resultado(len(clientes), periodo=_periodo(desde, hasta), servicios_sin_telefono=sin_tel)


def clientes_nuevos_y_recurrentes(citas, hoy, desde=None, hasta=None):
    """
    De los clientes atendidos en el periodo:
      nuevo      → su PRIMERA visita completada de toda la historia cae dentro del periodo
      recurrente → ya tenía una visita completada anterior al inicio del periodo
    (Con desde=None todo cliente atendido es "nuevo": no hay historia previa al periodo.)
    """
    historia = visitas_por_cliente(citas, hoy, hasta)
    atendidos = {_cliente(c) for c in realizadas(citas, hoy, desde, hasta)} - {None}
    nuevos = {cl for cl in atendidos if desde is None or historia[cl][0] >= desde}
    recurrentes = atendidos - nuevos
    return {'nuevos': len(nuevos), 'recurrentes': len(recurrentes), 'atendidos': len(atendidos),
            'proporcion_recurrentes': _tasa(len(recurrentes), len(atendidos)),
            'periodo': _periodo(desde, hasta)}


def retencion(citas, hoy, ventana=VENTANA_RETENCION):
    """
    Retención a `ventana` días (por defecto 45), por cohorte de primera visita.
      · Se agrupa por teléfono normalizado y solo cuentan citas completadas (fecha <= hoy).
      · Evaluable: cliente cuya primera visita fue hace al menos `ventana` días.
      · Retenido: volvió entre el día 1 y el día `ventana` después de su primera visita.
      · Dos servicios del mismo día son una sola visita (no cuentan como regreso).
      · En observación: primera visita hace menos de `ventana` días (aún no se puede juzgar);
        se informa aparte y NO entra en la tasa.
      · Sin evaluables → valor None.
    """
    evaluables = retenidos = 0
    observacion, ya_volvieron_en_obs = 0, 0
    for dias in visitas_por_cliente(citas, hoy).values():
        primera = dias[0]
        volvio = any(1 <= (d - primera).days <= ventana for d in dias[1:])
        if (hoy - primera).days >= ventana:
            evaluables += 1
            retenidos += volvio
        else:
            observacion += 1
            ya_volvieron_en_obs += volvio
    return _resultado(_tasa(retenidos, evaluables), retenidos, evaluables, ventana_dias=ventana,
                      en_observacion=observacion, en_observacion_ya_volvieron=ya_volvieron_en_obs)


def frecuencia_de_visita(citas, hoy, desde=None, hasta=None):
    """
    visitas_por_cliente = visitas (cliente-día) en el periodo / clientes únicos atendidos en el periodo
    intervalo_promedio_dias = promedio de días entre visitas consecutivas (en el periodo) de los
                              clientes con 2+ visitas; None si nadie repitió.
    """
    visitas = defaultdict(set)
    for c in realizadas(citas, hoy, desde, hasta):
        cl = _cliente(c)
        if cl:
            visitas[cl].add(_fecha(c))
    total = sum(len(v) for v in visitas.values())
    brechas = [(b - a).days for ds in visitas.values() for a, b in zip(sorted(ds), sorted(ds)[1:])]
    return {'visitas_por_cliente': _tasa(total, len(visitas)), 'visitas': total, 'clientes': len(visitas),
            'intervalo_promedio_dias': round(sum(brechas) / len(brechas), 1) if brechas else None,
            'intervalos_medidos': len(brechas), 'periodo': _periodo(desde, hasta)}


# ── Servicios y estados ──────────────────────────────────────

def _citas_del_periodo(citas, desde, hasta):
    return [c for c in citas if _en_periodo(_fecha(c), desde, hasta)]


def servicios_completados(citas, hoy, desde=None, hasta=None):
    """Número de citas completadas (cada servicio cuenta, aunque sean dos el mismo día)."""
    return _resultado(len(realizadas(citas, hoy, desde, hasta)), periodo=_periodo(desde, hasta))


def tasa_cancelacion(citas, hoy, desde=None, hasta=None):
    """
    rechazadas / solicitudes del periodo (todas las citas con fecha en el periodo, cualquier estado).
    LIMITACIÓN: el sistema no tiene un estado 'cancelada'; 'rechazada' mezcla cancelaciones del
    cliente, depósitos no verificados y solicitudes descartadas por el barbero.
    """
    del_periodo = _citas_del_periodo(citas, desde, hasta)
    rech = sum(1 for c in del_periodo if _estado(c) == 'rechazada')
    return _resultado(_tasa(rech, len(del_periodo)), rech, len(del_periodo), periodo=_periodo(desde, hasta))


def tasa_inasistencia(citas, hoy, desde=None, hasta=None):
    """no_asistio / (completadas + no_asistio) del periodo: de las citas que llegaron a la hora
    del servicio, cuántas no se realizaron porque el cliente no estaba."""
    del_periodo = [c for c in _citas_del_periodo(citas, desde, min(hasta, hoy) if hasta else hoy)]
    no = sum(1 for c in del_periodo if _estado(c) == 'no_asistio')
    si = sum(1 for c in del_periodo if _estado(c) == REALIZADA)
    return _resultado(_tasa(no, si + no), no, si + no, periodo=_periodo(desde, hasta))


def conversion(citas, hoy, desde=None, hasta=None):
    """
    completadas / solicitudes resueltas del periodo, por fecha programada de la cita.
      Resueltas = completada y no_asistio con fecha <= hoy, más TODAS las rechazadas del periodo.
      · Una 'completada' o 'no_asistio' con fecha futura es una anomalía (la app ya no lo permite
        desde la 00C.1, pero puede haber datos antiguos): NO entra ni en el numerador ni en el
        denominador y se informa como `anomalias_futuras`.
      · Una 'rechazada' es un resultado definitivo aunque se rechace ANTES de su fecha programada:
        cuenta como resuelta en el periodo de su fecha programada. Como el dashboard nunca analiza
        periodos futuros, una solicitud rechazada para la semana próxima aparecerá cuando su fecha
        entre en el periodo consultado (no distorsiona el periodo actual).
      · Las abiertas (pendiente de pago, por revisar, confirmada) se informan aparte.
    """
    del_periodo = _citas_del_periodo(citas, desde, hasta)
    resueltas, anomalias = [], 0
    for c in del_periodo:
        estado = _estado(c)
        if estado == 'rechazada':
            resueltas.append(c)
        elif estado in ('completada', 'no_asistio'):
            if _fecha(c) <= hoy:
                resueltas.append(c)
            else:
                anomalias += 1
    hechas = sum(1 for c in resueltas if _estado(c) == REALIZADA)
    abiertas = sum(1 for c in del_periodo if _estado(c) in ABIERTAS)
    return _resultado(_tasa(hechas, len(resueltas)), hechas, len(resueltas), abiertas=abiertas,
                      anomalias_futuras=anomalias, periodo=_periodo(desde, hasta))


def _nombre_servicio(servicio):
    """'Corte — $20' → 'Corte'. El precio en el texto cambió con los años; el nombre no."""
    nombre = (servicio or '').split('—')[0].split(' - $')[0].strip()
    return nombre or DESCONOCIDO


def distribucion_por_servicio(citas, hoy, desde=None, hasta=None):
    """Servicios completados del periodo agrupados por nombre del servicio (sin el precio)."""
    conteo = Counter(_nombre_servicio(c.get('servicio')) for c in realizadas(citas, hoy, desde, hasta))
    total = sum(conteo.values())
    return {'total': total, 'periodo': _periodo(desde, hasta),
            'grupos': [{'grupo': k, 'cantidad': n, 'proporcion': _tasa(n, total)}
                       for k, n in sorted(conteo.items(), key=lambda kv: (-kv[1], kv[0]))]}


# ── Canales ──────────────────────────────────────────────────

def canal_de_adquisicion(primera_cita, cliente=None):
    """
    Cómo llegó el cliente por PRIMERA vez. Solo se afirma con evidencia, en este orden:
      · clientes.canal_adquisicion (respuesta a "¿Cómo conociste NomadCuts?", migración 0002),
        si es un valor conocido distinto de 'desconocido'
      · 'referido' → la ficha tiene referido_por, o la primera cita se registró con origen 'referido'
      · cualquier otro caso → 'desconocido'
    El canal por el que reservó (web, whatsapp, instagram, presencial…) NO es el de adquisición:
    alguien puede conocer la barbería por un amigo y reservar por WhatsApp.
    """
    declarado = crm.normalizar_canal((cliente or {}).get('canal_adquisicion'))
    if declarado and declarado != DESCONOCIDO:
        return declarado
    if cliente and (cliente.get('referido_por') or '').strip():
        return 'referido'
    if primera_cita and (primera_cita.get('referido_por') or '').strip():
        return 'referido'
    if primera_cita and (primera_cita.get('origen') or '').strip().lower() == 'referido':
        return 'referido'
    return DESCONOCIDO


def _primeras_citas(citas, hoy):
    """Primera cita COMPLETADA de cada cliente (la que lo convirtió en cliente)."""
    primeras = {}
    for c in sorted(realizadas(citas, hoy), key=lambda c: (_fecha(c), c.get('hora') or '', c.get('id') or 0)):
        primeras.setdefault(_cliente(c), c)
    primeras.pop(None, None)
    return primeras


def distribucion_por_canal_adquisicion(citas, hoy, clientes=None, desde=None, hasta=None):
    """Clientes cuya PRIMERA visita completada cae en el periodo, por canal de adquisición."""
    fichas = {crm.normalizar_tel(c.get('tel') or ''): c for c in (clientes or [])}
    conteo = Counter(canal_de_adquisicion(c, fichas.get(cl))
                     for cl, c in _primeras_citas(citas, hoy).items() if _en_periodo(_fecha(c), desde, hasta))
    total = sum(conteo.values())
    return {'total': total, 'periodo': _periodo(desde, hasta),
            'grupos': [{'grupo': k, 'cantidad': n, 'proporcion': _tasa(n, total)}
                       for k, n in sorted(conteo.items(), key=lambda kv: (-kv[1], kv[0]))]}


def distribucion_por_canal_reserva(citas, hoy, desde=None, hasta=None):
    """Servicios completados por el canal en que se RESERVÓ (citas.origen). Vacío → 'desconocido'."""
    conteo = Counter((c.get('origen') or '').strip().lower() or DESCONOCIDO
                     for c in realizadas(citas, hoy, desde, hasta))
    total = sum(conteo.values())
    return {'total': total, 'periodo': _periodo(desde, hasta),
            'grupos': [{'grupo': k, 'cantidad': n, 'proporcion': _tasa(n, total)}
                       for k, n in sorted(conteo.items(), key=lambda kv: (-kv[1], kv[0]))]}


# ── Periodos del dashboard (hora de Panamá) ──────────────────

PERIODOS = [('hoy', 'Hoy'), ('7d', 'Últimos 7 días'), ('30d', 'Últimos 30 días'),
            ('mes', 'Este mes'), ('mes_anterior', 'Mes anterior'), ('rango', 'Personalizado')]
PERIODO_POR_DEFECTO = '30d'
RANGO_MAXIMO_DIAS = 366 * 3


def resolver_periodo(clave, hoy, desde_txt=None, hasta_txt=None):
    """
    (clave, desde, hasta, error). `hoy` es la fecha de Panamá. Rango personalizado:
    fechas válidas YYYY-MM-DD, desde <= hasta, hasta <= hoy (no se analizan días que no ocurrieron)
    y como máximo 3 años. Con un error se usa el periodo por defecto y se devuelve el mensaje.
    """
    if clave == 'hoy':
        return clave, hoy, hoy, None
    if clave == '7d':
        return clave, hoy - timedelta(days=6), hoy, None
    if clave == 'mes':
        return clave, hoy.replace(day=1), hoy, None
    if clave == 'mes_anterior':
        fin = hoy.replace(day=1) - timedelta(days=1)
        return clave, fin.replace(day=1), fin, None
    if clave == 'rango':
        d, h = reservas.normalizar_fecha(desde_txt), reservas.normalizar_fecha(hasta_txt)
        error = None
        if not d or not h:
            error = 'Escribe dos fechas válidas para el rango personalizado.'
        else:
            d, h = date.fromisoformat(d), date.fromisoformat(h)
            if d > h:
                error = 'La fecha inicial no puede ser posterior a la final.'
            elif h > hoy:
                error = 'El rango no puede terminar después de hoy.'
            elif (h - d).days + 1 > RANGO_MAXIMO_DIAS:
                error = 'El rango máximo es de 3 años.'
            else:
                return clave, d, h, None
        clave_def, d0, h0, _ = resolver_periodo(PERIODO_POR_DEFECTO, hoy)
        return clave_def, d0, h0, error
    if clave not in (None, '', PERIODO_POR_DEFECTO):
        return resolver_periodo(PERIODO_POR_DEFECTO, hoy)
    return PERIODO_POR_DEFECTO, hoy - timedelta(days=29), hoy, None


MESES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic']


def serie_servicios(citas, hoy, desde, hasta):
    """
    Servicios completados por intervalo: por día (hasta 31 días), por semana (lunes, hasta 183 días)
    o por mes. Los intervalos sin servicios aparecen con 0: es un dato real (no hubo servicios).
    """
    tope = min(hasta, hoy)
    dias = (tope - desde).days + 1
    if dias <= 31:
        paso, inicio = 'dia', desde
    elif dias <= 183:
        paso, inicio = 'semana', desde - timedelta(days=desde.weekday())
    else:
        paso, inicio = 'mes', desde.replace(day=1)

    def clave(d):
        if paso == 'dia':
            return d
        if paso == 'semana':
            return d - timedelta(days=d.weekday())
        return d.replace(day=1)

    conteo = Counter(clave(_fecha(c)) for c in realizadas(citas, hoy, desde, tope))
    puntos, d = [], inicio
    while d <= tope:
        if paso == 'dia':
            etiqueta, siguiente = f'{d.day} {MESES[d.month - 1]}', d + timedelta(days=1)
        elif paso == 'semana':
            etiqueta, siguiente = f'sem. {d.day} {MESES[d.month - 1]}', d + timedelta(days=7)
        else:
            etiqueta = f'{MESES[d.month - 1]} {d.year}'
            siguiente = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
        puntos.append({'desde': d.isoformat(), 'etiqueta': etiqueta, 'cantidad': conteo.get(d, 0)})
        d = siguiente
    return {'paso': paso, 'puntos': puntos, 'maximo': max((p['cantidad'] for p in puntos), default=0)}


# ── Valores financieros (sin pagos registrados: valor de servicios, nunca "cobrado") ──

def _centavos(precio):
    if precio is None or precio == '':
        return None
    try:
        return int(round(float(precio) * 100))
    except (TypeError, ValueError):
        return None


def valor_servicios_completados(citas, hoy, desde=None, hasta=None):
    """
    Suma del precio ACORDADO de los servicios completados del periodo, en centavos, y ticket
    promedio. No es dinero cobrado: no existe registro de pagos (fase 01C). Un precio 0 (p. ej.
    corte gratis de la Tarjeta Nómada) cuenta como 0; un precio vacío no se suma ni entra al
    ticket y se informa como `sin_precio`.
    """
    montos = [_centavos(c.get('precio')) for c in realizadas(citas, hoy, desde, hasta)]
    con_precio = [m for m in montos if m is not None]
    total = sum(con_precio)
    return {'valor_centavos': total, 'servicios': len(montos), 'sin_precio': len(montos) - len(con_precio),
            'ticket_centavos': round(total / len(con_precio)) if con_precio else None,
            'periodo': _periodo(desde, hasta)}


def _es_futura(cita, ahora):
    """True solo si la cita tiene una fecha REAL y todavía no empieza. Una fecha imposible
    (2026-02-30) o ilegible no es futura ni pasada: es una inconsistencia y no se cuenta."""
    if reservas.normalizar_fecha(cita.get('fecha')) is None:
        return False
    return reservas.es_servicio_futuro(cita.get('fecha'), cita.get('hora'), ahora)


def _fecha_valida(cita):
    return reservas.normalizar_fecha(cita.get('fecha')) is not None


def valor_reservas_futuras(citas, ahora):
    """Citas CONFIRMADAS que aún no empiezan (hora de Panamá) × precio acordado. No depende del
    periodo del filtro. No asume ningún cobro: es valor reservado, no ingreso."""
    futuras = [c for c in citas if _estado(c) == 'confirmada' and _es_futura(c, ahora)]
    montos = [_centavos(c.get('precio')) for c in futuras]
    return {'valor_centavos': sum(m for m in montos if m is not None), 'reservas': len(futuras),
            'sin_precio': sum(1 for m in montos if m is None)}


def pendientes_de_cierre(citas, ahora):
    """Citas confirmadas cuyo servicio ya empezó y siguen sin marcarse como completadas o
    'no asistió' (a la fecha y hora actuales de Panamá; no depende del periodo)."""
    return sorted((c for c in citas if _estado(c) == 'confirmada' and _fecha_valida(c)
                   and not _es_futura(c, ahora)),
                  key=lambda c: (c.get('fecha') or '', c.get('hora') or ''))


# ── Resumen y carga ──────────────────────────────────────────

def resumen(citas, hoy, clientes=None, desde=None, hasta=None):
    """Todos los indicadores de la fase 01A para un periodo."""
    return {
        'clientes_unicos_atendidos': clientes_unicos_atendidos(citas, hoy, desde, hasta),
        'clientes_nuevos_y_recurrentes': clientes_nuevos_y_recurrentes(citas, hoy, desde, hasta),
        'retencion_45': retencion(citas, hoy),
        'frecuencia_de_visita': frecuencia_de_visita(citas, hoy, desde, hasta),
        'servicios_completados': servicios_completados(citas, hoy, desde, hasta),
        'tasa_cancelacion': tasa_cancelacion(citas, hoy, desde, hasta),
        'tasa_inasistencia': tasa_inasistencia(citas, hoy, desde, hasta),
        'conversion': conversion(citas, hoy, desde, hasta),
        'por_servicio': distribucion_por_servicio(citas, hoy, desde, hasta),
        'por_canal_adquisicion': distribucion_por_canal_adquisicion(citas, hoy, clientes, desde, hasta),
        'por_canal_reserva': distribucion_por_canal_reserva(citas, hoy, desde, hasta),
    }


def cargar(db):
    """Solo lectura: (citas, clientes) como listas de dicts, listas para las funciones de arriba.
    Compatible con bases sin la migración 0002 (sin clientes.canal_adquisicion)."""
    citas = [dict(r) for r in db.execute(
        'SELECT id, tel, telefono, nombre, servicio, fecha, hora, estado, origen, referido_por, precio '
        'FROM citas').fetchall()]
    columnas = 'tel, referido_por' + (', canal_adquisicion' if crm.soporta_canal(db) else '')
    clientes = [dict(r) for r in db.execute(f'SELECT {columnas} FROM clientes').fetchall()]
    return citas, clientes
