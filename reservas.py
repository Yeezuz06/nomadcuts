# ============================================================
#  NomadCuts — Reglas de integridad de las reservas
#  · Matriz de transiciones de estado (única fuente de verdad)
#  · Cambio de estado atómico: UPDATE condicional + verificación de filas afectadas
#  · Validación de disponibilidad compartida por web, panel y API
#  · Normalización canónica de fecha (YYYY-MM-DD) y hora (HH:MM)
#  · Inserción con manejo de conflictos de unicidad y rollback completo
#  Funciona igual con SQLite y Postgres (db.py).
# ============================================================

import logging
import re
import sqlite3
from datetime import date, datetime

log = logging.getLogger(__name__)

DIAS_SEMANA = ['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo']

# ── Estados y transiciones ───────────────────────────────────

ESTADOS = ('pendiente_pago', 'por_revisar', 'confirmada', 'completada', 'no_asistio', 'rechazada')

# Estado heredado de versiones antiguas: se trata como 'pendiente_pago'.
ALIAS = {'pendiente': 'pendiente_pago'}

TRANSICIONES = {
    'pendiente_pago': frozenset({'confirmada', 'rechazada'}),
    'por_revisar':    frozenset({'confirmada', 'rechazada'}),
    'confirmada':     frozenset({'completada', 'no_asistio', 'rechazada'}),
}

FINALES = frozenset({'completada', 'no_asistio', 'rechazada'})

# Estados que solo tienen sentido cuando el servicio ya empezó (nunca en el futuro)
REQUIEREN_SERVICIO_PASADO = frozenset({'completada', 'no_asistio'})

DURACION_MIN = 60          # duración actual de todos los servicios
SIN_HORA = '00:00'         # registros históricos del panel sin hora conocida

# Estados que ocupan un horario (todo menos la cita rechazada)
ESTADOS_QUE_OCUPAN = frozenset(set(ESTADOS) - {'rechazada'}) | frozenset(ALIAS)


def normalizar(estado):
    return ALIAS.get(estado, estado)


def transicion_permitida(actual, nuevo):
    return nuevo in TRANSICIONES.get(normalizar(actual), frozenset())


def origenes_permitidos(nuevo):
    """Estados (incluidos los alias heredados) desde los que se puede llegar a `nuevo`."""
    base = {e for e, destinos in TRANSICIONES.items() if nuevo in destinos}
    return base | {alias for alias, real in ALIAS.items() if real in base}


def cambiar_estado(db, cita_id, nuevo, *, desde=None, precio=None, ahora=None, confirmar=True):
    """
    Cambia el estado de una cita solo si la transición está autorizada.

    Control de concurrencia optimista: se lee la cita y el UPDATE exige el estado EXACTO
    que se leyó (`WHERE id=? AND estado=?`). Si otra operación cambió la cita entretanto,
    el UPDATE no afecta filas y la acción falla de forma controlada (sin excepción y sin
    notificaciones). Devuelve (cambiado, cita_antes):
      · cambiado=True  → la fila se actualizó en esta llamada (solo entonces se notifica).
      · cambiado=False → no existe, la transición no se permite desde el estado leído,
                         el servicio es futuro o perdió la carrera contra otra operación.
    `desde`  restringe los estados de origen aceptados (p. ej. los enlaces firmados).
    `ahora`  (datetime de Panamá) es obligatorio para completar / no asistió.
    `confirmar=False` (02A.1): no hace COMMIT; quien llama es dueño de la transacción (cierre atómico con
    la invalidación de propuestas). Por defecto, el comportamiento de siempre.
    """
    if nuevo not in ESTADOS:
        raise ValueError(f'estado desconocido: {nuevo}')
    if nuevo in REQUIEREN_SERVICIO_PASADO and ahora is None:
        raise ValueError(f'"{nuevo}" necesita la hora actual de Panamá (ahora)')

    antes = db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone()
    if antes is None:
        return False, None
    actual = normalizar(antes['estado'])
    if not transicion_permitida(actual, nuevo):
        return False, antes
    if desde is not None and actual not in set(desde):
        return False, antes
    if nuevo in REQUIEREN_SERVICIO_PASADO and es_servicio_futuro(antes['fecha'], antes['hora'], ahora):
        return False, antes

    asignaciones, params = ['estado=?'], [nuevo]
    if precio is not None:
        asignaciones.append('precio=?')
        params.append(precio)
    cur = db.execute(f'UPDATE citas SET {", ".join(asignaciones)} WHERE id=? AND estado=?',
                     (*params, cita_id, antes['estado']))
    if confirmar:
        db.commit()
    if cur.rowcount != 1:
        log.warning('Cita #%s: "%s" no se aplicó; otra operación la modificó primero', cita_id, nuevo)
        return False, antes
    return True, antes


