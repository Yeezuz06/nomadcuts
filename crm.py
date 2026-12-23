# ============================================================
#  NomadCuts — Registro de clientes, beneficios y métricas
#  El teléfono (normalizado) es el identificador de cada cliente.
#  Un corte "cuenta" cuando la cita está completada (o confirmada y ya pasó).
# ============================================================

import re

import db as dbmod
import reservas
from datetime import date

SERVICIOS = [
    ('Corte — $20',         'Corte',         20.0),
    ('Corte fade — $25',    'Corte fade',    25.0),
    ('Barba — $12',         'Barba',         12.0),
    ('Corte y barba — $30', 'Corte y barba', 30.0),
]

# Código → descripción para el panel
CUPONES = {
    'BIENVENIDO': '$3 en la primera cita',
    'AMIGO':      '$3 por referido',
    'OFICINA10':  '10% corporativo',
    'CUMPLE':     'Barba incluida en su mes',
    'TARJETA':    '$5 en el 6º corte (Tarjeta Nómada)',
}
SELLOS_PARA_GRATIS = 5          # con 5 cortes, el 6º tiene premio
PREMIO_TARJETA = 5.0            # dólares de descuento (decisión de Jesús, 22/12/2026; antes, corte gratis: nadie lo había usado)

# Canal de ADQUISICIÓN (cómo conoció NomadCuts), distinto del canal de reserva (citas.origen).
CANALES = ('google', 'instagram', 'tiktok', 'referido', 'publicidad', 'evento', 'otro', 'desconocido')
CANALES_FORMULARIO = [('google', 'Google'), ('instagram', 'Instagram'), ('tiktok', 'TikTok'),
                      ('referido', 'Me lo recomendaron'), ('publicidad', 'Publicidad'),
                      ('evento', 'Evento'), ('otro', 'Otro')]
DIAS_PARA_RECUPERAR = 35        # sin corte en 5 semanas → escribirle


def normalizar_tel(tel):
    """'6906-1127' / '+507 6906 1127' → '50769061127'."""
    d = re.sub(r'\D', '', tel or '')
    if d.startswith('00'):
        d = d[2:]
    if len(d) in (7, 8):          # número local de Panamá
        d = '507' + d
    return d


def tel_bonito(tel):
    d = normalizar_tel(tel)
    if d.startswith('507') and len(d) == 11:
        return f'+507 {d[3:7]}-{d[7:]}'
    return '+' + d if d else ''


def codigo_cupon(cupon):
    """'amigo carlos' → 'AMIGO'; códigos desconocidos se devuelven tal cual."""
    c = (cupon or '').strip().upper()
    for k in CUPONES:
        if c.startswith(k):
            return k
    return c


def precio_con_cupon(servicio, cupon, lista=None):
    """Precio sugerido tras aplicar el cupón (el barbero lo puede ajustar). `lista`: precio del nivel elegido, si es otro."""
    base = next((p for v, _, p in SERVICIOS if v == servicio), None)
    extra = lista - base if lista is not None and base is not None else 0
    base = lista if extra else base
    if base is None:
        m = re.search(r'\$\s*(\d+(?:\.\d+)?)', servicio or '')
        base = float(m.group(1)) if m else 0.0
    c = codigo_cupon(cupon)
    if c in ('BIENVENIDO', 'AMIGO'):
        return max(0.0, base - 3)
    if c == 'OFICINA10':
        return round(base * 0.9, 2)
    if c == 'CUMPLE' and servicio.startswith('Corte y barba'):
        return (25.0 if 'fade' in servicio.lower() else 20.0) + extra
    if c == 'TARJETA':
        return max(0.0, base - PREMIO_TARJETA)
    return base


def politica_sellos():
    """'visita_completada' (por defecto, la regla de siempre) o 'visita_pagada' (exige un cobro verificado).
    Configurable por Jesús (config.SELLOS_POLITICA). El canje TARJETA nunca suma y reinicia la tarjeta;
    los cupones de promoción cuentan como una visita normal."""
    import config
    v = getattr(config, 'SELLOS_POLITICA', 'visita_completada')
    return v if v in ('visita_completada', 'visita_pagada') else 'visita_completada'


def citas_pagadas(db):
    """Citas con al menos un cobro VERIFICADO (para la política 'visita_pagada'). Sin 0003: ninguna."""
    import db as dbmod
    if not dbmod.tiene_tabla(db, 'pagos'):
        return set()
    return {f[0] for f in db.execute("SELECT DISTINCT cita_id FROM pagos WHERE estado='recibido' AND tipo IN "
                                     "('deposito', 'pago_final', 'pago_unico')").fetchall()}


