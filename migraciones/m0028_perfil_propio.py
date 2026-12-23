"""
Migración 0028: el barbero crea su propio perfil.

  postulacion_perfiles   zonas, días y horas que eligió, y su acceso (usuario = su WhatsApp; solo se guarda el hash de la contraseña).
  fotos_guardadas        el archivo de cada foto dentro de la base: el disco del servidor se vacía en cada publicación.

No modifica datos existentes. revertir() se niega si hay filas.
"""
from migraciones._base import Migracion, exportar, recuperacion

COLS = {
    'postulacion_perfiles': ('postulacion_id', 'zonas', 'semana', 'usuario', 'clave_hash', 'actualizado_en'),
    'fotos_guardadas': ('archivo', 'contenido', 'creada_en'),
}
_SQL = {
    'postulacion_perfiles': lambda m: ["""CREATE TABLE postulacion_perfiles (
    postulacion_id INTEGER PRIMARY KEY REFERENCES postulaciones(id),
    zonas          TEXT    NOT NULL,
    semana         TEXT    NOT NULL,
    usuario        TEXT    NOT NULL UNIQUE,
    clave_hash     TEXT    NOT NULL CHECK (clave_hash <> ''),
    actualizado_en TEXT    NOT NULL
)"""],
    'fotos_guardadas': lambda m: [f"""CREATE TABLE fotos_guardadas (
    archivo   TEXT PRIMARY KEY,
    contenido {'BYTEA' if m == 'postgres' else 'BLOB'} NOT NULL,
    creada_en TEXT NOT NULL
)"""],
}

respaldo, vaciar, restaurar = recuperacion(COLS)
MIGRACION = Migracion('0028', 'perfil_propio', {t: (set(COLS[t]), _SQL[t]) for t in COLS}, requiere=('0011', '0026'))
exportar(MIGRACION, globals())
