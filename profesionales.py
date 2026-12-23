"""
Fase 02A · Primer profesional invitado.

Una sola agenda global (fase 00): este módulo NO crea citas, no cambia su estado, su horario ni sus
pagos. Modela aparte quién atiende cada cita:
  · profesionales           titular / invitados, con estado evaluación → habilitado ⇄ pausado.
  · propuestas              Jesús propone una cita a un profesional y registra la respuesta que recibe
                            por fuera de la plataforma. Una sola pendiente por cita.
  · cita_responsables       el responsable explícito (uno por cita).
  · asignacion_eventos      historial inmutable con responsable administrativo, fecha, acción y motivo.

Reglas clave:
  · Aceptar una propuesta no confirma la reserva ni el pago; rechazarla no rechaza la cita.
  · Con responsable, sigue a cargo hasta que se acepte el relevo. Reasignar deja «sin efecto» la
    propuesta pendiente: una respuesta tardía ya no puede sustituir al nuevo responsable.
  · Citas cerradas (completada, no asistió, rechazada): su asignación no se modifica y sus propuestas
    pendientes quedan sin efecto.
  · Quién atiende ≠ quién recibe el dinero: no se rellena pagos.profesional_id ni se mueven anticipos.
  · Todas las escrituras: transacción propia + bloqueo (SQLite BEGIN IMMEDIATE / Postgres advisory lock),
    actualizaciones condicionales (estado/versión) e idempotencia.
  · Sin migración 0005 o con PILOTO_PROFESIONALES=0 el panel funciona como antes.
"""

import hashlib
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

import config
import crm
import db as dbmod
import pagos
import reservas
from migraciones.m0005_profesionales import TABLAS

PANAMA = timezone(timedelta(hours=-5))
CATALOGO = tuple(n for _, n, _ in crm.SERVICIOS)          # nombres del catálogo existente (sin precios)
ROLES = {'titular': 'Titular', 'invitado': 'Invitado'}
ESTADOS = {'evaluacion': 'En evaluación', 'habilitado': 'Habilitado', 'pausado': 'Pausado'}
MOTIVOS_RECHAZO = {'horario': 'Horario', 'distancia': 'Distancia o traslado', 'servicio': 'Servicio',
                   'disponibilidad': 'Sin disponibilidad', 'otro': 'Otro'}
ESTADOS_PROPUESTA = {'pendiente': 'Esperando respuesta', 'aceptada': 'Aceptada', 'rechazada': 'Rechazada',
                     'retirada': 'Retirada', 'sin_efecto': 'Sin efecto'}
ACCIONES = {'alta': 'Alta del perfil', 'edicion': 'Perfil editado', 'revision': 'Revisión registrada',
            'habilitar': 'Habilitado', 'pausar': 'Pausado', 'asumir': 'Asumida por el titular',
            'proponer': 'Propuesta', 'aceptar': 'Aceptación registrada', 'rechazar': 'Rechazo registrado',
            'retirar': 'Propuesta retirada', 'reasignar': 'Reasignada', 'sin_efecto': 'Propuesta sin efecto'}
DIAS_CERCANA = 2                                          # «cercana sin cobertura»: hoy y los 2 días siguientes

MENSAJES = {
    'saldo_pendiente': 'Sus solicitudes nuevas están en pausa por un saldo por entregar. Lo ya confirmado sigue igual: '
                       'verifica su abono en Saldos o propón a otra persona.',
    'subsidio_por_definir': 'Es un canje de la Tarjeta Nómada (servicio a $0): falta definir quién paga al profesional '
                            'invitado. El derecho del cliente se conserva; puedes atenderla tú.',
    'propuesta_vencida': 'El plazo para responder terminó. NomadCuts buscará otra opción con el cliente.',
    'fuera_de_disponibilidad': 'Esa hora queda fuera de la disponibilidad del profesional (horario, descanso, '
                               'ausencia o bloqueo). Elige otra hora u otra persona.',
    'agenda_ocupada': 'El profesional ya tiene otra cita (o una reserva provisional) que se cruza con esa hora.',
    'cierre_pendiente': 'Hay un cierre solicitado por la persona responsable: resuélvelo (validar o rechazar con motivo) antes del relevo.',
    'asignacion_en_revision': 'Cambiaron las condiciones de la asignación: regularízala (profesional y cliente) antes de completar o liquidar.',
    'traslado_insuficiente': 'Con el tiempo de traslado entre zonas, el profesional no llega a tiempo.',
    'zona_no_cubierta': 'El profesional no cubre la zona de esta cita.',
    'sin_migracion': 'El piloto de profesionales no está activo en esta base (migración 0005 sin aplicar).',
    'no_encontrado': 'No se encontró el registro.',
    'nombre': 'Escribe un nombre de al menos 2 letras.',
    'rol': 'Elige titular o invitado.',
    'servicios': 'Elige al menos un servicio del catálogo.',
    'texto_largo': 'Uno de los campos es demasiado largo.',
    'titular_existe': 'Ya existe un perfil titular.',
    'cambio_concurrente': 'Otro administrador cambió este registro. Revisa los datos actuales y vuelve a intentarlo.',
    'revision_incompleta': 'Para habilitar a un invitado registra antes una revisión con trabajo de muestra, '
                           'herramientas e higiene y acuerdo de puntualidad.',
    'ya_en_ese_estado': 'El perfil ya está en ese estado.',
    'motivo': 'Indica el motivo.',
    'cita_cerrada': 'La cita ya está cerrada: su asignación no se modifica.',
    'cita_pasada': 'La hora de la cita ya pasó: no se puede proponer ni registrar una aceptación.',
    'sin_titular': 'Crea y habilita primero el perfil titular.',
    'profesional_no_habilitado': 'El profesional no está habilitado (en evaluación o pausado).',
    'servicio_incompatible': 'El profesional no tiene habilitado el servicio de esta cita.',
    'evaluacion_vencida': 'La evaluación de calidad no está vigente en la fecha de la cita (vencida o en pausa): '
                          'renuévala antes de asignar.',
    'evaluacion_servicio': 'La evaluación de calidad no incluye el servicio de esta cita.',
    'evaluacion_pendiente': 'Este invitado no tiene evaluación de calidad: queda pendiente de revisión.',
    'piloto_inactivo': 'El piloto de profesionales está desactivado (PILOTO_PROFESIONALES=0): no se registró ningún '
                       'cambio. Las reservas funcionan como siempre.',
    'equivalencia_improcedente': 'Esta cita tiene un servicio del catálogo: no lleva equivalencia. No se registró '
                                 'nada.',
    'sin_migracion_equivalencias': 'Para acreditar equivalencias hace falta la migración 0006 (no aplicada).',
    'zona_no_aproximada': 'La zona debe ser aproximada (barrio o sector): sin números, sin calle, casa o apartamento '
                          'y distinta de la dirección del cliente. Revísala antes de compartir la propuesta.',
    'respuesta_portal_no_valida': 'No hay una respuesta vigente del profesional en el portal (o cambiaron las '
                                  'condiciones). Pídele que confirme de nuevo o registra una respuesta recibida por fuera.',
    'conformidad_pendiente': 'Registra primero la conformidad del cliente con este profesional.',
    'conformidad_desactualizada': 'Las condiciones cambiaron desde la conformidad del cliente: vuelve a consultarle '
                                  'y registra una conformidad nueva.',
    'formulario_obsoleto': 'La cita cambió desde que abriste esta página (respuesta, conformidad, condiciones o '
                           'responsable). No se guardó nada: revisa la ficha actualizada y vuelve a intentarlo.',
    'respuesta_del_portal': 'El profesional respondió en el portal: confírmalo con «Confirmar asignación» (no se '
                            'puede registrar como respuesta recibida por fuera).',
    'portal_inactivo_formulario': 'El portal está apagado: esa página era del portal. Usa la ficha actualizada '
                                  '(flujo manual).',
    'regularizacion_pendiente': 'Falta la confirmación del profesional y/o la conformidad del cliente con las '
                                'condiciones actuales.',
    'sin_cambios': 'No hay cambios pendientes de regularizar.',
    'clave_conflicto': 'Ese formulario ya se usó con otros datos (otra persona, cita, zona o equivalencia). Actualiza '
                       'la página y vuelve a intentarlo: no se registró nada nuevo.',
    'revision_incompleta_vigente': 'La última revisión de este invitado está incompleta: complétala antes de '
                                   'proponerle, aceptarle o asignarle citas.',
    'cierre_fallido': 'No se pudo cerrar la cita: no se cambió su estado ni sus propuestas. Inténtalo de nuevo.',
    'servicio_heredado': 'El servicio de esta cita no está en el catálogo actual: confirma la revisión '
                         'manual eligiendo su equivalencia en el catálogo antes de continuar.',
    'zona': 'Indica una zona aproximada (sin dirección exacta).',
    'zona_sin_validar': 'Confirma que revisaste la zona y el tiempo de traslado antes de registrar la aceptación.',
    'propuesta_pendiente': 'Esta cita ya tiene una propuesta esperando respuesta. Regístrala o retírala antes.',
    'propuesta_no_pendiente': 'Esa propuesta ya no está pendiente (fue respondida, retirada o quedó sin efecto).',
    'ya_responsable': 'Ese profesional ya es el responsable de la cita.',
    'propuesta_abierta': 'Resuelve la propuesta pendiente antes de cerrar el servicio.',
    'precio_invalido': 'Introduce un precio válido en dólares, con hasta dos decimales y mínimo cero.',
    'sin_responsable': 'Esta cita se delegó: identifica al responsable antes de completarla.',
}


class AsignacionInvalida(ValueError):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(MENSAJES.get(codigo, codigo))


class SinMigracion(AsignacionInvalida):
    def __init__(self):
        super().__init__('sin_migracion')


# ── Disponibilidad ────────────────────────────────────────────

def disponible(db):
    """True si la migración 0005 está aplicada. Sin caché a propósito."""
    try:
        return all(dbmod.tiene_tabla(db, t) for t in TABLAS)
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


def con_equivalencias(db):
    """True si la migración 0006 (equivalencias estructuradas) está aplicada."""
    try:
        return dbmod.tiene_tabla(db, 'asignacion_equivalencias')
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


def equivalencias(db):
    """{cita_id: (profesional_id, servicio)} de la tabla 0006 (vacío sin ella)."""
    if not con_equivalencias(db):
        return {}
    return {f['cita_id']: (f['profesional_id'], f['servicio'])
            for f in db.execute('SELECT cita_id, profesional_id, servicio FROM asignacion_equivalencias').fetchall()}


def equivalencia_vigente(db, cita_id, pid, mapa=None):
    """Equivalencia acreditada para la ASIGNACIÓN VIGENTE (misma cita y mismo profesional), o ''.
    Nunca se deduce del texto de un evento."""
    fila = (mapa if mapa is not None else equivalencias(db)).get(cita_id)
    return fila[1] if fila and fila[0] == pid else ''