def tarjeta_de(citas, hoy_s, pagadas=None):
    """REGLA ÚNICA de la Tarjeta Nómada (panel, área del cliente y canje). `citas`: las del cliente.
    Un sello por VISITA (cliente, día) realizada; con la política 'visita_pagada', solo si tiene cobro verificado."""
    exige_pago = politica_sellos() == 'visita_pagada'
    dias = {}
    for c in citas:
        if not es_realizada(c, hoy_s):
            continue
        d = reservas.normalizar_fecha(c.get('fecha')) or c.get('fecha')
        dias.setdefault(d, []).append(c)
    sellos, canjes, visitas, sin_pago = 0, 0, [], 0
    for d in sorted(dias):
        visitas.append(d)
        if any(codigo_cupon(c.get('cupon')) == 'TARJETA' for c in dias[d]):
            sellos, canjes = 0, canjes + 1
        elif exige_pago and not any(c.get('id') in (pagadas or set()) for c in dias[d]):
            sin_pago += 1
        else:
            sellos += 1
    n = SELLOS_PARA_GRATIS
    return {'visitas': visitas, 'sellos': min(sellos, n), 'proximo_gratis': sellos >= n, 'canjes': canjes,
            'faltan': max(n - sellos, 0), 'por_beneficio': n, 'sin_pago': sin_pago,
            'formula': (f'Un sello por visita completada{" con pago verificado" if exige_pago else ""} '
                        f'(dos servicios el mismo día = un sello); con {n} sellos el siguiente corte usa el cupón '
                        f'TARJETA (${PREMIO_TARJETA:g} de descuento) y la tarjeta vuelve a cero. Los cupones de promoción cuentan como visita.')}


class CuponInvalido(Exception):
    def __init__(self, codigo):
        super().__init__(codigo)
        self.codigo = codigo


MENSAJES_CUPON = {
    'tarjeta_no_disponible': 'Aún no tienes completa la Tarjeta Nómada con este número.',
    'tarjeta_en_uso': 'Ya tienes una reserva abierta con el beneficio de la Tarjeta Nómada.',
}


def validar_cupon(db, tel, servicio, cupon, hoy_s, lista=None):
    """Dentro de la transacción de la reserva. TARJETA: elegible según la regla única y de UN SOLO uso
    (ninguna otra reserva abierta con TARJETA). Devuelve el precio final. Los demás cupones: como siempre."""
    c = codigo_cupon(cupon)
    if c == 'TARJETA':
        t = normalizar_tel(tel)
        if not t:
            raise CuponInvalido('tarjeta_no_disponible')
        import reservas as R
        if R.es_postgres(db):                                  # canje simultáneo: uno por cliente a la vez
            db.execute('SELECT pg_advisory_xact_lock(hashtext(?))', (f'cupon:{t}',))
        propias = [dict(r) for r in db.execute('SELECT * FROM citas WHERE tel=?', (t,)).fetchall()]
        abiertas = [x for x in propias if codigo_cupon(x.get('cupon')) == 'TARJETA'
                    and x['estado'] in ('pendiente_pago', 'por_revisar', 'confirmada', 'pendiente')
                    and not es_realizada(x, hoy_s)]
        if abiertas:
            raise CuponInvalido('tarjeta_en_uso')
        pag = citas_pagadas(db) if politica_sellos() == 'visita_pagada' else None
        if not tarjeta_de(propias, hoy_s, pag)['proximo_gratis']:
            raise CuponInvalido('tarjeta_no_disponible')
    return precio_con_cupon(servicio, cupon, lista)


def es_realizada(c, hoy):
    return c['estado'] == 'completada' or (c['estado'] == 'confirmada' and c['fecha'] < hoy)


def normalizar_canal(valor):
    """Valor del catálogo CANALES o '' (sin respuesta). Nunca se infiere: vacío = no se sabe."""
    v = (valor or '').strip().lower()
    return v if v in CANALES else ''


def soporta_canal(db):
    """True si la base ya tiene clientes.canal_adquisicion (migración 0002). Compatible con bases
    sin migrar: en ese caso la pregunta no se muestra y el dato no se intenta guardar.
    Sin caché a propósito: si la migración se revierte, la app se adapta sin reiniciar."""
    import db as dbmod
    return dbmod.tiene_columna(db, 'clientes', 'canal_adquisicion')


