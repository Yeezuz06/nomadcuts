"""
Migración 0027: niveles de precio.

  perfil_niveles   nivel de cada profesional ('base' | 'pro'). Sin fila = 'base'. Solo lo cambia NomadCuts.
  cita_niveles     nivel y precio de lista con que se pidió cada cita, para explicar el total aunque el nivel cambie después.

No modifica datos existentes. revertir() se niega si hay filas.
"""
from migraciones._base import Migracion, exportar, recuperacion

COLS = {
    'perfil_niveles': ('profesional_id', 'nivel', 'elegido_por', 'elegido_en'),
    'cita_niveles': ('cita_id', 'nivel', 'lista_centavos'),
}
_SQL = {
    'perfil_niveles': lambda m: ["""CREATE TABLE perfil_niveles (
    profesional_id INTEGER PRIMARY KEY REFERENCES profesionales(id),
    nivel          TEXT    NOT NULL CHECK (nivel IN ('base', 'pro')),
    elegido_por    TEXT    NOT NULL,
    elegido_en     TEXT    NOT NULL
)"""],
    'cita_niveles': lambda m: ["""CREATE TABLE cita_niveles (
    cita_id        INTEGER PRIMARY KEY REFERENCES citas(id),
    nivel          TEXT    NOT NULL CHECK (nivel IN ('base', 'pro')),
    lista_centavos INTEGER NOT NULL CHECK (lista_centavos >= 0)
)"""],
}

respaldo, vaciar, restaurar = recuperacion(COLS)
MIGRACION = Migracion('0027', 'niveles', {t: (set(COLS[t]), _SQL[t]) for t in COLS}, requiere=('0016',))
exportar(MIGRACION, globals())
