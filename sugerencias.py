"""
UX-03 · Sector del cliente, sugerencia de profesional y elección bilateral (migración 0022 + agenda múltiple).

· El cliente elige un sector REVISADO de una lista; nunca se deduce cobertura ni recargo de lo que escribe.
· Una sola regla (`agenda.recomendar` + estos filtros) decide las horas, la sugerencia y la reserva: así lo que se
  muestra es lo que se puede pedir.
· Elegible: ficha pública visible, cobertura EXPLÍCITA de la zona, aptitud vigente, hora viable y sin pausa por saldo.
· Minutos: matriz direccional de Jesús, incluida su diagonal (tiempo medido dentro de una misma zona). Un dato que
  falta es «sin dato», nunca 0. No hay GPS ni tráfico en vivo.
· Al cliente no se le dicen minutos, carga, punto de salida ni saldos: solo el motivo general.
· El profesional acepta o declina cada solicitud. Declinar o dejar vencer no tiene penalización: libera su hora y esa
  persona no vuelve a sugerirse para esa misma cita y hora.
"""

import hashlib
import json
import os
import re
import secrets
import statistics
import unicodedata
from datetime import datetime, timedelta

import config
import db as dbmod
import reservas

TIPOS = {'barrio': 'Barrio', 'sector': 'Sector', 'corregimiento': 'Corregimiento'}
VENCIDA = 'Venció el plazo de respuesta'
CAMBIO_CLIENTE = 'El cliente eligió otra persona'
MENSAJES = {
    'sin_migracion': 'La elección por sector necesita la migración 0022 y el piloto UX-03.',
    'nombre': 'Escribe el nombre del sector (al menos 2 letras).',
    'tipo': 'Elige barrio, sector o corregimiento.',
    'zona': 'Elige una zona activa.',
    'homonimo': 'Ya hay un sector con ese nombre: los dos necesitan una referencia que los distinga.',
    'repetido': 'Ese sector ya existe con la misma referencia.',
    'fecha': 'Elige una fecha entre hoy y los próximos 60 días.',
    'no_disponible': 'Esa persona ya no está disponible a esa hora. Elige otra opción.',
    'en_espera': 'Ya hay una solicitud en curso para tu cita. Espera la respuesta o escríbenos.',
    'condiciones': 'Las condiciones de tu cita cambiaron. Revísalas y vuelve a elegir.',
    'estado': 'Esta cita ya no admite cambios desde aquí.',
}
RAZON_CERCA, RAZON_ZONA = 'Menor traslado estimado hasta tu zona', 'Disponible en tu zona'


class SugerenciaInvalida(Exception):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(MENSAJES.get(codigo, codigo))


def activo(db):
    import agenda
    import saldos
    return saldos.activo(db) and agenda.multiple(db)


def _exigir(db):
    if not activo(db):
        raise SugerenciaInvalida('sin_migracion')


def _txt(ahora):
    return ahora.isoformat(timespec='seconds')


def _transaccion(db, fn):
    import saldos
    _exigir(db)
    dbmod.iniciar_transaccion(db)
    try:
        saldos.bloquear(db)
        r = fn()
        db.commit()
        return r
    except Exception:
        db.rollback()
        raise


# ── Sectores ─────────────────────────────────────────────────

def normalizar(texto):
    t = unicodedata.normalize('NFD', (texto or '').lower())
    t = ''.join(ch for ch in t if unicodedata.category(ch) != 'Mn')
    return ' '.join(re.sub(r'[^a-z0-9ñ ]+', ' ', t).split())


def etiqueta(s):
    return f"{s['nombre']} · {s['referencia']}" if s.get('referencia') else s['nombre']


def sectores(db, todos=False):
    """Sectores revisados y activos cuya zona también lo está."""
    if not activo(db):
        return []
    filas = db.execute('SELECT s.*, z.nombre AS zona, z.recargo_centavos, z.activa AS zona_activa FROM zona_sectores s '
                       'JOIN zonas z ON z.id=s.zona_id ORDER BY s.nombre_norm, s.referencia').fetchall()
    return [dict(f, etiqueta=etiqueta(dict(f)), tipo_txt=TIPOS[f['tipo']]) for f in map(dict, filas)
            if todos or (f['activo'] and f['zona_activa'])]


def sector(db, sector_id):
    if not str(sector_id or '').isdigit():
        return None
    return next((s for s in sectores(db) if s['id'] == int(sector_id)), None)


