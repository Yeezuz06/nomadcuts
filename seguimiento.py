"""
Seguimiento y regreso de clientes (fase 01D).

UNA sola regla de elegibilidad — evaluar() — para el contador del panel, la lista de seguimiento, la
ficha del cliente y la acción «Ya envié el mensaje» (que revalida dentro de la transacción).

  · Visita = cita COMPLETADA con fecha válida y no futura (metricas.visitas_por_cliente: agrupa por
    teléfono normalizado y día; dos servicios el mismo día son una visita). Confirmadas antiguas sin
    cerrar NO son visitas aquí: esos casos van a «Por cerrar». crm.es_realizada no cambia (sellos).
  · Elegible desde el día UMBRAL_DIAS (35) inclusive tras la última visita, en fecha de Panamá.
  · Un contacto de recuperación por cliente y ciclo (ciclo = fecha de la última visita). Una nueva
    visita completada abre otro ciclo.
  · Nada se envía desde aquí: el administrador abre WhatsApp (o no) y solo «Ya envié el mensaje»
    registra el contacto.

Funciona sin la migración 0004: disponible() es False, la cola se calcula sin preferencias ni envíos
y las acciones que escriben se niegan con un aviso (SinMigracion).
"""

import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

import crm
import db as dbmod
import metricas
import reservas

UMBRAL_DIAS = crm.DIAS_PARA_RECUPERAR            # 35, el umbral vigente
VENTANA_REGRESO = 30                             # hipótesis del piloto; configurable (SEGUIMIENTO_VENTANA_DIAS)
MAX_POSPOSICION_DIAS = 365
TABLAS = ('contacto_preferencias', 'seguimientos', 'seguimiento_eventos')
PANAMA = timezone(timedelta(hours=-5))
ABIERTAS = metricas.ABIERTAS                     # incluye el estado heredado 'pendiente'

MOTIVOS = {
    'elegible': 'Le toca seguimiento',
    'tel_invalido': 'Sin número de WhatsApp válido',
    'no_contactar': 'Marcado «No contactar»',
    'sin_visita': 'Aún no tiene un servicio completado',
    'cita_abierta': 'Tiene una cita hoy o próximamente',
    'por_cerrar': 'Tiene una cita sin cerrar: márcala en «Por cerrar»',
    'reserva_sin_resolver': 'Tiene una reserva posterior sin confirmar ni rechazar',
    'fecha_invalida': 'Tiene una cita abierta con fecha inválida: revísala',
    'reciente': 'Su última visita es reciente',
    'pospuesto': 'Seguimiento pospuesto',
    'contactado': 'Ya se le escribió en este ciclo',
    'retorno_propio': 'Eligió cada cuánto volver y todavía no le toca',
    'retorno_avisado': 'Ya tiene su recordatorio de regreso (simulado) para esta visita',
}
MENSAJES = {
    'sin_migracion': 'El registro de seguimiento todavía no está activado en esta base (migración 0004). '
                     'La lista se puede consultar, pero no se guardan contactos ni preferencias.',
    'ciclo_cambio': 'El cliente tuvo una visita nueva mientras la lista estaba abierta. Revisa de nuevo.',
    'sin_autorizacion': 'Primero registra si el cliente acepta mensajes de seguimiento.',
    'fecha_invalida': 'Elige una fecha posterior a hoy y como máximo dentro de un año.',
    'motivo_obligatorio': 'Escribe el motivo.',
    'no_encontrado': 'No se encontró ese contacto.',
    'ya_anulado': 'Ese contacto ya estaba anulado.',
    'cita_ajena': 'La cita no pertenece a este cliente.',
    'cita_fuera_de_ventana': 'La cita debe ser posterior al envío y caer dentro de la ventana de observación.',
    'cita_ya_vinculada': 'Esa cita ya está vinculada a otro contacto.',
    'cita_previa': 'La cita se creó antes del envío (o en el mismo instante): no puede contarse como respuesta al '
                   'contacto, aunque se indique un motivo.',
    'visita_ya_vinculada': 'Esa visita (mismo cliente y fecha) ya está vinculada a otro contacto.',
    'no_encontrado_cita': 'No se encontró esa cita.',
    'ya_vinculado': 'Este contacto ya tiene una cita vinculada.',
    'idempotencia': 'Esa clave ya se usó para otra operación.',
}


