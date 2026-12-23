"""
Migración 0007: portal privado del profesional (fase 02B).

Crea, EN ESTE ORDEN:
  1. portal_cuentas         una cuenta por perfil (profesional_id ÚNICO), creada por invitación del
                            administrador. Contraseña con hash de Werkzeug; estado invitada/activa/revocada;
                            version_sesion invalida las sesiones abiertas al revocar o reactivar.
  2. portal_invitaciones    invitaciones de un solo uso con caducidad. Solo se guarda el HASH del token.
  3. propuesta_respuestas   respuesta POSITIVA del profesional («puedo atenderla»): disponibilidad, no
                            aceptación definitiva. Guarda las condiciones vistas para exigir reconfirmación
                            si cambian. No toca responsable, reserva ni pagos.
  4. cita_conformidades     conformidad del cliente con el profesional elegido, registrada por el
                            administrador (no es consentimiento comercial). Única por cita y profesional.
  5. relevo_solicitudes     imprevistos reportados por el responsable; no lo apartan de la cita hasta que
                            el administrador resuelve. Una sola abierta por cita.
  6. portal_eventos         auditoría: cuenta, rol, profesional, acción y momento. Nunca tokens ni claves.

· Requiere 0005 (y es compatible con 0006). No modifica 0005/0006 ni rellena nada.
· Atómica e idempotente; revertir() se niega si hay filas (protege el historial).
· PREPARADA, NO EJECUTADA: la app no la llama. Sin ella, el flujo manual de 02A.1 sigue igual.
"""

from datetime import datetime, timedelta, timezone

VERSION = '0007'
NOMBRE = 'portal_profesional'
MOTORES = ('sqlite', 'postgres')
TABLAS = ('portal_cuentas', 'portal_invitaciones', 'propuesta_respuestas', 'cita_conformidades',
          'relevo_solicitudes', 'portal_eventos')
PANAMA = timezone(timedelta(hours=-5))
ACCIONES = ('cuenta_creada', 'invitacion', 'activacion', 'entrada', 'salida', 'revocacion', 'disponible',
            'reconfirmar', 'declinar', 'relevo_solicitado', 'relevo_resuelto', 'conformidad')
MOTIVOS = ('horario', 'distancia', 'servicio', 'disponibilidad', 'otro')

COLUMNAS = {
    'portal_cuentas': {'id', 'profesional_id', 'usuario', 'clave_hash', 'estado', 'version_sesion', 'creada_en',
                       'creada_por', 'activada_en', 'revocada_en', 'revocada_por'},
    'portal_invitaciones': {'id', 'cuenta_id', 'token_hash', 'caduca_en', 'usada_en', 'anulada_en', 'creada_en',
                            'creada_por'},
    'propuesta_respuestas': {'propuesta_id', 'cuenta_id', 'profesional_id', 'condiciones', 'veces',
                             'respondida_en'},
    'cita_conformidades': {'id', 'cita_id', 'profesional_id', 'tipo', 'nota', 'registrada_por', 'registrada_en'},
    'relevo_solicitudes': {'id', 'cita_id', 'profesional_id', 'cuenta_id', 'motivo', 'detalle', 'estado',
                           'creada_en', 'resuelta_en', 'resuelta_por', 'resolucion'},
    'portal_eventos': {'id', 'cuenta_id', 'profesional_id', 'rol', 'usuario', 'accion', 'cita_id', 'propuesta_id',
                       'detalle', 'creado_en'},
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
    acciones = ', '.join(f"'{a}'" for a in ACCIONES)
    motivos = ', '.join(f"'{m}'" for m in MOTIVOS)
    return [
        f"""CREATE TABLE portal_cuentas (
    id             {pk},
    profesional_id INTEGER NOT NULL UNIQUE REFERENCES profesionales(id),
    usuario        TEXT    NOT NULL UNIQUE CHECK (length(usuario) BETWEEN 3 AND 40),
    clave_hash     TEXT    NOT NULL DEFAULT '',
    estado         TEXT    NOT NULL CHECK (estado IN ('invitada', 'activa', 'revocada')),
    version_sesion INTEGER NOT NULL DEFAULT 1,
    creada_en      TEXT    NOT NULL,
    creada_por     TEXT    NOT NULL,
    activada_en    TEXT    NULL,
    revocada_en    TEXT    NULL,
    revocada_por   TEXT    NULL,
    CHECK (estado <> 'activa' OR clave_hash <> '')
)""",
        f"""CREATE TABLE portal_invitaciones (
    id         {pk},
    cuenta_id  INTEGER NOT NULL REFERENCES portal_cuentas(id),
    token_hash TEXT    NOT NULL UNIQUE,
    caduca_en  TEXT    NOT NULL,
    usada_en   TEXT    NULL,
    anulada_en TEXT    NULL,
    creada_en  TEXT    NOT NULL,
    creada_por TEXT    NOT NULL
)""",
        """CREATE TABLE propuesta_respuestas (
    propuesta_id   INTEGER PRIMARY KEY REFERENCES propuestas(id),
    cuenta_id      INTEGER NOT NULL REFERENCES portal_cuentas(id),
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    condiciones    TEXT    NOT NULL,
    veces          INTEGER NOT NULL DEFAULT 1,
    respondida_en  TEXT    NOT NULL
)""",
        f"""CREATE TABLE cita_conformidades (
    id             {pk},
    cita_id        INTEGER NOT NULL REFERENCES citas(id),
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    tipo           TEXT    NOT NULL CHECK (tipo IN ('pedido_por_cliente', 'conforme')),
    nota           TEXT    NOT NULL DEFAULT '',
    registrada_por TEXT    NOT NULL,
    registrada_en  TEXT    NOT NULL,
    UNIQUE (cita_id, profesional_id)
)""",
        f"""CREATE TABLE relevo_solicitudes (
    id             {pk},
    cita_id        INTEGER NOT NULL REFERENCES citas(id),
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    cuenta_id      INTEGER NOT NULL REFERENCES portal_cuentas(id),
    motivo         TEXT    NOT NULL CHECK (motivo IN ({motivos})),
    detalle        TEXT    NOT NULL DEFAULT '',
    estado         TEXT    NOT NULL CHECK (estado IN ('abierta', 'resuelta')),
    creada_en      TEXT    NOT NULL,
    resuelta_en    TEXT    NULL,
    resuelta_por   TEXT    NULL,
    resolucion     TEXT    NOT NULL DEFAULT '',
    CHECK (motivo <> 'otro' OR trim(detalle) <> ''),
    CHECK (estado = 'abierta' OR resuelta_en IS NOT NULL)
)""",
        "CREATE UNIQUE INDEX ux_relevo_abierto ON relevo_solicitudes (cita_id) WHERE estado = 'abierta'",
        f"""CREATE TABLE portal_eventos (
    id             {pk},
    cuenta_id      INTEGER NULL REFERENCES portal_cuentas(id),
    profesional_id INTEGER NULL REFERENCES profesionales(id),
    rol            TEXT    NOT NULL CHECK (rol IN ('profesional', 'administrador')),
    usuario        TEXT    NOT NULL,
    accion         TEXT    NOT NULL CHECK (accion IN ({acciones})),
    cita_id        INTEGER NULL REFERENCES citas(id),
    propuesta_id   INTEGER NULL REFERENCES propuestas(id),
    detalle        TEXT    NOT NULL DEFAULT '',
    creado_en      TEXT    NOT NULL
)""",
        "CREATE INDEX ix_portal_eventos_cuenta ON portal_eventos (cuenta_id)",
        "CREATE INDEX ix_portal_eventos_cita ON portal_eventos (cita_id)",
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
