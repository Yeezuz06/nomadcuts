"""
UX-05 · Volver a reservar y recordatorio de regreso. Una sola función decide qué se repite (`fuente`).

· Repetir toma el servicio y el sector de UNA visita completada y a quien de verdad la hizo (cita_prestador), no a quien
  figuraba asignado. El favorito se ofrece aparte. Nada se reserva al mirar horas.
· La frecuencia y el permiso de recordatorio son decisiones distintas; ninguna se supone.
· El recordatorio es SIMULADO, máximo uno por visita de referencia, y se revalida justo antes de simular la entrega.
· Apagado por defecto (`UX05_RECURRENCIA`; necesita la 0024 y el piloto por sectores). Apagado: se detiene lo nuevo, pero el
  cliente siempre puede retirar permisos y borrar lo suyo.
"""
import secrets
from datetime import date, datetime, timedelta

import config
import crm
import db as dbmod
import reservas

FRECUENCIAS = (15, 21, 30, 45)
MENSAJES = {
    'no_disponible': 'Esta opción no está disponible ahora.',
    'version': 'Esta información cambió en otra pestaña o sesión. Revisa lo actual antes de guardar.',
    'frecuencia': 'Elige una de las frecuencias o «Prefiero decidir después».',
    'fecha': 'Elige una fecha a partir de mañana y dentro del próximo año.',
    'visita': 'Esa visita no se puede repetir desde aquí. Puedes buscar un horario nuevo.',
    'hora': 'Esa hora ya no está disponible. Elige otra.',
    'direccion': 'Escribe la dirección donde te atenderemos.',
    'acreditar': 'Esta visita no se puede acreditar: debe estar completada, sin un cierre por revisar, y con persona y motivo.',
}
MOTIVOS = {                                    # por qué NO se prepara un recordatorio (panel de Jesús, sin nombres)
    'elegible': 'Listo para recordar', 'sin_frecuencia': 'Sin frecuencia', 'sin_permiso': 'Sin permiso de recordatorio',
    'no_contactar': 'No contactar', 'canal': 'Número no válido', 'identidad': 'Historial con nombres distintos',
    'sin_visita': 'Sin visita completada', 'sin_cierre': 'Última visita sin cierre acreditado', 'abierta': 'Ya tiene solicitud o cita',
    'soporte': 'Caso de soporte abierto', 'pospuesto': 'Pospuesto por el cliente', 'contactado': 'Ya se le contactó',
    'ya_avisado': 'Recordatorio ya simulado', 'antes': 'Aún no toca', 'horario': 'Fuera del horario de aviso',
    'vencida': 'Pasó la fecha sugerida',
}


class RecurrenciaInvalida(Exception):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(MENSAJES.get(codigo, codigo))


def disponible(db):
    try:
        return dbmod.tiene_tabla(db, 'retorno_ciclos') and dbmod.tiene_tabla(db, 'cuenta_retorno')
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


def completo(db):
    """La 0025 (UX-05.1) está aplicada: decisiones de consentimiento y medición separada. Sin ella no se ofrece nada nuevo."""
    return disponible(db) and dbmod.tiene_tabla(db, 'repeticion_medida')


def activo(db):
    import fidelizacion
    import sugerencias
    return bool(config.UX05_RECURRENCIA) and completo(db) and fidelizacion.disponible(db) and sugerencias.activo(db)


def _txt(ahora):
    return ahora.isoformat(timespec='seconds')


def transaccion(db, op):
    dbmod.iniciar_transaccion(db)
    try:
        r = op()
        db.commit()
        return r
    except Exception:
        db.rollback()
        raise


def evento(db, cuenta_id, accion, ahora, cita_id=None, actor='cliente'):
    db.execute('INSERT INTO cuenta_eventos (cuenta_id, cita_id, accion, actor, en) VALUES (?, ?, ?, ?, ?)',
               (cuenta_id, cita_id, accion, actor, _txt(ahora)))


# ── Visitas válidas y fuente de la repetición ────────────────

