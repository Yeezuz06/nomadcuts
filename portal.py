"""
Fase 02B · Portal privado del profesional (móvil primero).

Reglas:
  · Cuentas individuales por invitación de un solo uso con caducidad; contraseñas con el hash de Werkzeug.
    Nunca se guardan ni registran tokens o claves (solo el hash SHA-256 del token).
  · La identidad sale SIEMPRE de la sesión (cuenta → profesional). Toda consulta y acción se limita en el
    servidor a los recursos propios.
  · La respuesta positiva («puedo atenderla») expresa DISPONIBILIDAD: no cambia el responsable, la reserva ni
    los pagos. La aceptación definitiva la registra el administrador (profesionales.aceptar, origen='portal').
  · El portal nunca muestra dirección, teléfonos, correos, notas, nombre del cliente, importes, pagos ni datos
    de otros profesionales: las vistas se construyen con una lista blanca de campos (`_cita_segura`).
  · El profesional no puede cambiar precios, cobrar, liquidar, anular la cita ni marcarla completada.
  · Interruptor propio (config.PORTAL_PROFESIONALES, apagado por defecto) que depende del piloto y de 0007.
"""

import hashlib
import secrets
from datetime import date, timedelta

from werkzeug.security import check_password_hash, generate_password_hash

import db as dbmod
import profesionales as PR
import reservas

TABLAS = ('portal_cuentas', 'portal_invitaciones', 'propuesta_respuestas', 'cita_conformidades',
          'relevo_solicitudes', 'portal_eventos')
HORAS_INVITACION = 72
CLAVE_MINIMA = 10
TIPOS_CONFORMIDAD = {'pedido_por_cliente': 'El cliente pidió a esta persona',
                     'conforme': 'El cliente aceptó a esta persona tras consultarle'}
ESTADOS_RESERVA = {'confirmada': 'Reserva confirmada'}
# PBKDF2-SHA256 de Werkzeug (disponible en cualquier compilación de Python; scrypt depende de OpenSSL).
METODO_HASH = 'pbkdf2:sha256:600000'
_HASH_FALSO = {}


def _hash_falso():
    """Hash de relleno: el mismo coste exista o no la cuenta (no revela qué usuarios existen)."""
    if METODO_HASH not in _HASH_FALSO:
        _HASH_FALSO[METODO_HASH] = generate_password_hash('nomadcuts-portal-sin-cuenta', method=METODO_HASH)
    return _HASH_FALSO[METODO_HASH]

MENSAJES = {
    'saldo_pendiente': 'Tus solicitudes nuevas están en pausa hasta entregar tu saldo. Tu agenda confirmada sigue igual.',
    'propuesta_vencida': 'El plazo para responder terminó. No tiene ninguna penalización.',
    'portal_inactivo': 'El portal de profesionales no está disponible.',
    'usuario': 'El usuario debe tener entre 3 y 40 letras, números, puntos o guiones.',
    'usuario_ocupado': 'Ese usuario ya existe.',
    'ya_tiene_cuenta': 'Este profesional ya tiene una cuenta del portal.',
    'sin_cuenta': 'Este profesional no tiene cuenta del portal.',
    'invitacion_invalida': 'La invitación no es válida, ya se usó, se anuló o caducó. Pide una nueva a NomadCuts.',
    'clave_corta': f'La contraseña debe tener al menos {CLAVE_MINIMA} caracteres.',
    'claves_distintas': 'Las contraseñas no coinciden.',
    'perfil_no_activo': 'Tu perfil está en pausa o en revisión: no puedes aceptar ni responder trabajos ahora. '
                        'NomadCuts sigue viendo tus citas.',
    'confirmaciones': 'Confirma que puedes atender el servicio y hacer el traslado.',
    'condiciones_cambiaron': 'La propuesta cambió desde que la abriste. Revisa los datos actualizados y vuelve a responder.',
    'remuneracion_cambio': 'Tu pago cambió desde que abriste esta página. Revisa el nuevo importe y vuelve a confirmar.',
    'zona_por_revisar': 'NomadCuts está revisando la zona de esta propuesta. Aún no puedes responder.',
    'sin_capacidad': 'Ya no tienes hueco a esa hora (otra cita o reserva ocupa tu agenda). NomadCuts buscará otra opción.',
    'no_es_tuya': 'No encontramos esa propuesta o cita en tu cuenta.',
    'motivo': 'Elige un motivo (y añade un detalle si es «Otro»).',
    'relevo_abierto': 'Ya pediste un relevo para esta cita; NomadCuts lo está revisando.',
}


class PortalInvalido(PR.AsignacionInvalida):
    def __init__(self, codigo):
        self.codigo = codigo
        ValueError.__init__(self, MENSAJES.get(codigo, PR.MENSAJES.get(codigo, codigo)))


def mensaje(codigo):
    return MENSAJES.get(codigo) or PR.MENSAJES.get(codigo) or codigo


# ── Disponibilidad ────────────────────────────────────────────

def disponible(db):
    try:
        return all(dbmod.tiene_tabla(db, t) for t in TABLAS)
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


def activo(db):
    return PR.portal_en_uso(db) and disponible(db)


def _exigir(db):
    if not activo(db):
        raise PortalInvalido('portal_inactivo')