def es_servicio_futuro(fecha_str, hora_str, ahora):
    """True si el servicio todavía no empieza (hora de Panamá). Fecha ilegible → futuro (no se cierra)."""
    fecha_d = leer_fecha(fecha_str)
    if fecha_d is None:
        return True
    hora_c = normalizar_hora(hora_str)
    if hora_c is None or hora_c == SIN_HORA:
        return fecha_d > ahora.date()
    return not ya_paso(fecha_d, leer_hora(hora_c), ahora)


# ── Normalización canónica ───────────────────────────────────

_FECHA_RE = re.compile(r'^\s*(\d{4})-(\d{1,2})-(\d{1,2})\s*$')
_HORA_RE = re.compile(r'^\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*$')


def normalizar_fecha(valor):
    """'2027-1-9' → '2027-01-09'. Devuelve None si no es una fecha válida."""
    m = _FECHA_RE.match(str(valor or ''))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def normalizar_hora(valor):
    """'9:00' → '09:00', '10:00:00' → '10:00'. Devuelve None si no es una hora válida."""
    m = _HORA_RE.match(str(valor or ''))
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59 or (m.group(3) and int(m.group(3)) > 59):
        return None
    return f'{h:02d}:{mi:02d}'


def variantes_fecha(fecha_c):
    """Formas no canónicas con que una fecha pudo guardarse antes (para encontrar choques heredados)."""
    a, m, d = fecha_c.split('-')
    return sorted({f'{a}-{mm}-{dd}' for mm in (m, str(int(m))) for dd in (d, str(int(d)))})


# ── Horario y disponibilidad ─────────────────────────────────

MENSAJES = {
    'sector': 'Elige un sector con cobertura abierta para poder reservar. Si el tuyo no aparece, consulta la cobertura.',
    'tarjeta_no_disponible': 'Aún no tienes completa la Tarjeta Nómada con este número. Quita el cupón o usa otro.',
    'tarjeta_en_uso': 'Ya tienes una reserva abierta con el beneficio de la Tarjeta Nómada. Quita el cupón para reservar.',
    'total_cambiado': 'El total cambió desde que lo revisaste. Pulsa «Revisar precio» y confirma el total final.',
    'excepcion_sin_motivo': 'Para registrar una excepción al beneficio escribe el motivo.',
    'fecha_invalida':   'No trabajamos ese día. Por favor elige otra fecha.',
    'hora_invalida':    'Esa hora no está disponible. Por favor elige otra.',
    'fecha_pasada':     'Esa fecha ya pasó. Elige una fecha futura.',
    'hora_pasada':      'Esa hora ya pasó. Elige un horario futuro.',
    'dia_cerrado':      'No trabajamos ese día. Por favor elige otra fecha.',
    'fuera_de_horario': 'Esa hora no está disponible. Por favor elige otra.',
    'ocupado':          'Ese horario ya está reservado. Elige otra hora.',
    'servicio_futuro':  'Un corte ya hecho no puede tener fecha u hora futura.',
    'profesional_no_disponible': 'Esa persona ya no está disponible a esa hora. Elige otra persona u otro horario.',   # UX-03
    # UX-02
    'condiciones_cambiaron': 'Cambiaron las condiciones de cobro desde que abriste el formulario. Revisa los importes y vuelve a enviar.',
    'duplicada': 'Ya recibimos una solicitud tuya para esa fecha y hora. Revisa el enlace de tu cita o entra a tu cuenta.',
    'configuracion_cobro': 'Ahora no podemos calcular el anticipo. Escríbenos por WhatsApp y NomadCuts te ayuda a reservar.',
    'precio_invalido': 'No pudimos calcular el total de este servicio. Escríbenos por WhatsApp y te ayudamos.',
}


