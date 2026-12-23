# ============================================================
#  NomadCuts — Capa de base de datos
#  · Producción: Postgres (Neon) si existe DATABASE_URL
#  · Local:      SQLite (nomadcuts.db)
#  Ambos se usan igual: db.execute(sql_con_?, params), row['col'] o row[0]
# ============================================================

import os
import re
import sqlite3

from flask import g, has_app_context, has_request_context, request

DATABASE_URL = os.environ.get('DATABASE_URL', '').strip()
SQLITE_PATH  = os.environ.get('SQLITE_PATH', 'nomadcuts.db')
IS_PG        = bool(DATABASE_URL)

# Tablas con id autoincremental (para devolver lastrowid en Postgres)
_TABLAS_CON_ID = ('estilo_decisiones',                                                              # 0025
                  'cuenta_estilos', 'cuenta_eventos', 'gestion_tiempos',                              # 0024
                  'consultas_cobertura',                                                            # 0023
                  'zona_sectores', 'turno_salidas', 'prof_obligaciones', 'prof_abonos', 'prof_obligacion_movs',   # 0022
                  'prof_pausas', 'solicitudes_afectadas',
                  'remuneracion_ofertas', 'cita_conciliaciones', 'beneficio_excepciones', 'cita_costes',  # 0019
                  'citas', 'resenas', 'promociones', 'pagos', 'pagos_eventos', 'seguimientos', 'seguimiento_eventos',
                  'profesionales', 'profesional_revisiones', 'propuestas', 'asignacion_eventos',
                  'portal_cuentas', 'portal_invitaciones', 'cita_conformidades', 'relevo_solicitudes', 'portal_eventos',
                  'propuesta_conformidades', 'asignacion_condiciones', 'asignacion_reconfirmaciones',   # 0008 (02B.1)
                  'cita_revisiones', 'cita_reprogramaciones', 'zonas', 'zona_traslados', 'zona_alias',  # integral
                  'profesional_zonas', 'disponibilidad_semanal', 'disponibilidad_excepciones', 'agenda_retenciones',
                  'comision_tarifas', 'liquidaciones', 'liquidacion_lineas', 'liquidacion_ajustes',
                  'cita_cierres', 'cita_checklist', 'cita_hitos', 'cita_incidencias', 'casos_soporte', 'resenas_verificadas',
                  'avisos', 'accesos_cita', 'cuentas_cliente', 'codigos_cliente', 'cliente_decisiones',
                  'perfil_imagenes', 'cita_prestador', 'cita_acuerdos', 'servicio_evidencias_hist',   # 0017
                  'profesional_evaluaciones', 'cita_cancelaciones', 'demanda_perdida',               # 0018
                  'postulaciones', 'postulacion_imagenes')                                            # 0026
_INSERT_RE = re.compile(r'^\s*INSERT\s+INTO\s+(\w+)', re.IGNORECASE)


class Row(dict):
    """Fila que acepta row['col'], row[0] y row.col en Jinja (como sqlite3.Row)."""

    def __init__(self, cols, values):
        super().__init__(zip(cols, values))
        self._values = tuple(values)

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


class _PGCursor:
    def __init__(self, cur, lastrowid=None):
        self._cur = cur
        self.lastrowid = lastrowid

    @property
    def rowcount(self):
        """Filas afectadas por el último UPDATE/DELETE (igual que sqlite3)."""
        return self._cur.rowcount

    def _cols(self):
        return [d.name for d in self._cur.description] if self._cur.description else []

    def fetchone(self):
        if self._cur.description is None:
            return None
        r = self._cur.fetchone()
        return Row(self._cols(), r) if r is not None else None

    def fetchall(self):
        if self._cur.description is None:
            return []
        cols = self._cols()
        return [Row(cols, r) for r in self._cur.fetchall()]


class _PGLeido:
    """Resultado ya leído de una consulta repetida: filas nuevas cada vez, así nadie altera la copia guardada."""
    lastrowid = None

    def __init__(self, cols, filas):
        self._c, self._f, self._i, self.rowcount = cols, filas, 0, len(filas)

    def fetchone(self):
        if self._i >= len(self._f):
            return None
        self._i += 1
        return Row(self._c, self._f[self._i - 1])

    def fetchall(self):
        resto, self._i = self._f[self._i:], len(self._f)
        return [Row(self._c, r) for r in resto]


