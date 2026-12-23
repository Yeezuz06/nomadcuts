"""
Migración 0023 (UX-04.1): sector exacto de cada solicitud, causa de cada reanudación y consultas de cobertura.

  cita_sectores         sector REVISADO que el cliente eligió y zona efectiva en ese momento. Las citas anteriores no
                        tienen fila: su sector queda desconocido; nunca se deduce de la dirección.
  pausa_cierres         por qué terminó una pausa por saldo (abono verificado, revisión, corrección, devolución o
                        anulación), con importe y autor. Que un saldo deje de ser exigible no significa que se pagara.
  consultas_cobertura   demanda sin cobertura, agregada: día, sector si se conoce y motivo. Sin nombre, teléfono ni texto libre.

revertir() se niega si hay datos. `respaldo()` / `restaurar()` permiten una recuperación LOCAL documentada.
"""

from migraciones._base import Migracion, exportar, pk, recuperacion

COLS = {
    'cita_sectores': ('cita_id', 'sector_id', 'etiqueta', 'zona_id', 'registrado_en'),
    'pausa_cierres': ('pausa_id', 'causa', 'importe_centavos', 'actor', 'en'),
    'consultas_cobertura': ('id', 'dia', 'sector_id', 'motivo', 'servicio', 'clave', 'creado_en'),
}
_SQL = {
    'cita_sectores': lambda m: ["""CREATE TABLE cita_sectores (
    cita_id       INTEGER PRIMARY KEY REFERENCES citas(id),
    sector_id     INTEGER NOT NULL REFERENCES zona_sectores(id),
    etiqueta      TEXT    NOT NULL,
    zona_id       INTEGER NOT NULL REFERENCES zonas(id),
    registrado_en TEXT    NOT NULL
)"""],
    'pausa_cierres': lambda m: ["""CREATE TABLE pausa_cierres (
    pausa_id         INTEGER PRIMARY KEY REFERENCES prof_pausas(id),
    causa            TEXT    NOT NULL CHECK (causa IN ('abono_verificado', 'revision', 'correccion', 'devolucion', 'anulacion')),
    importe_centavos INTEGER NOT NULL CHECK (importe_centavos >= 0),
    actor            TEXT    NOT NULL,
    en               TEXT    NOT NULL
)"""],
    'consultas_cobertura': lambda m: [f"""CREATE TABLE consultas_cobertura (
    id        {pk(m)},
    dia       TEXT    NOT NULL,
    sector_id INTEGER NULL REFERENCES zona_sectores(id),
    motivo    TEXT    NOT NULL CHECK (motivo IN ('desconocido', 'cerrado', 'sin_persona')),
    servicio  TEXT    NOT NULL DEFAULT '',
    clave     TEXT    NOT NULL UNIQUE,
    creado_en TEXT    NOT NULL
)"""],
}

respaldo, vaciar, restaurar = recuperacion(COLS)
MIGRACION = Migracion('0023', 'sector_y_causas', {t: (set(COLS[t]), _SQL[t]) for t in COLS}, requiere=('0022',))
exportar(MIGRACION, globals())