def sector_de_cita(db, cita_id):
    """Sector que el cliente eligió (0023). None en citas anteriores: queda desconocido, nunca se deduce."""
    if not dbmod.tiene_tabla(db, 'cita_sectores'):
        return None
    f = db.execute('SELECT * FROM cita_sectores WHERE cita_id=?', (cita_id,)).fetchone()
    return dict(f) if f else None


def registrar_sector(db, cita_id, sec, ahora):
    """DENTRO de la transacción de la reserva: referencia estable del sector y zona efectiva al solicitar."""
    if dbmod.tiene_tabla(db, 'cita_sectores'):
        db.execute('INSERT INTO cita_sectores (cita_id, sector_id, etiqueta, zona_id, registrado_en) VALUES (?, ?, ?, ?, ?)',
                   (cita_id, sec['id'], sec['etiqueta'], sec['zona_id'], _txt(ahora)))


def consultar_cobertura(db, sector_id, servicio, clave, ahora):
    """Demanda sin cobertura, agregada y sin datos personales. No crea cita, no reserva hora ni avisa a profesionales."""
    if not activo(db) or not dbmod.tiene_tabla(db, 'consultas_cobertura'):
        return False
    s = next((x for x in sectores(db, todos=True) if str(x['id']) == str(sector_id)), None)
    motivo = 'desconocido' if s is None else 'sin_persona' if s['activo'] and s['zona_activa'] else 'cerrado'
    clave = hashlib.sha256(f"{clave}|{ahora.date()}|{s['id'] if s else '-'}".encode()).hexdigest()[:32]
    return _transaccion(db, lambda: db.execute(
        'INSERT INTO consultas_cobertura (dia, sector_id, motivo, servicio, clave, creado_en) VALUES (?, ?, ?, ?, ?, ?) '
        'ON CONFLICT (clave) DO NOTHING', (ahora.date().isoformat(), s['id'] if s else None, motivo,
                                           (servicio or '').split(' — ')[0][:40], clave, _txt(ahora))).rowcount == 1)


def cobertura_admin(db):
    """Sectores con sus tres estados separados: conocido (está en el catálogo), abierto (el cliente puede pedirlo) y
    cubierto (cuántas personas habilitadas declararon esa zona)."""
    import agenda
    import profesionales as PR
    if not activo(db):
        return []
    zonas_por = [agenda.zonas_de(db, p['id']) for p in PR.listar(db) if p['estado'] == 'habilitado' and p['rol'] != 'titular']
    return [dict(s, abierto=bool(s['activo'] and s['zona_activa']), cubren=sum(s['zona_id'] in z for z in zonas_por))
            for s in sectores(db, todos=True)]


def guardar_sector(db, nombre, tipo, referencia, zona_id, usuario, ahora, sector_id=None, activo_=True):
    import agenda
    nombre, referencia = ' '.join((nombre or '').split())[:60], ' '.join((referencia or '').split())[:60]
    norma = normalizar(nombre)
    if len(norma) < 2:
        raise SugerenciaInvalida('nombre')
    if tipo not in TIPOS:
        raise SugerenciaInvalida('tipo')

    def op():
        z = agenda.zona(db, zona_id)
        if z is None or not z['activa']:
            raise SugerenciaInvalida('zona')
        otros = [dict(f) for f in db.execute('SELECT id, referencia FROM zona_sectores WHERE nombre_norm=? AND id<>?',
                                             (norma, int(sector_id or 0))).fetchall()]
        if otros and (not referencia or any(not o['referencia'] for o in otros)):
            raise SugerenciaInvalida('homonimo')
        if any(normalizar(o['referencia']) == normalizar(referencia) for o in otros):
            raise SugerenciaInvalida('repetido')
        datos = (nombre, norma, tipo, referencia, z['id'], 1 if activo_ else 0, usuario, _txt(ahora))
        if sector_id:
            db.execute('UPDATE zona_sectores SET nombre=?, nombre_norm=?, tipo=?, referencia=?, zona_id=?, activo=?, '
                       'revisado_por=?, revisado_en=? WHERE id=?', (*datos, int(sector_id)))
            return int(sector_id)
        return db.execute('INSERT INTO zona_sectores (nombre, nombre_norm, tipo, referencia, zona_id, activo, revisado_por, '
                          'revisado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?)', datos).lastrowid
    return _transaccion(db, op)


