"""
Migración 0024 (UX-05): repetición, frecuencia de regreso, «Mi estilo» con permiso por cita y medición mínima.

Dueño de cada registro y qué pasa al eliminarlo
  cuenta_retorno          CLIENTE. Cada cuánto quiere volver y, aparte, si permite un recordatorio. Sin fila = no ha decidido.
  cuenta_direcciones      CLIENTE. Dirección que autorizó reutilizar, unida a su sector. Se borra de verdad.
  cuenta_estilos          CLIENTE. Ficha de texto por servicio. Se borra de verdad; no queda copia del texto.
  cuenta_estilo_control   versión monótona de las fichas de la cuenta: una pestaña vieja no revive lo borrado.
  estilo_permisos         CLIENTE. Un permiso por cita, para UNA persona y UNA versión. Retirarlo es inmediato.
  cuenta_eventos          rastro mínimo de permisos y borrados (qué, cuándo). Nunca el texto personal.
  repeticion_intentos     NomadCuts. Intentos desde la tarjeta de repetir y, si terminó, la cita creada (única).
  retorno_ciclos          NomadCuts. Un recordatorio como máximo por teléfono y visita de referencia, sea cual sea el canal.
  coste_categorias        NomadCuts. Detalle de un coste ya registrado en cita_costes (0019). Enlace lógico, sin clave
                          foránea, para no cambiar cómo se revierte la 0019.
  gestion_tiempos         NomadCuts. Minutos de gestión, para medir la carga de Jesús.

Las personas existentes empiezan sin filas: sin permisos ni estilo inventados. revertir() se niega si hay datos.
"""

from migraciones._base import Migracion, exportar, pk, recuperacion

