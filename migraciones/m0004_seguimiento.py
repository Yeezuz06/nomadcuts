"""
Migración 0004: seguimiento y regreso de clientes (fase 01D).

Crea, EN ESTE ORDEN:
  1. contacto_preferencias   una fila por teléfono normalizado: autorización de mensajes de seguimiento
                             ('' = no consta, 'acepta', 'no_contactar') y posposición vigente.
                             No se rellena al migrar: ninguna autorización se infiere de reservas.
  2. seguimientos            un contacto de recuperación por cliente y ciclo de visita (ciclo = fecha de
                             la última visita completada). Solo se crea al pulsar «Ya envié el mensaje».
                             El texto del mensaje NO se guarda (solo lo necesario: quién, cuándo, resultado).
  3. seguimiento_eventos     bitácora inmutable: posponer, no contactar, revertir, envío, anulación con
                             motivo, respuesta, vinculación de cita.

Índices únicos parciales (SQLite ≥ 3.8 y Postgres):
  · ux_seguimiento_ciclo  (tel, ciclo) WHERE estado='enviado' → un envío por ciclo aunque haya doble clic,
    dos pestañas o reintentos simultáneos. Un envío anulado (corrección) libera el ciclo.
  · ux_seguimiento_cita   (cita_id) WHERE cita_id IS NOT NULL AND estado='enviado' → una cita no se
    atribuye a dos contactos.

· Atómica e idempotente, como 0003. Si hay tablas a medias o distintas se niega (MigracionBloqueada).
· Reversible SIN perder historial: revertir() se niega si existe cualquier seguimiento, preferencia o
  evento. No hay opción para forzarlo.
· PREPARADA, NO EJECUTADA: la app no la llama; sin ella el panel sigue operativo (modo solo lectura).
"""

from datetime import datetime, timedelta, timezone

VERSION = '0004'
NOMBRE = 'seguimiento'
MOTORES = ('sqlite', 'postgres')
TABLAS = ('contacto_preferencias', 'seguimientos', 'seguimiento_eventos')
PANAMA = timezone(timedelta(hours=-5))

COLUMNAS = {
    'contacto_preferencias': {'tel', 'autorizacion', 'pospuesto_hasta', 'actualizado_por', 'actualizado_en'},
    'seguimientos': {'id', 'tel', 'ciclo', 'estado', 'canal', 'clave_idempotencia', 'enviado_en', 'enviado_por',
                     'respuesta_en', 'respuesta_por', 'cita_id', 'vinculo', 'anulado_en', 'anulado_por',
                     'motivo_anulacion'},
    'seguimiento_eventos': {'id', 'tel', 'seguimiento_id', 'accion', 'detalle', 'usuario', 'creado_en'},
}
ACCIONES = ('autorizacion', 'posponer', 'quitar_posposicion', 'no_contactar', 'permitir_contacto',
            'enviado', 'anulado', 'respuesta', 'vinculo', 'desvinculo')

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
        """CREATE TABLE contacto_preferencias (
    tel             TEXT PRIMARY KEY,
    autorizacion    TEXT NOT NULL DEFAULT '' CHECK (autorizacion IN ('', 'acepta', 'no_contactar')),
    pospuesto_hasta TEXT NULL,
    actualizado_por TEXT NOT NULL,
    actualizado_en  TEXT NOT NULL
)""",
        f"""CREATE TABLE seguimientos (
    id                 {pk},
    tel                TEXT    NOT NULL,
    ciclo              TEXT    NOT NULL,
    estado             TEXT    NOT NULL CHECK (estado IN ('enviado', 'anulado')),
    canal              TEXT    NOT NULL DEFAULT 'whatsapp' CHECK (canal = 'whatsapp'),
    clave_idempotencia TEXT    NOT NULL,
    enviado_en         TEXT    NOT NULL,
    enviado_por        TEXT    NOT NULL,
    respuesta_en       TEXT    NULL,
    respuesta_por      TEXT    NULL,
    cita_id            INTEGER NULL REFERENCES citas(id),
    vinculo            TEXT    NULL CHECK (vinculo IS NULL OR vinculo = 'manual'),
    anulado_en         TEXT    NULL,
    anulado_por        TEXT    NULL,
    motivo_anulacion   TEXT    NOT NULL DEFAULT '',
    CHECK (estado <> 'anulado' OR (anulado_en IS NOT NULL AND trim(motivo_anulacion) <> '')),
    CHECK ((cita_id IS NULL) = (vinculo IS NULL))
)""",
        "CREATE UNIQUE INDEX ux_seguimiento_idempotencia ON seguimientos (clave_idempotencia)",
        "CREATE UNIQUE INDEX ux_seguimiento_ciclo ON seguimientos (tel, ciclo) WHERE estado = 'enviado'",
        "CREATE UNIQUE INDEX ux_seguimiento_cita ON seguimientos (cita_id) "
        "WHERE cita_id IS NOT NULL AND estado = 'enviado'",
        "CREATE INDEX ix_seguimiento_enviado ON seguimientos (enviado_en)",
        f"""CREATE TABLE seguimiento_eventos (
    id             {pk},
    tel            TEXT    NOT NULL,
    seguimiento_id INTEGER NULL REFERENCES seguimientos(id),
    accion         TEXT    NOT NULL CHECK (accion IN ({acciones})),
    detalle        TEXT    NOT NULL DEFAULT '',
    usuario        TEXT    NOT NULL,
    creado_en      TEXT    NOT NULL
)""",
        "CREATE INDEX ix_seguimiento_eventos_tel ON seguimiento_eventos (tel)",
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
        raise MigracionBloqueada('ya existen tablas de seguimiento (' + ', '.join(estado['existentes']) + ') '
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
        raise MigracionBloqueada(f"hay {estado['filas']} registros de seguimiento (contactos, preferencias o "
                                 'historial): no se eliminan. Revertir no es posible.')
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