def cartografia(db):
    """{id de sector: [anillos]} de un archivo LOCAL verificado, o None. Sin él no existe el botón de ubicación: nunca
    se simula una detección. El cálculo se hace en el teléfono; las coordenadas no se envían al servidor.
    Formato: {"verificada": true, "fuente": "...", "sectores": {"<nombre norm>|<referencia norm>": [[[lon, lat], …]]}}"""
    ruta = getattr(config, 'CARTOGRAFIA_SECTORES', '')
    if not ruta or not os.path.isfile(ruta) or not activo(db):
        return None
    try:
        with open(ruta, encoding='utf-8') as fh:
            datos = json.load(fh)
        if datos.get('verificada') is not True or not str(datos.get('fuente') or '').strip():
            return None
        por_clave = {f"{s['nombre_norm']}|{normalizar(s['referencia'])}": s['id'] for s in sectores(db)}
        res = {}
        for clave, anillos in datos['sectores'].items():
            if clave in por_clave and anillos and all(len(a) >= 3 for a in anillos):
                res[por_clave[clave]] = [[[float(x), float(y)] for x, y in a] for a in anillos]
        return res or None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


# ── Punto de salida (lo confirma el profesional; nunca su residencia) ──

def fijar_salida(db, pid, fecha, zona_id, actor, ahora, tipo='turno'):
    """Zona desde la que sale ese día ('turno') o donde dice estar ahora ('actual', caduca). zona_id vacío = quitar."""
    import agenda
    f = ahora.date() if tipo == 'actual' else reservas.leer_fecha(fecha)
    if tipo not in ('turno', 'actual') or f is None or not ahora.date() <= f <= ahora.date() + timedelta(days=60):
        raise SugerenciaInvalida('fecha')

    def op():
        db.execute('DELETE FROM turno_salidas WHERE profesional_id=? AND fecha=? AND tipo=?', (pid, f.isoformat(), tipo))
        if not zona_id:
            return False
        z = agenda.zona(db, zona_id)
        if z is None or not z['activa']:
            raise SugerenciaInvalida('zona')
        db.execute('INSERT INTO turno_salidas (profesional_id, fecha, tipo, zona_id, confirmada_por, confirmada_en) '
                   'VALUES (?, ?, ?, ?, ?, ?)', (pid, f.isoformat(), tipo, z['id'], actor, _txt(ahora)))
        return True
    return _transaccion(db, op)


def salidas(db, pid, ahora):
    if not activo(db):
        return []
    return [dict(f) for f in db.execute(
        'SELECT s.*, z.nombre AS zona FROM turno_salidas s JOIN zonas z ON z.id=s.zona_id WHERE s.profesional_id=? AND '
        's.fecha>=? ORDER BY s.fecha, s.tipo', (pid, ahora.date().isoformat())).fetchall()]


def salida_de(db, pid, fecha, inicio_min, ahora):
    """(zona_id, origen, minuto desde el que puede salir | None) cuando no hay una cita anterior cercana."""
    if ahora is not None and fecha == ahora.date().isoformat():
        minuto = ahora.hour * 60 + ahora.minute
        f = db.execute("SELECT * FROM turno_salidas WHERE profesional_id=? AND fecha=? AND tipo='actual'", (pid, fecha)).fetchone()
        if f and inicio_min - minuto <= config.UBICACION_RECIENTE_MIN * 2 and \
                ahora - datetime.fromisoformat(f['confirmada_en']) <= timedelta(minutes=config.UBICACION_RECIENTE_MIN):
            return f['zona_id'], 'ubicacion_consentida', minuto
    f = db.execute("SELECT zona_id FROM turno_salidas WHERE profesional_id=? AND fecha=? AND tipo='turno'", (pid, fecha)).fetchone()
    return (f[0], 'zona_de_salida', None) if f else (None, None, None)


# ── Opciones para una cita ───────────────────────────────────

def excluidos(db, cita):
    """Quienes ya declinaron (o dejaron vencer) ESTA cita en ESTA fecha y hora: no se insiste."""
    if not cita.get('id'):
        return set()
    clave = [reservas.normalizar_fecha(cita['fecha']) or cita['fecha'], cita['hora']]
    res = set()
    for f in db.execute("SELECT p.profesional_id, p.estado, p.motivo, v.condiciones FROM propuestas p LEFT JOIN "
                        "propuesta_ventanas v ON v.propuesta_id=p.id WHERE p.cita_id=? AND p.estado IN "
                        "('rechazada', 'retirada')", (cita['id'],)).fetchall():
        if f['condiciones'] and f['condiciones'].split('|')[:2] != clave:
            continue                                                   # era para otra fecha u hora
        res.add(f['profesional_id'])
    return res