def _guardar_equivalencia(db, cita, pid, equivalencia, origen, usuario, ahora, propuesta_id=None):
    """Dentro de la transacción que fija al responsable: sustituye (o borra) la equivalencia de la cita."""
    if not con_equivalencias(db):
        return
    db.execute('DELETE FROM asignacion_equivalencias WHERE cita_id=?', (cita['id'],))
    if servicio_heredado(cita) and equivalencia in CATALOGO:
        db.execute('INSERT INTO asignacion_equivalencias (cita_id, profesional_id, servicio, origen, propuesta_id, '
                   'validado_por, validado_en) VALUES (?, ?, ?, ?, ?, ?, ?)',
                   (cita['id'], pid, equivalencia, origen, propuesta_id, usuario, _txt(ahora)))


def con_confirmaciones(db):
    """02B.1 · migración 0008 (conformidades por propuesta y condiciones de cada asignación) + integral · 0009
    (revisiones de condiciones). Sin 0009 el portal queda inactivo: no hay modo parcialmente migrado."""
    try:
        return all(dbmod.tiene_tabla(db, t) for t in
                   ('propuesta_conformidades', 'asignacion_condiciones', 'asignacion_reconfirmaciones',
                    'cita_revisiones'))
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


def portal_en_uso(db):
    """02B · portal del profesional: interruptor propio (apagado por defecto), depende del piloto, de 0007 y
    (02B.1) de 0008. Sin cualquiera de ellos, el flujo manual de 02A.1 sigue igual."""
    if not getattr(config, 'PORTAL_PROFESIONALES', False) or not activo(db):
        return False
    try:
        return dbmod.tiene_tabla(db, 'propuesta_respuestas') and con_confirmaciones(db)
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


_PALABRAS_DIRECCION = {'apto', 'apartamento', 'casa', 'piso', 'edificio', 'edif', 'torre', 'calle', 'avenida', 'ave',
                       'av', 'local', 'oficina', 'ph', 'manzana', 'lote', 'no'}


def zona_compartible(zona, cita):
    """Zona APROXIMADA apta para compartir con un profesional: sin números, sin palabras de dirección y
    distinta de la dirección del cliente. Nunca se usa la dirección como zona."""
    z = ' '.join((zona or '').split())
    if not z or len(z) > 60 or any(ch.isdigit() for ch in z) or '#' in z:
        return False
    palabras = {w.strip('.,;:').lower() for w in z.split()}
    if palabras & _PALABRAS_DIRECCION:
        return False
    direccion = ' '.join((cita.get('direccion') or '').split()).lower()
    return not direccion or z.lower() != direccion


def _zona_cond(cita, prop):
    """Zona de las condiciones: la aproximada de la propuesta + la zona VALIDADA de la cita (auditoría · H4), para
    que un cambio de zona —aunque tenga el mismo recargo— exija reconfirmar."""
    z = _norm(prop.get('zona'))
    return f"{z} [z{cita['zona_id']}]" if cita.get('zona_id') else z


def zona_publica(db, cita, texto):
    """Zona general que ven profesional y cliente: la validada en la cita si existe; si no, la de la propuesta."""
    if cita.get('zona_id') and dbmod.tiene_tabla(db, 'zonas'):
        f = db.execute('SELECT nombre FROM zonas WHERE id=?', (cita['zona_id'],)).fetchone()
        if f:
            return f[0]
    return texto


def condiciones(cita, prop):
    """Condiciones relevantes que vio el profesional al responder; si cambian, debe confirmar de nuevo.
    Duración: la ACORDADA en la cita (60 solo si falta en un registro histórico)."""
    servicio = servicio_efectivo(cita, prop.get('revision_servicio') or '') or ''
    return f"{reservas.normalizar_fecha(cita.get('fecha')) or cita.get('fecha')}|{cita.get('hora')}|{servicio}|" \
           f"{_zona_cond(cita, prop)}|{duracion_cita(cita)}"


CAMPOS_PROFESIONAL = ('fecha', 'hora', 'servicio', 'zona', 'duracion')
CAMPOS_CLIENTE = CAMPOS_PROFESIONAL + ('precio',)
ETIQUETA_CAMPO = {'fecha': 'fecha', 'hora': 'hora', 'servicio': 'servicio', 'zona': 'zona', 'duracion': 'duración',
                  'precio': 'precio', 'remuneracion': 'tu remuneración'}


def precio_centavos(cita):
    """Precio acordado de la cita en centavos (solo para el panel y el cliente; nunca llega al portal)."""
    try:
        return max(0, int((Decimal(str(cita.get('precio') or 0)) * 100).quantize(Decimal('1'), ROUND_HALF_UP)))
    except Exception:
        return 0


def condiciones_cliente(cita, prop):
    """Condiciones a las que da conformidad el cliente: las del profesional + el precio acordado (centavos)."""
    return f'{condiciones(cita, prop)}|{precio_centavos(cita)}'


def etiquetas(campos):
    return ', '.join(ETIQUETA_CAMPO.get(c, c) for c in campos)


def cambios(antes, ahora, campos=CAMPOS_CLIENTE):
    """Campos que difieren entre dos huellas de condiciones (lista vacía = mismas condiciones)."""
    a, b = (antes or '').split('|'), (ahora or '').split('|')
    return [campos[i] for i in range(len(campos))
            if (a[i] if i < len(a) else None) != (b[i] if i < len(b) else None)]


# ── Integral · O1: revisiones de condiciones ─────────────────────────────────────────────────────────────────
CAMPOS_CITA = ('fecha', 'hora', 'servicio', 'duracion', 'precio', 'zona')
CAMPOS_PROF_CITA = ('fecha', 'hora', 'servicio', 'duracion', 'zona')


def duracion_cita(cita):
    """Duración acordada copiada en la cita (O3); sin dato, el valor heredado de 60 minutos."""
    try:
        d = int(cita.get('duracion_min') or 0)
    except (TypeError, ValueError):
        d = 0
    return d if d > 0 else reservas.DURACION_MIN


def condiciones_cita(cita):
    """Condiciones de la cita que versiona `cita_revisiones` (la zona pertenece a la propuesta/asignación)."""
    base = f"{reservas.normalizar_fecha(cita.get('fecha')) or cita.get('fecha')}|{cita.get('hora')}|" \
           f"{_norm(cita.get('servicio'))}|{duracion_cita(cita)}|{precio_centavos(cita)}"
    return f"{base}|z{cita['zona_id']}" if cita.get('zona_id') else base     # H4: la zona validada también versiona


def _ultima_revision(db, cita_id):
    if not con_confirmaciones(db):
        return None
    f = db.execute('SELECT revision, condiciones FROM cita_revisiones WHERE cita_id=? ORDER BY revision DESC LIMIT 1',
                   (cita_id,)).fetchone()
    return dict(f) if f else None


def revision_vigente(db, cita):
    """Revisión de las condiciones ACTUALES (lectura, sin escribir). Sin historial → 0. Si la cita cambió desde la
    última revisión registrada, la vigente es la siguiente (todavía sin fila): ninguna evidencia anterior vale."""
    u = _ultima_revision(db, cita['id'])
    if u is None:
        return 0
    return u['revision'] if u['condiciones'] == condiciones_cita(cita) else u['revision'] + 1


def asegurar_revision(db, cita, usuario, ahora, motivo=''):
    """Dentro de una transacción de escritura: registra la revisión vigente si aún no tiene fila y la devuelve.
    Un cambio efectivo crea la revisión siguiente; las mismas condiciones devuelven la misma (reintento seguro)."""
    if not con_confirmaciones(db):
        return 0
    u = _ultima_revision(db, cita['id'])
    actual = condiciones_cita(cita)
    if u is not None and u['condiciones'] == actual:
        return u['revision']
    n = 0 if u is None else u['revision'] + 1
    db.execute('INSERT INTO cita_revisiones (cita_id, revision, condiciones, motivo, registrada_por, registrada_en) '
               'VALUES (?, ?, ?, ?, ?, ?)', (cita['id'], n, actual, _norm(motivo)[:200], usuario, _txt(ahora)))
    return n


def campos_desde(db, cita, revision):
    """Campos de la cita que cambiaron en algún momento desde `revision` (aunque hayan vuelto al valor inicial:
    30 → 45 → 30 devuelve ['precio'])."""
    if not con_confirmaciones(db):
        return []
    filas = [f[0] for f in db.execute('SELECT condiciones FROM cita_revisiones WHERE cita_id=? AND revision>=? '
                                      'ORDER BY revision', (cita['id'], revision or 0)).fetchall()]
    actual = condiciones_cita(cita)
    if not filas or filas[-1] != actual:
        filas.append(actual)
    vistos = set()
    for a, b in zip(filas, filas[1:]):
        vistos.update(cambios(a, b, CAMPOS_CITA))
    return [c for c in CAMPOS_CITA if c in vistos]


def _unir(*listas, orden=CAMPOS_CLIENTE):
    v = set().union(*listas)
    return [c for c in orden if c in v]


def respuesta(db, prop_id):
    if not dbmod.tiene_tabla(db, 'propuesta_respuestas'):
        return None
    f = db.execute('SELECT * FROM propuesta_respuestas WHERE propuesta_id=?', (prop_id,)).fetchone()
    return dict(f) if f else None


def estado_respuesta(db, prop, cita):
    """'sin_respuesta' · 'por_confirmar' (respondió que puede, condiciones vigentes) · 'condiciones_cambiaron'.
    Integral · un cambio de fecha, hora, servicio o duración posterior a la respuesta la invalida aunque luego se
    vuelva al valor inicial; el precio no le afecta."""
    r = respuesta(db, prop['id'])
    if r is None or r['profesional_id'] != prop['profesional_id']:
        return 'sin_respuesta'
    if cambios_respuesta(db, prop, cita):
        return 'condiciones_cambiaron'
    import acuerdos                                     # revisión 0018 · D: su remuneración cambió desde que respondió
    return 'condiciones_cambiaron' if acuerdos.remuneracion_cambiada(db, cita, prop['profesional_id']) else 'por_confirmar'


ESTADO_RESPUESTA = {'sin_respuesta': 'Sin respuesta', 'por_confirmar': 'Por confirmar',
                    'condiciones_cambiaron': 'Debe confirmar de nuevo (cambiaron las condiciones)'}


def cambios_respuesta(db, prop, cita):
    r = respuesta(db, prop['id'])
    if not r:
        return []
    desde = [c for c in campos_desde(db, cita, r.get('revision') or 0) if c in CAMPOS_PROF_CITA]
    return _unir(cambios(r['condiciones'], condiciones(cita, prop), CAMPOS_PROFESIONAL), desde, orden=CAMPOS_PROFESIONAL)