def guardar_cliente(db, tel, nombre='', email='', *, referido_por='', canal=''):
    """
    Crea el cliente si no existe; si existe, completa los datos vacíos.

    Seguro ante concurrencia (SQLite ≥ 3.24 y PostgreSQL): en vez de "leer y luego insertar"
    (dos peticiones simultáneas con el mismo teléfono nuevo chocaban con UNIQUE clientes.tel),
    se hace un INSERT ... ON CONFLICT (tel) DO NOTHING y después un UPDATE cuyas reglas se
    evalúan dentro de la propia sentencia, sobre la fila vigente:
      · nombre, email, referido_por → se conserva el valor existente; solo se completan vacíos
      · direccion                   → UX-05.1: una reserva NO la escribe. El domicilio de una orden vive en su cita; la del
                                      perfil solo la anota una persona (fijar_direccion_perfil)
      · canal_adquisicion           → se conserva el PRIMER canal conocido; solo se completa si
                                      estaba vacío o 'desconocido' (y solo si la columna existe)
    No hace commit: lo decide quien llama (transacción única).
    """
    tel = normalizar_tel(tel)
    if not tel:
        return ''
    ref = normalizar_tel(referido_por)
    if ref == tel:
        ref = ''
    nombre, email = nombre or '', email or ''
    db.execute(
        'INSERT INTO clientes (tel, nombre, email, referido_por) VALUES (?,?,?,?) '
        'ON CONFLICT (tel) DO NOTHING',
        (tel, nombre, email, ref))
    db.execute(
        "UPDATE clientes SET "
        "nombre       = CASE WHEN COALESCE(nombre, '') = '' THEN ? ELSE nombre END, "
        "email        = CASE WHEN COALESCE(email, '') = '' THEN ? ELSE email END, "
        "referido_por = CASE WHEN COALESCE(referido_por, '') = '' THEN ? ELSE referido_por END "
        "WHERE tel = ?",
        (nombre, email, ref, tel))
    canal = normalizar_canal(canal)
    if canal and soporta_canal(db):
        db.execute(
            "UPDATE clientes SET canal_adquisicion = ? WHERE tel = ? AND ("
            "COALESCE(canal_adquisicion, '') = '' OR (canal_adquisicion = 'desconocido' AND ? <> 'desconocido'))",
            (canal, tel, canal))
    return tel


# ── Dirección del perfil (UX-05.1) ───────────────────────────
# Tres datos distintos: citas.direccion (domicilio de ESA orden), cuenta_direcciones (lo que el cliente guardó, por sector) y
# clientes.direccion (perfil). El perfil solo se ofrece en una cita nueva si alguien dejó constancia del permiso (0025).

def direccion_ofrecida(db, tel):
    """Dirección que el panel puede sugerir, o ''. Un dato histórico sin constancia de permiso no se ofrece."""
    if not dbmod.tiene_tabla(db, 'perfil_direcciones'):
        return ''
    f = db.execute('SELECT c.direccion FROM clientes c JOIN perfil_direcciones p ON p.tel=c.tel WHERE c.tel=?', (tel,)).fetchone()
    return (f[0] or '') if f else ''


def fijar_direccion_perfil(db, tel, direccion, autorizada, usuario, ahora):
    """Edición a mano desde la ficha del cliente. No hace commit. Sin la casilla de permiso, el dato no se sugiere."""
    direccion = (direccion or '').strip()
    db.execute('UPDATE clientes SET direccion=? WHERE tel=?', (direccion, tel))
    if not dbmod.tiene_tabla(db, 'perfil_direcciones'):
        return
    db.execute('DELETE FROM perfil_direcciones WHERE tel=?', (tel,))
    if direccion and autorizada:
        db.execute("INSERT INTO perfil_direcciones (tel, finalidad, registrado_por, registrado_en) VALUES (?, "
                   "'reutilizar_con_permiso', ?, ?)", (tel, usuario, ahora.isoformat(timespec='seconds')))


def sincronizar(db):
    """Rellena citas.tel y crea clientes a partir de las citas existentes."""
    for c in db.execute("SELECT id, telefono, nombre, email FROM citas "
                        "WHERE tel IS NULL OR tel = '' ORDER BY id").fetchall():
        tel = normalizar_tel(c['telefono'])
        db.execute('UPDATE citas SET tel=? WHERE id=?', (tel, c['id']))
        guardar_cliente(db, tel, c['nombre'], c['email'])
    # Cupones que antes se guardaban dentro de las notas: "[Cupón: X] ..."
    for c in db.execute("SELECT id, notas FROM citas WHERE (cupon IS NULL OR cupon = '') "
                        "AND notas LIKE '[Cup%'").fetchall():
        m = re.match(r'\[Cup[oó]n:\s*([^\]]+)\]\s*', c['notas'] or '')
        if m:
            db.execute('UPDATE citas SET cupon=?, notas=? WHERE id=?',
                       (m.group(1).strip().upper(), (c['notas'] or '')[m.end():], c['id']))
    db.commit()