def _hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _evento(db, ahora, accion, *, cuenta=None, rol='profesional', usuario='', cita_id=None, propuesta_id=None,
            detalle=''):
    db.execute('INSERT INTO portal_eventos (cuenta_id, profesional_id, rol, usuario, accion, cita_id, propuesta_id, '
               'detalle, creado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
               (cuenta['id'] if cuenta else None, cuenta['profesional_id'] if cuenta else None, rol,
                usuario or (cuenta['usuario'] if cuenta else ''), accion, cita_id, propuesta_id, detalle[:200],
                PR._txt(ahora)))


def _quien(cuenta):
    return f"profesional:{cuenta['usuario']}"


# ── Cuentas e invitaciones (administrador) ────────────────────

def cuenta_de_prof(db, pid):
    if not disponible(db):
        return None
    f = db.execute('SELECT * FROM portal_cuentas WHERE profesional_id=?', (pid,)).fetchone()
    return dict(f) if f else None


def _cuenta(db, cuenta_id):
    f = db.execute('SELECT * FROM portal_cuentas WHERE id=?', (cuenta_id,)).fetchone()
    return dict(f) if f else None


def _usuario_valido(u):
    return 3 <= len(u) <= 40 and all(ch.isalnum() or ch in '._-' for ch in u)


def crear_cuenta(db, pid, usuario, admin, ahora):
    _exigir(db)
    usuario = (usuario or '').strip().lower()
    if not _usuario_valido(usuario):
        raise PortalInvalido('usuario')

    def op():
        if PR.obtener(db, pid) is None:
            raise PortalInvalido('no_encontrado')
        if cuenta_de_prof(db, pid):
            raise PortalInvalido('ya_tiene_cuenta')
        if db.execute('SELECT 1 FROM portal_cuentas WHERE usuario=?', (usuario,)).fetchone():
            raise PortalInvalido('usuario_ocupado')
        cur = db.execute('INSERT INTO portal_cuentas (profesional_id, usuario, estado, creada_en, creada_por) '
                         "VALUES (?, ?, 'invitada', ?, ?)", (pid, usuario, PR._txt(ahora), admin))
        cuenta = _cuenta(db, cur.lastrowid)
        _evento(db, ahora, 'cuenta_creada', cuenta=cuenta, rol='administrador', usuario=admin)
        return cuenta['id']
    return PR._transaccion(db, op)


def nueva_invitacion(db, pid, admin, ahora, horas=HORAS_INVITACION):
    """Devuelve el token EN CLARO una sola vez (para mostrarlo al administrador). Anula las anteriores."""
    _exigir(db)
    token = secrets.token_urlsafe(32)

    def op():
        cuenta = cuenta_de_prof(db, pid)
        if cuenta is None:
            raise PortalInvalido('sin_cuenta')
        db.execute('UPDATE portal_invitaciones SET anulada_en=? WHERE cuenta_id=? AND usada_en IS NULL AND anulada_en IS NULL',
                   (PR._txt(ahora), cuenta['id']))
        db.execute('INSERT INTO portal_invitaciones (cuenta_id, token_hash, caduca_en, creada_en, creada_por) '
                   'VALUES (?, ?, ?, ?, ?)', (cuenta['id'], _hash_token(token), PR._txt(ahora + timedelta(hours=horas)),
                                              PR._txt(ahora), admin))
        _evento(db, ahora, 'invitacion', cuenta=cuenta, rol='administrador', usuario=admin,
                detalle=f'Caduca en {horas} h')
        return token
    return PR._transaccion(db, op)


def revocar(db, pid, admin, ahora):
    """Revoca el acceso: las sesiones abiertas dejan de valer (version_sesion) y se anulan las invitaciones."""
    _exigir(db)

    def op():
        cuenta = cuenta_de_prof(db, pid)
        if cuenta is None:
            raise PortalInvalido('sin_cuenta')
        if cuenta['estado'] == 'revocada':
            return False
        db.execute("UPDATE portal_cuentas SET estado='revocada', version_sesion=version_sesion+1, revocada_en=?, "
                   'revocada_por=? WHERE id=?', (PR._txt(ahora), admin, cuenta['id']))
        db.execute('UPDATE portal_invitaciones SET anulada_en=? WHERE cuenta_id=? AND usada_en IS NULL AND anulada_en IS NULL',
                   (PR._txt(ahora), cuenta['id']))
        _evento(db, ahora, 'revocacion', cuenta=cuenta, rol='administrador', usuario=admin)
        return True
    return PR._transaccion(db, op)