def conformidad_propuesta(db, prop, cita):
    """02B.1 · conformidad del cliente con ESTA propuesta y SUS condiciones vigentes (incluido el precio).
    'falta' (no hay) · 'reconsultar' (la hay, pero para otras condiciones) · 'vigente'. Otra propuesta, aunque
    vuelva la misma persona, no hereda la evidencia. Sin 0008 → None (flujo anterior)."""
    if prop is None or not con_confirmaciones(db):
        return None
    actual = condiciones_cliente(cita, prop)
    rev = revision_vigente(db, cita)
    filas = [dict(f) for f in db.execute('SELECT * FROM propuesta_conformidades WHERE propuesta_id=? ORDER BY id DESC',
                                         (prop['id'],)).fetchall()]
    vigente = next((f for f in filas if f['condiciones'] == actual and f['revision'] == rev), None)
    if vigente:
        return {'estado': 'vigente', 'fila': vigente, 'cambios': [], 'n': len(filas)}
    if filas:
        return {'estado': 'reconsultar', 'fila': filas[0], 'n': len(filas),
                'cambios': _unir(cambios(filas[0]['condiciones'], actual), campos_desde(db, cita, filas[0]['revision']))}
    return {'estado': 'falta', 'fila': None, 'cambios': [], 'n': 0}


ESTADO_CONFORMIDAD = {'falta': 'Falta conformidad', 'reconsultar': 'Hay que volver a consultar al cliente',
                      'vigente': 'Conformidad vigente'}


def huella(db, prop, cita):
    """Versión VISTA de una propuesta en la ficha: cambia si cambian su estado, el responsable (versión), el
    interruptor del portal, la respuesta del profesional, la conformidad o las condiciones (precio incluido).
    Un formulario con otra huella es de una pestaña anterior."""
    r = respuesta(db, prop['id'])
    conf = conformidad_propuesta(db, prop, cita)
    partes = (prop['id'], prop['estado'], _version(db, prop['cita_id']), int(portal_en_uso(db)),
              r['condiciones'] if r else '', r['veces'] if r else 0,
              conf['fila']['id'] if conf and conf['fila'] else '', condiciones_cliente(cita, prop),
              revision_vigente(db, cita), cita.get('estado'))
    return hashlib.sha256('|'.join(map(str, partes)).encode()).hexdigest()[:16]


def comprobar_vista(db, prop, cita, vista):
    if vista is not None and vista != huella(db, prop, cita):
        raise AsignacionInvalida('formulario_obsoleto')


def huella_cita(db, cita):
    """Integral · O1 · versión VISTA de la ficha completa (asumir, reasignar, proponer, cambiar el precio,
    reprogramar): responsable y su versión, propuesta pendiente con su respuesta y conformidad, estado de la cita,
    revisión de condiciones, interruptor del portal y relevo abierto. Si la ficha cambió, el formulario es de una
    pestaña anterior y no se aplica nada."""
    if not activo(db):
        return hashlib.sha256(f"{cita['id']}|{cita.get('estado')}|{condiciones_cita(cita)}".encode()).hexdigest()[:16]
    pend = pendiente(db, cita['id'])
    resp = responsable(db, cita['id'])
    relevo = relevo_abierto(db, cita['id']) if dbmod.tiene_tabla(db, 'relevo_solicitudes') else None
    partes = (cita['id'], cita.get('estado'), _version(db, cita['id']), resp['profesional_id'] if resp else '',
              pend['id'] if pend else '', huella(db, pend, cita) if pend else '', revision_vigente(db, cita),
              condiciones_cita(cita), int(portal_en_uso(db)), relevo['id'] if relevo else '')
    return hashlib.sha256('|'.join(map(str, partes)).encode()).hexdigest()[:16]


def comprobar_ficha(db, cita, vista):
    if vista is not None and vista != huella_cita(db, cita):
        raise AsignacionInvalida('formulario_obsoleto')


def condiciones_asignacion(db, cita_id, version=None):
    """Condiciones registradas de la asignación firme VIGENTE (última fila de su versión), o None."""
    if not con_confirmaciones(db):
        return None
    v = version or _version(db, cita_id)
    f = db.execute('SELECT * FROM asignacion_condiciones WHERE cita_id=? AND version=? ORDER BY id DESC LIMIT 1',
                   (cita_id, v)).fetchone()
    return dict(f) if f else None


def _guardar_condiciones(db, cita, pid, usuario, ahora, *, propuesta=None, equivalencia='', origen='asignacion'):
    """Dentro de la transacción que fija al responsable: zona aproximada VERIFICADA de esta asignación (la de su
    propuesta de origen si es compartible; una asignación directa no tiene → «zona por confirmar»)."""
    if not con_confirmaciones(db):
        return
    zona = propuesta['zona'] if propuesta and zona_compartible(propuesta['zona'], cita) else None
    base = {'zona': zona or '', 'revision_servicio': equivalencia}
    rev = asegurar_revision(db, cita, usuario, ahora, 'Asignación firme')
    db.execute('INSERT INTO asignacion_condiciones (cita_id, version, profesional_id, propuesta_id, zona, condiciones, '
               'condiciones_cliente, origen, registrada_por, registrada_en, revision) '
               'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
               (cita['id'], _version(db, cita['id']), pid, propuesta['id'] if propuesta else None, zona,
                condiciones(cita, base), condiciones_cliente(cita, base), origen, usuario, _txt(ahora), rev))


def reconfirmada(db, cita_id, version, cond, revision=0):
    return db.execute('SELECT 1 FROM asignacion_reconfirmaciones WHERE cita_id=? AND version=? AND revision=? '
                      'AND condiciones=?', (cita_id, version, revision, cond)).fetchone() is not None


def clave_reconfirmacion(cond_prof, revision):
    """Lo que el profesional confirma en el portal: condiciones visibles + revisión (un formulario de una revisión
    anterior no vale aunque las condiciones vuelvan a coincidir)."""
    return hashlib.sha256(f'{cond_prof}|{revision}'.encode()).hexdigest()[:16]


def situacion_asignacion(db, cita, resp, profs=None, eq=None):
    """02B.1 · REGLA ÚNICA de la asignación vigente para tablero, ficha, agenda y detalle del portal.
    cubierta = apto (habilitado, revisión vigente, servicio) y sin cambios pendientes de regularizar.
    Con el portal en uso, compara las condiciones registradas al asignar con las actuales. El responsable y el
    pago no cambian nunca por esto."""
    if resp is None:
        return None
    profs = profs if profs is not None else _perfiles(db)
    if eq is None:
        eq = equivalencia_vigente(db, cita['id'], resp['profesional_id'])
    motivo = _apto_resp(profs, resp['profesional_id'], cita, eq)
    s = condiciones_asignacion(db, cita['id'])
    camb, camb_prof, cond_prof = [], [], ''
    rev = revision_vigente(db, cita)
    if s and portal_en_uso(db):
        base = {'zona': s['zona'] or '', 'revision_servicio': eq}
        cond_prof = condiciones(cita, base)
        desde = campos_desde(db, cita, s.get('revision') or 0)
        camb = _unir(cambios(s['condiciones_cliente'], condiciones_cliente(cita, base)), desde)
        camb_prof = _unir(cambios(s['condiciones'], cond_prof, CAMPOS_PROFESIONAL),
                          [c for c in desde if c in CAMPOS_PROF_CITA], orden=CAMPOS_PROFESIONAL)
        import acuerdos                                 # revisión 0018 · D: su neto cambió (precio o servicio)
        if acuerdos.remuneracion_cambiada(db, cita, resp['profesional_id']):
            camb_prof = camb_prof + ['remuneracion']
    zona = s['zona'] if s and s['zona'] and zona_compartible(s['zona'], cita) else None
    return {'motivo': motivo, 'cambios': camb, 'cambios_prof': camb_prof, 'snapshot': s, 'zona': zona,
            'condiciones_prof': cond_prof, 'en_revision': bool(motivo or camb), 'revision': rev,
            'clave_prof': clave_reconfirmacion(cond_prof, rev) if camb_prof else '',
            'cubierta': motivo is None and not camb,
            'reconfirmada': bool(camb_prof) and reconfirmada(db, cita['id'], s['version'], cond_prof, rev)}


def _ruta_portal(db, s):
    """La asignación nació de una propuesta respondida en el portal: la regularización exige la reconfirmación
    del profesional y una conformidad nueva del cliente para esa propuesta."""
    return bool(s and s['propuesta_id'] and respuesta(db, s['propuesta_id']) is not None)


def regularizacion(db, cita, resp, sit):
    """Qué falta para regularizar un cambio tras la asignación firme (lectura)."""
    if not sit or not sit['cambios']:
        return None
    s = sit['snapshot']
    prop = _propuesta(db, s['propuesta_id']) if s['propuesta_id'] else None
    ruta = _ruta_portal(db, s)
    conf = conformidad_propuesta(db, prop, cita) if prop else None
    falta = []
    if ruta:
        if sit['cambios_prof'] and not sit['reconfirmada']:
            falta.append('profesional')
        if not conf or conf['estado'] != 'vigente':
            falta.append('cliente')
    partes = (s['id'], s['version'], condiciones_cliente(cita, {'zona': s['zona'] or '',
                                                                'revision_servicio': equivalencia_vigente(db, cita['id'], resp['profesional_id'])}),
              int(sit['reconfirmada']), conf['fila']['id'] if conf and conf['fila'] else '', sit['revision'])
    return {'ruta_portal': ruta, 'falta': falta, 'propuesta': prop, 'conformidad': conf,
            'vista_propuesta': huella(db, prop, cita) if prop else '',
            'vista': hashlib.sha256('|'.join(map(str, partes)).encode()).hexdigest()[:16]}


def regularizar(db, cita_id, version, vista, usuario, ahora, *, atestado=False):
    """Da por regularizado un cambio tras la asignación firme registrando las condiciones actuales (nueva fila;
    la anterior queda en el historial). Ruta del portal: exige la reconfirmación del profesional (si cambió algo
    que le afecta) y una conformidad nueva del cliente. Asignación directa o aceptada por fuera: exige que el
    administrador declare haber confirmado con ambos (queda quién y cuándo). Responsable y pagos intactos."""
    exigir_piloto(db)

    def op():
        c = _cita_abierta(db, cita_id)
        resp = responsable(db, cita_id)
        if resp is None:
            raise AsignacionInvalida('sin_responsable')
        if int(version) != _version(db, cita_id):
            raise AsignacionInvalida('formulario_obsoleto')
        sit = situacion_asignacion(db, c, resp)
        reg = regularizacion(db, c, resp, sit)
        if reg is None:
            return False                                          # ya regularizado / reintento
        if vista != reg['vista']:
            raise AsignacionInvalida('formulario_obsoleto')
        if (reg['ruta_portal'] and reg['falta']) or (not reg['ruta_portal'] and not atestado):
            raise AsignacionInvalida('regularizacion_pendiente')
        s = sit['snapshot']
        eq = equivalencia_vigente(db, cita_id, resp['profesional_id'])
        base = {'zona': s['zona'] or '', 'revision_servicio': eq}
        rev = asegurar_revision(db, c, usuario, ahora, 'Regularización')
        db.execute('INSERT INTO asignacion_condiciones (cita_id, version, profesional_id, propuesta_id, zona, '
                   'condiciones, condiciones_cliente, origen, registrada_por, registrada_en, revision) '
                   "VALUES (?, ?, ?, ?, ?, ?, ?, 'regularizacion', ?, ?, ?)",
                   (cita_id, s['version'], resp['profesional_id'], s['propuesta_id'], s['zona'], condiciones(c, base),
                    condiciones_cliente(c, base), usuario, _txt(ahora), rev))
        _evento(db, ahora, usuario, 'revision', cita_id=cita_id, profesional_id=resp['profesional_id'],
                detalle='Condiciones actualizadas (' + ', '.join(ETIQUETA_CAMPO[x] for x in sit['cambios']) + ') · '
                        + ('reconfirmadas por el profesional en el portal y con conformidad del cliente'
                           if reg['ruta_portal'] else 'confirmadas por el administrador con el profesional y el cliente'))
        return True
    return _transaccion(db, op)