def leer_fecha(fecha_str):
    c = normalizar_fecha(fecha_str)
    return date.fromisoformat(c) if c else None


def leer_hora(hora_str):
    c = normalizar_hora(hora_str)
    return datetime.strptime(c, '%H:%M').time() if c else None


def horario_del_dia(db, fecha_str):
    """Fila de horario para la fecha (o None si la fecha es inválida)."""
    d = leer_fecha(fecha_str)
    if d is None:
        return None
    return db.execute('SELECT * FROM horario WHERE dia = ?', (DIAS_SEMANA[d.weekday()],)).fetchone()


def _minutos(hora_c):
    h, m = hora_c.split(':')
    return int(h) * 60 + int(m)


def generar_horas(hora_inicio, hora_fin, duracion=DURACION_MIN):
    """
    Inicios de franja desde la apertura (respetando sus minutos) cada `duracion` minutos.
    Solo se ofrecen franjas que TERMINAN a más tardar a la hora de cierre.
    08:30–18:00 → 08:30 … 16:30   ·   08:00–17:30 → 08:00 … 16:00
    """
    ini, fin = normalizar_hora(hora_inicio), normalizar_hora(hora_fin)
    if not ini or not fin:
        return []
    horas, t, cierre = [], _minutos(ini), _minutos(fin)
    while t + duracion <= cierre:
        horas.append(f'{t // 60:02d}:{t % 60:02d}')
        t += duracion
    return horas


def ya_paso(fecha_d, hora_t, ahora):
    """True si el inicio de la franja ya no es futuro (en hora de Panamá)."""
    if fecha_d < ahora.date():
        return True
    return fecha_d == ahora.date() and hora_t is not None and hora_t <= ahora.time().replace(tzinfo=None)


def validar_franja(db, fecha_str, hora_str, ahora, *, permitir_pasado=False,
                   ignorar_horario=False, comprobar_choque=True, excluir_id=None):
    """
    Validación única de disponibilidad. Devuelve None si la franja es válida o el
    código del problema (clave de MENSAJES). `ahora` es un datetime de Panamá.
      · Reservas web, panel y API: valores por defecto (futuro, dentro del horario, libre).
      · Registro histórico desde el panel: permitir_pasado=True, ignorar_horario=True.
    """
    fecha_str, hora_str = normalizar_fecha(fecha_str), normalizar_hora(hora_str)
    if fecha_str is None:
        return 'fecha_invalida'
    if hora_str is None:
        return 'hora_invalida'
    fecha_d, hora_t = leer_fecha(fecha_str), leer_hora(hora_str)
    if not permitir_pasado:
        if fecha_d < ahora.date():
            return 'fecha_pasada'
        if ya_paso(fecha_d, hora_t, ahora):
            return 'hora_pasada'
    if not ignorar_horario:
        horario = horario_del_dia(db, fecha_str)
        if not horario or not horario['activo']:
            return 'dia_cerrado'
        if hora_str not in generar_horas(horario['hora_inicio'], horario['hora_fin']):
            return 'fuera_de_horario'
    if comprobar_choque and franja_ocupada(db, fecha_str, hora_str, excluir_id):
        return 'ocupado'
    return None