def etiqueta_de(db, sector_id):
    """Nombre del sector aunque ahora esté cerrado."""
    return next((s['etiqueta'] for s in sectores(db, todos=True) if s['id'] == sector_id), 'otro sector')


def filtrar(db, cita, filas, publico=True):
    """Filtros del piloto sobre los candidatos viables de la agenda (una sola regla para todos los caminos)."""
    import agenda
    import saldos
    import web
    visibles = {p['profesional_id'] for p in web._visibles(db)} if publico else None
    en_pausa, fuera = saldos.pausados(db), excluidos(db, cita)
    res = []
    for f in filas:
        pid = f['profesional_id']
        if pid in en_pausa or pid in fuera or (visibles is not None and (pid not in visibles or f.get('en_disputa'))):
            continue
        cubre = agenda.zonas_de(db, pid)
        if f['rol'] != 'titular' and (not cubre or (cita.get('zona_id') and cita['zona_id'] not in cubre)):
            continue                                                   # cobertura explícita, no «vacío = todas»
        res.append(f)
    import niveles
    return niveles.del_mismo_nivel(db, cita, res) if publico else res


def opciones(db, cita, ahora, preferido=None, publico=True):
    """Candidatos que se pueden ofrecer para esta cita (real o hipotética), ya ordenados."""
    import agenda
    filas = agenda.candidatos(db, cita, ahora=ahora, alternativas_=False)
    if preferido:
        filas = agenda.ordenar(db, cita, filas, preferido=int(preferido))
    return filtrar(db, cita, [f for f in filas if f['viable']], publico)


def _valoracion(db, pid):
    import web
    rs = web.resenas_de(db, pid)
    return {'n': len(rs), 'media': round(sum(r['estrellas'] for r in rs) / len(rs), 1) if rs else None}


def _publica(db, pid):
    import web
    p = next((x for x in web.publicos(db) if x['profesional_id'] == pid), None)
    return dict(slug=p['slug'], nombre=p['nombre'], especialidades=p['especialidades'], foto=p['foto'], imagen=p['foto'] or
                (p['imagenes'][0]['id'] if p['imagenes'] else None), profesional_id=pid, resenas=_valoracion(db, pid)) if p else None


def para_cliente(db, cita, ahora, favorito=None, previos=None):
    """[{slug, nombre, especialidades, imagen, reseñas, razon, sugerido, favorito}] sin minutos, carga, salida ni saldo."""
    import niveles
    ops = opciones(db, cita, ahora)
    niv, con_niveles, res = niveles.todos(db), niveles.activo(db), []
    for i, o in enumerate(ops):
        p = _publica(db, o['profesional_id'])
        cerca = i == 0 and o.get('minutos') is not None and len(ops) > 1
        razon = RAZON_CERCA if cerca else RAZON_ZONA
        if previos is not None:                                        # UX-05: una frase, y solo con datos comparables
            comparables = cerca and all(x.get('minutos') is not None for x in ops) and ops[1]['minutos'] > o['minutos']
            razon = 'Ya te atendió' if o['profesional_id'] in previos else 'Menor traslado estimado' if comparables \
                else 'Disponible en tu sector'
        res.append(dict(p, razon=razon, sugerido=i == 0,
                        favorito=favorito == o['profesional_id'],
                        nivel=niv.get(o['profesional_id'], niveles.BASE) if con_niveles else None,
                        precio=niveles.precio_lista(cita['servicio'], niv.get(o['profesional_id'], niveles.BASE))))
    return res


def hipotetica(fecha, hora, servicio, zona_id):
    import agenda
    return agenda._cita_hipotetica(fecha, hora, servicio, zona_id)


def proxima_hora(db, fecha, servicio, zona_id, pid, ahora, dias=14):
    """Próxima franja en la que ESA persona sí puede (lectura), para no sustituirla en silencio."""
    import web
    d = reservas.leer_fecha(fecha)
    for i in range(dias):
        f = (d + timedelta(days=i)).isoformat()
        hs = web.horas_libres(db, f, servicio, zona_id, ahora, pid)
        if hs:
            return {'fecha': f, 'horas': hs[:4]}
    return None


# ── Solicitud al profesional y su plazo ──────────────────────

