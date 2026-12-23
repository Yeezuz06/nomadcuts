"""
Migración 0026: solicitudes de barberos y foto de perfil.

  postulaciones          lo que envía un barbero desde el formulario público. Nada de esto es visible fuera del panel.
  postulacion_imagenes   foto de perfil y trabajos adjuntos, con lo declarado sobre los clientes que aparecen.
  perfil_fotos           cuál de las imágenes del portafolio es la foto de perfil de cada profesional.

No modifica datos existentes. revertir() se niega si hay filas.
"""
from migraciones._base import Migracion, exportar, pk, recuperacion

COLS = {
    'postulaciones': ('id', 'clave', 'nombre', 'telefono', 'sectores', 'experiencia', 'servicios', 'especialidades', 'descripcion',
                      'instagram', 'autoriza_en', 'estado', 'nota', 'profesional_id', 'creada_en', 'revisada_por', 'revisada_en'),
    'postulacion_imagenes': ('id', 'postulacion_id', 'tipo', 'archivo', 'aparece_cliente', 'autoriza_cliente'),
    'perfil_fotos': ('profesional_id', 'imagen_id', 'elegida_por', 'elegida_en'),
}
_SQL = {
    'postulaciones': lambda m: [f"""CREATE TABLE postulaciones (
    id             {pk(m)},
    clave          TEXT    NOT NULL UNIQUE,
    nombre         TEXT    NOT NULL CHECK (length(trim(nombre)) >= 2),
    telefono       TEXT    NOT NULL,
    sectores       TEXT    NOT NULL DEFAULT '',
    experiencia    INTEGER NOT NULL CHECK (experiencia BETWEEN 0 AND 60),
    servicios      TEXT    NOT NULL,
    especialidades TEXT    NOT NULL DEFAULT '',
    descripcion    TEXT    NOT NULL DEFAULT '',
    instagram      TEXT    NOT NULL DEFAULT '',
    autoriza_en    TEXT    NOT NULL,
    estado         TEXT    NOT NULL DEFAULT 'enviada' CHECK (estado IN ('enviada', 'aprobada', 'rechazada')),
    nota           TEXT    NOT NULL DEFAULT '',
    profesional_id INTEGER NULL REFERENCES profesionales(id),
    creada_en      TEXT    NOT NULL,
    revisada_por   TEXT    NULL,
    revisada_en    TEXT    NULL,
    CHECK (estado <> 'aprobada' OR profesional_id IS NOT NULL),
    CHECK (estado = 'enviada' OR revisada_en IS NOT NULL)
)""", 'CREATE INDEX ix_postulaciones_estado ON postulaciones (estado, id)'],
    'postulacion_imagenes': lambda m: [f"""CREATE TABLE postulacion_imagenes (
    id               {pk(m)},
    postulacion_id   INTEGER NOT NULL REFERENCES postulaciones(id),
    tipo             TEXT    NOT NULL CHECK (tipo IN ('perfil', 'trabajo')),
    archivo          TEXT    NOT NULL UNIQUE,
    aparece_cliente  INTEGER NOT NULL DEFAULT 0 CHECK (aparece_cliente IN (0, 1)),
    autoriza_cliente INTEGER NOT NULL DEFAULT 0 CHECK (autoriza_cliente IN (0, 1)),
    CHECK (aparece_cliente = 0 OR autoriza_cliente = 1)
)""", 'CREATE INDEX ix_postulacion_imagenes ON postulacion_imagenes (postulacion_id)'],
    'perfil_fotos': lambda m: ["""CREATE TABLE perfil_fotos (
    profesional_id INTEGER PRIMARY KEY REFERENCES profesionales(id),
    imagen_id      INTEGER NOT NULL UNIQUE REFERENCES perfil_imagenes(id),
    elegida_por    TEXT    NOT NULL,
    elegida_en     TEXT    NOT NULL
)"""],
}

respaldo, vaciar, restaurar = recuperacion(COLS)
MIGRACION = Migracion('0026', 'postulaciones', {t: (set(COLS[t]), _SQL[t]) for t in COLS}, requiere=('0016',))
exportar(MIGRACION, globals())
