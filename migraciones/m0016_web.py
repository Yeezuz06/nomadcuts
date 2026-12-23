"""
Migración 0016: web pública nueva, área del cliente y avisos simulados (documento maestro · W1/W2).

  perfiles_publicos   ficha pública de un profesional: SOLO se muestra con autorización del profesional y aprobación
                      administrativa. Sin teléfono, correo, notas internas ni motivos de suspensión.
  perfil_imagenes     portafolio: cada imagen con su autorización registrada (y la del cliente si aparece alguien);
                      publicar exige ambas; se puede retirar en cualquier momento (queda el historial).
  accesos_cita        acceso limitado a UNA cita (reserva sin cuenta). Solo se guarda el hash del token.
  cuentas_cliente     cuenta opcional. Se vincula a un teléfono SOLO tras verificar un código entregado a ese número
                      (en local: bandeja simulada). Saber el teléfono no da acceso.
  codigos_cliente     códigos de verificación (hash, caducidad, intentos, un solo uso).
  cliente_decisiones  el cliente acepta o rechaza al profesional propuesto. Aceptar usa la conformidad de 02B.1
                      (no se duplica); rechazar conserva la solicitud y el abono mientras Jesús busca alternativa.
  avisos              bandeja interna + cola SIMULADA: un aviso por evento, destinatario y canal (UNIQUE clave);
                      un cambio invalida los recordatorios pendientes. Nunca se envía nada real.

· No toca tablas existentes. revertir() se niega si hay datos.
"""

from migraciones._base import Migracion, exportar, pk


def _perfiles(m):
    return ["""CREATE TABLE perfiles_publicos (
    profesional_id   INTEGER PRIMARY KEY REFERENCES profesionales(id),
    slug             TEXT    NOT NULL UNIQUE,
    nombre_publico   TEXT    NOT NULL,
    descripcion      TEXT    NOT NULL DEFAULT '',
    especialidades   TEXT    NOT NULL DEFAULT '',
    autoriza         INTEGER NOT NULL DEFAULT 0 CHECK (autoriza IN (0, 1)),
    autoriza_en      TEXT    NULL,
    estado           TEXT    NOT NULL DEFAULT 'borrador' CHECK (estado IN ('borrador', 'aprobado', 'retirado')),
    revisado_por     TEXT    NULL,
    revisado_en      TEXT    NULL,
    actualizado_en   TEXT    NOT NULL,
    CHECK (estado <> 'aprobado' OR autoriza = 1)
)"""]


def _imagenes(m):
    return [f"""CREATE TABLE perfil_imagenes (
    id                  {pk(m)},
    profesional_id      INTEGER NOT NULL REFERENCES profesionales(id),
    archivo             TEXT    NOT NULL UNIQUE,
    descripcion         TEXT    NOT NULL DEFAULT '',
    autoriza_profesional INTEGER NOT NULL DEFAULT 0 CHECK (autoriza_profesional IN (0, 1)),
    aparece_cliente     INTEGER NOT NULL DEFAULT 0 CHECK (aparece_cliente IN (0, 1)),
    autoriza_cliente    INTEGER NOT NULL DEFAULT 0 CHECK (autoriza_cliente IN (0, 1)),
    autorizacion_nota   TEXT    NOT NULL DEFAULT '',
    estado              TEXT    NOT NULL DEFAULT 'pendiente' CHECK (estado IN ('pendiente', 'publicada', 'retirada')),
    subida_por          TEXT    NOT NULL,
    subida_en           TEXT    NOT NULL,
    revisado_por        TEXT    NULL,
    revisado_en         TEXT    NULL,
    CHECK (estado <> 'publicada' OR (autoriza_profesional = 1 AND (aparece_cliente = 0 OR autoriza_cliente = 1)))
)"""]


def _accesos(m):
    return [f"""CREATE TABLE accesos_cita (
    id          {pk(m)},
    cita_id     INTEGER NOT NULL REFERENCES citas(id),
    token_hash  TEXT    NOT NULL UNIQUE,
    creado_en   TEXT    NOT NULL,
    expira_en   TEXT    NOT NULL,
    revocado_en TEXT    NULL
)""", "CREATE INDEX ix_accesos_cita ON accesos_cita (cita_id)"]


