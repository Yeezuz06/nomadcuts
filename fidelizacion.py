"""
Fidelización y métricas (documento maestro · N3).

· Preferencias: profesional favorito, servicio y zona. «Repetir servicio» reutiliza la última cita completada
  (servicio, zona y, con varias agendas, la misma persona si sigue libre); nunca reserva sola.
· Tarjeta Nómada: la regla vigente de crm (5 visitas pagadas → la siguiente con el cupón TARJETA), contada por
  VISITA (cliente, día) y derivada de las citas: reintentos, dobles cierres o dos servicios el mismo día no
  duplican sellos. No cambia precios.
· Beneficios del profesional: nivel según servicios completados y reseñas verificadas publicadas (demo).
· Tablero de Jesús: cada indicador con su fórmula. Embudo desde la visita hasta la segunda visita.
· «No contactar» se respeta siempre: esos clientes no aparecen como candidatos a recordatorios ni a beneficios.
"""

from collections import defaultdict
from datetime import date, timedelta

import crm
import db as dbmod
import metricas
import reservas

NIVELES_PROFESIONAL = (                  # demo: umbrales configurables (servicios completados, estrellas medias)
    ('Oro', 30, 4.7), ('Plata', 15, 4.5), ('Bronce', 5, 0),
)
PASOS_EMBUDO = ('visita', 'inicio_reserva')

MENSAJES = {
    'sin_migracion': 'La fidelización necesita la migración 0015.',
    'cliente': 'Cliente sin teléfono válido.',
    'paso': 'Paso desconocido.',
    'profesional': 'Profesional inexistente.',
    'servicio': 'Servicio fuera del catálogo.',
}


class FidelizacionInvalida(Exception):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(MENSAJES.get(codigo, codigo))


def disponible(db):
    try:
        return dbmod.tiene_tabla(db, 'cliente_preferencias')
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


def _exigir(db):
    if not disponible(db):
        raise FidelizacionInvalida('sin_migracion')


def _txt(ahora):
    return ahora.isoformat(timespec='seconds')


def _citas(db):
    return [dict(r) for r in db.execute('SELECT id, tel, telefono, servicio, fecha, hora, estado, zona_id FROM citas '
                                        if dbmod.tiene_tabla(db, 'zonas') else
                                        'SELECT id, tel, telefono, servicio, fecha, hora, estado FROM citas').fetchall()]


def no_contactar(db):
    """Teléfonos marcados «No contactar» (01D). Sin la migración 0004, ninguno."""
    if not dbmod.tiene_tabla(db, 'contacto_preferencias'):
        return set()
    return {r[0] for r in db.execute("SELECT tel FROM contacto_preferencias WHERE autorizacion='no_contactar'").fetchall()}


# ── Preferencias y «Repetir servicio» ────────────────────────

def guardar_preferencias(db, tel, usuario, ahora, profesional_id=None, servicio=None, zona_id=None):
    _exigir(db)
    import profesionales as PR
    t = crm.normalizar_tel(tel)
    if not t:
        raise FidelizacionInvalida('cliente')
    pid = int(profesional_id) if str(profesional_id or '').isdigit() else None
    if pid is not None and PR.obtener(db, pid) is None:
        raise FidelizacionInvalida('profesional')
    servicio = servicio or None
    if servicio and servicio not in PR.CATALOGO:
        raise FidelizacionInvalida('servicio')
    z = int(zona_id) if str(zona_id or '').isdigit() else None
    dbmod.iniciar_transaccion(db)
    try:
        cur = db.execute('UPDATE cliente_preferencias SET profesional_favorito_id=?, servicio_favorito=?, zona_id=?, '
                         'actualizado_por=?, actualizado_en=? WHERE tel=?', (pid, servicio, z, usuario, _txt(ahora), t))
        if cur.rowcount == 0:
            db.execute('INSERT INTO cliente_preferencias (tel, profesional_favorito_id, servicio_favorito, zona_id, '
                       'actualizado_por, actualizado_en) VALUES (?, ?, ?, ?, ?, ?)', (t, pid, servicio, z, usuario, _txt(ahora)))
        db.commit()
    except Exception:
        db.rollback()
        raise


def preferencias(db, tel):
    t = crm.normalizar_tel(tel)
    if not t or not disponible(db):
        return None
    f = db.execute('SELECT * FROM cliente_preferencias WHERE tel=?', (t,)).fetchone()
    return dict(f) if f else None