def quien_atendio(db, cita_id):
    """{'profesional_id', 'en', 'origen'} con constancia de quién hizo la visita, o None. Tres registros explícitos, por orden:
    prestador anotado al cerrar (validado o cierre administrativo, también el del titular), conciliación con evidencia y
    acreditación manual (0025). Figurar como responsable NO acredita que el servicio se hizo."""
    import acuerdos
    p = acuerdos.prestador(db, cita_id)
    if p:
        return {'profesional_id': p['profesional_id'], 'en': p['registrado_en'], 'origen': p['origen']}
    k = acuerdos.conciliacion(db, cita_id)
    if k:
        return {'profesional_id': k['profesional_id'], 'en': k['conciliado_en'], 'origen': 'conciliacion'}
    if dbmod.tiene_tabla(db, 'visita_acreditaciones'):
        a = db.execute('SELECT * FROM visita_acreditaciones WHERE cita_id=?', (cita_id,)).fetchone()
        if a:
            return {'profesional_id': a['profesional_id'], 'en': a['registrado_en'], 'origen': 'acreditacion'}
    return None


def cierre_valido(db, cita):
    """¿Hay constancia de que esta visita completada se hizo? Un cierre validado o un registro explícito (`quien_atendio`).
    Pedido y sin revisar: no. Rechazado: solo si alguien la acreditó DESPUÉS. Sin ningún dato: no (UX-05.1)."""
    k = db.execute('SELECT estado, resuelto_en FROM cita_cierres WHERE cita_id=? ORDER BY id DESC LIMIT 1',
                   (cita['id'],)).fetchone() if dbmod.tiene_tabla(db, 'cita_cierres') else None
    if k and k['estado'] in ('validado', 'solicitado'):
        return k['estado'] == 'validado'
    q = quien_atendio(db, cita['id'])
    return bool(q) and (not k or q['en'] >= (k['resuelto_en'] or ''))


def acreditar(db, cita_id, pid, motivo, usuario, ahora):
    """Una persona revisó una visita completada sin constancia (p. ej. carga histórica) y dice quién la hizo y por qué lo sabe.
    No crea comisión, pago ni acuerdo: solo permite volver a contarla para sugerencias y recordatorios."""
    import acuerdos
    import profesionales as PR
    motivo = ' '.join(str(motivo or '').split())[:300]

    def op():
        if reservas.es_postgres(db):
            db.execute('SELECT id FROM citas WHERE id=? FOR UPDATE', (cita_id,))
        c = db.execute('SELECT estado FROM citas WHERE id=?', (cita_id,)).fetchone()
        if not completo(db) or not c or reservas.normalizar(c['estado']) != 'completada' or not motivo or \
                PR.obtener(db, pid) is None or acuerdos.cierre_pendiente(db, cita_id):
            raise RecurrenciaInvalida('acreditar')
        db.execute('INSERT INTO visita_acreditaciones (cita_id, profesional_id, motivo, registrado_por, registrado_en) VALUES '
                   '(?, ?, ?, ?, ?) ON CONFLICT (cita_id) DO UPDATE SET profesional_id=excluded.profesional_id, '
                   'motivo=excluded.motivo, registrado_por=excluded.registrado_por, registrado_en=excluded.registrado_en',
                   (cita_id, pid, motivo, usuario, _txt(ahora)))
    return transaccion(db, op)


def visitas(db, tel, hoy):
    """Citas completadas de ese teléfono, la más reciente primero (fecha, hora y número como desempate estable)."""
    filas = []
    for f in db.execute("SELECT * FROM citas WHERE tel=? AND estado='completada'", (tel,)).fetchall():
        c = dict(f)
        d = reservas.leer_fecha(c['fecha'])
        if d and d <= hoy:
            filas.append(dict(c, dia=d))
    return sorted(filas, key=lambda c: (c['dia'], c['hora'] or '', c['id']), reverse=True)


def abiertas(db, tel):
    from clientes import ABIERTAS
    return [dict(f) for f in db.execute('SELECT * FROM citas WHERE tel=?', (tel,)).fetchall()
            if reservas.normalizar(f['estado']) in ABIERTAS]