def relevo_abierto(db, cita_id):
    if not dbmod.tiene_tabla(db, 'relevo_solicitudes'):
        return None
    f = db.execute("SELECT r.*, p.nombre FROM relevo_solicitudes r JOIN profesionales p ON p.id = r.profesional_id "
                   "WHERE r.cita_id=? AND r.estado='abierta'", (cita_id,)).fetchone()
    return dict(f) if f else None


def _resolver_relevos(db, cita_id, resolucion, usuario, ahora):
    """Dentro de la transacción del cambio: una solicitud abierta queda resuelta al cambiar el responsable
    o al cerrar la cita (se conserva en el historial)."""
    if not dbmod.tiene_tabla(db, 'relevo_solicitudes'):
        return
    db.execute("UPDATE relevo_solicitudes SET estado='resuelta', resuelta_en=?, resuelta_por=?, resolucion=? "
               "WHERE cita_id=? AND estado='abierta'", (_txt(ahora), usuario, resolucion, cita_id))


def activo(db):
    return bool(getattr(config, 'PILOTO_PROFESIONALES', True)) and disponible(db)


def _txt(ahora):
    return ahora.astimezone(PANAMA).isoformat(timespec='seconds')


def _hoy(ahora):
    return ahora.astimezone(PANAMA).date()


def servicio_corto(nombre):
    return (nombre or '').split('—')[0].strip()


def servicio_heredado(cita):
    return servicio_corto(cita.get('servicio')) not in CATALOGO


def lista_servicios(prof):
    return [s for s in (prof.get('servicios') or '').split('|') if s]


def exigir_piloto(db):
    """Sin migración → SinMigracion; con el piloto apagado → piloto_inactivo (02A.1: también bloquea
    formularios abiertos en una pestaña anterior). Se comprueba ANTES de validar los datos."""
    if not disponible(db):
        raise SinMigracion()
    if not getattr(config, 'PILOTO_PROFESIONALES', True):
        raise AsignacionInvalida('piloto_inactivo')


def _transaccion(db, operacion):
    """Toda escritura del piloto pasa por aquí."""
    exigir_piloto(db)
    dbmod.iniciar_transaccion(db)                # SQLite: BEGIN IMMEDIATE (serializa escritores)
    try:
        if hasattr(db, '_conn'):                 # Postgres: un escritor de asignaciones a la vez
            db.execute("SELECT pg_advisory_xact_lock(hashtext('nomadcuts:asignaciones'))")
        r = operacion()
        db.commit()
        return r
    except Exception:
        db.rollback()
        raise


def _evento(db, ahora, usuario, accion, *, cita_id=None, profesional_id=None, propuesta_id=None,
            anterior_id=None, motivo='', detalle=''):
    db.execute('INSERT INTO asignacion_eventos (cita_id, profesional_id, propuesta_id, anterior_id, accion, motivo, '
               'detalle, usuario, creado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
               (cita_id, profesional_id, propuesta_id, anterior_id, accion, motivo, detalle, usuario, _txt(ahora)))


# ── Perfiles ──────────────────────────────────────────────────

def listar(db):
    if not disponible(db):
        return []
    filas = [dict(f) for f in db.execute('SELECT * FROM profesionales ORDER BY rol DESC, nombre, id').fetchall()]
    for p in filas:
        p['servicios_l'] = lista_servicios(p)
    return filas


def obtener(db, pid):
    f = db.execute('SELECT * FROM profesionales WHERE id=?', (pid,)).fetchone()
    if f is None:
        return None
    p = dict(f)
    p['servicios_l'] = lista_servicios(p)
    return p


def titular(db):
    f = db.execute("SELECT * FROM profesionales WHERE rol='titular'").fetchone()
    return dict(f) if f else None


def ultima_revision(db, pid):
    f = db.execute('SELECT * FROM profesional_revisiones WHERE profesional_id=? ORDER BY id DESC LIMIT 1',
                   (pid,)).fetchone()
    return dict(f) if f else None


def revision_completa(rev):
    return bool(rev) and rev['muestra'] == 1 and rev['higiene'] == 1 and rev['puntualidad'] == 1


def _limpiar(datos):
    nombre = ' '.join((datos.get('nombre') or '').split())
    if len(nombre) < 2 or len(nombre) > 80:
        raise AsignacionInvalida('nombre')
    servicios = [s for s in CATALOGO if s in set(datos.get('servicios') or [])]
    if not servicios:
        raise AsignacionInvalida('servicios')
    campos = {k: ' '.join((datos.get(k) or '').split()) for k in ('especialidad', 'zonas', 'contacto')}
    if len(campos['especialidad']) > 80 or len(campos['zonas']) > 200 or len(campos['contacto']) > 120:
        raise AsignacionInvalida('texto_largo')
    return dict(nombre=nombre, servicios='|'.join(servicios), **campos)


def crear(db, datos, usuario, ahora):
    """Titular → habilitado (es quien administra). Invitado → siempre empieza en evaluación."""
    exigir_piloto(db)
    rol = datos.get('rol')
    if rol not in ROLES:
        raise AsignacionInvalida('rol')
    _limpiar(datos)
    return _transaccion(db, lambda: insertar(db, datos, rol, usuario, ahora))


def insertar(db, datos, rol, usuario, ahora):
    """Alta dentro de una transacción ya abierta (la usan `crear` y la aprobación de solicitudes)."""
    d = _limpiar(datos)
    if rol == 'titular' and titular(db):
        raise AsignacionInvalida('titular_existe')
    estado = 'habilitado' if rol == 'titular' else 'evaluacion'
    pid = db.execute(
        'INSERT INTO profesionales (nombre, rol, estado, especialidad, servicios, zonas, contacto, version, '
        'creado_en, creado_por, actualizado_en, actualizado_por) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)',
        (d['nombre'], rol, estado, d['especialidad'], d['servicios'], d['zonas'], d['contacto'],
         _txt(ahora), usuario, _txt(ahora), usuario)).lastrowid
    _evento(db, ahora, usuario, 'alta', profesional_id=pid, detalle=f'{ROLES[rol]} · {ESTADOS[estado]}')
    return pid


def _actualizar_prof(db, pid, version, usuario, ahora, **cambios):
    sets = ', '.join(f'{k}=?' for k in cambios)
    cur = db.execute(f'UPDATE profesionales SET {sets}, version=version+1, actualizado_en=?, actualizado_por=? '
                     'WHERE id=? AND version=?', (*cambios.values(), _txt(ahora), usuario, pid, version))
    if cur.rowcount != 1:
        raise AsignacionInvalida('cambio_concurrente')


def editar(db, pid, datos, version, usuario, ahora):
    exigir_piloto(db)
    d = _limpiar(datos)

    def op():
        if obtener(db, pid) is None:
            raise AsignacionInvalida('no_encontrado')
        _actualizar_prof(db, pid, int(version), usuario, ahora, **d)
        _evento(db, ahora, usuario, 'edicion', profesional_id=pid)
    return _transaccion(db, op)


def registrar_revision(db, pid, muestra, higiene, puntualidad, notas, usuario, ahora):
    exigir_piloto(db)
    notas = ' '.join((notas or '').split())[:500]

    def op():
        if obtener(db, pid) is None:
            raise AsignacionInvalida('no_encontrado')
        cur = db.execute('INSERT INTO profesional_revisiones (profesional_id, muestra, higiene, puntualidad, notas, '
                         'revisado_por, revisado_en) VALUES (?, ?, ?, ?, ?, ?, ?)',
                         (pid, int(bool(muestra)), int(bool(higiene)), int(bool(puntualidad)), notas, usuario,
                          _txt(ahora)))
        marcas = [n for n, v in (('muestra', muestra), ('herramientas e higiene', higiene),
                                 ('puntualidad', puntualidad)) if v]
        _evento(db, ahora, usuario, 'revision', profesional_id=pid, detalle=', '.join(marcas) or 'sin marcas')
        return cur.lastrowid
    return _transaccion(db, op)


def cambiar_estado_prof(db, pid, nuevo, version, usuario, ahora, motivo=''):
    """habilitar (desde evaluación o pausado; invitado: revisión completa) o pausar (conserva historial;
    no cancela citas ni cambia responsables: las afectadas se señalan para revisión)."""
    exigir_piloto(db)
    if nuevo not in ('habilitado', 'pausado'):
        raise AsignacionInvalida('no_encontrado')
    motivo = ' '.join((motivo or '').split())
    if nuevo == 'pausado' and not motivo:
        raise AsignacionInvalida('motivo')

    def op():
        p = obtener(db, pid)
        if p is None:
            raise AsignacionInvalida('no_encontrado')
        if p['estado'] == nuevo:
            raise AsignacionInvalida('ya_en_ese_estado')
        if nuevo == 'habilitado' and p['rol'] == 'invitado' and not revision_completa(ultima_revision(db, pid)):
            raise AsignacionInvalida('revision_incompleta')
        _actualizar_prof(db, pid, int(version), usuario, ahora, estado=nuevo)
        _evento(db, ahora, usuario, 'habilitar' if nuevo == 'habilitado' else 'pausar', profesional_id=pid,
                motivo=motivo)
    return _transaccion(db, op)


# ── Asignación de citas ───────────────────────────────────────

def _cita(db, cita_id, bloquear=False):
    # Postgres: FOR UPDATE serializa con reservas.cambiar_estado (su UPDATE espera a esta transacción o
    # esta lee el estado ya cerrado). SQLite: BEGIN IMMEDIATE ya serializa a todos los escritores.
    sql = 'SELECT * FROM citas WHERE id=?' + (' FOR UPDATE' if bloquear and hasattr(db, '_conn') else '')
    f = db.execute(sql, (cita_id,)).fetchone()
    if f is None:
        raise AsignacionInvalida('no_encontrado')
    return dict(f)


def es_cerrada(cita):
    return reservas.normalizar(cita.get('estado') or '') in reservas.FINALES


def es_futura(cita, ahora):
    try:
        return reservas.es_servicio_futuro(cita['fecha'], cita['hora'], ahora)
    except Exception:
        return False


def _cita_abierta(db, cita_id, ahora=None):
    c = _cita(db, cita_id, bloquear=True)
    if es_cerrada(c):
        raise AsignacionInvalida('cita_cerrada')
    if ahora is not None and not es_futura(c, ahora):
        raise AsignacionInvalida('cita_pasada')
    return c


def servicio_efectivo(cita, equivalencia=''):
    """Denominación VALIDADA del servicio: el del catálogo, o para un servicio heredado la equivalencia
    elegida por una persona entre los nombres del catálogo. Nunca texto libre heredado."""
    corto = servicio_corto(cita.get('servicio'))
    if corto in CATALOGO:
        return corto
    eq = ' '.join((equivalencia or '').split())
    return eq if eq in CATALOGO else None