def repetir(db, tel, hoy):
    """Datos para precargar una nueva reserva a partir de la última visita completada (solo lectura)."""
    import profesionales as PR
    t = crm.normalizar_tel(tel)
    if not t:
        return None
    ultimas = [c for c in metricas.realizadas(_citas(db), hoy) if crm.normalizar_tel(c.get('tel') or c.get('telefono')) == t]
    if not ultimas:
        return None
    c = max(ultimas, key=lambda x: (reservas.normalizar_fecha(x['fecha']), x['id']))
    pref = preferencias(db, t) or {}
    resp = PR.responsable(db, c['id']) if PR.disponible(db) else None
    servicio = next((v for v, n, _ in crm.SERVICIOS if n == (pref.get('servicio_favorito') or PR.servicio_corto(c['servicio']))),
                    c['servicio'])
    return {'cita_origen': c['id'], 'servicio': servicio, 'zona_id': pref.get('zona_id') or c.get('zona_id'),
            'profesional_id': pref.get('profesional_favorito_id') or (resp['profesional_id'] if resp else None)}


# ── Tarjeta Nómada ───────────────────────────────────────────

def tarjeta(db, tel, hoy):
    """Auditoría · H6: la MISMA regla que el panel y el canje (crm.tarjeta_de). Derivada de las citas: ningún
    reintento ni doble cierre duplica sellos."""
    t = crm.normalizar_tel(tel)
    citas = [c for c in _citas_con_cupon(db) if crm.normalizar_tel(c.get('tel') or c.get('telefono')) == t] if t else []
    for c in citas:
        c['fecha'] = reservas.normalizar_fecha(c['fecha']) or c['fecha']
    pagadas = crm.citas_pagadas(db) if crm.politica_sellos() == 'visita_pagada' else None
    return crm.tarjeta_de(citas, hoy.isoformat(), pagadas)


def _citas_con_cupon(db):
    return [dict(r) for r in db.execute('SELECT id, tel, telefono, servicio, fecha, hora, estado, cupon FROM citas').fetchall()]


# ── Beneficios del profesional ───────────────────────────────

def nivel_profesional(db, pid, hoy):
    filas = db.execute('SELECT c.id, c.fecha, c.estado FROM citas c JOIN cita_responsables r ON r.cita_id=c.id '
                       'WHERE r.profesional_id=?', (pid,)).fetchall()
    completados = sum(1 for f in filas if reservas.normalizar(f['estado']) == 'completada'
                      and (reservas.normalizar_fecha(f['fecha']) or '9999') <= hoy.isoformat())
    estrellas = []
    if dbmod.tiene_tabla(db, 'resenas_verificadas'):
        import acuerdos
        union, quien = acuerdos.join_quien_presto(db, 'v')
        estrellas = [r[0] for r in db.execute(f"SELECT v.estrellas FROM resenas_verificadas v {union}"
                                              f"WHERE {quien}=? AND v.estado='publicada'", (pid,)).fetchall()]
    media = round(sum(estrellas) / len(estrellas), 2) if estrellas else None
    nivel = next((n for n, minimo, est in NIVELES_PROFESIONAL
                  if completados >= minimo and (est == 0 or (media is not None and media >= est))), None)
    siguiente = next(((n, minimo) for n, minimo, _ in reversed(NIVELES_PROFESIONAL) if completados < minimo), None)
    return {'completados': completados, 'resenas': len(estrellas), 'media': media, 'nivel': nivel,
            'siguiente': siguiente, 'formula': 'Nivel por servicios completados y media de reseñas verificadas '
                                               'publicadas (umbrales de demostración).'}


# ── Embudo y tablero ─────────────────────────────────────────

def contar_paso(db, paso, hoy):
    """Contador agregado (sin datos personales). Solo por POST desde páginas públicas."""
    _exigir(db)
    if paso not in PASOS_EMBUDO:
        raise FidelizacionInvalida('paso')
    dia = hoy.isoformat()
    for _ in range(2):                                   # carrera en el primer conteo del día: se reintenta
        try:
            if db.execute('UPDATE embudo_diario SET n = n + 1 WHERE dia=? AND paso=?', (dia, paso)).rowcount == 0:
                db.execute('INSERT INTO embudo_diario (dia, paso, n) VALUES (?, ?, 1)', (dia, paso))
            db.commit()
            return
        except Exception:
            db.rollback()


