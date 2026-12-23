"""
Migración 0025 (UX-05.1): decisiones de consentimiento, origen de la dirección del perfil y medición separada.

  estilo_decisiones      una fila por decisión de compartir o retirar «Mi estilo» en una cita. `revision` avanza siempre: un
                         formulario abierto antes de la última decisión ya no vale. Sin el texto de la ficha.
  perfil_direcciones     constancia de que la dirección del PERFIL (clientes.direccion) se puede reutilizar: quién la anotó y
                         para qué. Sin fila, es un dato histórico que no se ofrece a nadie. No guarda la dirección.
  repeticion_medida      selección inicial, motivos al empezar, pasos posteriores y resultado de cada intento. Los intentos
                         anteriores no tienen fila: «sin medición suficiente».
  visita_acreditaciones  una persona revisó una visita sin cierre ni prestador registrados y acredita quién la hizo.
  coste_no_aplica        categoría de coste que NO corresponde a esa cita (distinto de $0 y de «no se sabe»).

No modifica ni completa datos existentes. revertir() se niega si hay filas.
"""
from migraciones._base import Migracion, exportar, pk, recuperacion

COLS = {
    'estilo_decisiones': ('id', 'cita_id', 'cuenta_id', 'revision', 'accion', 'profesional_id', 'propuesta_id', 'resp_version',
                          'estilo_version', 'en'),
    'perfil_direcciones': ('tel', 'finalidad', 'registrado_por', 'registrado_en'),
    'repeticion_medida': ('clave', 'causas_inicio', 'fecha_ini', 'hora_ini', 'sector_ini', 'profesional_ini', 'pasos',
                          'fecha_fin', 'hora_fin', 'sector_fin', 'profesional_fin'),
    'visita_acreditaciones': ('cita_id', 'profesional_id', 'motivo', 'registrado_por', 'registrado_en'),
    'coste_no_aplica': ('cita_id', 'categoria', 'registrado_por', 'registrado_en'),
}
_SQL = {
    'estilo_decisiones': lambda m: [f"""CREATE TABLE estilo_decisiones (
    id             {pk(m)},
    cita_id        INTEGER NOT NULL REFERENCES citas(id),
    cuenta_id      INTEGER NOT NULL REFERENCES cuentas_cliente(id),
    revision       INTEGER NOT NULL CHECK (revision >= 1),
    accion         TEXT    NOT NULL CHECK (accion IN ('compartir', 'retirar')),
    profesional_id INTEGER NULL REFERENCES profesionales(id),
    propuesta_id   INTEGER NOT NULL DEFAULT 0,
    resp_version   INTEGER NOT NULL DEFAULT 0,
    estilo_version INTEGER NOT NULL DEFAULT 0,
    en             TEXT    NOT NULL,
    UNIQUE (cita_id, revision),
    CHECK (accion = 'retirar' OR profesional_id IS NOT NULL)
)"""],
    'perfil_direcciones': lambda m: ["""CREATE TABLE perfil_direcciones (
    tel            TEXT PRIMARY KEY REFERENCES clientes(tel),
    finalidad      TEXT NOT NULL CHECK (finalidad IN ('reutilizar_con_permiso')),
    registrado_por TEXT NOT NULL,
    registrado_en  TEXT NOT NULL
)"""],
    'repeticion_medida': lambda m: ["""CREATE TABLE repeticion_medida (
    clave           TEXT PRIMARY KEY REFERENCES repeticion_intentos(clave),
    causas_inicio   TEXT NOT NULL DEFAULT '',
    fecha_ini       TEXT NOT NULL DEFAULT '',
    hora_ini        TEXT NOT NULL DEFAULT '',
    sector_ini      INTEGER NULL,
    profesional_ini INTEGER NULL,
    pasos           TEXT NOT NULL DEFAULT '',
    fecha_fin       TEXT NULL,
    hora_fin        TEXT NULL,
    sector_fin      INTEGER NULL,
    profesional_fin INTEGER NULL
)"""],
    'visita_acreditaciones': lambda m: ["""CREATE TABLE visita_acreditaciones (
    cita_id        INTEGER PRIMARY KEY REFERENCES citas(id),
    profesional_id INTEGER NOT NULL REFERENCES profesionales(id),
    motivo         TEXT    NOT NULL CHECK (trim(motivo) <> ''),
    registrado_por TEXT    NOT NULL,
    registrado_en  TEXT    NOT NULL
)"""],
    'coste_no_aplica': lambda m: ["""CREATE TABLE coste_no_aplica (
    cita_id        INTEGER NOT NULL REFERENCES citas(id),
    categoria      TEXT    NOT NULL CHECK (categoria IN ('cobro', 'operacion', 'captacion', 'promocion', 'tiempo')),
    registrado_por TEXT    NOT NULL,
    registrado_en  TEXT    NOT NULL,
    PRIMARY KEY (cita_id, categoria)
)"""],
}

respaldo, vaciar, restaurar = recuperacion(COLS)
MIGRACION = Migracion('0025', 'consentimiento_y_medicion', {t: (set(COLS[t]), _SQL[t]) for t in COLS}, requiere=('0024',))
exportar(MIGRACION, globals())
