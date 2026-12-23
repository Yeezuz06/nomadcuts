"""
UX-03 · Modelos SOLO de simulación: planes Base/Pro y crédito por fidelidad. No escribe en la base, no cobra, no activa
suscripciones y no cambia la Tarjeta Nómada vigente. Todo en centavos y con el mismo redondeo que las liquidaciones.
"""

import threading
from datetime import date

import liquidaciones as LQ

BASE = ('Perfil público', 'Reservas y agenda', 'Zonas y traslados', 'Calidad y reseñas', 'Soporte', 'Saldos')
PRO = ('Calendario sincronizado', 'Agenda de clientes propios', 'Recordatorios con permiso', 'Enlace de reserva propio',
       'Análisis de recurrencia')
REGLAS_PRO = ('La cuota no compra prioridad ni salda deudas: mismas reglas de calidad y de saldo que Base.',
              'Una cita propia solo queda sin comisión de captación si su origen se puede demostrar; no se reclasifica.')
MINIMO_CREDITO = 2000


def planes(ticket, servicios, base_pb=2000, pro_pb=1500, cuota=1900):
    """Lo que paga el profesional y lo que ingresa NomadCuts con el mismo volumen, y cuánto volumen haría falta."""
    if min(ticket, servicios, base_pb, pro_pb, cuota) < 0 or max(base_pb, pro_pb) > 10000:
        raise ValueError('Revisa los datos')
    a, b = LQ.comision(ticket, base_pb), LQ.comision(ticket, pro_pb)
    base, pro = a * servicios, b * servicios + cuota
    falta = base - pro                                                 # > 0: NomadCuts ingresa menos con Pro
    return {'comision_base': a, 'comision_pro': b, 'base': base, 'pro': pro, 'diferencia': falta,
            'umbral': cuota // (a - b) + 1 if a > b else None,
            'servicios_extra': -(-falta // b) if falta > 0 and b else 0}


def ciclo(ticket, visitas, canje, credito, coste, pb=2000, *, titular=False, coste_titular=0):
    """Contribución de NomadCuts en un ciclo de `visitas` pagadas + una con crédito. Lo financia la plataforma: el
    profesional cobra su neto normal. Si la atiende Jesús no hay comisión: cuentan su tiempo y traslado reales
    (`coste_titular`). La cuota Pro NO se imputa aquí (un mes completo no pertenece a un solo ciclo)."""
    if min(ticket, visitas, canje, credito, coste, coste_titular) < 0 or credito > canje:
        raise ValueError('Revisa los datos')
    previas = LQ.comision(ticket, pb) * visitas
    com = LQ.comision(canje, pb)
    paga = canje - credito
    ultima = paga - coste_titular if titular else com - credito
    return {'comision_previa': previas, 'precio_lista': canje, 'descuento': credito, 'paga_cliente': paga,
            'aporte_plataforma': credito, 'recibe_profesional': 0 if titular else canje - com,
            'contribucion': previas + ultima - coste * (visitas + 1)}


class CreditoInvalido(Exception):
    pass


class LibroCredito:
    """Ensayo EN MEMORIA del crédito de $5 tras cinco visitas: un sello por día con el servicio terminado y pagado
    entero (sin propinas ni traslado), canje atómico de un solo uso, sin acumular con otra promoción."""

    def __init__(self, visitas=5, credito=500):
        self.visitas, self.credito = visitas, credito
        self._lock, self._dias, self._estado, self._cita = threading.Lock(), {}, 'sin_credito', None

    def visita(self, cita, dia: date, servicio, pagado_servicio, terminada=True):
        """`pagado_servicio` excluye propina y traslado. Devuelve True si sumó sello."""
        with self._lock:
            if not terminada or servicio <= 0 or pagado_servicio < servicio or dia in self._dias:
                return False
            self._dias[dia] = cita
            if len(self._dias) >= self.visitas and self._estado == 'sin_credito':
                self._estado = 'disponible'
            return True

    def reservar(self, cita, precio, otra_promo=False):
        with self._lock:
            if otra_promo:
                raise CreditoInvalido('No se acumula con otra promoción')
            if precio < MINIMO_CREDITO:
                raise CreditoInvalido('El servicio mínimo es $20')
            if self._estado != 'disponible':
                raise CreditoInvalido('No hay un crédito disponible')
            self._estado, self._cita = 'reservado', cita
            return precio - self.credito

    def cancelar(self, cita):
        with self._lock:
            if self._estado == 'reservado' and self._cita == cita:
                self._estado, self._cita = 'disponible', None
                return True
            return False

    def completar(self, cita):
        with self._lock:
            if self._estado != 'reservado' or self._cita != cita:
                raise CreditoInvalido('Ese crédito no está reservado para esta cita')
            self._estado, self._dias = 'usado', {}

    def reembolso(self, cita):
        """Un reembolso de una visita que contó (o del canje) no revierte nada solo: queda para revisión humana."""
        with self._lock:
            if cita == self._cita or cita in self._dias.values():
                self._estado = 'en_revision'
            return self._estado

    @property
    def estado(self):
        return self._estado
