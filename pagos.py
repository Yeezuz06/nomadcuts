"""
Registro de pagos de NomadCuts (fase 01C). Módulo independiente de Flask.

Principios
  · Montos en CENTAVOS enteros, moneda USD. Conversión con Decimal (nunca float).
  · Política de redondeo explícita:
      - Montos escritos por una persona: se aceptan como máximo 2 decimales. Si trae más, se
        RECHAZA (no se redondea en silencio un dinero que alguien declaró).
      - Precios históricos (citas.precio, REAL): Decimal(str(precio)) redondeado a centavos con
        ROUND_HALF_UP.
      - Comisiones simuladas: por pago/cita, en centavos, ROUND_HALF_UP.
  · Los pagos nunca se borran ni se edita su monto. Las correcciones son: anular (con usuario,
    fecha y motivo) y registrar un pago nuevo que apunta al anulado (corrige_pago_id).
  · Cada operación es dueña de su transacción (db.iniciar_transaccion): bloquea la cita
    (Postgres: SELECT ... FOR UPDATE; SQLite: BEGIN IMMEDIATE), valida con los datos vigentes,
    escribe pago + evento y confirma. Si algo falla, rollback completo.
  · Idempotencia: la clave (p. ej. UUID del formulario) es distinta de la referencia externa
    (número de transacción Yappy/transferencia). Reenviar la misma clave con los mismos datos
    devuelve el pago ya registrado; con datos distintos, se rechaza.
  · Nada aquí mueve dinero real: solo se registra lo que el administrador verificó.
"""

import hashlib
import json
import re
import uuid
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

import db as dbmod
import reservas

MONEDA = 'USD'
TIPOS = {'deposito': 'Depósito', 'pago_final': 'Pago final', 'pago_unico': 'Pago único', 'reembolso': 'Reembolso'}
TIPOS_COBRO = ('deposito', 'pago_final', 'pago_unico')
METODOS = {'yappy': 'Yappy', 'efectivo': 'Efectivo', 'transferencia': 'Transferencia'}
METODOS_CON_REFERENCIA = ('yappy', 'transferencia')
ESTADOS = {'pendiente': 'Pendiente', 'recibido': 'Recibido', 'rechazado': 'Rechazado', 'anulado': 'Anulado'}
VIGENTES = ('pendiente', 'recibido')
RECEPTORES = {'plataforma': 'Plataforma', 'profesional': 'Profesional'}
CATEGORIAS_REEMBOLSO = {'excedente': 'Devolución de excedente', 'servicio': 'Reembolso del servicio'}
TRANSICIONES = {'pendiente': ('recibido', 'rechazado', 'anulado'), 'recibido': ('anulado',),
                'rechazado': (), 'anulado': ()}
MONTO_MAXIMO_CENTAVOS = 1_000_000            # $10,000.00 por movimiento (tope de cordura)
CENTAVO = Decimal('0.01')
_REFERENCIA = re.compile(r'^[A-Z0-9][A-Z0-9._/-]{2,63}$')

MENSAJES = {
    'monto_vacio': 'Escribe el monto.',
    'monto_formato': 'El monto debe ser un número, por ejemplo 25 o 25.50.',
    'monto_no_finito': 'El monto no es un número válido.',
    'monto_no_positivo': 'El monto debe ser mayor que cero.',
    'monto_decimales': 'El monto admite como máximo 2 decimales.',
    'monto_maximo': 'El monto supera el máximo permitido por movimiento ($10,000.00).',
    'tipo_invalido': 'Tipo de pago no válido.',
    'metodo_invalido': 'Método de pago no válido.',
    'estado_invalido': 'Estado no válido.',
    'receptor_invalido': 'Receptor no válido.',
    'categoria_invalida': 'Indica si devuelves un excedente o reembolsas el servicio.',
    'referencia_obligatoria': 'Yappy y transferencia requieren el número de referencia.',
    'referencia_formato': 'La referencia solo admite letras, números y . _ / - (3 a 64 caracteres).',
    'referencia_duplicada': 'Esa referencia ya está registrada en otro pago vigente.',
    'clave_invalida': 'Falta la clave del formulario. Recarga la página e inténtalo de nuevo.',
    'clave_reutilizada': 'Este formulario ya se usó para registrar otro movimiento con datos distintos. '
                         'Recarga la página para registrar uno nuevo.',
    'usuario_obligatorio': 'Falta el usuario responsable.',
    'motivo_obligatorio': 'Escribe el motivo.',
    'cita_inexistente': 'La cita no existe.',
    'pago_inexistente': 'El pago no existe.',
    'correccion_invalida': 'Solo se puede corregir un pago ANULADO de la misma cita, con un pago del mismo tipo de cobro.',
    'correccion_duplicada': 'Ese pago anulado ya tiene una corrección vigente.',
    'reembolso_de_no_recibido': 'Solo se puede reembolsar un pago recibido.',
    'reembolso_de_reembolso': 'No se puede reembolsar un reembolso.',
    'reembolso_excede': 'El reembolso supera el importe disponible de ese pago.',
    'excedente_insuficiente': 'No hay excedente disponible por ese monto. Solo cuentan los cobros ya RECIBIDOS '
                              '(un depósito pendiente no financia devoluciones) y las devoluciones de excedente '
                              'pendientes ya reservan su importe.',
    'reserva_excedente_pendiente': 'Hay una devolución de excedente pendiente en esta cita y este reembolso del '
                                   'servicio la dejaría sin respaldo. Resuélvela primero: si la devolución se hizo, '
                                   'márcala como recibida; si se canceló, recházala con motivo. Después registra el '
                                   'reembolso del servicio (así no se descuenta dos veces el mismo dinero).',
    'excedente_comprometido': 'Este cobro respalda una devolución de excedente vigente: anularlo dejaría esa '
                              'devolución sin dinero que la cubra. Anula o rechaza primero la devolución de '
                              'excedente (queda en la bitácora) y después anula este cobro.',
    'cliente_no_coincide': 'El pago original no corresponde al cliente de la cita.',
    'transicion_invalida': 'Ese cambio de estado no está permitido.',
    'tiene_reembolsos': 'Anula primero los reembolsos vigentes de este pago.',
    'cambio_concurrente': 'El pago cambió mientras lo editabas. Revisa el historial.',
    'no_disponible': 'El registro de pagos todavía no está activado (migración 0003 pendiente).',
}


