"""
Cola SIMULADA de avisos (documento maestro · W2). Nunca envía nada: registra qué habría salido, a quién y por qué canal.

· `encolar` se llama DENTRO de la transacción del cambio (patrón bandeja de salida): si la transacción se revierte,
  el aviso desaparece con ella. `entregar_simulados` marca como «simulado» lo pendiente, y solo se llama DESPUÉS del
  commit (nunca dentro de una transacción abierta).
· Clave única = evento + cita + versión de la cita + destinatario + canal → un evento confirmado produce como máximo
  un aviso por destinatario y canal, aunque se reintente o se haga doble clic.
· Un cambio de fecha/hora/estado invalida los recordatorios pendientes de esa cita (`invalidar_recordatorios`).
· Textos breves en español de Panamá. La vista previa nunca incluye dirección, teléfono, importes ni notas.
"""

import hashlib

import config
import db as dbmod

ENVIADOR = None                                         # lo registra app.py; solo actúa con config.AVISOS_REALES
CANALES = ('bandeja', 'whatsapp_simulado', 'correo_simulado')

TEXTOS = {
    'nueva_solicitud': 'Recibimos tu solicitud para {servicio} el {fecha} a las {hora}. Te confirmaremos pronto.',
    'nueva_solicitud_admin': 'Nueva solicitud #{cita}: {servicio}, {fecha} {hora}.',
    'aceptacion': 'Tu cita del {fecha} a las {hora} está confirmada.',
    'propuesta_profesional': 'Te proponemos a {profesional} para tu cita del {fecha}. Revisa y responde desde tu enlace.',
    'recordatorio': 'Recordatorio: tu cita es el {fecha} a las {hora}.',
    'retraso': 'Tu profesional va con unos minutos de retraso. Gracias por tu paciencia.',
    'cambio': 'Tu cita cambió: ahora es el {fecha} a las {hora}.',
    'cancelacion': 'Tu cita del {fecha} fue cancelada. Escríbenos si quieres reprogramar.',
    'cierre': 'Gracias por elegir NomadCuts. Tu servicio quedó registrado.',
    'valoracion': '¿Cómo te fue? Puedes dejar una reseña verificada desde tu enlace.',
    'rechazo_profesional': 'El cliente de la cita #{cita} pidió otro profesional. Busca una alternativa.',
    'correo_pendiente_pago': 'Correo (simulado): recibimos tu solicitud #{cita} de {servicio} para el {fecha} a las {hora}. Separa tu cita con el anticipo.',
    'correo_solicitud_sin_anticipo': 'Correo (simulado): recibimos tu solicitud #{cita} de {servicio} para el {fecha} a las {hora}. No pagas nada al reservar; NomadCuts confirmará el horario y quién te atiende.',
    'correo_nueva_admin': 'Correo (simulado) al administrador: nueva solicitud #{cita} · {servicio} · {fecha} {hora}.',
    'sin_capacidad': 'El cliente de la cita #{cita} quiso aceptar, pero la persona propuesta ya no tiene hueco. Propón otra persona u otro horario.',
    'aceptacion_cliente': 'El cliente de la cita #{cita} aceptó a {profesional} con las condiciones vigentes. Falta tu confirmación.',
    'cambio_solicitado': 'El cliente de la cita #{cita} pidió un cambio de horario.',
    'reprogramada': 'Tu cita cambió: ahora es el {fecha} a las {hora}.',
    'liquidacion_cerrada': 'Se cerró una liquidación simulada que te incluye.',
    'en_camino': 'Tu profesional va en camino.',
    'llegue': 'Tu profesional llegó.',
    'cierre_solicitado': 'El profesional pidió cerrar la cita #{cita}. Revisa y valida.',
    'cierre_validado': 'Gracias por elegir NomadCuts. ¿Cómo te fue? Puedes dejar una reseña verificada desde tu enlace.',
    # UX-04 · ciclo automático
    'solicitud_profesional': 'Tienes una solicitud para el {fecha} a las {hora}. Responde antes de las {vence}. Declinar no te penaliza.',
    'recordatorio_profesional': 'Recordatorio: atiendes la cita #{cita} el {fecha} a las {hora}.',
    'elige_otra': 'La persona solicitada no podrá atenderte el {fecha} a las {hora}. Tu solicitud sigue activa: elige a otra desde tu enlace.',
    'sin_opciones': 'La cita #{cita} se quedó sin nadie disponible a esa hora. Ofrécele otro horario.',
    'lista_confirmar': 'Cliente y profesional aceptaron la cita #{cita}. Falta tu confirmación.',
    'abono_esperando': 'Hay un abono esperando tu verificación. El profesional puede seguir en pausa hasta que lo revises.',
    # UX-04.1
    'recordatorio_sin_persona': 'Horario confirmado · Profesional pendiente. Tu cita es el {fecha} a las {hora}; te diremos quién te atiende.',
    'falta_profesional': 'La cita #{cita} ({fecha} {hora}) tiene el horario confirmado y nadie asignado. Asigna a una persona.',
    'abono_escalado': 'Un abono sigue sin verificar pasado el doble del plazo. Revísalo ahora: el profesional puede seguir en pausa.',
    'saldo_en_disputa': 'Un profesional pidió revisar el importe de la cita #{cita}. No es un pago. Mientras lo decides, sus solicitudes nuevas pasan por ti.',
    'cierre_pendiente': 'La cita #{cita} del {fecha} a las {hora} ya terminó y su cierre no está validado.',
    'conciliar_dia': 'Quedan citas por conciliar a mano antes de cerrar el día.',
    # UX-05 · sin nombre, dirección, importes ni enlaces: solo invita a mirar horarios
    'recordatorio_retorno': '¿Te gustaría repetir tu último corte? Puedes consultar los próximos horarios y elegir quién te atiende.',
    'codigo': 'Tu código de NomadCuts es {codigo}. Vence en 15 minutos. No lo compartas.',
}