def identidad_ambigua(db, cuenta):
    """Visitas del mismo número con nombres de pila distintos: no se comparte estilo ni se prepara contacto solo."""
    from sugerencias import normalizar
    nombres = {(normalizar(f[0]).split() or [''])[0] for f in db.execute(
        "SELECT nombre FROM citas WHERE tel=? AND estado='completada'", (cuenta['tel'],)).fetchall()}
    nombres.add((normalizar(cuenta.get('nombre') or '').split() or [''])[0])
    return len(nombres - {''}) > 1


def fuente(db, cuenta, ahora, cita_id=None):
    """Qué se repite. `cita_id`: ESA visita; sin él, la ÚLTIMA. None si no hay o si esa visita no tiene constancia de cierre
    (no se recurre a una más antigua para saltarse una revisión pendiente; repetir otra es decisión del cliente).
    Separa a quien prestó el servicio del favorito guardado y dice qué falta por elegir."""
    import clientes
    import fidelizacion
    import profesionales as PR
    import sugerencias
    import web
    vs = visitas(db, cuenta['tel'], ahora.date())
    v = next((c for c in vs if c['id'] == cita_id), None) if cita_id is not None else vs[0] if vs else None
    if v is None or not cierre_valido(db, v):
        return None
    corto = PR.servicio_corto(v['servicio'])
    servicio, precio = next(((x, p) for x, n, p in crm.SERVICIOS if x == v['servicio'] or n == corto), (None, None))
    guardado = sugerencias.sector_de_cita(db, v['id'])
    sector = sugerencias.sector(db, guardado['sector_id']) if guardado else None
    pres = quien_atendio(db, v['id'])
    publicos = {p['profesional_id']: p for p in web.publicos(db)}
    if servicio and pres and pres['profesional_id'] in publicos:
        import niveles
        precio = niveles.precio(db, servicio, pres['profesional_id'])
    fav = (fidelizacion.preferencias(db, cuenta['tel']) or {}).get('profesional_favorito_id')
    d = direccion(db, cuenta['id'])
    return {'cita_id': v['id'], 'fecha': v['dia'].isoformat(), 'hora': v['hora'], 'servicio': servicio, 'servicio_txt': corto,
            'precio': precio, 'precio_antes': v['precio'], 'sector': sector,
            'sector_falta': None if sector else 'cerrado' if guardado else 'desconocido',
            'prestador_id': pres['profesional_id'] if pres else None,
            'profesional': publicos.get(pres['profesional_id']) if pres else None,
            'ausente': clientes._nombre_publico(db, PR.obtener(db, pres['profesional_id']))
            if pres and pres['profesional_id'] not in publicos else None,
            'favorito': publicos.get(fav) if fav and (not pres or fav != pres['profesional_id']) else None,
            'direccion': d['direccion'] if d and sector and d['sector_id'] == sector['id'] else None}


def horas_cercanas(db, servicio, sector, pid, ahora, desde, hora_habitual, cuantas=3, dias=14):
    """Dos o tres horas REALES del primer día con hueco desde `desde`, cerca de la hora habitual. Lectura pura: la misma
    regla de disponibilidad de la reserva normal y ninguna retención."""
    import web

    def lejos(h):
        a, b = (int(x[:2]) * 60 + int(x[3:5]) for x in (h, hora_habitual or '10:00'))
        return abs(a - b), a
    for i in range(dias):
        f = (desde + timedelta(days=i)).isoformat()
        hs = web.horas_libres(db, f, servicio, str(sector['zona_id']), ahora, pid)
        if hs:
            return {'fecha': f, 'horas': sorted(sorted(hs, key=lejos)[:cuantas])}
    return None


