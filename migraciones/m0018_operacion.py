"""
Migración 0018: operación y calidad (auditoría de la entrega integral · prioridad 2).

  profesional_evaluaciones  hoja de evaluación de calidad: herramientas, higiene, presentación, puntualidad,
                            servicios habilitados, evidencia, vigencia y revisor. Un resultado «pausa» pausa al
                            profesional (deja de recibir propuestas nuevas); nada se infiere de datos antiguos.
  cita_cancelaciones          cancelaciones e inasistencias POR PARTE (cliente, profesional o plataforma), motivo,
                            quién avisó y el destino del anticipo, que siempre empieza «en revisión» humana. No mueve
                            dinero: un reembolso se registra aparte, a mano, en pagos.
  demanda_perdida           intentos de reserva que no encontraron hueco: día, hora, zona y motivo. Sin datos del
                            cliente (sirve para capacidad y demanda perdida por zona/hora/traslado).

Solo tablas nuevas. Requiere 0011 (zonas) y 0003 (pagos). revertir() se niega si hay datos.
"""

from migraciones._base import Migracion, exportar, pk


def _evaluaciones(m):
    return [f"""CREATE TABLE profesional_evaluaciones (
    id             {pk(m)},
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    herramientas   INTEGER NOT NULL CHECK (herramientas IN (0, 1)),
    higiene        INTEGER NOT NULL CHECK (higiene IN (0, 1)),
    presentacion   INTEGER NOT NULL CHECK (presentacion IN (0, 1)),
    puntualidad    INTEGER NOT NULL CHECK (puntualidad IN (0, 1)),
    servicios      TEXT    NOT NULL DEFAULT '',
    evidencia      TEXT    NOT NULL,
    resultado      TEXT    NOT NULL CHECK (resultado IN ('apto', 'mejorar', 'pausa')),
    vigente_hasta  TEXT    NOT NULL,
    notas          TEXT    NOT NULL DEFAULT '',
    revisor        TEXT    NOT NULL,
    creada_en      TEXT    NOT NULL
)"""]


def _incidencias(m):
    return [f"""CREATE TABLE cita_cancelaciones (
    id               {pk(m)},
    cita_id          INTEGER NOT NULL UNIQUE REFERENCES citas(id),
    tipo             TEXT    NOT NULL CHECK (tipo IN ('cancelacion', 'no_asistio')),
    parte            TEXT    NOT NULL CHECK (parte IN ('cliente', 'profesional', 'plataforma')),
    motivo           TEXT    NOT NULL,
    aviso_por        TEXT    NOT NULL,
    destino_anticipo TEXT    NOT NULL DEFAULT 'en_revision'
                     CHECK (destino_anticipo IN ('en_revision', 'sin_anticipo', 'reembolso', 'credito', 'retenido')),
    resolucion       TEXT    NOT NULL DEFAULT '',
    revisado_por     TEXT    NULL,
    revisado_en      TEXT    NULL,
    registrado_por   TEXT    NOT NULL,
    registrado_en    TEXT    NOT NULL
)"""]


def _demanda(m):
    return [f"""CREATE TABLE demanda_perdida (
    id        {pk(m)},
    dia       TEXT    NOT NULL,
    hora      TEXT    NOT NULL,
    zona_id   INTEGER NULL,
    servicio  TEXT    NOT NULL DEFAULT '',
    motivo    TEXT    NOT NULL,
    canal     TEXT    NOT NULL DEFAULT 'web',
    creado_en TEXT    NOT NULL
)"""]


MIGRACION = Migracion('0018', 'operacion', {
    'profesional_evaluaciones': (('id', 'profesional_id', 'herramientas', 'higiene', 'presentacion', 'puntualidad',
                                  'servicios', 'evidencia', 'resultado', 'vigente_hasta', 'notas', 'revisor',
                                  'creada_en'), _evaluaciones),
    'cita_cancelaciones': (('id', 'cita_id', 'tipo', 'parte', 'motivo', 'aviso_por', 'destino_anticipo', 'resolucion',
                          'revisado_por', 'revisado_en', 'registrado_por', 'registrado_en'), _incidencias),
    'demanda_perdida': (('id', 'dia', 'hora', 'zona_id', 'servicio', 'motivo', 'canal', 'creado_en'), _demanda),
}, requiere=('0003', '0011'))

exportar(MIGRACION, globals())