# evento → [(destinatario, canal, plantilla)]
DESTINOS = {
    'nueva_solicitud': [('cliente', 'whatsapp_simulado', 'nueva_solicitud'), ('administrador', 'bandeja', 'nueva_solicitud_admin')],
    'aceptacion': [('cliente', 'whatsapp_simulado', 'aceptacion')],
    'propuesta_profesional': [('cliente', 'whatsapp_simulado', 'propuesta_profesional')],
    'recordatorio': [('cliente', 'whatsapp_simulado', 'recordatorio')],
    'retraso': [('cliente', 'whatsapp_simulado', 'retraso'), ('administrador', 'bandeja', 'retraso')],
    'cambio': [('cliente', 'whatsapp_simulado', 'cambio')],
    'reprogramada': [('cliente', 'whatsapp_simulado', 'reprogramada'), ('profesional', 'bandeja', 'reprogramada')],
    'cancelacion': [('cliente', 'whatsapp_simulado', 'cancelacion'), ('profesional', 'bandeja', 'cancelacion')],
    'cierre': [('cliente', 'whatsapp_simulado', 'cierre')],
    'valoracion': [('cliente', 'whatsapp_simulado', 'valoracion')],
    'rechazo_profesional': [('administrador', 'bandeja', 'rechazo_profesional')],
    'aceptacion_cliente': [('administrador', 'bandeja', 'aceptacion_cliente')],
    'sin_capacidad': [('administrador', 'bandeja', 'sin_capacidad')],
    # Auditoría · H7: el adaptador antiguo (Resend/CallMeBot/ntfy) queda como borrador simulado cuando la cola existe
    'correo_reserva': [('cliente', 'correo_simulado', 'correo_pendiente_pago'), ('administrador', 'correo_simulado', 'correo_nueva_admin')],
    'correo_reserva_sin_anticipo': [('cliente', 'correo_simulado', 'correo_solicitud_sin_anticipo'), ('administrador', 'correo_simulado', 'correo_nueva_admin')],
    'correo_reserva_admin': [('administrador', 'correo_simulado', 'correo_nueva_admin')],
    'cambio_solicitado': [('administrador', 'bandeja', 'cambio_solicitado')],
    'liquidacion_cerrada': [('profesional', 'bandeja', 'liquidacion_cerrada')],
    'solicitud_cambio': [('administrador', 'bandeja', 'cambio_solicitado')],
    'en_camino': [('cliente', 'whatsapp_simulado', 'en_camino')],
    'llegue': [('cliente', 'whatsapp_simulado', 'llegue')],
    'cierre_solicitado': [('administrador', 'bandeja', 'cierre_solicitado')],
    'cierre_validado': [('cliente', 'whatsapp_simulado', 'cierre_validado')],
}
DESTINOS.update({
    'solicitud_profesional': [('profesional', 'bandeja', 'solicitud_profesional')],
    'recordatorio_profesional': [('profesional', 'bandeja', 'recordatorio_profesional')],
    'elige_otra': [('cliente', 'whatsapp_simulado', 'elige_otra')],
    'sin_opciones': [('administrador', 'bandeja', 'sin_opciones')],
    'lista_confirmar': [('administrador', 'bandeja', 'lista_confirmar')],
    'abono_esperando': [('administrador', 'bandeja', 'abono_esperando')],
})
DESTINOS.update({
    'recordatorio_sin_persona': [('cliente', 'whatsapp_simulado', 'recordatorio_sin_persona')],
    **{e: [('administrador', 'bandeja', e)] for e in ('falta_profesional', 'abono_escalado', 'saldo_en_disputa',
                                                      'cierre_pendiente', 'conciliar_dia')},
})
DESTINOS['recordatorio_retorno'] = [('cliente', 'whatsapp_simulado', 'recordatorio_retorno')]
INVALIDAN_RECORDATORIOS = ('cambio', 'reprogramada', 'cancelacion')
RECORDATORIOS = ('recordatorio', 'recordatorio_sin_persona', 'recordatorio_profesional')


