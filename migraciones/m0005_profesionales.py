"""
Migración 0005: primer profesional invitado (fase 02A).

Crea, EN ESTE ORDEN:
  1. profesionales           perfil interno: titular o invitado, estado (evaluación, habilitado, pausado),
                             especialidad, servicios habilitados (nombres del catálogo existente, sin precios),
                             zonas declaradas y contacto interno opcional. Sin fotos ni documentos.
  2. profesional_revisiones  constancia interna de la revisión previa a habilitar a un invitado (trabajo de
                             muestra, herramientas e higiene, acuerdo de puntualidad), con responsable y fecha.
  3. cita_responsables       UNA fila por cita con responsable explícito (clave primaria = cita_id → nunca
                             dos responsables). `version` permite actualizaciones condicionales.
  4. propuestas              propuestas de una cita a un profesional y su respuesta (registrada por el
                             administrador). Índice único parcial: una sola propuesta PENDIENTE por cita.
  5. asignacion_eventos      historial inmutable: alta, edición, revisión, habilitar, pausar, asumir,
                             proponer, aceptar, rechazar, retirar, reasignar, sin efecto.

· NO rellena nada: ninguna asignación histórica se inventa y no se crean perfiles de demostración.
  Las citas cerradas sin responsable se muestran como «Sin dato histórico».
· No toca citas, pagos (pagos.profesional_id de 0003 sigue como está) ni la agenda global.
· Atómica e idempotente, como 0003/0004. Si hay tablas a medias o distintas se niega (MigracionBloqueada).
· Reversible SIN perder historial: revertir() se niega si existe cualquier fila. No hay opción para forzarlo.
· PREPARADA, NO EJECUTADA: la app no la llama; sin ella el panel funciona como antes.
"""

from datetime import datetime, timedelta, timezone

VERSION = '0005'
NOMBRE = 'profesionales'
MOTORES = ('sqlite', 'postgres')
TABLAS = ('profesionales', 'profesional_revisiones', 'cita_responsables', 'propuestas', 'asignacion_eventos')
PANAMA = timezone(timedelta(hours=-5))

COLUMNAS = {
    'profesionales': {'id', 'nombre', 'rol', 'estado', 'especialidad', 'servicios', 'zonas', 'contacto', 'version',
                      'creado_en', 'creado_por', 'actualizado_en', 'actualizado_por'},
    'profesional_revisiones': {'id', 'profesional_id', 'muestra', 'higiene', 'puntualidad', 'notas',
                               'revisado_por', 'revisado_en'},
    'cita_responsables': {'cita_id', 'profesional_id', 'version', 'desde', 'por'},
    'propuestas': {'id', 'cita_id', 'profesional_id', 'estado', 'zona', 'motivo', 'detalle', 'revision_servicio',
                   'zona_validada', 'clave_idempotencia', 'creada_en', 'creada_por', 'respondida_en',
                   'respondida_por'},
    'asignacion_eventos': {'id', 'cita_id', 'profesional_id', 'propuesta_id', 'anterior_id', 'accion', 'motivo',
                           'detalle', 'usuario', 'creado_en'},
}
ACCIONES = ('alta', 'edicion', 'revision', 'habilitar', 'pausar', 'asumir', 'proponer', 'aceptar', 'rechazar',
            'retirar', 'reasignar', 'sin_efecto')

SQL_TABLA_VERSIONES = ('CREATE TABLE IF NOT EXISTS schema_migraciones ('
                       'version TEXT PRIMARY KEY, nombre TEXT NOT NULL, '
                       'aplicada_en TEXT DEFAULT CURRENT_TIMESTAMP)')


class MigracionBloqueada(Exception):
    """El estado actual impide continuar; requiere decisión humana."""


def _motor(motor):
    if motor not in MOTORES:
        raise ValueError(f'motor desconocido: {motor}')
    return motor


