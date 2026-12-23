"""
Migración 0019: correcciones de la segunda auditoría (revisión 0018) para el piloto.

  remuneracion_ofertas   la oferta económica que VIO y aceptó cada profesional (al responder una propuesta o al
                         reconfirmar un cambio): tarifa, base del servicio, recargo y neto propio. El acuerdo de la
                         asignación conserva esa oferta; si su neto cambia, el profesional debe aceptar de nuevo.
  cita_conciliaciones    conciliación EXPLÍCITA (actor, motivo y evidencia) de citas sin acuerdo acreditado o sin
                         prestador identificado (p. ej. citas anteriores a 0017). Nunca se rellena por inferencia.
  beneficio_excepciones  excepción administrativa auditada al aplicar la Tarjeta Nómada sin derecho acreditado.
  cita_costes            registro OPCIONAL de costes por cita (traslado, insumos…) para calcular el margen.

Cambios en tablas existentes (nacidas en 0012 y 0016/0017, nunca en `citas`):
  · agenda_retenciones: + tipo ('provisional' | 'candidato'). La retención de un CANDIDATO de relevo protege su hora
    sin tocar el carril del responsable vigente. Índices: una provisional activa y un candidato activo por cita.
  · cliente_decisiones: la unicidad pasa de (propuesta, condiciones) a (propuesta, revisión, condiciones): regresar a
    un precio u horario anterior en una revisión nueva admite una decisión nueva.

Requiere 0012, 0017 y 0018. revertir() se niega si hay datos en las tablas nuevas, retenciones de candidato o
decisiones que la unicidad anterior no admitiría.
"""

from migraciones._base import Migracion, columnas, exportar, pk
from migraciones.m0017_acuerdos import COLS, SQL_DECISIONES, _restriccion_pg


def _ofertas(m):
    return [f"""CREATE TABLE remuneracion_ofertas (
    id               {pk(m)},
    cita_id          INTEGER NOT NULL REFERENCES citas(id),
    propuesta_id     INTEGER NULL REFERENCES propuestas(id),
    profesional_id   INTEGER NOT NULL REFERENCES profesionales(id),
    revision         INTEGER NOT NULL DEFAULT 0,
    tarifa_id        INTEGER NULL,
    puntos_basicos   INTEGER NULL,
    base_centavos    INTEGER NOT NULL,
    recargo_centavos INTEGER NOT NULL DEFAULT 0,
    neto_centavos    INTEGER NULL,
    origen           TEXT    NOT NULL CHECK (origen IN ('respuesta', 'reconfirmacion')),
    registrada_por   TEXT    NOT NULL,
    registrada_en    TEXT    NOT NULL
)""", 'CREATE INDEX ix_ofertas_cita ON remuneracion_ofertas (cita_id, profesional_id)']


def _conciliaciones(m):
    return [f"""CREATE TABLE cita_conciliaciones (
    id             {pk(m)},
    cita_id        INTEGER NOT NULL UNIQUE REFERENCES citas(id),
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    puntos_basicos INTEGER NULL CHECK (puntos_basicos IS NULL OR (puntos_basicos >= 0 AND puntos_basicos <= 10000)),
    tarifa_id      INTEGER NULL,
    motivo         TEXT    NOT NULL,
    evidencia      TEXT    NOT NULL,
    conciliado_por TEXT    NOT NULL,
    conciliado_en  TEXT    NOT NULL
)"""]


def _excepciones(m):
    return [f"""CREATE TABLE beneficio_excepciones (
    id          {pk(m)},
    cita_id     INTEGER NOT NULL REFERENCES citas(id),
    cupon       TEXT    NOT NULL,
    motivo_regla TEXT   NOT NULL,
    motivo      TEXT    NOT NULL,
    usuario     TEXT    NOT NULL,
    creada_en   TEXT    NOT NULL
)"""]


def _costes(m):
    return [f"""CREATE TABLE cita_costes (
    id         {pk(m)},
    cita_id    INTEGER NOT NULL REFERENCES citas(id),
    concepto   TEXT    NOT NULL CHECK (concepto IN ('traslado', 'insumos', 'otro')),
    centavos   INTEGER NOT NULL CHECK (centavos >= 0),
    nota       TEXT    NOT NULL DEFAULT '',
    registrado_por TEXT NOT NULL,
    registrado_en  TEXT NOT NULL
)""", 'CREATE INDEX ix_costes_cita ON cita_costes (cita_id)']


IDX_PROVISIONAL = ("CREATE UNIQUE INDEX ux_retencion_activa ON agenda_retenciones (cita_id) "
                   "WHERE estado = 'activa' AND tipo = 'provisional'")
