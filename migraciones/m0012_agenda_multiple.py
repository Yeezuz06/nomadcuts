"""
Migración 0012: varias agendas (documento maestro · O4).

  agenda_modo          una fila: 'global' (una sola agenda, la de siempre, con el índice único de franjas) o
                       'multiple' (misma hora para personas distintas). Nace en 'global': aplicar la migración NO
                       cambia el comportamiento. El paso a 'multiple' y la vuelta a 'global' los hace
                       `agenda_modos.cambiar_modo`, que se niega a volver si hay citas simultáneas activas.
  agenda_retenciones   reserva PROVISIONAL de capacidad de un profesional para una cita aún sin responsable
                       (p. ej. «Primera opción disponible» en la web). Se convierte al asignar, se libera al
                       rechazar o reasignar a otra persona y caduca a las RETENCION_HORAS.

· Requiere 0005 y 0011. revertir() se niega en modo 'multiple' o si hay retenciones registradas.
"""

from migraciones._base import Migracion, columnas, exportar, pk


def _modo(m):
    return ["""CREATE TABLE agenda_modo (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    modo         TEXT    NOT NULL CHECK (modo IN ('global', 'multiple')),
    cambiado_por TEXT    NOT NULL,
    cambiado_en  TEXT    NOT NULL
)"""]


def _retenciones(m):
    return [f"""CREATE TABLE agenda_retenciones (
    id             {pk(m)},
    cita_id        INTEGER NOT NULL REFERENCES citas(id),
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    estado         TEXT    NOT NULL CHECK (estado IN ('activa', 'convertida', 'liberada', 'caducada')),
    motivo_orden   TEXT    NOT NULL DEFAULT '',
    expira_en      TEXT    NOT NULL,
    creada_por     TEXT    NOT NULL,
    creada_en      TEXT    NOT NULL,
    resuelta_en    TEXT    NULL
)""", "CREATE UNIQUE INDEX ux_retencion_activa ON agenda_retenciones (cita_id) WHERE estado = 'activa'",
            'CREATE INDEX ix_retenciones_prof ON agenda_retenciones (profesional_id, estado)']


INDICE_CARRIL = 'ux_citas_carril_activa'
CONDICION = "estado <> 'rechazada' AND hora <> '00:00'"


def _subida(conn, motor):
    # carril = profesional que ocupa la franja en modo 'multiple' (0 = sin persona: cita heredada o sin asignar).
    # En modo 'global' siempre vale 0 y el índice equivale al de 0001; en 'multiple' protege en la base que una
    # misma persona no tenga dos citas que empiecen a la vez (los solapes parciales se serializan y validan).
    conn.execute('ALTER TABLE citas ADD COLUMN carril INTEGER NOT NULL DEFAULT 0')
    conn.execute(f'CREATE UNIQUE INDEX {INDICE_CARRIL} ON citas (fecha, hora, carril) WHERE {CONDICION}')
    conn.execute("INSERT INTO agenda_modo (id, modo, cambiado_por, cambiado_en) VALUES (1, 'global', 'migracion', "
                 "'0012')")


def _bajada(conn, motor):
    conn.execute(f'DROP INDEX IF EXISTS {INDICE_CARRIL}')
    conn.execute('ALTER TABLE citas DROP COLUMN carril')


def _ok(conn, motor):
    return 'carril' in columnas(conn, motor, 'citas')


def _filas(conn, motor):
    f = conn.execute('SELECT modo FROM agenda_modo WHERE id=1').fetchone() if columnas(conn, motor, 'agenda_modo') else None
    n = 1 if f and f[0] != 'global' else 0
    return n + conn.execute('SELECT COUNT(*) FROM citas WHERE carril <> 0').fetchone()[0]


MIGRACION = Migracion('0012', 'agenda_multiple', {
    'agenda_modo': ({'id', 'modo', 'cambiado_por', 'cambiado_en'}, _modo),
    'agenda_retenciones': ({'id', 'cita_id', 'profesional_id', 'estado', 'motivo_orden', 'expira_en', 'creada_por',
                            'creada_en', 'resuelta_en'}, _retenciones),
}, requiere=('0005', '0011'), extra_subida=_subida, extra_bajada=_bajada, extra_ok=_ok, extra_filas=_filas,
    semilla=('agenda_modo',))
exportar(MIGRACION, globals())
