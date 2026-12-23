import hashlib
import os

# ── Secretos obligatorios ─────────────────────────────────────
# No tienen valor por defecto: la app no arranca si falta alguno (ver validar()).
SECRETOS_OBLIGATORIOS = ('SECRET_KEY', 'ADMIN_PASSWORD', 'WA_SECRET')

# Huellas SHA-256 de valores que estuvieron escritos en el código (repositorio
# público). Si alguien los vuelve a usar, la validación los rechaza. Solo se
# guarda la huella, nunca el valor.
_VALORES_PUBLICADOS_SHA256 = {
    'f2529f68618f660d657ec62a084bd978d5c9ea5966a6622190dd0def7b848e79',
    '624b663585fda43e58e1b80c7300d44a8d3f0cb40548dcc47577cf0b741ca247',
    '5a9176654fbe0a0fee0a48e1a3168c1b8effc65f3000f3a4db57a2bbaac710b5',
}


class ConfigError(RuntimeError):
    """Configuración incompleta o insegura. El mensaje nunca incluye valores."""


# ── Valores booleanos y enteros configurables ────────────────
VERDADEROS = frozenset({'1', 'true', 'si', 'sí', 'yes', 'on'})
FALSOS = frozenset({'0', 'false', 'no', 'off'})

# nombre → valor por defecto (el valor seguro si la variable falta o es inválida)
BOOLEANOS = {
    'SESSION_COOKIE_SECURE': False,        # en producción se fuerza a True (ver COOKIE_SEGURA)
    'API_PERMITIR_TOKEN_EN_URL': True,     # compatibilidad temporal con n8n
    'NTFY_PRIVADO': False,                 # el tema de ntfy se trata como público
    'PILOTO_PROFESIONALES': True,          # 02A: requiere además la migración 0005 (sin ella, inactivo)
    'PORTAL_PROFESIONALES': False,         # 02B: portal del profesional; requiere el piloto y la migración 0007
    # Documento maestro (todas apagadas por defecto; cada una exige además su migración):
    'AGENDA_MULTIPLE': False,              # O4: varias agendas simultáneas (0011 + 0012 y modo «multiple» en la base)
    'LIQUIDACIONES_SIMULADAS': False,      # N1: comisiones y liquidaciones simuladas (0013)
    'AVISOS_REALES': False,                # avisos por correo y ntfy desde la cola (la enciende la plataforma)
    'WEB_NUEVA': False,                    # W1: variante pública rediseñada (activable y reversible)
    'ANALITICA_PUBLICA': True,             # W1: etiquetas de analítica en páginas públicas (nunca en pruebas ni privadas)
    'AUTOMATIZACION': False,               # UX-04: ciclo automático de plazos y avisos SIMULADOS
    'UX05_RECURRENCIA': False,             # UX-05: repetir, frecuencia con recordatorio SIMULADO y «Mi estilo» (0024 + UX-03)
    'POSTULACIONES': False,                # formulario público para barberos (0026 + web nueva + piloto de profesionales)
    'NIVELES_PRECIO': False,               # precio según el nivel del barbero: base o Pro (0027)
    'UX03_PILOTO': False,                  # UX-03: elección por sector y pausa por saldo (0022 + web, portal, agenda múltiple)
    'EXIGIR_EVALUACION': False,            # Revisión 0018 · E: invitado sin evaluación de calidad → pendiente de revisión
}
# nombre → (por defecto, mínimo, máximo)
ENTEROS = {
    'ADMIN_SESION_HORAS': (8, 1, 24 * 30),
    'LOGIN_MAX_INTENTOS': (5, 1, 100),
    'LOGIN_VENTANA_SEG': (900, 1, 86400),
    'LOGIN_BLOQUEO_SEG': (900, 1, 86400),
    'TRUSTED_PROXY_HOPS': (0, 0, 3),
    'SEGUIMIENTO_VENTANA_DIAS': (30, 7, 120),   # 01D: ventana de observación tras un contacto
    'MARGEN_SIN_MEDIR_MIN': (0, 0, 240),        # minutos entre citas cuando falta el traslado; 0 = revisión manual
    'RETENCION_HORAS': (24, 1, 168),            # O4: duración de una reserva provisional de capacidad
    'VENTANA_RESPUESTA_MIN': (10, 1, 1440),     # UX-03: minutos para responder una propuesta (ensayo)
    'INTERVALO_LARGO_MIN': (180, 30, 720),      # UX-03: hueco tras el que ya no se supone que sale de la cita anterior
    'UBICACION_RECIENTE_MIN': (60, 5, 240),     # UX-03: vigencia de «estoy ahora en…»
    'RECORDATORIO_HORAS': (24, 1, 72),          # UX-04: antelación del recordatorio
    'PROTECCION_ELECCION_MIN': (5, 1, 60),      # UX-04.1: protección breve de la alternativa mientras el cliente elige
    'RETORNO_ANTELACION_DIAS': (3, 0, 14),      # UX-05: días antes de la fecha sugerida en que se puede recordar
    'RETORNO_HORA_INICIO': (9, 0, 23),          # UX-05: hora de Panamá desde la que se prepara (incluida)
    'RETORNO_HORA_FIN': (18, 1, 24),            # UX-05: hora hasta la que se prepara (excluida)
    'AVISO_ABONO_MIN': (15, 1, 1440),           # UX-04: espera antes de avisar a Jesús de un abono sin verificar
    'COMISION_DEMO_PCT': (20, 0, 100),          # N1: SOLO demostración; Jesús debe fijar la real
    'SEGUIMIENTO_CRITERIO_DIAS': (35, 7, 365),  # N3: sin visita en N días → candidato a seguimiento
    'METRICA_REGRESO_DIAS': (30, 7, 365),       # N3: tasa de regreso
    'METRICA_RETENCION_DIAS': (45, 7, 365),     # N3: retención
}