def abrir_ventana(db, prop_id, cita, prop, ahora, origen):
    """Plazo de respuesta (configurable; en el ensayo 10 minutos), nunca más allá del inicio de la cita."""
    import profesionales as PR
    vence = ahora + timedelta(minutes=config.VENTANA_RESPUESTA_MIN)
    inicio = datetime.fromisoformat(f"{reservas.normalizar_fecha(cita['fecha'])}T{cita['hora']}:00").replace(tzinfo=ahora.tzinfo)
    db.execute('INSERT INTO propuesta_ventanas (propuesta_id, abierta_en, vence_en, condiciones, origen) VALUES (?, ?, ?, ?, ?)',
               (prop_id, _txt(ahora), _txt(min(vence, inicio)), PR.condiciones_cliente(cita, prop), origen))


def ventana(db, prop_id):
    if not dbmod.tiene_tabla(db, 'propuesta_ventanas'):
        return None
    f = db.execute('SELECT * FROM propuesta_ventanas WHERE propuesta_id=?', (prop_id,)).fetchone()
    return dict(f) if f else None


def vencida(db, prop_id, ahora):
    """El plazo pasó SIN respuesta del profesional. Si respondió a tiempo, ya no vence."""
    import profesionales as PR
    v = ventana(db, prop_id) if activo(db) else None
    return bool(v) and v['vence_en'] <= _txt(ahora) and PR.respuesta(db, prop_id) is None


def _pendientes_vencidas(db, ahora):
    return [f[0] for f in db.execute(
        "SELECT p.id FROM propuestas p JOIN propuesta_ventanas v ON v.propuesta_id=p.id WHERE p.estado='pendiente' AND "
        "v.vence_en<=? AND NOT EXISTS (SELECT 1 FROM propuesta_respuestas r WHERE r.propuesta_id=p.id) ORDER BY p.id",
        (_txt(ahora),)).fetchall()]


def cerrar_vencidas(db, ahora):
    """Se ejecuta al empezar cualquier acción (POST) o en el ciclo, nunca al leer. Devuelve cuántas solicitudes cerró."""
    if not activo(db) or not (_pendientes_vencidas(db, ahora) or _protecciones_caducadas(db, ahora)):
        return 0
    return _transaccion(db, lambda: limpiar(db, ahora, alternativa=True))


def _protecciones_caducadas(db, ahora):
    import agenda
    return db.execute("SELECT id, cita_id FROM agenda_retenciones WHERE estado='activa' AND motivo_orden=? AND expira_en<=? "
                      'ORDER BY id', (agenda.PROTEGIDA, _txt(ahora))).fetchall()


def limpiar(db, ahora, salvo=None, alternativa=False):
    """UX-04.1 · DENTRO de una transacción con el bloqueo de asignaciones: suelta lo del piloto que ya caducó. Al
    consultar se aplica la misma regla sin escribir (`agenda.retencion_vigente`). `alternativa` permite proteger unos
    minutos a otra persona; una reserva ajena en curso no lo hace, para no competir con quien está reservando."""
    import profesionales as PR
    if not activo(db):
        return 0
    n = 0
    for prop_id in _pendientes_vencidas(db, ahora):                    # releído con el bloqueo: dos cierres no se pisan
        p = PR._propuesta(db, prop_id)
        if p['cita_id'] == salvo:
            continue
        cur = db.execute("UPDATE propuestas SET estado='retirada', motivo=?, respondida_en=?, respondida_por='sistema' "
                         "WHERE id=? AND estado='pendiente'", (VENCIDA, _txt(ahora), prop_id))
        if cur.rowcount == 1:
            PR._evento(db, ahora, 'sistema', 'retirar', cita_id=p['cita_id'], profesional_id=p['profesional_id'],
                       propuesta_id=prop_id, motivo=VENCIDA)
            liberar(db, p['cita_id'], p['profesional_id'], ahora, alternativa,
                    datetime.fromisoformat(ventana(db, prop_id)['vence_en']))
            n += 1
    for r in _protecciones_caducadas(db, ahora):
        if r['cita_id'] != salvo:
            db.execute("UPDATE agenda_retenciones SET estado='caducada', resuelta_en=? WHERE id=?", (_txt(ahora), r['id']))
            db.execute('UPDATE citas SET carril=? WHERE id=?', (-r['cita_id'], r['cita_id']))
    return n


