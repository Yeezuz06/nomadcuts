"""
Área del cliente (documento maestro · W2). Activable con WEB_NUEVA + migración 0016.

· Reserva sin cuenta → acceso limitado a ESA cita (token aleatorio; solo se guarda su hash; caduca; revocable).
· Cuenta opcional: se vincula al historial de un teléfono SOLO tras verificar un código entregado a ese número
  (en local, bandeja simulada). Saber el teléfono o el correo no da acceso. Contraseña con hash.
· El cliente ve solo lo suyo: sus citas (por teléfono verificado o por su enlace), nunca importes ni notas de otros.
  Ni dirección exacta ni notas internas se muestran en el enlace: solo lo que el propio cliente envió.
· Aceptar al profesional propuesto registra la conformidad de 02B.1 (no se duplica: misma función, mismo control
  de reintento). Rechazar conserva la solicitud y el abono y avisa a Jesús para acordar una alternativa.
· Permisos separados: la sesión de cliente usa su propia clave (`cliente`) y versión; no abre panel ni portal.
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from werkzeug.security import check_password_hash, generate_password_hash

import config
import crm
import db as dbmod
import pagos
import reservas

ACCESO_DIAS = 120                    # demo: vigencia del enlace de una cita
CODIGO_MIN = 15
CODIGO_INTENTOS = 5
METODO_HASH = 'pbkdf2:sha256:600000'

MENSAJES = {
    'sin_migracion': 'El área del cliente necesita la migración 0016.',
    'telefono': 'Escribe un número de WhatsApp válido.',
    'codigo': 'Código incorrecto o vencido. Pide uno nuevo.',
    'clave': 'La contraseña debe tener al menos 10 caracteres.',
    'credenciales': 'Teléfono o contraseña incorrectos.',
    'ya_tiene_cuenta': 'Ese número ya tiene cuenta. Entra con tu contraseña.',
    'sin_propuesta': 'No hay un profesional propuesto pendiente de tu respuesta.',
    'estado': 'Esta cita ya no admite cambios desde aquí.',
    'motivo': 'Cuéntanos brevemente el motivo.',
    'ya_respondida': 'Ya respondiste a esta propuesta.',
    'version': 'Este formulario está incompleto o es de una versión anterior. Revisa los datos actuales y vuelve a responder.',
    'condiciones_cambiaron': 'Algo cambió desde que abriste esta página. Revisa los datos actualizados y vuelve a responder.',
    'accion': 'No se pudo completar la acción.',
    'sin_capacidad': 'Esa persona ya no tiene hueco a esta hora. Tu solicitud y lo que hayas pagado se conservan: NomadCuts te propondrá otra persona u otro horario.',
}
CAMPO_CLIENTE = {'profesional': 'la persona propuesta', 'fecha': 'la fecha', 'hora': 'la hora', 'servicio': 'el servicio',
                 'zona': 'la zona', 'duracion': 'la duración', 'precio': 'el precio', 'condiciones': 'las condiciones'}
ESTADO_PROFESIONAL = {
    'solicitado': 'Solicitado por ti: NomadCuts confirmará si está disponible.',
    'propuesto': 'NomadCuts te propone a {nombre}. Falta tu respuesta (abajo).',
    'aceptado': 'Ya aceptaste a {nombre}. NomadCuts confirmará quién te atiende.',
    'confirmado': 'Confirmado.',
    'por_asignar': 'NomadCuts asignará a la persona adecuada.',
    'rechazado': 'Pediste otra persona: NomadCuts te propondrá una alternativa.',
}
ABIERTAS = ('pendiente_pago', 'por_revisar', 'confirmada', 'pendiente')


class ClienteInvalido(Exception):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(MENSAJES.get(codigo, codigo))


def disponible(db):
    try:
        return dbmod.tiene_tabla(db, 'accesos_cita')
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


def activo(db):
    return bool(getattr(config, 'WEB_NUEVA', False)) and disponible(db)


def _exigir(db):
    if not disponible(db):
        raise ClienteInvalido('sin_migracion')


def _txt(ahora):
    return ahora.isoformat(timespec='seconds')


def _hash(valor):
    return hashlib.sha256(valor.encode()).hexdigest()


def _momento(texto):
    return datetime.fromisoformat(texto)


# ── Acceso limitado a una cita ───────────────────────────────

def crear_acceso(db, cita_id, ahora):
    """Dentro de la transacción de la reserva. Devuelve el token en claro (solo esta vez)."""
    token = secrets.token_urlsafe(24)
    db.execute('INSERT INTO accesos_cita (cita_id, token_hash, creado_en, expira_en) VALUES (?, ?, ?, ?)',
               (cita_id, _hash(token), _txt(ahora), _txt(ahora + timedelta(days=ACCESO_DIAS))))
    return token


def cita_por_token(db, token, ahora):
    if not token or not disponible(db) or len(token) > 100:
        return None
    f = db.execute('SELECT * FROM accesos_cita WHERE token_hash=?', (_hash(token),)).fetchone()
    if not f or f['revocado_en'] or _momento(f['expira_en']) < ahora:
        return None
    c = db.execute('SELECT * FROM citas WHERE id=?', (f['cita_id'],)).fetchone()
    return dict(c) if c else None


def revocar_accesos(db, cita_id, ahora):
    db.execute('UPDATE accesos_cita SET revocado_en=? WHERE cita_id=? AND revocado_en IS NULL', (_txt(ahora), cita_id))


# ── Cuenta opcional con verificación ─────────────────────────

def pedir_codigo(db, telefono, ahora):
    """Genera un código de 6 dígitos y lo «entrega» por la bandeja simulada. La respuesta no revela si hay historial."""
    _exigir(db)
    tel = crm.normalizar_tel(telefono)
    if not tel:
        raise ClienteInvalido('telefono')
    import avisos_cola
    codigo = f'{secrets.randbelow(10**6):06d}'
    dbmod.iniciar_transaccion(db)
    try:
        db.execute('UPDATE codigos_cliente SET usado_en=? WHERE tel=? AND usado_en IS NULL', (_txt(ahora), tel))
        db.execute('INSERT INTO codigos_cliente (tel, codigo_hash, creado_en, expira_en) VALUES (?, ?, ?, ?)',
                   (tel, _hash(f'{tel}:{codigo}'), _txt(ahora), _txt(ahora + timedelta(minutes=CODIGO_MIN))))
        avisos_cola.encolar_codigo(db, tel, codigo, ahora)
        db.commit()
    except Exception:
        db.rollback()
        raise
    avisos_cola.entregar_simulados(db, ahora)
    return tel


def _consumir_codigo(db, tel, codigo, ahora):
    f = db.execute('SELECT * FROM codigos_cliente WHERE tel=? AND usado_en IS NULL ORDER BY id DESC', (tel,)).fetchone()
    if not f or _momento(f['expira_en']) < ahora or f['intentos'] >= CODIGO_INTENTOS:
        return False
    if not hmac.compare_digest(f['codigo_hash'], _hash(f'{tel}:{(codigo or "").strip()}')):
        db.execute('UPDATE codigos_cliente SET intentos=intentos+1 WHERE id=?', (f['id'],))
        return False
    db.execute('UPDATE codigos_cliente SET usado_en=? WHERE id=?', (_txt(ahora), f['id']))
    return True


def crear_cuenta(db, telefono, codigo, clave, nombre, ahora):
    """Verifica el código y crea la cuenta vinculada a ese teléfono. Devuelve la cuenta."""
    _exigir(db)
    tel = crm.normalizar_tel(telefono)
    if not tel:
        raise ClienteInvalido('telefono')
    if len(clave or '') < 10:
        raise ClienteInvalido('clave')
    dbmod.iniciar_transaccion(db)
    try:
        if db.execute('SELECT 1 FROM cuentas_cliente WHERE tel=?', (tel,)).fetchone():
            raise ClienteInvalido('ya_tiene_cuenta')
        ok = _consumir_codigo(db, tel, codigo, ahora)
        if not ok:
            db.commit()                                   # guarda el intento fallido
            raise ClienteInvalido('codigo')
        cur = db.execute('INSERT INTO cuentas_cliente (tel, nombre, clave_hash, verificada_en, creada_en) '
                         'VALUES (?, ?, ?, ?, ?)', (tel, ' '.join((nombre or '').split())[:60],
                                                    generate_password_hash(clave, method=METODO_HASH),
                                                    _txt(ahora), _txt(ahora)))
        db.commit()
        return cuenta(db, cur.lastrowid)
    except ClienteInvalido:
        raise
    except Exception:
        db.rollback()
        if db.execute('SELECT 1 FROM cuentas_cliente WHERE tel=?', (tel,)).fetchone():
            raise ClienteInvalido('ya_tiene_cuenta')        # alta simultánea del mismo número: gana una
        raise


def entrar(db, telefono, clave):
    tel = crm.normalizar_tel(telefono)
    f = db.execute('SELECT * FROM cuentas_cliente WHERE tel=?', (tel,)).fetchone() if tel and disponible(db) else None
    if not f or not check_password_hash(f['clave_hash'], clave or ''):
        raise ClienteInvalido('credenciales')
    return dict(f)


def cuenta(db, cid):
    f = db.execute('SELECT id, tel, nombre, version, verificada_en FROM cuentas_cliente WHERE id=?', (cid,)).fetchone()
    return dict(f) if f else None


def sesion_valida(db, datos):
    """datos = session['cliente'] = {'id', 'version'}. Cuenta inexistente o versión distinta → None."""
    if not datos or not disponible(db):
        return None
    c = cuenta(db, datos.get('id'))
    if not c or c['version'] != datos.get('version'):
        return None
    return c


# ── Lo que ve el cliente ─────────────────────────────────────

def desglose(db, cita):
    """Servicio, descuento, recargo y total (centavos) + la presentación ÚNICA del cobro (UX-02, cobro.presentar):
    lo pactado, lo verificado, lo que está por verificar, lo que queda a favor y lo que falta."""
    import cobro
    servicio = next((p for v, _, p in crm.SERVICIOS if v == cita['servicio']), None)
    base = pagos.centavos_de_precio(servicio) if servicio is not None else pagos.centavos_de_precio(cita.get('precio'))
    import niveles
    n = niveles.de_cita(db, cita.get('id'))                    # la cita se pidió con el precio de ese nivel
    base = n['lista_centavos'] if n and servicio is not None else base
    recargo = int(cita.get('recargo_centavos') or 0)
    total = pagos.centavos_de_precio(cita.get('precio'))
    descuento = max((base or 0) + recargo - (total or 0), 0) if total is not None else 0
    p = cobro.presentar(cita, cobro.resumen(db, cita))
    return {'servicio': base or 0, 'descuento': descuento, 'recargo': recargo, 'total': total,
            'recibido': p['recibido'], 'por_verificar': p['por_verificar'], 'f': pagos.formatear, 'cobro': p}


def _con_condiciones(db):
    from migraciones._base import columnas
    return disponible(db) and 'condiciones' in columnas(db, 'postgres' if reservas.es_postgres(db) else 'sqlite',
                                                        'cliente_decisiones')


def _por_revision(db):
    """Revisión 0018 · C: con 0019 la decisión se identifica por propuesta, REVISIÓN y condiciones."""
    return dbmod.tiene_tabla(db, 'remuneracion_ofertas')


def _decision_para(db, prop_id, condiciones, revision=None):
    """Respuesta del cliente a ESTA propuesta con ESTAS condiciones en ESTA revisión (o None). Volver a un precio u
    horario anterior en una revisión nueva exige una decisión nueva. Sin 0019: por condiciones (0017); sin 0017: la
    última de la propuesta. Las decisiones históricas sin revisión conocida nunca valen para una revisión actual."""
    if not disponible(db):
        return None
    if _con_condiciones(db) and _por_revision(db) and revision is not None:
        f = db.execute('SELECT decision FROM cliente_decisiones WHERE propuesta_id=? AND condiciones=? AND revision=?',
                       (prop_id, condiciones, int(revision))).fetchone()
    elif _con_condiciones(db):
        f = db.execute('SELECT decision FROM cliente_decisiones WHERE propuesta_id=? AND condiciones=? '
                       'ORDER BY id DESC LIMIT 1', (prop_id, condiciones)).fetchone()
    else:
        f = db.execute('SELECT decision FROM cliente_decisiones WHERE propuesta_id=? ORDER BY id DESC LIMIT 1',
                       (prop_id,)).fetchone()
    return f[0] if f else None


def _vista(cita, prop, condiciones, revision):
    partes = (cita['id'], cita.get('estado'), prop['id'], prop['estado'], prop['profesional_id'], condiciones, revision)
    return hashlib.sha256('|'.join(map(str, partes)).encode()).hexdigest()[:16]


def decision_pendiente(db, cita):
    """Qué debe responder el cliente AHORA (lectura): la propuesta pendiente o, tras una asignación firme que cambió,
    la propuesta de origen (regularización). Devuelve None si no hay nada que responder."""
    import profesionales as PR
    if not PR.disponible(db) or not PR.activo(db):
        return None
    tipo, prop = 'propuesta', PR.pendiente(db, cita['id'])
    if prop is None:
        resp = PR.responsable(db, cita['id'])
        sit = PR.situacion_asignacion(db, cita, resp) if resp else None
        reg = PR.regularizacion(db, cita, resp, sit) if sit else None
        if not reg or 'cliente' not in reg.get('falta', []):
            return None
        tipo, prop = 'reconsulta', PR._propuesta(db, sit['snapshot']['propuesta_id'])
        base = {'zona': sit['snapshot']['zona'] or '', 'revision_servicio': PR.equivalencia_vigente(
            db, cita['id'], resp['profesional_id'])}
        prop = dict(prop, zona=base['zona'], revision_servicio=base['revision_servicio'])
    cond = PR.condiciones_cliente(cita, prop)
    rev = PR.revision_vigente(db, cita)
    return {'tipo': tipo, 'propuesta': prop, 'condiciones': cond, 'revision': rev,
            'vista': _vista(cita, prop, cond, rev), 'respuesta': _decision_para(db, prop['id'], cond, rev)}


def estado_profesional(db, cita):
    """('solicitado'|'propuesto'|'confirmado'|'por_asignar'|'rechazado', nombre público o None, propuesta)."""
    import profesionales as PR
    if not PR.disponible(db):
        return 'por_asignar', None, None
    resp = PR.responsable(db, cita['id'])
    prop = PR.pendiente(db, cita['id'])
    if prop:
        d = decision_pendiente(db, cita) if PR.activo(db) else None
        cond = d['condiciones'] if d else PR.condiciones_cliente(cita, prop)
        rev = d['revision'] if d else PR.revision_vigente(db, cita)
        decision = _decision_para(db, prop['id'], cond, rev)
        if decision == 'rechaza':
            return 'rechazado', None, None
        nombre = _nombre_publico(db, PR.obtener(db, prop['profesional_id']))
        if decision == 'acepta':                          # UX-01: la respuesta VIGENTE manda, no la falta de formulario
            return 'aceptado', nombre, prop
        return 'propuesto', nombre, prop
    if resp:
        p = PR.obtener(db, resp['profesional_id'])
        return 'confirmado', _nombre_publico(db, p), None
    import agenda
    ret = agenda.retencion(db, cita['id'])
    if ret and ret.get('estado') == 'activa' and 'elegido por el cliente' in (ret.get('motivo_orden') or ''):          # agenda múltiple: horario retenido para una persona, sin confirmar
        return 'solicitado', _nombre_publico(db, PR.obtener(db, ret['profesional_id'])), None
    return 'por_asignar', None, None


def _nombre_publico(db, p):
    if not p:
        return None
    if dbmod.tiene_tabla(db, 'perfiles_publicos'):
        f = db.execute("SELECT nombre_publico FROM perfiles_publicos WHERE profesional_id=? AND estado='aprobado'",
                       (p['id'],)).fetchone()
        if f:
            return f[0]
    return p['nombre'].split()[0]                     # solo el nombre de pila, nunca contacto


def vista_cita(db, cita, ahora):
    """Datos que el CLIENTE de esta cita puede ver. Sin notas internas, sin datos de otros clientes."""
    est, nombre, prop = estado_profesional(db, cita)
    import profesionales as PR
    abierta = reservas.normalizar(cita['estado']) in ABIERTAS
    resena = None
    if dbmod.tiene_tabla(db, 'resenas_verificadas'):
        f = db.execute('SELECT estrellas, estado FROM resenas_verificadas WHERE cita_id=?', (cita['id'],)).fetchone()
        resena = dict(f) if f else None
    return {'id': cita['id'], 'servicio': PR.servicio_corto(cita['servicio']), 'fecha': cita['fecha'], 'hora': cita['hora'],
            'estado': reservas.normalizar(cita['estado']), 'abierta': abierta, 'desglose': desglose(db, cita),
            'profesional': {'estado': est, 'texto': ESTADO_PROFESIONAL[est].format(nombre=nombre or 'la persona propuesta'),
                            'nombre': nombre,
                            'propuesta_id': prop['id'] if prop else None},
            'decision': _decision_visible(db, cita, abierta),
            'puede_resenar': reservas.normalizar(cita['estado']) == 'completada' and resena is None,
            'resena': resena, **_eleccion(db, cita, abierta, ahora), **_extras_cliente(db, cita, abierta)}


def _eleccion(db, cita, abierta, ahora):
    """UX-03: situación de la solicitud a la persona elegida y alternativas (sin motivos internos)."""
    import sugerencias
    return {'eleccion': sugerencias.estado_cliente(db, cita, ahora) if abierta else None}


BLOQUEOS_CLIENTE = {
    # UX-02: lo relativo al dinero lo dice la presentación única del cobro (nunca el estado del horario)
    'por_revisar': 'NomadCuts está revisando tu solicitud (horario, zona y quién te atiende).',
    'en_revision': 'Cambiaron datos de tu cita y NomadCuts está revisándolos con el profesional. Tu horario se mantiene.',
}


def _extras_cliente(db, cita, abierta):
    """Auditoría · P2: soporte, favorito, cambio pendiente y la CAUSA de un bloqueo en lenguaje claro."""
    import profesionales as PR
    estado = reservas.normalizar(cita['estado'])
    bloqueo = BLOQUEOS_CLIENTE.get(estado) if abierta else None
    if abierta and estado == 'confirmada' and PR.activo(db):
        resp = PR.responsable(db, cita['id'])
        if resp and PR.en_revision(db, cita['id'], resp):
            bloqueo = BLOQUEOS_CLIENTE['en_revision']
    cambio = None
    import reprogramacion
    if abierta and reprogramacion.disponible(db):
        sol = reprogramacion.solicitud_abierta(db, cita['id'])
        cambio = {'fecha': sol['fecha_nueva'], 'hora': sol['hora_nueva']} if sol else None
    casos = []
    if dbmod.tiene_tabla(db, 'casos_soporte'):
        casos = [{'tipo': f['tipo'], 'estado': f['estado'], 'resolucion': f['resolucion']} for f in db.execute(
            'SELECT tipo, estado, resolucion FROM casos_soporte WHERE cita_id=? ORDER BY id', (cita['id'],)).fetchall()]
    favorito = None
    if estado == 'completada' and dbmod.tiene_tabla(db, 'cliente_preferencias'):
        import acuerdos
        quien = acuerdos.prestador(db, cita['id']) if acuerdos.disponible(db) else None
        resp = PR.responsable(db, cita['id']) if dbmod.tiene_tabla(db, 'cita_responsables') else None
        pid = (quien or resp or {}).get('profesional_id')
        if pid:
            p = PR.obtener(db, pid)
            favorito = {'profesional_id': pid, 'nombre': _nombre_publico(db, p)} if p else None
    return {'bloqueo': bloqueo, 'cambio_pendiente': cambio, 'soporte': casos,
            'puede_soporte': dbmod.tiene_tabla(db, 'casos_soporte'), 'favorito': favorito}


def _decision_visible(db, cita, abierta):
    """Formulario de aceptación: solo si hay algo que responder y aún no se respondió a ESTAS condiciones."""
    if not abierta:
        return None
    d = decision_pendiente(db, cita)
    if not d or d['respuesta']:
        return None
    import profesionales as PR
    fecha, hora, servicio, zona, duracion, centavos = d['condiciones'].split('|')
    return {'tipo': d['tipo'], 'propuesta_id': d['propuesta']['id'], 'vista': d['vista'], 'condiciones': d['condiciones'],
            'revision': d['revision'],
            'nombre': _nombre_publico(db, PR.obtener(db, d['propuesta']['profesional_id'])),
            'fecha': fecha, 'hora': hora, 'servicio': PR.servicio_corto(servicio),
            'zona': PR.zona_publica(db, cita, zona.split(' [z')[0]) or 'por confirmar',
            'duracion': duracion, 'total': pagos.formatear(int(centavos))}


def citas_de(db, tel, ahora):
    """Próximas e historial del teléfono VERIFICADO de la cuenta."""
    filas = [dict(f) for f in db.execute('SELECT * FROM citas WHERE tel=? ORDER BY fecha DESC, hora DESC', (tel,)).fetchall()]
    hoy = ahora.date().isoformat()
    prox = [vista_cita(db, c, ahora) for c in filas
            if reservas.normalizar(c['estado']) in ABIERTAS and (reservas.normalizar_fecha(c['fecha']) or '') >= hoy]
    hist = [vista_cita(db, c, ahora) for c in filas if c['id'] not in {p['id'] for p in prox}]
    return list(reversed(prox)), hist


# ── Decisiones del cliente ───────────────────────────────────

class CondicionesCambiaron(ClienteInvalido):
    def __init__(self, cambios):
        super().__init__('condiciones_cambiaron')
        self.cambios = cambios


def responder_propuesta(db, cita_id, decision, nota, origen, ahora, *, propuesta_id, vista, condiciones_vistas='',
                        revision_vista=None):
    """Acepta (conformidad 02B.1) o rechaza la propuesta EXACTA que vio el cliente. Valida y escribe decisión,
    conformidad, auditoría y avisos en UNA transacción. Reintento de la misma respuesta → False (inocuo).
    Si la propuesta o sus condiciones cambiaron → CondicionesCambiaron (nada se escribe)."""
    import portal
    import profesionales as PR
    _exigir(db)
    if decision not in ('acepta', 'rechaza'):
        raise ClienteInvalido('accion')
    if not vista or not str(propuesta_id or '').isdigit():
        raise ClienteInvalido('version')
    nota = ' '.join((nota or '').split())[:200]

    def op():
        if reservas.es_postgres(db):
            db.execute('SELECT id FROM citas WHERE id=? FOR UPDATE', (cita_id,))
        f = db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone()
        cita = dict(f) if f else None
        if cita is None or reservas.normalizar(cita['estado']) not in ABIERTAS:
            raise ClienteInvalido('estado')
        d = decision_pendiente(db, cita)
        pid = int(propuesta_id)
        if d is None or d['propuesta']['id'] != pid or d['vista'] != vista:
            rev_vista = int(revision_vista) if str(revision_vista or '').isdigit() else None
            if _por_revision(db) and rev_vista is None:
                rev_vista = -1                                     # 0019: sin revisión vista no hay reintento posible
            if condiciones_vistas and _decision_para(db, pid, condiciones_vistas, rev_vista) == decision:
                return False                                       # reintento de una respuesta ya registrada
            cambios = ['profesional'] if d is None or d['propuesta']['id'] != pid else \
                PR.cambios(condiciones_vistas, d['condiciones']) or ['condiciones']
            raise CondicionesCambiaron(cambios)
        if d['respuesta']:
            if d['respuesta'] == decision:
                return False
            raise ClienteInvalido('ya_respondida')
        prop = d['propuesta']
        if decision == 'acepta':
            import agenda
            import saldos
            if saldos.motivo_no_nueva(db, cita, PR.obtener(db, prop['profesional_id'])):    # UX-03: sin explicar por qué
                raise ClienteInvalido('sin_capacidad')
            try:                                                  # auditoría · H3: la hora de la persona aceptada
                agenda.proteger(db, cita_id, prop['profesional_id'], ahora, origen, 'Aceptado por el cliente')
            except agenda.SinCapacidad:
                raise ClienteInvalido('sin_capacidad')
        if decision == 'rechaza':                                 # revisión 0018 · B: libera solo al candidato
            import agenda
            agenda.liberar_candidato(db, cita_id, ahora, prop['profesional_id'])
        if decision == 'acepta' and portal.activo(db):          # misma conformidad que registra el panel (02B.1)
            portal.insertar_conformidad(db, PR._propuesta(db, prop['id']), cita, 'conforme',
                                        nota or 'Aceptado por el cliente en su enlace', origen, ahora)
        registrar_decision(db, cita, prop, decision, nota, origen, ahora)
        import avisos_cola
        avisos_cola.encolar(db, 'rechazo_profesional' if decision == 'rechaza' else 'aceptacion_cliente', cita_id,
                            ahora, detalle=f"prop {prop['id']} · {d['vista']}", profesional_id=prop['profesional_id'])
        return True
    try:
        if PR.activo(db):
            return PR._transaccion(db, op)
        dbmod.iniciar_transaccion(db)
        try:
            r = op()
            db.commit()
            return r
        except Exception:
            db.rollback()
            raise
    except ClienteInvalido as e:
        if e.codigo == 'sin_capacidad':                          # nada se aceptó: Jesús lo sabe por la bandeja
            import avisos_cola
            dbmod.iniciar_transaccion(db)
            avisos_cola.encolar(db, 'sin_capacidad', cita_id, ahora, detalle=f'prop {propuesta_id} · {vista}')
            db.commit()
        raise


def registrar_decision(db, cita, prop, decision, nota, origen, ahora):
    """Fila de la decisión del cliente para ESTAS condiciones y revisión (dentro de la transacción de quien llama)."""
    import profesionales as PR
    cols, vals = 'cita_id, propuesta_id, decision, nota, origen, en', [cita['id'], prop['id'], decision, nota, origen,
                                                                      _txt(ahora)]
    if _con_condiciones(db):
        cols += ', condiciones, revision'
        vals += [PR.condiciones_cliente(cita, prop), PR.revision_vigente(db, cita)]
    db.execute(f"INSERT INTO cliente_decisiones ({cols}) VALUES ({', '.join('?' * len(vals))})", vals)


def decisiones(db, cita_id):
    if not disponible(db):
        return []
    return [dict(f) for f in db.execute('SELECT * FROM cliente_decisiones WHERE cita_id=? ORDER BY id', (cita_id,)).fetchall()]