def tarjeta(db, cuenta, ahora, cita_id=None, sector_id=None):
    """Todo lo que muestra «Repite tu corte»: fuente, quién, horas reales y si el camino de dos acciones es posible."""
    import sugerencias
    f = fuente(db, cuenta, ahora, cita_id)
    if f is None or f['servicio'] is None:
        return None
    elegido, propio = sugerencias.sector(db, sector_id) if sector_id else None, f['sector']
    if elegido:
        d = direccion(db, cuenta['id'])
        f.update(sector=elegido, sector_falta=None,
                 direccion=d['direccion'] if d and d['sector_id'] == elegido['id'] else None)
    pref = retorno(db, cuenta['id'])
    sug = sugerida(pref, f) if pref and pref['dias'] else None
    desde = max(ahora.date(), sug or ahora.date())
    f.update(sugerida=sug.isoformat() if sug else None, horas=None, opcion_favorito=None, desde=desde.isoformat())
    if f['sector']:
        quien = f['profesional']
        if quien:
            f['horas'] = horas_cercanas(db, f['servicio'], f['sector'], quien['profesional_id'], ahora, desde, f['hora'])
        if f['favorito']:
            f['opcion_favorito'] = horas_cercanas(db, f['servicio'], f['sector'], f['favorito']['profesional_id'], ahora, desde,
                                                  f['hora'], 1)
        if not quien and not f['favorito']:
            f['horas'] = horas_cercanas(db, f['servicio'], f['sector'], None, ahora, desde, f['hora'])
    f['causas'] = [c for c, si in (('sector', not propio or bool(elegido) and elegido['id'] != propio['id']), ('direccion', not f['direccion']),
                                   ('profesional', not f['profesional']), ('nombre', not cuenta.get('nombre')),
                                   ('disponibilidad', bool(f['sector']) and not f['horas'])) if si]
    return f


# ── Dirección autorizada ─────────────────────────────────────

def direccion(db, cuenta_id):
    if not disponible(db):
        return None
    f = db.execute('SELECT * FROM cuenta_direcciones WHERE cuenta_id=?', (cuenta_id,)).fetchone()
    return dict(f) if f else None


def guardar_direccion(db, cuenta_id, texto, sector_id, ahora):
    """DENTRO de la transacción de la solicitud y solo si la persona marcó que quiere guardarla."""
    db.execute('INSERT INTO cuenta_direcciones (cuenta_id, direccion, sector_id, actualizado_en) VALUES (?, ?, ?, ?) '
               'ON CONFLICT (cuenta_id) DO UPDATE SET direccion=excluded.direccion, sector_id=excluded.sector_id, '
               'actualizado_en=excluded.actualizado_en', (cuenta_id, texto[:300], sector_id, _txt(ahora)))
    evento(db, cuenta_id, 'direccion_guardada', ahora)


def borrar_direccion(db, cuenta_id, ahora):
    """La quita de la cuenta y retira también el permiso de sugerir la del perfil en el panel. Las citas conservan la suya."""
    def op():
        if completo(db):
            db.execute('DELETE FROM perfil_direcciones WHERE tel=(SELECT tel FROM cuentas_cliente WHERE id=?)', (cuenta_id,))
        if db.execute('DELETE FROM cuenta_direcciones WHERE cuenta_id=?', (cuenta_id,)).rowcount:
            evento(db, cuenta_id, 'direccion_borrada', ahora)
    return transaccion(db, op)


# ── Intentos de repetición ───────────────────────────────────
# `elegible` y `causas_inicio` se fijan al empezar y no cambian. `pasos` reúne lo que hizo falta después. `*_ini` y `*_fin` son la
# primera selección y la que acabó en solicitud. Nunca se guarda la dirección, el estilo ni texto libre.

def intento(db, cuenta_id, clave):
    f = db.execute('SELECT * FROM repeticion_intentos WHERE clave=? AND cuenta_id=?', (str(clave or '')[:60], cuenta_id)).fetchone()
    return dict(f) if f else None