def liberar(db, cita_id, pid, ahora, alternativa=True, desde=None):
    """Suelta SOLO la hora de quien declinó o no respondió. Si hay otra opción, la protege unos minutos
    (PROTECCION_ELECCION_MIN desde que se soltó, nunca más allá del inicio) sin proponérsela a nadie. Sin otra opción,
    la capacidad queda libre en el acto y Jesús recibe un único aviso."""
    import agenda
    agenda.liberar_candidato(db, cita_id, ahora, pid)
    cur = db.execute("UPDATE agenda_retenciones SET estado='liberada', resuelta_en=? WHERE cita_id=? AND profesional_id=? "
                     "AND estado='activa'", (_txt(ahora), cita_id, pid))
    f = db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone()
    import profesionales as PR
    if not cur.rowcount or PR.es_cerrada(dict(f)) or PR.responsable(db, cita_id):
        return
    # Sin persona: carril propio y negativo, para que dos citas sin persona a la misma hora no choquen en el índice.
    db.execute('UPDATE citas SET carril=? WHERE id=?', (-cita_id, cita_id))
    if not PR.es_futura(dict(f), ahora):
        return
    inicio = datetime.fromisoformat(f"{reservas.normalizar_fecha(f['fecha'])}T{f['hora']}:00").replace(tzinfo=ahora.tzinfo)
    hasta = min((desde or ahora) + timedelta(minutes=config.PROTECCION_ELECCION_MIN), inicio)
    if alternativa:
        agenda.bloquear_personas(db, [p['id'] for p in PR.listar(db) if p['estado'] == 'habilitado'])
        siguiente = opciones(db, dict(f), ahora)
        if siguiente and hasta > ahora:
            agenda.retener(db, cita_id, dict(siguiente[0], razon_orden=[agenda.PROTEGIDA]), ahora, 'sistema', expira=hasta)
        if not siguiente and not config.AUTOMATIZACION:                # con el ciclo encendido, lo avisa él
            import avisos_cola
            ultima = db.execute('SELECT MAX(id) FROM propuestas WHERE cita_id=?', (cita_id,)).fetchone()[0]
            avisos_cola.encolar(db, 'sin_opciones', cita_id, ahora, detalle=f'prop {ultima}')


def solicitar(db, cita_id, pid, origen, actor, ahora, *, elegido_por_cliente):
    """DENTRO de una transacción ya abierta: crea la propuesta para `pid`. Si el cliente la eligió por su nombre viendo
    estas mismas condiciones, su aceptación queda registrada; si pidió «primera opción», responderá después."""
    import clientes
    import portal
    import profesionales as PR
    import saldos
    c = dict(db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone())
    prof = PR.obtener(db, pid)
    zona = PR.zona_publica(db, c, None)
    if prof is None or prof['rol'] == 'titular' or not zona or not PR.zona_compartible(zona, c) or \
            saldos.sin_subsidio(c) or not PR.portal_en_uso(db):
        return None                                                    # lo revisa Jesús (sin prometer a nadie)
    prop_id, _ = PR.proponer_dentro(db, cita_id, pid, zona, secrets.token_urlsafe(18), actor, ahora, origen=origen)
    if elegido_por_cliente:
        prop = PR._propuesta(db, prop_id)
        portal.insertar_conformidad(db, prop, c, 'pedido_por_cliente', 'Elegido por el cliente en la web', actor, ahora)
        clientes.registrar_decision(db, c, prop, 'acepta', 'Elegido por el cliente en la web', actor, ahora)
    return prop_id


def tras_reservar(db, cita_id, elegido, preferido, ahora, actor):
    """Gancho de la reserva web: misma transacción que creó la cita y la retención."""
    if activo(db) and elegido:
        return solicitar(db, cita_id, elegido['profesional_id'], 'reserva', actor, ahora,
                         elegido_por_cliente=bool(preferido))
    return None


def _espera(db, cita, ahora):
    """(propuesta | None, situación) de la solicitud actual vista por el cliente."""
    import clientes
    import profesionales as PR
    prop = PR.pendiente(db, cita['id'])
    if prop is None:
        return None, 'sin_solicitud'
    if vencida(db, prop['id'], ahora):
        return prop, 'vencida'
    d = clientes.decision_pendiente(db, cita)
    if d and d['respuesta'] == 'rechaza':
        return prop, 'rechazada_por_cliente'
    import saldos
    if saldos.pausado(db, prop['profesional_id']) and not saldos._autorizada(db, cita['id'], prop['profesional_id']):
        return prop, 'detenida'
    return prop, 'respondida' if PR.estado_respuesta(db, prop, cita) == 'por_confirmar' else 'esperando'