def activar(db, token, clave, repetida, ahora):
    """Consume la invitación (un solo uso) y fija la contraseña. Devuelve la cuenta activada."""
    _exigir(db)
    if len(clave or '') < CLAVE_MINIMA:
        raise PortalInvalido('clave_corta')
    if clave != repetida:
        raise PortalInvalido('claves_distintas')

    def op():
        inv = db.execute('SELECT * FROM portal_invitaciones WHERE token_hash=?', (_hash_token(token or ''),)).fetchone()
        if inv is None or inv['usada_en'] or inv['anulada_en'] or inv['caduca_en'] <= PR._txt(ahora):
            raise PortalInvalido('invitacion_invalida')
        cur = db.execute('UPDATE portal_invitaciones SET usada_en=? WHERE id=? AND usada_en IS NULL AND anulada_en IS NULL',
                         (PR._txt(ahora), inv['id']))
        if cur.rowcount != 1:
            raise PortalInvalido('invitacion_invalida')
        db.execute("UPDATE portal_cuentas SET clave_hash=?, estado='activa', version_sesion=version_sesion+1, "
                   'activada_en=?, revocada_en=NULL, revocada_por=NULL WHERE id=?',
                   (generate_password_hash(clave, method=METODO_HASH), PR._txt(ahora), inv['cuenta_id']))
        cuenta = _cuenta(db, inv['cuenta_id'])
        _evento(db, ahora, 'activacion', cuenta=cuenta)
        return cuenta
    return PR._transaccion(db, op)


def autenticar(db, usuario, clave, ahora):
    """Cuenta activa con esa contraseña, o None. Mismo trabajo de hash exista o no el usuario."""
    if not activo(db):
        return None
    u = (usuario or '').strip().lower()
    if u and not any(ch.isalpha() for ch in u):                 # 0028: quien creó su perfil entra con su WhatsApp
        import crm
        u = crm.normalizar_tel(u)
    f = db.execute('SELECT * FROM portal_cuentas WHERE usuario=?', (u,)).fetchone()
    cuenta = dict(f) if f else None
    valido = check_password_hash(cuenta['clave_hash'] if cuenta and cuenta['clave_hash'] else _hash_falso(), clave or '')
    if not (cuenta and valido and cuenta['estado'] == 'activa'):
        return None

    def op():
        _evento(db, ahora, 'entrada', cuenta=cuenta)
    PR._transaccion(db, op)
    return cuenta


def registrar_salida(db, cuenta, ahora):
    if activo(db):
        PR._transaccion(db, lambda: _evento(db, ahora, 'salida', cuenta=cuenta))


def cuenta_de_sesion(db, datos):
    """La sesión guarda {'c': cuenta_id, 'v': version_sesion}. Inválida si la cuenta no está activa, se revocó o
    reactivó (versión distinta) o el perfil ya no existe."""
    if not datos or not activo(db):
        return None
    cuenta = _cuenta(db, datos.get('c'))
    if not cuenta or cuenta['estado'] != 'activa' or cuenta['version_sesion'] != datos.get('v'):
        return None
    prof = PR.obtener(db, cuenta['profesional_id'])
    if prof is None:
        return None
    cuenta['prof'] = prof
    return cuenta


def puede_responder(db, cuenta):
    """Pausado, en evaluación o con la última revisión incompleta: no acepta ni confirma trabajos."""
    prof = PR.obtener(db, cuenta['profesional_id'])
    if prof is None or prof['estado'] != 'habilitado':
        return False
    return prof['rol'] == 'titular' or PR.revision_completa(PR.ultima_revision(db, prof['id']))


def puede_actuar(db, cuenta):
    prof = PR.obtener(db, cuenta['profesional_id'])
    return prof is not None and prof['estado'] == 'habilitado'


# ── Vistas filtradas (lista blanca de campos) ─────────────────

def _cita_segura(cita, servicio, zona):
    """ÚNICOS datos de una cita que llegan al portal."""
    estado = reservas.normalizar(cita.get('estado') or '')
    return {'cita_id': cita['id'], 'servicio': servicio or 'Servicio por confirmar con NomadCuts',
            'zona': zona, 'fecha': reservas.normalizar_fecha(cita.get('fecha')) or cita.get('fecha'),
            'hora': cita.get('hora'), 'duracion': PR.duracion_cita(cita),
            'reserva': ESTADOS_RESERVA.get(estado, 'Reserva pendiente de confirmación del cliente')}


def _fecha_txt(f):
    try:
        d = date.fromisoformat(f)
    except (TypeError, ValueError):
        return f
    dias = ('lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo')
    meses = ('enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre',
             'noviembre', 'diciembre')
    return f'{dias[d.weekday()]} {d.day} de {meses[d.month - 1]}'


def propuestas_de(db, cuenta, ahora):
    """Propuestas pendientes de ESTE profesional sobre citas abiertas y futuras."""
    filas = db.execute("SELECT pr.* FROM propuestas pr WHERE pr.profesional_id=? AND pr.estado='pendiente' "
                       'ORDER BY pr.id', (cuenta['profesional_id'],)).fetchall()
    import saldos
    import sugerencias
    res = []
    for f in filas:
        p = dict(f)
        cita = dict(db.execute('SELECT * FROM citas WHERE id=?', (p['cita_id'],)).fetchone())
        if PR.es_cerrada(cita) or not PR.es_futura(cita, ahora) or sugerencias.vencida(db, p['id'], ahora):
            continue
        compartible = PR.zona_compartible(p['zona'], cita)
        servicio = PR.servicio_efectivo(cita, p['revision_servicio'])
        d = _cita_segura(cita, servicio, PR.zona_publica(db, cita, p['zona']) if compartible else None)
        pago, huella = _pago_y_huella(db, cita, cuenta['profesional_id'], p['id'])   # 0019.1: una sola lectura
        d.update(propuesta_id=p['id'], respuesta=PR.estado_respuesta(db, p, cita), zona_ok=compartible and bool(servicio),
                 condiciones=PR.clave_reconfirmacion(PR.condiciones(cita, p), PR.revision_vigente(db, cita)),
                 fecha_txt=_fecha_txt(d['fecha']), pago_estimado=pago, oferta=huella)
        d.update(_detalle_ux03(db, saldos, sugerencias, cita, p, ahora))
        res.append(d)
    return res