def disponible(db):
    try:
        return dbmod.tiene_tabla(db, 'avisos')
    except Exception:
        return False


def _txt(ahora):
    return ahora.isoformat(timespec='seconds')


def _datos_cita(db, cita_id):
    if not cita_id:
        return {}
    f = db.execute('SELECT id, servicio, fecha, hora, estado FROM citas WHERE id=?', (cita_id,)).fetchone()
    if not f:
        return {}
    import profesionales as PR
    return {'cita': f['id'], 'servicio': PR.servicio_corto(f['servicio']), 'fecha': f['fecha'], 'hora': f['hora'],
            'estado': f['estado']}


def _version(datos):
    """Versión de la cita para la clave: un mismo evento tras un cambio real es otro aviso."""
    base = '|'.join(str(datos.get(k, '')) for k in ('fecha', 'hora', 'estado'))
    return hashlib.sha256(base.encode()).hexdigest()[:12]


def encolar(db, evento, cita_id, ahora, detalle='', profesional_id=None, extra=None):
    """Dentro de la transacción. Devuelve cuántos avisos NUEVOS quedaron en cola (0 en un reintento)."""
    if not disponible(db) or evento not in DESTINOS:
        return 0
    if evento in INVALIDAN_RECORDATORIOS:
        invalidar_recordatorios(db, cita_id, ahora)
    datos = _datos_cita(db, cita_id)
    datos.update(profesional='la persona propuesta', codigo='')
    datos.update(extra or {})
    if profesional_id and 'profesional' not in (extra or {}):
        import profesionales as PR
        p = PR.obtener(db, profesional_id)
        datos['profesional'] = (p['nombre'].split()[0] if p else datos['profesional'])
    nuevos = 0
    for destinatario, canal, plantilla in DESTINOS[evento]:
        dest = f'profesional:{profesional_id}' if destinatario == 'profesional' and profesional_id else destinatario
        if destinatario == 'profesional' and not profesional_id:
            continue
        clave = f"{evento}|{cita_id or '-'}|{_version(datos)}|{detalle or '-'}|{dest}|{canal}"
        texto = TEXTOS.get(plantilla, TEXTOS.get(evento, evento)).format(**{k: v for k, v in datos.items() if v is not None})
        # ON CONFLICT: un reintento simultáneo no aborta la transacción del cambio (SQLite ≥ 3.24 y PostgreSQL)
        nuevos += db.execute('INSERT INTO avisos (evento, cita_id, destinatario, canal, clave, texto, privado, creado_en) '
                             'VALUES (?, ?, ?, ?, ?, ?, 0, ?) ON CONFLICT (clave) DO NOTHING',
                             (evento, cita_id, dest, canal, clave, texto, _txt(ahora))).rowcount
    return nuevos


