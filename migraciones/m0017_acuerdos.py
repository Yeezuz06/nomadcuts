"""
Migración 0017: acuerdos respetados (auditoría de la entrega integral · hallazgos 1, 2 y 5).

  cita_prestador          quién PRESTÓ realmente el servicio, fijado al completar (cierre validado o cierre
                          administrativo). La reseña y la liquidación se vinculan a esta identidad; si no coincide
                          con el responsable vigente, la cita queda para conciliación.
  cita_acuerdos           remuneración pactada con el profesional al ACORDAR el trabajo (tarifa, porcentaje y base).
                          Una tarifa registrada después no reescribe el acuerdo. Sin regla acreditada → «Por definir».
  servicio_evidencias_hist  evidencias de servicio (llegada, lista, cierre) archivadas al autorizar un relevo: se
                          conservan como historial y el sustituto debe registrar las suyas.

Cambios en tablas existentes (todas nacidas en 0014/0016, nunca en `citas`):
  · cita_hitos, cita_checklist, cita_cierres: + profesional_id, version (de la asignación que registró la evidencia).
    Las filas anteriores quedan en NULL: no se inventa quién las registró.
  · cliente_decisiones: + condiciones, revision. La unicidad pasa de (propuesta, decisión) a (propuesta, condiciones):
    una revisión nueva de la misma propuesta admite una respuesta nueva; el reintento de la misma es inocuo.

Requiere 0013, 0014 y 0016. revertir() se niega si hay datos en las tablas nuevas o en las columnas nuevas.
"""

from migraciones._base import Migracion, columnas, exportar, pk


def _prestador(m):
    return [f"""CREATE TABLE cita_prestador (
    id             {pk(m)},
    cita_id        INTEGER NOT NULL UNIQUE REFERENCES citas(id),
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    version        INTEGER NOT NULL,
    origen         TEXT    NOT NULL CHECK (origen IN ('cierre_validado', 'cierre_administrativo')),
    registrado_por TEXT    NOT NULL,
    registrado_en  TEXT    NOT NULL
)"""]


def _acuerdos(m):
    return [f"""CREATE TABLE cita_acuerdos (
    id             {pk(m)},
    cita_id        INTEGER NOT NULL REFERENCES citas(id),
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    version        INTEGER NOT NULL,
    tarifa_id      INTEGER NULL,
    puntos_basicos INTEGER NULL CHECK (puntos_basicos IS NULL OR (puntos_basicos >= 0 AND puntos_basicos <= 10000)),
    base           TEXT    NOT NULL DEFAULT 'precio_sin_recargo',
    origen         TEXT    NOT NULL,
    fijado_por     TEXT    NOT NULL,
    fijado_en      TEXT    NOT NULL,
    UNIQUE (cita_id, version)
)"""]


def _historial(m):
    return [f"""CREATE TABLE servicio_evidencias_hist (
    id             {pk(m)},
    cita_id        INTEGER NOT NULL REFERENCES citas(id),
    profesional_id INTEGER NULL,
    version        INTEGER NULL,
    tipo           TEXT    NOT NULL CHECK (tipo IN ('hito', 'checklist', 'cierre')),
    detalle        TEXT    NOT NULL,
    registrado_en  TEXT    NOT NULL,
    archivado_por  TEXT    NOT NULL,
    archivado_en   TEXT    NOT NULL,
    motivo         TEXT    NOT NULL
)"""]


EVIDENCIAS = ('cita_hitos', 'cita_checklist', 'cita_cierres')
SQL_DECISIONES = """CREATE TABLE {t} (
    id           {pk},
    cita_id      INTEGER NOT NULL REFERENCES citas(id),
    propuesta_id INTEGER NOT NULL REFERENCES propuestas(id),
    decision     TEXT    NOT NULL CHECK (decision IN ('acepta', 'rechaza')),
    nota         TEXT    NOT NULL DEFAULT '',
    origen       TEXT    NOT NULL,
    en           TEXT    NOT NULL,
    {extra}
)"""
COLS = 'id, cita_id, propuesta_id, decision, nota, origen, en'


def _restriccion_pg(conn, columnas_unicas):
    for nombre, cols in conn.execute(
            "SELECT c.conname, array_to_string(array_agg(a.attname ORDER BY a.attname), ',') FROM pg_constraint c "
            "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey) "
            "WHERE c.conrelid = 'cliente_decisiones'::regclass AND c.contype = 'u' GROUP BY c.conname").fetchall():
        if cols == ','.join(sorted(columnas_unicas)):
            return nombre
    return None


