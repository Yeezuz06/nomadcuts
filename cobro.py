"""UX-01/UX-02 · Una sola regla para «cuánto pagas, cuándo y qué falta».

Regla al reservar (servidor, centavos, sobre el total FINAL validado: servicio + recargo − beneficio):
· modo 'cubierto'      total 0 (canje): sin anticipo ni saldo; nunca se crea un pago de $0.
· modo 'sin_anticipo'  total > 0 y anticipo configurado 0: $0 al reservar; se paga el total al terminar.
· modo 'anticipo'      anticipo = min(configurado, total); al terminar = total − anticipo.
Estado inicial: 'pendiente_pago' solo si se exige anticipo; si no, 'por_revisar' (confirmación humana). Nunca se
autoconfirma ni se crea un pago.

UX-02 · El acuerdo se GUARDA en la cita (migración 0021) dentro de la transacción que la crea y protege su franja:
anticipo exigido y total validado en ese momento. Cambiar el ajuste global solo afecta a solicitudes nuevas; editar
precio o zona no reescribe lo pactado. Una cita sin acuerdo guardado (NULL) no se reconstruye con el ajuste de hoy,
el precio, el estado ni un pago: se muestra «NomadCuts te confirmará el importe» y el administrador puede documentar
el acuerdo.

Presentación: `presentar(cita, resumen)` es la ÚNICA lectura de «qué se pactó, qué dinero se verificó, qué está por
verificar, qué queda a favor y qué falta», usada por el enlace privado, la cuenta, el panel, el canal clásico y los
avisos. El dinero sale siempre de pagos.resumen_cita (movimientos); el estado del horario nunca acredita dinero.
"""
import math

import config
import pagos

CUBIERTO, SIN_ANTICIPO, ANTICIPO = 'cubierto', 'sin_anticipo', 'anticipo'
ESPERA_ANTICIPO = ('pendiente_pago', 'pendiente')
ABIERTOS = ('pendiente_pago', 'pendiente', 'por_revisar', 'confirmada')
COLUMNAS = ('anticipo_exigido_centavos', 'total_acordado_centavos', 'acuerdo_cobro_origen')


class ConfiguracionInvalida(ValueError):
    """El anticipo configurado no es un importe válido (≥ 0, finito)."""


class PrecioInvalido(ValueError):
    """El total de la cita falta o no es un importe válido: nunca se trata como servicio cubierto."""


def _centavos_estrictos(valor):
    """Importe → centavos, o None si falta, es negativo o no es finito (sin «or 0»)."""
    if isinstance(valor, bool) or valor is None or valor == '':
        return None
    if isinstance(valor, float) and not math.isfinite(valor):
        return None
    return pagos.centavos_de_precio(valor)


def anticipo_configurado():
    """Centavos del anticipo configurado. El cero explícito es válido; negativo/no numérico → ConfiguracionInvalida."""
    c = _centavos_estrictos(config.YAPPY_DEPOSITO)
    if c is None:
        raise ConfiguracionInvalida('El anticipo configurado (YAPPY_DEPOSITO) debe ser un importe igual o mayor que 0.')
    return c


def exigencia(total_centavos, anticipo=None):
    """Qué se exige al reservar para un total final (centavos enteros ≥ 0). Lectura pura."""
    if isinstance(total_centavos, bool) or not isinstance(total_centavos, int) or total_centavos < 0:
        raise PrecioInvalido('Total no válido: no se puede calcular el cobro.')
    if anticipo is None:
        conf = anticipo_configurado()
    elif isinstance(anticipo, bool) or not isinstance(anticipo, int) or anticipo < 0:
        raise ConfiguracionInvalida('Anticipo no válido.')
    else:
        conf = anticipo
    total = total_centavos
    if total == 0:
        return {'modo': CUBIERTO, 'total': 0, 'al_reservar': 0, 'al_terminar': 0}
    if conf == 0:
        return {'modo': SIN_ANTICIPO, 'total': total, 'al_reservar': 0, 'al_terminar': total}
    a = min(conf, total)
    return {'modo': ANTICIPO, 'total': total, 'al_reservar': a, 'al_terminar': total - a}


