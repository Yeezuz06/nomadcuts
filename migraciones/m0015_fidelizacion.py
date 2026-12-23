"""
Migración 0015: fidelización y embudo (documento maestro · N3).

  cliente_preferencias  profesional favorito, servicio y zona preferidos (por teléfono normalizado). Sin datos de
                        salud ni notas libres: solo lo que el cliente elige para reservar más rápido.
  embudo_diario         contadores AGREGADOS por día y paso (visita, inicio de reserva). Sin cookies, sin IP,
                        sin identificadores: solo un número por día.

· La Tarjeta Nómada NO tiene tabla: sus sellos se derivan de las visitas completadas (ver crm y fidelizacion).
· No toca citas, clientes ni contacto_preferencias («No contactar» sigue en 0004). revertir() se niega si hay datos.
"""

from migraciones._base import Migracion, exportar


def _prefs(m):
    return ["""CREATE TABLE cliente_preferencias (
    tel                     TEXT    PRIMARY KEY,
    profesional_favorito_id INTEGER NULL REFERENCES profesionales(id),
    servicio_favorito       TEXT    NULL,
    zona_id                 INTEGER NULL REFERENCES zonas(id),
    actualizado_por         TEXT    NOT NULL,
    actualizado_en          TEXT    NOT NULL
)"""]


def _embudo(m):
    return ["""CREATE TABLE embudo_diario (
    dia  TEXT    NOT NULL,
    paso TEXT    NOT NULL CHECK (paso IN ('visita', 'inicio_reserva')),
    n    INTEGER NOT NULL DEFAULT 0 CHECK (n >= 0),
    PRIMARY KEY (dia, paso)
)"""]


MIGRACION = Migracion('0015', 'fidelizacion', {
    'cliente_preferencias': ({'tel', 'profesional_favorito_id', 'servicio_favorito', 'zona_id', 'actualizado_por',
                              'actualizado_en'}, _prefs),
    'embudo_diario': ({'dia', 'paso', 'n'}, _embudo),
}, requiere=('0004', '0005', '0011'))
exportar(MIGRACION, globals())