def motivo_no_apto(prof, cita, rev_completa, equivalencia='', comprobar_servicio=True):
    """Regla única de aptitud (02A.1): habilitado; invitado con su ÚLTIMA revisión completa (el titular
    no la necesita); servicio validado y habilitado en su perfil. None = apto."""
    if prof is None:
        return 'no_encontrado'
    if prof['estado'] != 'habilitado':
        return 'profesional_no_habilitado'
    if prof['rol'] == 'invitado' and not rev_completa:
        return 'revision_incompleta_vigente'
    if comprobar_servicio:
        servicio = servicio_efectivo(cita, equivalencia)
        if servicio is None:
            return 'servicio_heredado'
        if servicio not in lista_servicios(prof):
            return 'servicio_incompatible'
    if prof['rol'] == 'invitado' and '_evaluacion' in prof:   # revisión 0018 · E: calidad en la fecha de la cita
        return _motivo_evaluacion(prof['_evaluacion'], cita, equivalencia if comprobar_servicio else None,
                                  comprobar_servicio)
    return None


def _motivo_evaluacion(ev, cita, equivalencia, comprobar_servicio):
    """Evaluación de calidad (0018) aplicada al asignar: vigente EN LA FECHA DE LA CITA, sin pausa y con el servicio
    efectivo evaluado. Sin evaluación: con EXIGIR_EVALUACION queda pendiente de revisión (nunca se inventa una)."""
    import config
    if ev is None:
        return 'evaluacion_pendiente' if getattr(config, 'EXIGIR_EVALUACION', False) else None
    fecha = reservas.normalizar_fecha(cita.get('fecha')) or cita.get('fecha') or ''
    if ev['resultado'] == 'pausa' or ev['vigente_hasta'] < fecha:
        return 'evaluacion_vencida'
    if comprobar_servicio:
        servicio = servicio_efectivo(cita, equivalencia or '')
        if servicio not in [x for x in (ev['servicios'] or '').split(', ') if x]:
            return 'evaluacion_servicio'
    return None


def evaluacion_de(db, pid):
    """Última evaluación de calidad (dict) o None; sin la migración 0018 → la clave no se carga (regla anterior)."""
    if not dbmod.tiene_tabla(db, 'profesional_evaluaciones'):
        return _SIN_EVALUACIONES
    f = db.execute('SELECT resultado, vigente_hasta, servicios FROM profesional_evaluaciones WHERE profesional_id=? '
                   'ORDER BY id DESC LIMIT 1', (pid,)).fetchone()
    return dict(f) if f else None


_SIN_EVALUACIONES = object()


def con_evaluacion(db, prof):
    """Copia del perfil con su evaluación cargada (si existe la tabla) para la regla única de aptitud."""
    if prof is None:
        return None
    ev = evaluacion_de(db, prof['id'])
    return prof if ev is _SIN_EVALUACIONES else dict(prof, _evaluacion=ev)


def _validar_prof(db, prof, cita, equivalencia):
    rev = revision_completa(ultima_revision(db, prof['id'])) if prof else False
    prof = con_evaluacion(db, prof)
    m = motivo_no_apto(prof, cita, rev, equivalencia)
    if m:
        raise AsignacionInvalida(m)
    import saldos
    m = saldos.motivo_no_nueva(db, cita, prof)              # UX-03: pausa por saldo y canje sin financiador
    if m:
        raise AsignacionInvalida(m)
    _validar_agenda(db, prof, cita)


# Integral · O3/O4 · disponibilidad, traslados y solapes (solo con la migración 0011 y horario cargado)
MOTIVO_AGENDA = {'sin_horario': 'fuera_de_disponibilidad', 'ausencia': 'fuera_de_disponibilidad',
                 'fuera_de_disponibilidad': 'fuera_de_disponibilidad', 'ocupado': 'agenda_ocupada',
                 'retenida': 'agenda_ocupada', 'sin_asignar': 'agenda_ocupada', 'traslado_antes': 'traslado_insuficiente',
                 'traslado_despues': 'traslado_insuficiente', 'zona_no_cubierta': 'zona_no_cubierta'}


def _validar_agenda(db, prof, cita):
    """La misma regla que ve el administrador en los candidatos, revalidada dentro de la escritura. Un dato que falta
    (zona o traslado) no bloquea a una persona que revisa a mano, pero queda visible como «Revisión manual»."""
    import agenda
    if prof is None or not agenda.logistica(db):
        return
    pid = prof['id']
    if agenda.multiple(db):
        agenda.bloquear_personas(db, [pid])               # orden: asignaciones → persona
    cobertura = agenda.zonas_de(db, pid)
    if cita.get('zona_id') and cobertura and cita['zona_id'] not in cobertura:
        raise AsignacionInvalida('zona_no_cubierta')
    r = responsable(db, cita['id'])
    motivo = agenda.fuera_de_disponibilidad(db, cita, pid, nueva=not r or r['profesional_id'] != pid)
    if motivo:
        raise AsignacionInvalida(MOTIVO_AGENDA[motivo])


def responsable(db, cita_id):
    f = db.execute('SELECT r.*, p.nombre, p.rol, p.estado AS prof_estado FROM cita_responsables r '
                   'JOIN profesionales p ON p.id = r.profesional_id WHERE r.cita_id=?', (cita_id,)).fetchone()
    return dict(f) if f else None


def pendiente(db, cita_id):
    """Propuesta pendiente ACCIONABLE. Una pendiente de una cita cerrada (p. ej. cerrada con el piloto
    apagado) se interpreta como sin efecto en lectura: la fila original no se modifica."""
    f = db.execute("SELECT pr.*, p.nombre, p.estado AS prof_estado, c.estado AS cita_estado FROM propuestas pr "
                   "JOIN profesionales p ON p.id = pr.profesional_id JOIN citas c ON c.id = pr.cita_id "
                   "WHERE pr.cita_id=? AND pr.estado='pendiente'", (cita_id,)).fetchone()
    if f is None or es_cerrada({'estado': f['cita_estado']}):
        return None
    return dict(f)


def _version(db, cita_id):
    r = db.execute('SELECT version FROM cita_responsables WHERE cita_id=?', (cita_id,)).fetchone()
    return r[0] if r else 0


def _fijar_responsable(db, cita_id, pid, version, usuario, ahora):
    """Actualización condicional por versión (0 = sin responsable todavía)."""
    import acuerdos
    import agenda
    anterior = db.execute('SELECT profesional_id FROM cita_responsables WHERE cita_id=?', (cita_id,)).fetchone()
    acuerdos.al_cambiar_responsable(db, cita_id, anterior[0] if anterior else None, pid, usuario, ahora)
    _fijar_responsable_base(db, cita_id, pid, version, usuario, ahora)
    acuerdos.fijar(db, cita_id, pid, usuario, ahora)
    try:
        agenda.al_asignar(db, cita_id, pid, ahora)              # O4: retención → convertida; carril del responsable
    except Exception as exc:
        import reservas
        if reservas.es_conflicto_de_franja(exc) or 'carril' in str(exc):
            raise AsignacionInvalida('agenda_ocupada') from exc
        raise


def _fijar_responsable_base(db, cita_id, pid, version, usuario, ahora):
    if version == 0:
        if db.execute('SELECT 1 FROM cita_responsables WHERE cita_id=?', (cita_id,)).fetchone():
            raise AsignacionInvalida('cambio_concurrente')
        db.execute('INSERT INTO cita_responsables (cita_id, profesional_id, version, desde, por) VALUES (?, ?, 1, ?, ?)',
                   (cita_id, pid, _txt(ahora), usuario))
        return
    cur = db.execute('UPDATE cita_responsables SET profesional_id=?, version=version+1, desde=?, por=? '
                     'WHERE cita_id=? AND version=?', (pid, _txt(ahora), usuario, cita_id, version))
    if cur.rowcount != 1:
        raise AsignacionInvalida('cambio_concurrente')
    _resolver_relevos(db, cita_id, 'Cambio de responsable', usuario, ahora)


def _dejar_sin_efecto(db, cita_id, motivo, usuario, ahora):
    for p in db.execute("SELECT id, profesional_id FROM propuestas WHERE cita_id=? AND estado='pendiente'",
                        (cita_id,)).fetchall():
        db.execute("UPDATE propuestas SET estado='sin_efecto', motivo=?, respondida_en=?, respondida_por=? "
                   "WHERE id=? AND estado='pendiente'", (motivo, _txt(ahora), usuario, p[0]))
        _evento(db, ahora, usuario, 'sin_efecto', cita_id=cita_id, profesional_id=p[1], propuesta_id=p[0],
                motivo=motivo)
        import agenda
        agenda.liberar_candidato(db, cita_id, ahora, p[1])


def _norm(t):
    return ' '.join((t or '').split())


def _equivalencia_para(cita, equivalencia):
    """Una equivalencia solo procede para un servicio heredado (02B): en una cita del catálogo se rechaza
    desde el primer intento, así nunca se compara un dato que luego se descartaría."""
    if equivalencia and not servicio_heredado(cita):
        raise AsignacionInvalida('equivalencia_improcedente')
    return equivalencia


def asignar(db, cita_id, pid, version, usuario, ahora, *, motivo='', zona_validada=False, revision_servicio='',
            vista=None):
    """Asumir (pid = titular) o reasignar directamente a un profesional apto que ya aceptó.
    Conserva responsable anterior, nuevo y motivo.
    Integral · O1: `vista` (huella de la ficha) se revalida dentro de la escritura. Con el portal en uso no se
    asigna sobre una propuesta pendiente: para sustituirla, el administrador debe verla actualizada y retirarla
    expresamente con motivo (antes una ficha con versión 0 podía descartar una propuesta ya respondida y aceptada
    por el cliente). Con el portal apagado se conserva el flujo manual de 02A (la pendiente queda sin efecto)."""
    exigir_piloto(db)
    motivo, equivalencia = _norm(motivo), _norm(revision_servicio)

    def op():
        c = _cita_abierta(db, cita_id)
        prof = obtener(db, pid)
        tit = titular(db)
        es_titular = prof is not None and tit is not None and prof['id'] == tit['id']
        if not es_titular and not zona_validada:
            raise AsignacionInvalida('zona_sin_validar')
        _equivalencia_para(c, equivalencia)
        _validar_prof(db, prof, c, equivalencia)
        actual = responsable(db, cita_id)
        if actual and actual['profesional_id'] == pid:
            return False                                          # reintento / doble clic
        comprobar_ficha(db, c, vista)
        if pendiente(db, cita_id) and portal_en_uso(db):
            raise AsignacionInvalida('propuesta_pendiente')       # retirarla antes, con motivo y la ficha al día
        if actual and not motivo:
            raise AsignacionInvalida('motivo')                    # un relevo siempre lleva motivo
        if int(version) != _version(db, cita_id):
            raise AsignacionInvalida('cambio_concurrente')
        _dejar_sin_efecto(db, cita_id, 'Se asignó otro responsable', usuario, ahora)   # flujo manual (portal apagado)
        _fijar_responsable(db, cita_id, pid, int(version), usuario, ahora)
        _guardar_equivalencia(db, c, pid, equivalencia, 'asignacion', usuario, ahora)
        _guardar_condiciones(db, c, pid, usuario, ahora, equivalencia=equivalencia)
        _evento(db, ahora, usuario, 'asumir' if es_titular else 'reasignar', cita_id=cita_id, profesional_id=pid,
                anterior_id=actual['profesional_id'] if actual else None, motivo=motivo,
                detalle=('Equivalencia validada: ' + equivalencia) if servicio_heredado(c) else '')
        return True
    return _transaccion(db, op)


