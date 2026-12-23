"""
Migración 0011: disponibilidad, zonas y traslados (documento maestro · O3).

  zonas                     catálogo administrable con identificador estable (`clave`) y recargo opcional en
                            centavos (parámetro de demostración, no un compromiso público).
  zona_traslados            matriz MANUAL y DIRECCIONAL de minutos entre zonas (datos ficticios; sin mapas de pago).
  zona_alias                textos de zona heredados (perfiles, propuestas) para revisión humana; sin equivalencia
                            → «Revisión manual». Nunca se convierte una dirección privada en texto público.
  profesional_zonas         cobertura por profesional.
  disponibilidad_semanal    franjas semanales por profesional (varias por día = descansos entre ellas).
  disponibilidad_excepciones ausencias, vacaciones, bloqueos puntuales y horas extra por fecha.
  servicio_parametros       duración, preparación y limpieza por servicio del catálogo (60/0/0 si no hay fila).
  citas.duracion_min / citas.zona_id / citas.recargo_centavos
                            duración ACORDADA copiada en la cita, zona validada y recargo incluido en el total.
                            NULL / 0 en las citas existentes: no se inventan zonas ni duraciones antiguas
                            (se tratan como 60 minutos heredados y «zona por revisar»).

· Requiere 0005. revertir() se niega si hay registros o si alguna cita ya usa las columnas nuevas.
"""

from migraciones._base import Migracion, columnas, exportar, pk

COLS_CITAS = ('duracion_min', 'zona_id', 'recargo_centavos')


def _zonas(m):
    return [f"""CREATE TABLE zonas (
    id               {pk(m)},
    clave            TEXT    NOT NULL UNIQUE CHECK (length(clave) BETWEEN 2 AND 40),
    nombre           TEXT    NOT NULL CHECK (length(trim(nombre)) >= 2),
    activa           INTEGER NOT NULL DEFAULT 1 CHECK (activa IN (0, 1)),
    recargo_centavos INTEGER NOT NULL DEFAULT 0 CHECK (recargo_centavos >= 0),
    actualizada_por  TEXT    NOT NULL,
    actualizada_en   TEXT    NOT NULL
)"""]


def _traslados(m):
    return [f"""CREATE TABLE zona_traslados (
    id             {pk(m)},
    origen_id      INTEGER NOT NULL REFERENCES zonas(id),
    destino_id     INTEGER NOT NULL REFERENCES zonas(id),
    minutos        INTEGER NOT NULL CHECK (minutos >= 0 AND minutos <= 600),
    actualizado_por TEXT   NOT NULL,
    actualizado_en TEXT    NOT NULL,
    UNIQUE (origen_id, destino_id)
)"""]


def _alias(m):
    return [f"""CREATE TABLE zona_alias (
    id           {pk(m)},
    texto        TEXT    NOT NULL UNIQUE,
    zona_id      INTEGER NULL REFERENCES zonas(id),
    revisado_por TEXT    NULL,
    revisado_en  TEXT    NULL
)"""]


def _prof_zonas(m):
    return [f"""CREATE TABLE profesional_zonas (
    id             {pk(m)},
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    zona_id        INTEGER NOT NULL REFERENCES zonas(id),
    UNIQUE (profesional_id, zona_id)
)"""]


def _semanal(m):
    return [f"""CREATE TABLE disponibilidad_semanal (
    id             {pk(m)},
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    dia            INTEGER NOT NULL CHECK (dia BETWEEN 0 AND 6),
    inicio         TEXT    NOT NULL,
    fin            TEXT    NOT NULL,
    CHECK (inicio < fin)
)""", 'CREATE INDEX ix_disp_semanal ON disponibilidad_semanal (profesional_id, dia)']


def _excepciones(m):
    return [f"""CREATE TABLE disponibilidad_excepciones (
    id             {pk(m)},
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    fecha_desde    TEXT    NOT NULL,
    fecha_hasta    TEXT    NOT NULL,
    tipo           TEXT    NOT NULL CHECK (tipo IN ('ausencia', 'vacaciones', 'bloqueo', 'extra')),
    inicio         TEXT    NULL,
    fin            TEXT    NULL,
    motivo         TEXT    NOT NULL DEFAULT '',
    creada_por     TEXT    NOT NULL,
    creada_en      TEXT    NOT NULL,
    CHECK (fecha_desde <= fecha_hasta)
)""", 'CREATE INDEX ix_disp_excepciones ON disponibilidad_excepciones (profesional_id, fecha_desde)']


def _servicios(m):
    return ["""CREATE TABLE servicio_parametros (
    servicio        TEXT    PRIMARY KEY,
    duracion_min    INTEGER NOT NULL CHECK (duracion_min BETWEEN 10 AND 480),
    preparacion_min INTEGER NOT NULL DEFAULT 0 CHECK (preparacion_min BETWEEN 0 AND 120),
    limpieza_min    INTEGER NOT NULL DEFAULT 0 CHECK (limpieza_min BETWEEN 0 AND 120),
    actualizado_por TEXT    NOT NULL,
    actualizado_en  TEXT    NOT NULL
)"""]


def _subida(conn, motor):
    conn.execute('ALTER TABLE citas ADD COLUMN duracion_min INTEGER NULL')
    conn.execute('ALTER TABLE citas ADD COLUMN zona_id INTEGER NULL')
    conn.execute('ALTER TABLE citas ADD COLUMN recargo_centavos INTEGER NOT NULL DEFAULT 0')


def _bajada(conn, motor):
    for c in COLS_CITAS:
        conn.execute(f'ALTER TABLE citas DROP COLUMN {c}')


def _ok(conn, motor):
    return set(COLS_CITAS) <= columnas(conn, motor, 'citas')


def _filas(conn, motor):
    return conn.execute('SELECT COUNT(*) FROM citas WHERE duracion_min IS NOT NULL OR zona_id IS NOT NULL '
                        'OR recargo_centavos <> 0').fetchone()[0]


MIGRACION = Migracion('0011', 'logistica', {
    'zonas': ({'id', 'clave', 'nombre', 'activa', 'recargo_centavos', 'actualizada_por', 'actualizada_en'}, _zonas),
    'zona_traslados': ({'id', 'origen_id', 'destino_id', 'minutos', 'actualizado_por', 'actualizado_en'}, _traslados),
    'zona_alias': ({'id', 'texto', 'zona_id', 'revisado_por', 'revisado_en'}, _alias),
    'profesional_zonas': ({'id', 'profesional_id', 'zona_id'}, _prof_zonas),
    'disponibilidad_semanal': ({'id', 'profesional_id', 'dia', 'inicio', 'fin'}, _semanal),
    'disponibilidad_excepciones': ({'id', 'profesional_id', 'fecha_desde', 'fecha_hasta', 'tipo', 'inicio', 'fin',
                                    'motivo', 'creada_por', 'creada_en'}, _excepciones),
    'servicio_parametros': ({'servicio', 'duracion_min', 'preparacion_min', 'limpieza_min', 'actualizado_por',
                             'actualizado_en'}, _servicios),
}, requiere=('0005',), extra_subida=_subida, extra_bajada=_bajada, extra_ok=_ok, extra_filas=_filas)
exportar(MIGRACION, globals())