def iniciar(db, cuenta, f, ahora, *, fecha='', hora='', profesional_id=None, causas=()):
    """Primera acción (POST). Un intento abierto del mismo día y la misma visita se reutiliza: recargar no infla la medida."""
    def op():
        if reservas.es_postgres(db):
            db.execute('SELECT id FROM cuentas_cliente WHERE id=? FOR UPDATE', (cuenta['id'],))
        previo = db.execute('SELECT clave, causas FROM repeticion_intentos WHERE cuenta_id=? AND origen_cita_id=? AND cita_id IS NULL '
                            'AND iniciado_en>=? ORDER BY iniciado_en DESC', (cuenta['id'], f['cita_id'],
                                                                             ahora.date().isoformat())).fetchone()
        sector_id = f['sector']['id'] if f['sector'] else None
        todas = sorted(set(causas) | set(f['causas']))
        if previo:
            m = medida(db, previo[0])
            nuevas = set(todas) - set((m['causas_inicio'] if m else previo[1]).split(','))
            if m and (fecha, hora, sector_id, profesional_id) != (m['fecha_ini'], m['hora_ini'], m['sector_ini'], m['profesional_ini']):
                nuevas.add('nueva_seleccion')                          # volvió atrás y eligió otra cosa; recargar no cuenta
            db.execute('UPDATE repeticion_intentos SET fecha=?, hora=?, sector_id=?, profesional_id=? WHERE clave=?',
                       (fecha, hora, sector_id, profesional_id, previo[0]))
            anotar(db, previo[0], *nuevas)
            return previo[0]
        clave = secrets.token_urlsafe(18)
        db.execute('INSERT INTO repeticion_intentos (clave, cuenta_id, origen_cita_id, servicio, fecha, hora, sector_id, '
                   'profesional_id, elegible, causas, iniciado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                   (clave, cuenta['id'], f['cita_id'], f['servicio'], fecha, hora, sector_id, profesional_id,
                    int(not todas), ','.join(todas), _txt(ahora)))
        db.execute('INSERT INTO repeticion_medida (clave, causas_inicio, fecha_ini, hora_ini, sector_ini, profesional_ini) '
                   'VALUES (?, ?, ?, ?, ?, ?)', (clave, ','.join(todas), fecha, hora, sector_id, profesional_id))
        return clave
    return transaccion(db, op)


def medida(db, clave):
    f = db.execute('SELECT * FROM repeticion_medida WHERE clave=?', (clave,)).fetchone() if completo(db) else None
    return dict(f) if f else None


def anotar(db, clave, *causas):
    """DENTRO de una transacción: añade el motivo de un paso posterior al inicio (código corto, sin texto libre)."""
    if not set(causas) - {''}:
        return
    bloqueo = ' FOR UPDATE' if reservas.es_postgres(db) else ''
    for tabla, col in (('repeticion_intentos', 'causas'), ('repeticion_medida', 'pasos')):
        f = db.execute(f'SELECT {col} FROM {tabla} WHERE clave=?{bloqueo}', (clave,)).fetchone()
        if f:
            db.execute(f'UPDATE {tabla} SET {col}=? WHERE clave=?', (','.join(sorted({*f[0].split(','), *causas} - {''})), clave))


def vinculo(db, cuenta, clave, servicio, ahora):
    """La clave si la reserva normal puede cerrar ese intento: viene en la propia ruta («Ver otros horarios»), es de esta cuenta,
    del mismo servicio, de hoy y sigue abierto. Nunca se guarda en la sesión: otra pestaña no hereda el recorrido."""
    it = intento(db, cuenta['id'], clave) if clave and cuenta else None
    return it['clave'] if it and not it['cita_id'] and it['servicio'] == servicio and \
        it['iniciado_en'][:10] == ahora.date().isoformat() else None


def completar(db, clave, cuenta_id, cita_id, ahora, pid=None, pasos=()):
    """DENTRO de la transacción de la reserva. False si ese intento ya creó una cita: quien llama revierte la suya.
    `pid`: a quién pidió el cliente (None = primera opción). El resultado se guarda aparte de la selección inicial."""
    import sugerencias
    if db.execute('UPDATE repeticion_intentos SET cita_id=?, completado_en=? WHERE clave=? AND cuenta_id=? AND cita_id IS NULL',
                  (cita_id, _txt(ahora), clave, cuenta_id)).rowcount != 1:
        return False
    if completo(db):
        c = db.execute('SELECT fecha, hora FROM citas WHERE id=?', (cita_id,)).fetchone()
        s = sugerencias.sector_de_cita(db, cita_id)
        db.execute('UPDATE repeticion_medida SET fecha_fin=?, hora_fin=?, sector_fin=?, profesional_fin=? WHERE clave=?',
                   (c['fecha'], c['hora'], s['sector_id'] if s else None, pid, clave))
        anotar(db, clave, *pasos)
    return True