def estado_cliente(db, cita, ahora):
    """Bloque «quién te atiende» del enlace del cliente (lectura): situación, plazo y alternativas si hacen falta."""
    import clientes
    import profesionales as PR
    import saldos
    if not activo(db) or PR.es_cerrada(cita) or PR.responsable(db, cita['id']) or not PR.es_futura(cita, ahora):
        return None
    prop, sit = _espera(db, cita, ahora)
    elegible = bool(cita.get('zona_id')) and not saldos.sin_subsidio(cita)
    libre = sit in ('sin_solicitud', 'vencida', 'rechazada_por_cliente', 'detenida')
    previas = db.execute('SELECT COUNT(*) FROM propuestas WHERE cita_id=?', (cita['id'],)).fetchone()[0]
    d = clientes.decision_pendiente(db, cita) if prop else None
    r = db.execute("SELECT expira_en FROM agenda_retenciones WHERE cita_id=? AND estado='activa' AND motivo_orden=? AND "
                   'expira_en>?', (cita['id'], _protegida(), _txt(ahora))).fetchone()
    return {'situacion': sit, 'habia_solicitud': bool(previas), 'protegida_hasta': r[0] if r else None,
            'clave': clave_eleccion(cita),
            'nombre': clientes._nombre_publico(db, PR.obtener(db, prop['profesional_id'])) if prop else None,
            'elegido': bool(d) and d['respuesta'] == 'acepta',
            'opciones': [o for o in para_cliente(db, cita, ahora) if not prop or o['profesional_id'] != prop['profesional_id']]
            if libre and elegible else [], 'puede_elegir': libre and elegible,
            'vence': (ventana(db, prop['id']) or {}).get('vence_en') if prop and sit == 'esperando' else None}


def _protegida():
    import agenda
    return agenda.PROTEGIDA


def clave_eleccion(cita):
    """Condiciones que el cliente ve al elegir otra persona (fecha, hora, servicio, precio, traslado y zona)."""
    datos = '|'.join(str(cita.get(k)) for k in ('fecha', 'hora', 'servicio', 'precio', 'recargo_centavos', 'zona_id'))
    return hashlib.sha256(datos.encode()).hexdigest()[:20]


def elegir(db, cita_id, slug, actor, ahora, vista=None):
    """El cliente elige otra persona para SU cita (misma fecha, hora y precio). Revalida todo con los bloqueos."""
    import agenda
    import profesionales as PR
    import web
    p = next((x for x in web.publicos(db) if x['slug'] == slug), None)
    if p is None:
        raise SugerenciaInvalida('no_disponible')
    pid = p['profesional_id']

    def op():
        try:
            c = PR._cita_abierta(db, cita_id, ahora)
        except PR.AsignacionInvalida:
            raise SugerenciaInvalida('estado')
        if PR.responsable(db, cita_id):
            raise SugerenciaInvalida('estado')
        if vista and vista != clave_eleccion(c):
            raise SugerenciaInvalida('condiciones')
        prop, sit = _espera(db, c, ahora)
        if sit in ('esperando', 'respondida'):
            if prop['profesional_id'] == pid:
                return False                                           # doble clic
            raise SugerenciaInvalida('en_espera')
        agenda.bloquear_personas(db, [x['id'] for x in PR.listar(db) if x['estado'] == 'habilitado'])
        if prop is not None:
            db.execute("UPDATE propuestas SET estado='retirada', motivo=?, respondida_en=?, respondida_por=? WHERE id=? "
                       "AND estado='pendiente'", (CAMBIO_CLIENTE, _txt(ahora), actor, prop['id']))
            PR._evento(db, ahora, actor, 'retirar', cita_id=cita_id, profesional_id=prop['profesional_id'],
                       propuesta_id=prop['id'], motivo=CAMBIO_CLIENTE)
        if not any(o['profesional_id'] == pid for o in opciones(db, c, ahora)):
            raise SugerenciaInvalida('no_disponible')
        try:
            agenda.proteger(db, cita_id, pid, ahora, actor, 'elegido por el cliente')
        except agenda.SinCapacidad:
            raise SugerenciaInvalida('no_disponible')
        if solicitar(db, cita_id, pid, 'cliente', actor, ahora, elegido_por_cliente=True) is None:
            raise SugerenciaInvalida('no_disponible')
        return True
    return _transaccion(db, op)


# ── Indicadores del piloto ───────────────────────────────────

def _iso(t):
    try:
        d = datetime.fromisoformat(str(t).replace(' ', 'T'))
        return d if d.tzinfo else None
    except ValueError:
        return None