def modo_de(anticipo, total):
    if total == 0:
        return CUBIERTO
    return SIN_ANTICIPO if anticipo == 0 else ANTICIPO


def estado_inicial(total_centavos):
    return 'pendiente_pago' if exigencia(total_centavos)['al_reservar'] else 'por_revisar'


def persiste(db):
    import db as dbmod
    return dbmod.tiene_columna(db, 'citas', 'anticipo_exigido_centavos')


def fijar_acuerdo(db, cita_id, origen='web'):
    """Dentro de la transacción de la reserva, después de fijar servicio, beneficio y recargo: UNA evaluación de las
    condiciones para estado, acuerdo guardado (0021) y avisos. Sin anticipo o cubierto → 'por_revisar'. Nunca
    confirma ni crea pagos. Precio inválido → PrecioInvalido (la transacción se deshace)."""
    total = _centavos_estrictos(db.execute('SELECT precio FROM citas WHERE id=?', (cita_id,)).fetchone()[0])
    if total is None:
        raise PrecioInvalido('La cita no tiene un total válido.')
    ex = exigencia(total)
    if persiste(db):
        db.execute('UPDATE citas SET anticipo_exigido_centavos=?, total_acordado_centavos=?, acuerdo_cobro_origen=? '
                   'WHERE id=?', (ex['al_reservar'], total, origen, cita_id))
    if not ex['al_reservar']:
        db.execute("UPDATE citas SET estado='por_revisar' WHERE id=? AND estado='pendiente_pago'", (cita_id,))
    return ex


fijar_estado_inicial = fijar_acuerdo          # nombre de UX-01 (compatibilidad)


def documentar_acuerdo(db, cita_id, anticipo_centavos):
    """El administrador documenta el acuerdo de una cita SIN evidencia (canal manual/WhatsApp o anterior a 0021).
    Nunca pisa uno existente ni supera el total vigente. Devuelve True si lo guardó."""
    if not persiste(db):
        return False
    fila = db.execute('SELECT precio, anticipo_exigido_centavos FROM citas WHERE id=?', (cita_id,)).fetchone()
    if not fila or fila['anticipo_exigido_centavos'] is not None:
        return False
    total = _centavos_estrictos(fila['precio'])
    if total is None or isinstance(anticipo_centavos, bool) or not isinstance(anticipo_centavos, int) \
            or not 0 <= anticipo_centavos <= total:
        raise PrecioInvalido('El anticipo documentado debe estar entre $0 y el total vigente.')
    return db.execute("UPDATE citas SET anticipo_exigido_centavos=?, total_acordado_centavos=?, "
                      "acuerdo_cobro_origen='admin' WHERE id=? AND anticipo_exigido_centavos IS NULL",
                      (anticipo_centavos, total, cita_id)).rowcount == 1


def acuerdo(cita):
    """Lo pactado al crear la cita (0021) o {'conocido': False}."""
    a = cita.get('anticipo_exigido_centavos') if hasattr(cita, 'get') else None
    if a is None:
        return {'conocido': False, 'anticipo': None, 'total': None, 'origen': None, 'modo': None}
    t = cita.get('total_acordado_centavos')
    return {'conocido': True, 'anticipo': int(a), 'total': None if t is None else int(t),
            'origen': cita.get('acuerdo_cobro_origen'), 'modo': modo_de(int(a), int(t) if t is not None else 1)}


def resumen(db, cita):
    """Dinero de la cita según sus movimientos (None sin el registro de pagos)."""
    if not pagos.disponible(db):
        return None
    movs = pagos.movimientos(db, cita['id'])
    r = pagos.resumen_cita(cita, movs, registro_desde=pagos.registro_desde(db))
    r['depositos_pendientes'] = sum(m['monto_centavos'] for m in movs
                                   if m['tipo'] == 'deposito' and m['estado'] == 'pendiente')
    return r