def interpretar_booleano(valor):
    """True / False si el texto es reconocible; None si está vacío; ValueError si es inválido."""
    if valor is None or str(valor).strip() == '':
        return None
    v = str(valor).strip().lower()
    if v in VERDADEROS:
        return True
    if v in FALSOS:
        return False
    raise ValueError('valor booleano no reconocido')


def interpretar_entero(valor, minimo, maximo):
    if valor is None or str(valor).strip() == '':
        return None
    n = int(str(valor).strip())           # ValueError si no es un entero
    if not minimo <= n <= maximo:
        raise ValueError('fuera de rango')
    return n


def validar(env=None):
    """Devuelve la lista de problemas de configuración (vacía si todo está bien).
    Solo menciona nombres de variables, jamás sus valores."""
    env = os.environ if env is None else env
    problemas = []
    for nombre in SECRETOS_OBLIGATORIOS:
        valor = (env.get(nombre) or '').strip()
        if not valor:
            problemas.append(f'{nombre} no está definida')
        elif hashlib.sha256(valor.encode()).hexdigest() in _VALORES_PUBLICADOS_SHA256:
            problemas.append(f'{nombre} usa un valor que fue público en el repositorio; cámbiala')
    for nombre in BOOLEANOS:
        try:
            interpretar_booleano(env.get(nombre))
        except ValueError:
            problemas.append(f'{nombre} tiene un valor no válido (usa true o false)')
    for nombre, (_, minimo, maximo) in ENTEROS.items():
        try:
            interpretar_entero(env.get(nombre), minimo, maximo)
        except ValueError:
            problemas.append(f'{nombre} debe ser un entero entre {minimo} y {maximo}')
    if env.get('RENDER'):
        try:
            if interpretar_booleano(env.get('SESSION_COOKIE_SECURE')) is False:
                problemas.append('En producción SESSION_COOKIE_SECURE no puede ser false')
        except ValueError:
            pass                                    # ya reportado arriba
    return problemas


def exigir_configuracion(env=None):
    problemas = validar(env)
    if problemas:
        raise ConfigError('Configuración insegura o incompleta: ' + '; '.join(problemas))

# ── Resend (email via HTTP — funciona en Render free tier) ───
RESEND_API_KEY = os.environ.get('RESEND_API_KEY', '')

# ── Gmail (ya no se usa para envío, solo como dirección de contacto) ─
GMAIL_USER     = os.environ.get('GMAIL_USER', 'nomadcutspty@gmail.com')

