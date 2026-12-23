"""
Avisos (documento maestro · W2). Bandeja interna + cola SIMULADA de notificaciones: nunca se envía nada real.

· `encolar_en_transaccion` se llama DENTRO de la transacción que confirma el cambio: si esta se revierte, el aviso
  desaparece con ella (patrón de bandeja de salida). Las entregas simuladas ocurren solo después del COMMIT.
· Sin la migración de avisos, no hace nada (la versión anterior sigue igual).
"""

import db as dbmod


def disponible(db):
    try:
        return dbmod.tiene_tabla(db, 'avisos')
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return False


def encolar_en_transaccion(db, evento, cita_id, ahora, detalle='', profesional_id=None):
    if not disponible(db):
        return 0
    import avisos_cola
    return avisos_cola.encolar(db, evento, cita_id, ahora, detalle, profesional_id=profesional_id)