def _detalle_ux03(db, saldos, sugerencias, cita, p, ahora):
    """UX-03 · lo que necesita para decidir: plazo, traslado propio con su origen, aviso de efectivo y pausa."""
    if not sugerencias.activo(db):
        return {}
    import agenda
    pid = p['profesional_id']
    ev = agenda.evaluar_cita(db, pid, cita, nueva=True, ahora=ahora)
    v = sugerencias.ventana(db, p['id'])
    return {'vence': v['vence_en'] if v else None, 'traslado_min': ev.get('minutos'), 'traslado_origen': ev.get('origen'),
            'entrega_efectivo': saldos.si_cobras_tu(db, cita, pid),
            'detenida': saldos.pausado(db, pid) and not saldos._autorizada(db, cita['id'], pid)}


def _pago_y_huella(db, cita, pid, propuesta_id):
    """0019.1: el importe visible y la huella del formulario salen de UNA sola lectura de la oferta, así nunca
    difieren aunque otra conexión publique una tarifa durante la carga. (None, '') con la función apagada o para la
    titular; ('por_definir', huella) si no hay regla."""
    import acuerdos
    tit = PR.titular(db)
    if tit and tit['id'] == pid:
        return None, ''                                   # la titular no cobra comisión de la plataforma
    of = acuerdos.oferta_mostrada(db, cita, pid, propuesta_id)
    if of is None:
        return None, ''
    return _formatear_estimado(of), of['huella']


def _verificar_oferta(db, cita, pid, propuesta_id, oferta_vista):
    """Dentro de la transacción: la oferta vigente debe ser la mostrada. Devuelve la oferta (o None sin
    remuneración simulada). `oferta_vista=None` solo en llamadas internas que no vienen de un formulario."""
    import acuerdos
    tit = PR.titular(db)
    of = None if tit and tit['id'] == pid else acuerdos.oferta_mostrada(db, cita, pid, propuesta_id)
    if of is not None and oferta_vista is not None and of['huella'] != oferta_vista:
        raise PortalInvalido('remuneracion_cambio')
    return of


def _texto_pago(r):
    """«$24.00» o «por definir», y cómo se trata el recargo de zona (sin precio del cliente ni comisión)."""
    import pagos
    if r is None or r['neto'] is None:
        return 'por definir', ''
    nota = ''
    if r['recargo']:
        nota = {'profesional': f"incluye el recargo de zona de {pagos.formatear(r['recargo'])}",
                'plataforma': f"el recargo de zona de {pagos.formatear(r['recargo'])} va aparte para NomadCuts"}.get(
            r['recargo_destino'], f"recargo de zona de {pagos.formatear(r['recargo'])} con destino por definir")
    return pagos.formatear(r['neto']), nota


def _pago_estimado(db, cita, pid):
    """Auditoría · H5/P2: remuneración propia ESTIMADA antes de aceptar, solo con liquidaciones simuladas activas.
    'por_definir' si no hay regla; None si la función está apagada. Solo datos de ESTA persona.
    Se conserva por compatibilidad; usa la misma lectura única que la página."""
    return _pago_y_huella(db, cita, pid, None)[0]


def _formatear_estimado(r):
    """Texto del importe propio (misma regla que la liquidación; revisión 0018 · D)."""
    import pagos
    if r['neto'] is None:
        return 'por_definir'
    txt = pagos.formatear(r['neto'])
    if r['recargo']:
        destino = {'profesional': 'incluido en tu pago', 'plataforma': 'para NomadCuts'}.get(r['recargo_destino'],
                                                                                         'destino por definir')
        txt += f" · recargo de zona {pagos.formatear(r['recargo'])} aparte ({destino})"
    return txt