def validar_historico(fecha_str, hora_str, ahora):
    """'El corte ya se hizo': nunca en el futuro (hora de Panamá), aunque no tenga hora."""
    fecha_c = normalizar_fecha(fecha_str)
    if fecha_c is None:
        return 'fecha_invalida'
    hora_c = normalizar_hora(hora_str) if hora_str else SIN_HORA
    if hora_c is None:
        return 'hora_invalida'
    if es_servicio_futuro(fecha_c, hora_c, ahora):
        return 'servicio_futuro'
    return None


def _citas_activas_del_dia(db, fecha_c):
    variantes = variantes_fecha(fecha_c)
    return db.execute(
        f"SELECT id, hora FROM citas WHERE estado != 'rechazada' "
        f"AND fecha IN ({', '.join('?' * len(variantes))})", tuple(variantes)).fetchall()


def se_solapan(inicio_a, inicio_b, duracion=DURACION_MIN):
    """Dos servicios de `duracion` minutos se solapan si sus intervalos [inicio, inicio+duración)
    se cruzan. 10:00 y 10:30 se solapan; 10:00 y 11:00 son consecutivos y NO se solapan."""
    return abs(_minutos(inicio_a) - _minutos(inicio_b)) < duracion


def _inicios_ocupados(db, fecha_c, excluir_id=None):
    """Horas de inicio (canónicas) de las citas activas del día. Los registros sin hora
    ('00:00', cortes históricos) no ocupan ningún intervalo."""
    inicios = []
    for r in _citas_activas_del_dia(db, fecha_c):
        h = normalizar_hora(r['hora'])
        if h and h != SIN_HORA and r['id'] != excluir_id:
            inicios.append(h)
    return inicios


def franja_ocupada(db, fecha_str, hora_str, excluir_id=None):
    """
    True si el intervalo [hora, hora + 60 min) se solapa con alguna cita activa del día.
    Compara en forma canónica ('2027-1-9 9:00' = '2027-01-09 09:00') y por intervalos,
    no por hora de inicio exacta: una cita 10:00–11:00 bloquea 09:30 y 10:30, pero no 09:00 ni 11:00.
    """
    fecha_c, hora_c = normalizar_fecha(fecha_str), normalizar_hora(hora_str)
    if fecha_c is None or hora_c is None:
        return False
    return any(se_solapan(hora_c, h) for h in _inicios_ocupados(db, fecha_c, excluir_id))


def horas_para_formulario(db, fecha_str, ahora):
    """Respuesta de /agendar/horas-tomadas. Nunca ofrece franjas vencidas."""
    fecha_str = normalizar_fecha(fecha_str)
    fecha_d = leer_fecha(fecha_str)
    if fecha_d is None:
        return {'cerrado': True, 'horas': [], 'disponibles': []}
    horario = horario_del_dia(db, fecha_str)
    if not horario or not horario['activo']:
        return {'cerrado': True, 'horas': [], 'disponibles': []}
    if fecha_d < ahora.date():
        return {'cerrado': False, 'vencido': True, 'tomadas': [], 'disponibles': []}
    disponibles = [h for h in generar_horas(horario['hora_inicio'], horario['hora_fin'])
                   if not ya_paso(fecha_d, leer_hora(h), ahora)]
    # 'tomadas' = franjas ofrecidas que se solapan con una cita existente (el formulario las
    # muestra como ocupadas); se calcula por intervalos, no por coincidencia exacta de inicio.
    ocupados = _inicios_ocupados(db, fecha_str)
    tomadas = [h for h in generar_horas(horario['hora_inicio'], horario['hora_fin'])
               if any(se_solapan(h, o) for o in ocupados)]
    return {'cerrado': False, 'tomadas': tomadas, 'disponibles': disponibles}


# ── Inserción con manejo de conflictos ───────────────────────

INDICE_FRANJA = 'ux_citas_franja_activa'