_NO_REPETIBLE = re.compile(r'\bFOR\s+(UPDATE|SHARE)\b|\b(nextval|txid_\w+|pg_\w+|random)\s*\(', re.IGNORECASE)
_CAMBIA_TABLAS = re.compile(r'^\s*(CREATE|DROP|ALTER)\b', re.IGNORECASE)


class _PGConn:
    """Envuelve psycopg para hablar el mismo dialecto que sqlite3 (placeholders ?)."""

    def __init__(self, url):
        import psycopg
        self._conn = psycopg.connect(url, connect_timeout=15)
        self._leido = None                                  # {} solo en páginas de lectura (GET); None = sin guardar
        self._tablas = None

    def recordar_lecturas(self, si=True):
        """La base está en otro servidor: en una página de lectura, la misma consulta se pide una sola vez."""
        self._leido = {} if si else None

    def tablas(self):
        """Nombres de todas las tablas, en una consulta por conexión (cualquier CREATE/DROP/ALTER la invalida)."""
        if self._tablas is None:
            self._tablas = {f[0] for f in self.execute('SELECT table_name FROM information_schema.tables').fetchall()}
        return self._tablas

    @staticmethod
    def _sql(sql):
        return sql.replace('%', '%%').replace('?', '%s')

    def execute(self, sql, params=()):
        if self._leido is not None:
            if sql.lstrip()[:6].upper() == 'SELECT' and not _NO_REPETIBLE.search(sql):
                clave = (sql, tuple((type(p), p) for p in params))
                if clave not in self._leido:
                    c = self._ejecutar(sql, params)
                    self._leido[clave] = (c._cols(), c._cur.fetchall())
                return _PGLeido(*self._leido[clave])
            self._leido.clear()                             # cualquier escritura: lo leído ya no vale
        if _CAMBIA_TABLAS.match(sql):
            self._tablas = None
        return self._ejecutar(sql, params)

    def _ejecutar(self, sql, params=()):
        m = _INSERT_RE.match(sql)
        wants_id = (m and m.group(1).lower() in _TABLAS_CON_ID
                    and 'RETURNING' not in sql.upper())
        q = self._sql(sql) + (' RETURNING id' if wants_id else '')
        cur = self._conn.cursor()
        try:
            cur.execute(q, tuple(params))
        except Exception:
            # Postgres aborta la transacción tras un error: la limpiamos
            self._conn.rollback()
            raise
        fila = cur.fetchone() if wants_id else None
        lastrowid = fila[0] if fila else None             # ON CONFLICT DO NOTHING: puede no devolver fila
        return _PGCursor(cur, lastrowid)

    def executemany(self, sql, seq):
        if self._leido:
            self._leido.clear()
        cur = self._conn.cursor()
        cur.executemany(self._sql(sql), [tuple(p) for p in seq])
        return _PGCursor(cur)

    def commit(self):
        if self._leido:
            self._leido.clear()
        self._conn.commit()

    def rollback(self):
        if self._leido:
            self._leido.clear()
        self._tablas = None                                 # una tabla creada y revertida ya no existe
        self._conn.rollback()

    def close(self):
        try:
            self._conn.close()
        except Exception:
            pass

    # Igual que sqlite3: el bloque `with` hace commit/rollback, no cierra
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type:
            self.rollback()
        else:
            self.commit()
        return False


def _nueva_conexion():
    if IS_PG:
        return _PGConn(DATABASE_URL)
    conn = sqlite3.connect(SQLITE_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def get_db():
    """Una conexión por request (se cierra sola al terminar)."""
    if has_app_context():
        if 'db_conn' not in g:
            g.db_conn = _nueva_conexion()
            if IS_PG and has_request_context() and request.method in ('GET', 'HEAD'):
                g.db_conn.recordar_lecturas()
        return g.db_conn
    return _nueva_conexion()


def close_db(_exc=None):
    conn = g.pop('db_conn', None) if has_app_context() else None
    if conn is not None:
        conn.close()


def tiene_columna(conn, tabla, columna):
    """True si `tabla.columna` existe (solo lectura; sirve en SQLite y Postgres)."""
    if hasattr(conn, '_conn'):
        fila = conn.execute('SELECT 1 FROM information_schema.columns '
                            'WHERE table_name = ? AND column_name = ?', (tabla, columna)).fetchone()
        return fila is not None
    return any(r[1] == columna for r in conn.execute(f'PRAGMA table_info({tabla})').fetchall())


def tiene_tabla(conn, tabla):
    """True si la tabla existe (solo lectura; SQLite y Postgres)."""
    if hasattr(conn, '_conn'):
        return tabla in conn.tablas()
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                        (tabla,)).fetchone() is not None