class SeguimientoInvalido(ValueError):
    def __init__(self, codigo):
        super().__init__(MENSAJES.get(codigo) or MOTIVOS.get(codigo) or codigo)
        self.codigo = codigo


class SinMigracion(SeguimientoInvalido):
    def __init__(self):
        super().__init__('sin_migracion')


# ── Utilidades ───────────────────────────────────────────────

def disponible(db):
    """True si la migración 0004 está aplicada (las tres tablas existen). Sin caché a propósito."""
    try:
        return all(dbmod.tiene_tabla(db, t) for t in TABLAS)
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


def tel_valido(tel):
    """Móvil de Panamá (507 + 8 dígitos empezando por 6) o número internacional de 10 a 15 dígitos."""
    t = tel or ''
    if t.startswith('507'):
        return re.fullmatch(r'5076\d{7}', t) is not None
    return re.fullmatch(r'\d{10,15}', t) is not None


def _tel(cita):
    return crm.normalizar_tel(cita.get('tel') or cita.get('telefono') or '') or None


def _fecha(cita):
    f = reservas.normalizar_fecha(cita.get('fecha'))
    return date.fromisoformat(f) if f else None


def _momento(valor):
    """datetime con zona a partir de un texto ISO o datetime; texto sin zona = UTC (creado_en de la base)."""
    if valor is None or valor == '':
        return None
    if isinstance(valor, datetime):
        d = valor
    else:
        try:
            d = datetime.fromisoformat(str(valor).strip().replace('Z', '+00:00'))
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _servicio(nombre):
    return (nombre or '').split('—')[0].strip()


def _ahora_txt(ahora):
    return ahora.astimezone(PANAMA).isoformat(timespec='seconds')


# ── Carga ────────────────────────────────────────────────────

def cargar(db):
    """Solo lectura: lo necesario para evaluar(). Compatible con bases sin la migración 0004."""
    citas = [dict(r) for r in db.execute(
        'SELECT id, tel, telefono, nombre, servicio, fecha, hora, estado, creado_en FROM citas').fetchall()]
    nombres = {r['tel']: r['nombre'] for r in db.execute('SELECT tel, nombre FROM clientes').fetchall()}
    prefs, envios = {}, []
    con = disponible(db)
    if con:
        prefs = {r['tel']: dict(r) for r in db.execute('SELECT * FROM contacto_preferencias').fetchall()}
        envios = [dict(r) for r in db.execute(
            "SELECT * FROM seguimientos WHERE estado='enviado' ORDER BY enviado_en, id").fetchall()]
    import recurrencia                                      # UX-05: {} si está apagada
    return {'citas': citas, 'nombres': nombres, 'prefs': prefs, 'envios': envios, 'migracion': con,
            'retorno': recurrencia.para_seguimiento(db) if con else {}}


# ── La regla (única) ─────────────────────────────────────────

def evaluar(datos, ahora, umbral=UMBRAL_DIAS):
    """{tel: ficha} para cada teléfono con citas. ficha['estado'] es 'elegible' o 'excluido' y
    ficha['motivo'] explica por qué (MOTIVOS). Misma función para contador, lista, ficha y acción."""
    hoy = ahora.astimezone(PANAMA).date()
    citas = datos['citas']
    visitas = metricas.visitas_por_cliente(citas, hoy)
    por_tel = defaultdict(list)
    for c in citas:
        t = _tel(c)
        if t:
            por_tel[t].append(c)
    ultimo_envio = {}
    ciclo_contactado = set()
    for s in datos['envios']:
        ultimo_envio[s['tel']] = max(ultimo_envio.get(s['tel'], ''), s['enviado_en'] or '')
        ciclo_contactado.add((s['tel'], s['ciclo']))

    fichas = {}
    for tel, propias in por_tel.items():
        dias_visita = visitas.get(tel, [])
        ultima = dias_visita[-1] if dias_visita else None
        servicios = sorted({_servicio(c.get('servicio')) for c in propias
                            if ultima and reservas.normalizar(c.get('estado') or '') == 'completada'
                            and _fecha(c) == ultima} - {''})
        nombre = datos['nombres'].get(tel) or next(
            (c.get('nombre') for c in sorted(propias, key=lambda c: c.get('id') or 0, reverse=True)
             if c.get('nombre')), '')
        abiertas = [c for c in propias if reservas.normalizar(c.get('estado') or '') in
                    {reservas.normalizar(e) for e in ABIERTAS}]
        futuras = sorted(f for f in (_fecha(c) for c in abiertas) if f and f >= hoy)
        pref = datos['prefs'].get(tel) or {}
        ficha = {
            'tel': tel, 'tel_bonito': crm.tel_bonito(tel), 'nombre': nombre or '',
            'ultima_visita': ultima.isoformat() if ultima else None, 'servicio': ' + '.join(servicios),
            'dias': (hoy - ultima).days if ultima else None, 'visitas': len(dias_visita),
            'proxima': futuras[0].isoformat() if futuras else None,
            'ultimo_contacto': ultimo_envio.get(tel) or None,
            'autorizacion': pref.get('autorizacion') or '',
            'pospuesto_hasta': pref.get('pospuesto_hasta') or None,
        }
        ficha['motivo'] = _motivo(ficha, abiertas, ultima, hoy, umbral, (tel, ficha['ultima_visita']) in ciclo_contactado)
        if ficha['motivo'] == 'elegible':                       # UX-05: su frecuencia manda sobre el día 35
            import recurrencia
            ficha['motivo'] = recurrencia.exclusion(datos.get('retorno') or {}, tel, ultima, hoy) or 'elegible'
        ficha['estado'] = 'elegible' if ficha['motivo'] == 'elegible' else 'excluido'
        fichas[tel] = ficha
    return fichas