def _cuentas(m):
    return [f"""CREATE TABLE cuentas_cliente (
    id            {pk(m)},
    tel           TEXT    NOT NULL UNIQUE,
    nombre        TEXT    NOT NULL DEFAULT '',
    clave_hash    TEXT    NOT NULL,
    verificada_en TEXT    NOT NULL,
    creada_en     TEXT    NOT NULL,
    version       INTEGER NOT NULL DEFAULT 1
)"""]


def _codigos(m):
    return [f"""CREATE TABLE codigos_cliente (
    id          {pk(m)},
    tel         TEXT    NOT NULL,
    codigo_hash TEXT    NOT NULL,
    creado_en   TEXT    NOT NULL,
    expira_en   TEXT    NOT NULL,
    usado_en    TEXT    NULL,
    intentos    INTEGER NOT NULL DEFAULT 0
)""", "CREATE INDEX ix_codigos_tel ON codigos_cliente (tel)"]


def _decisiones(m):
    return [f"""CREATE TABLE cliente_decisiones (
    id           {pk(m)},
    cita_id      INTEGER NOT NULL REFERENCES citas(id),
    propuesta_id INTEGER NOT NULL REFERENCES propuestas(id),
    decision     TEXT    NOT NULL CHECK (decision IN ('acepta', 'rechaza')),
    nota         TEXT    NOT NULL DEFAULT '',
    origen       TEXT    NOT NULL,
    en           TEXT    NOT NULL,
    UNIQUE (propuesta_id, decision)
)"""]


def _avisos(m):
    return [f"""CREATE TABLE avisos (
    id            {pk(m)},
    evento        TEXT    NOT NULL,
    cita_id       INTEGER NULL REFERENCES citas(id),
    destinatario  TEXT    NOT NULL,
    canal         TEXT    NOT NULL CHECK (canal IN ('bandeja', 'whatsapp_simulado', 'correo_simulado')),
    clave         TEXT    NOT NULL UNIQUE,
    texto         TEXT    NOT NULL,
    privado       INTEGER NOT NULL DEFAULT 0 CHECK (privado IN (0, 1)),
    estado        TEXT    NOT NULL DEFAULT 'pendiente' CHECK (estado IN ('pendiente', 'simulado', 'invalidado')),
    creado_en     TEXT    NOT NULL,
    entregado_en  TEXT    NULL,
    invalidado_en TEXT    NULL
)""", "CREATE INDEX ix_avisos_cita ON avisos (cita_id, estado)"]


MIGRACION = Migracion('0016', 'web', {
    'perfiles_publicos': ({'profesional_id', 'slug', 'nombre_publico', 'descripcion', 'especialidades', 'autoriza',
                           'autoriza_en', 'estado', 'revisado_por', 'revisado_en', 'actualizado_en'}, _perfiles),
    'perfil_imagenes': ({'id', 'profesional_id', 'archivo', 'descripcion', 'autoriza_profesional', 'aparece_cliente',
                         'autoriza_cliente', 'autorizacion_nota', 'estado', 'subida_por', 'subida_en', 'revisado_por',
                         'revisado_en'}, _imagenes),
    'accesos_cita': ({'id', 'cita_id', 'token_hash', 'creado_en', 'expira_en', 'revocado_en'}, _accesos),
    'cuentas_cliente': ({'id', 'tel', 'nombre', 'clave_hash', 'verificada_en', 'creada_en', 'version'}, _cuentas),
    'codigos_cliente': ({'id', 'tel', 'codigo_hash', 'creado_en', 'expira_en', 'usado_en', 'intentos'}, _codigos),
    'cliente_decisiones': ({'id', 'cita_id', 'propuesta_id', 'decision', 'nota', 'origen', 'en'}, _decisiones),
    'avisos': ({'id', 'evento', 'cita_id', 'destinatario', 'canal', 'clave', 'texto', 'privado', 'estado', 'creado_en',
                'entregado_en', 'invalidado_en'}, _avisos),
}, requiere=('0005', '0008'))
exportar(MIGRACION, globals())
