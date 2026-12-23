"""
Migración 0003: registro de pagos (fase 01C).

Crea, EN ESTE ORDEN (cada tabla solo referencia a las ya creadas):
  1. metodos_pago   catálogo (yappy, efectivo, transferencia) — sin dependencias
  2. pagos          → citas(id), metodos_pago(codigo), pagos(id) (reembolsos y correcciones)
  3. pagos_eventos  → pagos(id)   bitácora inmutable: quién, cuándo, qué cambió y por qué

Preparado para el futuro, SIN implementar todavía:
  · pagos.profesional_id  INTEGER NULL, sin clave foránea: la tabla de profesionales no existe.
  · pagos.liquidacion_id  INTEGER NULL, sin clave foránea: la tabla liquidaciones se creará en su
    propia migración, que añadirá entonces la FK (así no hay referencias a tablas inexistentes).

Montos en centavos enteros (INTEGER), moneda USD. Fechas como texto ISO-8601 con la zona de
Panamá (-05:00), igual que el resto del esquema (citas.fecha es TEXT); así SQLite y Postgres
guardan y comparan lo mismo.

· Atómica: todo se crea en una transacción (SQLite y Postgres admiten DDL transaccional).
· Idempotente: si ya está aplicada y correcta, no hace nada. Si hay tablas a medias o con otra
  forma, se niega (MigracionBloqueada) y no toca nada.
· Reversible SIN perder datos financieros: revertir() se niega si existe cualquier pago o evento.
  No hay opción para forzarlo: los registros de dinero no se eliminan desde aquí.
· PREPARADA, NO EJECUTADA: la app no la llama en el arranque ni en crear_esquema().
"""

from datetime import datetime, timedelta, timezone

VERSION = '0003'
NOMBRE = 'pagos'
MOTORES = ('sqlite', 'postgres')
TABLAS = ('metodos_pago', 'pagos', 'pagos_eventos')          # orden de creación
METODOS_INICIALES = (('yappy', 'Yappy', 1), ('efectivo', 'Efectivo', 0), ('transferencia', 'Transferencia', 1))
PANAMA = timezone(timedelta(hours=-5))