def _subida(conn, motor):
    for t in EVIDENCIAS:
        conn.execute(f'ALTER TABLE {t} ADD COLUMN profesional_id INTEGER NULL')
        conn.execute(f'ALTER TABLE {t} ADD COLUMN version INTEGER NULL')
    if motor == 'postgres':
        conn.execute("ALTER TABLE cliente_decisiones ADD COLUMN condiciones TEXT NOT NULL DEFAULT ''")
        conn.execute('ALTER TABLE cliente_decisiones ADD COLUMN revision INTEGER NOT NULL DEFAULT 0')
        n = _restriccion_pg(conn, ('propuesta_id', 'decision'))
        if n:
            conn.execute(f'ALTER TABLE cliente_decisiones DROP CONSTRAINT {n}')
        conn.execute('ALTER TABLE cliente_decisiones ADD CONSTRAINT ux_decision_condiciones '
                     'UNIQUE (propuesta_id, condiciones)')
        return
    conn.execute(SQL_DECISIONES.format(t='cliente_decisiones_n', pk=pk(motor), extra=(
        "condiciones TEXT NOT NULL DEFAULT '',\n    revision INTEGER NOT NULL DEFAULT 0,\n"
        "    UNIQUE (propuesta_id, condiciones)")))
    conn.execute(f'INSERT INTO cliente_decisiones_n ({COLS}) SELECT {COLS} FROM cliente_decisiones')
    conn.execute('DROP TABLE cliente_decisiones')
    conn.execute('ALTER TABLE cliente_decisiones_n RENAME TO cliente_decisiones')


def _bajada(conn, motor):
    for t in EVIDENCIAS:
        conn.execute(f'ALTER TABLE {t} DROP COLUMN version')
        conn.execute(f'ALTER TABLE {t} DROP COLUMN profesional_id')
    if motor == 'postgres':
        conn.execute('ALTER TABLE cliente_decisiones DROP CONSTRAINT IF EXISTS ux_decision_condiciones')
        conn.execute('ALTER TABLE cliente_decisiones DROP COLUMN revision')
        conn.execute('ALTER TABLE cliente_decisiones DROP COLUMN condiciones')
        conn.execute('ALTER TABLE cliente_decisiones ADD CONSTRAINT cliente_decisiones_propuesta_id_decision_key '
                     'UNIQUE (propuesta_id, decision)')
        return
    conn.execute(SQL_DECISIONES.format(t='cliente_decisiones_v', pk=pk(motor), extra='UNIQUE (propuesta_id, decision)'))
    conn.execute(f'INSERT INTO cliente_decisiones_v ({COLS}) SELECT {COLS} FROM cliente_decisiones')
    conn.execute('DROP TABLE cliente_decisiones')
    conn.execute('ALTER TABLE cliente_decisiones_v RENAME TO cliente_decisiones')


def _ok(conn, motor):
    return 'condiciones' in columnas(conn, motor, 'cliente_decisiones')


def _filas(conn, motor):
    n = conn.execute("SELECT COUNT(*) FROM cliente_decisiones WHERE condiciones <> ''").fetchone()[0]
    for t in EVIDENCIAS:
        n += conn.execute(f'SELECT COUNT(*) FROM {t} WHERE profesional_id IS NOT NULL').fetchone()[0]
    return n


MIGRACION = Migracion('0017', 'acuerdos', {
    'cita_prestador': (('id', 'cita_id', 'profesional_id', 'version', 'origen', 'registrado_por', 'registrado_en'),
                       _prestador),
    'cita_acuerdos': (('id', 'cita_id', 'profesional_id', 'version', 'tarifa_id', 'puntos_basicos', 'base', 'origen',
                       'fijado_por', 'fijado_en'), _acuerdos),
    'servicio_evidencias_hist': (('id', 'cita_id', 'profesional_id', 'version', 'tipo', 'detalle', 'registrado_en',
                                  'archivado_por', 'archivado_en', 'motivo'), _historial),
}, requiere=('0013', '0014', '0016'), extra_subida=_subida, extra_bajada=_bajada, extra_ok=_ok, extra_filas=_filas)

exportar(MIGRACION, globals())
