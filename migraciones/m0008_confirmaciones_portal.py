"""
Migración 0008: confirmaciones y relevos del portal (fase 02B.1).

Crea, EN ESTE ORDEN:
  1. propuesta_conformidades  conformidad del cliente ligada a UNA PROPUESTA y a SUS CONDICIONES (fecha y hora de
                              Panamá, servicio efectivo, zona aproximada, duración y precio acordado en centavos).
                              Varias filas por propuesta = historial: vale la que coincide con las condiciones
                              vigentes. Otra propuesta (aunque vuelva la misma persona) exige su propia evidencia.
                              Sustituye, para validar, a cita_conformidades (0007), que se conserva como historial
                              y NO se migra: no se inventan conformidades para datos antiguos.
  2. asignacion_condiciones   condiciones de cada asignación firme (cita + versión del responsable): propuesta de
                              origen, zona aproximada verificada (o NULL = «zona por confirmar») y condiciones del
                              profesional y del cliente. Es la fuente de la zona en la agenda y la referencia para
                              detectar cambios posteriores. Una fila nueva por regularización (historial).
  3. asignacion_reconfirmaciones  el responsable confirma en el portal las nuevas condiciones de SU asignación
                              vigente (cita + versión); independiente de la propuesta (sirve también para una
                              asignación directa).

· Requiere 0005 y 0007. No modifica tablas anteriores ni rellena nada.
· Atómica e idempotente; revertir() se niega si hay filas (protege el historial).
· PREPARADA, NO EJECUTADA: la app no la llama. Sin ella, el portal queda inactivo (flujo manual de 02A.1).
"""

from datetime import datetime, timedelta, timezone

VERSION = '0008'
NOMBRE = 'confirmaciones_portal'
MOTORES = ('sqlite', 'postgres')
TABLAS = ('propuesta_conformidades', 'asignacion_condiciones', 'asignacion_reconfirmaciones')
PANAMA = timezone(timedelta(hours=-5))

COLUMNAS = {
    'propuesta_conformidades': {'id', 'propuesta_id', 'cita_id', 'profesional_id', 'tipo', 'nota', 'fecha', 'hora',
                                'servicio', 'zona', 'duracion', 'precio_centavos', 'condiciones', 'registrada_por',
                                'registrada_en'},
    'asignacion_condiciones': {'id', 'cita_id', 'version', 'profesional_id', 'propuesta_id', 'zona', 'condiciones',
                               'condiciones_cliente', 'origen', 'registrada_por', 'registrada_en'},
    'asignacion_reconfirmaciones': {'id', 'cita_id', 'version', 'profesional_id', 'cuenta_id', 'condiciones',
                                    'registrada_en'},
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
        f"""CREATE TABLE propuesta_conformidades (
    id              {pk},
    propuesta_id    INTEGER NOT NULL REFERENCES propuestas(id),
    cita_id         INTEGER NOT NULL REFERENCES citas(id),
    profesional_id  INTEGER NOT NULL REFERENCES profesionales(id),
    tipo            TEXT    NOT NULL CHECK (tipo IN ('pedido_por_cliente', 'conforme')),
    nota            TEXT    NOT NULL DEFAULT '',
    fecha           TEXT    NOT NULL,
    hora            TEXT    NOT NULL,
    servicio        TEXT    NOT NULL,
    zona            TEXT    NOT NULL,
    duracion        INTEGER NOT NULL,
    precio_centavos INTEGER NOT NULL CHECK (precio_centavos >= 0),
    condiciones     TEXT    NOT NULL,
    registrada_por  TEXT    NOT NULL,
    registrada_en   TEXT    NOT NULL,
    UNIQUE (propuesta_id, condiciones)
)""",
        "CREATE INDEX ix_conformidades_cita ON propuesta_conformidades (cita_id)",
        f"""CREATE TABLE asignacion_condiciones (
    id                  {pk},
    cita_id             INTEGER NOT NULL REFERENCES citas(id),
    version             INTEGER NOT NULL CHECK (version >= 1),
    profesional_id      INTEGER NOT NULL REFERENCES profesionales(id),
    propuesta_id        INTEGER NULL REFERENCES propuestas(id),
    zona                TEXT    NULL,
    condiciones         TEXT    NOT NULL,
    condiciones_cliente TEXT    NOT NULL,
    origen              TEXT    NOT NULL CHECK (origen IN ('asignacion', 'propuesta', 'regularizacion')),
    registrada_por      TEXT    NOT NULL,
    registrada_en       TEXT    NOT NULL,
    UNIQUE (cita_id, version, condiciones_cliente)
)""",
        "CREATE INDEX ix_asig_condiciones_cita ON asignacion_condiciones (cita_id, version)",
        f"""CREATE TABLE asignacion_reconfirmaciones (
    id             {pk},
    cita_id        INTEGER NOT NULL REFERENCES citas(id),
    version        INTEGER NOT NULL CHECK (version >= 1),
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    cuenta_id      INTEGER NOT NULL REFERENCES portal_cuentas(id),
    condiciones    TEXT    NOT NULL,
    registrada_en  TEXT    NOT NULL,
    UNIQUE (cita_id, version, condiciones)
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