class PagoInvalido(ValueError):
    def __init__(self, codigo):
        super().__init__(MENSAJES.get(codigo, codigo))
        self.codigo = codigo


class IdempotenciaConflicto(PagoInvalido):
    def __init__(self):
        super().__init__('clave_reutilizada')


# ── Dinero ───────────────────────────────────────────────────

def a_centavos(valor):
    """Monto declarado → centavos enteros. Rechaza vacío, texto, NaN/Infinito, ≤ 0, más de 2
    decimales y montos sobre el máximo. Acepta '25', '25.5', '25.50', '$25' e int/Decimal."""
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        raise PagoInvalido('monto_vacio')
    if isinstance(valor, bool):
        raise PagoInvalido('monto_formato')
    if isinstance(valor, float):
        valor = repr(valor)
    texto = str(valor).strip()
    if texto.startswith('$'):
        texto = texto[1:].strip()
    if not re.fullmatch(r'[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?|[+-]?(nan|inf|infinity)', texto, re.I):
        raise PagoInvalido('monto_formato')
    try:
        d = Decimal(texto)
    except InvalidOperation:
        raise PagoInvalido('monto_formato')
    if not d.is_finite():
        raise PagoInvalido('monto_no_finito')
    if d <= 0:
        raise PagoInvalido('monto_no_positivo')
    if d != d.quantize(CENTAVO, rounding=ROUND_HALF_UP):
        raise PagoInvalido('monto_decimales')
    centavos = int(d * 100)
    if centavos > MONTO_MAXIMO_CENTAVOS:
        raise PagoInvalido('monto_maximo')
    return centavos


def centavos_de_precio(precio):
    """Precio acordado histórico (REAL) → centavos (ROUND_HALF_UP). None si falta o no es válido."""
    if precio is None or precio == '':
        return None
    try:
        d = Decimal(str(precio))
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite() or d < 0:
        return None
    return int((d.quantize(CENTAVO, rounding=ROUND_HALF_UP)) * 100)


def formatear(centavos):
    if centavos is None:
        return '—'
    signo = '-' if centavos < 0 else ''
    return f'{signo}${Decimal(abs(centavos)) / 100:,.2f}'