def validar_equivalencia(db, cita_id, servicio, version, usuario, ahora):
    """02B · acredita, por decisión explícita de una persona, la equivalencia del servicio heredado de la
    asignación vigente (p. ej. una asignación anterior a 0006 sin evidencia). No inventa datos: el
    administrador elige el nombre del catálogo y queda registrado quién y cuándo."""
    exigir_piloto(db)
    servicio = _norm(servicio)
    if not con_equivalencias(db):
        raise AsignacionInvalida('sin_migracion_equivalencias')
    if servicio not in CATALOGO:
        raise AsignacionInvalida('servicio_heredado')

    def op():
        c = _cita_abierta(db, cita_id)
        if not servicio_heredado(c):
            raise AsignacionInvalida('equivalencia_improcedente')
        actual = responsable(db, cita_id)
        if actual is None:
            raise AsignacionInvalida('sin_responsable')
        if int(version) != _version(db, cita_id):
            raise AsignacionInvalida('cambio_concurrente')
        if equivalencia_vigente(db, cita_id, actual['profesional_id']) == servicio:
            return False
        _guardar_equivalencia(db, c, actual['profesional_id'], servicio, 'validacion', usuario, ahora)
        _evento(db, ahora, usuario, 'revision', cita_id=cita_id, profesional_id=actual['profesional_id'],
                detalle=f'Equivalencia validada: {servicio}')
        return True
    return _transaccion(db, op)


def asumir(db, cita_id, version, usuario, ahora, motivo='', revision_servicio='', vista=None):
    """El titular asume la cita. Para un servicio heredado exige la equivalencia elegida por una
    persona (02A.1: ya no se genera automáticamente)."""
    exigir_piloto(db)
    tit = titular(db)
    if tit is None:
        raise AsignacionInvalida('sin_titular')
    return asignar(db, cita_id, tit['id'], version, usuario, ahora, motivo=motivo, revision_servicio=revision_servicio,
                   vista=vista)


def _misma_propuesta(fila, cita_id, pid, zona, equivalencia):
    return (fila['cita_id'], fila['profesional_id'], _norm(fila['zona']), _norm(fila['revision_servicio'])) == \
        (cita_id, pid, zona, equivalencia)


def _por_clave(db, clave, cita_id, pid, zona, equivalencia):
    """Misma clave + mismos datos normalizados = reintento. Misma clave con otros datos = conflicto."""
    f = db.execute('SELECT * FROM propuestas WHERE clave_idempotencia=?', (clave,)).fetchone()
    if f is None:
        return None
    if not _misma_propuesta(dict(f), cita_id, pid, zona, equivalencia):
        raise AsignacionInvalida('clave_conflicto')
    return f['id'], False


def proponer(db, cita_id, pid, zona, clave, usuario, ahora, revision_servicio='', vista=None):
    """Devuelve (propuesta_id, creada). Idempotente por clave Y datos. Una sola pendiente por cita."""
    exigir_piloto(db)
    zona, equivalencia = _norm(zona), _norm(revision_servicio)
    if not zona or len(zona) > 80:
        raise AsignacionInvalida('zona')
    if not clave:
        raise AsignacionInvalida('no_encontrado')
    cita_id, pid = int(cita_id), int(pid)
    try:
        return _transaccion(db, lambda: proponer_dentro(db, cita_id, pid, zona, clave, usuario, ahora, equivalencia, vista))
    except Exception as e:
        if _es_unico(e):                                          # carrera: otra pendiente o misma clave
            previa = _por_clave(db, clave, cita_id, pid, zona, equivalencia)
            db.rollback()
            if previa:
                return previa
            raise AsignacionInvalida('propuesta_pendiente')
        raise


def proponer_dentro(db, cita_id, pid, zona, clave, usuario, ahora, equivalencia='', vista=None, origen='admin'):
    """La propuesta DENTRO de una transacción ya abierta (panel, reserva web o elección del cliente · UX-03)."""
    previa = _por_clave(db, clave, cita_id, pid, zona, equivalencia)
    if previa:
        return previa
    c = _cita_abierta(db, cita_id, ahora)
    comprobar_ficha(db, c, vista)
    _equivalencia_para(c, equivalencia)
    if portal_en_uso(db) and not zona_compartible(zona, c):
        raise AsignacionInvalida('zona_no_aproximada')
    _validar_prof(db, obtener(db, pid), c, equivalencia)
    actual = responsable(db, cita_id)
    if actual and actual['profesional_id'] == pid:
        raise AsignacionInvalida('ya_responsable')
    if pendiente(db, cita_id):
        raise AsignacionInvalida('propuesta_pendiente')
    cur = db.execute('INSERT INTO propuestas (cita_id, profesional_id, estado, zona, revision_servicio, '
                     'clave_idempotencia, creada_en, creada_por) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                     (cita_id, pid, 'pendiente', zona, equivalencia, clave,
                      _txt(ahora), usuario))
    _evento(db, ahora, usuario, 'proponer', cita_id=cita_id, profesional_id=pid, propuesta_id=cur.lastrowid,
            detalle=f'Zona aproximada: {zona}' + (f' · Equivalencia validada: {equivalencia}'
                                                  if servicio_heredado(c) else ''))
    import sugerencias
    if sugerencias.activo(db) and portal_en_uso(db):
        sugerencias.abrir_ventana(db, cur.lastrowid, c, _propuesta(db, cur.lastrowid), ahora, origen)
    return cur.lastrowid, True


def _es_unico(e):
    t = f'{type(e).__name__} {e}'.lower()
    return 'unique' in t or 'uniqueviolation' in t


def _propuesta(db, prop_id):
    f = db.execute('SELECT * FROM propuestas WHERE id=?', (prop_id,)).fetchone()
    if f is None:
        raise AsignacionInvalida('no_encontrado')
    return dict(f)


def aceptar(db, prop_id, zona_validada, usuario, ahora, motivo='', origen='externo', vista=None):
    """ACEPTACIÓN DEFINITIVA (decisión del administrador). Revalida cita (abierta y futura), profesional
    (apto) y propuesta (pendiente). El elegido pasa a ser el único responsable. Si sustituye a otro
    responsable, exige motivo (02A.1); sin él no cambia nada. True si se aplicó; False si ya estaba aceptada.
    02B · origen='portal': exige una respuesta vigente del profesional en el portal (mismas condiciones) y la
    conformidad del cliente con esa persona. origen='externo': respuesta recibida por fuera, identificada así.
    02B.1 · `vista` (huella de la ficha) detecta pestañas anteriores; la conformidad debe ser de ESTA propuesta y
    de sus condiciones actuales (precio incluido); con una respuesta del portal no cabe el origen externo; un
    formulario del portal con el portal apagado se rechaza. Todo dentro de la misma transacción."""
    exigir_piloto(db)
    if not zona_validada:
        raise AsignacionInvalida('zona_sin_validar')
    motivo = _norm(motivo)[:200]

    def op():
        p = _propuesta(db, prop_id)
        if p['estado'] == 'aceptada':
            return False
        if p['estado'] != 'pendiente':
            raise AsignacionInvalida('propuesta_no_pendiente')
        c = _cita_abierta(db, p['cita_id'], ahora)
        comprobar_vista(db, p, c, vista)
        import sugerencias
        if sugerencias.vencida(db, prop_id, ahora):
            raise AsignacionInvalida('propuesta_vencida')
        _validar_prof(db, obtener(db, p['profesional_id']), c, p['revision_servicio'])
        actual = responsable(db, p['cita_id'])
        if actual and actual['profesional_id'] != p['profesional_id'] and not motivo:
            raise AsignacionInvalida('motivo')
        detalle = 'Zona y traslado revisados por el administrador'
        en_portal = portal_en_uso(db)
        if origen == 'portal':
            if not en_portal:
                raise AsignacionInvalida('portal_inactivo_formulario')
            if estado_respuesta(db, p, c) != 'por_confirmar':
                raise AsignacionInvalida('respuesta_portal_no_valida')
            conf = conformidad_propuesta(db, p, c)
            if conf['estado'] == 'falta':
                raise AsignacionInvalida('conformidad_pendiente')
            if conf['estado'] == 'reconsultar':
                raise AsignacionInvalida('conformidad_desactualizada')
            detalle += ' · confirmada tras la respuesta del profesional en el portal'
        elif en_portal:
            if respuesta(db, prop_id) is not None:
                raise AsignacionInvalida('respuesta_del_portal')
            detalle += ' · respuesta recibida por fuera del portal'
        cur = db.execute("UPDATE propuestas SET estado='aceptada', zona_validada=1, respondida_en=?, respondida_por=? "
                         "WHERE id=? AND estado='pendiente'", (_txt(ahora), usuario, prop_id))
        if cur.rowcount != 1:
            raise AsignacionInvalida('propuesta_no_pendiente')
        _fijar_responsable(db, p['cita_id'], p['profesional_id'], _version(db, p['cita_id']), usuario, ahora)
        _guardar_equivalencia(db, c, p['profesional_id'], p['revision_servicio'], 'propuesta', usuario, ahora,
                              propuesta_id=prop_id)
        _guardar_condiciones(db, c, p['profesional_id'], usuario, ahora, propuesta=p,
                             equivalencia=p['revision_servicio'], origen='propuesta')
        _evento(db, ahora, usuario, 'aceptar', cita_id=p['cita_id'], profesional_id=p['profesional_id'],
                propuesta_id=prop_id, anterior_id=actual['profesional_id'] if actual else None, motivo=motivo,
                detalle=detalle)
        return True
    return _transaccion(db, op)


def rechazar(db, prop_id, motivo, detalle, usuario, ahora, *, verificar=None, registrar=None, vista=None):
    """Registra el rechazo del profesional. NO toca la cita, su reserva ni sus pagos; el responsable
    anterior (si lo hay) sigue a cargo."""
    exigir_piloto(db)
    detalle = _norm(detalle)[:200]
    if motivo not in MOTIVOS_RECHAZO or (motivo == 'otro' and not detalle):
        raise AsignacionInvalida('motivo')
    return _cerrar_propuesta(db, prop_id, 'rechazada', 'rechazar', motivo, detalle, usuario, ahora,
                             verificar=verificar, registrar=registrar, vista=vista)


def retirar(db, prop_id, motivo, usuario, ahora, vista=None):
    exigir_piloto(db)
    motivo = _norm(motivo)[:200]
    if not motivo:
        raise AsignacionInvalida('motivo')
    return _cerrar_propuesta(db, prop_id, 'retirada', 'retirar', motivo, '', usuario, ahora, vista=vista)


