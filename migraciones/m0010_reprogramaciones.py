"""
Migración 0010: reprogramaciones (documento maestro · O2).

  cita_reprogramaciones  historial de cambios de fecha y hora de una cita (MISMO id de cita). Distingue la
                         SOLICITUD del cliente (estado 'solicitada', no mueve la franja) del cambio CONFIRMADO por
                         el administrador ('aplicada'). También guarda las solicitudes rechazadas o retiradas.
                         Conserva antes y después, motivo, origen, actor y momento.

· Independiente de las migraciones del piloto de profesionales (también vale con el portal apagado).
· No modifica citas, pagos ni datos anteriores. revertir() se niega si hay registros.
"""

from migraciones._base import Migracion, exportar, pk


def _sql(motor):
    return [f"""CREATE TABLE cita_reprogramaciones (
    id           {pk(motor)},
    cita_id      INTEGER NOT NULL REFERENCES citas(id),
    estado       TEXT    NOT NULL CHECK (estado IN ('solicitada', 'aplicada', 'rechazada', 'retirada')),
    origen       TEXT    NOT NULL CHECK (origen IN ('administrador', 'cliente', 'profesional')),
    fecha_antes  TEXT    NOT NULL,
    hora_antes   TEXT    NOT NULL,
    fecha_nueva  TEXT    NOT NULL,
    hora_nueva   TEXT    NOT NULL,
    motivo       TEXT    NOT NULL,
    solicitud_id INTEGER NULL REFERENCES cita_reprogramaciones(id),
    resolucion   TEXT    NOT NULL DEFAULT '',
    actor        TEXT    NOT NULL,
    registrada_en TEXT   NOT NULL,
    resuelta_en  TEXT    NULL,
    resuelta_por TEXT    NULL
)""", 'CREATE INDEX ix_reprogramaciones_cita ON cita_reprogramaciones (cita_id, id)']


MIGRACION = Migracion('0010', 'reprogramaciones', {
    'cita_reprogramaciones': ({'id', 'cita_id', 'estado', 'origen', 'fecha_antes', 'hora_antes', 'fecha_nueva',
                               'hora_nueva', 'motivo', 'solicitud_id', 'resolucion', 'actor', 'registrada_en',
                               'resuelta_en', 'resuelta_por'}, _sql)})
exportar(MIGRACION, globals())