def redondear_centavos(valor):
    """Decimal en centavos → entero, ROUND_HALF_UP."""
    return int(Decimal(valor).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def normalizar_referencia(texto):
    """Sin espacios internos, en mayúsculas. '' → None. Formato inválido → PagoInvalido."""
    t = re.sub(r'\s+', '', str(texto or '')).upper()
    if not t:
        return None
    if not _REFERENCIA.match(t):
        raise PagoInvalido('referencia_formato')
    return t


def nueva_clave():
    return uuid.uuid4().hex


def disponible(db):
    """True si la migración 0003 está aplicada (la app funciona igual sin ella)."""
    try:
        return all(dbmod.tiene_tabla(db, t) for t in ('metodos_pago', 'pagos', 'pagos_eventos'))
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


# ── Escritura ────────────────────────────────────────────────

def _huella(**datos):
    return hashlib.sha256(json.dumps(datos, sort_keys=True, default=str).encode()).hexdigest()


def _transaccion(db, cita_id, operacion, actor='', ahora=None):
    """Transacción propia + bloqueo de la cita; commit al terminar, rollback si falla.
    UX-03: con el piloto toma antes los bloqueos de asignación y persona (mismo orden que el resto) y, tras escribir,
    recalcula en la MISMA transacción si queda saldo por entregar."""
    import saldos
    dbmod.iniciar_transaccion(db)            # TransaccionAjena si hay escrituras de otro código
    try:
        piloto = saldos.activo(db)
        if piloto:
            r = db.execute('SELECT profesional_id FROM cita_prestador WHERE cita_id=?', (cita_id,)).fetchone()
            saldos.bloquear(db, r[0] if r else None)
        if hasattr(db, '_conn'):
            db.execute('SELECT id FROM citas WHERE id = ? FOR UPDATE', (cita_id,))
        resultado = operacion()
        if piloto:
            saldos.reevaluar(db, cita_id, actor or 'sistema', ahora)
        db.commit()
        return resultado
    except Exception:
        db.rollback()
        raise


def _fila(db, sql, params):
    r = db.execute(sql, params).fetchone()
    return dict(r) if r else None


def _por_clave(db, clave, huella):
    previo = _fila(db, 'SELECT id, huella FROM pagos WHERE clave_idempotencia = ?', (clave,))
    if previo is None:
        return None
    if previo['huella'] != huella:
        raise IdempotenciaConflicto()
    return previo['id']


def _evento(db, pago_id, accion, anterior, nuevo, usuario, motivo, ahora):
    db.execute('INSERT INTO pagos_eventos (pago_id, accion, estado_anterior, estado_nuevo, usuario, motivo, creado_en) '
               'VALUES (?,?,?,?,?,?,?)', (pago_id, accion, anterior, nuevo, usuario, motivo or '', ahora))


def _texto_obligatorio(valor, codigo, largo=200):
    v = (valor or '').strip()
    if not v:
        raise PagoInvalido(codigo)
    return v[:largo]


def _referencia_para(metodo, referencia):
    ref = normalizar_referencia(referencia)
    if metodo in METODOS_CON_REFERENCIA and not ref:
        raise PagoInvalido('referencia_obligatoria')
    return ref


def _referencia_libre(db, metodo, ref):
    if ref and db.execute("SELECT 1 FROM pagos WHERE metodo = ? AND referencia_externa = ? "
                          "AND estado NOT IN ('anulado', 'rechazado')", (metodo, ref)).fetchone():
        raise PagoInvalido('referencia_duplicada')
    import saldos
    if ref and saldos.activo(db) and db.execute(
            "SELECT 1 FROM prof_abonos WHERE metodo=? AND referencia=? AND estado IN ('en_revision', 'verificado')",
            (metodo, ref)).fetchone():
        raise PagoInvalido('referencia_duplicada')           # UX-03: un abono del profesional no es un pago del servicio


def _con_reintento_idempotente(db, clave, huella, registrar):
    """Si dos envíos con la misma clave compiten, el índice único frena al segundo: se devuelve
    el pago del primero (mismos datos) o se rechaza (datos distintos)."""
    try:
        return registrar()
    except PagoInvalido:
        raise
    except dbmod.TransaccionAjena:
        raise
    except Exception:
        existente = _por_clave(db, clave, huella)
        if existente is not None:
            db.rollback()
            return existente, False
        raise


def registrar_pago(db, *, cita_id, tipo, metodo, monto, clave, usuario, ahora, receptor='plataforma',
                   referencia='', estado='recibido', nota='', corrige_pago_id=None, profesional_id=None):
    """Registra un cobro (depósito, pago final o pago único). Devuelve (pago_id, creado).
    creado=False si la misma clave ya registró exactamente este pago (doble clic / reintento).
    Integral · N1: `profesional_id` identifica EXPLÍCITAMENTE quién cobró cuando receptor='profesional'
    (lo elige una persona; nunca se infiere del responsable). Sin él, el cobro sigue siendo válido pero bloquea
    la liquidación hasta identificarlo."""
    if tipo not in TIPOS_COBRO:
        raise PagoInvalido('tipo_invalido')
    if metodo not in METODOS:
        raise PagoInvalido('metodo_invalido')
    if receptor not in RECEPTORES:
        raise PagoInvalido('receptor_invalido')
    if estado not in VIGENTES:
        raise PagoInvalido('estado_invalido')
    centavos = a_centavos(monto)
    ref = _referencia_para(metodo, referencia)
    clave = (clave or '').strip()
    if not clave or len(clave) > 100:
        raise PagoInvalido('clave_invalida')
    usuario = _texto_obligatorio(usuario, 'usuario_obligatorio', 80)
    nota = (nota or '').strip()[:500]
    cita_id = int(cita_id)
    corrige = int(corrige_pago_id) if corrige_pago_id not in (None, '') else None
    if corrige is not None:
        nota = _texto_obligatorio(nota, 'motivo_obligatorio', 500)
    prof = int(profesional_id) if str(profesional_id or '').isdigit() else None
    if prof is not None and receptor != 'profesional':
        raise PagoInvalido('receptor_invalido')
    huella = _huella(cita_id=cita_id, tipo=tipo, metodo=metodo, monto=centavos, receptor=receptor,
                     referencia=ref, estado=estado, corrige=corrige, **({'profesional': prof} if prof else {}))

    def operacion():
        previo = _por_clave(db, clave, huella)
        if previo is not None:
            return previo, False
        cita = _fila(db, 'SELECT id, tel FROM citas WHERE id = ?', (cita_id,))
        if cita is None:
            raise PagoInvalido('cita_inexistente')
        if corrige is not None:
            original = _fila(db, 'SELECT * FROM pagos WHERE id = ?', (corrige,))
            if (original is None or original['cita_id'] != cita_id or original['estado'] != 'anulado'
                    or original['tipo'] not in TIPOS_COBRO):
                raise PagoInvalido('correccion_invalida')
            if db.execute("SELECT 1 FROM pagos WHERE corrige_pago_id = ? AND estado NOT IN ('anulado','rechazado')",
                          (corrige,)).fetchone():
                raise PagoInvalido('correccion_duplicada')
        _referencia_libre(db, metodo, ref)
        if prof is not None and (not dbmod.tiene_tabla(db, 'profesionales') or db.execute(
                'SELECT 1 FROM profesionales WHERE id = ?', (prof,)).fetchone() is None):
            raise PagoInvalido('receptor_invalido')
        pago_id = db.execute(
            'INSERT INTO pagos (cita_id, cliente_tel, profesional_id, tipo, metodo, receptor, monto_centavos, moneda, '
            'estado, referencia_externa, clave_idempotencia, huella, corrige_pago_id, nota, registrado_por, creado_en, '
            'recibido_en) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (cita_id, cita['tel'] or '', prof, tipo, metodo, receptor, centavos, MONEDA, estado, ref, clave, huella,
             corrige, nota, usuario, ahora, ahora if estado == 'recibido' else None)).lastrowid
        _evento(db, pago_id, 'correccion' if corrige else 'registro', None, estado, usuario, nota, ahora)
        return pago_id, True

    return _con_reintento_idempotente(db, clave, huella, lambda: _transaccion(db, cita_id, operacion, usuario, ahora))