class FranjaNoDisponible(Exception):
    """La franja no se puede reservar; `motivo` es una clave de MENSAJES."""

    def __init__(self, motivo):
        super().__init__(motivo)
        self.motivo = motivo


class FranjaOcupada(FranjaNoDisponible):
    """Choque detectado por el índice único (última defensa, en la propia base)."""

    def __init__(self, motivo='ocupado'):
        super().__init__(motivo)


def es_conflicto_de_franja(exc):
    """True si la excepción es la violación del índice único de franjas (SQLite o Postgres)."""
    if isinstance(exc, sqlite3.IntegrityError):
        texto = str(exc)
        return 'UNIQUE' in texto and ('citas.fecha' in texto or INDICE_FRANJA in texto)
    if getattr(exc, 'sqlstate', None) == '23505':
        diag = getattr(exc, 'diag', None)
        return getattr(diag, 'constraint_name', None) in (INDICE_FRANJA, None)
    return False


def es_postgres(db):
    """La conexión de db.py para Postgres envuelve a psycopg en `_conn`; sqlite3 no."""
    return hasattr(db, '_conn')


def bloquear_dia(db, fecha_c):
    """
    Abre la transacción PROPIA de la reserva (db.iniciar_transaccion) y serializa las reservas del
    MISMO día (opción A, informe 01A):
      · Postgres: pg_advisory_xact_lock(hashtext('citas:<fecha>')). Se libera solo con COMMIT o
        ROLLBACK; las reservas de días distintos no se esperan entre sí.
      · SQLite: BEGIN IMMEDIATE (bloqueo de escritura de toda la base).
    Nunca confirma escrituras ajenas: si la conexión trae escrituras pendientes lanza
    db.TransaccionAjena y no las toca (ni commit ni rollback). La clave podrá incluir
    profesional_id en la fase multiprofesional.
    """
    import db as dbmod
    dbmod.iniciar_transaccion(db)
    if es_postgres(db):
        db.execute('SELECT pg_advisory_xact_lock(hashtext(?))', (f'citas:{fecha_c}',))


def reservar(db, fecha, validar, escribir):
    """
    Reserva serializada: bloqueo del día → validación → escritura → COMMIT, todo en UNA transacción.
      validar(db)  → None si la franja sigue libre, o el código del problema (clave de MENSAJES)
      escribir(db) → resultado (p. ej. id de la cita); cliente del CRM + cita
    Lanza FranjaNoDisponible(motivo) (o FranjaOcupada si la detecta el índice único) y deja la base
    sin cambios. Las notificaciones deben enviarse DESPUÉS, solo si esta función retorna.
    """
    fecha_c = normalizar_fecha(fecha)
    if fecha_c is None:                       # sin fecha válida no hay día que bloquear
        raise FranjaNoDisponible(validar(db) or 'fecha_invalida')

    def dentro(db):
        problema = validar(db)
        if problema:
            raise FranjaNoDisponible(problema)
        return escribir(db)

    import db as dbmod
    try:
        bloquear_dia(db, fecha_c)
    except dbmod.TransaccionAjena:
        raise                                 # escrituras de otro código: ni commit ni rollback
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        raise
    return insertar_en_transaccion(db, dentro)


def insertar_en_transaccion(db, escribir):
    """
    Ejecuta `escribir(db)` (cliente del CRM + cita) como UNA transacción.
    Si algo falla se hace rollback completo: no quedan clientes ni citas a medias.
    Un choque con el índice único se traduce en FranjaOcupada; lo demás se propaga.
    Las notificaciones deben enviarse DESPUÉS, solo si esta función retorna.
    """
    try:
        resultado = escribir(db)
        db.commit()
        return resultado
    except Exception as exc:
        try:
            db.rollback()
        except Exception:
            pass
        if es_conflicto_de_franja(exc):
            raise FranjaOcupada() from exc
        raise