def _motivo(ficha, abiertas, ultima, hoy, umbral, contactado):
    if not tel_valido(ficha['tel']):
        return 'tel_invalido'
    if ficha['autorizacion'] == 'no_contactar':
        return 'no_contactar'
    if ficha['proxima']:
        return 'cita_abierta'
    for c in abiertas:                           # posteriores a la última visita (o sin visitas)
        f = _fecha(c)
        if f is None:
            return 'fecha_invalida'
        if ultima is None or f >= ultima:
            return 'por_cerrar' if reservas.normalizar(c.get('estado') or '') == 'confirmada' else 'reserva_sin_resolver'
    if ultima is None:
        return 'sin_visita'
    if (hoy - ultima).days < umbral:
        return 'reciente'
    if ficha['pospuesto_hasta'] and ficha['pospuesto_hasta'] > hoy.isoformat():
        return 'pospuesto'
    if contactado:
        return 'contactado'
    return 'elegible'


def cola(db, ahora, datos=None):
    """Clientes elegibles, primero los que llevan más días sin venir."""
    fichas = evaluar(datos or cargar(db), ahora)
    return sorted((f for f in fichas.values() if f['estado'] == 'elegible'),
                  key=lambda f: (-f['dias'], f['nombre']))


def ficha(db, tel, ahora):
    return evaluar(cargar(db), ahora).get(crm.normalizar_tel(tel))


def recientes(db, ahora, limite=20):
    """Contactos registrados recientemente (fuera de la cola), con su próxima cita si existe."""
    datos = cargar(db)
    if not datos['migracion']:
        return []
    fichas = evaluar(datos, ahora)
    filas = []
    for s in sorted(datos['envios'], key=lambda s: (s['enviado_en'], s['id']), reverse=True)[:limite]:
        f = fichas.get(s['tel']) or {}
        filas.append(dict(s, nombre=f.get('nombre', ''), proxima=f.get('proxima'),
                          tel_bonito=crm.tel_bonito(s['tel'])))
    return filas


# ── Borrador y enlace (no se envía nada) ─────────────────────