def registrar_reembolso(db, *, pago_id, monto, categoria, devuelto_por, metodo, clave, usuario, motivo, ahora,
                        referencia='', estado='recibido'):
    """Registra la devolución (total o parcial) de un pago RECIBIDO. Devuelve (reembolso_id, creado).
      categoria='excedente' → devuelve un sobrepago (no puede superar el saldo a favor del cliente)
      categoria='servicio'  → reembolsa parte o todo el servicio
      devuelto_por          → quién devolvió el dinero (plataforma o profesional)"""
    if categoria not in CATEGORIAS_REEMBOLSO:
        raise PagoInvalido('categoria_invalida')
    if devuelto_por not in RECEPTORES:
        raise PagoInvalido('receptor_invalido')
    if metodo not in METODOS:
        raise PagoInvalido('metodo_invalido')
    if estado not in VIGENTES:
        raise PagoInvalido('estado_invalido')
    centavos = a_centavos(monto)
    ref = _referencia_para(metodo, referencia)
    clave = (clave or '').strip()
    if not clave or len(clave) > 100:
        raise PagoInvalido('clave_invalida')
    usuario = _texto_obligatorio(usuario, 'usuario_obligatorio', 80)
    motivo = _texto_obligatorio(motivo, 'motivo_obligatorio', 500)
    pago_id = int(pago_id)
    base = _fila(db, 'SELECT cita_id FROM pagos WHERE id = ?', (pago_id,))
    if base is None:
        raise PagoInvalido('pago_inexistente')
    huella = _huella(pago=pago_id, monto=centavos, categoria=categoria, devuelto_por=devuelto_por,
                     metodo=metodo, referencia=ref, estado=estado)

    def operacion():
        previo = _por_clave(db, clave, huella)
        if previo is not None:
            return previo, False
        original = _fila(db, 'SELECT * FROM pagos WHERE id = ?', (pago_id,))      # releído con bloqueo
        if original['tipo'] == 'reembolso':
            raise PagoInvalido('reembolso_de_reembolso')
        if original['estado'] != 'recibido':
            raise PagoInvalido('reembolso_de_no_recibido')
        cita = _fila(db, 'SELECT id, tel, precio, estado FROM citas WHERE id = ?', (original['cita_id'],))
        if cita is None:
            raise PagoInvalido('cita_inexistente')
        if (cita['tel'] or '') != (original['cliente_tel'] or ''):
            raise PagoInvalido('cliente_no_coincide')
        ya = db.execute("SELECT COALESCE(SUM(monto_centavos), 0) FROM pagos WHERE reembolsa_pago_id = ? "
                        "AND estado IN ('pendiente', 'recibido')", (pago_id,)).fetchone()[0]
        if centavos > original['monto_centavos'] - int(ya):
            raise PagoInvalido('reembolso_excede')
        movs = movimientos(db, cita['id'])
        if categoria == 'excedente' and centavos > excedente_disponible(cita, movs):
            raise PagoInvalido('excedente_insuficiente')
        if categoria == 'servicio':                  # 01D: protege las reservas de excedente pendientes
            _validar_reembolso_servicio(cita, movs + [{'id': 0, 'tipo': 'reembolso', 'estado': estado,
                                                       'categoria': 'servicio', 'monto_centavos': centavos}])
        _referencia_libre(db, metodo, ref)
        nuevo = db.execute(
            'INSERT INTO pagos (cita_id, cliente_tel, profesional_id, tipo, metodo, receptor, monto_centavos, moneda, '
            'estado, categoria, referencia_externa, clave_idempotencia, huella, reembolsa_pago_id, nota, '
            'registrado_por, creado_en, recibido_en) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (original['cita_id'], original['cliente_tel'], original['profesional_id'], 'reembolso', metodo,
             devuelto_por, centavos, MONEDA, estado, categoria, ref, clave, huella, pago_id, motivo, usuario,
             ahora, ahora if estado == 'recibido' else None)).lastrowid
        _evento(db, nuevo, 'registro', None, estado, usuario, motivo, ahora)
        return nuevo, True

    return _con_reintento_idempotente(db, clave, huella, lambda: _transaccion(db, base['cita_id'], operacion, usuario, ahora))


def cambiar_estado(db, pago_id, nuevo, *, usuario, motivo, ahora):
    """pendiente → recibido | rechazado | anulado · recibido → anulado. Registra usuario, fecha y
    motivo (obligatorio salvo para confirmar la recepción). Nunca borra ni cambia montos."""
    if nuevo not in ESTADOS:
        raise PagoInvalido('estado_invalido')
    usuario = _texto_obligatorio(usuario, 'usuario_obligatorio', 80)
    motivo = (motivo or '').strip()[:500]
    if nuevo in ('rechazado', 'anulado') and not motivo:
        raise PagoInvalido('motivo_obligatorio')
    pago_id = int(pago_id)
    base = _fila(db, 'SELECT cita_id FROM pagos WHERE id = ?', (pago_id,))
    if base is None:
        raise PagoInvalido('pago_inexistente')

    def operacion():
        p = _fila(db, 'SELECT * FROM pagos WHERE id = ?', (pago_id,))
        if nuevo not in TRANSICIONES[p['estado']]:
            raise PagoInvalido('transicion_invalida')
        if nuevo in ('anulado', 'rechazado') and p['tipo'] != 'reembolso' and db.execute(
                "SELECT 1 FROM pagos WHERE reembolsa_pago_id = ? AND estado IN ('pendiente','recibido')",
                (pago_id,)).fetchone():
            raise PagoInvalido('tiene_reembolsos')
        # 01C.1 · Validaciones de saldo dentro de la misma transacción (cita bloqueada en PG).
        cita = _fila(db, 'SELECT id, tel, precio, estado, fecha FROM citas WHERE id = ?', (p['cita_id'],))
        movs = movimientos(db, p['cita_id'])
        if p['tipo'] == 'reembolso' and nuevo == 'recibido':
            original = _fila(db, 'SELECT estado FROM pagos WHERE id = ?', (p['reembolsa_pago_id'],))
            if original is None or original['estado'] != 'recibido':
                raise PagoInvalido('reembolso_de_no_recibido')
            # la reserva ya está entre las devoluciones vigentes: se excluye para no restarla dos veces;
            # conserva su prioridad frente a reembolsos de servicio posteriores (hasta_id)
            if p['categoria'] == 'excedente' and cita is not None and \
                    p['monto_centavos'] > excedente_disponible(cita, movs, excluir_id=pago_id, hasta_id=pago_id):
                raise PagoInvalido('excedente_insuficiente')
            # un reembolso de servicio pendiente ya cuenta como vigente: confirmarlo no lo suma otra vez
            if p['categoria'] == 'servicio' and cita is not None:
                _validar_reembolso_servicio(cita, movs)
        if (p['tipo'] in TIPOS_COBRO and p['estado'] == 'recibido' and nuevo == 'anulado' and cita is not None
                and excedente_disponible(cita, movs, sin_cobro=pago_id) < 0):
            raise PagoInvalido('excedente_comprometido')
        cur = db.execute('UPDATE pagos SET estado = ?, recibido_en = CASE WHEN ? = \'recibido\' THEN ? ELSE recibido_en END, '
                         'actualizado_en = ? WHERE id = ? AND estado = ?',
                         (nuevo, nuevo, ahora, ahora, pago_id, p['estado']))
        if cur.rowcount != 1:
            raise PagoInvalido('cambio_concurrente')
        _evento(db, pago_id, nuevo, p['estado'], nuevo, usuario, motivo, ahora)
        return p['estado']

    return _transaccion(db, base['cita_id'], operacion, usuario, ahora)