def resumen_clientes(db, hoy):
    """Lista de clientes con sus métricas + totales del negocio."""
    hoy_s = hoy.isoformat()
    mes = hoy_s[:7]
    clientes = {r['tel']: dict(r) for r in db.execute('SELECT * FROM clientes').fetchall()}
    # Fechas históricas: se normalizan EN MEMORIA ('2026-12-1' → '2026-12-01'; la base no se toca).
    # Las imposibles o ilegibles se excluyen de los cálculos y se reportan como inconsistencias.
    citas, inconsistencias = [], []
    for r in db.execute('SELECT * FROM citas').fetchall():
        c = dict(r)
        fecha = reservas.normalizar_fecha(c.get('fecha'))
        if fecha is None:
            inconsistencias.append({'id': c.get('id'), 'fecha': c.get('fecha'), 'motivo': 'fecha_invalida'})
            continue
        c['fecha'] = fecha
        if (c.get('precio') == 0) and codigo_cupon(c.get('cupon')) != 'TARJETA':
            inconsistencias.append({'id': c.get('id'), 'fecha': fecha, 'motivo': 'precio_cero_sin_canje'})
        citas.append(c)
    citas.sort(key=lambda c: (c['fecha'], c.get('hora') or ''))

    for cl in clientes.values():
        cl.update(cortes=0, gasto=0.0, ultimo=None, primero=None, proxima=None,
                  citas=[], referidos=0, sellos=0)
    for c in citas:
        cl = clientes.get(c['tel'])
        if cl is None:
            continue
        cl['citas'].append(c)
        if es_realizada(c, hoy_s):
            cl['cortes'] += 1
            cl['gasto'] += c['precio'] or 0
            cl['ultimo'] = c['fecha']
            cl['primero'] = cl['primero'] or c['fecha']
        elif c['estado'] in ('confirmada', 'pendiente_pago', 'por_revisar') and c['fecha'] >= hoy_s:
            cl['proxima'] = cl['proxima'] or c['fecha']
    for cl in clientes.values():
        if cl['referido_por'] in clientes:
            clientes[cl['referido_por']]['referidos'] += 1

    lista = []
    pagadas = citas_pagadas(db) if politica_sellos() == 'visita_pagada' else None
    for cl in clientes.values():
        t = tarjeta_de(cl['citas'], hoy_s, pagadas)                # auditoría · H6: la misma regla en todas partes
        cl['proximo_gratis'], cl['sellos'] = t['proximo_gratis'], t['sellos']      # «próximo_gratis» = tarjeta completa
        cl['dias'] = (hoy - date.fromisoformat(cl['ultimo'])).days if cl['ultimo'] else None
        cl['recuperar'] = (cl['dias'] is not None and cl['dias'] >= DIAS_PARA_RECUPERAR
                           and not cl['proxima'])
        cl['cumple_mes'] = bool(cl['cumple']) and cl['cumple'][:2] == mes[5:7]
        cl['tel_bonito'] = tel_bonito(cl['tel'])
        lista.append(cl)
    lista.sort(key=lambda c: (c['ultimo'] or '0000', c['nombre']), reverse=True)

    realizadas = [c for c in citas if es_realizada(c, hoy_s)]
    con_cortes = [c for c in lista if c['cortes']]
    totales = {
        'clientes':     len(con_cortes),
        'registrados':  len(lista),
        'nuevos_mes':   sum(1 for c in con_cortes if (c['primero'] or '')[:7] == mes),
        'recurrentes':  sum(1 for c in con_cortes if c['cortes'] >= 2),
        'cortes_mes':   sum(1 for c in realizadas if c['fecha'][:7] == mes),
        'cortes_total': len(realizadas),
        'ticket':       (sum((c['precio'] or 0) for c in realizadas) / len(realizadas)) if realizadas else 0,
        'recuperar':    sum(1 for c in lista if c['recuperar']),
        'gratis':       sum(1 for c in lista if c['proximo_gratis']),
        'por_origen':   {},
    }
    for c in realizadas:
        o = c['origen'] or 'web'
        totales['por_origen'][o] = totales['por_origen'].get(o, 0) + 1
    totales['pct_recurrentes'] = round(100 * totales['recurrentes'] / len(con_cortes)) if con_cortes else 0
    totales['inconsistencias'] = inconsistencias
    return lista, totales


def cerca_de_beneficio(c):
    """Beneficio disponible (tarjeta completa) o a un sello de obtenerlo (regla vigente, sin cambios)."""
    return bool(c['proximo_gratis']) or c['sellos'] == SELLOS_PARA_GRATIS - 1


def alerta_cupon(db, cita):
    """Texto de alerta si un cupón no aplica (p. ej. BIENVENIDO de un cliente que ya vino)."""
    c = codigo_cupon(cita['cupon'])
    if c == 'BIENVENIDO' and cita['tel']:
        previas = db.execute(
            "SELECT COUNT(*) FROM citas WHERE tel=? AND id<>? AND fecha<? "
            "AND estado IN ('completada','confirmada')",
            (cita['tel'], cita['id'], cita['fecha'])).fetchone()[0]
        if previas:
            return 'BIENVENIDO no aplica: ya tenía cortes anteriores'
    return ''