def origen_de(db, cita_id):
    if not disponible(db):
        return None
    f = db.execute('SELECT origen_cita_id FROM repeticion_intentos WHERE cita_id=?', (cita_id,)).fetchone()
    return f[0] if f else None


# ── Frecuencia y permiso ─────────────────────────────────────

def retorno(db, cuenta_id):
    if not disponible(db):
        return None
    f = db.execute('SELECT * FROM cuenta_retorno WHERE cuenta_id=?', (cuenta_id,)).fetchone()
    return dict(f) if f else None


def sugerida(pref, f):
    return date.fromisoformat(f['fecha']) + timedelta(days=pref['dias'])


def guardar_retorno(db, cuenta, dias, aviso, version, ahora, pospuesto=None):
    """Guarda la decisión completa. `version` es la que vio la persona: una pestaña vieja no restaura un permiso retirado."""
    if not activo(db):
        raise RecurrenciaInvalida('no_disponible')
    dias = int(dias) if str(dias or '').isdigit() else None
    if dias is not None and dias not in FRECUENCIAS:
        raise RecurrenciaInvalida('frecuencia')
    p = reservas.leer_fecha(pospuesto) if pospuesto else None
    if pospuesto and (p is None or not 1 <= (p - ahora.date()).days <= 366):
        raise RecurrenciaInvalida('fecha')
    return _fijar(db, cuenta, dias, bool(aviso and dias), p.isoformat() if p and dias else None, version, ahora)


def retirar_aviso(db, cuenta, ahora):
    """Siempre disponible, también con la función apagada. No pide versión: retirar un permiso nunca es un conflicto."""
    p = retorno(db, cuenta['id'])
    if p and p['aviso']:
        _fijar(db, cuenta, p['dias'], False, p['pospuesto_hasta'], None, ahora)


def _fijar(db, cuenta, dias, aviso, pospuesto, version, ahora):
    def op():
        antes = retorno(db, cuenta['id'])
        if version is not None and str(version) != str(antes['version'] if antes else 0):
            raise RecurrenciaInvalida('version')
        datos = (dias, int(aviso), pospuesto, _txt(ahora), cuenta['id'])
        if antes:
            n = db.execute('UPDATE cuenta_retorno SET dias=?, aviso=?, pospuesto_hasta=?, actualizado_en=?, version=version+1 '
                           'WHERE cuenta_id=?' + (' AND version=?' if version is not None else ''),
                           datos + ((antes['version'],) if version is not None else ())).rowcount
        else:
            n = db.execute('INSERT INTO cuenta_retorno (dias, aviso, pospuesto_hasta, actualizado_en, cuenta_id, version) '
                           'VALUES (?, ?, ?, ?, ?, 1) ON CONFLICT (cuenta_id) DO NOTHING', datos).rowcount
        if n != 1:
            raise RecurrenciaInvalida('version')
        if bool(antes and antes['aviso']) != aviso:
            evento(db, cuenta['id'], 'aviso_permitido' if aviso else 'aviso_retirado', ahora)
        db.execute("UPDATE avisos SET estado='invalidado', invalidado_en=? WHERE estado='pendiente' AND id IN "
                   '(SELECT aviso_id FROM retorno_ciclos WHERE cuenta_id=?)', (_txt(ahora), cuenta['id']))
    return transaccion(db, op)


# ── Recordatorio de regreso (simulado) ───────────────────────

def fechas(ultima, dias):
    """(primer día de aviso, fecha sugerida) en días naturales de Panamá. Nunca se suman horas a una medianoche."""
    s = ultima + timedelta(days=dias)
    return s - timedelta(days=config.RETORNO_ANTELACION_DIAS), s