# ── Lectura ──────────────────────────────────────────────────

def movimientos(db, cita_id):
    return [dict(r) for r in db.execute('SELECT * FROM pagos WHERE cita_id = ? ORDER BY creado_en, id',
                                        (cita_id,)).fetchall()]


def eventos(db, cita_id):
    return [dict(r) for r in db.execute(
        'SELECT e.*, p.tipo, p.monto_centavos, p.metodo FROM pagos_eventos e JOIN pagos p ON p.id = e.pago_id '
        'WHERE p.cita_id = ? ORDER BY e.creado_en, e.id', (cita_id,)).fetchall()]


def registro_desde(db):
    """Fecha (YYYY-MM-DD, Panamá) en que se activó el registro de pagos (migración 0003), o None."""
    try:
        fila = db.execute("SELECT aplicada_en FROM schema_migraciones WHERE version = '0003'").fetchone()
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return None
    return str(fila[0])[:10] if fila and fila[0] else None


def cargar(db):
    """Todos los movimientos (para métricas). Lista vacía si la migración no está aplicada."""
    if not disponible(db):
        return []
    return [dict(r) for r in db.execute('SELECT * FROM pagos ORDER BY creado_en, id').fetchall()]


POR_PAGINA = 100


def _filtros(desde=None, hasta=None, metodo=None, estado=None, cita_id=None, tipo=None):
    """WHERE común a listar() y totales(): ambos ven exactamente el mismo conjunto filtrado.
    La fecha es la del movimiento (recibido o registrado), igual que fecha_movimiento()."""
    sql, params = ' WHERE 1=1', []
    fecha = 'substr(COALESCE(p.recibido_en, p.creado_en), 1, 10)'
    if desde:
        sql += f' AND {fecha} >= ?'; params.append(desde.isoformat())
    if hasta:
        sql += f' AND {fecha} <= ?'; params.append(hasta.isoformat())
    if metodo:
        sql += ' AND p.metodo = ?'; params.append(metodo)
    if estado:
        sql += ' AND p.estado = ?'; params.append(estado)
    if tipo:
        sql += ' AND p.tipo = ?'; params.append(tipo)
    if cita_id:
        sql += ' AND p.cita_id = ?'; params.append(int(cita_id))
    return sql, params


def listar(db, *, limite=POR_PAGINA, offset=0, **filtros):
    """Una página de movimientos con datos de su cita. Orden estable: fecha del movimiento y, en
    empate, id (ambos descendentes), así cada registro aparece en una sola página."""
    where, params = _filtros(**filtros)
    sql = ('SELECT p.*, c.nombre AS cita_nombre, c.fecha AS cita_fecha, c.hora AS cita_hora, '
           'c.servicio AS cita_servicio FROM pagos p LEFT JOIN citas c ON c.id = p.cita_id' + where +
           ' ORDER BY COALESCE(p.recibido_en, p.creado_en) DESC, p.id DESC LIMIT ? OFFSET ?')
    params += [int(limite), max(int(offset), 0)]
    return [dict(r) for r in db.execute(sql, tuple(params)).fetchall()]


def totales(db, **filtros):
    """Totales sobre TODO el conjunto filtrado (no sobre la página visible)."""
    where, params = _filtros(**filtros)
    fila = db.execute(
        "SELECT COUNT(*), "
        "COALESCE(SUM(CASE WHEN p.estado = 'recibido' AND p.tipo <> 'reembolso' THEN p.monto_centavos END), 0), "
        "COALESCE(SUM(CASE WHEN p.estado = 'recibido' AND p.tipo = 'reembolso' THEN p.monto_centavos END), 0), "
        "COALESCE(SUM(CASE WHEN p.estado = 'pendiente' THEN 1 END), 0) "
        "FROM pagos p" + where, tuple(params)).fetchone()
    registros, cobrado, reembolsos, pendientes = (int(fila[i]) for i in range(4))    # por posición: en PostgreSQL la fila es un diccionario
    return {'registros': registros, 'cobrado': cobrado, 'reembolsos': reembolsos,
            'neto': cobrado - reembolsos, 'pendientes': pendientes}


def fecha_movimiento(m):
    """Fecha (YYYY-MM-DD, Panamá) en que el dinero se movió: recibido_en, o el registro si no."""
    return str(m.get('recibido_en') or m.get('creado_en') or '')[:10]


# ── Cálculos puros ───────────────────────────────────────────

SERVICIO_PREVISTO = ('pendiente', 'pendiente_pago', 'por_revisar', 'confirmada')