COLS = {
    'cuenta_retorno': ('cuenta_id', 'dias', 'aviso', 'canal', 'pospuesto_hasta', 'version', 'actualizado_en'),
    'cuenta_direcciones': ('cuenta_id', 'direccion', 'sector_id', 'actualizado_en'),
    'cuenta_estilos': ('id', 'cuenta_id', 'servicio', 'nombre', 'laterales', 'superior', 'barba', 'acabado', 'nota',
                       'referencia_cita_id', 'version', 'actualizado_en'),
    'cuenta_estilo_control': ('cuenta_id', 'version'),
    'estilo_permisos': ('cita_id', 'cuenta_id', 'profesional_id', 'servicio', 'estilo_version', 'resp_version', 'estado',
                        'creado_en', 'revocado_en'),
    'cuenta_eventos': ('id', 'cuenta_id', 'cita_id', 'accion', 'actor', 'en'),
    'repeticion_intentos': ('clave', 'cuenta_id', 'origen_cita_id', 'servicio', 'fecha', 'hora', 'sector_id',
                            'profesional_id', 'elegible', 'causas', 'iniciado_en', 'cita_id', 'completado_en'),
    'retorno_ciclos': ('tel', 'ref_fecha', 'cuenta_id', 'aviso_id', 'pref_version', 'vuelta', 'preparado_en'),
    'coste_categorias': ('coste_id', 'categoria'),
    'gestion_tiempos': ('id', 'cita_id', 'motivo', 'minutos', 'registrado_por', 'registrado_en'),
}
_SQL = {
    'cuenta_retorno': lambda m: ["""CREATE TABLE cuenta_retorno (
    cuenta_id       INTEGER PRIMARY KEY REFERENCES cuentas_cliente(id),
    dias            INTEGER NULL CHECK (dias IS NULL OR dias IN (15, 21, 30, 45)),
    aviso           INTEGER NOT NULL DEFAULT 0 CHECK (aviso IN (0, 1)),
    canal           TEXT    NOT NULL DEFAULT 'whatsapp' CHECK (canal IN ('whatsapp')),
    pospuesto_hasta TEXT    NULL,
    version         INTEGER NOT NULL CHECK (version >= 1),
    actualizado_en  TEXT    NOT NULL,
    CHECK (dias IS NOT NULL OR aviso = 0)
)"""],
    'cuenta_direcciones': lambda m: ["""CREATE TABLE cuenta_direcciones (
    cuenta_id      INTEGER PRIMARY KEY REFERENCES cuentas_cliente(id),
    direccion      TEXT    NOT NULL,
    sector_id      INTEGER NOT NULL REFERENCES zona_sectores(id),
    actualizado_en TEXT    NOT NULL
)"""],
    'cuenta_estilos': lambda m: [f"""CREATE TABLE cuenta_estilos (
    id                 {pk(m)},
    cuenta_id          INTEGER NOT NULL REFERENCES cuentas_cliente(id),
    servicio           TEXT    NOT NULL,
    nombre             TEXT    NOT NULL DEFAULT '',
    laterales          TEXT    NOT NULL DEFAULT '',
    superior           TEXT    NOT NULL DEFAULT '',
    barba              TEXT    NOT NULL DEFAULT '',
    acabado            TEXT    NOT NULL DEFAULT '',
    nota               TEXT    NOT NULL DEFAULT '',
    referencia_cita_id INTEGER NULL REFERENCES citas(id),
    version            INTEGER NOT NULL,
    actualizado_en     TEXT    NOT NULL,
    UNIQUE (cuenta_id, servicio)
)"""],
    'cuenta_estilo_control': lambda m: ["""CREATE TABLE cuenta_estilo_control (
    cuenta_id INTEGER PRIMARY KEY REFERENCES cuentas_cliente(id),
    version   INTEGER NOT NULL CHECK (version >= 1)
)"""],
    'estilo_permisos': lambda m: ["""CREATE TABLE estilo_permisos (
    cita_id        INTEGER PRIMARY KEY REFERENCES citas(id),
    cuenta_id      INTEGER NOT NULL REFERENCES cuentas_cliente(id),
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    servicio       TEXT    NOT NULL,
    estilo_version INTEGER NOT NULL,
    resp_version   INTEGER NOT NULL DEFAULT 0,
    estado         TEXT    NOT NULL CHECK (estado IN ('activo', 'revocado')),
    creado_en      TEXT    NOT NULL,
    revocado_en    TEXT    NULL
)"""],
    'cuenta_eventos': lambda m: [f"""CREATE TABLE cuenta_eventos (
    id        {pk(m)},
    cuenta_id INTEGER NOT NULL REFERENCES cuentas_cliente(id),
    cita_id   INTEGER NULL REFERENCES citas(id),
    accion    TEXT    NOT NULL CHECK (accion IN ('estilo_guardado', 'estilo_borrado', 'permiso_dado', 'permiso_retirado',
                      'aviso_permitido', 'aviso_retirado', 'direccion_guardada', 'direccion_borrada')),
    actor     TEXT    NOT NULL,
    en        TEXT    NOT NULL
)"""],
    'repeticion_intentos': lambda m: ["""CREATE TABLE repeticion_intentos (
    clave          TEXT    PRIMARY KEY,
    cuenta_id      INTEGER NOT NULL REFERENCES cuentas_cliente(id),
    origen_cita_id INTEGER NOT NULL REFERENCES citas(id),
    servicio       TEXT    NOT NULL,
    fecha          TEXT    NOT NULL DEFAULT '',
    hora           TEXT    NOT NULL DEFAULT '',
    sector_id      INTEGER NULL REFERENCES zona_sectores(id),
    profesional_id INTEGER NULL REFERENCES profesionales(id),
    elegible       INTEGER NOT NULL CHECK (elegible IN (0, 1)),
    causas         TEXT    NOT NULL DEFAULT '',
    iniciado_en    TEXT    NOT NULL,
    cita_id        INTEGER NULL UNIQUE REFERENCES citas(id),
    completado_en  TEXT    NULL
)""", 'CREATE INDEX ix_repeticion_cuenta ON repeticion_intentos (cuenta_id, origen_cita_id)'],
    'retorno_ciclos': lambda m: ["""CREATE TABLE retorno_ciclos (
    tel          TEXT    NOT NULL,
    ref_fecha    TEXT    NOT NULL,
    cuenta_id    INTEGER NOT NULL REFERENCES cuentas_cliente(id),
    aviso_id     INTEGER NULL REFERENCES avisos(id),
    pref_version INTEGER NOT NULL,
    vuelta       INTEGER NOT NULL DEFAULT 1,
    preparado_en TEXT    NOT NULL,
    PRIMARY KEY (tel, ref_fecha)
)"""],
    'coste_categorias': lambda m: ["""CREATE TABLE coste_categorias (
    coste_id  INTEGER PRIMARY KEY,
    categoria TEXT    NOT NULL CHECK (categoria IN ('cobro', 'operacion', 'captacion', 'promocion', 'tiempo'))
)"""],
    'gestion_tiempos': lambda m: [f"""CREATE TABLE gestion_tiempos (
    id             {pk(m)},
    cita_id        INTEGER NOT NULL REFERENCES citas(id),
    motivo         TEXT    NOT NULL CHECK (motivo IN ('gestion', 'intento_fallido', 'incidencia', 'traslado')),
    minutos        INTEGER NOT NULL CHECK (minutos BETWEEN 1 AND 1440),
    registrado_por TEXT    NOT NULL,
    registrado_en  TEXT    NOT NULL
)"""],
}

respaldo, vaciar, restaurar = recuperacion(COLS)
MIGRACION = Migracion('0024', 'recurrencia', {t: (set(COLS[t]), _SQL[t]) for t in COLS},
                      requiere=('0004', '0015', '0016', '0019', '0022', '0023'))
exportar(MIGRACION, globals())