IDX_CANDIDATO = ("CREATE UNIQUE INDEX ux_retencion_candidato ON agenda_retenciones (cita_id) "
                 "WHERE estado = 'activa' AND tipo = 'candidato'")


def _subida(conn, motor):
    conn.execute("ALTER TABLE agenda_retenciones ADD COLUMN tipo TEXT NOT NULL DEFAULT 'provisional' "
                 "CHECK (tipo IN ('provisional', 'candidato'))")
    conn.execute('DROP INDEX ux_retencion_activa')
    conn.execute(IDX_PROVISIONAL)
    conn.execute(IDX_CANDIDATO)
    if motor == 'postgres':
        conn.execute('ALTER TABLE cliente_decisiones DROP CONSTRAINT IF EXISTS ux_decision_condiciones')  # nombre de 0017
        n = _restriccion_pg(conn, ('propuesta_id', 'condiciones'))
        if n:
            conn.execute(f'ALTER TABLE cliente_decisiones DROP CONSTRAINT {n}')
        conn.execute('ALTER TABLE cliente_decisiones ADD CONSTRAINT ux_decision_revision '
                     'UNIQUE (propuesta_id, revision, condiciones)')
        return
    _reconstruir_decisiones(conn, motor, 'UNIQUE (propuesta_id, revision, condiciones)')


def _reconstruir_decisiones(conn, motor, unica):
    cols = COLS + ', condiciones, revision'
    conn.execute(SQL_DECISIONES.format(t='cliente_decisiones_n', pk=pk(motor), extra=(
        "condiciones TEXT NOT NULL DEFAULT '',\n    revision INTEGER NOT NULL DEFAULT 0,\n    " + unica)))
    conn.execute(f'INSERT INTO cliente_decisiones_n ({cols}) SELECT {cols} FROM cliente_decisiones')
    conn.execute('DROP TABLE cliente_decisiones')
    conn.execute('ALTER TABLE cliente_decisiones_n RENAME TO cliente_decisiones')


def _bajada(conn, motor):
    conn.execute('DROP INDEX ux_retencion_candidato')
    conn.execute('DROP INDEX ux_retencion_activa')
    conn.execute("CREATE UNIQUE INDEX ux_retencion_activa ON agenda_retenciones (cita_id) WHERE estado = 'activa'")
    conn.execute('ALTER TABLE agenda_retenciones DROP COLUMN tipo')
    if motor == 'postgres':
        conn.execute('ALTER TABLE cliente_decisiones DROP CONSTRAINT IF EXISTS ux_decision_revision')
        conn.execute('ALTER TABLE cliente_decisiones ADD CONSTRAINT ux_decision_condiciones '
                     'UNIQUE (propuesta_id, condiciones)')
        return
    _reconstruir_decisiones(conn, motor, 'UNIQUE (propuesta_id, condiciones)')


def _ok(conn, motor):
    return 'tipo' in columnas(conn, motor, 'agenda_retenciones')


def _filas(conn, motor):
    """Datos que la reversión destruiría: retenciones de candidato y decisiones que la unicidad anterior rechaza."""
    n = conn.execute("SELECT COUNT(*) FROM agenda_retenciones WHERE tipo = 'candidato'").fetchone()[0]
    n += conn.execute('SELECT COUNT(*) FROM (SELECT propuesta_id, condiciones FROM cliente_decisiones '
                      'GROUP BY propuesta_id, condiciones HAVING COUNT(*) > 1) d').fetchone()[0]
    return n


MIGRACION = Migracion('0019', 'piloto', {
    'remuneracion_ofertas': (('id', 'cita_id', 'propuesta_id', 'profesional_id', 'revision', 'tarifa_id',
                              'puntos_basicos', 'base_centavos', 'recargo_centavos', 'neto_centavos', 'origen',
                              'registrada_por', 'registrada_en'), _ofertas),
    'cita_conciliaciones': (('id', 'cita_id', 'profesional_id', 'puntos_basicos', 'tarifa_id', 'motivo', 'evidencia',
                             'conciliado_por', 'conciliado_en'), _conciliaciones),
    'beneficio_excepciones': (('id', 'cita_id', 'cupon', 'motivo_regla', 'motivo', 'usuario', 'creada_en'),
                              _excepciones),
    'cita_costes': (('id', 'cita_id', 'concepto', 'centavos', 'nota', 'registrado_por', 'registrado_en'), _costes),
}, requiere=('0012', '0017', '0018'), extra_subida=_subida, extra_bajada=_bajada, extra_ok=_ok, extra_filas=_filas)

exportar(MIGRACION, globals())