def cobertura(cita, registro_desde):
    """
    ¿Hay evidencia suficiente para afirmar el saldo de la cita? Mismo criterio en la ficha y en Métricas.
      'completa'  → la cita es del día de inicio del registro de pagos o posterior (o no se indicó fecha
                    de inicio: cálculo puro como en 01C)
      'anterior'  → la cita es anterior al registro: pudo pagarse sin dejar constancia → saldo desconocido
      'sin_fecha' → la fecha de la cita no es válida → saldo desconocido
    """
    if not registro_desde:
        return 'completa'
    fecha = reservas.normalizar_fecha(cita.get('fecha'))
    if fecha is None:
        return 'sin_fecha'
    return 'anterior' if fecha < str(registro_desde)[:10] else 'completa'


def excedente_disponible(cita, movs, *, excluir_id=None, sin_cobro=None, hasta_id=None):
    """
    Excedente que todavía se puede comprometer en devoluciones (centavos; negativo = inconsistencia):
        cobros RECIBIDOS − reembolsos de servicio vigentes − precio − devoluciones de excedente vigentes
    Las devoluciones vigentes incluyen las ya devueltas (recibido) y las reservadas (pendiente).
    Un cobro pendiente NO financia devoluciones. excluir_id: devolución que se está confirmando (ya está
    contada como reserva). sin_cobro: cobro que se quiere anular (se simula su ausencia).
    hasta_id (01D): solo cuenta los reembolsos de SERVICIO registrados antes de ese movimiento. Al
    confirmar una reserva de excedente, la reserva conserva su prioridad frente a reembolsos de servicio
    registrados después (solo posibles en datos heredados de 01C.1, donde ese cruce no se bloqueaba).
    """
    recibidos = sum(m['monto_centavos'] for m in movs
                    if m['tipo'] in TIPOS_COBRO and m['estado'] == 'recibido' and m['id'] != sin_cobro)
    vigentes = [m for m in movs if m['tipo'] == 'reembolso' and m['estado'] in VIGENTES and m['id'] != excluir_id]
    servicio = sum(m['monto_centavos'] for m in vigentes if m.get('categoria') == 'servicio'
                   and (hasta_id is None or m['id'] < hasta_id))
    excedente = sum(m['monto_centavos'] for m in vigentes if m.get('categoria') == 'excedente')
    estado = (cita.get('estado') or '').strip()
    precio = centavos_de_precio(cita.get('precio'))
    if estado == 'completada' or estado in SERVICIO_PREVISTO:
        tope = 0 if precio is None else max(recibidos - servicio - precio, 0)
    elif estado == 'no_asistio':                 # anticipo retenido: su destino es una política futura
        tope = 0
    else:                                        # rechazada: todo lo cobrado es del cliente
        tope = max(recibidos - servicio, 0)
    return tope - excedente


def reservas_de_excedente(movs):
    """Devoluciones de excedente registradas como pendientes (dinero reservado que aún no salió)."""
    return [m for m in movs if m['tipo'] == 'reembolso' and m['estado'] == 'pendiente'
            and m.get('categoria') == 'excedente']


def conflicto_devoluciones(cita, movs):
    """True si hay una reserva de excedente pendiente que ya no tiene respaldo (excedente disponible
    negativo). 01D lo impide al registrar; puede existir en datos registrados con 01C.1."""
    return bool(reservas_de_excedente(movs)) and excedente_disponible(cita, movs) < 0


def _validar_reembolso_servicio(cita, movs):
    """Un reembolso de SERVICIO (ya incluido en `movs` como vigente) no puede dejar sin respaldo una
    reserva de excedente pendiente. Las devoluciones ya efectuadas no bloquean."""
    if conflicto_devoluciones(cita, movs):
        raise PagoInvalido('reserva_excedente_pendiente')


def resumen_cita(cita, movs, *, registro_desde=None):
    """
    Estado financiero de una cita a partir de sus movimientos (solo cuentan los RECIBIDOS).
      recibido        = depósitos + pagos adicionales
      reembolsado     = devoluciones de excedente + reembolsos del servicio
      cobrado_neto    = recibido − reembolsado
      neto_servicio   = min(cobrado_neto, precio) si la cita está completada (si no, 0)
      saldo_a_favor   = lo cobrado de más que aún no se devolvió (excedente pendiente)
      saldo_pendiente = lo que falta cobrar del servicio
      devolucion_pendiente = devoluciones registradas como pendientes (aún no salió el dinero)
      saldo_desconocido    = la cita es anterior al registro de pagos (registro_desde): no se afirma
                             deuda ni pago; saldo_pendiente y base_comision quedan en None
    Ejemplo obligatorio: precio $30, pagó $35, se devolvieron $5 → neto $30, base $30 (nunca $25).
    """
    cobros = [m for m in movs if m['tipo'] in TIPOS_COBRO and m['estado'] == 'recibido']
    devol = [m for m in movs if m['tipo'] == 'reembolso' and m['estado'] == 'recibido']
    reservadas = [m for m in movs if m['tipo'] == 'reembolso' and m['estado'] == 'pendiente']
    depositos = sum(m['monto_centavos'] for m in cobros if m['tipo'] == 'deposito')
    adicionales = sum(m['monto_centavos'] for m in cobros if m['tipo'] != 'deposito')
    recibido = depositos + adicionales
    excedente_devuelto = sum(m['monto_centavos'] for m in devol if m['categoria'] == 'excedente')
    reembolso_servicio = sum(m['monto_centavos'] for m in devol if m['categoria'] == 'servicio')
    reembolsado = excedente_devuelto + reembolso_servicio
    neto = recibido - reembolsado
    precio = centavos_de_precio(cita.get('precio'))
    estado = (cita.get('estado') or '').strip()
    pendientes = sum(m['monto_centavos'] for m in movs if m['tipo'] in TIPOS_COBRO and m['estado'] == 'pendiente')

    retenido = 0
    if estado == 'completada':
        if precio is None:
            neto_servicio, saldo_pendiente, saldo_a_favor = max(neto, 0), None, 0
        else:
            neto_servicio = max(min(neto, precio), 0)
            saldo_pendiente = max(precio - neto, 0)
            saldo_a_favor = max(neto - precio, 0)
    elif estado in SERVICIO_PREVISTO:
        neto_servicio = 0
        saldo_pendiente = None if precio is None else max(precio - neto, 0)
        saldo_a_favor = 0 if precio is None else max(neto - precio, 0)
    elif estado == 'no_asistio':                 # anticipo retenido; la política de destino es futura
        neto_servicio, saldo_pendiente, saldo_a_favor, retenido = 0, 0, 0, max(neto, 0)
    else:                                        # rechazada: todo lo cobrado es a favor del cliente
        neto_servicio, saldo_pendiente, saldo_a_favor = 0, 0, max(neto, 0)
    cob = cobertura(cita, registro_desde)
    desconocido = cob != 'completa'
    base = neto_servicio if estado == 'completada' else 0
    if desconocido:                              # sin evidencia previa al registro: no se infiere deuda ni pago
        saldo_pendiente, base = None, None
    return {
        'precio': precio, 'depositos': depositos, 'adicionales': adicionales, 'recibido': recibido,
        'reembolsado': reembolsado, 'excedente_devuelto': excedente_devuelto,
        'reembolso_servicio': reembolso_servicio, 'cobrado_neto': neto, 'neto_servicio': neto_servicio,
        'saldo_pendiente': saldo_pendiente, 'saldo_a_favor': saldo_a_favor, 'retenido': retenido,
        'pendiente_de_confirmar': pendientes,
        'devolucion_pendiente': sum(m['monto_centavos'] for m in reservadas),
        'excedente_reservado': sum(m['monto_centavos'] for m in reservadas if m.get('categoria') == 'excedente'),
        'cobertura': cob, 'saldo_desconocido': desconocido,
        'base_comision': base,
    }