def cambiar_precio(db, cita_id, precio, usuario, ahora, vista=None):
    """Integral · O1 · cambio del precio acordado en una sola transacción: revalida la ficha vista, registra la
    revisión previa y la nueva (cambio efectivo) y deja constancia. Guardar el mismo importe no cambia nada ni
    reinicia aprobaciones. Sin el piloto de profesionales, actualización simple como antes."""
    from decimal import Decimal, InvalidOperation
    try:
        valor = Decimal(str(precio).strip().replace(',', '.'))
        if not valor.is_finite() or valor < 0 or valor != valor.quantize(Decimal('0.01')):
            raise AsignacionInvalida('precio_invalido')
        nuevo = float(valor)
    except InvalidOperation:
        raise AsignacionInvalida('precio_invalido') from None
    if not activo(db):
        db.execute('UPDATE citas SET precio=? WHERE id=?', (nuevo, cita_id))
        db.commit()
        return True

    def op():
        c = _cita(db, cita_id, bloquear=True)
        comprobar_ficha(db, c, vista)
        if precio_centavos({'precio': nuevo}) == precio_centavos(c) and c.get('precio') is not None:
            return False
        if es_cerrada(c):
            raise AsignacionInvalida('cita_cerrada')
        asegurar_revision(db, c, usuario, ahora, 'Condiciones antes del cambio de precio')
        db.execute('UPDATE citas SET precio=? WHERE id=?', (nuevo, cita_id))
        asegurar_revision(db, _cita(db, cita_id), usuario, ahora, f"Precio {c.get('precio')} → {nuevo}")
        return True
    return _transaccion(db, op)


def _cerrar_propuesta(db, prop_id, estado, accion, motivo, detalle, usuario, ahora, *, verificar=None, registrar=None,
                      vista=None):
    """`verificar(p)` y `registrar(p)` (02B, portal) se ejecutan DENTRO de la misma transacción: comprobación
    de propiedad antes de escribir y auditoría del portal después."""
    def op():
        p = _propuesta(db, prop_id)
        if verificar:
            verificar(p)
        if p['estado'] == estado and p['motivo'] == motivo:
            return False                                          # reintento
        c = _cita(db, p['cita_id'], bloquear=True)
        if p['estado'] != 'pendiente' or es_cerrada(c):
            raise AsignacionInvalida('propuesta_no_pendiente')
        comprobar_vista(db, p, c, vista)
        cur = db.execute('UPDATE propuestas SET estado=?, motivo=?, detalle=?, respondida_en=?, respondida_por=? '
                         "WHERE id=? AND estado='pendiente'", (estado, motivo, detalle, _txt(ahora), usuario, prop_id))
        if cur.rowcount != 1:
            raise AsignacionInvalida('propuesta_no_pendiente')
        _evento(db, ahora, usuario, accion, cita_id=p['cita_id'], profesional_id=p['profesional_id'],
                propuesta_id=prop_id, motivo=motivo, detalle=detalle)
        import agenda                                             # revisión 0018 · B: solo el candidato
        agenda.liberar_candidato(db, p['cita_id'], ahora, p['profesional_id'])
        import sugerencias
        if sugerencias.activo(db):                                # UX-03: suelta su hora y conserva la capacidad
            sugerencias.liberar(db, p['cita_id'], p['profesional_id'], ahora)
        if registrar:
            registrar(p)
        return True
    return _transaccion(db, op)


def verificar_cierre(db, cita_id):
    """Antes de completar: propuesta abierta → resolverla; cita delegada sin responsable → identificarlo;
    asignación delegada con cambios sin regularizar (auditoría · hallazgo 1) → regularizar antes.
    Sin piloto activo o sin historial de asignación: sin requisito (flujo anterior)."""
    if not activo(db):
        return None
    if pendiente(db, cita_id):
        return 'propuesta_abierta'
    resp = responsable(db, cita_id)
    if resp is None and db.execute(
            'SELECT 1 FROM propuestas WHERE cita_id=? LIMIT 1', (cita_id,)).fetchone():
        return 'sin_responsable'
    return en_revision(db, cita_id, resp)


def en_revision(db, cita_id, resp=None):
    """'asignacion_en_revision' si la asignación vigente cambió de condiciones y falta regularizarla."""
    resp = resp if resp is not None else responsable(db, cita_id)
    if resp is None:
        return None
    f = db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone()
    sit = situacion_asignacion(db, dict(f), resp) if f else None
    return 'asignacion_en_revision' if sit and sit['cambios'] else None


MOTIVO_CIERRE = {'rechazada': 'La cita se canceló', 'completada': 'La cita se cerró',
                 'no_asistio': 'La cita se cerró (no asistió)'}


def cerrar_cita(db, cita_id, nuevo, *, usuario, ahora, desde=None, precio=None, ahora_estado=None):
    """02A.1 · Cierre ATÓMICO con el piloto activo: validación (completar: propuesta abierta / responsable),
    transición de estado (reservas.cambiar_estado sin COMMIT) e invalidación de propuestas pendientes en
    UNA transacción. Si algo falla, nada se confirma (la cita conserva su estado y sus propuestas).
    Sin piloto o sin migración: exactamente reservas.cambiar_estado. Devuelve (cambiado, cita_antes)."""
    if not activo(db):
        return reservas.cambiar_estado(db, cita_id, nuevo, desde=desde, precio=precio, ahora=ahora_estado)
    dbmod.iniciar_transaccion(db)
    try:
        if hasattr(db, '_conn'):
            db.execute("SELECT pg_advisory_xact_lock(hashtext('nomadcuts:asignaciones'))")
            db.execute('SELECT id FROM citas WHERE id=? FOR UPDATE', (cita_id,))
        if nuevo == 'completada':
            bloqueo = verificar_cierre(db, cita_id)
            if bloqueo:
                raise AsignacionInvalida(bloqueo)
        cambiado, antes = reservas.cambiar_estado(db, cita_id, nuevo, desde=desde, precio=precio,
                                                  ahora=ahora_estado, confirmar=False)
        if cambiado and nuevo == 'completada':
            bloqueo = en_revision(db, cita_id)                # también un cambio de precio incluido en el cierre
            if bloqueo:
                raise AsignacionInvalida(bloqueo)
            import acuerdos
            acuerdos.registrar_prestador(db, cita_id, 'cierre_administrativo', usuario, ahora)
        if cambiado:
            _dejar_sin_efecto(db, cita_id, MOTIVO_CIERRE.get(nuevo, 'La cita se cerró'), usuario, ahora)
            _resolver_relevos(db, cita_id, MOTIVO_CIERRE.get(nuevo, 'La cita se cerró'), usuario, ahora)
        db.commit()
        return cambiado, antes
    except Exception:
        db.rollback()
        raise


def cerrar_propuestas(db, cita_id, motivo, usuario, ahora):
    """Invalidación explícita y auditada (cada propuesta deja un evento «sin efecto»)."""
    exigir_piloto(db)
    def op():
        n = db.execute("SELECT COUNT(*) FROM propuestas WHERE cita_id=? AND estado='pendiente'", (cita_id,)).fetchone()[0]
        _dejar_sin_efecto(db, cita_id, motivo, usuario, ahora)
        return n
    return _transaccion(db, op)


# ── Lectura para el panel (solo lectura: nunca escribe en GET) ─

def dinero_sin_identificar(db, cita_id):
    """Misma regla que la liquidación simulada (pagos.profesional_sin_identificar)."""
    if not dbmod.tiene_tabla(db, 'pagos'):
        return False
    return pagos.profesional_sin_identificar(pagos.movimientos(db, cita_id))


def etiqueta_evento(e):
    """Texto visible del historial (el evento persistido no cambia): «reasignar» sin responsable anterior
    es una asignación directa; con anterior, una reasignación."""
    if e.get('accion') == 'reasignar':
        return 'Reasignación' if e.get('anterior_id') else 'Asignación directa'
    return ACCIONES.get(e.get('accion'), e.get('accion'))


def historial_cita(db, cita_id):
    filas = db.execute('SELECT e.*, p.nombre AS prof, a.nombre AS anterior FROM asignacion_eventos e '
                       'LEFT JOIN profesionales p ON p.id = e.profesional_id '
                       'LEFT JOIN profesionales a ON a.id = e.anterior_id '
                       'WHERE e.cita_id=? ORDER BY e.id DESC', (cita_id,)).fetchall()
    return [dict(f) for f in filas]


def historial_prof(db, pid):
    filas = db.execute('SELECT * FROM asignacion_eventos WHERE profesional_id=? ORDER BY id DESC LIMIT 50',
                       (pid,)).fetchall()
    return [dict(f) for f in filas]


NO_APTO = {'revision_incompleta_vigente': 'con la última revisión incompleta',
           'evaluacion_vencida': 'con la evaluación de calidad vencida o en pausa para esa fecha',
           'evaluacion_servicio': 'sin evaluación de calidad para este servicio',
           'evaluacion_pendiente': 'sin evaluación de calidad vigente (pendiente de revisión)',
           'servicio_incompatible': 'que ya no tiene habilitado este servicio',
           'servicio_heredado': 'sin equivalencia validada del servicio',
           'no_encontrado': 'inexistente'}


def _no_apto_txt(profs, pid, motivo):
    if motivo == 'profesional_no_habilitado':
        return {'pausado': 'pausado', 'evaluacion': 'en evaluación'}.get((profs.get(pid) or {}).get('estado'), 'no habilitado')
    return NO_APTO.get(motivo, motivo)


def _perfiles(db):
    """{id: perfil} con la vigencia de su última revisión, para leer el tablero sin N consultas."""
    profs = {p['id']: con_evaluacion(db, p) for p in listar(db)}
    for p in profs.values():
        p['rev_ok'] = revision_completa(ultima_revision(db, p['id']))
    return profs


def _apto_resp(profs, pid, cita, equivalencia=''):
    """Misma regla que las escrituras: para un servicio heredado se usa la equivalencia acreditada de la
    asignación vigente (o de la propia propuesta). Sin equivalencia → no apto (servicio_heredado)."""
    p = profs.get(pid)
    return motivo_no_apto(p, cita, p['rev_ok'] if p else False, equivalencia)


def _alertas(cita, resp, pend, dinero, profs, eq_resp='', relevo=None, cambios_asig=None):
    a = []
    if cambios_asig:
        a.append('Cambiaron las condiciones tras la asignación (' + ', '.join(ETIQUETA_CAMPO[x] for x in cambios_asig)
                 + '): confirmar con el profesional y el cliente, y regularizar')
    if relevo:
        a.append(f"Relevo solicitado por {relevo['nombre']} ({MOTIVOS_RECHAZO.get(relevo['motivo'], relevo['motivo'])}): "
                 'sigue a cargo hasta que resuelvas')
    if resp:
        m = _apto_resp(profs, resp['profesional_id'], cita, eq_resp)
        if m == 'servicio_heredado':
            a.append('Servicio heredado: falta acreditar la equivalencia de la asignación vigente')
        elif m:
            a.append(f"Responsable {_no_apto_txt(profs, resp['profesional_id'], m)}: revisar cobertura")
    if pend:
        m = _apto_resp(profs, pend['profesional_id'], cita, pend.get('revision_servicio') or '')
        if m:
            a.append(f"Propuesta a un profesional {_no_apto_txt(profs, pend['profesional_id'], m)}: revisar")
    if servicio_heredado(cita) and not es_cerrada(cita) and not resp and not pend:
        a.append('Servicio heredado sin equivalencia en el catálogo: elegirla al asignar o proponer')
    if dinero:
        a.append('Revisar antes de liquidar: cobro o devolución de un profesional sin identificar')
    return a


