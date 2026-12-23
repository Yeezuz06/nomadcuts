"""
Otros nombres con que la gente busca un sector (22/12/2026): barrios, avenidas, urbanizaciones y nombres populares.

Solo AYUDAN A ENCONTRAR una opción de la lista: el cliente siempre elige un sector revisado y ese sector decide zona, cobertura
y precio. Un lugar que toca varios sectores (Vía España) aparece en todos. Los errores de escritura los resuelve
static/js/buscar-lugar.js. Añadir o quitar nombres aquí no abre ni cierra cobertura.
"""
OTROS_NOMBRES = {
    'Bella Vista': 'Marbella, Campo Alegre, La Cresta, Calle 50, Avenida Balboa, Cinta Costera, Calle Uruguay, Vía España',
    'El Cangrejo': 'Vía Argentina, Vía Veneto, Vía España', 'Obarrio': 'Calle 50, Vía España',
    'San Francisco': 'Coco del Mar, Carrasquilla, Altos del Golf, San Sebastián, Vía Porras, Vía Israel, Calle 50, Parque Omar',
    'Punta Pacífica': 'Multiplaza', 'Paitilla': 'Punta Paitilla, Multicentro',
    'Betania': 'Bethania, Los Ángeles, Villa Cáceres, El Ingenio, Dos Mares, Altos del Chase, Camino Real, Tumba Muerto',
    'El Dorado': 'Tumba Muerto, Ricardo J. Alfaro', 'Pueblo Nuevo': 'Hato Pintado, Doce de Octubre, 12 de Octubre, Vía España, Transístmica',
    'Condado del Rey': 'Centennial', 'Parque Lefevre': 'Chanis, Panamá Viejo, Santa Elena, Cincuentenario, Vía España',
    'Río Abajo': 'Vía España, Cincuentenario', 'Costa del Este': 'Town Center',
    'Juan Díaz': 'Ciudad Radial, Los Pueblos, Metromall, Llano Bonito, Concepción, Campo Limberg', 'Don Bosco': 'Las Acacias',
    'Santa María': 'Santa María Golf', 'Tocumen': 'Aeropuerto, La Siesta, Morelos', 'Las Mañanitas': 'Mañanitas',
    'Pedregal': 'Villalobos, San Joaquín, Rana de Oro', 'Rufina Alfaro': 'Cerro Viento, San Antonio, San Miguelito',
    'José Domingo Espinar': 'Villa Lucre, El Crisol, San Miguelito', 'Ancón': 'Balboa, Amador, Causeway, Diablo, Los Ríos, Cárdenas',
    'Clayton': 'Ciudad del Saber', 'Albrook': 'Albrook Mall', 'San Felipe': 'Casco Viejo, Casco Antiguo, Catedral',
    'Calidonia': 'La Exposición, Perejil, Marañón', 'El Chorrillo': 'Chorrillo', 'Santa Ana': 'Avenida Central',
    '24 de Diciembre': 'La 24, Veinticuatro de Diciembre, Nuevo Tocumen', 'Ernesto Córdoba Campos': 'Villa Zaita, Gonzalillo',
    'Amelia Denis de Icaza': 'San Miguelito', 'Belisario Porras': 'San Miguelito, Samaria', 'Mateo Iturralde': 'San Miguelito',
    'Victoriano Lorenzo': 'San Miguelito', 'Arnulfo Arias': 'San Miguelito', 'Belisario Frías': 'San Miguelito, Torrijos Carter',
    'Omar Torrijos': 'San Miguelito, San Isidro',
}


def otros_nombres(nombre_norm):
    import sugerencias
    return next((v for k, v in OTROS_NOMBRES.items() if sugerencias.normalizar(k) == nombre_norm), '')