def agenda_de(db, cuenta, ahora):
    """Citas vigentes en las que ESTE profesional es el responsable (asignación firme). Una cita cancelada,
    cerrada o reasignada deja de aparecer.
    02B.1 · misma regla que el panel (`PR.situacion_asignacion`): con pérdida de aptitud, pausa, revisión
    incompleta o cambio pendiente se muestra «En revisión por NomadCuts» (sin motivos internos). La zona sale
    de la asignación VIGENTE y su versión; si no hay una zona aproximada verificada → «Zona por confirmar».
    Nunca se recupera de una propuesta histórica ni se muestra el domicilio."""
    pid = cuenta['profesional_id']
    filas = db.execute('SELECT c.* FROM citas c JOIN cita_responsables r ON r.cita_id = c.id '
                       'WHERE r.profesional_id=? ORDER BY c.fecha, c.hora, c.id', (pid,)).fetchall()
    eqs = PR.equivalencias(db)
    profs = PR._perfiles(db)
    import servicio
    en_curso_visible = servicio.disponible(db)          # N2: la cita empezada sigue visible hasta cerrarla
    ayer = (ahora.date() - timedelta(days=1)).isoformat()
    res = []
    for f in filas:
        cita = dict(f)
        if PR.es_cerrada(cita):
            continue
        if not PR.es_futura(cita, ahora) and not (en_curso_visible and
                                                   (reservas.normalizar_fecha(cita['fecha']) or '') >= ayer):
            continue
        eq = PR.equivalencia_vigente(db, cita['id'], pid, eqs)
        sit = PR.situacion_asignacion(db, cita, PR.responsable(db, cita['id']), profs, eq)
        d = _cita_segura(cita, PR.servicio_efectivo(cita, eq), PR.zona_publica(db, cita, sit['zona']))
        relevo = PR.relevo_abierto(db, cita['id'])
        por_reconfirmar = bool(sit['cambios_prof']) and not sit['reconfirmada']
        d.update(relevo=bool(relevo and relevo['profesional_id'] == pid), fecha_txt=_fecha_txt(d['fecha']),
                 en_revision=sit['en_revision'], por_reconfirmar=por_reconfirmar,
                 cambios=[PR.ETIQUETA_CAMPO[x] for x in sit['cambios_prof']] if por_reconfirmar else [],
                 condiciones=sit['clave_prof'] if por_reconfirmar else '', pago=None)
        if por_reconfirmar and 'remuneracion' in sit['cambios_prof']:   # revisión 0019 · 2: importes propios
            d['pago'] = _cambio_de_pago(db, cita, pid)
        if not sit['en_revision']:
            d['pago_estimado'] = _pago_estimado(db, cita, pid)
        res.append(d)
    return res


def _cambio_de_pago(db, cita, pid):
    """Pago anterior (la última oferta que aceptó) y nuevo pago con su huella, solo de este profesional."""
    import acuerdos
    import pagos
    antes = acuerdos.oferta_vigente(db, cita['id'], pid)
    nuevo = acuerdos.oferta_mostrada(db, cita, pid)
    txt, nota = _texto_pago(nuevo)
    a, b = (antes or {}).get('neto_centavos'), (nuevo or {}).get('neto')
    return {'anterior': pagos.formatear(a) if a is not None else 'por definir', 'nuevo': txt, 'nota': nota,
            'sentido': '' if a is None or b is None else ('sube' if b > a else 'baja' if b < a else ''),
            'oferta': nuevo['huella'] if nuevo else ''}


def cita_de(db, cuenta, cita_id, ahora):
    """Ficha de una cita solo para su responsable vigente (la persona anterior pierde el acceso al relevo)."""
    for d in agenda_de(db, cuenta, ahora):
        if d['cita_id'] == cita_id:
            return d
    return None


def resumen_de(db, cuenta, desde, hasta):
    """Servicios completados por este profesional en el periodo (por fecha de servicio). Sin importes."""
    filas = db.execute('SELECT c.fecha, c.servicio, c.estado FROM citas c JOIN cita_responsables r ON r.cita_id = c.id '
                       'WHERE r.profesional_id=?', (cuenta['profesional_id'],)).fetchall()
    n = 0
    for f in filas:
        fecha = reservas.normalizar_fecha(f['fecha']) or ''
        if reservas.normalizar(f['estado']) == 'completada' and desde.isoformat() <= fecha <= hasta.isoformat():
            n += 1
    return {'completados': n, 'desde': desde, 'hasta': hasta}


def historial_de(db, cuenta, desde, hasta):
    """Revisión 0018 · portal: historial PROPIO (citas completadas en las que fue responsable) y, con liquidaciones
    simuladas, su remuneración: «final» solo si está en una liquidación cerrada a SU nombre; si no, la calculada con
    la regla única o el motivo de revisión. Nunca muestra datos del cliente, comisiones de otros ni importes ajenos."""
    import acuerdos
    import liquidaciones as LQ
    import pagos
    pid = cuenta['profesional_id']
    filas = db.execute('SELECT c.* FROM citas c JOIN cita_responsables r ON r.cita_id = c.id WHERE r.profesional_id=? '
                       'ORDER BY c.fecha DESC, c.hora DESC', (pid,)).fetchall()
    liq_on = LQ.activo(db)
    res = []
    for f in filas:
        c = dict(f)
        fecha = reservas.normalizar_fecha(c['fecha']) or ''
        if reservas.normalizar(c['estado']) != 'completada' or not desde.isoformat() <= fecha <= hasta.isoformat():
            continue
        x = {'cita_id': c['id'], 'fecha': _fecha_txt(fecha), 'hora': c.get('hora'),
             'servicio': PR.servicio_corto(c.get('servicio')), 'remuneracion': None, 'estado_pago': None}
        if liq_on:
            final = db.execute("SELECT l.neto_profesional FROM liquidacion_lineas l JOIN liquidaciones q "
                               "ON q.id=l.liquidacion_id WHERE l.cita_id=? AND l.vigente=1 AND q.profesional_id=? "
                               "AND q.estado='cerrada'", (c['id'], pid)).fetchone()
            if final:
                x['remuneracion'], x['estado_pago'] = pagos.formatear(final[0]), 'final (simulada)'
            else:
                linea, motivo = LQ.evaluar_cita(db, c, pid)
                if linea:
                    x['remuneracion'], x['estado_pago'] = pagos.formatear(linea['neto_profesional']), 'por liquidar'
                else:
                    x['estado_pago'] = 'en revisión por NomadCuts'
        res.append(x)
    return res


