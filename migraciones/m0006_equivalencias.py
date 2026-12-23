"""
Migración 0006: equivalencias de servicios heredados (fase 02B · mantenimiento).

Crea:
  1. asignacion_equivalencias  UNA fila por cita: la equivalencia del catálogo validada por una persona para
                               un servicio heredado, ligada al profesional de la ASIGNACIÓN VIGENTE
                               (profesional_id). Si cambia el responsable, la fila se sustituye en la misma
                               transacción; una fila de otro profesional no acredita nada.

· Requiere 0005 (referencias a citas y profesionales). No modifica 0005 ni rellena nada: las asignaciones
  heredadas anteriores quedan «sin equivalencia acreditada» hasta una validación administrativa explícita.
· Atómica e idempotente; revertir() se niega si hay filas (protege el historial).
· PREPARADA, NO EJECUTADA: la app no la llama.
"""

from datetime import datetime, timedelta, timezone

VERSION = '0006'
NOMBRE = 'equivalencias'
MOTORES = ('sqlite', 'postgres')
TABLAS = ('asignacion_equivalencias',)
PANAMA = timezone(timedelta(hours=-5))
CATALOGO = ('Corte', 'Corte fade', 'Barba', 'Corte y barba')   # = catálogo de profesionales (sin precios)
ORIGENES = ('asignacion', 'propuesta', 'validacion')

COLUMNAS = {
    'asignacion_equivalencias': {'cita_id', 'profesional_id', 'servicio', 'origen', 'propuesta_id',
                                 'validado_por', 'validado_en'},
}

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
    servicios = ', '.join(f"'{s}'" for s in CATALOGO)
    origenes = ', '.join(f"'{o}'" for o in ORIGENES)
    return [
        f"""CREATE TABLE asignacion_equivalencias (
    cita_id        INTEGER PRIMARY KEY REFERENCES citas(id),
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    servicio       TEXT    NOT NULL CHECK (servicio IN ({servicios})),
    origen         TEXT    NOT NULL CHECK (origen IN ({origenes})),
    propuesta_id   INTEGER NULL REFERENCES propuestas(id),
    validado_por   TEXT    NOT NULL,
    validado_en    TEXT    NOT NULL
)""",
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
        raise MigracionBloqueada('ya existen tablas de esta migración (' + ', '.join(estado['existentes']) + ') '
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
        raise MigracionBloqueada(f"hay {estado['filas']} registros: no se eliminan. Revertir no es posible.")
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
