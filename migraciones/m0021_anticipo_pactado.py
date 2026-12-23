"""
Migración 0021 (UX-02): el acuerdo de cobro de cada solicitud queda guardado en la propia cita. Solo añade columnas
NULLables a `citas`; no crea tablas ni rellena filas anteriores.

  citas.anticipo_exigido_centavos   anticipo pactado al crear la solicitud (centavos). NULL = sin evidencia;
                                    0 = sin anticipo (pago al terminar o servicio cubierto); > 0 = anticipo exigido
  citas.total_acordado_centavos     total validado en servidor en ese momento (servicio + recargo − beneficio).
                                    0 = servicio cubierto; NULL = sin evidencia (nunca «gratis»)
  citas.acuerdo_cobro_origen        quién fijó el acuerdo: 'web' (reserva nueva), 'clasico' (formulario /agendar) o
                                    'admin' (acuerdo documentado a mano por NomadCuts para una cita sin evidencia)

Mínimo de datos elegido: con anticipo y total del momento se distinguen canje (total 0), pago al terminar
(anticipo 0, total > 0) y anticipo (> 0), aunque luego cambien precio, zona o ajuste global. Los importes
verificados siguen en `pagos`; el estado del horario sigue en `citas.estado`.

Las filas anteriores quedan con NULL: no se deduce nada del precio, del ajuste de hoy, del estado ni de un pago.
revertir() se niega si alguna fila tiene un acuerdo guardado; `respaldo()` / `restaurar()` permiten una
recuperación LOCAL documentada (exportar, revertir con las columnas vacías, volver a aplicar y restaurar).
"""

from migraciones._base import Migracion, columnas, exportar

COLUMNAS = (
    ('anticipo_exigido_centavos',
     'INTEGER NULL CHECK (anticipo_exigido_centavos IS NULL OR anticipo_exigido_centavos >= 0)'),
    ('total_acordado_centavos',
     'INTEGER NULL CHECK (total_acordado_centavos IS NULL OR total_acordado_centavos >= 0)'),
    ('acuerdo_cobro_origen',
     "TEXT NULL CHECK (acuerdo_cobro_origen IS NULL OR acuerdo_cobro_origen IN ('web', 'clasico', 'admin'))"),
)
NOMBRES = tuple(c for c, _ in COLUMNAS)


def _subida(conn, motor):
    for col, tipo in COLUMNAS:
        conn.execute(f'ALTER TABLE citas ADD COLUMN {col} {tipo}')


def _bajada(conn, motor):
    for col, _ in reversed(COLUMNAS):
        conn.execute(f'ALTER TABLE citas DROP COLUMN {col}')


def _ok(conn, motor):
    return all(c in columnas(conn, motor, 'citas') for c in NOMBRES)


def _filas(conn, motor):
    return conn.execute('SELECT COUNT(*) FROM citas WHERE anticipo_exigido_centavos IS NOT NULL '
                        'OR total_acordado_centavos IS NOT NULL OR acuerdo_cobro_origen IS NOT NULL').fetchone()[0]


def respaldo(conn):
    """Acuerdos guardados (para una recuperación local): [(cita_id, anticipo, total, origen)]."""
    return [(r[0], r[1], r[2], r[3]) for r in conn.execute(
        'SELECT id, anticipo_exigido_centavos, total_acordado_centavos, acuerdo_cobro_origen FROM citas '
        'WHERE anticipo_exigido_centavos IS NOT NULL OR total_acordado_centavos IS NOT NULL '
        'OR acuerdo_cobro_origen IS NOT NULL ORDER BY id').fetchall()]


def restaurar(conn, filas):
    """Vuelve a escribir un respaldo SOLO en citas que siguen sin acuerdo (nunca pisa uno existente)."""
    n = 0
    for cid, anticipo, total, origen in filas:
        n += conn.execute('UPDATE citas SET anticipo_exigido_centavos=?, total_acordado_centavos=?, '
                          'acuerdo_cobro_origen=? WHERE id=? AND anticipo_exigido_centavos IS NULL '
                          'AND total_acordado_centavos IS NULL AND acuerdo_cobro_origen IS NULL',
                          (anticipo, total, origen, cid)).rowcount
    conn.commit()
    return n


MIGRACION = Migracion('0021', 'anticipo_pactado', {}, requiere=(), extra_subida=_subida,
                      extra_bajada=_bajada, extra_ok=_ok, extra_filas=_filas)

exportar(MIGRACION, globals())
