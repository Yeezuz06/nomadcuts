"""
UX-05 · «Mi estilo»: ficha de texto del CLIENTE y permiso para que UNA persona la lea en UNA cita.

· Guardar la ficha no la comparte. El permiso une cita + profesional + versión del texto: si cambia cualquiera de los tres,
  deja de valer sin que nadie tenga que acordarse de retirarlo. Un relevo o una edición exigen un permiso nuevo.
· UX-05.1: cada decisión (compartir o retirar) avanza una revisión por cita. El formulario lleva la `intencion` de lo que se
  veía al abrirlo; si después cambió la persona, la asignación, la ficha o la propia decisión, no vale y no reactiva nada.
· Lo lee solo quien está asignado en firme a una cita confirmada, hasta que se cierra el servicio o termina ese día.
· El panel ve el estado del permiso, nunca el texto. Borrar borra: queda únicamente qué se hizo y cuándo.
· Sin fotografías: esta versión es solo texto.
"""
import hashlib

import config
import crm
import db as dbmod
import recurrencia as RC
import reservas

CAMPOS = (('nombre', 'Nombre del estilo', 60, 'Low taper fade'), ('laterales', 'Laterales', 60, 'De 0.5 a 2'),
          ('superior', 'Parte superior', 60, '5 cm, texturizado'), ('barba', 'Barba', 60, '3 mm'),
          ('acabado', 'Acabado y preferencias', 80, 'Mate, sin raya marcada'),
          ('nota', 'Nota para el servicio', 250, 'Mantener largo en la coronilla'))
MENSAJES = {
    'version': RC.MENSAJES['version'],
    'largo': 'Uno de los textos es demasiado largo. Acórtalo y vuelve a guardar.',
    'texto': 'Escribe solo texto, sin los símbolos < y >.',
    'vacio': 'Escribe al menos un dato de tu estilo.',
    'servicio': 'Elige un servicio del catálogo.',
    'permiso': 'No se pudo compartir: cambió la persona, la cita o tu ficha. Revisa quién te atiende.',
    'consentimiento': 'Tu decisión sobre el estilo cambió después de abrir esa página. No se compartió nada. Revisa la cita y, '
                      'si quieres, compártelo de nuevo.',
    'persona': 'Marcaste compartir tu estilo con otra persona o con otra versión de tu ficha. No se envió nada: decide de nuevo.',
    'identidad': 'Hay visitas con otro nombre en este número. Escríbenos para revisarlo antes de compartir tu estilo.',
}


class EstiloInvalido(Exception):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(MENSAJES.get(codigo, codigo))


def disponible(db):
    return RC.disponible(db) and dbmod.tiene_tabla(db, 'estilo_permisos')


def _servicio(valor):
    """Nombre corto del catálogo: una ficha por tipo de servicio."""
    import profesionales as PR
    s = PR.servicio_corto(valor or '')
    return s if s in {n for _, n, _ in crm.SERVICIOS} else None


def con_barba(servicio):
    return 'barba' in (servicio or '').lower()


# ── Ficha ────────────────────────────────────────────────────

def version(db, cuenta_id):
    f = db.execute('SELECT version FROM cuenta_estilo_control WHERE cuenta_id=?', (cuenta_id,)).fetchone()
    return f[0] if f else 0


def fichas(db, cuenta_id):
    if not disponible(db):
        return []
    return [dict(f) for f in db.execute('SELECT * FROM cuenta_estilos WHERE cuenta_id=? ORDER BY actualizado_en DESC, id DESC',
                                        (cuenta_id,)).fetchall()]


def ficha(db, cuenta_id, servicio):
    f = db.execute('SELECT * FROM cuenta_estilos WHERE cuenta_id=? AND servicio=?', (cuenta_id, _servicio(servicio))).fetchone() \
        if disponible(db) else None
    return dict(f) if f else None


def lineas(f):
    """[(etiqueta, texto)] con lo escrito; la barba solo cuando el servicio la incluye."""
    return [(n, f[k]) for k, n, _, _ in CAMPOS if f[k] and (k != 'barba' or con_barba(f['servicio']))]