def reembolsable(movs, pago_id):
    """Importe que aún se puede devolver de un pago recibido."""
    p = next((m for m in movs if m['id'] == pago_id), None)
    if p is None or p['tipo'] == 'reembolso' or p['estado'] != 'recibido':
        return 0
    ya = sum(m['monto_centavos'] for m in movs if m.get('reembolsa_pago_id') == pago_id and m['estado'] in VIGENTES)
    return max(p['monto_centavos'] - ya, 0)


MOTIVOS_NO_LIQUIDABLE = {
    'servicio_no_cerrado': 'el servicio todavía no está cerrado',
    'saldo_desconocido': 'saldo desconocido (cita anterior al registro de pagos)',
    'conflicto_devoluciones': 'conflicto entre devoluciones: una devolución de excedente pendiente quedó sin '
                              'respaldo; confírmala si se hizo o recházala con motivo',
    'devolucion_pendiente': 'hay una devolución pendiente de confirmar',
    'excedente_pendiente': 'hay excedente del cliente sin devolver',
    'profesional_sin_identificar': 'un cobro o una devolución de «profesional» no identifica a la persona: revisar '
                                   'antes de liquidar (no se atribuye al responsable vigente)',
}


def profesional_sin_identificar(movs):
    """02A.1 · REGLA ÚNICA: algún movimiento recibido o pendiente (cobro o devolución) cuyo receptor es
    «profesional» sin profesional_id. Nunca se infiere la persona a partir del responsable de la cita."""
    return any(m.get('receptor') == 'profesional' and m.get('profesional_id') is None
               and m.get('estado') in ('recibido', 'pendiente') for m in movs)


def _bloqueo_por_devoluciones(cita, movs):
    if conflicto_devoluciones(cita, movs):
        return 'conflicto_devoluciones'
    if any(m['tipo'] == 'reembolso' and m['estado'] == 'pendiente' for m in movs):
        return 'devolucion_pendiente'
    return ''


def estado_liquidacion(cita, movs, *, registro_desde=None, piloto=False):
    """(liquidable, motivo) para mostrar en la ficha, sin tasa: misma lógica que simular_liquidacion."""
    s = simular_liquidacion(cita, movs, Decimal('0'), registro_desde=registro_desde, piloto=piloto)
    return s['liquidable'], s['motivo']


