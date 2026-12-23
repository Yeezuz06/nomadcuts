"""
Migración 0014: estándar de servicio, incidencias, soporte y reseñas verificadas (documento maestro · N2).

  cita_hitos            «En camino» y «Llegué» del profesional (momento real, para medir retrasos).
  cita_checklist        lista de verificación antes y después del servicio (ítems configurables en servicio.py).
  cita_cierres          el profesional SOLICITA el cierre; Jesús lo VALIDA (la cita pasa a completada) o lo rechaza.
  cita_incidencias      retrasos, relevos, cancelaciones tipificadas y otras incidencias, con actor y momento.
  casos_soporte         casos abiertos por una cita; los que afectan dinero bloquean la liquidación hasta resolverse.
  resenas_verificadas   como máximo UNA por cita completada; moderación antes de publicarse.

· No modifica las tablas `resenas` ni `citas`. Requiere 0005. revertir() se niega si hay registros.
"""

from migraciones._base import Migracion, exportar, pk


def _hitos(m):
    return [f"""CREATE TABLE cita_hitos (
    id        {pk(m)},
    cita_id   INTEGER NOT NULL REFERENCES citas(id),
    hito      TEXT    NOT NULL CHECK (hito IN ('en_camino', 'llegue')),
    actor     TEXT    NOT NULL,
    en        TEXT    NOT NULL,
    UNIQUE (cita_id, hito)
)"""]


def _checklist(m):
    return [f"""CREATE TABLE cita_checklist (
    id        {pk(m)},
    cita_id   INTEGER NOT NULL REFERENCES citas(id),
    momento   TEXT    NOT NULL CHECK (momento IN ('antes', 'despues')),
    item      TEXT    NOT NULL,
    actor     TEXT    NOT NULL,
    en        TEXT    NOT NULL,
    UNIQUE (cita_id, momento, item)
)"""]


def _cierres(m):
    return [f"""CREATE TABLE cita_cierres (
    id             {pk(m)},
    cita_id        INTEGER NOT NULL REFERENCES citas(id),
    estado         TEXT    NOT NULL CHECK (estado IN ('solicitado', 'validado', 'rechazado')),
    solicitado_por TEXT    NOT NULL,
    solicitado_en  TEXT    NOT NULL,
    nota           TEXT    NOT NULL DEFAULT '',
    resuelto_por   TEXT    NULL,
    resuelto_en    TEXT    NULL,
    motivo         TEXT    NOT NULL DEFAULT ''
)""", "CREATE UNIQUE INDEX ux_cierre_abierto ON cita_cierres (cita_id) WHERE estado = 'solicitado'"]


def _incidencias(m):
    return [f"""CREATE TABLE cita_incidencias (
    id        {pk(m)},
    cita_id   INTEGER NOT NULL REFERENCES citas(id),
    tipo      TEXT    NOT NULL CHECK (tipo IN ('retraso', 'relevo', 'cancelacion_cliente', 'cancelacion_profesional',
                                               'cancelacion_nomadcuts', 'no_asistio', 'otro')),
    minutos   INTEGER NULL CHECK (minutos IS NULL OR minutos >= 0),
    detalle   TEXT    NOT NULL DEFAULT '',
    actor     TEXT    NOT NULL,
    en        TEXT    NOT NULL
)"""]


def _soporte(m):
    return [f"""CREATE TABLE casos_soporte (
    id                  {pk(m)},
    cita_id             INTEGER NOT NULL REFERENCES citas(id),
    tipo                TEXT    NOT NULL CHECK (tipo IN ('calidad', 'pago', 'conducta', 'danos', 'otro')),
    estado              TEXT    NOT NULL CHECK (estado IN ('abierto', 'en_revision', 'resuelto')),
    bloquea_liquidacion INTEGER NOT NULL DEFAULT 1 CHECK (bloquea_liquidacion IN (0, 1)),
    descripcion         TEXT    NOT NULL,
    resolucion          TEXT    NOT NULL DEFAULT '',
    abierto_por         TEXT    NOT NULL,
    abierto_en          TEXT    NOT NULL,
    resuelto_por        TEXT    NULL,
    resuelto_en         TEXT    NULL
)"""]


def _resenas(m):
    return [f"""CREATE TABLE resenas_verificadas (
    id          {pk(m)},
    cita_id     INTEGER NOT NULL UNIQUE REFERENCES citas(id),
    estrellas   INTEGER NOT NULL CHECK (estrellas BETWEEN 1 AND 5),
    comentario  TEXT    NOT NULL DEFAULT '',
    nombre_publico TEXT NOT NULL DEFAULT '',
    estado      TEXT    NOT NULL CHECK (estado IN ('pendiente', 'publicada', 'rechazada')),
    origen      TEXT    NOT NULL CHECK (origen IN ('enlace', 'administrador')),
    creada_en   TEXT    NOT NULL,
    moderada_por TEXT   NULL,
    moderada_en TEXT    NULL,
    motivo      TEXT    NOT NULL DEFAULT ''
)"""]


MIGRACION = Migracion('0014', 'servicio', {
    'cita_hitos': ({'id', 'cita_id', 'hito', 'actor', 'en'}, _hitos),
    'cita_checklist': ({'id', 'cita_id', 'momento', 'item', 'actor', 'en'}, _checklist),
    'cita_cierres': ({'id', 'cita_id', 'estado', 'solicitado_por', 'solicitado_en', 'nota', 'resuelto_por',
                      'resuelto_en', 'motivo'}, _cierres),
    'cita_incidencias': ({'id', 'cita_id', 'tipo', 'minutos', 'detalle', 'actor', 'en'}, _incidencias),
    'casos_soporte': ({'id', 'cita_id', 'tipo', 'estado', 'bloquea_liquidacion', 'descripcion', 'resolucion',
                       'abierto_por', 'abierto_en', 'resuelto_por', 'resuelto_en'}, _soporte),
    'resenas_verificadas': ({'id', 'cita_id', 'estrellas', 'comentario', 'nombre_publico', 'estado', 'origen',
                             'creada_en', 'moderada_por', 'moderada_en', 'motivo'}, _resenas),
}, requiere=('0005',))
exportar(MIGRACION, globals())
