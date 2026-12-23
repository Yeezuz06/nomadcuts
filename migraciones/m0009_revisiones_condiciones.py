"""
Migración 0009: revisiones de condiciones (documento maestro · O1, cierre de 02B.2).

Problema de 0008: las evidencias se identificaban solo por las condiciones. Si una cita va de $30 a $45 y vuelve a
$30 (o de 14:00 a 16:00, 17:00 y otra vez 16:00), reaparecían como vigentes aprobaciones históricas, y la
regularización chocaba con la unicidad de `asignacion_condiciones`.

  1. cita_revisiones  número de revisión de las condiciones de cada cita (fecha, hora, servicio, duración y precio
                      en centavos). Solo crece y solo sube con un cambio EFECTIVO: guardar el mismo valor, una nota
                      interna o un anticipo no la cambian. Registra actor, momento y motivo.
  2. Columna `revision` (por defecto 0) en las tres tablas de 0008. Sus restricciones únicas pasan a incluir la
     revisión:
       propuesta_conformidades      UNIQUE (propuesta_id, revision, condiciones)
       asignacion_condiciones       UNIQUE (cita_id, version, revision, condiciones_cliente)
       asignacion_reconfirmaciones  UNIQUE (cita_id, version, revision, condiciones)
     También `propuesta_respuestas` recibe su columna `revision` (sin cambio de restricciones).
     Las filas existentes quedan en la revisión 0, así que la evidencia de 02B.1 conserva su validez mientras las
     condiciones no cambien. No se inventa nada.

· Requiere 0007 y 0008. revertir() se niega si hay revisiones o evidencias con revisión > 0.
"""

import re

from migraciones._base import Migracion, exportar, pk

AMPLIAR = {
    'propuesta_conformidades': ('UNIQUE (propuesta_id, condiciones)', 'UNIQUE (propuesta_id, revision, condiciones)',
                                ['CREATE INDEX ix_conformidades_cita ON propuesta_conformidades (cita_id)']),
    'asignacion_condiciones': ('UNIQUE (cita_id, version, condiciones_cliente)',
                               'UNIQUE (cita_id, version, revision, condiciones_cliente)',
                               ['CREATE INDEX ix_asig_condiciones_cita ON asignacion_condiciones (cita_id, version)']),
    'asignacion_reconfirmaciones': ('UNIQUE (cita_id, version, condiciones)',
                                    'UNIQUE (cita_id, version, revision, condiciones)', []),
}
COL_REVISION = 'revision INTEGER NOT NULL DEFAULT 0 CHECK (revision >= 0)'


def _tabla_revisiones(motor):
    return [f"""CREATE TABLE cita_revisiones (
    id             {pk(motor)},
    cita_id        INTEGER NOT NULL REFERENCES citas(id),
    revision       INTEGER NOT NULL CHECK (revision >= 0),
    condiciones    TEXT    NOT NULL,
    motivo         TEXT    NOT NULL DEFAULT '',
    registrada_por TEXT    NOT NULL,
    registrada_en  TEXT    NOT NULL,
    UNIQUE (cita_id, revision)
)"""]


def _cols(conn, motor, t):
    from migraciones._base import columnas
    return columnas(conn, motor, t)


def _reconstruir_sqlite(conn, tabla, viejo, nuevo, con_revision):
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (tabla,)).fetchone()[0]
    cols = [tuple(f)[1] for f in conn.execute(f'PRAGMA table_info({tabla})').fetchall()]
    if con_revision:                                              # subida: añade la columna y amplía la unicidad
        sql = sql.replace(viejo, f'{COL_REVISION},\n    {nuevo}')
        destino = [c for c in cols]
        origen = list(cols)
        destino.append('revision'); origen.append('0')
    else:                                                         # bajada: vuelve a la forma de 0008
        sql = sql.replace(f'{COL_REVISION},\n    {nuevo}', viejo)
        cols = [c for c in cols if c != 'revision']
        destino = origen = cols
    nuevo_sql = re.sub(r'^CREATE TABLE\s+"?' + tabla + r'"?', f'CREATE TABLE {tabla}__nuevo', sql, count=1)
    conn.execute(nuevo_sql)
    conn.execute(f'INSERT INTO {tabla}__nuevo ({", ".join(destino)}) SELECT {", ".join(origen)} FROM {tabla}')
    conn.execute(f'DROP TABLE {tabla}')
    conn.execute(f'ALTER TABLE {tabla}__nuevo RENAME TO {tabla}')


def _unicas_pg(conn, tabla):
    return [f[0] for f in conn.execute(
        "SELECT conname FROM pg_constraint WHERE conrelid = CAST(? AS regclass) AND contype = 'u'", (tabla,)).fetchall()]


def _subida(conn, motor):
    conn.execute(f'ALTER TABLE propuesta_respuestas ADD COLUMN {COL_REVISION}')
    for t, (viejo, nuevo, indices) in AMPLIAR.items():
        if motor == 'sqlite':
            _reconstruir_sqlite(conn, t, viejo, nuevo, True)
            for i in indices:
                conn.execute(i)
        else:
            conn.execute(f'ALTER TABLE {t} ADD COLUMN {COL_REVISION}')
            for nombre in _unicas_pg(conn, t):
                conn.execute(f'ALTER TABLE {t} DROP CONSTRAINT {nombre}')
            conn.execute(f'ALTER TABLE {t} ADD CONSTRAINT {t[:40]}_rev_key {nuevo}')


def _bajada(conn, motor):
    conn.execute('ALTER TABLE propuesta_respuestas DROP COLUMN revision')
    for t, (viejo, nuevo, indices) in AMPLIAR.items():
        if motor == 'sqlite':
            _reconstruir_sqlite(conn, t, viejo, nuevo, False)
            for i in indices:
                conn.execute(i)
        else:
            conn.execute(f'ALTER TABLE {t} DROP CONSTRAINT {t[:40]}_rev_key')
            conn.execute(f'ALTER TABLE {t} DROP COLUMN revision')
            conn.execute(f'ALTER TABLE {t} ADD {viejo}')


def _ok(conn, motor):
    return all('revision' in _cols(conn, motor, t) for t in (*AMPLIAR, 'propuesta_respuestas'))


def _filas(conn, motor):
    return sum(conn.execute(f'SELECT COUNT(*) FROM {t} WHERE revision > 0').fetchone()[0]
               for t in (*AMPLIAR, 'propuesta_respuestas'))


MIGRACION = Migracion(
    '0009', 'revisiones_condiciones',
    {'cita_revisiones': ({'id', 'cita_id', 'revision', 'condiciones', 'motivo', 'registrada_por', 'registrada_en'},
                         _tabla_revisiones)},
    requiere=('0007', '0008'), extra_subida=_subida, extra_bajada=_bajada, extra_ok=_ok, extra_filas=_filas)
exportar(MIGRACION, globals())