def simular_liquidacion(cita, movs, tasa, destino_inasistencia='profesional', *, registro_desde=None, piloto=False):
    """
    SIMULACIÓN pura de la liquidación entre plataforma y profesional para UNA cita. No activa
    ninguna comisión real ni escribe nada. `tasa` es obligatoria (Decimal, p. ej. Decimal('0.15')
    SOLO como ejemplo de prueba): no existe una tasa comercial definida.
      · base de comisión = neto del servicio (sin excedentes) de una cita completada
      · comisión = base × tasa, en centavos, ROUND_HALF_UP
      · en_plataforma / en_profesional = dinero neto que tiene cada parte (cobros recibidos por
        ella − devoluciones hechas por ella)
      · saldo = (base − comisión) − en_profesional
            > 0 → la plataforma debe pagar ese importe al profesional
            < 0 → el profesional debe pagar ese importe a la plataforma
      · no asistió: comisión 0; el anticipo retenido va a `destino_inasistencia` (decisión futura)
      · con saldo a favor del cliente sin devolver, o una cita sin cerrar, no es liquidable
      · una cita anterior al registro de pagos (registro_desde) tiene saldo desconocido: no es liquidable
      · una devolución pendiente, o un conflicto entre devoluciones (01D), tampoco es liquidable
      · 02A.1 · con el piloto de profesionales (piloto=True): un movimiento de «profesional» sin
        identificar → no liquidable. Fuera del piloto se conserva la simulación histórica.
    """
    tasa = Decimal(str(tasa))
    if not (Decimal('0') <= tasa < Decimal('1')):
        raise ValueError('tasa fuera de rango')
    r = resumen_cita(cita, movs, registro_desde=registro_desde)
    rec = [m for m in movs if m['estado'] == 'recibido']

    def neto_de(parte):
        cobros = sum(m['monto_centavos'] for m in rec if m['tipo'] in TIPOS_COBRO and m['receptor'] == parte)
        devueltos = sum(m['monto_centavos'] for m in rec if m['tipo'] == 'reembolso' and m['receptor'] == parte)
        return cobros - devueltos

    en_plataforma, en_profesional = neto_de('plataforma'), neto_de('profesional')
    estado = (cita.get('estado') or '').strip()
    resultado = {'en_plataforma': en_plataforma, 'en_profesional': en_profesional, 'resumen': r,
                 'base_comision': 0, 'comision': 0, 'derecho_profesional': 0, 'derecho_plataforma': 0,
                 'saldo': 0, 'liquidable': False, 'motivo': ''}
    if estado in SERVICIO_PREVISTO:
        resultado['motivo'] = 'servicio_no_cerrado'
        return resultado
    if r['saldo_desconocido']:
        resultado['motivo'] = 'saldo_desconocido'
        return resultado
    if piloto and profesional_sin_identificar(movs):
        resultado['motivo'] = 'profesional_sin_identificar'
        return resultado
    bloqueo = _bloqueo_por_devoluciones(cita, movs)
    if bloqueo:
        resultado['motivo'] = bloqueo
        return resultado
    if r['saldo_a_favor']:
        resultado['motivo'] = 'excedente_pendiente'
        return resultado
    if estado == 'completada':
        base = r['base_comision']
        comision = redondear_centavos(Decimal(base) * tasa)
        derecho_prof, derecho_plat = base - comision, comision
    elif estado == 'no_asistio':
        base = comision = 0
        derecho_prof = r['retenido'] if destino_inasistencia == 'profesional' else 0
        derecho_plat = r['retenido'] - derecho_prof
    else:                                        # rechazada y todo devuelto
        base = comision = derecho_prof = derecho_plat = 0
    assert en_plataforma + en_profesional == derecho_prof + derecho_plat, 'el dinero no cuadra'
    resultado.update(base_comision=base, comision=comision, derecho_profesional=derecho_prof,
                     derecho_plataforma=derecho_plat, saldo=derecho_prof - en_profesional, liquidable=True)
    return resultado


def resumen_periodo(movs, citas, desde, hasta, ahora, registro_desde=None):
    """
    Indicadores financieros del dashboard (puro).
      · Cobros: por FECHA DEL MOVIMIENTO (recibido_en), dentro de [desde, hasta].
      · Saldos pendientes y a favor: FOTO A HOY (no dependen del periodo), con el mismo criterio de
        cobertura que la ficha (`cobertura`): las citas anteriores al registro de pagos tienen saldo
        desconocido y solo se cuentan (citas_sin_evidencia); no se asumen deudas ni cobros.
      · Proyectadas: citas confirmadas futuras, precio acordado menos anticipos netos recibidos.
    """
    d, h = desde.isoformat(), hasta.isoformat()
    rec = [m for m in movs if m['estado'] == 'recibido' and d <= fecha_movimiento(m) <= h]
    cobros = [m for m in rec if m['tipo'] in TIPOS_COBRO]
    devol = [m for m in rec if m['tipo'] == 'reembolso']
    total = sum(m['monto_centavos'] for m in cobros)
    por_metodo = []
    for k, nombre in METODOS.items():
        sub = [m for m in cobros if m['metodo'] == k]
        if sub:
            c = sum(m['monto_centavos'] for m in sub)
            por_metodo.append({'grupo': nombre, 'cantidad': len(sub), 'centavos': c,
                               'proporcion': round(c / total, 4) if total else 0})
    por_metodo.sort(key=lambda g: -g['centavos'])

    por_cita = {}
    for m in movs:
        por_cita.setdefault(m['cita_id'], []).append(m)
    saldos = {'pendiente': 0, 'citas_con_saldo': 0, 'a_favor': 0, 'citas_a_favor': 0, 'citas_sin_evidencia': 0}
    proy = {'valor': 0, 'anticipos': 0, 'por_cobrar': 0, 'citas': 0, 'sin_precio': 0}
    for c in citas:
        fecha = reservas.normalizar_fecha(c.get('fecha'))
        if fecha is None:
            continue
        estado = (c.get('estado') or '').strip()
        r = resumen_cita(c, por_cita.get(c['id'], []), registro_desde=registro_desde)
        if estado == 'confirmada' and reservas.es_servicio_futuro(fecha, c.get('hora'), ahora):
            proy['citas'] += 1
            if r['precio'] is None:
                proy['sin_precio'] += 1
            else:
                proy['valor'] += r['precio']
                proy['por_cobrar'] += r['saldo_pendiente'] or 0
            proy['anticipos'] += max(r['cobrado_neto'], 0)
        if estado == 'completada' and registro_desde:
            if r['saldo_desconocido']:
                saldos['citas_sin_evidencia'] += 1
            elif r['saldo_pendiente']:
                saldos['pendiente'] += r['saldo_pendiente']; saldos['citas_con_saldo'] += 1
        if r['saldo_a_favor']:
            saldos['a_favor'] += r['saldo_a_favor']; saldos['citas_a_favor'] += 1
    return {
        'recibido': total,
        'reembolsos': sum(m['monto_centavos'] for m in devol),
        'neto': total - sum(m['monto_centavos'] for m in devol),
        'depositos': sum(m['monto_centavos'] for m in cobros if m['tipo'] == 'deposito'),
        'movimientos': len(rec), 'por_metodo': {'grupos': por_metodo, 'total': total},
        'saldos': saldos, 'proyectadas': proy, 'registro_desde': registro_desde,
    }