def encolar_codigo(db, tel, codigo, ahora):
    """Código de verificación (simulado). Privado: la bandeja lo muestra oculto; solo la demo local lo revela."""
    if not disponible(db):
        return 0
    clave = f"codigo|{tel}|{hashlib.sha256(codigo.encode()).hexdigest()[:16]}"
    db.execute('INSERT INTO avisos (evento, cita_id, destinatario, canal, clave, texto, privado, creado_en) '
               "VALUES ('codigo', NULL, ?, 'whatsapp_simulado', ?, ?, 1, ?)",
               (f'tel:{tel}', clave, TEXTOS['codigo'].format(codigo=codigo), _txt(ahora)))
    return 1


def invalidar_recordatorios(db, cita_id, ahora):
    if not disponible(db) or not cita_id:
        return 0
    return db.execute("UPDATE avisos SET estado='invalidado', invalidado_en=? WHERE cita_id=? AND evento IN (?, ?, ?) "
                      "AND estado='pendiente'", (_txt(ahora), cita_id, *RECORDATORIOS)).rowcount


def vigente(db, aviso):
    """UX-04.1 · justo antes de despachar un recordatorio: misma fecha, hora y estado, permiso de contacto y destinatario."""
    import fidelizacion
    import profesionales as PR
    f = db.execute('SELECT * FROM citas WHERE id=?', (aviso['cita_id'],)).fetchone()
    if f is None or f['estado'] != 'confirmada' or aviso['clave'].split('|')[2] != _version(_datos_cita(db, f['id'])):
        return False
    r = PR.responsable(db, f['id'])
    if aviso['evento'] == 'recordatorio_profesional':
        return bool(r) and aviso['destinatario'] == f"profesional:{r['profesional_id']}"
    if aviso['evento'] == 'recordatorio_sin_persona' and r:
        return False
    return f['tel'] not in fidelizacion.no_contactar(db)


def _revalidar(db, ahora):
    """En una transacción: lo que se retira o cambia mientras tanto espera su turno y no se da por entregado."""
    import recurrencia
    for a in db.execute("SELECT * FROM avisos WHERE estado='pendiente' AND evento='recordatorio_retorno'").fetchall():
        if not recurrencia.aviso_vigente(db, dict(a), ahora):
            db.execute("UPDATE avisos SET estado='invalidado', invalidado_en=? WHERE id=? AND estado='pendiente'",
                       (_txt(ahora), a['id']))
    for a in db.execute("SELECT * FROM avisos WHERE estado='pendiente' AND evento IN (?, ?, ?)", RECORDATORIOS).fetchall():
        if not vigente(db, dict(a)):
            db.execute("UPDATE avisos SET estado='invalidado', invalidado_en=? WHERE id=? AND estado='pendiente'",
                       (_txt(ahora), a['id']))


def entregar_simulados(db, ahora):
    """Después del commit: marca como «simulado» lo pendiente (aquí iría el adaptador real; en local no sale nada)."""
    if not disponible(db):
        return 0
    if config.UX03_PILOTO or config.UX05_RECURRENCIA or db.execute(
            "SELECT 1 FROM avisos WHERE estado='pendiente' AND evento='recordatorio_retorno'").fetchone():
        dbmod.iniciar_transaccion(db)
        try:
            _revalidar(db, ahora)
        except Exception:
            db.rollback()
            raise
    reales = [dict(f) for f in db.execute("SELECT * FROM avisos WHERE estado='pendiente' ORDER BY id").fetchall()] \
        if config.AVISOS_REALES and ENVIADOR else []
    n = db.execute("UPDATE avisos SET estado='simulado', entregado_en=? WHERE estado='pendiente'", (_txt(ahora),)).rowcount
    db.commit()
    for a in reales:                                    # después del commit y ya marcados: como mucho una vez
        try:
            ENVIADOR(db, a)
        except Exception as e:                          # un aviso fallido nunca rompe la reserva
            print(f"[avisos] {a['evento']}: {type(e).__name__}")
    return n


def bandeja(db, destinatario=None, limite=200):
    if not disponible(db):
        return []
    sql, args = 'SELECT * FROM avisos', []
    if destinatario:
        sql, args = sql + ' WHERE destinatario=?', [destinatario]
    filas = [dict(f) for f in db.execute(sql + ' ORDER BY id DESC LIMIT ?', (*args, limite)).fetchall()]
    for f in filas:
        f['vista_previa'] = 'Código de verificación (oculto en la vista previa)' if f['privado'] else f['texto']
        if f['destinatario'].startswith('tel:'):
            f['destinatario'] = 'cliente (teléfono oculto)'
    return filas