# ── Yappy (transferencia manual) ─────────────────────────────
YAPPY_NUMERO   = os.environ.get('YAPPY_NUMERO',   '6328-6461')
WHATSAPP_AYUDA = os.environ.get('WHATSAPP_AYUDA', '50769061127')     # W1: vía de ayuda (número público)
PORTAFOLIO_DIR = os.environ.get('PORTAFOLIO_DIR', '')                 # W1: carpeta local del portafolio
# Auditoría · H6: política de sellos (decisión comercial de Jesús): 'visita_completada' | 'visita_pagada'
SELLOS_POLITICA = os.environ.get('SELLOS_POLITICA', 'visita_completada')
YAPPY_DEPOSITO = float(os.environ.get('YAPPY_DEPOSITO', '0'))          # sin anticipo (decidido por Jesús el 23/12/2026)

# ── Yappy Botón de Pago (integración comercial) ───────────────
# Requiere aviso de operación aprobado por Yappy / Banco General
# Solicitar en: https://www.yappy.com.pa/comercial/
YAPPY_MERCHANT_ID  = os.environ.get('YAPPY_MERCHANT_ID',  '')   # ID de comercio
YAPPY_SECRET_KEY   = os.environ.get('YAPPY_SECRET_KEY',   '')   # Llave secreta
YAPPY_BOTON_ACTIVO = os.environ.get('YAPPY_BOTON_ACTIVO', 'true').lower() == 'true'

# ── Admin ────────────────────────────────────────────────────
ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD', '')

# ── Chief of Staff (agente personal, solo lectura de /api/citas) ─
CHIEF_OF_STAFF_TOKEN = os.environ.get('CHIEF_OF_STAFF_TOKEN', '')

# ── Automatizaciones (n8n / WhatsApp): crear citas vía POST /api/citas ─
AUTOMATION_TOKEN = os.environ.get('AUTOMATION_TOKEN', '')

# ── ntfy.sh (notificaciones push gratuitas) ──────────────────
NTFY_TOPIC = os.environ.get('NTFY_TOPIC', '')   # ej: nomadcuts-jesus

# ── WhatsApp (CallMeBot — gratis) ─────────────────────────────
# Para activar: manda "I allow callmebot to send me messages"
# al +34 644 59 78 19 en WhatsApp y recibirás tu apikey
CALLMEBOT_PHONE  = os.environ.get('CALLMEBOT_PHONE',  '')   # ej: 50769061127
CALLMEBOT_APIKEY = os.environ.get('CALLMEBOT_APIKEY', '')

# ── HMAC secret para links de confirmar/rechazar ──────────────
WA_SECRET = os.environ.get('WA_SECRET', '')

# ── Sesión de Flask ───────────────────────────────────────────
SECRET_KEY = os.environ.get('SECRET_KEY', '')


def _entero(nombre, env=None):
    """Valor entero configurado; si falta o es inválido, el valor por defecto seguro.
    (validar() reporta los inválidos y la app no arranca con ellos.)"""
    defecto, minimo, maximo = ENTEROS[nombre]
    env = os.environ if env is None else env
    try:
        n = interpretar_entero(env.get(nombre), minimo, maximo)
    except ValueError:
        return defecto
    return defecto if n is None else n


def _booleano(nombre, env=None):
    """Valor booleano configurado; si falta o es inválido, el valor por defecto seguro."""
    env = os.environ if env is None else env
    try:
        v = interpretar_booleano(env.get(nombre))
    except ValueError:
        return BOOLEANOS[nombre]
    return BOOLEANOS[nombre] if v is None else v


def cookie_segura(env=None):
    """En producción (Render define RENDER) la cookie siempre es Secure."""
    env = os.environ if env is None else env
    return True if env.get('RENDER') else _booleano('SESSION_COOKIE_SECURE', env)


EN_PRODUCCION = bool(os.environ.get('RENDER'))
COOKIE_SEGURA = cookie_segura()
ADMIN_SESION_HORAS = _entero('ADMIN_SESION_HORAS')