# ── Acciones del profesional ──────────────────────────────────

def _propia(db, cuenta, prop_id):
    p = db.execute('SELECT * FROM propuestas WHERE id=?', (prop_id,)).fetchone()
    if p is None or p['profesional_id'] != cuenta['profesional_id']:
        raise PortalInvalido('no_es_tuya')
    return dict(p)


def responder_disponible(db, cuenta, prop_id, condiciones_vistas, puede_servicio, puede_traslado, ahora,
                         oferta_vista=None):
    """«Puedo atenderla»: registra disponibilidad (no aceptación definitiva). Revalida todo en la misma
    transacción. Devuelve True (registrada o reconfirmada) o False (reintento con las mismas condiciones)."""
    _exigir(db)
    if not (puede_servicio and puede_traslado):
        raise PortalInvalido('confirmaciones')

    def op():
        if not puede_responder(db, cuenta):
            raise PortalInvalido('perfil_no_activo')
        p = _propia(db, cuenta, prop_id)
        if p['estado'] != 'pendiente':
            raise PortalInvalido('propuesta_no_pendiente')
        import sugerencias
        if sugerencias.vencida(db, prop_id, ahora):                # UX-03: el plazo manda aunque la página siga abierta
            raise PortalInvalido('propuesta_vencida')
        cita = PR._cita_abierta(db, p['cita_id'], ahora)
        if not PR.zona_compartible(p['zona'], cita) or not PR.servicio_efectivo(cita, p['revision_servicio']):
            raise PortalInvalido('zona_por_revisar')
        PR._validar_prof(db, PR.obtener(db, p['profesional_id']), cita, p['revision_servicio'])
        cond = PR.condiciones(cita, p)
        previa = PR.respuesta(db, prop_id)
        import acuerdos
        if previa and previa['condiciones'] == cond and not PR.cambios_respuesta(db, p, cita) and \
                not acuerdos.remuneracion_cambiada(db, cita, p['profesional_id']):
            return False                                          # doble clic / reintento
        if PR.clave_reconfirmacion(cond, PR.revision_vigente(db, cita)) != condiciones_vistas:
            raise PortalInvalido('condiciones_cambiaron')
        oferta = _verificar_oferta(db, cita, p['profesional_id'], prop_id, oferta_vista)   # revisión 0019 · 1
        import agenda
        try:                                                      # auditoría · H3: proteger su hueco al responder
            agenda.proteger(db, p['cita_id'], cuenta['profesional_id'], ahora, f"portal:{cuenta['usuario']}",
                            'El profesional indicó que puede atender')
        except agenda.SinCapacidad:
            raise PortalInvalido('sin_capacidad')
        rev = PR.asegurar_revision(db, cita, f"portal:{cuenta['usuario']}", ahora, 'Respuesta del profesional')
        if previa:
            db.execute('UPDATE propuesta_respuestas SET condiciones=?, veces=veces+1, respondida_en=?, cuenta_id=?, '
                       'revision=? WHERE propuesta_id=?', (cond, PR._txt(ahora), cuenta['id'], rev, prop_id))
            _evento(db, ahora, 'reconfirmar', cuenta=cuenta, cita_id=p['cita_id'], propuesta_id=prop_id)
        else:
            db.execute('INSERT INTO propuesta_respuestas (propuesta_id, cuenta_id, profesional_id, condiciones, '
                       'respondida_en, revision) VALUES (?, ?, ?, ?, ?, ?)',
                       (prop_id, cuenta['id'], cuenta['profesional_id'], cond, PR._txt(ahora), rev))
            _evento(db, ahora, 'disponible', cuenta=cuenta, cita_id=p['cita_id'], propuesta_id=prop_id)
        import liquidaciones as LQ
        if LQ.activo(db):                                         # revisión 0018 · D: la oferta que vio y aceptó
            acuerdos.registrar_oferta(db, dict(db.execute('SELECT * FROM citas WHERE id=?', (p['cita_id'],)).fetchone()),
                                      p['profesional_id'], 'respuesta', f"portal:{cuenta['usuario']}", ahora, prop_id,
                                      mostrada=oferta)
        return True
    return PR._transaccion(db, op)


def declinar(db, cuenta, prop_id, motivo, detalle, ahora):
    """El profesional declina: la propuesta queda rechazada con su motivo (misma regla que el flujo del
    administrador). La reserva, el pago y el responsable vigente no cambian."""
    _exigir(db)
    if motivo not in PR.MOTIVOS_RECHAZO or (motivo == 'otro' and not ' '.join((detalle or '').split())):
        raise PortalInvalido('motivo')

    def verificar(p):
        if not puede_actuar(db, cuenta):
            raise PortalInvalido('perfil_no_activo')
        if p['profesional_id'] != cuenta['profesional_id']:
            raise PortalInvalido('no_es_tuya')

    def registrar(p):
        _evento(db, ahora, 'declinar', cuenta=cuenta, cita_id=p['cita_id'], propuesta_id=p['id'], detalle=motivo)
    return PR.rechazar(db, prop_id, motivo, detalle, _quien(cuenta), ahora, verificar=verificar, registrar=registrar)


