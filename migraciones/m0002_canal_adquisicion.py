"""
Migración 0002: clientes.canal_adquisicion ("¿Cómo conociste NomadCuts?").

    ALTER TABLE clientes ADD COLUMN canal_adquisicion TEXT
      CONSTRAINT ck_clientes_canal_adquisicion
      CHECK (canal_adquisicion IS NULL OR canal_adquisicion IN ('google', ..., 'desconocido'));

· NULL = nunca se preguntó (clientes históricos). No se rellena nada: no se infiere ningún canal
  (en particular, no se asume "google" porque alguien reservó desde la web).
· La app es compatible con bases SIN esta migración: mientras la columna no exista, la pregunta
  no se muestra y el dato no se intenta guardar (crm.soporta_canal).
· Reversible: revertir() elimina la columna. Como eso BORRA las respuestas ya capturadas, se
  niega si hay datos, salvo con forzar=True (decisión humana explícita).
· Se niega a registrarse si ya existe una columna con ese nombre pero con otra definición.

PREPARADA, NO EJECUTADA sobre bases existentes. No se llama desde la app ni desde crear_esquema().
"""

import crm

VERSION = '0002'
NOMBRE = 'canal_adquisicion'
TABLA = 'clientes'
COLUMNA = 'canal_adquisicion'
RESTRICCION = 'ck_clientes_canal_adquisicion'
VALORES = crm.CANALES
MOTORES = ('sqlite', 'postgres')

_LISTA = ', '.join(f"'{v}'" for v in VALORES)
CHECK = f'{COLUMNA} IS NULL OR {COLUMNA} IN ({_LISTA})'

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
    return (f'ALTER TABLE {TABLA} ADD COLUMN {COLUMNA} TEXT '
            f'CONSTRAINT {RESTRICCION} CHECK ({CHECK})')


def sql_bajada(motor):
    _motor(motor)
    return f'ALTER TABLE {TABLA} DROP COLUMN {COLUMNA}'


def inspeccionar(conn, motor):
    """{'existe', 'correcta', 'problemas', 'con_datos'}: tipo TEXT, nula permitida y restricción
    con exactamente los valores del catálogo."""
    _motor(motor)
    problemas = []
    if motor == 'sqlite':
        fila = next((tuple(r) for r in conn.execute(f'PRAGMA table_info({TABLA})').fetchall()
                     if tuple(r)[1] == COLUMNA), None)
        if fila is None:
            return {'existe': False, 'correcta': False, 'problemas': [], 'con_datos': 0}
        _, _, tipo, notnull, _, _ = fila
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (TABLA,)).fetchone()[0]
        if (tipo or '').upper() != 'TEXT':
            problemas.append(f'tipo {tipo} en vez de TEXT')
        if notnull:
            problemas.append('es NOT NULL (los clientes históricos deben poder quedar sin canal)')
        if f'CHECK ({CHECK})' not in ' '.join(sql.split()):
            problemas.append('sin la restricción de valores esperada')
    else:
        fila = conn.execute('SELECT data_type, is_nullable FROM information_schema.columns '
                            'WHERE table_name = ? AND column_name = ?', (TABLA, COLUMNA)).fetchone()
        if fila is None:
            return {'existe': False, 'correcta': False, 'problemas': [], 'con_datos': 0}
        tipo, nula = fila[0], fila[1]
        if tipo != 'text':
            problemas.append(f'tipo {tipo} en vez de text')
        if nula != 'YES':
            problemas.append('es NOT NULL (los clientes históricos deben poder quedar sin canal)')
        chk = conn.execute(
            "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid "
            "WHERE t.relname = ? AND c.conname = ? AND c.contype = 'c' AND c.convalidated",
            (TABLA, RESTRICCION)).fetchone()
        definicion = chk[0] if chk else ''
        if not definicion or any(f"'{v}'" not in definicion for v in VALORES):
            problemas.append('sin la restricción de valores esperada (o no validada)')
    con_datos = conn.execute(f'SELECT COUNT(*) FROM {TABLA} WHERE {COLUMNA} IS NOT NULL').fetchone()[0]
    return {'existe': True, 'correcta': not problemas, 'problemas': problemas, 'con_datos': con_datos}


def aplicada(conn):
    try:
        return conn.execute('SELECT 1 FROM schema_migraciones WHERE version=?', (VERSION,)).fetchone() is not None
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return False


def aplicar(conn, motor):
    estado = inspeccionar(conn, motor)
    if estado['existe'] and not estado['correcta']:
        raise MigracionBloqueada('ya existe clientes.canal_adquisicion con otra definición: '
                                 + '; '.join(estado['problemas']) + ' (no se modifica automáticamente)')
    if not estado['existe']:
        conn.execute(sql_subida(motor))
    conn.execute(SQL_TABLA_VERSIONES)
    if not aplicada(conn):
        conn.execute('INSERT INTO schema_migraciones (version, nombre) VALUES (?, ?)', (VERSION, NOMBRE))
    conn.commit()
    if not inspeccionar(conn, motor)['correcta']:
        raise MigracionBloqueada('la columna quedó con una definición inesperada')


def revertir(conn, motor, forzar=False):
    estado = inspeccionar(conn, motor)
    if estado['existe'] and not estado['correcta']:
        raise MigracionBloqueada('la columna existente no es la de esta migración; no se elimina')
    if estado['con_datos'] and not forzar:
        raise MigracionBloqueada(f"{estado['con_datos']} clientes ya tienen canal registrado; revertir los "
                                 'borraría. Exporta los datos y usa forzar=True si es la decisión.')
    if estado['existe']:
        conn.execute(sql_bajada(motor))
    conn.execute(SQL_TABLA_VERSIONES)
    conn.execute('DELETE FROM schema_migraciones WHERE version=?', (VERSION,))
    conn.commit()