def sql_subida(motor):
    _motor(motor)
    pk = 'BIGSERIAL PRIMARY KEY' if motor == 'postgres' else 'INTEGER PRIMARY KEY AUTOINCREMENT'
    acciones = ', '.join(f"'{a}'" for a in ACCIONES)
    return [
        f"""CREATE TABLE profesionales (
    id              {pk},
    nombre          TEXT    NOT NULL CHECK (length(trim(nombre)) >= 2),
    rol             TEXT    NOT NULL CHECK (rol IN ('titular', 'invitado')),
    estado          TEXT    NOT NULL CHECK (estado IN ('evaluacion', 'habilitado', 'pausado')),
    especialidad    TEXT    NOT NULL DEFAULT '',
    servicios       TEXT    NOT NULL DEFAULT '',
    zonas           TEXT    NOT NULL DEFAULT '',
    contacto        TEXT    NOT NULL DEFAULT '',
    version         INTEGER NOT NULL DEFAULT 1,
    creado_en       TEXT    NOT NULL,
    creado_por      TEXT    NOT NULL,
    actualizado_en  TEXT    NOT NULL,
    actualizado_por TEXT    NOT NULL
)""",
        "CREATE UNIQUE INDEX ux_profesional_titular ON profesionales (rol) WHERE rol = 'titular'",
        f"""CREATE TABLE profesional_revisiones (
    id             {pk},
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    muestra        INTEGER NOT NULL CHECK (muestra IN (0, 1)),
    higiene        INTEGER NOT NULL CHECK (higiene IN (0, 1)),
    puntualidad    INTEGER NOT NULL CHECK (puntualidad IN (0, 1)),
    notas          TEXT    NOT NULL DEFAULT '',
    revisado_por   TEXT    NOT NULL,
    revisado_en    TEXT    NOT NULL
)""",
        """CREATE TABLE cita_responsables (
    cita_id        INTEGER PRIMARY KEY REFERENCES citas(id),
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    version        INTEGER NOT NULL DEFAULT 1,
    desde          TEXT    NOT NULL,
    por            TEXT    NOT NULL
)""",
        f"""CREATE TABLE propuestas (
    id                 {pk},
    cita_id            INTEGER NOT NULL REFERENCES citas(id),
    profesional_id     INTEGER NOT NULL REFERENCES profesionales(id),
    estado             TEXT    NOT NULL CHECK (estado IN ('pendiente', 'aceptada', 'rechazada', 'retirada', 'sin_efecto')),
    zona               TEXT    NOT NULL DEFAULT '',
    motivo             TEXT    NOT NULL DEFAULT '',
    detalle            TEXT    NOT NULL DEFAULT '',
    revision_servicio  TEXT    NOT NULL DEFAULT '',
    zona_validada      INTEGER NOT NULL DEFAULT 0 CHECK (zona_validada IN (0, 1)),
    clave_idempotencia TEXT    NOT NULL,
    creada_en          TEXT    NOT NULL,
    creada_por         TEXT    NOT NULL,
    respondida_en      TEXT    NULL,
    respondida_por     TEXT    NULL,
    CHECK (estado = 'pendiente' OR respondida_en IS NOT NULL),
    CHECK (estado NOT IN ('rechazada', 'retirada', 'sin_efecto') OR trim(motivo) <> ''),
    CHECK (estado <> 'aceptada' OR zona_validada = 1)
)""",
        "CREATE UNIQUE INDEX ux_propuesta_pendiente ON propuestas (cita_id) WHERE estado = 'pendiente'",
        "CREATE UNIQUE INDEX ux_propuesta_clave ON propuestas (clave_idempotencia)",
        "CREATE INDEX ix_propuestas_profesional ON propuestas (profesional_id)",
        f"""CREATE TABLE asignacion_eventos (
    id             {pk},
    cita_id        INTEGER NULL REFERENCES citas(id),
    profesional_id INTEGER NULL REFERENCES profesionales(id),
    propuesta_id   INTEGER NULL REFERENCES propuestas(id),
    anterior_id    INTEGER NULL REFERENCES profesionales(id),
    accion         TEXT    NOT NULL CHECK (accion IN ({acciones})),
    motivo         TEXT    NOT NULL DEFAULT '',
    detalle        TEXT    NOT NULL DEFAULT '',
    usuario        TEXT    NOT NULL,
    creado_en      TEXT    NOT NULL
)""",
        "CREATE INDEX ix_asignacion_eventos_cita ON asignacion_eventos (cita_id)",
        "CREATE INDEX ix_asignacion_eventos_prof ON asignacion_eventos (profesional_id)",
    ]


def sql_bajada(motor):
    _motor(motor)
    return [f'DROP TABLE {t}' for t in reversed(TABLAS)]


def _columnas(conn, motor, tabla):
    if motor == 'postgres':
        filas = conn.execute('SELECT column_name FROM information_schema.columns WHERE table_name = ?',
                             (tabla,)).fetchall()
        return {f[0] for f in filas}
    return {tuple(f)[1] for f in conn.execute(f'PRAGMA table_info({tabla})').fetchall()}


def inspeccionar(conn, motor):
    _motor(motor)
    existentes, problemas, filas = [], [], 0
    for t in TABLAS:
        cols = _columnas(conn, motor, t)
        if cols:
            existentes.append(t)
            if cols != COLUMNAS[t]:
                problemas.append(f'{t}: columnas distintas a las esperadas')
            elif not problemas:
                filas += conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]
    return {'existentes': existentes, 'completa': len(existentes) == len(TABLAS) and not problemas,
            'problemas': problemas, 'filas': filas}


def aplicada(conn):
    try:
        return conn.execute('SELECT 1 FROM schema_migraciones WHERE version=?', (VERSION,)).fetchone() is not None
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return False


def _iniciar(conn, motor):
    conn.commit()
    if motor == 'sqlite':
        conn.execute('BEGIN IMMEDIATE')


def aplicar(conn, motor, ahora=None):
    estado = inspeccionar(conn, motor)
    if estado['completa'] and aplicada(conn):
        return False
    if estado['existentes']:
        raise MigracionBloqueada('ya existen tablas de profesionales (' + ', '.join(estado['existentes']) + ') '
                                 + '; '.join(estado['problemas']) + ' — no se modifican automáticamente')
    momento = (ahora or datetime.now(PANAMA)).isoformat(timespec='seconds')
    _iniciar(conn, motor)
    try:
        for sql in sql_subida(motor):
            conn.execute(sql)
        conn.execute(SQL_TABLA_VERSIONES)
        conn.execute('INSERT INTO schema_migraciones (version, nombre, aplicada_en) VALUES (?, ?, ?)',
                     (VERSION, NOMBRE, momento))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    if not inspeccionar(conn, motor)['completa']:
        raise MigracionBloqueada('las tablas quedaron con una forma inesperada')
    return True


def revertir(conn, motor):
    estado = inspeccionar(conn, motor)
    if estado['problemas']:
        raise MigracionBloqueada('las tablas existentes no son las de esta migración; no se eliminan')
    if estado['filas']:
        raise MigracionBloqueada(f"hay {estado['filas']} registros de profesionales, propuestas o historial: "
                                 'no se eliminan. Revertir no es posible.')
    _iniciar(conn, motor)
    try:
        for t in reversed(TABLAS):
            if t in estado['existentes']:
                conn.execute(f'DROP TABLE {t}')
        conn.execute(SQL_TABLA_VERSIONES)
        conn.execute('DELETE FROM schema_migraciones WHERE version=?', (VERSION,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
