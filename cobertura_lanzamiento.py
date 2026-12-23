"""
Cobertura de lanzamiento (22/12/2026): los sectores que Jesús indicó más los que el sitio ya anuncia.

· Es una carga EXPLÍCITA: no se ejecuta al arrancar la aplicación. Repetirla no duplica nada ni pisa lo que se haya
  editado en «Zonas, traslados y servicios».
· Cargar no es vender: cada sector entra CERRADO y se abre uno a uno (UX-04.1).
· Los minutos de traslado NO se inventan: quedan vacíos hasta medirlos. Con ellos vacíos no se afirma cercanía y dos citas
  seguidas en zonas distintas pasan a revisión manual.
· Recargo $0 en todas hasta que Jesús decida otra cosa. Agrupar por zona es una propuesta operativa editable.
"""

ZONAS = (('centro', 'Centro'), ('costa', 'Costa y Santa María'), ('brisas', 'Brisas'), ('clayton', 'Clayton y Albrook'),
         ('norte-ciudad', 'Betania y El Dorado'),       # NO es la zona ficticia «norte» de la demo
         ('juan-diaz', 'Juan Díaz'), ('panama-este', 'Tocumen, Don Bosco y Las Mañanitas'), ('este-ciudad', 'Río Abajo y Pedregal'),
         ('san-miguelito', 'San Miguelito'), ('afueras', 'Afueras de la ciudad'))
SECTORES = (
    # Indicados por Jesús
    ('Brisas del Golf', 'sector', 'brisas'), ('Brisas del Norte', 'sector', 'brisas'),
    ('Versalles', 'sector', 'costa'), ('Costa Sur', 'sector', 'costa'), ('Santa María', 'sector', 'costa'),
    ('Clayton', 'sector', 'clayton'),
    # Ciudad de Panamá: los que el sitio ya anuncia
    ('Costa del Este', 'sector', 'costa'), ('Albrook', 'sector', 'clayton'), ('San Francisco', 'corregimiento', 'centro'),
    ('Punta Pacífica', 'sector', 'centro'), ('Paitilla', 'sector', 'centro'), ('Bella Vista', 'corregimiento', 'centro'),
    ('El Cangrejo', 'barrio', 'centro'), ('Obarrio', 'barrio', 'centro'),
    ('El Dorado', 'sector', 'norte-ciudad'), ('Condado del Rey', 'sector', 'norte-ciudad'),
    # Donde Jesús ya ha tenido clientes (22/12/2026)
    ('Vía España', 'sector', 'centro'),
    # Los demás corregimientos del distrito de Panamá (26 en total, con los de arriba)
    *((n, 'corregimiento', z) for z, ns in (
        ('centro', ('Calidonia', 'San Felipe', 'Santa Ana', 'El Chorrillo', 'Curundú')), ('norte-ciudad', ('Betania', 'Pueblo Nuevo')),
        ('clayton', ('Ancón',)), ('este-ciudad', ('Parque Lefevre', 'Río Abajo', 'Pedregal')), ('juan-diaz', ('Juan Díaz',)),
        ('panama-este', ('Don Bosco', 'Tocumen', 'Las Mañanitas')),
        ('afueras', ('24 de Diciembre', 'Pacora', 'Las Garzas', 'San Martín', 'Chilibre', 'Las Cumbres', 'Alcalde Díaz',
                     'Ernesto Córdoba Campos', 'Caimitillo')),
        # Los 9 del distrito de San Miguelito
        ('brisas', ('José Domingo Espinar', 'Rufina Alfaro')),
        ('san-miguelito', ('Amelia Denis de Icaza', 'Belisario Porras', 'Mateo Iturralde', 'Victoriano Lorenzo', 'Arnulfo Arias',
                           'Belisario Frías', 'Omar Torrijos'))) for n in ns),
)
# Se encuentran en el buscador, pero su apertura espera: nadie las cubre todavía, ni siquiera en la demo.
EN_ESPERA = ('norte-ciudad', 'este-ciudad', 'san-miguelito', 'afueras')


def cargar(db, usuario, ahora):
    """Añade al catálogo lo que falte, siempre CERRADO al público: abrir un sector es una decisión aparte. No reabre ni
    pisa nada editado. Devuelve {'zonas': {clave: id}, 'creados': [...], 'existentes': [...], 'por_revisar': [...]}."""
    import logistica
    import sugerencias
    zonas = {f['clave']: dict(f) for f in db.execute('SELECT * FROM zonas').fetchall()}
    ids = {clave: z['id'] for clave, z in zonas.items()}
    for clave, nombre in ZONAS:
        if clave not in ids:
            ids[clave] = logistica.guardar_zona(db, clave, nombre, '0', usuario, ahora)
    r = {'zonas': {clave: ids[clave] for clave, _ in ZONAS}, 'creados': [], 'existentes': [], 'por_revisar': []}
    for nombre, tipo, clave in SECTORES:
        iguales = [s for s in sugerencias.sectores(db, todos=True) if s['nombre_norm'] == sugerencias.normalizar(nombre)]
        if any(s['zona_id'] == ids[clave] for s in iguales):
            r['existentes'].append(nombre)
        elif iguales or (clave in zonas and not zonas[clave]['activa']):
            r['por_revisar'].append(nombre)          # homónimo en otra zona, o zona cerrada a mano: decide una persona
        else:
            sugerencias.guardar_sector(db, nombre, tipo, '', ids[clave], usuario, ahora, activo_=False)
            r['creados'].append(nombre)
    return r


def abrir(db, nombre, usuario, ahora, abierto=True):
    """Abre (o cierra) UN sector del catálogo; los demás de su zona no cambian."""
    import sugerencias
    s = next((x for x in sugerencias.sectores(db, todos=True) if x['nombre_norm'] == sugerencias.normalizar(nombre)), None)
    if s is None:
        raise sugerencias.SugerenciaInvalida('nombre')
    return sugerencias.guardar_sector(db, s['nombre'], s['tipo'], s['referencia'], s['zona_id'], usuario, ahora,
                                      sector_id=s['id'], activo_=abierto)


def traslados_pendientes(db):
    """Trayectos entre zonas activas (incluida la propia) que aún no tienen minutos medidos."""
    zonas = [dict(f) for f in db.execute('SELECT id, nombre FROM zonas WHERE activa=1 ORDER BY nombre').fetchall()]
    hay = {(f[0], f[1]) for f in db.execute('SELECT origen_id, destino_id FROM zona_traslados').fetchall()}
    return [(a['nombre'], b['nombre']) for a in zonas for b in zonas if (a['id'], b['id']) not in hay]