def evaluar(db, cuenta, ahora, pref=None, ignorar_aviso=None):
    """(motivo, visita de referencia | None). Única regla para preparar, revalidar y contar omitidos."""
    import fidelizacion
    import seguimiento
    pref = pref or retorno(db, cuenta['id'])
    if not pref or not pref['dias']:
        return 'sin_frecuencia', None
    if not pref['aviso']:
        return 'sin_permiso', None
    tel, hoy = cuenta['tel'], ahora.date()
    if tel in fidelizacion.no_contactar(db):
        return 'no_contactar', None
    if not seguimiento.tel_valido(tel):
        return 'canal', None
    if identidad_ambigua(db, cuenta):
        return 'identidad', None
    vs = visitas(db, tel, hoy)
    if not vs:
        return 'sin_visita', None
    v = vs[0]
    for c in abiertas(db, tel):
        d = reservas.leer_fecha(c['fecha'])
        if d is None or d >= v['dia']:
            return 'abierta', v
    if not cierre_valido(db, v):
        return 'sin_cierre', v
    if dbmod.tiene_tabla(db, 'casos_soporte') and db.execute(
            "SELECT 1 FROM casos_soporte s JOIN citas c ON c.id=s.cita_id WHERE c.tel=? AND s.estado<>'resuelto'", (tel,)).fetchone():
        return 'soporte', v
    general = db.execute('SELECT pospuesto_hasta FROM contacto_preferencias WHERE tel=?', (tel,)).fetchone()
    if any(p and p > hoy.isoformat() for p in (pref['pospuesto_hasta'], general and general[0])):
        return 'pospuesto', v
    ref = v['dia'].isoformat()
    if db.execute("SELECT 1 FROM seguimientos WHERE tel=? AND ciclo=? AND estado='enviado'", (tel, ref)).fetchone():
        return 'contactado', v
    previo = db.execute('SELECT a.id, a.estado FROM retorno_ciclos r LEFT JOIN avisos a ON a.id=r.aviso_id WHERE r.tel=? AND '
                        'r.ref_fecha=?', (tel, ref)).fetchone()
    if previo and previo['id'] != ignorar_aviso and previo['estado'] != 'invalidado':
        return 'ya_avisado', v
    inicio, fin = fechas(v['dia'], pref['dias'])
    if hoy < inicio:
        return 'antes', v
    if hoy > fin:
        return 'vencida', v
    if not config.RETORNO_HORA_INICIO <= ahora.hour < config.RETORNO_HORA_FIN:
        return 'horario', v
    return 'elegible', v


def _cuentas_con_aviso(db):
    return [dict(f) for f in db.execute('SELECT c.id, c.tel, c.nombre FROM cuentas_cliente c JOIN cuenta_retorno r ON '
                                        'r.cuenta_id=c.id WHERE r.aviso=1 ORDER BY c.id').fetchall()]


def preparar(db, ahora):
    """DENTRO de la transacción del ciclo automático. Devuelve cuántos recordatorios nuevos quedaron en la cola simulada.
    La fila (teléfono, visita) es la clave única: dos ciclos a la vez, un reinicio o un reintento dejan uno solo."""
    import avisos_cola
    if not activo(db):
        return 0
    n = 0
    for c in _cuentas_con_aviso(db):
        if reservas.es_postgres(db):                                 # el mismo cliente, un proceso a la vez
            db.execute('SELECT cuenta_id FROM cuenta_retorno WHERE cuenta_id=? FOR UPDATE', (c['id'],))
        pref = retorno(db, c['id'])
        motivo, v = evaluar(db, c, ahora, pref)
        if motivo != 'elegible':
            continue
        ref = v['dia'].isoformat()
        previo = db.execute('SELECT vuelta FROM retorno_ciclos WHERE tel=? AND ref_fecha=?', (c['tel'], ref)).fetchone()
        vuelta = previo[0] + 1 if previo else 1
        if previo:
            ok = db.execute('UPDATE retorno_ciclos SET vuelta=?, pref_version=?, preparado_en=?, cuenta_id=? WHERE tel=? AND '
                            'ref_fecha=? AND vuelta=?', (vuelta, pref['version'], _txt(ahora), c['id'], c['tel'], ref,
                                                         previo[0])).rowcount
        else:
            ok = db.execute('INSERT INTO retorno_ciclos (tel, ref_fecha, cuenta_id, pref_version, vuelta, preparado_en) '
                            'VALUES (?, ?, ?, ?, 1, ?) ON CONFLICT (tel, ref_fecha) DO NOTHING',
                            (c['tel'], ref, c['id'], pref['version'], _txt(ahora))).rowcount
        if not ok:
            continue
        detalle = f"cuenta {c['id']} · visita {ref} · {vuelta}"
        if avisos_cola.encolar(db, 'recordatorio_retorno', None, ahora, detalle=detalle):
            a = db.execute("SELECT id FROM avisos WHERE evento='recordatorio_retorno' AND clave LIKE ?",
                           (f'%|{detalle}|cliente|%',)).fetchone()
            db.execute('UPDATE retorno_ciclos SET aviso_id=? WHERE tel=? AND ref_fecha=?', (a[0], c['tel'], ref))
            n += 1
    return n