def indicadores(db, desde, hasta, hoy=None):
    """Cantidades del piloto en el periodo (por fecha de la cita, [desde, hasta]). Sin dato = None, nunca 0."""
    import liquidaciones as LQ
    import saldos
    if not activo(db):
        return None
    citas = [dict(f) for f in db.execute('SELECT * FROM citas').fetchall()]
    citas = [c for c in citas if desde.isoformat() <= (reservas.normalizar_fecha(c['fecha']) or '') <= hasta.isoformat()]
    ids = {c['id'] for c in citas}
    props = [dict(f) for f in db.execute(
        'SELECT p.*, p.respondida_en AS cerrada_en, v.abierta_en, v.vence_en, r.respondida_en AS dijo_si FROM propuestas p JOIN propuesta_ventanas v ON '
        'v.propuesta_id=p.id LEFT JOIN propuesta_respuestas r ON r.propuesta_id=p.id').fetchall()]
    props = [p for p in props if p['cita_id'] in ids]
    def minutos(p, fin):
        return (_iso(fin) - _iso(p['abierta_en'])).total_seconds() / 60

    def mediana(xs):
        return round(statistics.median(xs), 1) if xs else None
    tiempos = [minutos(p, p['dijo_si']) for p in props if p['dijo_si']]
    declinaron = [minutos(p, p['cerrada_en']) for p in props if p['estado'] == 'rechazada' and not p['dijo_si']
                  and _iso(p['cerrada_en'])]
    com, recibidas, sin_dato = 0, 0, 0
    for o in citas:
        if o['estado'] != 'completada':
            continue
        r = db.execute('SELECT profesional_id FROM cita_prestador WHERE cita_id=?', (o['id'],)).fetchone()
        linea = LQ.evaluar_cita(db, o, r[0])[0] if r else None
        if linea is None:
            sin_dato += 1
            continue
        abonado = db.execute("SELECT COALESCE(SUM(abonado_centavos), 0) FROM prof_obligaciones WHERE cita_id=? AND "
                             'profesional_id=?', (o['id'], r[0])).fetchone()[0]
        com += linea['comision_centavos']
        recibidas += min(linea['comision_centavos'], linea['recibido_plataforma'] + abonado)
    hechas = [c for c in citas if c['estado'] == 'completada']
    episodios = [f[0] for f in db.execute('SELECT cita_id FROM solicitudes_afectadas').fetchall() if f[0] in ids]
    pausas = db.execute('SELECT inicio, fin FROM prof_pausas WHERE inicio<? AND (fin IS NULL OR fin>=?)',
                        ((hasta + timedelta(days=1)).isoformat(), desde.isoformat())).fetchall()
    return {'solicitudes': len(citas), 'completadas': len(hechas), 'propuestas': len(props), 'aceptadas': len(tiempos),
            'mediana_respuesta': mediana(tiempos), 'mediana_cualquiera': mediana(tiempos + declinaron),
            'respondidas': len(tiempos) + len(declinaron),
            'declinadas': sum(p['estado'] == 'rechazada' for p in props),
            'vencidas': sum(p['estado'] == 'retirada' and p['motivo'] == VENCIDA for p in props),
            'pausas': len(pausas), 'afectadas': len({a for a in episodios}), 'episodios_afectados': len(episodios),
            'comision': com, 'comision_recibida': recibidas, 'sin_liquidar': sin_dato,
            'repeticion': repeticion(db, desde, min(hasta, hoy or hasta)), 'pausados': len(saldos.pausados(db))}


def repeticion(db, desde, hasta, dias=45):
    """Clientes cuya visita completada del periodo tuvo otra completada en los 45 días siguientes. Solo cuentan visitas
    con los 45 días ya cumplidos a la fecha de corte `hasta`."""
    por_tel = {}
    for f in db.execute("SELECT tel, fecha FROM citas WHERE estado='completada' AND tel<>''").fetchall():
        d = reservas.leer_fecha(f[1])
        if d:
            por_tel.setdefault(f[0], set()).add(d)
    base = vuelven = 0
    for fechas in por_tel.values():
        evaluables = sorted(d for d in fechas if desde <= d and d + timedelta(days=dias) <= hasta)
        if evaluables:
            base += 1
            vuelven += any(evaluables[0] < o <= evaluables[0] + timedelta(days=dias) for o in fechas)
    return {'base': base, 'vuelven': vuelven}
