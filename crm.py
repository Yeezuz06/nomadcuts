# ============================================================
#  NomadCuts — Registro de clientes, beneficios y métricas
#  El teléfono (normalizado) es el identificador de cada cliente.
#  Un corte "cuenta" cuando la cita está completada (o confirmada y ya pasó).
# ============================================================

import re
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
    'TARJETA':    '6º corte gratis (Tarjeta Nómada)',
}
SELLOS_PARA_GRATIS = 5          # con 5 cortes, el 6º es gratis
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


def precio_con_cupon(servicio, cupon):
    """Precio sugerido tras aplicar el cupón (el barbero lo puede ajustar)."""
    base = next((p for v, _, p in SERVICIOS if v == servicio), None)
    if base is None:
        m = re.search(r'\$\s*(\d+(?:\.\d+)?)', servicio or '')
        base = float(m.group(1)) if m else 0.0
    c = codigo_cupon(cupon)
    if c in ('BIENVENIDO', 'AMIGO'):
        return max(0.0, base - 3)
    if c == 'OFICINA10':
        return round(base * 0.9, 2)
    if c == 'CUMPLE' and servicio.startswith('Corte y barba'):
        return 25.0 if 'fade' in servicio.lower() else 20.0
    if c == 'TARJETA':
        return 0.0
    return base


def es_realizada(c, hoy):
    return c['estado'] == 'completada' or (c['estado'] == 'confirmada' and c['fecha'] < hoy)


def guardar_cliente(db, tel, nombre='', email='', direccion='', referido_por=''):
    """Crea el cliente si no existe; si existe, completa los datos vacíos."""
    tel = normalizar_tel(tel)
    if not tel:
        return ''
    row = db.execute('SELECT * FROM clientes WHERE tel=?', (tel,)).fetchone()
    ref = normalizar_tel(referido_por)
    if ref == tel:
        ref = ''
    if row is None:
        db.execute(
            'INSERT INTO clientes (tel, nombre, email, direccion, referido_por) VALUES (?,?,?,?,?)',
            (tel, nombre or '', email or '', direccion or '', ref))
    else:
        db.execute(
            'UPDATE clientes SET nombre=?, email=?, direccion=?, referido_por=? WHERE tel=?',
            (row['nombre'] or nombre or '', row['email'] or email or '',
             direccion or row['direccion'] or '', row['referido_por'] or ref, tel))
    return tel


def sincronizar(db):
    """Rellena citas.tel y crea clientes a partir de las citas existentes."""
    for c in db.execute("SELECT id, telefono, nombre, email, direccion FROM citas "
                        "WHERE tel IS NULL OR tel = '' ORDER BY id").fetchall():
        tel = normalizar_tel(c['telefono'])
        db.execute('UPDATE citas SET tel=? WHERE id=?', (tel, c['id']))
        guardar_cliente(db, tel, c['nombre'], c['email'], c['direccion'])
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
    citas = db.execute('SELECT * FROM citas ORDER BY fecha, hora').fetchall()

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
            # Sello por cada corte pagado; el corte gratis (cupón TARJETA) reinicia la tarjeta
            cl['sellos'] = 0 if codigo_cupon(c['cupon']) == 'TARJETA' else cl['sellos'] + 1
            cl['ultimo'] = c['fecha']
            cl['primero'] = cl['primero'] or c['fecha']
        elif c['estado'] in ('confirmada', 'pendiente_pago', 'por_revisar') and c['fecha'] >= hoy_s:
            cl['proxima'] = cl['proxima'] or c['fecha']
    for cl in clientes.values():
        if cl['referido_por'] in clientes:
            clientes[cl['referido_por']]['referidos'] += 1

    lista = []
    for cl in clientes.values():
        cl['proximo_gratis'] = cl['sellos'] >= SELLOS_PARA_GRATIS
        cl['sellos'] = min(cl['sellos'], SELLOS_PARA_GRATIS)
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
    return lista, totales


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