def _nueva_version(db, cuenta_id, vista):
    """Avanza el contador de la cuenta SOLO si nadie lo movió desde que se abrió el formulario."""
    if str(vista) != str(version(db, cuenta_id)):
        raise EstiloInvalido('version')
    if int(vista) == 0:
        n = db.execute('INSERT INTO cuenta_estilo_control (cuenta_id, version) VALUES (?, 1) ON CONFLICT (cuenta_id) DO NOTHING',
                       (cuenta_id,)).rowcount
    else:
        n = db.execute('UPDATE cuenta_estilo_control SET version=version+1 WHERE cuenta_id=? AND version=?',
                       (cuenta_id, int(vista))).rowcount
    if n != 1:
        raise EstiloInvalido('version')
    return int(vista) + 1


def guardar(db, cuenta, servicio, datos, vista, ahora):
    if not RC.activo(db):
        raise EstiloInvalido('permiso')
    serv = _servicio(servicio)
    if serv is None:
        raise EstiloInvalido('servicio')
    limpio = {}
    for k, _, maximo, _ in CAMPOS:
        t = ' '.join(str(datos.get(k) or '').split())
        if '<' in t or '>' in t or not t.isprintable():
            raise EstiloInvalido('texto')
        if len(t) > maximo:
            raise EstiloInvalido('largo')
        limpio[k] = t
    if not any(limpio.values()):
        raise EstiloInvalido('vacio')

    def op():
        v = _nueva_version(db, cuenta['id'], vista)
        ref = next((c['id'] for c in RC.visitas(db, cuenta['tel'], ahora.date()) if _servicio(c['servicio']) == serv), None)
        db.execute('DELETE FROM cuenta_estilos WHERE cuenta_id=? AND servicio=?', (cuenta['id'], serv))
        db.execute(f"INSERT INTO cuenta_estilos (cuenta_id, servicio, {', '.join(limpio)}, referencia_cita_id, version, "
                   f"actualizado_en) VALUES ({', '.join('?' * (len(limpio) + 5))})",
                   (cuenta['id'], serv, *limpio.values(), ref, v, RC._txt(ahora)))
        RC.evento(db, cuenta['id'], 'estilo_guardado', ahora)
    return RC.transaccion(db, op)


def borrar(db, cuenta, servicio, ahora):
    """Siempre disponible, también con la función apagada. Retira los permisos de ese texto y no deja copia."""
    def op():
        serv = _servicio(servicio)
        if not db.execute('DELETE FROM cuenta_estilos WHERE cuenta_id=? AND servicio=?', (cuenta['id'], serv)).rowcount:
            return False
        db.execute('UPDATE cuenta_estilo_control SET version=version+1 WHERE cuenta_id=?', (cuenta['id'],))
        for f in db.execute("SELECT cita_id FROM estilo_permisos WHERE cuenta_id=? AND servicio=? AND estado='activo' "
                            'ORDER BY cita_id', (cuenta['id'], serv)).fetchall():
            _bloquear_cita(db, f[0])
            _decidir(db, cuenta['id'], f[0], 'retirar', ahora)
        db.execute("UPDATE estilo_permisos SET estado='revocado', revocado_en=? WHERE cuenta_id=? AND servicio=? AND "
                   "estado='activo'", (RC._txt(ahora), cuenta['id'], serv))
        RC.evento(db, cuenta['id'], 'estilo_borrado', ahora)
        return True
    return RC.transaccion(db, op)


# ── Permiso por cita ─────────────────────────────────────────

def _bloquear_cita(db, cita_id):
    if reservas.es_postgres(db):                                       # SQLite ya serializa con BEGIN IMMEDIATE
        db.execute('SELECT id FROM citas WHERE id=? FOR UPDATE', (cita_id,))


def _decision(db, cita_id):
    """La última decisión de esa cita o None (sin la 0025, o permiso anterior a ella)."""
    if not dbmod.tiene_tabla(db, 'estilo_decisiones'):
        return None
    f = db.execute('SELECT * FROM estilo_decisiones WHERE cita_id=? ORDER BY revision DESC LIMIT 1', (cita_id,)).fetchone()
    return dict(f) if f else None