ESTADO_CITA = {'completada': 'Completada', 'no_asistio': 'No asistió', 'rechazada': 'Cancelada o rechazada'}


def estado_cita(db, cita):
    """«Atendida por» SOLO para completadas. Una cerrada sin servicio muestra su estado real y, si había
    responsable, «Responsable previsto». Una pendiente de una cita cerrada se lee como sin efecto."""
    resp, pend = responsable(db, cita['id']), pendiente(db, cita['id'])
    cerrada = es_cerrada(cita)
    estado = reservas.normalizar(cita.get('estado') or '')
    if cerrada and estado == 'completada':
        etiqueta = f"Atendida por {resp['nombre']}" if resp else 'Sin dato histórico'
    elif cerrada:
        etiqueta = ESTADO_CITA.get(estado, estado) + (f" · Responsable previsto: {resp['nombre']}" if resp else '')
    else:
        etiqueta = f"Responsable: {resp['nombre']}" if resp else 'Por asignar'
    profs = _perfiles(db)
    eq = equivalencia_vigente(db, cita['id'], resp['profesional_id']) if resp else ''
    sit = situacion_asignacion(db, cita, resp, profs, eq) if resp and not cerrada else None
    return {'responsable': resp, 'pendiente': pend, 'cerrada': cerrada, 'etiqueta': etiqueta,
            'situacion': sit, 'regularizacion': regularizacion(db, cita, resp, sit) if sit else None,
            'vista_ficha': huella_cita(db, cita),
            'vista': huella(db, pend, cita) if pend else None,
            'cambios_respuesta': cambios_respuesta(db, pend, cita) if pend else [],
            'version': _version(db, cita['id']), 'heredado': servicio_heredado(cita),
            'equivalencia': eq, 'servicio': servicio_efectivo(cita, eq),
            'con_equivalencias': con_equivalencias(db),
            'alertas': _alertas(cita, resp, pend, dinero_sin_identificar(db, cita['id']), profs, eq,
                                None if cerrada else relevo_abierto(db, cita['id']), sit['cambios'] if sit else None),
            'portal': portal_en_uso(db),
            'respuesta': estado_respuesta(db, pend, cita) if pend else None,
            'conformidad': conformidad_propuesta(db, pend, cita) if pend else None,
            'relevo': None if cerrada else relevo_abierto(db, cita['id']),
            'historial': historial_cita(db, cita['id'])}


CATEGORIAS = {'por_asignar': 'Por asignar', 'esperando': 'Esperando respuesta', 'con_responsable': 'Con responsable',
              'revisar': 'Requieren revisión', 'cercanas': 'Cercanas sin cobertura'}


def tablero(db, ahora, *, profesional=None, desde=None, hasta=None):
    """Próximas citas ABIERTAS Y FUTURAS (una hora ya vencida no es «próxima»). Cada cita está en UNA de
    por_asignar / esperando / con_responsable; «revisar» y «cercanas» se superponen.
    Cercanas sin cobertura (hoy y DIAS_CERCANA días): sin responsable, o con responsable no apto,
    con independencia de que haya una propuesta esperando respuesta."""
    hoy = _hoy(ahora)
    filas = db.execute('SELECT * FROM citas WHERE fecha >= ? ORDER BY fecha, hora, id', (hoy.isoformat(),)).fetchall()
    resp = {f['cita_id']: dict(f) for f in db.execute(
        'SELECT r.cita_id, r.profesional_id, p.nombre, p.estado AS prof_estado FROM cita_responsables r '
        'JOIN profesionales p ON p.id = r.profesional_id').fetchall()}
    pend = {f['cita_id']: dict(f) for f in db.execute(
        "SELECT pr.cita_id, pr.id, pr.profesional_id, pr.revision_servicio, pr.zona, p.nombre, p.estado AS prof_estado FROM propuestas pr "
        "JOIN profesionales p ON p.id = pr.profesional_id WHERE pr.estado='pendiente'").fetchall()}
    profs = _perfiles(db)
    eqs = equivalencias(db)
    listas = {k: [] for k in CATEGORIAS}
    for f in filas:
        c = dict(f)
        if es_cerrada(c) or not es_futura(c, ahora):
            continue
        try:
            fc = date.fromisoformat(reservas.normalizar_fecha(c['fecha']) or '')
        except ValueError:
            continue
        if (desde and fc < desde) or (hasta and fc > hasta):
            continue
        r, p = resp.get(c['id']), pend.get(c['id'])
        if profesional and not ((r and r['profesional_id'] == profesional) or (p and p['profesional_id'] == profesional)):
            continue
        c['responsable'], c['pendiente'] = r, p
        eq = equivalencia_vigente(db, c['id'], r['profesional_id'], eqs) if r else ''
        sit = situacion_asignacion(db, c, r, profs, eq) if r else None
        c['alertas'] = _alertas(c, r, p, dinero_sin_identificar(db, c['id']), profs, eq, relevo_abierto(db, c['id']),
                                sit['cambios'] if sit else None)
        c['respuesta'] = estado_respuesta(db, p, c) if p else None
        c['cubierta'] = bool(sit) and sit['cubierta']
        c['servicio_validado'] = servicio_efectivo(c, eq) if r else servicio_efectivo(c)
        cat = 'esperando' if p else 'con_responsable' if r else 'por_asignar'
        c['categoria'] = cat
        listas[cat].append(c)
        if c['alertas']:
            listas['revisar'].append(c)
        if not c['cubierta'] and fc <= hoy + timedelta(days=DIAS_CERCANA):
            listas['cercanas'].append(c)
    return {'listas': listas, 'cuentas': {k: len(v) for k, v in listas.items()}}


def ultima_visita(db, tel):
    """Profesionales de la última visita completada (fecha) del cliente, sin duplicar la visita."""
    filas = [dict(f) for f in db.execute("SELECT id, fecha, estado FROM citas WHERE tel=?", (tel,)).fetchall()]
    hechas = [f for f in filas if reservas.normalizar(f['estado']) == 'completada' and f['fecha']]
    if not hechas:
        return None
    fecha = max(reservas.normalizar_fecha(f['fecha']) or '' for f in hechas)
    ids = [f['id'] for f in hechas if (reservas.normalizar_fecha(f['fecha']) or '') == fecha]
    nombres = []
    if disponible(db):
        for i in sorted(ids):
            r = responsable(db, i)
            if r and r['nombre'] not in nombres:
                nombres.append(r['nombre'])
    return {'fecha': fecha, 'profesionales': nombres, 'servicios': len(ids)}


def _dia(txt):
    try:
        return datetime.fromisoformat(txt).astimezone(PANAMA).date()
    except (TypeError, ValueError):
        return None


def estado_efectivo(prop, cita_estado):
    """Una propuesta pendiente de una cita ya cerrada cuenta como sin efecto (lectura; la fila no cambia)."""
    if prop['estado'] == 'pendiente' and es_cerrada({'estado': cita_estado or ''}):
        return 'sin_efecto'
    return prop['estado']


def resumen(db, desde=None, hasta=None):
    """Cantidades del piloto, sin clasificaciones de desempeño.
      · Propuestas, aceptaciones y rechazos por motivo: por FECHA DE PROPUESTA (creada_en, hora de Panamá).
      · Citas delegadas completadas y clientes únicos atendidos por invitados: por FECHA DE SERVICIO.
      · Estados efectivos: una pendiente de una cita cerrada cuenta como sin efecto."""
    def en(d):
        return d is not None and (not desde or d >= desde) and (not hasta or d <= hasta)
    props = [dict(f) for f in db.execute('SELECT pr.*, c.estado AS cita_estado FROM propuestas pr '
                                         'JOIN citas c ON c.id = pr.cita_id').fetchall()]
    props = [p for p in props if en(_dia(p['creada_en']))]
    citas_res = {}
    for p in props:
        p['efectivo'] = estado_efectivo(p, p['cita_estado'])
        if p['efectivo'] == 'pendiente':
            cita = citas_res.get(p['cita_id']) or dict(db.execute('SELECT * FROM citas WHERE id=?', (p['cita_id'],)).fetchone())
            citas_res[p['cita_id']] = cita
            p['respuesta'] = estado_respuesta(db, p, cita)
    motivos = {k: 0 for k in MOTIVOS_RECHAZO}
    for p in props:
        if p['efectivo'] == 'rechazada':
            motivos[p['motivo']] = motivos.get(p['motivo'], 0) + 1
    deleg = [dict(f) for f in db.execute(
        "SELECT c.id, c.tel, c.fecha, c.estado FROM citas c JOIN cita_responsables r ON r.cita_id = c.id "
        "JOIN profesionales p ON p.id = r.profesional_id WHERE p.rol='invitado'").fetchall()]
    hechas = []
    for c in deleg:
        try:
            fc = date.fromisoformat(reservas.normalizar_fecha(c['fecha']) or '')
        except ValueError:
            continue
        if reservas.normalizar(c['estado']) == 'completada' and en(fc):
            hechas.append(c)
    return {'propuestas': len(props), 'citas_propuestas': len({p['cita_id'] for p in props}),
            'aceptadas': sum(1 for p in props if p['efectivo'] == 'aceptada'),
            'rechazadas': sum(1 for p in props if p['efectivo'] == 'rechazada'),
            'pendientes': sum(1 for p in props if p['efectivo'] == 'pendiente'),
            'por_confirmar': sum(1 for p in props if p.get('respuesta') == 'por_confirmar'),
            'sin_respuesta': sum(1 for p in props if p['efectivo'] == 'pendiente' and p.get('respuesta') != 'por_confirmar'),
            'retiradas': sum(1 for p in props if p['efectivo'] in ('retirada', 'sin_efecto')),
            'motivos': motivos, 'delegadas_completadas': len(hechas),
            'clientes_invitados': len({c['tel'] for c in hechas if c['tel']})}


def texto_invitacion(cita, zona, equivalencia=''):
    """Datos mínimos para invitar a un profesional: servicio VALIDADO (catálogo o equivalencia elegida),
    zona aproximada, fecha y hora. Nunca dirección, teléfono, pagos, notas ni texto libre heredado.
    No se envía: solo se copia."""
    servicio = servicio_efectivo(cita, equivalencia) or 'servicio por confirmar'
    return (f'Hola. ¿Puedes atender un servicio de {servicio} el {cita["fecha"]} a las {cita["hora"]} en la '
            f'zona de {zona}? Confírmame si te queda bien el horario y el traslado.')