def presentar(cita, r=None):
    """Ver _presentar. Añade `mensaje`: UNA frase de estado para la ficha del cliente, sin repetir los importes de la
    tabla (salvo lo que no está en ella: dinero por verificar o a favor)."""
    p = _presentar(cita, r)
    f = pagos.formatear
    m = {
        'cancelada': 'Cancelada. Nada por pagar.',
        'cancelada_devuelta': 'Cancelada. Nada por pagar.',
        'cancelada_favor': f"Cancelada. Tienes {f(p['a_favor'])} a tu favor en revisión: la devolución nunca es automática.",
        'ausencia': 'No asististe a esta cita. No hay saldo del servicio.' + (
            ' El dinero registrado queda en revisión: NomadCuts te contactará.' if p['detalle'] else ''),
        'importe_por_revisar': 'Importe por revisar: NomadCuts te lo confirmará antes de cobrar nada.',
        'completada': ('Servicio completado. Queda un saldo pendiente: NomadCuts lo coordinará contigo.'
                       if p['al_terminar'] else 'Servicio completado.' if p['al_terminar'] == 0
                       else 'Importe por revisar: el registro de pagos de esta cita está incompleto.'),
        'cubierto': 'Servicio cubierto. No tienes que pagar.',
        'importe_desconocido': p['titulo'],
        'sin_acuerdo': (p['titulo'] if p['por_verificar']
                        else 'NomadCuts coordinará contigo cómo y cuándo se paga antes del servicio.'),
        'sin_anticipo': (p['titulo'] if p['por_verificar']
                         else 'No pagas nada al reservar. NomadCuts coordinará contigo a quién pagas al terminar.'),
        'verificando': f"Estamos verificando {f(p['por_verificar'])}. No vuelvas a pagar.",
        'anticipo_pendiente': 'Paga el anticipo para separar tu horario.',
        'anticipo_parcial': 'Recibimos parte del anticipo. Falta completarlo para separar tu horario.',
        'confirmada_sin_anticipo': 'El anticipo pactado aún no está registrado. NomadCuts lo revisará contigo antes del servicio.',
        'anticipo_recibido': 'Anticipo recibido. NomadCuts debe confirmar el horario.',
        'al_dia': 'Anticipo recibido. El resto se paga al terminar.',
    }.get(p['caso'], p['titulo'])
    if p['a_favor'] and p['caso'] not in ('cancelada_favor',):
        m += f" Tienes {f(p['a_favor'])} a tu favor en revisión."
    if p['por_verificar'] and p['caso'].startswith('cancelada'):
        m += f" Hay {f(p['por_verificar'])} por verificar. NomadCuts lo revisará contigo."
    if p['reembolsado'] and p['caso'].startswith('cancelada'):
        m += f" Ya te devolvimos {f(p['reembolsado'])}."
    if p['caso'] == 'confirmada_sin_anticipo' and p['recibido']:
        m = p['titulo'] + '. NomadCuts lo revisará contigo.'
    if p['caso'] == 'sin_anticipo' and p['recibido']:
        m = p['titulo']
        if p['a_favor']:
            m += f" Tienes {f(p['a_favor'])} a tu favor en revisión."
    p['mensaje'] = m
    return p


