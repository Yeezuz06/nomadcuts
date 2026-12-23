# ============================================================
#  NomadCuts — Seguridad del panel (sin dependencias externas)
#  · Comparación de secretos en tiempo constante, segura con Unicode
#  · Protección CSRF para todo POST bajo /admin (incluye login y salir)
#  · Limitador de intentos fallidos de login con bloqueo temporal
#  · IP del cliente detrás de proxies de confianza
# ============================================================

import hmac
import math
import secrets
import threading
import time

from flask import abort, request, session

CAMPO_CSRF = 'csrf_token'
CABECERA_CSRF = 'X-CSRF-Token'
_CLAVE_SESION_CSRF = '_csrf'
METODOS_QUE_MODIFICAN = {'POST', 'PUT', 'PATCH', 'DELETE'}


# ── Comparación de secretos ──────────────────────────────────────────

def _a_bytes(valor):
    try:
        return valor.encode('utf-8', 'surrogatepass')
    except (AttributeError, UnicodeError):
        return None


def iguales(recibido, esperado):
    """Compara dos secretos en tiempo constante.
    Acepta cualquier texto Unicode (hmac.compare_digest con str no-ASCII lanza TypeError).
    Devuelve False si alguno falta o si el secreto esperado está vacío."""
    if not isinstance(recibido, str) or not isinstance(esperado, str) or not esperado:
        return False
    a, b = _a_bytes(recibido), _a_bytes(esperado)
    if a is None or b is None:
        return False
    return hmac.compare_digest(a, b)


# ── CSRF ─────────────────────────────────────────────────────────────

def token_csrf():
    """Token CSRF de la sesión actual (se crea la primera vez). Disponible en Jinja como csrf_token()."""
    tok = session.get(_CLAVE_SESION_CSRF)
    if not tok:
        tok = secrets.token_urlsafe(32)
        session[_CLAVE_SESION_CSRF] = tok
    return tok


def csrf_valido():
    esperado = session.get(_CLAVE_SESION_CSRF, '')
    recibido = request.form.get(CAMPO_CSRF) or request.headers.get(CABECERA_CSRF) or ''
    return iguales(recibido, esperado)


def requiere_csrf(ruta, metodo):
    """Toda petición que modifica algo bajo /admin (login y salir incluidos), bajo /cita
    (pantalla de confirmación de enlaces firmados), bajo /portal (02B: portal del profesional,
    activación, entrada y salida incluidas) o del área del cliente (W2: /reservar, /mi-cita, /cuenta) exige CSRF. La API (/api/...) usa tokens propios."""
    return metodo in METODOS_QUE_MODIFICAN and (
        ruta == '/admin' or ruta.startswith('/admin/') or ruta.startswith('/cita/')
        or ruta == '/portal' or ruta.startswith('/portal/')
        or ruta in ('/reservar', '/trabaja-con-nosotros', '/mi-perfil') or ruta.startswith('/mi-perfil/') or ruta.startswith('/mi-cita/') or ruta == '/cuenta' or ruta.startswith('/cuenta/'))


def proteger_csrf():
    """before_request: corta con 400 si falta o no coincide el token."""
    if requiere_csrf(request.path, request.method) and not csrf_valido():
        abort(400, description='csrf')


# ── Limitador de intentos de login ───────────────────────────────────

class LimitadorIntentos:
    """
    Cuenta intentos fallidos por clave (IP) en una ventana de tiempo. Al llegar al máximo,
    bloquea esa clave durante `bloqueo` segundos.

    LIMITACIÓN: vive en la memoria del proceso. Con varios workers de gunicorn cada uno
    lleva su propia cuenta (el límite efectivo es máximo × workers) y todo se reinicia al
    redesplegar o reiniciar. Para varios workers o instancias hay que guardar los intentos
    en un almacén compartido (tabla en Postgres o Redis): ver informe de la fase 00B.
    """

    def __init__(self, maximo=5, ventana=900, bloqueo=900, reloj=time.monotonic, max_claves=10000):
        self.maximo = maximo
        self.ventana = ventana
        self.bloqueo = bloqueo
        self.reloj = reloj
        self.max_claves = max_claves        # tope de IPs recordadas (protege la memoria)
        self._fallos = {}        # clave → [instantes de fallos dentro de la ventana]
        self._bloqueados = {}    # clave → instante en que termina el bloqueo
        self._ultima_limpieza = None
        self._lock = threading.Lock()

    # ── Limpieza (siempre con el lock tomado) ──
    def _purgar(self, ahora, forzar=False):
        """Elimina fallos fuera de la ventana y bloqueos vencidos. Se ejecuta como mucho
        una vez por intervalo (la mitad del menor entre ventana y bloqueo) salvo que se fuerce."""
        intervalo = max(1, min(self.ventana, self.bloqueo) / 2)
        if not forzar and self._ultima_limpieza is not None and ahora - self._ultima_limpieza < intervalo:
            return
        self._ultima_limpieza = ahora
        for clave in [k for k, hasta in self._bloqueados.items() if hasta <= ahora]:
            del self._bloqueados[clave]
        for clave in list(self._fallos):
            recientes = [t for t in self._fallos[clave] if ahora - t < self.ventana]
            if recientes:
                self._fallos[clave] = recientes
            else:
                del self._fallos[clave]

    def _respetar_tope(self, ahora):
        """Si hay demasiadas IPs con fallos, se olvidan primero las de actividad más antigua.
        Las IPs bloqueadas nunca se olvidan antes de tiempo."""
        if len(self._fallos) <= self.max_claves:
            return
        self._purgar(ahora, forzar=True)
        sobrantes = len(self._fallos) - self.max_claves
        if sobrantes <= 0:
            return
        candidatas = sorted((k for k in self._fallos if k not in self._bloqueados),
                            key=lambda k: self._fallos[k][-1])
        for clave in candidatas[:sobrantes]:
            del self._fallos[clave]

    def tamano(self):
        """(IPs con fallos, IPs bloqueadas). Útil para pruebas y monitoreo."""
        with self._lock:
            return len(self._fallos), len(self._bloqueados)

    def segundos_restantes(self, clave):
        """0 si la clave puede intentar; si no, segundos (redondeados hacia arriba) que faltan."""
        with self._lock:
            ahora = self.reloj()
            self._purgar(ahora)
            hasta = self._bloqueados.get(clave)
            if hasta is None:
                return 0
            restante = hasta - ahora
            if restante <= 0:
                del self._bloqueados[clave]
                self._fallos.pop(clave, None)
                return 0
            return math.ceil(restante)

    def fallo(self, clave):
        """Registra un intento fallido. Devuelve True si con este quedó bloqueada."""
        with self._lock:
            ahora = self.reloj()
            self._purgar(ahora)
            recientes = [t for t in self._fallos.get(clave, []) if ahora - t < self.ventana]
            recientes.append(ahora)
            self._fallos[clave] = recientes
            bloqueada = len(recientes) >= self.maximo
            if bloqueada:
                self._bloqueados[clave] = ahora + self.bloqueo
            self._respetar_tope(ahora)
            return bloqueada

    def exito(self, clave):
        with self._lock:
            self._fallos.pop(clave, None)
            self._bloqueados.pop(clave, None)

    def reiniciar(self):
        with self._lock:
            self._fallos.clear()
            self._bloqueados.clear()
            self._ultima_limpieza = None


def ip_cliente():
    """IP del cliente. Con TRUSTED_PROXY_HOPS > 0 la app usa ProxyFix y remote_addr ya
    viene corregida desde X-Forwarded-For; sin proxies de confianza se usa la conexión directa."""
    return request.remote_addr or 'desconocida'