def _decidir(db, cuenta_id, cita_id, accion, ahora, pid=None, prop_id=0, resp_v=0, estilo_v=0):
    """DENTRO de la transacción y con la cita bloqueada. UNIQUE (cita, revisión) impide dos decisiones con el mismo número."""
    if not dbmod.tiene_tabla(db, 'estilo_decisiones'):
        return
    d = _decision(db, cita_id)
    db.execute('INSERT INTO estilo_decisiones (cita_id, cuenta_id, revision, accion, profesional_id, propuesta_id, resp_version, '
               'estilo_version, en) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
               (cita_id, cuenta_id, (d['revision'] if d else 0) + 1, accion, pid, prop_id, resp_v, estilo_v, RC._txt(ahora)))


def _huella(*partes):
    return hashlib.sha256('\x1f'.join(str(p) for p in ('estilo', *partes)).encode()).hexdigest()[:32]


def _propuesta(db, cita_id):
    import profesionales as PR
    p = PR.pendiente(db, cita_id)
    return p['id'] if p else 0


def _intencion(db, cuenta_id, cita_id, estilo_v, revision=None):
    """Lo que se está autorizando AHORA: cuenta, cita, persona, asignación o propuesta, ficha y revisión de la decisión.
    No es un secreto ni da permiso por sí sola: el servidor la recalcula con los valores vigentes y solo comprueba que coincide."""
    pid, resp_v = _quien(db, cita_id)
    d = _decision(db, cita_id)
    return _huella(cuenta_id, cita_id, pid, resp_v, 0 if resp_v else _propuesta(db, cita_id), estilo_v,
                   revision if revision is not None else d['revision'] if d else 0)


def intencion_reserva(cuenta_id, ficha_, pid, recorrido=''):
    """Para quién se mostró la casilla al reservar (la cita aún no existe). No depende del selector de profesional."""
    return _huella('reserva', cuenta_id, ficha_['servicio'], ficha_['version'], pid, recorrido or '')


def _otra_despues(db, cita_id, pid, desde_propuesta):
    """¿Se pidió a OTRA persona después de autorizar? Volver luego a la primera exige una decisión nueva. Con la cita ya
    asignada solo cuenta lo anterior a la asignación (un relevo en curso no afecta a quien sigue siendo responsable)."""
    import profesionales as PR
    r = PR.responsable(db, cita_id)
    otras = [dict(f) for f in db.execute('SELECT id, creada_en FROM propuestas WHERE cita_id=? AND profesional_id<>? AND id>?',
                                         (cita_id, pid, desde_propuesta)).fetchall()]
    if not r:
        return bool(otras)
    ultima = db.execute('SELECT MAX(id) FROM propuestas WHERE cita_id=? AND profesional_id=?', (cita_id, pid)).fetchone()[0] or 0
    return any(o['id'] < ultima or o['creada_en'] < (r.get('desde') or '') for o in otras)


def _mismo_contexto(db, cita_id, p):
    """El permiso `p` sigue siendo la última decisión y habla de la persona y la asignación actuales."""
    pid, resp_v = _quien(db, cita_id)
    d = _decision(db, cita_id)
    if not p or p['estado'] != 'activo' or p['profesional_id'] != pid or (d and d['accion'] != 'compartir'):
        return False
    if resp_v and resp_v != (p['resp_version'] or 1):
        return False
    return bool(p['resp_version']) or not _otra_despues(db, cita_id, pid, d['propuesta_id'] if d else 0)


def _quien(db, cita_id):
    """(profesional que el cliente conoce para esta cita, versión de su asignación | 0 si aún es una solicitud)."""
    import profesionales as PR
    r = PR.responsable(db, cita_id)
    if r:
        return r['profesional_id'], r['version']
    p = PR.pendiente(db, cita_id)
    return (p['profesional_id'], 0) if p else (None, 0)


