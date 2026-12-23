"""
Migración 0022 (UX-03): elección del profesional por sector y saldo por entregar. Solo tablas nuevas; no toca `citas`,
`pagos` ni las liquidaciones.

  zona_sectores          barrios, sectores y corregimientos REVISADOS por una persona, cada uno con su zona y una
                         referencia para distinguir homónimos. Nunca se deduce una zona de texto libre.
  turno_salidas          sector (zona) desde el que el profesional confirma que sale en un turno, o donde dice estar
                         ahora («actual», caduca). Nunca su residencia; nunca coordenadas.
  propuesta_ventanas     hasta cuándo puede responder el profesional a una propuesta y con qué condiciones se le hizo.
  prof_obligaciones      dinero del servicio que el profesional cobró y debe entregar a NomadCuts. UNA por cita,
                         profesional, versión del acuerdo y moneda.
  prof_obligacion_movs   libro de movimientos de cada obligación (alta, ajuste, abono, revisión, anulación).
  prof_abonos            entregas del profesional a NomadCuts. NO son pagos del servicio: viven aparte de `pagos`.
  prof_pausas            intervalos en los que sus solicitudes NUEVAS estuvieron en pausa por saldo (para medirlos).
  solicitudes_afectadas  propuestas alcanzadas por una pausa. Sin datos del cliente.
  saldo_inicio           último cierre que existía al aplicar la migración: los cierres anteriores NUNCA generan deuda.

revertir() se niega si hay datos. `respaldo()` / `restaurar()` permiten una recuperación LOCAL documentada.
"""

from migraciones._base import Migracion, exportar, pk


def _sectores(m):
    return [f"""CREATE TABLE zona_sectores (
    id           {pk(m)},
    nombre       TEXT    NOT NULL CHECK (length(trim(nombre)) >= 2),
    nombre_norm  TEXT    NOT NULL,
    tipo         TEXT    NOT NULL CHECK (tipo IN ('barrio', 'sector', 'corregimiento')),
    referencia   TEXT    NOT NULL DEFAULT '',
    zona_id      INTEGER NOT NULL REFERENCES zonas(id),
    activo       INTEGER NOT NULL DEFAULT 1 CHECK (activo IN (0, 1)),
    revisado_por TEXT    NOT NULL,
    revisado_en  TEXT    NOT NULL,
    UNIQUE (nombre_norm, referencia)
)"""]


def _salidas(m):
    return [f"""CREATE TABLE turno_salidas (
    id             {pk(m)},
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    fecha          TEXT    NOT NULL,
    tipo           TEXT    NOT NULL CHECK (tipo IN ('turno', 'actual')),
    zona_id        INTEGER NOT NULL REFERENCES zonas(id),
    confirmada_por TEXT    NOT NULL,
    confirmada_en  TEXT    NOT NULL,
    UNIQUE (profesional_id, fecha, tipo)
)"""]


def _ventanas(m):
    return ["""CREATE TABLE propuesta_ventanas (
    propuesta_id INTEGER PRIMARY KEY REFERENCES propuestas(id),
    abierta_en   TEXT    NOT NULL,
    vence_en     TEXT    NOT NULL,
    condiciones  TEXT    NOT NULL,
    origen       TEXT    NOT NULL CHECK (origen IN ('reserva', 'cliente', 'admin'))
)"""]


def _obligaciones(m):
    return [f"""CREATE TABLE prof_obligaciones (
    id               {pk(m)},
    cita_id          INTEGER NOT NULL REFERENCES citas(id),
    profesional_id   INTEGER NOT NULL REFERENCES profesionales(id),
    acuerdo_version  INTEGER NOT NULL,
    moneda           TEXT    NOT NULL DEFAULT 'USD' CHECK (moneda = 'USD'),
    importe_centavos INTEGER NOT NULL CHECK (importe_centavos > 0),
    abonado_centavos INTEGER NOT NULL DEFAULT 0 CHECK (abonado_centavos >= 0),
    estado           TEXT    NOT NULL CHECK (estado IN ('exigible', 'en_revision', 'saldada', 'anulada')),
    causa            TEXT    NOT NULL DEFAULT '',
    procedencia      TEXT    NOT NULL,
    evidencia        TEXT    NOT NULL,
    creada_por       TEXT    NOT NULL,
    creada_en        TEXT    NOT NULL,
    actualizada_en   TEXT    NOT NULL,
    UNIQUE (cita_id, profesional_id, acuerdo_version, moneda),
    CHECK (abonado_centavos <= importe_centavos),
    CHECK (estado <> 'saldada' OR abonado_centavos = importe_centavos),
    CHECK (estado <> 'exigible' OR abonado_centavos < importe_centavos)
)""", 'CREATE INDEX ix_obligaciones_prof ON prof_obligaciones (profesional_id, estado)']