def solicitar_relevo(db, cuenta, cita_id, motivo, detalle, ahora):
    """Imprevisto: el responsable sigue a cargo hasta que el administrador resuelva el relevo."""
    _exigir(db)
    detalle = ' '.join((detalle or '').split())[:200]
    if motivo not in PR.MOTIVOS_RECHAZO or (motivo == 'otro' and not detalle):
        raise PortalInvalido('motivo')

    def op():
        if not puede_actuar(db, cuenta):
            raise PortalInvalido('perfil_no_activo')
        cita = PR._cita_abierta(db, cita_id, ahora)
        r = PR.responsable(db, cita_id)
        if r is None or r['profesional_id'] != cuenta['profesional_id']:
            raise PortalInvalido('no_es_tuya')
        abierto = PR.relevo_abierto(db, cita_id)
        if abierto:
            if abierto['profesional_id'] == cuenta['profesional_id'] and abierto['motivo'] == motivo:
                return False
            raise PortalInvalido('relevo_abierto')
        db.execute("INSERT INTO relevo_solicitudes (cita_id, profesional_id, cuenta_id, motivo, detalle, estado, "
                   "creada_en) VALUES (?, ?, ?, ?, ?, 'abierta', ?)",
                   (cita['id'], cuenta['profesional_id'], cuenta['id'], motivo, detalle, PR._txt(ahora)))
        _evento(db, ahora, 'relevo_solicitado', cuenta=cuenta, cita_id=cita_id, detalle=motivo)
        return True
    return PR._transaccion(db, op)


# ── Acciones del administrador ligadas al portal ──────────────

def registrar_conformidad(db, prop_id, tipo, nota, admin, ahora, vista=None):
    """02B.1 · conformidad del cliente con ESTA PROPUESTA y SUS CONDICIONES ACTUALES (fecha, hora, servicio, zona,
    duración y precio). No es consentimiento comercial. Otra propuesta —aunque vuelva la misma persona— o un
    cambio de condiciones exigen una conformidad nueva; las anteriores quedan en el historial. Se admite para la
    propuesta pendiente o para la propuesta de origen de la asignación vigente (regularización)."""
    _exigir(db)
    if tipo not in TIPOS_CONFORMIDAD:
        raise PortalInvalido('motivo')
    nota = ' '.join((nota or '').split())[:200]

    def op():
        p = PR._propuesta(db, prop_id)
        c = PR._cita_abierta(db, p['cita_id'])
        return insertar_conformidad(db, p, c, tipo, nota, admin, ahora, vista=vista)
    return PR._transaccion(db, op)


def propuesta_admite_conformidad(db, p):
    """La propuesta pendiente, o la de origen de la asignación firme vigente (regularización)."""
    s = PR.condiciones_asignacion(db, p['cita_id'])
    origen_vigente = p['estado'] == 'aceptada' and s is not None and s['propuesta_id'] == p['id']
    return p['estado'] == 'pendiente' or origen_vigente


def insertar_conformidad(db, p, c, tipo, nota, admin, ahora, vista=None):
    """Escritura de la conformidad DENTRO de una transacción ya abierta (panel o cliente): sin commit propio.
    Devuelve False en un reintento con las mismas condiciones y revisión."""
    if tipo not in TIPOS_CONFORMIDAD:
        raise PortalInvalido('motivo')
    nota = ' '.join((nota or '').split())[:200]
    actual = PR.condiciones_cliente(c, p)
    if db.execute('SELECT 1 FROM propuesta_conformidades WHERE propuesta_id=? AND revision=? AND condiciones=?',
                  (p['id'], PR.revision_vigente(db, c), actual)).fetchone():
        return False                                              # reintento / doble clic (misma revisión)
    if not propuesta_admite_conformidad(db, p):
        raise PortalInvalido('propuesta_no_pendiente')
    PR.comprobar_vista(db, p, c, vista)
    fecha, hora, servicio, zona, duracion, centavos = actual.split('|')
    rev = PR.asegurar_revision(db, c, admin, ahora, 'Conformidad del cliente')
    db.execute('INSERT INTO propuesta_conformidades (propuesta_id, cita_id, profesional_id, tipo, nota, fecha, hora, '
               'servicio, zona, duracion, precio_centavos, condiciones, registrada_por, registrada_en, revision) '
               'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
               (p['id'], p['cita_id'], p['profesional_id'], tipo, nota, fecha, hora, servicio, zona, int(duracion),
                int(centavos), actual, admin, PR._txt(ahora), rev))
    _evento(db, ahora, 'conformidad', rol='administrador', usuario=admin, cita_id=p['cita_id'], propuesta_id=p['id'],
            detalle=f"{tipo} · profesional #{p['profesional_id']}")
    return True