def _permitir(db, cuenta, cita, pid, estilo_version, ahora):
    """DENTRO de una transacción. Comprueba ficha y versión y deja UN permiso para esa cita."""
    f = ficha(db, cuenta['id'], cita['servicio'])
    if RC.identidad_ambigua(db, cuenta):
        raise EstiloInvalido('identidad')
    actual, resp_v = _quien(db, cita['id'])
    if f is None or str(f['version']) != str(estilo_version) or (actual and actual != pid) or cita['tel'] != cuenta['tel']:
        raise EstiloInvalido('permiso')
    db.execute("INSERT INTO estilo_permisos (cita_id, cuenta_id, profesional_id, servicio, estilo_version, resp_version, estado, "
               "creado_en) VALUES (?, ?, ?, ?, ?, ?, 'activo', ?) ON CONFLICT (cita_id) DO UPDATE SET "
               'cuenta_id=excluded.cuenta_id, profesional_id=excluded.profesional_id, servicio=excluded.servicio, '
               'estilo_version=excluded.estilo_version, resp_version=excluded.resp_version, estado=excluded.estado, '
               'creado_en=excluded.creado_en, revocado_en=NULL',
               (cita['id'], cuenta['id'], pid, f['servicio'], f['version'], resp_v, RC._txt(ahora)))
    _decidir(db, cuenta['id'], cita['id'], 'compartir', ahora, pid, 0 if resp_v else _propuesta(db, cita['id']), resp_v, f['version'])
    RC.evento(db, cuenta['id'], 'permiso_dado', ahora, cita['id'])


def permitir_al_reservar(db, cuenta, cita_id, pid, intencion, ahora, recorrido=''):
    """DENTRO de la transacción de la reserva. Solo si la casilla se marcó viendo a ESA persona y ESA versión."""
    cita = dict(db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone())
    f = ficha(db, cuenta['id'], cita['servicio'])
    if not f or str(intencion or '') != intencion_reserva(cuenta['id'], f, pid, recorrido):
        raise EstiloInvalido('persona')
    _permitir(db, cuenta, cita, pid, f['version'], ahora)


def compartir(db, cuenta, cita_id, intencion, ahora):
    """Autoriza lo que el cliente VIO (`intencion`). Devuelve False si es el reenvío de la misma decisión ya vigente."""
    from clientes import ABIERTAS
    if not RC.activo(db):
        raise EstiloInvalido('permiso')

    def op():
        _bloquear_cita(db, cita_id)
        c = db.execute('SELECT * FROM citas WHERE id=? AND tel=?', (cita_id, cuenta['tel'])).fetchone()
        pid = _quien(db, cita_id)[0]
        f = ficha(db, cuenta['id'], c['servicio']) if c else None
        if c is None or reservas.normalizar(c['estado']) not in ABIERTAS or not pid or not f:
            raise EstiloInvalido('permiso')
        if str(intencion or '') != _intencion(db, cuenta['id'], cita_id, f['version']):
            d, p = _decision(db, cita_id), permiso(db, cita_id)
            if d and _mismo_contexto(db, cita_id, p) and p['estilo_version'] == f['version'] and \
                    str(intencion or '') == _intencion(db, cuenta['id'], cita_id, f['version'], d['revision'] - 1):
                return False                                           # doble clic: esa misma decisión ya está registrada
            raise EstiloInvalido('consentimiento')
        _permitir(db, cuenta, dict(c), pid, f['version'], ahora)
        return True
    return RC.transaccion(db, op)


def retirar(db, cuenta, cita_id, ahora):
    """Siempre disponible y repetible. Vale desde la siguiente consulta e invalida los formularios abiertos antes."""
    def op():
        _bloquear_cita(db, cita_id)
        if not db.execute('SELECT 1 FROM citas WHERE id=? AND tel=?', (cita_id, cuenta['tel'])).fetchone() and \
                not db.execute('SELECT 1 FROM estilo_permisos WHERE cita_id=? AND cuenta_id=?', (cita_id, cuenta['id'])).fetchone():
            return
        _decidir(db, cuenta['id'], cita_id, 'retirar', ahora)
        if db.execute("UPDATE estilo_permisos SET estado='revocado', revocado_en=? WHERE cita_id=? AND cuenta_id=? AND "
                      "estado='activo'", (RC._txt(ahora), cita_id, cuenta['id'])).rowcount:
            RC.evento(db, cuenta['id'], 'permiso_retirado', ahora, cita_id)
    return RC.transaccion(db, op)