def aviso_vigente(db, aviso, ahora):
    """Justo antes de simular la entrega: mismo permiso, misma versión de preferencias y sigue tocando."""
    if not activo(db):
        return False
    r = db.execute('SELECT * FROM retorno_ciclos WHERE aviso_id=?', (aviso['id'],)).fetchone()
    if r is None:
        return False
    if reservas.es_postgres(db):
        db.execute('SELECT cuenta_id FROM cuenta_retorno WHERE cuenta_id=? FOR UPDATE', (r['cuenta_id'],))
    pref = retorno(db, r['cuenta_id'])
    f = db.execute('SELECT id, tel, nombre FROM cuentas_cliente WHERE id=?', (r['cuenta_id'],)).fetchone()
    if not f or not pref or pref['version'] != r['pref_version']:
        return False
    motivo, v = evaluar(db, dict(f), ahora, pref, ignorar_aviso=aviso['id'])
    return motivo == 'elegible' and v['dia'].isoformat() == r['ref_fecha']


def para_seguimiento(db):
    """{teléfono: {'dias', 'avisadas'}} para que la lista general de 35 días respete la frecuencia elegida y no repita el
    contacto. Vacío si la función está apagada."""
    if not activo(db):
        return {}
    res = {f['tel']: {'dias': f['dias'], 'avisadas': set()} for f in db.execute(
        'SELECT c.tel, r.dias FROM cuenta_retorno r JOIN cuentas_cliente c ON c.id=r.cuenta_id').fetchall()}
    for f in db.execute("SELECT r.tel, r.ref_fecha FROM retorno_ciclos r JOIN avisos a ON a.id=r.aviso_id WHERE "
                        "a.estado<>'invalidado'").fetchall():
        res.setdefault(f[0], {'dias': None, 'avisadas': set()})['avisadas'].add(f[1])
    return res


def exclusion(datos, tel, ultima, hoy):
    """Motivo por el que el seguimiento general NO debe contactar todavía a esta persona (o None)."""
    r = datos.get(tel)
    if not r or not ultima:
        return None
    if ultima.isoformat() in r['avisadas']:
        return 'retorno_avisado'
    return 'retorno_propio' if r['dias'] and (hoy - ultima).days <= r['dias'] else None


def resumen_avisos(db, ahora):
    """Para el panel: elegibles, omitidos por motivo y estado de los ya preparados."""
    omitidos = {}
    for f in db.execute('SELECT c.id, c.tel, c.nombre FROM cuentas_cliente c JOIN cuenta_retorno r ON r.cuenta_id=c.id').fetchall():
        m, _ = evaluar(db, dict(f), ahora)
        omitidos[m] = omitidos.get(m, 0) + 1
    estados = {f[0]: f[1] for f in db.execute("SELECT estado, COUNT(*) FROM avisos WHERE evento='recordatorio_retorno' "
                                              'GROUP BY estado').fetchall()}
    return {'elegibles': omitidos.pop('elegible', 0), 'omitidos': omitidos, 'preparados': sum(estados.values()),
            'pendientes': estados.get('pendiente', 0), 'simulados': estados.get('simulado', 0),
            'invalidados': estados.get('invalidado', 0)}
