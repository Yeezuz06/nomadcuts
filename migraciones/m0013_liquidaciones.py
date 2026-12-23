"""
Migración 0013: comisiones y liquidaciones SIMULADAS por profesional (documento maestro · N1).

  comision_tarifas      porcentaje en puntos básicos (2000 = 20 %), con alcance (profesional y/o servicio o general),
                        vigencia y versión. Precedencia: profesional+servicio > profesional > servicio > general;
                        dentro de cada nivel, la de vigencia más reciente que cubra la fecha de la cita.
                        NO se siembra ninguna tarifa: la de 20 % es un valor de demostración que crea la demo.
  liquidaciones         borrador → revisión → cierre simulado (o anulada). Versión para escrituras condicionales.
  liquidacion_lineas    una por cita completada; guarda la base, la tarifa aplicada, la comisión, lo recibido por
                        cada parte y el saldo. Una cita solo puede estar en UNA liquidación no anulada.
  liquidacion_ajustes   ajustes con motivo (positivo = NomadCuts debe más al profesional).

· Todo en centavos (USD). Ninguna transferencia real: el cierre registra lo que habría ocurrido.
· Requiere 0003 y 0005. revertir() se niega si hay registros.
"""

from migraciones._base import Migracion, exportar, pk


def _tarifas(m):
    return [f"""CREATE TABLE comision_tarifas (
    id             {pk(m)},
    profesional_id INTEGER NULL REFERENCES profesionales(id),
    servicio       TEXT    NULL,
    puntos_basicos INTEGER NOT NULL CHECK (puntos_basicos BETWEEN 0 AND 10000),
    vigente_desde  TEXT    NOT NULL,
    vigente_hasta  TEXT    NULL,
    version        INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    motivo         TEXT    NOT NULL,
    creada_por     TEXT    NOT NULL,
    creada_en      TEXT    NOT NULL,
    CHECK (vigente_hasta IS NULL OR vigente_desde <= vigente_hasta)
)"""]


def _liquidaciones(m):
    return [f"""CREATE TABLE liquidaciones (
    id                    {pk(m)},
    profesional_id        INTEGER NOT NULL REFERENCES profesionales(id),
    periodo_desde         TEXT    NOT NULL,
    periodo_hasta         TEXT    NOT NULL,
    estado                TEXT    NOT NULL CHECK (estado IN ('borrador', 'revision', 'cerrada', 'anulada')),
    version               INTEGER NOT NULL DEFAULT 1,
    servicio_centavos     INTEGER NOT NULL DEFAULT 0,
    comision_centavos     INTEGER NOT NULL DEFAULT 0,
    recibido_plataforma   INTEGER NOT NULL DEFAULT 0,
    recibido_profesional  INTEGER NOT NULL DEFAULT 0,
    ajustes_centavos      INTEGER NOT NULL DEFAULT 0,
    saldo_centavos        INTEGER NOT NULL DEFAULT 0,
    nota                  TEXT    NOT NULL DEFAULT '',
    creada_por            TEXT    NOT NULL,
    creada_en             TEXT    NOT NULL,
    revisada_por          TEXT    NULL,
    revisada_en           TEXT    NULL,
    cerrada_por           TEXT    NULL,
    cerrada_en            TEXT    NULL,
    CHECK (periodo_desde <= periodo_hasta)
)"""]


def _lineas(m):
    return [f"""CREATE TABLE liquidacion_lineas (
    id                   {pk(m)},
    liquidacion_id       INTEGER NOT NULL REFERENCES liquidaciones(id),
    cita_id              INTEGER NOT NULL REFERENCES citas(id),
    vigente              INTEGER NOT NULL DEFAULT 1 CHECK (vigente IN (0, 1)),
    base_centavos        INTEGER NOT NULL,
    tarifa_id            INTEGER NULL REFERENCES comision_tarifas(id),
    puntos_basicos       INTEGER NOT NULL,
    comision_centavos    INTEGER NOT NULL,
    neto_profesional     INTEGER NOT NULL,
    recibido_plataforma  INTEGER NOT NULL,
    recibido_profesional INTEGER NOT NULL,
    saldo_centavos       INTEGER NOT NULL,
    huella               TEXT    NOT NULL
)""", 'CREATE UNIQUE INDEX ux_liquidacion_cita_vigente ON liquidacion_lineas (cita_id) WHERE vigente = 1']


def _ajustes(m):
    return [f"""CREATE TABLE liquidacion_ajustes (
    id             {pk(m)},
    liquidacion_id INTEGER NOT NULL REFERENCES liquidaciones(id),
    monto_centavos INTEGER NOT NULL CHECK (monto_centavos <> 0),
    motivo         TEXT    NOT NULL,
    cita_id        INTEGER NULL REFERENCES citas(id),
    creada_por     TEXT    NOT NULL,
    creada_en      TEXT    NOT NULL
)"""]


MIGRACION = Migracion('0013', 'liquidaciones', {
    'comision_tarifas': ({'id', 'profesional_id', 'servicio', 'puntos_basicos', 'vigente_desde', 'vigente_hasta',
                          'version', 'motivo', 'creada_por', 'creada_en'}, _tarifas),
    'liquidaciones': ({'id', 'profesional_id', 'periodo_desde', 'periodo_hasta', 'estado', 'version',
                       'servicio_centavos', 'comision_centavos', 'recibido_plataforma', 'recibido_profesional',
                       'ajustes_centavos', 'saldo_centavos', 'nota', 'creada_por', 'creada_en', 'revisada_por',
                       'revisada_en', 'cerrada_por', 'cerrada_en'}, _liquidaciones),
    'liquidacion_lineas': ({'id', 'liquidacion_id', 'cita_id', 'vigente', 'base_centavos', 'tarifa_id',
                            'puntos_basicos', 'comision_centavos', 'neto_profesional', 'recibido_plataforma',
                            'recibido_profesional', 'saldo_centavos', 'huella'}, _lineas),
    'liquidacion_ajustes': ({'id', 'liquidacion_id', 'monto_centavos', 'motivo', 'cita_id', 'creada_por',
                             'creada_en'}, _ajustes),
}, requiere=('0003', '0005'))
exportar(MIGRACION, globals())