def _presentar(cita, r=None):
    """Lectura ÚNICA del cobro de una cita para cliente, panel, canal clásico y avisos (centavos).

    Devuelve: caso, modo, total, pactado (anticipo acordado o None), recibido (verificado neto), por_verificar,
    a_favor, falta_anticipo, al_terminar (lo que queda para el final; 0 si ya no habrá servicio; None si no se sabe),
    pendiente_total (contable: total − verificado), titulo (frase principal), detalle (una línea), accion (UN siguiente
    paso o None), discrepancia (texto para el administrador o None), instrucciones (mostrar cómo pagar el anticipo).
    """
    import reservas
    f = pagos.formatear
    estado = reservas.normalizar(cita.get('estado'))
    total = _centavos_estrictos(cita.get('precio'))
    ac = acuerdo(cita)
    R = max(int(r['cobrado_neto']), 0) if r else 0
    P = int(r['pendiente_de_confirmar']) if r else 0
    reembolsado = int(r['reembolsado']) if r else 0
    desconocido = bool(r and r.get('saldo_desconocido'))
    p = {'caso': None, 'modo': ac['modo'], 'estado': estado, 'total': total, 'pactado': ac['anticipo'],
         'depositos': int(r.get('depositos', 0)) if r else 0,
         'depositos_pendientes': int(r.get('depositos_pendientes', 0)) if r else 0,
         'acuerdo_conocido': ac['conocido'], 'origen': ac['origen'], 'recibido': R, 'por_verificar': P, 'a_favor': 0,
         'falta_anticipo': 0, 'al_terminar': None, 'pendiente_total': None, 'titulo': '', 'detalle': None,
         'accion': None, 'discrepancia': None, 'instrucciones': False, 'reembolsado': reembolsado, 'abierta': False}
    verificando = f'Estamos verificando {f(P)}. No vuelvas a pagar.' if P else None

    if estado == 'rechazada':
        favor = int(r['saldo_a_favor']) if r else 0
        p.update(al_terminar=0, pendiente_total=0, a_favor=favor)
        if favor:
            p.update(caso='cancelada_favor',
                     titulo=f'Cancelada · Saldo por pagar $0.00 · {f(favor)} a tu favor en revisión',
                     detalle='NomadCuts revisará contigo ese importe. La devolución nunca es automática.')
        elif reembolsado:
            p.update(caso='cancelada_devuelta', titulo=f'Cancelada · Nada por pagar · Te devolvimos {f(reembolsado)}')
        else:
            p.update(caso='cancelada', titulo='Cancelada · Nada por pagar')
        if P:
            p['detalle'] = f'Tenemos {f(P)} declarados por verificar. NomadCuts los revisará contigo.'
        return p
    if estado == 'no_asistio':
        retenido = int(r['retenido']) if r else 0
        p.update(caso='ausencia', al_terminar=0, pendiente_total=0, a_favor=0,
                 titulo='No asististe a esta cita · No hay saldo del servicio')
        if retenido or P:
            p['detalle'] = (f'{f(retenido + P)} en revisión: NomadCuts te contactará para decidir qué se hace con ese '
                            'importe.')
        return p
    if total is None:
        p.update(caso='importe_por_revisar', titulo='Importe por revisar',
                 detalle='NomadCuts te confirmará el importe. Espera antes de pagar.',
                 discrepancia='La cita no tiene un total válido: revisa el precio antes de cobrar.')
        return p
    if estado == 'completada':
        saldo = None if desconocido else (int(r['saldo_pendiente']) if r and r['saldo_pendiente'] is not None
                                          else max(total - R, 0))
        favor = int(r['saldo_a_favor']) if r else max(R - total, 0)
        p.update(caso='completada', al_terminar=saldo, pendiente_total=saldo, a_favor=favor)
        if saldo is None:
            p.update(titulo='Importe por revisar', detalle='El registro de pagos de esta cita está incompleto.')
        elif saldo:
            p.update(titulo=f'Servicio completado · Saldo pendiente {f(saldo)}',
                     detalle='NomadCuts coordinará contigo el pago pendiente.')
        else:
            p['titulo'] = 'Servicio completado · Pagado'
        if favor:
            p['detalle'] = f'{f(favor)} a tu favor en revisión.'
        return p

    # ── Cita abierta (solicitud, por confirmar o confirmada) ──
    p['abierta'] = True
    if desconocido:
        p.update(caso='importe_por_revisar', titulo='Importe por revisar',
                 detalle='El registro de pagos de esta cita está incompleto.')
        return p
    excedente = max(R - total, 0)
    p['a_favor'] = excedente
    p['pendiente_total'] = max(total - R, 0)
    if ac['total'] is not None and total != ac['total']:
        p.update(caso='cambio_en_revision', al_terminar=None,
                 titulo='Cambió el precio. Espera a que NomadCuts confirme el importe antes de pagar.',
                 discrepancia=f"Total acordado {f(ac['total'])} · actual {f(total)}. Revisa el cambio con el cliente.")
        if P:
            p['titulo'] += ' ' + verificando
        return p
    if not ac['conocido'] and estado in ESPERA_ANTICIPO:
        p.update(caso='importe_desconocido', al_terminar=None,
                 titulo=verificando or 'NomadCuts te confirmará el importe. Espera antes de pagar.',
                 discrepancia='Sin acuerdo guardado. Documenta lo pactado antes de pedir un pago.')
        return p
    if total == 0:
        p.update(caso='cubierto', modo=CUBIERTO, al_terminar=0, titulo='Servicio cubierto · No tienes que pagar')
        if excedente:
            p['detalle'] = f'{f(excedente)} a tu favor en revisión.'
        return p
    if not ac['conocido']:
        p.update(caso='sin_acuerdo', al_terminar=p['pendiente_total'],
                 titulo=verificando or f"Por pagar {f(p['pendiente_total'])}",
                 detalle='NomadCuts coordinará contigo cómo y cuándo se paga antes del servicio.')
        return p

    A = ac['anticipo']
    if A > total:
        p.update(caso='cambio_en_revision', titulo='Espera a que NomadCuts revise el importe antes de pagar.',
                 discrepancia='El anticipo supera el precio vigente. Revisa el acuerdo.')
        return p
    if R and (not p['pendiente_total'] or (r and (r.get('adicionales') or reembolsado))):
        if p['pendiente_total']:
            texto = 'NomadCuts revisará contigo el saldo antes de cobrar.'
        else:
            texto = 'Servicio pagado. No tienes que volver a pagar.'
        p.update(caso='pago_registrado', titulo=texto, al_terminar=None if p['pendiente_total'] else 0,
                 discrepancia='Revisar el saldo y los movimientos.' if p['pendiente_total'] else None)
        if P:
            p['titulo'] += ' ' + verificando
        return p
    if A == 0:
        p.update(caso='sin_anticipo', modo=SIN_ANTICIPO, al_terminar=p['pendiente_total'])
        p['titulo'] = verificando or (f"$0 al reservar · Pagas {f(total)} al terminar" if not R
                                      else f"Pagas {f(p['pendiente_total'])} al terminar")
        p['detalle'] = None if P else 'NomadCuts coordinará contigo a quién pagas al terminar.'
        return p
    a_eff = min(A, total)
    falta = max(a_eff - R, 0)
    p.update(modo=ANTICIPO, falta_anticipo=falta, al_terminar=max(total - max(a_eff, R), 0))
    if P:
        p.update(caso='verificando', titulo=verificando,
                 detalle=(f"Recibimos {f(R)}. " if R else '') + f"Al terminar {f(p['al_terminar'])}.")
    elif falta and estado in ESPERA_ANTICIPO:
        if R:
            p.update(caso='anticipo_parcial',
                     titulo=f"Recibimos {f(R)} · Faltan {f(falta)} de anticipo · Al terminar {f(p['al_terminar'])}")
        else:
            p.update(caso='anticipo_pendiente',
                     titulo=f"Anticipo pendiente {f(falta)} · Al terminar {f(p['al_terminar'])}")
        p['instrucciones'] = True
        p['accion'] = ('Paga el anticipo con la referencia de tu cita. NomadCuts lo verificará y confirmará tu horario. '
                       '(Demo: el pago se simula; nadie cobra nada.)')
    elif falta:                                            # horario confirmado a mano sin el anticipo pactado
        aviso = (f'Horario confirmado sin el anticipo pactado ({f(falta)} por registrar). '
                 'La confirmación no acredita el pago.')
        p.update(caso='confirmada_sin_anticipo',
                 titulo=(f"Verificamos {f(R)} de los {f(a_eff)} acordados. Falta revisar {f(falta)}" if R
                         else f"Anticipo pactado {f(a_eff)} aún sin registrar"),
                 detalle=f"NomadCuts lo revisará contigo antes del servicio. Al terminar {f(p['al_terminar'])}.",
                 discrepancia=((p['discrepancia'] + ' ') if p['discrepancia'] else '') + aviso)
    elif estado in ESPERA_ANTICIPO or estado == 'por_revisar':
        p.update(caso='anticipo_recibido', titulo='Anticipo recibido · NomadCuts debe confirmar el horario',
                 detalle=f"Al terminar {f(p['al_terminar'])}.")
    else:
        p.update(caso='al_dia', titulo=f"Anticipo recibido · Pagas {f(p['al_terminar'])} al terminar")
    if excedente:
        p['detalle'] = ((p['detalle'] + ' ') if p['detalle'] else '') + f'{f(excedente)} a tu favor en revisión.'
    return p