COLUMNAS = {
    'metodos_pago': {'codigo', 'nombre', 'activo', 'requiere_referencia'},
    'pagos': {'id', 'cita_id', 'cliente_tel', 'profesional_id', 'tipo', 'metodo', 'receptor', 'monto_centavos',
              'moneda', 'estado', 'categoria', 'referencia_externa', 'clave_idempotencia', 'huella',
              'reembolsa_pago_id', 'corrige_pago_id', 'liquidacion_id', 'nota', 'registrado_por',
              'creado_en', 'recibido_en', 'actualizado_en'},
    'pagos_eventos': {'id', 'pago_id', 'accion', 'estado_anterior', 'estado_nuevo', 'usuario', 'motivo',
                      'creado_en'},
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
    pk = 'BIGSERIAL PRIMARY KEY' if motor == 'postgres' else 'INTEGER PRIMARY KEY AUTOINCREMENT'
    return [
        """CREATE TABLE metodos_pago (
    codigo              TEXT PRIMARY KEY,
    nombre              TEXT NOT NULL,
    activo              INTEGER NOT NULL DEFAULT 1 CHECK (activo IN (0, 1)),
    requiere_referencia INTEGER NOT NULL DEFAULT 0 CHECK (requiere_referencia IN (0, 1))
)""",
        f"""CREATE TABLE pagos (
    id                 {pk},
    cita_id            INTEGER NOT NULL REFERENCES citas(id),
    cliente_tel        TEXT    NOT NULL DEFAULT '',
    profesional_id     INTEGER NULL,
    tipo               TEXT    NOT NULL CHECK (tipo IN ('deposito', 'pago_final', 'pago_unico', 'reembolso')),
    metodo             TEXT    NOT NULL REFERENCES metodos_pago(codigo),
    receptor           TEXT    NOT NULL DEFAULT 'plataforma' CHECK (receptor IN ('plataforma', 'profesional')),
    monto_centavos     INTEGER NOT NULL CHECK (monto_centavos > 0 AND monto_centavos <= 1000000),
    moneda             TEXT    NOT NULL DEFAULT 'USD' CHECK (moneda = 'USD'),
    estado             TEXT    NOT NULL CHECK (estado IN ('pendiente', 'recibido', 'rechazado', 'anulado')),
    categoria          TEXT    NULL CHECK (categoria IS NULL OR categoria IN ('excedente', 'servicio')),
    referencia_externa TEXT    NULL,
    clave_idempotencia TEXT    NOT NULL,
    huella             TEXT    NOT NULL,
    reembolsa_pago_id  INTEGER NULL REFERENCES pagos(id),
    corrige_pago_id    INTEGER NULL REFERENCES pagos(id),
    liquidacion_id     INTEGER NULL,
    nota               TEXT    NOT NULL DEFAULT '',
    registrado_por     TEXT    NOT NULL,
    creado_en          TEXT    NOT NULL,
    recibido_en        TEXT    NULL,
    actualizado_en     TEXT    NULL,
    CHECK ((tipo = 'reembolso') = (reembolsa_pago_id IS NOT NULL)),
    CHECK ((tipo = 'reembolso') = (categoria IS NOT NULL)),
    CHECK (tipo <> 'reembolso' OR corrige_pago_id IS NULL),
    CHECK (estado <> 'recibido' OR recibido_en IS NOT NULL),
    CHECK (metodo NOT IN ('yappy', 'transferencia')
           OR (referencia_externa IS NOT NULL AND trim(referencia_externa) <> ''))
)""",
        "CREATE UNIQUE INDEX ux_pagos_idempotencia ON pagos (clave_idempotencia)",
        "CREATE UNIQUE INDEX ux_pagos_referencia ON pagos (metodo, referencia_externa) "
        "WHERE referencia_externa IS NOT NULL AND estado NOT IN ('anulado', 'rechazado')",
        "CREATE UNIQUE INDEX ux_pagos_correccion ON pagos (corrige_pago_id) "
        "WHERE corrige_pago_id IS NOT NULL AND estado NOT IN ('anulado', 'rechazado')",
        "CREATE INDEX ix_pagos_cita ON pagos (cita_id)",
        "CREATE INDEX ix_pagos_reembolsa ON pagos (reembolsa_pago_id)",
        "CREATE INDEX ix_pagos_recibido ON pagos (recibido_en)",
        f"""CREATE TABLE pagos_eventos (
    id              {pk},
    pago_id         INTEGER NOT NULL REFERENCES pagos(id),
    accion          TEXT    NOT NULL CHECK (accion IN ('registro', 'correccion', 'recibido', 'rechazado', 'anulado')),
    estado_anterior TEXT    NULL,
    estado_nuevo    TEXT    NOT NULL,
    usuario         TEXT    NOT NULL,
    motivo          TEXT    NOT NULL DEFAULT '',
    creado_en       TEXT    NOT NULL
)""",
        "CREATE INDEX ix_pagos_eventos_pago ON pagos_eventos (pago_id)",
    ]


def sql_bajada(motor):
    _motor(motor)
    return [f'DROP TABLE {t}' for t in reversed(TABLAS)]   # inverso al de creación


def _columnas(conn, motor, tabla):
    if motor == 'postgres':
        filas = conn.execute('SELECT column_name FROM information_schema.columns WHERE table_name = ?',
                             (tabla,)).fetchall()
        return {f[0] for f in filas}
    return {tuple(f)[1] for f in conn.execute(f'PRAGMA table_info({tabla})').fetchall()}


def inspeccionar(conn, motor):
    """{'existentes': [...], 'completa': bool, 'problemas': [...], 'pagos': n, 'eventos': n}"""
    _motor(motor)
    existentes, problemas = [], []
    for t in TABLAS:
        cols = _columnas(conn, motor, t)
        if cols:
            existentes.append(t)
            if cols != COLUMNAS[t]:
                problemas.append(f'{t}: columnas distintas a las esperadas')
    n_pagos = conn.execute('SELECT COUNT(*) FROM pagos').fetchone()[0] if 'pagos' in existentes else 0
    n_eventos = conn.execute('SELECT COUNT(*) FROM pagos_eventos').fetchone()[0] if 'pagos_eventos' in existentes else 0
    return {'existentes': existentes, 'completa': len(existentes) == len(TABLAS) and not problemas,
            'problemas': problemas, 'pagos': n_pagos, 'eventos': n_eventos}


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
    conn.commit()                               # migración: se ejecuta sola, sin trabajo previo
    if motor == 'sqlite':
        conn.execute('BEGIN IMMEDIATE')


def aplicar(conn, motor, ahora=None):
    estado = inspeccionar(conn, motor)
    if estado['completa'] and aplicada(conn):
        return False                            # ya aplicada
    if estado['existentes']:
        raise MigracionBloqueada('ya existen tablas de pagos (' + ', '.join(estado['existentes']) + ') '
                                 + '; '.join(estado['problemas']) + ' — no se modifican automáticamente')
    momento = (ahora or datetime.now(PANAMA)).isoformat(timespec='seconds')
    _iniciar(conn, motor)
    try:
        for sql in sql_subida(motor):
            conn.execute(sql)
        for codigo, nombre, ref in METODOS_INICIALES:
            conn.execute('INSERT INTO metodos_pago (codigo, nombre, activo, requiere_referencia) VALUES (?,?,1,?)',
                         (codigo, nombre, ref))
        conn.execute(SQL_TABLA_VERSIONES)
        # aplicada_en en hora de Panamá: es la fecha "registro de pagos desde" del dashboard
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
    if estado['pagos'] or estado['eventos']:
        raise MigracionBloqueada(f"hay {estado['pagos']} pagos y {estado['eventos']} eventos registrados: "
                                 'los datos financieros no se eliminan. Revertir no es posible.')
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


def registro_desde(conn):
    """Fecha (YYYY-MM-DD) desde la que existe registro de pagos, o None si no está aplicada."""
    try:
        fila = conn.execute('SELECT aplicada_en FROM schema_migraciones WHERE version=?', (VERSION,)).fetchone()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return None
    return str(fila[0])[:10] if fila and fila[0] else None
