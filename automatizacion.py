"""
Ciclo automático (UX-04, primer paso). Hace solo lo repetitivo; las decisiones siguen siendo de personas.

· Cierra solicitudes sin respuesta y prepara avisos en la cola SIMULADA: no envía nada, no cobra, no asigna ni confirma.
· Repetirlo es seguro: cada aviso tiene clave única (evento + cita + versión + detalle).
· Apagado por defecto (`AUTOMATIZACION`). Requiere el piloto UX-03.
"""
from datetime import datetime, timedelta

import config
import db as dbmod

EVENTOS = ('solicitud_profesional', 'elige_otra', 'sin_opciones', 'lista_confirmar', 'recordatorio',
           'recordatorio_profesional', 'abono_esperando', 'recordatorio_sin_persona', 'falta_profesional', 'abono_escalado',
           'cierre_pendiente', 'conciliar_dia', 'recordatorio_retorno')


def activa(db):
    import avisos_cola
    import sugerencias
    return config.AUTOMATIZACION and avisos_cola.disponible(db) and sugerencias.activo(db)


def ejecutar(db, ahora):
    """Una vuelta. Devuelve {evento: avisos nuevos, 'vencidas': cerradas} o None si está apagado."""
    if not activa(db):
        return None
    import avisos_cola
    import recurrencia
    import sugerencias
    r = dict.fromkeys(EVENTOS, 0)
    r['vencidas'] = sugerencias.cerrar_vencidas(db, ahora)
    dbmod.iniciar_transaccion(db)
    try:
        def avisar(evento, cita_id, detalle='', pid=None, **extra):
            r[evento] += avisos_cola.encolar(db, evento, cita_id, ahora, detalle=detalle, profesional_id=pid, extra=extra)
        _citas(db, ahora, avisar)
        _abonos(db, ahora, avisar)
        _cierre_del_dia(db, ahora, avisar)
        r['recordatorio_retorno'] = recurrencia.preparar(db, ahora)          # UX-05: uno por visita, si lo autorizó
        db.commit()
    except Exception:
        db.rollback()
        raise
    avisos_cola.entregar_simulados(db, ahora)
    return r


def _citas(db, ahora, avisar):
    import fidelizacion
    import profesionales as PR
    import sugerencias
    callar = fidelizacion.no_contactar(db)
    limite = ahora + timedelta(hours=config.RECORDATORIO_HORAS)
    filas = [dict(f) for f in db.execute('SELECT * FROM citas WHERE fecha>=? ORDER BY fecha, hora, id',
                                         (ahora.date().isoformat(),)).fetchall()]
    for c in filas:
        if PR.es_cerrada(c) or not PR.es_futura(c, ahora):
            continue
        if c['estado'] == 'confirmada':
            inicio = datetime.fromisoformat(f"{c['fecha']}T{c['hora'][:5]}").replace(tzinfo=ahora.tzinfo)
            if inicio <= limite:
                resp = PR.responsable(db, c['id'])
                if c['tel'] not in callar:                       # UX-04.1: sin persona no se promete quién atiende
                    avisar('recordatorio' if resp else 'recordatorio_sin_persona', c['id'])
                if resp:
                    avisar('recordatorio_profesional', c['id'], pid=resp['profesional_id'])
                else:
                    avisar('falta_profesional', c['id'])
        e = sugerencias.estado_cliente(db, c, ahora)
        if e is None:
            continue
        ultima = db.execute('SELECT MAX(id) FROM propuestas WHERE cita_id=?', (c['id'],)).fetchone()[0]
        detalle = f'prop {ultima}'
        if e['situacion'] == 'esperando':
            avisar('solicitud_profesional', c['id'], detalle, PR.pendiente(db, c['id'])['profesional_id'],
                   vence=(e['vence'] or '')[11:16])
        elif e['situacion'] == 'respondida' and e['elegido']:
            avisar('lista_confirmar', c['id'], detalle)
        elif e['habia_solicitud'] and e['puede_elegir']:
            avisar('elige_otra' if e['opciones'] else 'sin_opciones', c['id'], detalle)


def _abonos(db, ahora, avisar):
    for evento, veces in (('abono_esperando', 1), ('abono_escalado', 2)):      # el reloj avisa; nunca verifica dinero
        corte = (ahora - timedelta(minutes=config.AVISO_ABONO_MIN * veces)).isoformat(timespec='seconds')
        for f in db.execute("SELECT id FROM prof_abonos WHERE estado='en_revision' AND registrado_en<=? ORDER BY id",
                            (corte,)).fetchall():
            avisar(evento, None, f'abono {f[0]}')


def _cierre_del_dia(db, ahora, avisar):
    """Servicios delegados que ya terminaron sin cierre validado y, al final del turno, conciliaciones a mano."""
    import agenda
    import operacion
    import saldos
    for f in db.execute("SELECT c.* FROM citas c JOIN cita_responsables r ON r.cita_id=c.id JOIN profesionales p ON "
                        "p.id=r.profesional_id WHERE p.rol<>'titular' AND c.estado IN ('confirmada', 'completada') AND "
                        "c.fecha BETWEEN ? AND ? AND NOT EXISTS (SELECT 1 FROM cita_cierres k WHERE k.cita_id=c.id AND "
                        "k.estado='validado') ORDER BY c.id",
                        ((ahora.date() - timedelta(days=7)).isoformat(), ahora.date().isoformat())).fetchall():
        c = dict(f)
        dur, _, limp = agenda.tiempos_cita(db, c)
        fin = datetime.fromisoformat(f"{c['fecha']}T{c['hora'][:5]}").replace(tzinfo=ahora.tzinfo) + \
            timedelta(minutes=dur + limp + 60)
        if fin <= ahora:
            avisar('cierre_pendiente', c['id'])
    if ahora.hour >= saldos.ATENCION[1] - 1 and operacion.por_conciliar(db):
        avisar('conciliar_dia', None, ahora.date().isoformat())