# ── Transacciones propias ─────────────────────────────────────

class TransaccionAjena(RuntimeError):
    """La conexión ya tiene escrituras sin confirmar que pertenecen a otro código.
    Quien abrió esa transacción decide (commit o rollback); aquí no se toca."""


def escrituras_pendientes(conn):
    """True si la conexión tiene escrituras sin confirmar.
      · SQLite (modo clásico de sqlite3): `in_transaction` solo se activa con INSERT/UPDATE/DELETE.
      · Postgres: una transacción con solo lecturas no tiene id asignado; con escrituras, sí."""
    if hasattr(conn, '_conn'):
        from psycopg.pq import TransactionStatus
        if conn._conn.info.transaction_status != TransactionStatus.INTRANS:
            return False
        return conn.execute('SELECT txid_current_if_assigned()').fetchone()[0] is not None
    return bool(getattr(conn, 'in_transaction', False))


def iniciar_transaccion(conn):
    """
    Abre una transacción PROPIA para una operación que se confirma o se revierte entera
    (reservas, pagos). Contrato:
      · Si la conexión tiene escrituras pendientes de otro código → TransaccionAjena, sin commit
        ni rollback: esas escrituras siguen pendientes y su dueño decide.
      · Si solo hubo lecturas: SQLite → BEGIN IMMEDIATE (bloqueo de escritura); Postgres → se
        continúa en la transacción de lectura (READ COMMITTED: cada sentencia ve datos nuevos).
      · Desde aquí, la operación que llamó es la dueña: hace COMMIT al terminar o ROLLBACK si falla.
    """
    if escrituras_pendientes(conn):
        raise TransaccionAjena('hay escrituras sin confirmar en esta conexión')
    if not hasattr(conn, '_conn'):
        conn.execute('BEGIN IMMEDIATE')
    else:
        conn.recordar_lecturas(False)                       # dentro de la operación siempre se lee lo último


# ── Esquema ───────────────────────────────────────────────────

_SCHEMA_PG = '''
CREATE TABLE IF NOT EXISTS citas (
    id        SERIAL PRIMARY KEY,
    nombre    TEXT NOT NULL,
    email     TEXT NOT NULL,
    telefono  TEXT NOT NULL,
    servicio  TEXT NOT NULL,
    fecha     TEXT NOT NULL,
    hora      TEXT NOT NULL,
    notas     TEXT,
    estado    TEXT DEFAULT 'pendiente_pago',
    creado_en TEXT DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
    direccion TEXT DEFAULT '',
    precio    REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS promociones (
    id          SERIAL PRIMARY KEY,
    titulo      TEXT NOT NULL,
    descripcion TEXT,
    descuento   TEXT,
    activa      INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS horario (
    dia         TEXT PRIMARY KEY,
    activo      INTEGER DEFAULT 1,
    hora_inicio TEXT DEFAULT '08:00',
    hora_fin    TEXT DEFAULT '18:00'
);
CREATE TABLE IF NOT EXISTS resenas (
    id         SERIAL PRIMARY KEY,
    nombre     TEXT NOT NULL,
    comentario TEXT NOT NULL,
    estrellas  INTEGER NOT NULL DEFAULT 5,
    aprobada   INTEGER DEFAULT 1,
    creado_en  TEXT DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')
);
ALTER TABLE citas ADD COLUMN IF NOT EXISTS direccion TEXT DEFAULT '';
ALTER TABLE citas ADD COLUMN IF NOT EXISTS precio REAL DEFAULT 0;
ALTER TABLE citas ADD COLUMN IF NOT EXISTS origen TEXT DEFAULT 'web';
ALTER TABLE citas ADD COLUMN IF NOT EXISTS cupon TEXT DEFAULT '';
ALTER TABLE citas ADD COLUMN IF NOT EXISTS referido_por TEXT DEFAULT '';
ALTER TABLE citas ADD COLUMN IF NOT EXISTS tel TEXT DEFAULT '';
CREATE TABLE IF NOT EXISTS clientes (
    tel          TEXT PRIMARY KEY,
    nombre       TEXT NOT NULL DEFAULT '',
    email        TEXT DEFAULT '',
    direccion    TEXT DEFAULT '',
    cumple       TEXT DEFAULT '',
    notas        TEXT DEFAULT '',
    referido_por TEXT DEFAULT '',
    creado_en    TEXT DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')
);
'''