def permiso(db, cita_id):
    f = db.execute('SELECT * FROM estilo_permisos WHERE cita_id=?', (cita_id,)).fetchone() if disponible(db) else None
    return dict(f) if f else None


def _vale(db, cita, p, ahora):
    """¿Este permiso deja leer AHORA? Se decide en cada consulta: no depende de que otro proceso lo retire."""
    import profesionales as PR
    if not p or p['estado'] != 'activo' or reservas.normalizar(cita['estado']) != 'confirmada':
        return False
    if (reservas.normalizar_fecha(cita['fecha']) or '') < ahora.date().isoformat():
        return False
    r = PR.responsable(db, cita['id'])
    if not r or not _mismo_contexto(db, cita['id'], p):
        return False
    prof = PR.obtener(db, r['profesional_id'])
    if not prof or prof['estado'] != 'habilitado' or PR.en_revision(db, cita['id'], r):
        return False
    return not db.execute("SELECT 1 FROM cita_cierres WHERE cita_id=? AND estado IN ('solicitado', 'validado')",
                          (cita['id'],)).fetchone()


def para_profesional(db, pid, cita_id, ahora):
    """Las preferencias autorizadas para esa cita o None. No distingue por qué no hay: sin permiso, retirado o cambiado se ven igual."""
    if not config.UX05_RECURRENCIA or not RC.activo(db) or not disponible(db):
        return None
    p = permiso(db, cita_id)
    if not p or p['profesional_id'] != pid:
        return None
    cita = dict(db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone())
    f = ficha(db, p['cuenta_id'], cita['servicio'])
    cuenta = db.execute('SELECT id, tel, nombre FROM cuentas_cliente WHERE id=?', (p['cuenta_id'],)).fetchone()
    if not f or f['version'] != p['estilo_version'] or cuenta['tel'] != cita['tel'] or not _vale(db, cita, p, ahora) or \
            RC.identidad_ambigua(db, dict(cuenta)):
        return None
    return lineas(f)


def para_cliente(db, cuenta, cita_id):
    """Qué puede hacer el cliente con SU ficha en esta cita: {'estado', 'nombre', 'profesional_id', 'ficha', 'lineas'}."""
    import clientes
    import profesionales as PR
    cita = dict(db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone())
    f, p = ficha(db, cuenta['id'], cita['servicio']), permiso(db, cita_id)
    pid = _quien(db, cita_id)[0]
    if not pid or not f:
        return None
    vigente = _mismo_contexto(db, cita_id, p)
    estado = 'no_compartido' if not vigente else 'compartido' if p['estilo_version'] == f['version'] else 'desactualizado'
    return {'estado': estado, 'nombre': clientes._nombre_publico(db, PR.obtener(db, pid)), 'profesional_id': pid, 'ficha': f,
            'lineas': lineas(f), 'intencion': _intencion(db, cuenta['id'], cita_id, f['version']), 'ambigua': RC.identidad_ambigua(db, cuenta)}


def estado_admin(db, cita, ahora):
    """Solo el estado, sin contenido: 'sin_permiso' | 'activo' | 'en_espera' | 'sin_efecto' | 'retirado'."""
    p = permiso(db, cita['id'])
    if not p:
        return 'sin_permiso'
    if p['estado'] == 'revocado':
        return 'retirado'
    f = ficha(db, p['cuenta_id'], cita['servicio'])
    if not f or f['version'] != p['estilo_version']:
        return 'sin_efecto'
    if _vale(db, cita, p, ahora):
        return 'activo'
    espera = reservas.normalizar(cita['estado']) in ('pendiente_pago', 'por_revisar', 'pendiente') and \
        _mismo_contexto(db, cita['id'], p)
    return 'en_espera' if espera else 'sin_efecto'
