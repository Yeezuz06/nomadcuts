"""
Niveles de precio (22/12/2026): NomadCuts fija los precios; el nivel del barbero decide cuál se aplica.

· Apagado por defecto (`NIVELES_PRECIO` + migración 0027). Apagado = un solo precio, el de siempre.
· El nivel lo pone NomadCuts en el panel. El cliente ve el precio final de cada persona ANTES de elegirla.
· «Primera opción disponible» siempre es del nivel base: nadie paga Pro sin haberlo elegido.
· Si hay que buscar a otra persona para una cita ya pedida, solo se ofrecen del mismo nivel: el precio no cambia.
"""
import config
import crm
import db as dbmod

BASE, PRO = 'base', 'pro'
NOMBRES = {BASE: 'Barbero NomadCuts', PRO: 'Barbero Pro'}
# Corte y fade: aprobados por Jesús el 22/12/2026. Corte y barba: la misma diferencia ($5). La barba sola no cambia.
PRECIOS_PRO = {'Corte': 25.0, 'Corte fade': 30.0, 'Barba': 12.0, 'Corte y barba': 35.0}


def activo(db):
    return bool(config.NIVELES_PRECIO) and dbmod.tiene_tabla(db, 'perfil_niveles')


def todos(db):
    """{profesional: nivel} de quienes tienen nivel propio. Vacío si está apagado."""
    return {f['profesional_id']: f['nivel'] for f in db.execute('SELECT profesional_id, nivel FROM perfil_niveles').fetchall()} \
        if activo(db) else {}


def de(db, pid):
    return todos(db).get(int(pid), BASE) if pid else BASE


def fijar(db, pid, nivel, usuario, ahora):
    if not activo(db) or nivel not in NOMBRES or not db.execute('SELECT 1 FROM profesionales WHERE id=?', (pid,)).fetchone():
        raise ValueError('nivel')
    db.execute('INSERT INTO perfil_niveles (profesional_id, nivel, elegido_por, elegido_en) VALUES (?, ?, ?, ?) ON CONFLICT '
               '(profesional_id) DO UPDATE SET nivel=excluded.nivel, elegido_por=excluded.elegido_por, elegido_en=excluded.elegido_en',
               (pid, nivel, usuario, ahora.isoformat(timespec='seconds')))
    db.commit()


def precio_lista(servicio, nivel=BASE):
    """Precio en dólares de un servicio del catálogo para ese nivel (None si el servicio no existe)."""
    s = next(((n, p) for v, n, p in crm.SERVICIOS if v == servicio), None)
    return None if s is None else PRECIOS_PRO.get(s[0], s[1]) if nivel == PRO else s[1]


def precio(db, servicio, pid=None):
    return precio_lista(servicio, de(db, pid))


def registrar(db, cita_id, servicio, pid):
    """DENTRO de la transacción de la reserva."""
    if activo(db):
        n = de(db, pid)
        db.execute('INSERT INTO cita_niveles (cita_id, nivel, lista_centavos) VALUES (?, ?, ?)',
                   (cita_id, n, int(round((precio_lista(servicio, n) or 0) * 100))))


def de_cita(db, cita_id):
    """{nivel, lista_centavos} con que se pidió la cita, o None. Se lee aunque los niveles estén apagados ahora."""
    if not cita_id or not dbmod.tiene_tabla(db, 'cita_niveles'):
        return None
    f = db.execute('SELECT nivel, lista_centavos FROM cita_niveles WHERE cita_id=?', (cita_id,)).fetchone()
    return dict(f) if f else None


def del_mismo_nivel(db, cita, filas):
    """Candidatos que respetan el precio ya pactado de una cita existente. Una consulta sin cita no se filtra."""
    n = de_cita(db, cita.get('id')) if activo(db) else None
    niv = todos(db) if n else {}
    return [f for f in filas if niv.get(f['profesional_id'], BASE) == n['nivel']] if n else filas


def solo_base(db, filas):
    niv = todos(db)
    return [f for f in filas if niv.get(f['profesional_id'], BASE) == BASE]