_SCHEMA_SQLITE = '''
CREATE TABLE IF NOT EXISTS citas (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre    TEXT NOT NULL,
    email     TEXT NOT NULL,
    telefono  TEXT NOT NULL,
    servicio  TEXT NOT NULL,
    fecha     TEXT NOT NULL,
    hora      TEXT NOT NULL,
    notas     TEXT,
    estado    TEXT DEFAULT 'pendiente_pago',
    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS promociones (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    titulo      TEXT NOT NULL,
    descripcion TEXT,
    descuento   TEXT,
    activa      INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS horario (
    dia         TEXT PRIMARY KEY,
    activo      INTEGER DEFAULT 1,
    hora_inicio TEXT DEFAULT '08:00',
    hora_fin    TEXT DEFAULT '18:00'
);
CREATE TABLE IF NOT EXISTS clientes (
    tel          TEXT PRIMARY KEY,
    nombre       TEXT NOT NULL DEFAULT '',
    email        TEXT DEFAULT '',
    direccion    TEXT DEFAULT '',
    cumple       TEXT DEFAULT '',
    notas        TEXT DEFAULT '',
    referido_por TEXT DEFAULT '',
    creado_en    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS resenas (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre     TEXT NOT NULL,
    comentario TEXT NOT NULL,
    estrellas  INTEGER NOT NULL DEFAULT 5,
    aprobada   INTEGER DEFAULT 1,
    creado_en  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
'''


def crear_esquema(conn):
    if IS_PG:
        for stmt in [s.strip() for s in _SCHEMA_PG.split(';') if s.strip()]:
            conn.execute(stmt)
    else:
        conn.executescript(_SCHEMA_SQLITE)
        for col, ddl in (('direccion', 'TEXT DEFAULT ""'), ('precio', 'REAL DEFAULT 0'),
                         ('origen', "TEXT DEFAULT 'web'"), ('cupon', 'TEXT DEFAULT ""'),
                         ('referido_por', 'TEXT DEFAULT ""'), ('tel', 'TEXT DEFAULT ""')):
            cols = [r[1] for r in conn.execute('PRAGMA table_info(citas)').fetchall()]
            if col not in cols:
                conn.execute(f'ALTER TABLE citas ADD COLUMN {col} {ddl}')
    conn.commit()


# ── Importación única SQLite → Postgres ───────────────────────

def importar_sqlite_si_vacio(conn, sqlite_path=None):
    """
    Si Postgres está vacío y existe el archivo SQLite, copia todos sus datos.
    Se ejecuta solo la primera vez que la app arranca contra una base nueva.
    Devuelve un dict {tabla: filas_copiadas} o None si no hizo nada.
    """
    if not IS_PG:
        return None
    sqlite_path = sqlite_path or SQLITE_PATH
    if not os.path.exists(sqlite_path):
        return None
    total = sum(conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]
                for t in ('citas', 'resenas', 'horario', 'promociones'))
    if total:
        return None

    src = sqlite3.connect(sqlite_path)
    src.row_factory = sqlite3.Row
    copiadas = {}
    for tabla in ('citas', 'resenas', 'horario', 'promociones'):
        try:
            filas = src.execute(f'SELECT * FROM {tabla}').fetchall()
        except sqlite3.OperationalError:
            continue
        destino = [r[0] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?",
            (tabla,)).fetchall()]
        for f in filas:
            cols = [c for c in f.keys() if c in destino]
            vals = [str(f[c]) if c == 'creado_en' and f[c] is not None else f[c] for c in cols]
            conn.execute(
                f'INSERT INTO {tabla} ({", ".join(cols)}) VALUES ({", ".join("?" * len(cols))}) RETURNING 1'
                if tabla in _TABLAS_CON_ID else
                f'INSERT INTO {tabla} ({", ".join(cols)}) VALUES ({", ".join("?" * len(cols))})',
                vals)
        copiadas[tabla] = len(filas)
        if tabla in _TABLAS_CON_ID:
            conn.execute(
                f"SELECT setval(pg_get_serial_sequence('{tabla}', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM {tabla}), 0) + 1, false)")
    src.close()
    conn.commit()
    return copiadas