def _abonos(m):
    return [f"""CREATE TABLE prof_abonos (
    id                 {pk(m)},
    profesional_id     INTEGER NOT NULL REFERENCES profesionales(id),
    importe_centavos   INTEGER NOT NULL CHECK (importe_centavos > 0),
    moneda             TEXT    NOT NULL DEFAULT 'USD' CHECK (moneda = 'USD'),
    metodo             TEXT    NOT NULL CHECK (metodo IN ('yappy', 'transferencia', 'efectivo')),
    referencia         TEXT    NULL,
    estado             TEXT    NOT NULL CHECK (estado IN ('en_revision', 'verificado', 'rechazado', 'anulado')),
    clave_idempotencia TEXT    NOT NULL UNIQUE,
    huella             TEXT    NOT NULL,
    registrado_por     TEXT    NOT NULL,
    registrado_en      TEXT    NOT NULL,
    resuelto_por       TEXT    NULL,
    resuelto_en        TEXT    NULL,
    motivo             TEXT    NOT NULL DEFAULT '',
    CHECK (estado = 'en_revision' OR resuelto_en IS NOT NULL),
    CHECK (estado NOT IN ('rechazado', 'anulado') OR trim(motivo) <> '')
)""", "CREATE UNIQUE INDEX ux_abono_referencia ON prof_abonos (metodo, referencia) "
        "WHERE referencia IS NOT NULL AND estado IN ('en_revision', 'verificado')"]


def _movs(m):
    return [f"""CREATE TABLE prof_obligacion_movs (
    id               {pk(m)},
    obligacion_id    INTEGER NOT NULL REFERENCES prof_obligaciones(id),
    tipo             TEXT    NOT NULL CHECK (tipo IN ('alta', 'ajuste', 'abono', 'abono_anulado', 'revision',
                                                      'revision_resuelta', 'anulacion', 'exigible')),
    importe_centavos INTEGER NOT NULL DEFAULT 0,
    abono_id         INTEGER NULL REFERENCES prof_abonos(id),
    detalle          TEXT    NOT NULL DEFAULT '',
    actor            TEXT    NOT NULL,
    en               TEXT    NOT NULL
)""", 'CREATE INDEX ix_obligacion_movs ON prof_obligacion_movs (obligacion_id)']


def _pausas(m):
    return [f"""CREATE TABLE prof_pausas (
    id             {pk(m)},
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    inicio         TEXT    NOT NULL,
    fin            TEXT    NULL
)""", 'CREATE UNIQUE INDEX ux_pausa_abierta ON prof_pausas (profesional_id) WHERE fin IS NULL']


def _afectadas(m):
    return [f"""CREATE TABLE solicitudes_afectadas (
    id             {pk(m)},
    propuesta_id   INTEGER NOT NULL REFERENCES propuestas(id),
    cita_id        INTEGER NOT NULL REFERENCES citas(id),
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    etapa          TEXT    NOT NULL CHECK (etapa IN ('sin_respuesta', 'respondida', 'aceptada_por_ambos')),
    estado         TEXT    NOT NULL CHECK (estado IN ('abierta', 'resuelta')),
    resolucion     TEXT    NOT NULL DEFAULT '',
    creada_en      TEXT    NOT NULL,
    resuelta_por   TEXT    NULL,
    resuelta_en    TEXT    NULL
)""", "CREATE UNIQUE INDEX ux_afectada_abierta ON solicitudes_afectadas (propuesta_id) WHERE estado = 'abierta'"]


def _inicio(m):
    return ["""CREATE TABLE saldo_inicio (
    id               INTEGER PRIMARY KEY CHECK (id = 1),
    ultimo_cierre_id INTEGER NOT NULL
)"""]