def borrador(nombre, servicio=''):
    """Texto editable: sin dirección, importes, notas internas, terceros, promesas ni descuentos."""
    primero = next(iter(re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ'\-]+", nombre or '')), '')
    saludo = f'Hola, {primero[:1].upper() + primero[1:].lower()}.' if primero else 'Hola.'
    s = (servicio or '').lower()
    que = 'tu próximo corte' if (not s or 'corte' in s) else 'tu próxima cita'
    return (f'{saludo} Soy Jesús de NomadCuts. ¿Te gustaría que coordinemos {que} a domicilio? '
            'Si quieres, dime qué día te queda mejor y revisamos horarios.')


def verificar_apertura(db, tel, ciclo, ahora):
    """Comprobación en servidor justo antes de abrir WhatsApp (solo lectura, no registra nada).
    Mismas condiciones que registrar_envio: elegible, mismo ciclo y aceptación registrada."""
    tel = crm.normalizar_tel(tel)

    def no(codigo):
        return {'ok': False, 'motivo': codigo, 'mensaje': MOTIVOS.get(codigo) or MENSAJES.get(codigo) or codigo}
    if not disponible(db):
        return no('sin_migracion')
    f = evaluar(cargar(db), ahora).get(tel)
    if f is None:
        return no('no_encontrado')
    if f['estado'] != 'elegible':
        return no(f['motivo'])
    if f['ultima_visita'] != ciclo:
        return no('ciclo_cambio')
    if f['autorizacion'] != 'acepta':
        return no('sin_autorizacion')
    return {'ok': True, 'destino': f'https://wa.me/{tel}'}


def enlace_whatsapp(tel, texto):
    return f'https://wa.me/{crm.normalizar_tel(tel)}?text={quote(texto, safe="")}'


# ── Escrituras (transacción propia + bloqueo por teléfono) ──

def _transaccion(db, tel, operacion):
    if not disponible(db):
        raise SinMigracion()
    dbmod.iniciar_transaccion(db)                # SQLite: BEGIN IMMEDIATE (serializa)
    try:
        if hasattr(db, '_conn'):                 # Postgres: un cliente a la vez
            db.execute('SELECT pg_advisory_xact_lock(hashtext(?))', ('seguimiento:' + tel,))
        resultado = operacion()
        db.commit()
        return resultado
    except Exception:
        db.rollback()
        raise


def _evento(db, tel, seguimiento_id, accion, detalle, usuario, ahora):
    db.execute('INSERT INTO seguimiento_eventos (tel, seguimiento_id, accion, detalle, usuario, creado_en) '
               'VALUES (?,?,?,?,?,?)', (tel, seguimiento_id, accion, detalle or '', usuario, _ahora_txt(ahora)))


def _guardar_pref(db, tel, usuario, ahora, **cambios):
    actual = db.execute('SELECT * FROM contacto_preferencias WHERE tel=?', (tel,)).fetchone()
    datos = {'autorizacion': '', 'pospuesto_hasta': None}
    if actual:
        datos.update(autorizacion=actual['autorizacion'], pospuesto_hasta=actual['pospuesto_hasta'])
    datos.update(cambios)
    if actual:
        db.execute('UPDATE contacto_preferencias SET autorizacion=?, pospuesto_hasta=?, actualizado_por=?, '
                   'actualizado_en=? WHERE tel=?',
                   (datos['autorizacion'], datos['pospuesto_hasta'], usuario, _ahora_txt(ahora), tel))
    else:
        db.execute('INSERT INTO contacto_preferencias (tel, autorizacion, pospuesto_hasta, actualizado_por, '
                   'actualizado_en) VALUES (?,?,?,?,?)',
                   (tel, datos['autorizacion'], datos['pospuesto_hasta'], usuario, _ahora_txt(ahora)))
    return actual


def fijar_autorizacion(db, tel, valor, usuario, ahora, motivo=''):
    """'acepta' (consta que acepta mensajes de seguimiento) o 'no_contactar'. Quitar «No contactar»
    exige motivo y queda en el historial. Nunca se infiere de una reserva."""
    tel = crm.normalizar_tel(tel)
    if valor not in ('acepta', 'no_contactar', ''):
        raise SeguimientoInvalido('no_encontrado')
    motivo = (motivo or '').strip()[:300]

    def op():
        actual = db.execute('SELECT autorizacion FROM contacto_preferencias WHERE tel=?', (tel,)).fetchone()
        anterior = actual['autorizacion'] if actual else ''
        if anterior == valor:
            return False                         # reintento o doble clic: sin cambios
        if anterior == 'no_contactar' and not motivo:
            raise SeguimientoInvalido('motivo_obligatorio')
        _guardar_pref(db, tel, usuario, ahora, autorizacion=valor)
        accion = ('no_contactar' if valor == 'no_contactar'
                  else 'permitir_contacto' if anterior == 'no_contactar' else 'autorizacion')
        _evento(db, tel, None, accion, f'{anterior or "sin dato"} → {valor or "sin dato"}'
                + (f' · {motivo}' if motivo else ''), usuario, ahora)
        return True
    return _transaccion(db, tel, op)


def posponer(db, tel, hasta, usuario, ahora):
    tel = crm.normalizar_tel(tel)
    hoy = ahora.astimezone(PANAMA).date()
    f = reservas.normalizar_fecha(hasta)
    if not f or not hoy < date.fromisoformat(f) <= hoy + timedelta(days=MAX_POSPOSICION_DIAS):
        raise SeguimientoInvalido('fecha_invalida')

    def op():
        actual = db.execute('SELECT pospuesto_hasta FROM contacto_preferencias WHERE tel=?', (tel,)).fetchone()
        if actual and actual['pospuesto_hasta'] == f:
            return False
        _guardar_pref(db, tel, usuario, ahora, pospuesto_hasta=f)
        _evento(db, tel, None, 'posponer', f'hasta {f}', usuario, ahora)
        return True
    return _transaccion(db, tel, op)


def quitar_posposicion(db, tel, usuario, ahora):
    tel = crm.normalizar_tel(tel)

    def op():
        actual = db.execute('SELECT pospuesto_hasta FROM contacto_preferencias WHERE tel=?', (tel,)).fetchone()
        if not actual or not actual['pospuesto_hasta']:
            return False
        _guardar_pref(db, tel, usuario, ahora, pospuesto_hasta=None)
        _evento(db, tel, None, 'quitar_posposicion', f'antes hasta {actual["pospuesto_hasta"]}', usuario, ahora)
        return True
    return _transaccion(db, tel, op)


def _es_duplicado(e):
    return type(e).__name__ in ('IntegrityError', 'UniqueViolation')


def registrar_envio(db, tel, ciclo, clave, usuario, ahora):
    """«Ya envié el mensaje». Revalida la regla dentro de la transacción. (id, nuevo):
    doble clic, otra pestaña o reintento devuelven el registro existente sin duplicar."""
    tel = crm.normalizar_tel(tel)
    clave = (clave or '').strip()[:100]
    if not clave:
        raise SeguimientoInvalido('idempotencia')

    def existente():
        previo = db.execute('SELECT id, tel, ciclo FROM seguimientos WHERE clave_idempotencia=?', (clave,)).fetchone()
        if previo:
            if (previo['tel'], previo['ciclo']) != (tel, ciclo):
                raise SeguimientoInvalido('idempotencia')
            return previo['id']
        ya = db.execute("SELECT id FROM seguimientos WHERE tel=? AND ciclo=? AND estado='enviado'",
                        (tel, ciclo)).fetchone()
        return ya['id'] if ya else None

    def op():
        previo = existente()
        if previo:
            return previo, False
        f = evaluar(cargar(db), ahora).get(tel)
        if f is None:
            raise SeguimientoInvalido('no_encontrado')
        if f['estado'] != 'elegible':
            raise SeguimientoInvalido(f['motivo'])
        if f['ultima_visita'] != ciclo:
            raise SeguimientoInvalido('ciclo_cambio')
        if f['autorizacion'] != 'acepta':
            raise SeguimientoInvalido('sin_autorizacion')
        momento = _ahora_txt(ahora)
        cur = db.execute("INSERT INTO seguimientos (tel, ciclo, estado, canal, clave_idempotencia, enviado_en, "
                         "enviado_por) VALUES (?, ?, 'enviado', 'whatsapp', ?, ?, ?)",
                         (tel, ciclo, clave, momento, usuario))
        sid = cur.lastrowid
        _evento(db, tel, sid, 'enviado', f'ciclo {ciclo}', usuario, ahora)
        return sid, True
    try:
        return _transaccion(db, tel, op)
    except Exception as e:
        if not _es_duplicado(e):
            raise
        previo = db.execute("SELECT id FROM seguimientos WHERE (tel=? AND ciclo=? AND estado='enviado') "
                            "OR clave_idempotencia=?", (tel, ciclo, clave)).fetchone()
        db.rollback()
        if previo:
            return previo['id'], False
        raise


def _seguimiento(db, sid):
    r = db.execute('SELECT * FROM seguimientos WHERE id=?', (sid,)).fetchone()
    if not r:
        raise SeguimientoInvalido('no_encontrado')
    return dict(r)


def _tel_de(db, sid):
    if not disponible(db):
        raise SinMigracion()
    return _seguimiento(db, sid)['tel']


def anular_envio(db, sid, motivo, usuario, ahora):
    """Corrección: el envío se registró por error. Queda en el historial con motivo y el cliente
    vuelve a la cola si sigue siendo elegible."""
    motivo = (motivo or '').strip()[:300]
    if not motivo:
        raise SeguimientoInvalido('motivo_obligatorio')
    tel = _tel_de(db, sid)

    def op():
        s = _seguimiento(db, sid)
        if s['estado'] == 'anulado':
            return False
        db.execute("UPDATE seguimientos SET estado='anulado', anulado_en=?, anulado_por=?, motivo_anulacion=? "
                   "WHERE id=?", (_ahora_txt(ahora), usuario, motivo, sid))
        _evento(db, tel, sid, 'anulado', motivo, usuario, ahora)
        return True
    return _transaccion(db, tel, op)


def registrar_respuesta(db, sid, usuario, ahora):
    tel = _tel_de(db, sid)

    def op():
        s = _seguimiento(db, sid)
        if s['estado'] != 'enviado':
            raise SeguimientoInvalido('ya_anulado')
        if s['respuesta_en']:
            return False
        db.execute('UPDATE seguimientos SET respuesta_en=?, respuesta_por=? WHERE id=?',
                   (_ahora_txt(ahora), usuario, sid))
        _evento(db, tel, sid, 'respuesta', '', usuario, ahora)
        return True
    return _transaccion(db, tel, op)


def vincular_cita(db, sid, cita_id, motivo, usuario, ahora, ventana=VENTANA_REGRESO):
    """Vinculación manual comprobable (cuando la fecha de creación falta o no permite decidir). Usa
    validez_vinculo (misma persona, fecha dentro de la ventana, creación no anterior al envío) y exige
    que la visita no esté ya vinculada a otro contacto."""
    motivo = (motivo or '').strip()[:300]
    if not motivo:
        raise SeguimientoInvalido('motivo_obligatorio')
    tel = _tel_de(db, sid)

    def op():
        s = _seguimiento(db, sid)
        if s['estado'] != 'enviado':
            raise SeguimientoInvalido('ya_anulado')
        if s['cita_id'] == cita_id:
            return False
        if s['cita_id']:
            raise SeguimientoInvalido('ya_vinculado')
        c = db.execute('SELECT id, tel, telefono, fecha, estado, creado_en FROM citas WHERE id=?', (cita_id,)).fetchone()
        cita = dict(c) if c else None
        motivo_invalido = validez_vinculo(cita, s, ventana)    # mismas reglas que resultados()
        if motivo_invalido:
            raise SeguimientoInvalido(motivo_invalido)
        if db.execute("SELECT 1 FROM seguimientos WHERE cita_id=? AND estado='enviado'", (cita_id,)).fetchone():
            raise SeguimientoInvalido('cita_ya_vinculada')
        # una visita (mismo teléfono y fecha) no puede quedar vinculada a dos contactos
        visita = (tel, _fecha(cita))
        for otro in db.execute("SELECT s.*, c.id AS c_id, c.tel AS c_tel, c.telefono AS c_telefono, c.fecha AS c_fecha, "
                               "c.creado_en AS c_creado FROM seguimientos s JOIN citas c ON c.id = s.cita_id "
                               "WHERE s.estado='enviado' AND s.tel=? AND s.id<>?", (tel, sid)).fetchall():
            o = dict(otro)
            oc = {'id': o['c_id'], 'tel': o['c_tel'], 'telefono': o['c_telefono'], 'fecha': o['c_fecha'],
                  'creado_en': o['c_creado']}
            if (_tel(oc), _fecha(oc)) == visita and not validez_vinculo(oc, o, ventana):
                raise SeguimientoInvalido('visita_ya_vinculada')
        db.execute("UPDATE seguimientos SET cita_id=?, vinculo='manual' WHERE id=?", (cita_id, sid))
        _evento(db, tel, sid, 'vinculo', f'cita #{cita_id} · {motivo}', usuario, ahora)
        return True
    return _transaccion(db, tel, op)


def desvincular_cita(db, sid, motivo, usuario, ahora):
    motivo = (motivo or '').strip()[:300]
    if not motivo:
        raise SeguimientoInvalido('motivo_obligatorio')
    tel = _tel_de(db, sid)

    def op():
        s = _seguimiento(db, sid)
        if not s['cita_id']:
            return False
        db.execute('UPDATE seguimientos SET cita_id=NULL, vinculo=NULL WHERE id=?', (sid,))
        _evento(db, tel, sid, 'desvinculo', f'cita #{s["cita_id"]} · {motivo}', usuario, ahora)
        return True
    return _transaccion(db, tel, op)


def historial(db, tel):
    if not disponible(db):
        return {'eventos': [], 'contactos': []}
    tel = crm.normalizar_tel(tel)
    return {
        'eventos': [dict(r) for r in db.execute(
            'SELECT * FROM seguimiento_eventos WHERE tel=? ORDER BY id DESC', (tel,)).fetchall()],
        'contactos': [dict(r) for r in db.execute(
            'SELECT * FROM seguimientos WHERE tel=? ORDER BY id DESC', (tel,)).fetchall()],
    }


# ── ¿Regresaron? (separado de la retención general a 45 días) ──

def _creacion(cita, t0):
    """¿La cita se creó después del envío `t0`? 'posterior', 'previa' o 'indeterminada'.
    · Instante fiable (fecha y hora; sin zona = UTC, como guarda la base): estrictamente posterior o no.
    · Solo fecha (precisión de un día, en UTC): anterior/posterior al día del envío; el mismo día no decide.
    · Ausente o ilegible: indeterminada (requiere evidencia manual)."""
    v = cita.get('creado_en')
    if v is None or v == '':
        return 'indeterminada'
    if isinstance(v, datetime):
        d = v if v.tzinfo else v.replace(tzinfo=timezone.utc)
        return 'posterior' if d > t0 else 'previa'
    if isinstance(v, date) or re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(v).strip()):
        try:                                      # 02A · fecha imposible (2026-02-30) = indeterminada
            dia = v if isinstance(v, date) else date.fromisoformat(str(v).strip())
        except ValueError:
            return 'indeterminada'
        ref = t0.astimezone(timezone.utc).date()
        return 'previa' if dia < ref else 'posterior' if dia > ref else 'indeterminada'
    d = _momento(v)
    if d is None:
        return 'indeterminada'
    return 'posterior' if d > t0 else 'previa'


def _ventana_de(envio, ventana):
    t0 = _momento(envio['enviado_en'])
    d0 = t0.astimezone(PANAMA).date()             # la ventana se mide en días de Panamá
    return t0, d0, d0 + timedelta(days=ventana)


def validez_vinculo(cita, envio, ventana=VENTANA_REGRESO):
    """'' si el vínculo manual es válido; si no, el código del problema. Lo usan vincular_cita (al
    escribir) y resultados (al leer), así un vínculo que pierde validez deja de contar."""
    if cita is None or _tel(cita) != envio['tel']:
        return 'cita_ajena'
    t0, d0, fin = _ventana_de(envio, ventana)
    f = _fecha(cita)
    if f is None or not d0 <= f <= fin:
        return 'cita_fuera_de_ventana'
    if _creacion(cita, t0) == 'previa':           # un motivo no anula evidencia de una reserva previa
        return 'cita_previa'
    return ''


def _completada(cita, hoy):
    f = _fecha(cita)
    return reservas.normalizar(cita.get('estado') or '') == 'completada' and f is not None and f <= hoy


def _cita_representativa(citas, hoy):
    """Cita que se muestra para una visita: la completada si la hay (es la que hace el regreso);
    desempate estable por hora y luego id."""
    return min(citas, key=lambda c: (not _completada(c, hoy), str(c.get('hora') or ''), c['id']))


def resultados(db, ahora, ventana=VENTANA_REGRESO, desde=None, hasta=None, datos=None):
    """
    Solo lectura. La asignación de visitas a contactos es GLOBAL y se calcula antes de filtrar por fecha
    de contacto (el filtro solo elige qué filas se muestran; nunca reasigna una visita).
      · Visita = (teléfono normalizado, fecha de servicio): varios servicios el mismo día son una visita.
      · Primero, los vínculos manuales VÁLIDOS (validez_vinculo), del contacto más antiguo al más reciente.
        Un vínculo inválido se marca «Revisar vínculo», no cuenta y no bloquea otras visitas.
      · Después, cada contacto sin vínculo válido recibe la visita libre más adecuada de su ventana
        (envío … envío + ventana, días de Panamá) con al menos una cita CREADA estrictamente después del
        envío; se prefiere la que tiene servicio completado y luego la más temprana. Contactos del más
        antiguo al más reciente, desempate por id.
      · Una visita se acredita a un solo contacto y cada contacto recibe como máximo una (un regreso por ciclo).
      · reserva = el contacto tiene visita asignada; regreso = alguna cita válida de esa visita está
        completada y no es futura. Canceladas e inasistencias no son regreso.
      · Ciclo evaluable: hoy > envío + ventana. La tasa usa solo ciclos evaluables.
    """
    datos = datos or cargar(db)
    hoy = ahora.astimezone(PANAMA).date()
    visitas = defaultdict(list)
    for c in datos['citas']:
        t, f = _tel(c), _fecha(c)
        if t and f:
            visitas[(t, f)].append(c)
    citas_id = {c['id']: c for c in datos['citas']}
    envios = sorted(datos['envios'], key=lambda e: (_momento(e['enviado_en']), e['id']))
    asignada, usadas, revisar, requiere, manual = {}, set(), {}, set(), set()

    for e in envios:                                          # 1 · vínculos manuales válidos
        if not e.get('cita_id'):
            continue
        cita = citas_id.get(e['cita_id'])
        motivo = validez_vinculo(cita, e, ventana)
        clave = (_tel(cita), _fecha(cita)) if not motivo else None
        if clave in usadas:
            motivo = 'visita_ya_vinculada'
        if motivo:
            revisar[e['id']] = motivo
            continue
        usadas.add(clave)
        t0 = _momento(e['enviado_en'])
        asignada[e['id']] = [c for c in visitas[clave] if _creacion(c, t0) != 'previa']
        manual.add(e['id'])

    for e in envios:                                          # 2 · atribución automática
        if e['id'] in asignada:
            continue
        t0, d0, fin = _ventana_de(e, ventana)
        candidatas = []
        for clave, cs in visitas.items():
            if clave[0] != e['tel'] or clave in usadas or not d0 <= clave[1] <= fin:
                continue
            validas = [c for c in cs if _creacion(c, t0) == 'posterior']
            if validas:
                candidatas.append((not any(_completada(c, hoy) for c in validas), clave[1], clave, validas))
            elif any(_creacion(c, t0) == 'indeterminada' for c in cs):
                requiere.add(e['id'])
        if candidatas:
            _, _, clave, validas = min(candidatas, key=lambda x: (x[0], x[1]))
            usadas.add(clave)
            asignada[e['id']] = validas

    filas = []
    for e in envios:
        t0, d0, fin = _ventana_de(e, ventana)
        if (desde and d0 < desde) or (hasta and d0 > hasta):
            continue                                          # el filtro no altera la asignación
        citas = asignada.get(e['id'])
        mostrada = _cita_representativa(citas, hoy) if citas else None
        filas.append({'id': e['id'], 'tel': e['tel'], 'enviado': d0.isoformat(), 'fin_ventana': fin.isoformat(),
                      'evaluable': hoy > fin, 'respondio': bool(e.get('respuesta_en')),
                      'reserva': bool(citas), 'cita_id': mostrada['id'] if mostrada else None,
                      'atribucion': ('manual' if e['id'] in manual else 'automatica') if citas else '',
                      'vinculo_anterior': e.get('cita_id') if e['id'] in revisar else None,
                      'regreso': bool(citas) and any(_completada(c, hoy) for c in citas),
                      'requiere_vinculo': e['id'] in requiere and not citas,
                      'revisar_vinculo': revisar.get(e['id'], ''), 'vinculo': e.get('vinculo')})
    evaluables = [f for f in filas if f['evaluable']]
    num = sum(1 for f in evaluables if f['regreso'])
    return {
        'ventana': ventana,
        'contactos': len(filas),
        'respuestas': sum(1 for f in filas if f['respondio']),
        'reservas': sum(1 for f in filas if f['reserva']),
        'regresos': sum(1 for f in filas if f['regreso']),
        'en_observacion': sum(1 for f in filas if not f['evaluable']),
        'evaluables': len(evaluables),
        'regresos_evaluables': num,
        'tasa': round(num / len(evaluables), 4) if evaluables else None,
        'requieren_vinculo': sum(1 for f in filas if f['requiere_vinculo']),
        'vinculos_a_revisar': sum(1 for f in filas if f['revisar_vinculo']),
        'detalle': filas,
    }
