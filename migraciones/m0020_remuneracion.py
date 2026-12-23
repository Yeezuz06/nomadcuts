"""
Migración 0020: cierre de la remuneración (revisión 0019). Solo añade columnas NULLables a tablas de 0017/0019;
no crea tablas ni toca `citas`.

  remuneracion_ofertas.recargo_destino   destino del recargo de zona en la oferta que VIO el profesional
  remuneracion_ofertas.huella            huella verificable de esa oferta (propuesta, profesional, revisión, servicio
                                         base, tarifa, recargo, destino y neto); el formulario la devuelve y el
                                         servidor la recalcula en la misma transacción que la respuesta
  cita_acuerdos.recargo_destino          destino ACEPTADO para esa versión de la asignación (no el ajuste global)
  cita_conciliaciones.recargo_destino    destino acreditado en una conciliación explícita

Las filas anteriores quedan con NULL = «no acreditado»: nunca se rellenan hacia atrás. Una cita con recargo cobrado
y destino no acreditado va a revisión (nueva aceptación o conciliación). revertir() se niega si alguna de estas
columnas tiene datos.
"""

from migraciones._base import Migracion, columnas, exportar

DESTINO = "TEXT NULL CHECK (recargo_destino IS NULL OR recargo_destino IN ('', 'plataforma', 'profesional'))"
COLUMNAS = (('remuneracion_ofertas', 'recargo_destino', DESTINO), ('remuneracion_ofertas', 'huella', 'TEXT NULL'),
            ('cita_acuerdos', 'recargo_destino', DESTINO), ('cita_conciliaciones', 'recargo_destino', DESTINO))


def _subida(conn, motor):
    for tabla, col, tipo in COLUMNAS:
        conn.execute(f'ALTER TABLE {tabla} ADD COLUMN {col} {tipo}')


def _bajada(conn, motor):
    for tabla, col, _ in reversed(COLUMNAS):
        conn.execute(f'ALTER TABLE {tabla} DROP COLUMN {col}')


def _ok(conn, motor):
    return all(col in columnas(conn, motor, tabla) for tabla, col, _ in COLUMNAS)


def _filas(conn, motor):
    return sum(conn.execute(f'SELECT COUNT(*) FROM {tabla} WHERE {col} IS NOT NULL').fetchone()[0]
               for tabla, col, _ in COLUMNAS)


MIGRACION = Migracion('0020', 'remuneracion', {}, requiere=('0017', '0019'), extra_subida=_subida,
                      extra_bajada=_bajada, extra_ok=_ok, extra_filas=_filas)

exportar(MIGRACION, globals())