def _subida(conn, motor):
    conn.execute('INSERT INTO saldo_inicio (id, ultimo_cierre_id) '
                 'SELECT 1, COALESCE(MAX(id), 0) FROM cita_cierres')


COLS = {
    'zona_sectores': ('id', 'nombre', 'nombre_norm', 'tipo', 'referencia', 'zona_id', 'activo', 'revisado_por',
                      'revisado_en'),
    'turno_salidas': ('id', 'profesional_id', 'fecha', 'tipo', 'zona_id', 'confirmada_por', 'confirmada_en'),
    'propuesta_ventanas': ('propuesta_id', 'abierta_en', 'vence_en', 'condiciones', 'origen'),
    'prof_obligaciones': ('id', 'cita_id', 'profesional_id', 'acuerdo_version', 'moneda', 'importe_centavos',
                          'abonado_centavos', 'estado', 'causa', 'procedencia', 'evidencia', 'creada_por', 'creada_en',
                          'actualizada_en'),
    'prof_abonos': ('id', 'profesional_id', 'importe_centavos', 'moneda', 'metodo', 'referencia', 'estado',
                    'clave_idempotencia', 'huella', 'registrado_por', 'registrado_en', 'resuelto_por', 'resuelto_en',
                    'motivo'),
    'prof_obligacion_movs': ('id', 'obligacion_id', 'tipo', 'importe_centavos', 'abono_id', 'detalle', 'actor', 'en'),
    'prof_pausas': ('id', 'profesional_id', 'inicio', 'fin'),
    'solicitudes_afectadas': ('id', 'propuesta_id', 'cita_id', 'profesional_id', 'etapa', 'estado', 'resolucion',
                              'creada_en', 'resuelta_por', 'resuelta_en'),
    'saldo_inicio': ('id', 'ultimo_cierre_id'),
}
_SQL = {'zona_sectores': _sectores, 'turno_salidas': _salidas, 'propuesta_ventanas': _ventanas,
        'prof_obligaciones': _obligaciones, 'prof_abonos': _abonos, 'prof_obligacion_movs': _movs,
        'prof_pausas': _pausas, 'solicitudes_afectadas': _afectadas, 'saldo_inicio': _inicio}


def respaldo(conn):
    """{tabla: [filas]} de todas las tablas de 0022 (recuperación local; incluye saldo_inicio)."""
    return {t: [[f[i] for i in range(len(c))] for f in conn.execute(f"SELECT {', '.join(c)} FROM {t} ORDER BY 1").fetchall()]
            for t, c in COLS.items()}


def vaciar(conn):
    """SOLO bases temporales, después de `respaldo`: deja las tablas sin datos para poder revertir."""
    for t in reversed(list(COLS)):
        if t != 'saldo_inicio':
            conn.execute(f'DELETE FROM {t}')
    conn.commit()


def restaurar(conn, datos, motor):
    """Escribe un respaldo en tablas VACÍAS (nunca pisa datos). Conserva identificadores y la marca de inicio."""
    if any(conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in COLS if t != 'saldo_inicio'):
        raise MigracionBloqueada('las tablas ya tienen datos: no se restaura encima')
    n = 0
    try:
        for t, c in COLS.items():
            for f in datos.get(t, []):
                if t == 'saldo_inicio':
                    conn.execute('UPDATE saldo_inicio SET ultimo_cierre_id=? WHERE id=1', (f[1],))
                    continue
                conn.execute(f"INSERT INTO {t} ({', '.join(c)}) VALUES ({', '.join('?' * len(c))})", tuple(f))
                n += 1
            if motor == 'postgres' and 'id' in c and t != 'saldo_inicio' and datos.get(t):
                conn.execute(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), (SELECT MAX(id) FROM {t}))")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return n


MIGRACION = Migracion('0022', 'eleccion_y_saldos', {t: (set(COLS[t]), _SQL[t]) for t in COLS},
                      requiere=('0003', '0008', '0012', '0013', '0014', '0016', '0020'), semilla=('saldo_inicio',),
                      extra_subida=_subida)         # la marca de inicio va en la misma transacción
exportar(MIGRACION, globals())