def confirmar_cambios(db, cuenta, cita_id, condiciones_vistas, ahora, oferta_vista=None):
    """02B.1 · el responsable confirma en el portal las nuevas condiciones de SU asignación vigente (fecha, hora,
    servicio, zona o duración; el precio del cliente no se le muestra). No cambia responsable, reserva ni pago:
    solo deja la evidencia para que el administrador regularice. Revisión 0019 · 2: si cambia su remuneración, ve
    su pago anterior y el nuevo, y el formulario debe corresponder al nuevo importe vigente."""
    _exigir(db)

    def op():
        if not puede_responder(db, cuenta):
            raise PortalInvalido('perfil_no_activo')
        c = PR._cita_abierta(db, cita_id, ahora)
        r = PR.responsable(db, cita_id)
        if r is None or r['profesional_id'] != cuenta['profesional_id']:
            raise PortalInvalido('no_es_tuya')
        sit = PR.situacion_asignacion(db, c, r)
        if not sit['cambios_prof']:
            return False
        if sit['reconfirmada'] and sit['clave_prof'] == condiciones_vistas:
            return False                                          # reintento
        if sit['clave_prof'] != condiciones_vistas:
            raise PortalInvalido('condiciones_cambiaron')
        oferta = None
        if 'remuneracion' in sit['cambios_prof']:                 # revisión 0019 · 2: el nuevo importe mostrado
            oferta = _verificar_oferta(db, c, cuenta['profesional_id'], None, oferta_vista)
        rev = PR.asegurar_revision(db, c, f"portal:{cuenta['usuario']}", ahora, 'Reconfirmación del profesional')
        db.execute('INSERT INTO asignacion_reconfirmaciones (cita_id, version, profesional_id, cuenta_id, condiciones, '
                   'registrada_en, revision) VALUES (?, ?, ?, ?, ?, ?, ?)',
                   (cita_id, sit['snapshot']['version'], cuenta['profesional_id'], cuenta['id'], sit['condiciones_prof'],
                    PR._txt(ahora), rev))
        _evento(db, ahora, 'reconfirmar', cuenta=cuenta, cita_id=cita_id,
                detalle='Nuevas condiciones de la asignación: ' + ', '.join(PR.ETIQUETA_CAMPO[x] for x in sit['cambios_prof']))
        if 'remuneracion' in sit['cambios_prof']:                 # revisión 0018 · D: aceptó su nuevo neto
            import acuerdos
            acuerdos.registrar_oferta(db, dict(db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone()),
                                      cuenta['profesional_id'], 'reconfirmacion', f"portal:{cuenta['usuario']}", ahora,
                                      mostrada=oferta)
        return True
    return PR._transaccion(db, op)


def resolver_relevo(db, relevo_id, resolucion, admin, ahora):
    """Cierra una solicitud sin cambiar al responsable (p. ej. el profesional sí podrá llegar)."""
    _exigir(db)
    resolucion = ' '.join((resolucion or '').split())[:200]
    if not resolucion:
        raise PortalInvalido('motivo')

    def op():
        cur = db.execute("UPDATE relevo_solicitudes SET estado='resuelta', resuelta_en=?, resuelta_por=?, resolucion=? "
                         "WHERE id=? AND estado='abierta'", (PR._txt(ahora), admin, resolucion, relevo_id))
        if cur.rowcount != 1:
            return False
        f = db.execute('SELECT cita_id FROM relevo_solicitudes WHERE id=?', (relevo_id,)).fetchone()
        _evento(db, ahora, 'relevo_resuelto', rol='administrador', usuario=admin, cita_id=f['cita_id'], detalle=resolucion)
        import agenda                                             # revisión 0018 · B: resuelto en contra
        agenda.liberar_candidato(db, f['cita_id'], ahora)
        return True
    return PR._transaccion(db, op)


def _precio_txt(centavos):
    return f'${centavos // 100}' if centavos % 100 == 0 else f'${centavos / 100:.2f}'


def texto_conformidad(cita, nombre, servicio=None, cambio=False):
    """Texto para copiar manualmente (sin envío automático) con las condiciones VIGENTES y una pregunta
    explícita. No afirma que «se mantienen» servicio y precio: los enumera."""
    servicio = servicio or PR.servicio_efectivo(cita) or 'el servicio acordado'
    inicio = 'Hubo un cambio en tu cita. ' if cambio else ''
    return (f'Hola, soy Jesús de NomadCuts. {inicio}Tu cita queda el '
            f'{_fecha_txt(reservas.normalizar_fecha(cita.get("fecha")) or "")} a las {cita.get("hora")}: '
            f'{servicio}, {_precio_txt(PR.precio_centavos(cita))}. Puede atenderte {nombre}, profesional de nuestro '
            f'equipo. ¿Aceptas que te atienda {nombre} en estas condiciones, o prefieres que revisemos otro horario?')


def eventos_cita(db, cita_id):
    if not disponible(db):
        return []
    return [dict(f) for f in db.execute('SELECT * FROM portal_eventos WHERE cita_id=? ORDER BY id DESC', (cita_id,)).fetchall()]


ACCIONES_PORTAL = {'disponible': 'Respondió en el portal: puede atenderla', 'reconfirmar': 'Reconfirmó en el portal',
                   'declinar': 'Declinó en el portal', 'relevo_solicitado': 'Pidió relevo en el portal',
                   'relevo_resuelto': 'Relevo resuelto', 'conformidad': 'Conformidad del cliente registrada'}


def hoy_y_periodo(ahora):
    hoy = PR._hoy(ahora)
    return hoy, hoy.replace(day=1), hoy