def embudo(db, hoy, desde, hasta):
    """Visita → inicio de reserva → reserva → confirmada/atendida → primera visita → segunda visita."""
    citas = _citas(db)
    pasos = {p: 0 for p in PASOS_EMBUDO}
    if disponible(db):
        for f in db.execute('SELECT paso, SUM(n) FROM embudo_diario WHERE dia BETWEEN ? AND ? GROUP BY paso',
                            (desde.isoformat(), hasta.isoformat())).fetchall():
            pasos[f[0]] = f[1] or 0
    del_periodo = [c for c in citas if desde.isoformat() <= (reservas.normalizar_fecha(c['fecha']) or '') <= hasta.isoformat()]
    reservas_n = len(del_periodo)
    confirmadas = sum(1 for c in del_periodo if reservas.normalizar(c['estado']) in ('confirmada', 'completada'))
    visitas = metricas.visitas_por_cliente(citas, hoy, hasta)
    primera = sum(1 for d in visitas.values() if desde <= d[0] <= hasta)
    segunda = sum(1 for d in visitas.values() if len(d) >= 2 and desde <= d[1] <= hasta)
    filas = [('Visitas a la web', pasos['visita'], 'Contador diario agregado de la portada (sin cookies)'),
             ('Inicios de reserva', pasos['inicio_reserva'], 'Contador diario agregado de /agendar'),
             ('Reservas', reservas_n, 'Citas con fecha en el periodo (cualquier canal)'),
             ('Confirmadas o atendidas', confirmadas, 'Citas del periodo confirmadas o completadas'),
             ('Primera visita', primera, 'Clientes cuya primera visita completada cae en el periodo'),
             ('Segunda visita', segunda, 'Clientes cuya segunda visita completada cae en el periodo')]
    res, previo = [], None
    for nombre, n, formula in filas:
        res.append({'paso': nombre, 'n': n, 'formula': formula,
                    'conversion': round(n / previo, 4) if previo else None})
        previo = n if n else previo
    return res


def tablero(db, ahora):
    """Indicadores para Jesús con su fórmula explícita."""
    import config
    import seguimiento
    hoy = ahora.date()
    citas = _citas(db)
    regreso = metricas.retencion(citas, hoy, ventana=getattr(config, 'METRICA_REGRESO_DIAS', 30))
    ret = metricas.retencion(citas, hoy, ventana=getattr(config, 'METRICA_RETENCION_DIAS', 45))
    seg = seguimiento.resultados(db, ahora) if seguimiento.disponible(db) else None
    desde = hoy - timedelta(days=89)
    return {
        'regreso': regreso, 'retencion': ret, 'seguimiento': seg, 'embudo': embudo(db, hoy, desde, hoy),
        'desde': desde, 'hasta': hoy, 'criterio_seguimiento': getattr(config, 'SEGUIMIENTO_CRITERIO_DIAS', 35),
        'no_contactar': len(no_contactar(db)),
        'formulas': {
            'regreso': f"Clientes que volvieron entre el día 1 y el {regreso.get('ventana_dias')} tras su primera visita "
                       "÷ clientes cuya primera visita fue hace al menos ese número de días. Los demás quedan en observación.",
            'retencion': f"Igual, con una ventana de {ret.get('ventana_dias')} días.",
            'seguimiento': 'Regresos en ciclos evaluables ÷ ciclos evaluables (contacto + ventana ya vencida). '
                           'Los contactos aún dentro de su ventana quedan en observación.',
            'criterio': 'Un cliente pasa a seguimiento si su última visita completada fue hace más de '
                        f"{getattr(config, 'SEGUIMIENTO_CRITERIO_DIAS', 35)} días y no tiene una cita abierta. "
                        '«No contactar» nunca aparece.',
        },
    }


def candidatos_repetir(db, hoy, dias=None):
    """Clientes con la última visita hace más de `dias` (35 por defecto), sin cita abierta y SIN «No contactar»."""
    import config
    dias = dias or getattr(config, 'SEGUIMIENTO_CRITERIO_DIAS', 35)
    citas = _citas(db)
    abiertas = {crm.normalizar_tel(c.get('tel') or c.get('telefono')) for c in citas
                if reservas.normalizar(c['estado']) in metricas.ABIERTAS}
    bloqueados = no_contactar(db)
    import recurrencia
    retorno = recurrencia.para_seguimiento(db)                    # UX-05: {} si está apagada
    res = []
    for tel, dias_v in metricas.visitas_por_cliente(citas, hoy).items():
        if tel in abiertas or tel in bloqueados or recurrencia.exclusion(retorno, tel, dias_v[-1], hoy):
            continue
        if (hoy - dias_v[-1]).days > dias:
            res.append({'tel': tel, 'ultima': dias_v[-1].isoformat(), 'dias': (hoy - dias_v[-1]).days})
    return sorted(res, key=lambda x: -x['dias'])