# ── Límite de intentos de login ───────────────────────────────
LOGIN_MAX_INTENTOS = _entero('LOGIN_MAX_INTENTOS')
LOGIN_VENTANA_SEG = _entero('LOGIN_VENTANA_SEG')    # 15 min
LOGIN_BLOQUEO_SEG = _entero('LOGIN_BLOQUEO_SEG')    # 15 min
SEGUIMIENTO_VENTANA_DIAS = _entero('SEGUIMIENTO_VENTANA_DIAS')   # hipótesis del piloto: 30 días
PILOTO_PROFESIONALES = _booleano('PILOTO_PROFESIONALES')        # 02A: 0 = flujo anterior aunque exista 0005
PORTAL_PROFESIONALES = _booleano('PORTAL_PROFESIONALES')        # 02B: apagado por defecto; sin 0007, inactivo
# Documento maestro (demostración local; apagado por defecto y reversible):
AGENDA_MULTIPLE = _booleano('AGENDA_MULTIPLE')
LIQUIDACIONES_SIMULADAS = _booleano('LIQUIDACIONES_SIMULADAS')
WEB_NUEVA = _booleano('WEB_NUEVA')
AVISOS_REALES = _booleano('AVISOS_REALES')
ANALITICA_PUBLICA = _booleano('ANALITICA_PUBLICA')
RETENCION_HORAS = _entero('RETENCION_HORAS')
# Revisión 0018 · E: invitado sin evaluación de calidad → pendiente de revisión (recomendado en el piloto; 0 = anterior)
EXIGIR_EVALUACION = _booleano('EXIGIR_EVALUACION')
# Revisión 0018 · D: quién recibe el recargo de zona ('plataforma' | 'profesional'). Vacío = decisión comercial
# pendiente: la liquidación con recargo cobrado queda bloqueada hasta definirlo.
RECARGO_DESTINATARIO = os.environ.get('RECARGO_DESTINATARIO', '').strip().lower()
# UX-03 · piloto local de elección y saldos (apagado = UX-02 exacto)
UX03_PILOTO = _booleano('UX03_PILOTO')
UX05_RECURRENCIA = _booleano('UX05_RECURRENCIA')
POSTULACIONES = _booleano('POSTULACIONES')
NIVELES_PRECIO = _booleano('NIVELES_PRECIO')
RETORNO_ANTELACION_DIAS = _entero('RETORNO_ANTELACION_DIAS')
RETORNO_HORA_INICIO = _entero('RETORNO_HORA_INICIO')
RETORNO_HORA_FIN = _entero('RETORNO_HORA_FIN')
AUTOMATIZACION = _booleano('AUTOMATIZACION')
MARGEN_SIN_MEDIR_MIN = _entero('MARGEN_SIN_MEDIR_MIN')
VENTANA_RESPUESTA_MIN = _entero('VENTANA_RESPUESTA_MIN')
RECORDATORIO_HORAS = _entero('RECORDATORIO_HORAS')
AVISO_ABONO_MIN = _entero('AVISO_ABONO_MIN')
INTERVALO_LARGO_MIN = _entero('INTERVALO_LARGO_MIN')
PROTECCION_ELECCION_MIN = _entero('PROTECCION_ELECCION_MIN')
UBICACION_RECIENTE_MIN = _entero('UBICACION_RECIENTE_MIN')
# Archivo JSON LOCAL con polígonos verificados por sector. Vacío = sin cartografía: el botón de ubicación no aparece.
CARTOGRAFIA_SECTORES = os.environ.get('CARTOGRAFIA_SECTORES', '')
COMISION_DEMO_PCT = _entero('COMISION_DEMO_PCT')
SEGUIMIENTO_CRITERIO_DIAS = _entero('SEGUIMIENTO_CRITERIO_DIAS')
METRICA_REGRESO_DIAS = _entero('METRICA_REGRESO_DIAS')
METRICA_RETENCION_DIAS = _entero('METRICA_RETENCION_DIAS')

# Cuántos proxies de confianza hay delante de la app (Render / Cloudflare).
# 0 = no se confía en ninguna cabecera X-Forwarded-*. Pendiente de verificar en Render+Cloudflare.
TRUSTED_PROXY_HOPS = _entero('TRUSTED_PROXY_HOPS')

# ── API ───────────────────────────────────────────────────────
# Compatibilidad temporal: aceptar ?token= en GET /api/citas (agente Chief of Staff).
API_PERMITIR_TOKEN_EN_URL = _booleano('API_PERMITIR_TOKEN_EN_URL')

# ── Privacidad de ntfy ────────────────────────────────────────
# Los temas de ntfy.sh son públicos para quien conozca el nombre. Solo si el tema está
# protegido (servidor propio o token de acceso) se marca true y se envían enlaces de acción.
NTFY_PRIVADO = _booleano('NTFY_PRIVADO')

# ── General ──────────────────────────────────────────────────
NOMBRE_NEGOCIO = 'NomadCuts'