def de_db(db, cita):
    return presentar(dict(cita), resumen(db, dict(cita)))


def regla_general():
    """La misma frase en inicio, promociones e historia (sin un total concreto)."""
    try:
        a = anticipo_configurado()
    except ConfiguracionInvalida:
        return 'NomadCuts te confirmará el anticipo antes de reservar.'
    if not a:
        return 'No pagas nada al reservar: pagas el total al terminar el servicio.'
    return (f'Separas tu horario con un anticipo de {pagos.formatear(a)} (o el total, si es menor) y pagas el resto '
            'al terminar. Un servicio cubierto por un beneficio no lleva anticipo.')


def texto_reserva(ex):
    """Frase única para reservar y avisos."""
    f = pagos.formatear
    if ex['modo'] == CUBIERTO:
        return 'Servicio cubierto · No tienes que pagar'
    if ex['modo'] == SIN_ANTICIPO:
        return f"$0 al reservar · Pagas {f(ex['al_terminar'])} al terminar"
    return f"Anticipo {f(ex['al_reservar'])} para separar · Al terminar {f(ex['al_terminar'])}"


def texto_cambio(antes, ahora):
    """«Cambió el anticipo de $0 a $10. Pagarías $20 al terminar.» (antes: dict con total/al_reservar o None)."""
    f = pagos.formatear
    partes = []
    if antes and antes.get('total') is not None and antes['total'] != ahora['total']:
        partes.append(f"Cambió el total de {f(antes['total'])} a {f(ahora['total'])}.")
    if antes and antes.get('al_reservar') is not None and antes['al_reservar'] != ahora['al_reservar']:
        partes.append(f"Cambió el anticipo de {f(antes['al_reservar'])} a {f(ahora['al_reservar'])}.")
    if not partes:
        partes.append('Cambiaron las condiciones de tu reserva.')
    partes.append('No tendrías que pagar nada.' if ahora['modo'] == CUBIERTO
                  else f"Pagarías {f(ahora['al_terminar'])} al terminar.")
    partes.append('Revisa los importes antes de solicitar.')
    return ' '.join(partes)


# ── Fechas legibles (presentación; la fecha guardada no cambia) ──
_DIAS = ['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo']
_MESES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic']


def fecha_legible(valor, corta=False):
    """'2026-12-17' → 'jueves 17 dic' (corta: 'jue 17 dic'). Un valor no reconocible se devuelve tal cual."""
    from datetime import date
    try:
        d = date.fromisoformat(str(valor)[:10])
    except (TypeError, ValueError):
        return valor or ''
    dia = _DIAS[d.weekday()]
    return f"{dia[:3] if corta else dia} {d.day} {_MESES[d.month - 1]}"


def hora_legible(valor):
    """'15:00' → '3:00 p. m.'. Un valor no reconocible se devuelve tal cual."""
    try:
        h, m = (int(x) for x in str(valor)[:5].split(':'))
    except (TypeError, ValueError):
        return valor or ''
    return f"{(h % 12) or 12}:{m:02d} {'a. m.' if h < 12 else 'p. m.'}"
