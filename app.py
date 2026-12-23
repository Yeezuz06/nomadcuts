# ============================================================
#  NomadCuts — Servidor principal
#  Flask + SQLite + Gmail + Yappy
# ============================================================

from flask import (
    Flask, render_template, request,
    redirect, url_for, session, jsonify, abort, g, send_file, Response
)
import requests, time, hmac, hashlib, re, secrets
from datetime import datetime, date, timedelta, timezone

import os
import config

# Falla al arrancar si faltan secretos obligatorios (nunca imprime sus valores)
config.exigir_configuracion()

import db as dbmod
import crm
import reservas
import metricas
import pagos
import seguimiento
import profesionales
import portal
import reprogramacion
import acuerdos
import agenda
import logistica
import operacion
import cobro
import liquidaciones
import saldos
import servicio
import simulacion
import sugerencias
import niveles
import lugares
import recurrencia
import estilo
import medicion
import fidelizacion
import avisos
import automatizacion
import avisos_cola
import web
import plataforma
import postulaciones
import clientes
import seguridad
from db import get_db
from werkzeug.middleware.proxy_fix import ProxyFix

app = Flask(__name__)
app.secret_key = config.SECRET_KEY
app.jinja_env.globals['enumerate'] = enumerate
app.teardown_appcontext(dbmod.close_db)

# ── Cookies de sesión ─────────────────────────────────────────
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=config.COOKIE_SEGURA,          # solo HTTPS en producción
    PERMANENT_SESSION_LIFETIME=timedelta(hours=config.ADMIN_SESION_HORAS),
)

# IP real del cliente solo si hay proxies de confianza configurados.
# Cada parámetro explícito: solo X-Forwarded-For (y solo si se configuró); nunca proto/host/port/prefix,
# que no se han verificado en Render + Cloudflare. Pendiente de validación (informe 00C).
if config.TRUSTED_PROXY_HOPS:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=config.TRUSTED_PROXY_HOPS,
                            x_proto=0, x_host=0, x_port=0, x_prefix=0)

# ── CSRF en todo POST bajo /admin ─────────────────────────────
app.jinja_env.globals['csrf_token'] = seguridad.token_csrf
app.jinja_env.filters['fecha_legible'] = cobro.fecha_legible        # UX-01: fechas locales legibles
app.jinja_env.filters['hora_legible'] = cobro.hora_legible
app.jinja_env.globals['cobro_presentar'] = lambda cita: cobro.de_db(get_db(), cita)   # UX-02: lectura única del cobro


@app.context_processor
def _ctx_analitica():
    return {'analitica_publica': config.ANALITICA_PUBLICA, 'con_cuenta': not config.AVISOS_REALES,
            'gtm': config.ANALITICA_PUBLICA and config.EN_PRODUCCION}


def _titular():
    """Quién tiene abierta la sesión, sin decirlo: una marca que cambia al salir, al entrar otra persona o al cerrar sesiones."""
    s = {k: session.get(k) for k in ('cliente', 'portal', 'barbero')}
    h = hmac.new(str(app.secret_key).encode(), ('titular' + repr(sorted(s.items(), key=str))).encode(), hashlib.sha256).hexdigest()
    return ''.join(chr(97 + int(x, 16)) for x in h[:20])                       # solo letras: nunca parece un importe


app.context_processor(lambda: {'titular': _titular})


@app.route('/vigencia')
def vigencia():
    """UX-05.1 · la vista restaurada pregunta si la sesión sigue siendo la misma. Solo lectura y sin datos personales."""
    db = get_db()
    if session.get('cliente'):
        _cliente_actual(db)                                    # una sesión revocada en otro equipo deja de contar aquí
    resp = jsonify(titular=_titular())
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.context_processor
def _ctx_cobro():
    try:                                                # UX-02: la regla que VIO el cliente del formulario clásico
        visto = cobro.anticipo_configurado()
    except cobro.ConfiguracionInvalida:
        visto = ''
    return {'regla_cobro': cobro.regla_general(), 'anticipo_visto': visto}   # UX-01: una sola explicación del cobro
app.config['MAX_CONTENT_LENGTH'] = 32 * 1024 * 1024          # 9 fotos de 3 MB y el formulario
app.before_request(seguridad.proteger_csrf)


@app.before_request
def _plataforma_encendida():
    if request.endpoint != 'static':
        plataforma.sincronizar(get_db())
    if config.AVISOS_REALES and (request.path == '/cuenta' or request.path.startswith('/cuenta/')):
        abort(404)                                      # sin WhatsApp automático no hay forma segura de verificar el número


app.context_processor(lambda: {'ux03': config.UX03_PILOTO, 'ux05': config.UX05_RECURRENCIA,
                               'postular': config.POSTULACIONES and postulaciones.activa(get_db())})


@app.before_request
def _plazos_de_respuesta():
    """UX-03: antes de cualquier ACCIÓN se cierran las solicitudes cuyo plazo venció. Los GET no escriben nunca."""
    if request.method == 'POST' and config.UX03_PILOTO and request.endpoint not in (None, 'static'):
        sugerencias.cerrar_vencidas(get_db(), ahora_panama())

LIMITADOR_LOGIN = seguridad.LimitadorIntentos(
    maximo=config.LOGIN_MAX_INTENTOS,
    ventana=config.LOGIN_VENTANA_SEG,
    bloqueo=config.LOGIN_BLOQUEO_SEG,
)


@app.errorhandler(413)
def error_413(e):
    mensaje = 'Las fotos pesan demasiado. Elige menos o más ligeras.'
    if request.path == '/trabaja-con-nosotros' and postulaciones.activa(get_db()):
        return render_template('web/postular.html', **_contexto_web(
            get_db(), f={}, elegidos=[], errores={'general': mensaje}, P=postulaciones, catalogo=profesionales.CATALOGO,
            clave=secrets.token_urlsafe(24), enviada=False)), 413
    return render_template('admin_error.html', mensaje=mensaje), 413


@app.errorhandler(400)
def error_400(e):
    if getattr(e, 'description', '') == 'csrf':
        if request.path == '/admin/login':
            return render_template('admin_login.html',
                                   error='La página expiró. Vuelve a intentarlo.'), 400
        return (render_template('admin_error.html',
                                mensaje='La acción no se pudo verificar (la página expiró). '
                                        'Vuelve al panel e inténtalo de nuevo.'), 400)
    return e

# Panamá es UTC-5 todo el año (sin horario de verano)
PANAMA_TZ = timezone(timedelta(hours=-5))


def ahora_panama():
    """Fecha y hora actuales en Panamá (UTC-5). Todas las reglas de "pasado/futuro" la usan."""
    return datetime.now(PANAMA_TZ)


def hoy_panama():
    return ahora_panama().date()

def precio_de_servicio(servicio):
    """'Corte Clásico — $15' → 15.0 ; sin precio → 0.0"""
    m = re.search(r'\$\s*(\d+(?:\.\d+)?)', servicio or '')
    return float(m.group(1)) if m else 0.0

# ── Anti-spam: rate limit por IP ──────────────────────────────
_resena_timestamps: dict[str, float] = {}   # ip → último envío
RESENA_COOLDOWN = 3600  # 1 hora entre reseñas por IP


DIAS_SEMANA = ['lunes','martes','miércoles','jueves','viernes','sábado','domingo']
# Python weekday(): 0=lunes … 6=domingo


# ── Base de datos ─────────────────────────────────────────────

def init_db():
    with app.app_context():
        conn = get_db()
        dbmod.crear_esquema(conn)

        importadas = dbmod.importar_sqlite_si_vacio(conn)
        if importadas:
            print(f'✓ Datos importados de SQLite a Postgres: {importadas}')

        # Promociones de ejemplo
        if conn.execute('SELECT COUNT(*) FROM promociones').fetchone()[0] == 0:
            conn.executemany(
                'INSERT INTO promociones (titulo, descripcion, descuento) VALUES (?,?,?)',
                [
                    ('Pack Lunes y Martes', 'Corte + Barba cualquier lunes o martes.', '20% OFF'),
                    ('Trae un amigo', 'Tú y tu amigo reciben descuento en su próxima visita.', '15% OFF'),
                    ('Primera visita', 'Descuento especial para nuevos clientes de NomadCuts.', '10% OFF'),
                ]
            )

        # Horario por defecto: lunes–sábado, domingo cerrado
        if conn.execute('SELECT COUNT(*) FROM horario').fetchone()[0] == 0:
            conn.executemany(
                'INSERT INTO horario (dia, activo, hora_inicio, hora_fin) VALUES (?,?,?,?)',
                [
                    ('lunes',     1, '08:00', '18:00'),
                    ('martes',    1, '08:00', '18:00'),
                    ('miércoles', 1, '08:00', '18:00'),
                    ('jueves',    1, '08:00', '18:00'),
                    ('viernes',   1, '08:00', '18:00'),
                    ('sábado',    1, '09:00', '16:00'),
                    ('domingo',   0, '09:00', '14:00'),
                ]
            )

        # Rellenar precio DESCONOCIDO (NULL) de citas viejas a partir del nombre del servicio. Un 0 puede ser
        # intencional (canje TARJETA): nunca se reescribe al arrancar; los ceros sin canje se listan para revisión
        # individual (crm: inconsistencias «precio_cero_sin_canje»). Auditoría · H6.
        for r in conn.execute(
                'SELECT id, servicio FROM citas WHERE precio IS NULL').fetchall():
            p = precio_de_servicio(r['servicio'])
            if p:
                conn.execute('UPDATE citas SET precio=? WHERE id=?', (p, r['id']))
        conn.commit()

        # Registro de clientes: rellena teléfonos normalizados y crea clientes
        crm.sincronizar(conn)


# ── Helpers de horario ────────────────────────────────────────

def get_horario_dia(fecha_str):
    """Devuelve el row de horario para la fecha dada (None si la fecha es inválida)."""
    return reservas.horario_del_dia(get_db(), fecha_str)

def generar_horas(hora_inicio, hora_fin):
    """Genera lista de horas en punto entre hora_inicio y hora_fin (exclusivo)."""
    return reservas.generar_horas(hora_inicio, hora_fin)

# ── ntfy.sh (push notifications) ─────────────────────────────

def ntfy_nueva_cita(cita_id, nombre=None, servicio=None, fecha=None, hora=None, direccion=None):
    """
    Push al teléfono del dueño SIN datos personales: solo la referencia de la cita.
    Los temas de ntfy.sh se pueden leer si alguien conoce el nombre, así que por defecto
    solo se envía un enlace al panel autenticado. Los enlaces de confirmar/rechazar
    (que llevan a la pantalla de confirmación L1) solo se agregan si NTFY_PRIVADO=true.
    """
    if not config.NTFY_TOPIC:
        return
    base = 'https://nomadcuts.online'
    acciones = [{'action': 'view', 'label': 'Abrir panel', 'url': f'{base}/admin#pendientes', 'clear': True}]
    if config.NTFY_PRIVADO:
        acciones += [
            {'action': 'view', 'label': 'Confirmar',
             'url': f'{base}/cita/ok/{cita_id}/{_wa_token("ok", cita_id)}', 'clear': True},
            {'action': 'view', 'label': 'Rechazar',
             'url': f'{base}/cita/no/{cita_id}/{_wa_token("no", cita_id)}', 'clear': True},
        ]
    try:
        r = requests.post(
            'https://ntfy.sh',
            json={
                'topic':    config.NTFY_TOPIC,
                'title':    f'Nueva cita #{cita_id}',
                'message':  f'Hay una solicitud nueva (cita #{cita_id}). Revísala en el panel.',
                'priority': 4,
                'tags':     ['scissors', 'calendar'],
                'click':    f'{base}/admin#pendientes',
                'actions':  acciones,
            },
            timeout=8
        )
        print(f'[ntfy] cita #{cita_id}: respuesta {r.status_code}')
    except Exception as e:
        print(f'[ntfy] ERROR: {type(e).__name__}')

# ── WhatsApp (CallMeBot) ──────────────────────────────────────

def _wa_token(accion: str, cita_id: int) -> str:
    """Genera un token HMAC corto para confirmar/rechazar por link."""
    msg = f'{accion}:{cita_id}'.encode()
    return hmac.new(config.WA_SECRET.encode(), msg, hashlib.sha256).hexdigest()[:20]


def whatsapp_nueva_cita(cita_id, nombre, servicio, fecha, hora, direccion):
    """Envía notificación WhatsApp al admin con links para confirmar/rechazar."""
    if not config.CALLMEBOT_PHONE or not config.CALLMEBOT_APIKEY:
        return

    tok_ok = _wa_token('ok', cita_id)
    tok_no = _wa_token('no', cita_id)
    base   = 'https://nomadcuts.online'

    serv_corto = servicio.split('—')[0].strip()
    texto = (
        f'🔔 Nueva cita #{cita_id}\n'
        f'👤 {nombre}\n'
        f'✂️ {serv_corto}\n'
        f'📅 {fecha}  🕐 {hora}\n'
        f'📍 {direccion or "Sin dirección"}\n\n'
        f'✅ Confirmar: {base}/cita/ok/{cita_id}/{tok_ok}\n'
        f'❌ Rechazar: {base}/cita/no/{cita_id}/{tok_no}'
    )

    try:
        requests.get(
            'https://api.callmebot.com/whatsapp.php',
            params={
                'phone':  config.CALLMEBOT_PHONE,
                'text':   texto,
                'apikey': config.CALLMEBOT_APIKEY,
            },
            timeout=10
        )
    except Exception as e:
        print(f'⚠  WhatsApp error: {e}')


# ── Emails ────────────────────────────────────────────────────

def _enviar_email_sync(destinatario, asunto, html):
    """Envía el email via Resend API (HTTP — funciona en Render free tier).
    Devuelve 'enviada' si Resend lo aceptó, 'omitida' si no hay destinatario, o 'fallida'."""
    if not destinatario:
        return 'omitida'
    try:
        resp = requests.post(
            'https://api.resend.com/emails',
            headers={
                'Authorization': f'Bearer {config.RESEND_API_KEY}',
                'Content-Type': 'application/json',
            },
            json={
                'from': f'{config.NOMBRE_NEGOCIO} <citas@nomadcuts.online>',
                'to': [destinatario],
                'subject': asunto,
                'html': html,
            },
            timeout=15
        )
        if resp.status_code == 200 or resp.status_code == 201:
            print('✉  Correo enviado')
            return 'enviada'
        print(f'⚠  Email error {resp.status_code}')
    except Exception as e:
        print(f'⚠  Email error: {type(e).__name__}')
    return 'fallida'


def enviar_email(destinatario, asunto, html):
    """Envía el correo directo (Resend HTTP es rápido, no necesita hilo). Devuelve el resultado."""
    return _enviar_email_sync(destinatario, asunto, html)


_AVISO_YA_ENVIADO = ('nueva_solicitud', 'aceptacion', 'correo_reserva', 'correo_reserva_sin_anticipo', 'correo_reserva_admin', 'codigo')


def _avisar_dueno(titulo, texto):
    """ntfy + correo a NomadCuts. Los textos de la cola no llevan nombre, teléfono ni dirección."""
    if config.NTFY_TOPIC:
        try:
            requests.post('https://ntfy.sh', json={'topic': config.NTFY_TOPIC, 'title': titulo, 'message': texto, 'priority': 4,
                                                   'click': 'https://nomadcuts.online/admin'}, timeout=8)
        except Exception as e:
            print(f'[ntfy] ERROR: {type(e).__name__}')
    enviar_email(config.GMAIL_USER, titulo, _base_email(f'<p>{texto}</p><p><a href="https://nomadcuts.online/admin" style="color:#C9A84C;">Ver en el panel</a></p>'))


def _entregar_aviso(db, a):
    """Entrega real de un aviso de la cola. El cliente recibe correo si lo dejó; el barbero no tiene canal propio todavía,
    así que Jesús recibe el recado para pasárselo."""
    if a['evento'] in _AVISO_YA_ENVIADO or a['privado']:
        return
    if a['destinatario'] == 'administrador':
        return _avisar_dueno('NomadCuts', a['texto'])
    if a['destinatario'].startswith('profesional:'):
        p = profesionales.obtener(db, int(a['destinatario'].split(':')[1]))
        if p and p['rol'] != 'titular':
            _avisar_dueno(f"Avísale a {p['nombre'].split()[0]} por WhatsApp", a['texto'])
        return
    f = db.execute('SELECT email FROM citas WHERE id=?', (a['cita_id'],)).fetchone() if a['cita_id'] else None
    if f and f['email']:
        enviar_email(f['email'], f"Tu cita #{a['cita_id']} — {config.NOMBRE_NEGOCIO}", _base_email(f"<p>{a['texto']}</p>"))


avisos_cola.ENVIADOR = _entregar_aviso


def _base_email(contenido):
    return f"""
    <div style="font-family:sans-serif;max-width:560px;margin:0 auto;background:#0A0A0A;
                color:#F0EDE8;padding:40px 32px;border-radius:8px;">
      <h1 style="font-size:26px;color:#C9A84C;margin-bottom:2px;">NomadCuts</h1>
      <p style="color:#6B6760;margin-top:0;margin-bottom:28px;font-size:12px;">
        Barbería a domicilio · Panamá
      </p>
      {contenido}
      <p style="color:#444;font-size:12px;margin-top:28px;">
        ¿Preguntas? <a href="mailto:{config.GMAIL_USER}" style="color:#C9A84C;">
        {config.GMAIL_USER}</a>
      </p>
    </div>"""


def _tabla_cita(servicio, fecha, hora, extra=''):
    return f"""
    <div style="background:#1C1C1C;border:1px solid #252525;border-radius:6px;
                padding:20px;margin:16px 0;">
      <table style="width:100%;border-collapse:collapse;font-size:14px;">
        <tr><td style="color:#6B6760;padding:7px 0;border-bottom:1px solid #252525;">Servicio</td>
            <td style="text-align:right;padding:7px 0;border-bottom:1px solid #252525;">{servicio}</td></tr>
        <tr><td style="color:#6B6760;padding:7px 0;border-bottom:1px solid #252525;">Fecha</td>
            <td style="text-align:right;padding:7px 0;border-bottom:1px solid #252525;">{fecha}</td></tr>
        <tr><td style="color:#6B6760;padding:7px 0;">Hora</td>
            <td style="text-align:right;padding:7px 0;">{hora}</td></tr>
      </table>
      {extra}
    </div>"""


def email_pendiente_pago(nombre, email, servicio, fecha, hora, cita_id, exigencia=None):
    ex = exigencia                                 # UX-02: siempre la evaluada al crear la cita (nunca el ajuste de hoy)
    if ex is None:
        return 'omitida'
    if not ex['al_reservar']:                      # UX-01: sin anticipo o cubierto → ninguna instrucción de depósito
        html = _base_email(f"""
      <h2 style="font-size:19px;margin-bottom:6px;">Recibimos tu solicitud, {nombre}</h2>
      <p style="color:#9A9790;">{cobro.texto_reserva(ex)}. NomadCuts confirmará el horario y quién te atiende.</p>
      {_tabla_cita(servicio, fecha, hora)}""")
        return enviar_email(email, f'✂ Recibimos tu solicitud #{cita_id} — {config.NOMBRE_NEGOCIO}', html)
    yappy_box = f"""
    <div style="background:#110D00;border:1px solid #3A2800;border-radius:6px;
                padding:18px;margin-top:16px;">
      <p style="color:#C9A84C;font-weight:600;margin:0 0 10px;">💳 Deposita {pagos.formatear(ex['al_reservar'])} por Yappy</p>
      <p style="color:#9A9790;font-size:13px;margin:0 0 10px;">
        Envía al número <strong style="color:#F0EDE8;">{config.YAPPY_NUMERO}</strong>
        y escribe en el comentario:
      </p>
      <div style="background:#1A1A1A;border-radius:4px;padding:10px;text-align:center;">
        <span style="color:#C9A84C;font-weight:700;">NomadCuts #{cita_id}</span>
      </div>
    </div>"""
    html = _base_email(f"""
      <h2 style="font-size:19px;margin-bottom:6px;">¡Un paso más, {nombre}!</h2>
      <p style="color:#9A9790;">Recibimos tu solicitud. Realiza el depósito para confirmar.</p>
      {_tabla_cita(servicio, fecha, hora)}
      {yappy_box}""")
    return enviar_email(email, f'✂ Completa tu reservación #{cita_id} — {config.NOMBRE_NEGOCIO}', html)


def email_confirmacion_final(nombre, email, servicio, fecha, hora, cita_id, con_deposito=False, parcial=None):
    html = _base_email(f"""
      <div style="background:#0A1A0A;border:1px solid #1A3A1A;border-radius:6px;
                  padding:14px 18px;margin-bottom:16px;">
        <span style="color:#4CAF50;font-weight:600;">✅ ¡Cita confirmada!</span>
      </div>
      <p style="color:#9A9790;">
        Hola <strong style="color:#F0EDE8;">{nombre}</strong>,
        {'tu depósito fue verificado y tu cita está confirmada' if con_deposito else 'tu cita está confirmada'}. {parcial or ''} ¡Te esperamos!
      </p>
      {_tabla_cita(servicio, fecha, hora)}
      <p style="color:#9A9790;font-size:13px;">
        Nos pondremos en contacto para confirmar la dirección exacta.
      </p>""")
    return enviar_email(email, f'✅ Cita #{cita_id} confirmada — {config.NOMBRE_NEGOCIO}', html)


def email_rechazo(nombre, email, cita_id, presentacion=None):
    # UX-02: la mención de dinero sale de la evidencia de pagos (presentación única), nunca del estado anterior.
    p = presentacion or {}
    if p.get('por_verificar'):
        texto = (f"no pudimos confirmar tu solicitud. Tenemos {pagos.formatear(p['por_verificar'])} declarados que aún no "
                 "pudimos verificar: escríbenos y lo revisamos contigo.")
    elif p.get('a_favor'):
        texto = (f"tu solicitud fue cancelada. No tienes nada por pagar y tienes {pagos.formatear(p['a_favor'])} a tu favor "
                 "en revisión: NomadCuts te contactará.")
    else:
        texto = 'tu solicitud fue cancelada. No tienes nada por pagar.'
    html = _base_email(f"""
      <h2 style="font-size:19px;margin-bottom:6px;">Sobre tu cita #{cita_id}</h2>
      <p style="color:#9A9790;">
        Hola {nombre}, {texto}<br>
        Si quieres otro horario, escríbenos.
      </p>""")
    return enviar_email(email, f'Actualización cita #{cita_id} — {config.NOMBRE_NEGOCIO}', html)


# ── Rutas públicas ────────────────────────────────────────────

def _dias_abiertos_texto(db):
    """'sábado y domingo' / 'viernes, sábado y domingo' según el horario activo."""
    activos = {r['dia'] for r in db.execute('SELECT dia FROM horario WHERE activo=1').fetchall()}
    dias = [d for d in DIAS_SEMANA if d in activos]
    if not dias:
        return ''
    if len(dias) == 7:
        return 'todos los días'
    if len(dias) == 1:
        return dias[0]
    return ', '.join(dias[:-1]) + ' y ' + dias[-1]


@app.route('/')
def inicio():
    db = get_db()
    if web.activa(db):                                     # W1: variante nueva, solo con WEB_NUEVA + 0016
        return render_template('web/inicio.html', **_contexto_web(db))
    return render_template('index.html',
        dias_abiertos=_dias_abiertos_texto(db),
        resenas=db.execute('SELECT * FROM resenas WHERE aprobada=1 ORDER BY creado_en DESC').fetchall())


@app.route('/resenas', methods=['POST'])
def nueva_resena():
    # ── Honeypot: bots llenan el campo "website", humanos no ──
    honeypot = request.form.get('website', '').strip()
    if honeypot:
        return redirect(url_for('inicio') + '#resenas')

    nombre     = request.form.get('nombre', '').strip()
    comentario = request.form.get('comentario', '').strip()
    estrellas  = int(request.form.get('estrellas', 5))

    # ── Validaciones básicas ──
    if not nombre or len(comentario) < 20 or not (1 <= estrellas <= 5):
        return redirect(url_for('inicio') + '#resenas')

    # ── Rate limit: 1 reseña por IP por hora ──
    ip  = request.remote_addr or 'unknown'
    now = time.time()
    if now - _resena_timestamps.get(ip, 0) < RESENA_COOLDOWN:
        return redirect(url_for('inicio') + '#resenas')
    _resena_timestamps[ip] = now

    # ── Guardar con aprobación pendiente ──
    db = get_db()
    db.execute(
        'INSERT INTO resenas (nombre, comentario, estrellas, aprobada) VALUES (?,?,?,?)',
        (nombre, comentario, estrellas, 0)
    )
    db.commit()
    return redirect(url_for('inicio') + '#resenas')


@app.route('/sitemap.xml')
def sitemap():
    from flask import Response
    pages = [
        ('https://nomadcuts.online/',          '1.0',  'weekly'),
        ('https://nomadcuts.online/servicios', '0.9',  'monthly'),
        ('https://nomadcuts.online/agendar',   '0.9',  'weekly'),
        ('https://nomadcuts.online/promociones', '0.7', 'monthly'),
        ('https://nomadcuts.online/estilos',   '0.8',  'monthly'),
        ('https://nomadcuts.online/historia',  '0.6',  'monthly'),
    ]
    if postulaciones.activa(get_db()):
        pages.append(('https://nomadcuts.online/trabaja-con-nosotros', '0.5', 'monthly'))
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, pri, freq in pages:
        xml.append(f'  <url><loc>{loc}</loc><priority>{pri}</priority><changefreq>{freq}</changefreq></url>')
    xml.append('</urlset>')
    return Response('\n'.join(xml), mimetype='application/xml')


@app.route('/robots.txt')
def robots():
    from flask import Response
    txt = 'User-agent: *\nAllow: /\nSitemap: https://nomadcuts.online/sitemap.xml\n'
    if web.activa(get_db()):                               # W1: áreas privadas y resultados personalizados fuera
        txt = ('User-agent: *\nAllow: /\n' + ''.join(f'Disallow: {r}\n' for r in RUTAS_NO_INDEXABLES)
               + 'Sitemap: https://nomadcuts.online/sitemap.xml\n')
    return Response(txt, mimetype='text/plain')


@app.route('/servicios')
def servicios():
    return render_template('servicios.html', con_niveles=niveles.activo(get_db()), P=niveles.PRECIOS_PRO)


@app.route('/promociones')
def promociones():
    return render_template('promociones.html')


@app.route('/estilos')
def estilos():
    return render_template('estilos.html')


@app.route('/historia')
def historia():
    return render_template('historia.html')


# ── Web nueva · W1/W2/W3 (WEB_NUEVA + migración 0016; apagada → nada de esto existe) ──

LIMITADOR_CLIENTE = seguridad.LimitadorIntentos(
    maximo=config.LOGIN_MAX_INTENTOS, ventana=config.LOGIN_VENTANA_SEG, bloqueo=config.LOGIN_BLOQUEO_SEG)
RUTAS_NO_INDEXABLES = ('/admin', '/portal', '/cuenta', '/mi-cita', '/disponibilidad', '/reservar', '/offline')
RUTAS_PRIVADAS_CLIENTE = ('/cuenta', '/mi-cita')
PWA_VERSION = '2026-12-plataforma'
PWA_PRECACHE = ('/offline', '/static/css/web.css', '/static/js/web.js', '/static/js/buscar-lugar.js', '/static/js/vigencia.js', '/static/img/logo.png',
                '/static/img/icon-192.png', '/static/img/icon-512.png', '/static/img/favicon-32.png')


def _web_o_404():
    if not web.activa(get_db()):
        abort(404)


def _contexto_web(db, **extra):
    import profesionales as PR
    ctx = dict(zonas=agenda.zonas(db), servicios=crm.SERVICIOS, equipo=web.publicos(db),
               resenas=servicio.publicadas(db) if servicio.disponible(db) else [],
               hoy=hoy_panama().isoformat(), multiple=agenda.multiple(db), ayuda=config.WHATSAPP_AYUDA,
               duracion=_duraciones(db), deposito=config.YAPPY_DEPOSITO, pwa_version=PWA_VERSION,
               analitica=config.ANALITICA_PUBLICA and fidelizacion.disponible(db),
               sectores=sugerencias.sectores(db), piloto_ux03=sugerencias.activo(db),
               sectores_todos=[dict(s, otros=lugares.otros_nombres(s['nombre_norm'])) for s in sugerencias.sectores(db, todos=True)],
               cartografia=bool(sugerencias.cartografia(db)), niveles_precio=niveles.activo(db), precios_pro=niveles.PRECIOS_PRO,
               nivel_txt=niveles.NOMBRES, dias=[(hoy_panama() + timedelta(days=i)).isoformat() for i in range(7)])
    ctx.update(extra)
    return ctx


def _duraciones(db):
    res = {}
    for valor, nombre, _ in crm.SERVICIOS:
        try:
            res[valor] = agenda.parametros_servicio(db, nombre)[0]          # (duración, preparación, limpieza)
        except Exception:
            res[valor] = 60
    return res


@app.after_request
def _web_privada(resp):
    p = request.path
    if p == '/portal' or p.startswith('/portal/'):        # revisión 0018: al salir del portal no queda nada en caché
        resp.headers['Cache-Control'] = 'no-store'
        resp.headers['X-Robots-Tag'] = 'noindex, nofollow'
    if any(p == r or p.startswith(r + '/') for r in RUTAS_PRIVADAS_CLIENTE):
        resp.headers['Cache-Control'] = 'no-store'
        resp.headers['Referrer-Policy'] = 'no-referrer'
        resp.headers['X-Robots-Tag'] = 'noindex, nofollow'
    elif p in ('/disponibilidad', '/reservar', '/offline'):
        resp.headers['X-Robots-Tag'] = 'noindex'
        if p != '/offline':
            resp.headers['Cache-Control'] = 'no-store'      # disponibilidad dinámica: nunca en caché
    return resp


@app.route('/disponibilidad')
def disponibilidad_publica():
    """W1 · «Ver disponibilidad»: LECTURA PURA (no escribe en GET). Sin oferta → próximos días y ayuda."""
    db = get_db()
    if not web.activa(db):
        return redirect(url_for('agendar'))
    a = request.args
    servicio_v = a.get('servicio') if a.get('servicio') in {v for v, _, _ in crm.SERVICIOS} else crm.SERVICIOS[0][0]
    zona_id = a.get('zona_id') if str(a.get('zona_id', '')).isdigit() else None
    perfil = next((p for p in web.publicos(db) if p['slug'] == a.get('profesional')), None)
    if sugerencias.activo(db):
        return _disponibilidad_sector(db, a, servicio_v, zona_id, perfil)
    res = web.buscar(db, a.get('fecha') or hoy_panama().isoformat(), servicio_v, zona_id, ahora_panama(),
                     perfil['profesional_id'] if perfil else None)
    return render_template('web/disponibilidad.html', **_contexto_web(
        db, r=res, servicio_v=servicio_v, zona_id=zona_id, perfil=perfil, zona_txt=(agenda.zona(db, zona_id) or {}).get('nombre')))


def _disponibilidad_sector(db, a, servicio_v, zona_id, perfil):
    """UX-03 · 1) sector y hora; 2) con la hora elegida, una sugerencia y las demás opciones. Lectura pura."""
    ahora = ahora_panama()
    sec = sugerencias.sector(db, a.get('sector'))
    if sec:
        zona_id = str(sec['zona_id'])
    sin_sector = a.get('sector') == 'otro'
    if sin_sector:
        zona_id = None
    fecha = reservas.normalizar_fecha(a.get('fecha') or '') or hoy_panama().isoformat()
    hora = reservas.normalizar_hora(a.get('hora') or '')
    base = dict(rep=_vinculo(db, dict(rep=a.get('rep'), servicio=servicio_v)), sector_sel=sec, sin_sector=sin_sector, servicio_v=servicio_v, zona_id=zona_id, perfil=perfil,
                zona_txt=(agenda.zona(db, zona_id) or {}).get('nombre'), hora=hora, el=None, proxima=None)
    if not sec:                                    # UX-04.1: sin sector abierto solo hay consulta de cobertura
        pedido = next((s for s in sugerencias.sectores(db, todos=True) if str(s['id']) == str(a.get('sector'))), None)
        base.update(sector_sel=pedido, zona_id=None, zona_txt=None, sin_cobertura='cerrado' if pedido else 'desconocido' if sin_sector else None,
                    sector_pedido=pedido, falta_sector=True, consulta=a.get('consulta'))
        return render_template('web/disponibilidad.html', **_contexto_web(
            db, r={'fecha': fecha, 'horas': [], 'alternativas': []}, **base))
    if not hora:
        res = web.buscar(db, fecha, servicio_v, zona_id, ahora, perfil['profesional_id'] if perfil else None)
        return render_template('web/disponibilidad.html', **_contexto_web(db, r=res, **base))
    libre = hora in web.horas_libres(db, fecha, servicio_v, zona_id, ahora)
    c = _cliente_actual(db)
    pref = fidelizacion.preferencias(db, c['tel']) if c else None
    fav = (pref or {}).get('profesional_favorito_id')
    previos = {p['profesional_id'] for v in recurrencia.visitas(db, c['tel'], ahora.date()) for p in [acuerdos.prestador(db, v['id'])]
               if p} if c and recurrencia.activo(db) else set() if recurrencia.activo(db) else None
    ops = sugerencias.para_cliente(db, sugerencias.hipotetica(fecha, hora, servicio_v, zona_id), ahora, fav, previos) \
        if libre and zona_id else []
    elegido = next((o for o in ops if perfil and o['slug'] == perfil['slug']), None)
    recargo = (agenda.zona(db, zona_id) or {}).get('recargo_centavos') or 0
    base['recargo_sel'] = recargo
    base['el'] = {'libre': libre, 'opciones': ops, 'elegido': elegido,
                  'favorito_fuera': fav and zona_id and not perfil and not any(o['favorito'] for o in ops) and
                  next((p['nombre'] for p in web.publicos(db) if p['profesional_id'] == fav), None)}
    if perfil and not elegido:                     # nunca se sustituye en silencio: su próxima hora y otras personas
        base['proxima'] = sugerencias.proxima_hora(db, fecha, servicio_v, zona_id, perfil['profesional_id'], ahora)
    return render_template('web/disponibilidad.html', **_contexto_web(db, r={'fecha': fecha, 'horas': [], 'alternativas': []}, **base))


@app.route('/cobertura/consulta', methods=['POST'])
def cobertura_consulta():
    """UX-04.1 · «Avísales que hay interés aquí»: suma demanda agregada. Sin datos de contacto ni promesa de servicio."""
    _web_o_404()
    db, f = get_db(), request.form
    if not sugerencias.activo(db):
        abort(404)
    session.setdefault('visita', secrets.token_urlsafe(9))
    sugerencias.consultar_cobertura(db, f.get('sector'), f.get('servicio'), session['visita'], ahora_panama())
    return redirect(url_for('disponibilidad_publica', sector=f.get('sector') or 'otro', servicio=f.get('servicio') or '', consulta='ok'))


@app.route('/sectores.json')
def sectores_cartografia():
    """UX-03 · polígonos verificados para calcular el sector EN el teléfono. Sin cartografía → 404 y sin botón."""
    _web_o_404()
    datos = sugerencias.cartografia(get_db())
    if not datos:
        abort(404)
    return jsonify({'sectores': datos})


@app.route('/equipo/<slug>')
def equipo_ficha(slug):
    _web_o_404()
    db = get_db()
    f = web.ficha_publica(db, slug, ahora_panama())
    if not f:
        abort(404)
    return render_template('web/equipo.html', **_contexto_web(db, p=f, no_indexar=True))   # se muestra al reservar, no en buscadores


@app.route('/portafolio/<int:img_id>')
def portafolio_imagen(img_id):
    r = web.imagen_servible(get_db(), img_id)
    if not r:
        abort(404)
    resp = send_file(r[0], mimetype=r[1], max_age=3600)
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    return resp


LIMITADOR_POSTULAR = seguridad.LimitadorIntentos(maximo=5, ventana=3600, bloqueo=3600)     # envíos por IP y hora


@app.route('/trabaja-con-nosotros', methods=['GET', 'POST'])
def postular():
    """Formulario público para barberos. Enviar no crea ningún perfil: lo revisa NomadCuts."""
    db = get_db()
    if not postulaciones.activa(db):
        abort(404)
    f, errores, codigo = request.form, {}, 200
    if request.method == 'POST':
        ip = seguridad.ip_cliente()
        if LIMITADOR_POSTULAR.segundos_restantes(ip):
            errores, codigo = {'general': 'Recibimos varios envíos desde esta conexión. Inténtalo de nuevo en una hora.'}, 429
        else:
            try:
                postulaciones.enviar(db, f.get('clave'), f, f.getlist('servicios'),
                                     request.files['foto'].read() if 'foto' in request.files else b'',
                                     [x.read() for x in request.files.getlist('trabajos') if x.filename], ahora_panama())
                LIMITADOR_POSTULAR.fallo(ip)
                sid = postulaciones.autenticar(db, f.get('telefono'), f.get('contrasena'))
                if sid:                                          # 0028: entra directo a ver cómo quedó su perfil
                    session.clear()
                    session['barbero'] = sid
                    return redirect(url_for('mi_perfil', ok='creado'))
                return redirect(url_for('postular', ok='1'))
            except postulaciones.PostulacionInvalida as e:
                errores, codigo = e.errores, 400
    resp = app.make_response((render_template('web/postular.html', **_contexto_web(
        db, f=f, elegidos=f.getlist('servicios'), errores=errores, P=postulaciones, catalogo=profesionales.CATALOGO,
        clave=f.get('clave') or secrets.token_urlsafe(24), enviada=request.args.get('ok') == '1', **_perfil_ctx(db, f))), codigo))
    resp.headers['Cache-Control'] = 'no-store'
    return resp


def _perfil_ctx(db, f):
    if not postulaciones.con_perfil(db):
        return {'zonas_perfil': []}
    return dict(zonas_perfil=postulaciones.zonas(db), zonas_mias={int(z) for z in f.getlist('zonas') if z.isdigit()},
                dias_mios={int(d) for d in f.getlist('dias') if d.isdigit()} if request.method == 'POST' else set(range(6)),
                desde=f.get('desde', '09:00'), hasta=f.get('hasta', '18:00'), nombres_dias=postulaciones.DIAS)


@app.route('/mi-perfil', methods=['GET', 'POST'])
def mi_perfil():
    """0028 · el barbero ve su ficha como la verá el cliente y la corrige hasta que NomadCuts la revise."""
    db = get_db()
    p = postulaciones.mia(db, session.get('barbero'))
    if not p:
        rid = session.pop('barbero', None)
        cuenta = postulaciones.cuenta_aprobada(db, rid)
        if cuenta:                                               # ya lo aprobaron: pasa a su portal con la misma sesión
            session.clear()
            session.permanent = True
            session['portal'] = {'c': cuenta['id'], 'v': cuenta['version_sesion']}
            return redirect(url_for('portal_propuestas'))
        return redirect(url_for('portal_entrar'))
    errores, codigo = {}, 200
    if request.method == 'POST':
        try:
            postulaciones.corregir(db, p['id'], request.form, ahora_panama())
            return redirect(url_for('mi_perfil', ok='guardado'))
        except postulaciones.PostulacionInvalida as e:
            if e.codigo == 'ya_revisada':
                return redirect(url_for('mi_perfil'))
            errores, codigo = e.errores, 400
    elegido = dict(zonas_perfil=postulaciones.zonas(db), zonas_mias=set(p['zonas']), dias_mios={d for d, _, _ in p['semana']},
                   desde=p['semana'][0][1], hasta=p['semana'][0][2], nombres_dias=postulaciones.DIAS)
    resp = app.make_response((render_template('web/mi_perfil.html', **_contexto_web(
        db, p=p, errores=errores, catalogo=profesionales.CATALOGO, ok=request.args.get('ok'),
        **(_perfil_ctx(db, request.form) if errores else elegido))), codigo))
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/mi-perfil/foto/<int:img_id>')
def mi_perfil_foto(img_id):
    db = get_db()
    p = postulaciones.mia(db, session.get('barbero'))
    r = postulaciones.foto(db, img_id, p['id']) if p else None
    if not r:
        abort(404)
    resp = send_file(r[0], mimetype=r[1])
    resp.headers['X-Content-Type-Options'], resp.headers['Cache-Control'] = 'nosniff', 'private, no-store'
    return resp


@app.route('/mi-perfil/salir', methods=['POST'])
def mi_perfil_salir():
    session.pop('barbero', None)
    return redirect(url_for('portal_entrar'))


def _propuesta_web(db, sel, perfil, cupon, telefono):
    """UX-02 · 3.2: UNA propuesta (servicio, zona, profesional, fecha, hora, beneficio, total, recargo, anticipo y resto)
    para el texto y para la referencia del formulario. UX-05: la comparten /reservar y «Repite tu corte». Solo lectura."""
    servicio_v = sel['servicio']
    zona = agenda.zona(db, sel['zona_id']) if sel['zona_id'] else None
    precio = niveles.precio(db, servicio_v, perfil['profesional_id'] if perfil else None)
    recargo = (zona.get('recargo_centavos') or 0) if zona and zona.get('activa') else 0   # igual que copiar_en_cita
    est = {'servicio': pagos.centavos_de_precio(precio), 'recargo': recargo,
           'total': pagos.centavos_de_precio(precio) + recargo, 'f': pagos.formatear, 'cupon': None, 'nivel': niveles.NOMBRES[niveles.de(db, perfil['profesional_id'] if perfil else None)]
           if niveles.activo(db) else None}
    cup = (cupon or '').strip().upper()[:30]
    if cup:                                         # H6: precio final con el cupón validado (solo lectura)
        try:
            con = crm.validar_cupon(db, telefono, servicio_v, cup, ahora_panama().date().isoformat(), precio)
            est['cupon'] = {'codigo': cup, 'ok': True, 'total': pagos.centavos_de_precio(con) + recargo}
        except crm.CuponInvalido as e:
            est['cupon'] = {'codigo': cup, 'ok': False, 'motivo': crm.MENSAJES_CUPON[e.codigo]}
    aplicado = est['cupon']['codigo'] if est['cupon'] and est['cupon']['ok'] else ''
    est['total_final'] = est['cupon']['total'] if aplicado else est['total']
    try:
        est['cobro'] = cobro.exigencia(est['total_final'])
    except (cobro.ConfiguracionInvalida, cobro.PrecioInvalido):
        est['cobro'] = None
    est['propuesta'] = _huella_reserva(servicio_v, sel['fecha'], sel['hora'], sel['zona_id'],
                                       str(perfil['profesional_id']) if perfil else '', aplicado, est['total_final'], recargo,
                                       est['cobro']['al_reservar'], sel['sector']) if est['cobro'] else ''
    est['cupon_aplicado'] = aplicado
    est['intento'] = secrets.token_urlsafe(12)
    return est, zona


@app.route('/reservar', methods=['GET', 'POST'])
def reservar_web():
    """W2 · reserva como invitado: zona, servicio y condiciones antes de la dirección; desglose antes de confirmar."""
    db = get_db()
    if not clientes.activo(db) or not web.activa(db):
        return redirect(url_for('agendar'))
    f = request.form if request.method == 'POST' else request.args
    servicio_v = f.get('servicio') if f.get('servicio') in {v for v, _, _ in crm.SERVICIOS} else None
    sel = dict(fecha=reservas.normalizar_fecha(f.get('fecha', '')), hora=reservas.normalizar_hora(f.get('hora', '')),
               servicio=servicio_v, zona_id=f.get('zona_id') if str(f.get('zona_id', '')).isdigit() else '',
               profesional=f.get('profesional', ''), sector='')
    if sugerencias.activo(db):                       # UX-03: el sector revisado fija la zona; el navegador no la decide
        sec = sugerencias.sector(db, f.get('sector'))
        if sec:
            sel.update(sector=str(sec['id']), zona_id=str(sec['zona_id']), sector_txt=sec['etiqueta'])
        else:                                        # UX-04.1: cerrado, desconocido o zona suelta → no hay reserva
            sel.update(sector='', zona_id='', pedir_sector=True)
            if request.method == 'GET':
                return redirect(url_for('disponibilidad_publica', fecha=sel['fecha'] or '', hora=sel['hora'] or '',
                                        servicio=servicio_v or '', sector=f.get('sector') or '', profesional=sel['profesional']))
    if not (sel['fecha'] and sel['hora'] and servicio_v):
        return redirect(url_for('inicio') + '#disponibilidad')
    perfil = next((p for p in web.publicos(db) if p['slug'] == sel['profesional']), None)
    errores, cambio = {}, None
    form = _datos_conocidos(db, sel)
    otro_sector = _direccion_de_otro_sector(db, form, sel) if request.method == 'POST' else False
    intento = (request.form.get('intento') or '')[:40] if request.method == 'POST' else ''
    hechas = session.get('reservas_hechas') or {}
    if request.method == 'POST' and intento and intento in hechas:     # UX-02: reintento del MISMO formulario
        previa = db.execute('SELECT id FROM citas WHERE id=?', (hechas[intento],)).fetchone()
        if previa:
            token = clientes.crear_acceso(db, previa['id'], ahora_panama())   # misma sesión que la creó
            db.commit()
            return redirect(url_for('mi_cita', token=token))
    if sel.get('pedir_sector'):
        errores['sector'] = reservas.MENSAJES['sector']
    elif request.method == 'POST' and not request.form.get('revisar') and not request.form.get('propuesta'):
        cambio = {}                     # UX-02: formulario sin referencia (anterior) → revisión de condiciones
    elif request.method == 'POST' and not request.form.get('revisar'):   # «Revisar precio» no reserva
        datos = dict(form)
        if not datos.get('condiciones'):
            errores['condiciones'] = 'Confirma que el domicilio cumple los requisitos.'
        if not (datos.get('nombre') or '').strip():
            errores['nombre'] = 'Escribe tu nombre.'
        if not crm.normalizar_tel(datos.get('telefono', '')):
            errores['telefono'] = 'Escribe un número de WhatsApp válido.'
        if not (datos.get('direccion') or '').strip():
            errores['direccion'] = 'Escribe la dirección donde te atenderemos.'
        if not errores:
            datos.update(servicio=servicio_v, fecha=sel['fecha'], hora=sel['hora'], zona_id=sel['zona_id'], sector=sel['sector'],
                         profesional=str(perfil['profesional_id']) if perfil else '')
            try:
                cita_id, token = _reservar_web(datos, acceso=True, gancho=_gancho_cuenta(db, datos, _vinculo(db, datos)))
            except estilo.EstiloInvalido as e:
                errores['estilo'] = estilo.MENSAJES[e.codigo]
            except reservas.FranjaNoDisponible as e:
                if e.motivo in ('condiciones_cambiaron', 'total_cambiado'):
                    cambio = {'total': _entero(datos.get('total_aceptado')),
                              'al_reservar': _entero(datos.get('anticipo_aceptado'))}
                elif e.motivo == 'sector':
                    errores['sector'] = reservas.MENSAJES['sector']
                else:
                    errores['franja'] = reservas.MENSAJES[e.motivo]
            else:
                session['acceso_nuevo'] = cita_id
                if intento:
                    hechas = dict(list(hechas.items())[-4:])
                    hechas[intento] = cita_id
                    session['reservas_hechas'] = hechas
                return redirect(url_for('mi_cita', token=token))
    est, zona = _propuesta_web(db, sel, perfil, request.form.get('cupon'), request.form.get('telefono', ''))
    if est['cobro'] is None:
        errores['franja'] = reservas.MENSAJES['configuracion_cobro']
    if errores.get('sector'):
        est['propuesta'] = ''
    if cambio is not None and est['cobro']:
        errores['cambio'] = cobro.texto_cambio(cambio, est['cobro'])
    return render_template('web/reservar.html', **_contexto_web(
        db, sel=sel, perfil=perfil, zona_sel=zona, errores=errores, form=form, est=est, otro_sector=otro_sector,
        dir_ref=_direccion_ref(sel['sector'], form.get('direccion')), rep=_vinculo(db, dict(f.items(), servicio=servicio_v)),
        cta=_extras_cuenta(db, sel, perfil, form))), (409 if {'cambio', 'sector', 'estilo'} & set(errores) else 400 if errores else 200)


def _entero(valor):
    v = str(valor or '').strip()
    return int(v) if v.isascii() and v.isdecimal() and len(v) <= 20 else None


def _accion_cita_cliente(db, cita, origen):
    """Acciones del cliente sobre SU cita (desde su enlace o su cuenta). Devuelve (ok, aviso)."""
    f, ahora = request.form, ahora_panama()
    accion = f.get('accion')
    try:
        if accion in ('acepta', 'rechaza'):
            clientes.responder_propuesta(db, cita['id'], accion, f.get('nota'), origen, ahora,
                                         propuesta_id=f.get('propuesta_id'), vista=f.get('vista'),
                                         condiciones_vistas=f.get('condiciones', ''), revision_vista=f.get('revision'))
        elif accion == 'elegir_profesional':                    # UX-03: otra persona, misma fecha, hora y precio
            sugerencias.elegir(db, cita['id'], f.get('profesional'), origen, ahora, f.get('vista'))
        elif accion == 'cambio':
            reprogramacion.solicitar(db, cita['id'], f.get('fecha'), f.get('hora'), f.get('motivo'), 'cliente', origen, ahora)
        elif accion == 'resena':
            servicio.crear_resena(db, cita['id'], int(f.get('estrellas') or 0), f.get('comentario', ''),
                                  f.get('nombre_publico', ''), 'enlace', ahora)
        elif accion == 'soporte':                               # P2: soporte desde la cita (enlace o cuenta)
            servicio.abrir_caso(db, cita['id'], f.get('tipo'), f.get('descripcion', ''), origen, ahora)
        elif accion == 'favorito':                              # P2: solo quien le atendió en ESTA cita
            fav = clientes.vista_cita(db, cita, ahora).get('favorito')
            if not fav or str(fav['profesional_id']) != f.get('profesional_id'):
                return False, 'accion'
            pref = fidelizacion.preferencias(db, cita['tel']) or {}
            fidelizacion.guardar_preferencias(db, cita['tel'], origen, ahora, profesional_id=fav['profesional_id'],
                                              servicio=pref.get('servicio_favorito'), zona_id=pref.get('zona_id'))
        else:
            return False, 'accion'
    except clientes.CondicionesCambiaron as e:
        return False, 'condiciones_cambiaron:' + ','.join(e.cambios)
    except clientes.ClienteInvalido as e:
        return False, e.codigo
    except sugerencias.SugerenciaInvalida as e:
        return False, 'ux03_' + e.codigo
    except (portal.PortalInvalido, profesionales.AsignacionInvalida):
        return False, 'condiciones_cambiaron:condiciones'
    except reprogramacion.ReprogramacionInvalida as e:
        return False, e.codigo
    except servicio.ServicioInvalido as e:
        return False, e.codigo
    except ValueError:
        return False, 'accion'
    avisos_cola.entregar_simulados(db, ahora)
    return True, accion


@app.route('/mi-cita/<token>', methods=['GET', 'POST'])
def mi_cita(token):
    """W2 · acceso limitado a UNA cita. Token inválido, vencido o revocado → 404 (no revela si existe)."""
    db = get_db()
    if not clientes.activo(db):
        abort(404)
    cita = clientes.cita_por_token(db, token, ahora_panama())
    if not cita:
        abort(404)
    if request.method == 'POST':
        ok, codigo = _accion_cita_cliente(db, cita, f"cliente:enlace#{cita['id']}")
        return redirect(url_for('mi_cita', token=token, **({'ok': codigo} if ok else {'aviso': codigo})))
    nuevo = session.pop('acceso_nuevo', None) == cita['id']
    return render_template('web/mi_cita.html', **_contexto_web(
        db, c=clientes.vista_cita(db, cita, ahora_panama()), nuevo=nuevo, accion_url=url_for('mi_cita', token=token),
        ok=request.args.get('ok'), aviso=_mensaje_cliente(request.args.get('aviso')),
        cambios=_cambios_cliente(request.args.get('aviso'))))


def _cambios_cliente(codigo):
    """«condiciones_cambiaron:precio,hora» → textos de lo que cambió (para explicarlo antes de pedir otra respuesta)."""
    if not codigo or not codigo.startswith('condiciones_cambiaron:'):
        return []
    return [clientes.CAMPO_CLIENTE.get(x, x) for x in codigo.split(':', 1)[1].split(',') if x in clientes.CAMPO_CLIENTE]


def _mensaje_cliente(codigo):
    if not codigo:
        return None
    codigo = codigo.split(':', 1)[0]
    if codigo.startswith('ux03_') and codigo[5:] in sugerencias.MENSAJES:
        return sugerencias.MENSAJES[codigo[5:]]
    for fuente in (clientes.MENSAJES, recurrencia.MENSAJES, estilo.MENSAJES, getattr(reprogramacion, 'MENSAJES', {}), getattr(servicio, 'MENSAJES', {})):
        if codigo in fuente:
            return fuente[codigo]
    return 'No se pudo completar la acción.'


def _cliente_actual(db):
    c = clientes.sesion_valida(db, session.get('cliente'))
    if session.get('cliente') and not c:
        session.pop('cliente', None)
    return c


@app.route('/cuenta')
def cuenta_cliente():
    db = get_db()
    if not clientes.activo(db):
        abort(404)
    c = _cliente_actual(db)
    if not c:
        return render_template('web/cuenta_entrar.html', **_contexto_web(
            db, paso='verificar' if session.get('cliente_tel') else 'inicio', aviso=_mensaje_cliente(request.args.get('aviso'))))
    prox, hist = clientes.citas_de(db, c['tel'], ahora_panama())
    hoy = hoy_panama()
    r5 = _contexto_retorno(db, c, prox, hist)
    return render_template('web/cuenta.html', **_contexto_web(
        db, cuenta=c, proximas=prox, historial=hist, tarjeta=fidelizacion.tarjeta(db, c['tel'], hoy),
        repetir=None if r5['activo'] else fidelizacion.repetir(db, c['tel'], hoy), r5=r5, pref=fidelizacion.preferencias(db, c['tel']),
        catalogo=profesionales.CATALOGO, zonas_pref=agenda.zonas(db) if agenda.logistica(db) else [],
        fav_nombre=_nombre_favorito(db, fidelizacion.preferencias(db, c['tel'])),
        ok=request.args.get('ok'), aviso=_mensaje_cliente(request.args.get('aviso')),
        cambios=_cambios_cliente(request.args.get('aviso'))))


def _nombre_favorito(db, pref):
    if not pref or not pref.get('profesional_favorito_id'):
        return None
    return clientes._nombre_publico(db, profesionales.obtener(db, pref['profesional_favorito_id']))


@app.route('/cuenta/codigo', methods=['POST'])
def cuenta_codigo():
    db = get_db()
    if not clientes.activo(db):
        abort(404)
    try:
        session['cliente_tel'] = clientes.pedir_codigo(db, request.form.get('telefono', ''), ahora_panama())
    except clientes.ClienteInvalido as e:
        return redirect(url_for('cuenta_cliente', aviso=e.codigo))
    return redirect(url_for('cuenta_cliente'))


@app.route('/cuenta/crear', methods=['POST'])
def cuenta_crear():
    db = get_db()
    if not clientes.activo(db) or not session.get('cliente_tel'):
        abort(404)
    f = request.form
    try:
        c = clientes.crear_cuenta(db, session['cliente_tel'], f.get('codigo'), f.get('clave'), f.get('nombre'), ahora_panama())
    except clientes.ClienteInvalido as e:
        return redirect(url_for('cuenta_cliente', aviso=e.codigo))
    session.pop('cliente_tel', None)
    session['cliente'] = {'id': c['id'], 'version': c['version']}
    return redirect(url_for('cuenta_cliente', ok='creada'))


@app.route('/cuenta/entrar', methods=['POST'])
def cuenta_entrar():
    db = get_db()
    if not clientes.activo(db):
        abort(404)
    ip = request.remote_addr or 'desconocida'
    if LIMITADOR_CLIENTE.segundos_restantes(ip):
        return redirect(url_for('cuenta_cliente', aviso='credenciales'))
    try:
        c = clientes.entrar(db, request.form.get('telefono'), request.form.get('clave'))
    except clientes.ClienteInvalido as e:
        LIMITADOR_CLIENTE.fallo(ip)
        return redirect(url_for('cuenta_cliente', aviso=e.codigo))
    LIMITADOR_CLIENTE.exito(ip)
    session.pop('cliente_tel', None)
    session['cliente'] = {'id': c['id'], 'version': c['version']}
    return redirect(url_for('cuenta_cliente'))


@app.route('/cuenta/salir', methods=['POST'])
def cuenta_salir():
    session.pop('cliente', None)
    session.pop('cliente_tel', None)
    return redirect(url_for('inicio'))


@app.route('/cuenta/cita/<int:cita_id>', methods=['POST'])
def cuenta_cita_accion(cita_id):
    db = get_db()
    if not clientes.activo(db):
        abort(404)
    c = _cliente_actual(db)
    cita = db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone() if c else None
    if not cita or cita['tel'] != c['tel']:                # cliente A nunca actúa sobre la cita de B
        abort(404)
    ok, codigo = _accion_cita_cliente(db, dict(cita), f"cliente:cuenta#{c['id']}")
    return redirect(url_for('cuenta_cliente', **({'ok': codigo} if ok else {'aviso': codigo})))


@app.route('/cuenta/preferencias', methods=['POST'])
def cuenta_preferencias():
    """Auditoría · P2: el cliente edita SUS preferencias (servicio y zona; el favorito se elige desde una cita que
    le atendieron o se quita aquí). Nunca puede fijar como favorito a alguien que no le atendió."""
    db = get_db()
    if not clientes.activo(db):
        abort(404)
    c = _cliente_actual(db)
    if not c:
        abort(404)
    f, ahora = request.form, ahora_panama()
    pref = fidelizacion.preferencias(db, c['tel']) or {}
    fav = None if f.get('quitar_favorito') else pref.get('profesional_favorito_id')
    servicio_v = f.get('servicio') if f.get('servicio') in profesionales.CATALOGO else None
    zonas_ok = {str(z['id']) for z in agenda.zonas(db)} if agenda.logistica(db) else set()
    zona_v = f.get('zona_id') if f.get('zona_id') in zonas_ok else None
    try:
        fidelizacion.guardar_preferencias(db, c['tel'], f"cliente:cuenta#{c['id']}", ahora, profesional_id=fav,
                                          servicio=servicio_v, zona_id=zona_v)
    except fidelizacion.FidelizacionInvalida:
        return redirect(url_for('cuenta_cliente', aviso='accion'))
    return redirect(url_for('cuenta_cliente', ok='preferencias'))


# ── UX-05 · repetir, frecuencia, recordatorio y «Mi estilo» ──

def _datos_conocidos(db, sel):
    """Primera carga de /reservar con la cuenta abierta: su nombre, su número y la dirección que autorizó para ESE sector."""
    c = _cliente_actual(db) if request.method == 'GET' and recurrencia.activo(db) else None
    if not c:
        return request.form.to_dict()
    d = recurrencia.direccion(db, c['id'])
    return {'nombre': c['nombre'] or '', 'telefono': c['tel'],
            'direccion': d['direccion'] if d and str(d['sector_id']) == sel['sector'] else ''}


def _vinculo(db, datos):
    """El intento de repetición que viaja en ESTA ruta (`rep`), si de verdad es de la cuenta abierta y sigue vigente."""
    c = _cliente_actual(db) if datos.get('rep') and recurrencia.activo(db) else None
    return recurrencia.vinculo(db, c, datos['rep'], datos.get('servicio'), ahora_panama()) if c else None


def _direccion_ref(sector, texto):
    """Con qué sector se mostró esta dirección. Permite notar que el sector cambió y la dirección no, sin repetirla."""
    t = ' '.join(str(texto or '').split())
    return f"{sector or ''}:" + hmac.new(str(app.secret_key).encode(), f'direccion\x1f{t}'.encode(), hashlib.sha256).hexdigest()[:20]


def _direccion_de_otro_sector(db, form, sel):
    """UX-05.1: al cambiar de sector no sobrevive la dirección del anterior. Si la persona la volvió a escribir, se respeta;
    si quedó tal cual, se vacía (o se pone la guardada para el sector nuevo) y se pide confirmar."""
    antes, _, _ = str(form.get('direccion_ref') or '').partition(':')
    if not form.get('direccion_ref') or not (form.get('direccion') or '').strip() or antes == sel['sector'] or \
            form['direccion_ref'] != _direccion_ref(antes, form['direccion']):
        return False
    c = _cliente_actual(db) if recurrencia.activo(db) else None
    d = recurrencia.direccion(db, c['id']) if c else None
    form['direccion'] = d['direccion'] if d and str(d['sector_id']) == sel['sector'] else ''
    form.pop('guardar_direccion', None)
    return True


def _extras_cuenta(db, sel, perfil, form, recorrido=''):
    """Controles opcionales del resumen con la cuenta abierta: guardar la dirección y compartir la ficha con esa persona.
    La casilla de estilo solo sigue marcada si se marcó viendo a ESTA persona y ESTA versión (`estilo_para`), venga de donde
    venga el nombre del selector."""
    c = _cliente_actual(db) if recurrencia.activo(db) else None
    if not c:
        return None
    f = estilo.ficha(db, c['id'], sel['servicio'])
    if not f or recurrencia.identidad_ambigua(db, c):
        f = None
    para = estilo.intencion_reserva(c['id'], f, perfil['profesional_id'], recorrido) if f and perfil else ''
    pidio = bool(form.get('compartir_estilo'))
    d = recurrencia.direccion(db, c['id'])
    guardada = sugerencias.etiqueta_de(db, d['sector_id']) if d else None
    return {'cuenta': c['id'], 'nombre': perfil['nombre'] if perfil else None, 'ficha': f if perfil else None,
            'lineas': estilo.lineas(f) if f else [], 'para': para, 'marcada': pidio and bool(para) and form.get('estilo_para') == para,
            'decidir_de_nuevo': pidio and bool(f) and form.get('estilo_para') != para, 'guardada': guardada}


def _gancho_cuenta(db, datos, clave=None, exigir=False, pasos=()):
    """Lo que la cuenta añade a la reserva, en su misma transacción: el intento de repetición, la dirección y el permiso.
    Solo actúa si quien reserva es la cuenta abierta (mismo número); un número escrito nunca autoriza nada."""
    c = _cliente_actual(db) if recurrencia.activo(db) else None
    if not c or crm.normalizar_tel(datos.get('telefono', '')) != c['tel']:
        return None
    ahora = ahora_panama()

    def gancho(db, cita_id):
        pid = _preferido(datos.get('profesional'))
        if clave and not recurrencia.completar(db, clave, c['id'], cita_id, ahora, pid, pasos) and exigir:
            raise reservas.FranjaNoDisponible('duplicada')
        if str(datos.get('cuenta') or '') != str(c['id']):                  # formulario de otra cuenta: no guarda ni comparte
            return
        if datos.get('guardar_direccion') and datos.get('sector'):
            recurrencia.guardar_direccion(db, c['id'], datos['direccion'].strip(), int(datos['sector']), ahora)
        if datos.get('compartir_estilo') and pid:                           # «Primera opción»: aún no hay a quién autorizar
            estilo.permitir_al_reservar(db, c, cita_id, pid, datos.get('estilo_para'), ahora, clave if exigir else '')
    return gancho


def _contexto_retorno(db, c, prox, hist):
    """Bloques nuevos de la cuenta. Lectura pura: mirar no reserva, no concede permisos y no crea intentos."""
    ahora, a = ahora_panama(), request.args
    hay = recurrencia.disponible(db)
    r = {'activo': recurrencia.activo(db), 'retorno': recurrencia.retorno(db, c['id']) if hay else None,
         'direccion': recurrencia.direccion(db, c['id']) if hay else None, 'fichas': estilo.fichas(db, c['id']), 'tarjeta': None,
         'lineas': estilo.lineas, 'enviada': None, 'estilos': {}, 'frecuencias': recurrencia.FRECUENCIAS, 'invitar': False,
         'sugerida': None, 'F': pagos.formatear}
    if not hay:
        return r
    r['estilos'] = {x['id']: estilo.para_cliente(db, c, x['id']) for x in prox}
    if not r['activo']:
        return r
    r['sectores'] = sugerencias.sectores(db)
    origen = int(a['repetir']) if str(a.get('repetir', '')).isdigit() and len(a['repetir']) < 10 else None
    r['origen'] = origen
    if origen or not prox:                               # con una solicitud o cita en marcha, eso va primero
        t = r['tarjeta'] = recurrencia.tarjeta(db, c, ahora, origen, a.get('sector'))
        if t and t['sector']:
            t['total'] = int(round(t['precio'] * 100)) + (t['sector']['recargo_centavos'] or 0)
    ultima = recurrencia.fuente(db, c, ahora)
    r['ultima'] = ultima
    r['invitar'] = bool(ultima) and r['retorno'] is None
    if ultima and r['retorno'] and r['retorno']['dias']:
        r['sugerida'] = recurrencia.sugerida(r['retorno'], ultima).isoformat()
    r['enviada'] = next((x for x in prox if str(x['id']) == a.get('enviada')), None)
    r['repetibles'] = {x['id'] for x in hist if x['estado'] == 'completada' and recurrencia.cierre_valido(db, x)}
    return r


def _cuenta_propia(db):
    """Cuenta abierta para una acción. El formulario dice de qué cuenta salió: si en este equipo entró otra persona, no vale."""
    c = _cliente_actual(db) if clientes.activo(db) and recurrencia.disponible(db) else None
    if not c:
        abort(404)
    if request.form.get('cuenta') != str(c['id']):
        raise recurrencia.RecurrenciaInvalida('version')
    return c


@app.route('/cuenta/repetir', methods=['POST'])
def cuenta_repetir():
    """Primera acción: elegir una hora (o pedir otras). Aún no reserva ni bloquea nada; el sector y la dirección no van en
    una URL junto a datos personales."""
    db, f, ahora = get_db(), request.form, ahora_panama()
    c = _cliente_actual(db) if clientes.activo(db) and recurrencia.activo(db) else None
    if not c:
        abort(404)
    origen = int(f['origen']) if f.get('origen', '').isdigit() and len(f['origen']) < 10 else 0
    t = recurrencia.tarjeta(db, c, ahora, origen, f.get('sector'))
    if t is None:
        return redirect(url_for('cuenta_cliente', aviso='visita'))
    fecha, hora = reservas.normalizar_fecha(f.get('fecha', '')) or '', reservas.normalizar_hora(f.get('hora', '')) or ''
    perfil = next((p for p in web.publicos(db) if p['slug'] == f.get('profesional')), None)
    if f.get('accion') in ('horarios', 'profesional') or not (fecha and hora and t['sector']):
        otro = f.get('accion') == 'profesional'
        if otro and not hora and t['horas']:                                # otras personas para la primera hora que se vio
            fecha, hora = t['horas']['fecha'], t['horas']['horas'][0]
        clave = recurrencia.iniciar(db, c, t, ahora, fecha=fecha, hora=hora,
                                    causas=['otro_profesional' if otro else 'otros_horarios'])
        return redirect(url_for('disponibilidad_publica', servicio=t['servicio'], sector=t['sector']['id'] if t['sector'] else '',
                                fecha=fecha or t['desde'], hora=hora if otro else '',
                                profesional='' if otro or not perfil else perfil['slug'], rep=clave))
    clave = recurrencia.iniciar(db, c, t, ahora, fecha=fecha, hora=hora, profesional_id=perfil['profesional_id'] if perfil else None)
    return redirect(url_for('cuenta_repetir_resumen', clave=clave))


@app.route('/cuenta/repetir/<clave>', methods=['GET', 'POST'])
def cuenta_repetir_resumen(clave):
    """Segunda acción: revisar y solicitar. Usa la MISMA reserva que /reservar (precio, sector, persona y huella)."""
    db, f, ahora = get_db(), request.form, ahora_panama()
    c = _cliente_actual(db) if clientes.activo(db) and recurrencia.activo(db) else None
    it = recurrencia.intento(db, c['id'], clave) if c else None
    if not it:
        abort(404)
    if it['cita_id']:                                                       # recarga o doble envío: la misma solicitud
        return redirect(url_for('cuenta_cliente', enviada=it['cita_id']))
    post = request.method == 'POST'
    publicos = web.publicos(db)
    perfil = next((p for p in publicos if (p['slug'] == f.get('profesional') if post else
                                           p['profesional_id'] == it['profesional_id'])), None)
    sec = sugerencias.sector(db, f.get('sector') if post else it['sector_id'])
    fecha = reservas.normalizar_fecha(f.get('fecha', '') if post else it['fecha']) or it['fecha']
    hora = reservas.normalizar_hora(f.get('hora', '') if post else it['hora']) or it['hora']
    sel = {'fecha': fecha, 'hora': hora, 'servicio': it['servicio'], 'sector': str(sec['id']) if sec else '',
           'zona_id': str(sec['zona_id']) if sec else '', 'profesional': perfil['slug'] if perfil else '',
           'sector_txt': sec['etiqueta'] if sec else None}
    d = recurrencia.direccion(db, c['id'])
    conocida = d['direccion'] if d and sec and d['sector_id'] == sec['id'] else ''
    form = f.to_dict() if post else {'direccion': conocida, 'nombre': c['nombre'] or ''}
    otro_sector = _direccion_de_otro_sector(db, form, sel) if post else False
    pasos = _cambios_del_recorrido(db, it, sel, perfil, form, conocida) if post else []
    errores, cambio, horas = {}, None, None
    if sec is None:
        errores['sector'] = reservas.MENSAJES['sector']
    elif post and f.get('revisar'):
        recurrencia.transaccion(db, lambda: recurrencia.anotar(db, clave, *pasos))      # sin cambio efectivo no anota nada
    elif post:
        for k, m in (('nombre', 'Escribe tu nombre.'), ('direccion', 'Escribe la dirección donde te atenderemos.')):
            if not (form.get(k) or '').strip():
                errores[k] = m
        if not errores:
            datos = dict(form, servicio=it['servicio'], fecha=fecha, hora=hora, zona_id=sel['zona_id'], sector=sel['sector'],
                         telefono=c['tel'], profesional=str(perfil['profesional_id']) if perfil else '')
            try:
                cita_id, _ = _reservar_web(datos, gancho=_gancho_cuenta(db, datos, clave, True, pasos))
                return redirect(url_for('cuenta_cliente', enviada=cita_id))
            except estilo.EstiloInvalido as e:
                errores['estilo'] = estilo.MENSAJES[e.codigo]
            except reservas.FranjaNoDisponible as e:
                ya = recurrencia.intento(db, c['id'], clave)
                if ya['cita_id']:                                           # otra pestaña llegó antes con este mismo intento
                    return redirect(url_for('cuenta_cliente', enviada=ya['cita_id']))
                if e.motivo in ('condiciones_cambiaron', 'total_cambiado'):
                    cambio = {'total': _entero(datos.get('total_aceptado')), 'al_reservar': _entero(datos.get('anticipo_aceptado'))}
                else:
                    errores['sector' if e.motivo == 'sector' else 'franja'] = reservas.MENSAJES[e.motivo]
        causa = 'condiciones' if cambio is not None else 'disponibilidad' if errores.get('franja') else ','.join(sorted(errores))
        recurrencia.transaccion(db, lambda: recurrencia.anotar(db, clave, *causa.split(','), *pasos))
    est, zona = _propuesta_web(db, sel, perfil, form.get('cupon'), c['tel'])
    if cambio is not None and est['cobro']:
        errores['cambio'] = cobro.texto_cambio(cambio, est['cobro'])
    libre = bool(sec) and hora in web.horas_libres(db, fecha, it['servicio'], sel['zona_id'], ahora,
                                                   perfil['profesional_id'] if perfil else None)
    if sec and not libre:
        horas = recurrencia.horas_cercanas(db, it['servicio'], sec, perfil['profesional_id'] if perfil else None, ahora,
                                           max(ahora.date(), reservas.leer_fecha(fecha)), hora)
    ido = it['profesional_id'] and not perfil and not post                   # dejó de estar disponible: sin explicar por qué
    ops = sugerencias.para_cliente(db, sugerencias.hipotetica(fecha, hora, it['servicio'], sel['zona_id']), ahora) if sec else []
    return render_template('web/repetir.html', **_contexto_web(
        db, it=it, sel=sel, perfil=perfil, zona_sel=zona, est=est, errores=errores, form=form, libre=libre, horas=horas, ido=ido,
        opciones=ops, sectores_abiertos=sugerencias.sectores(db), conocida=conocida,
        otro_sector=otro_sector, dir_ref=_direccion_ref(sel['sector'], form.get('direccion')), cta=_extras_cuenta(db, sel, perfil, form, clave),
        origen=dict(db.execute('SELECT fecha FROM citas WHERE id=?', (it['origen_cita_id'],)).fetchone()))), \
        409 if post and (not libre or {'cambio', 'sector', 'franja', 'estilo'} & set(errores)) else 400 if errores and post else 200


def _cambios_del_recorrido(db, it, sel, perfil, form, conocida):
    """Códigos de lo que ya no es la primera selección, aunque no se pulse «Actualizar resumen». Nunca el contenido."""
    m = recurrencia.medida(db, it['clave'])
    igual = m and (sel['fecha'], sel['hora'], _entero(sel['sector']), perfil['profesional_id'] if perfil else None) == (
        m['fecha_ini'], m['hora_ini'], m['sector_ini'], m['profesional_ini'])
    norm = lambda t: ' '.join(str(t or '').split())                                          # noqa: E731
    return [k for k, si in (('cambio_del_cliente', not igual), ('cupon', bool(norm(form.get('cupon')))),
                            ('direccion_editada', bool(conocida) and norm(form.get('direccion')) != norm(conocida))) if si]


@app.route('/cuenta/retorno', methods=['POST'])
def cuenta_retorno():
    """Frecuencia y permiso de recordatorio. Retirar el permiso funciona siempre, también con la función apagada."""
    db, f, ahora = get_db(), request.form, ahora_panama()
    try:
        c = _cuenta_propia(db)
        if f.get('accion') == 'retirar':
            recurrencia.retirar_aviso(db, c, ahora)
        elif f.get('accion') == 'ahora_no':
            recurrencia.guardar_retorno(db, c, None, False, f.get('version', ''), ahora)
        else:
            recurrencia.guardar_retorno(db, c, f.get('dias'), f.get('aviso') == '1', f.get('version', ''), ahora, f.get('pospuesto'))
    except recurrencia.RecurrenciaInvalida as e:
        return redirect(url_for('cuenta_cliente', aviso=e.codigo) + '#regreso')
    return redirect(url_for('cuenta_cliente', ok='retorno') + '#regreso')


@app.route('/cuenta/direccion', methods=['POST'])
def cuenta_direccion():
    db = get_db()
    try:
        recurrencia.borrar_direccion(db, _cuenta_propia(db)['id'], ahora_panama())
    except recurrencia.RecurrenciaInvalida as e:
        return redirect(url_for('cuenta_cliente', aviso=e.codigo))
    return redirect(url_for('cuenta_cliente', ok='direccion'))


@app.route('/cuenta/estilo', methods=['GET', 'POST'])
def cuenta_estilo():
    """«Mi estilo»: ver, editar y borrar la ficha propia. Borrar funciona también con la función apagada."""
    db, f, ahora = get_db(), request.form, ahora_panama()
    c = _cliente_actual(db) if clientes.activo(db) and estilo.disponible(db) else None
    if not c:
        return redirect(url_for('cuenta_cliente'))
    error = None
    catalogo = [n for _, n, _ in crm.SERVICIOS]
    if request.method == 'POST':
        try:
            _cuenta_propia(db)
            if f.get('accion') == 'borrar':
                estilo.borrar(db, c, f.get('servicio'), ahora)
            else:
                estilo.guardar(db, c, f.get('servicio'), f, f.get('version', ''), ahora)
            return redirect(url_for('cuenta_cliente', ok='estilo') + '#estilo')
        except (estilo.EstiloInvalido, recurrencia.RecurrenciaInvalida) as e:
            error = e.codigo
    if not recurrencia.activo(db):
        return redirect(url_for('cuenta_cliente'))
    ultima = recurrencia.fuente(db, c, ahora)
    pedido = f.get('servicio') or request.args.get('servicio')
    servicio_v = pedido if pedido in catalogo else ultima['servicio_txt'] if ultima and ultima['servicio_txt'] in catalogo else catalogo[0]
    ficha = estilo.ficha(db, c['id'], servicio_v)
    valores = f if error and error != 'version' else ficha or {}            # en un conflicto se muestra lo ACTUAL
    return render_template('web/estilo.html', **_contexto_web(
        db, cuenta=c, servicio_v=servicio_v, ficha=ficha, valores=valores, version_ficha=estilo.version(db, c['id']),
        campos=[x for x in estilo.CAMPOS if x[0] != 'barba' or estilo.con_barba(servicio_v)], catalogo=catalogo,
        aviso=_mensaje_cliente(error))), (409 if error == 'version' else 400 if error else 200)


@app.route('/cuenta/cita/<int:cita_id>/estilo', methods=['POST'])
def cuenta_cita_estilo(cita_id):
    """Permiso de UNA cita para UNA persona. Retirarlo funciona siempre."""
    db, f, ahora = get_db(), request.form, ahora_panama()
    try:
        c = _cuenta_propia(db)
        cita = db.execute('SELECT tel FROM citas WHERE id=?', (cita_id,)).fetchone()
        if not cita or cita['tel'] != c['tel']:
            abort(404)
        if f.get('accion') == 'retirar':
            estilo.retirar(db, c, cita_id, ahora)
        else:
            estilo.compartir(db, c, cita_id, f.get('intencion'), ahora)
    except (estilo.EstiloInvalido, recurrencia.RecurrenciaInvalida) as e:
        return redirect(url_for('cuenta_cliente', aviso=e.codigo))
    return redirect(url_for('cuenta_cliente', ok='permiso'))


# ── PWA · W3 ──

@app.route('/manifest.webmanifest')
def pwa_manifest():
    _web_o_404()
    datos = {'name': 'NomadCuts — Barbería a domicilio', 'short_name': 'NomadCuts', 'lang': 'es-PA',
             'start_url': '/?origen=pwa', 'scope': '/', 'display': 'standalone', 'background_color': '#0b0b0c',
             'theme_color': '#0b0b0c', 'description': 'Barbería profesional a domicilio en Panamá.',
             'icons': [{'src': '/static/img/icon-192.png', 'sizes': '192x192', 'type': 'image/png'},
                       {'src': '/static/img/icon-512.png', 'sizes': '512x512', 'type': 'image/png'},
                       {'src': '/static/img/icon-maskable-512.png', 'sizes': '512x512', 'type': 'image/png',
                        'purpose': 'maskable'}]}
    import json
    return Response(json.dumps(datos, ensure_ascii=False), mimetype='application/manifest+json')


@app.route('/sw.js')
def pwa_service_worker():
    _web_o_404()
    resp = Response(render_template('web/sw.js', version=PWA_VERSION, precache=PWA_PRECACHE),
                    mimetype='application/javascript')
    resp.headers['Cache-Control'] = 'no-cache'
    resp.headers['Service-Worker-Allowed'] = '/'
    return resp


@app.route('/offline')
def pwa_offline():
    _web_o_404()
    return render_template('web/offline.html', **_contexto_web(get_db()))


# ── Agendamiento ──────────────────────────────────────────────

@app.route('/agendar/horas-tomadas')
def horas_tomadas():
    fecha = request.args.get('fecha', '')
    if not fecha:
        return jsonify({'error': True, 'horas': [], 'disponibles': []})
    # O4: con agenda múltiple, una hora solo está tomada si no queda nadie viable para ese servicio y zona
    return jsonify(agenda.horas_formulario(get_db(), fecha, ahora_panama(), request.args.get('servicio'),
                                           request.args.get('zona_id')))

def _precio_beneficio(db, telefono, servicio, cupon, ahora, lista=None):
    """Revisión 0018 · A: precio con el beneficio validado (TARJETA: elegibilidad y un solo uso), dentro de la
    transacción de escritura. Beneficio no válido → FranjaNoDisponible(<código>) y nada se escribe."""
    if not cupon:
        return crm.precio_con_cupon(servicio, '', lista)
    try:
        return crm.validar_cupon(db, telefono, servicio, cupon, ahora.date().isoformat(), lista)
    except crm.CuponInvalido as e:
        raise reservas.FranjaNoDisponible(e.codigo)


def _huella_reserva(servicio, fecha, hora, zona_id, profesional_id, cupon, total, recargo, anticipo, sector=''):
    """UX-02 · 3.2: referencia de la propuesta que VIO el cliente (servicio, fecha, hora, zona, profesional, beneficio,
    total, recargo y anticipo). La genera el servidor; al enviar se recalcula dentro de la transacción de escritura.
    Ningún importe del navegador fija la obligación: solo se comprueba que coincide."""
    datos = '\x1f'.join(str(x) for x in ('ux02-reserva', servicio or '', fecha or '', hora or '', zona_id or '',
                                          profesional_id or '', (cupon or '').strip().upper()[:30], total, recargo,
                                          anticipo, *([f'sector:{sector}'] if sector else [])))
    return hmac.new(str(app.secret_key).encode(), datos.encode(), hashlib.sha256).hexdigest()[:40]


def _reservar_web(f, acceso=False, gancho=None):
    """Una sola lógica de reserva pública para /agendar (web actual) y /reservar (web nueva · W2).
    `gancho(db, cita_id)` (UX-05) escribe lo de la cuenta DENTRO de la misma transacción.
    Devuelve (cita_id, token | None). Lanza reservas.FranjaNoDisponible (rollback hecho, sin CRM a medias)."""
    nombre, email, telefono = f['nombre'], f.get('email', ''), f['telefono']
    servicio, fecha, hora = f['servicio'], f['fecha'], f['hora']
    notas = f.get('notas', '')
    cupon = f.get('cupon', '').strip().upper()[:30]
    direccion = f.get('direccion', '').strip()
    canal = crm.normalizar_canal(f.get('canal_adquisicion'))   # opcional
    db = get_db()
    ahora = ahora_panama()
    extra = {}

    # Validación única de la FRANJA (fecha/hora futuras en hora de Panamá, dentro del horario, sin solaparse)
    # DENTRO de la transacción y después del bloqueo del día: ver reservas.reservar(). En agenda múltiple,
    # agenda.reservar_cita la sustituye por la validación por persona; por eso el beneficio NO se valida aquí.
    def validar(db):
        return reservas.validar_franja(db, fecha, hora, ahora)

    def escribir(db):
        # Revisión 0018 · A: el derecho al beneficio se valida en la transacción de escritura de AMBOS modos de
        # agenda, antes de crear cliente, cita, retención o aviso; si no procede, rollback completo.
        sec = sugerencias.sector(db, f.get('sector')) if sugerencias.activo(db) else None
        if sugerencias.activo(db) and (sec is None or str(sec['zona_id']) != str(f.get('zona_id') or '')):
            raise reservas.FranjaNoDisponible('sector')                     # cerrado entre pantallas o zona sin sector
        elegido = _preferido(f.get('profesional'))                            # niveles: el precio es el de quien se eligió
        precio = _precio_beneficio(db, telefono, servicio, cupon, ahora, niveles.precio(db, servicio, elegido))
        fecha_c, hora_c = reservas.normalizar_fecha(fecha), reservas.normalizar_hora(hora)
        tel = crm.guardar_cliente(db, telefono, nombre, email, canal=canal)   # UX-05.1: el domicilio queda solo en la cita
        nuevo = db.execute('''
            INSERT INTO citas (nombre,email,telefono,servicio,fecha,hora,notas,direccion,precio,estado,
                               origen,cupon,tel)
            VALUES (?,?,?,?,?,?,?,?,?,'pendiente_pago','web',?,?)
        ''', (nombre, email, telefono, servicio, fecha_c, hora_c, notas, direccion,
              precio, cupon, tel)).lastrowid
        niveles.registrar(db, nuevo, servicio, elegido)                      # (con 0027)
        logistica.copiar_en_cita(db, nuevo, servicio, f.get('zona_id'))      # O3 (con 0011)
        if sec:
            sugerencias.registrar_sector(db, nuevo, sec, ahora)              # UX-04.1 (con 0023)
        # UX-02 · 3.2: una reserva repetida (reintento, doble clic) no crea otra cita para el mismo número y franja.
        if db.execute("SELECT 1 FROM citas WHERE tel=? AND fecha=? AND hora=? AND id<>? AND estado<>'rechazada'",
                      (tel, fecha_c, hora_c, nuevo)).fetchone():
            raise reservas.FranjaNoDisponible('duplicada')
        # UX-01/02: UNA evaluación del cobro sobre el total FINAL validado en servidor; se guarda el acuerdo (0021).
        try:
            extra['exigencia'] = ex = cobro.fijar_acuerdo(db, nuevo, 'web' if acceso or gancho else 'clasico')
        except cobro.ConfiguracionInvalida:
            raise reservas.FranjaNoDisponible('configuracion_cobro')
        except cobro.PrecioInvalido:
            raise reservas.FranjaNoDisponible('precio_invalido')
        aceptado = str(f.get('total_aceptado') or '').strip()
        if aceptado and (not aceptado.isascii() or not aceptado.isdecimal() or len(aceptado) > 20 or
                         ex['total'] != int(aceptado)):   # A: el total escrito es el que el cliente vio
            raise reservas.FranjaNoDisponible('condiciones_cambiaron')
        fila = db.execute('SELECT * FROM citas WHERE id=?', (nuevo,)).fetchone()
        recargo = int(dict(fila).get('recargo_centavos') or 0)
        esperada = _huella_reserva(servicio, fecha_c, hora_c, f.get('zona_id'), f.get('profesional'), cupon,
                                   ex['total'], recargo, ex['al_reservar'], str(sec['id']) if sec else '')
        propuesta = str(f.get('propuesta') or '')
        if not propuesta.isascii() or not hmac.compare_digest(esperada, propuesta):
            raise reservas.FranjaNoDisponible('condiciones_cambiaron')
        if gancho:
            gancho(db, nuevo)
        if acceso:                                                          # W2: enlace limitado a esta cita
            extra['token'] = clientes.crear_acceso(db, nuevo, ahora)
        avisos.encolar_en_transaccion(db, 'nueva_solicitud', nuevo, ahora)  # W2 (con 0016): bandeja simulada
        if avisos_cola.disponible(db) and web.activa(db) and not config.AVISOS_REALES:                   # H7: el correo antiguo, como borrador.
            # Revisión 0018: la cola simulada sustituye al envío SOLO con la web nueva encendida; con los interruptores
            # apagados se vuelve exactamente al envío anterior aunque la tabla de avisos exista (base migrada).
            evento = ('correo_reserva' if extra['exigencia']['al_reservar'] else 'correo_reserva_sin_anticipo') \
                if email.strip() else 'correo_reserva_admin'
            avisos.encolar_en_transaccion(db, evento, nuevo, ahora)
            extra['simulado'] = True
        return nuevo
    try:
        cita_id = agenda.reservar_cita(db, fecha, hora, servicio, f.get('zona_id'), ahora,
                                       validar, escribir, preferido=_preferido(f.get('profesional')))
    except reservas.FranjaNoDisponible as e:
        if e.motivo in ('ocupado', 'fuera_de_horario'):      # P2: demanda perdida (sin datos del cliente)
            operacion.registrar_demanda_perdida(db, fecha, hora, f.get('zona_id'), servicio, e.motivo, ahora)
        raise
    avisos_cola.entregar_simulados(db, ahora)                               # después del commit; nunca sale nada
    g.ultima_exigencia = extra.get('exigencia')
    if extra.get('simulado'):
        # Auditoría · H7: con la cola simulada (0016) NO se intenta ningún envío real; lo que habría salido queda en la
        # bandeja como «simulado». Los borradores manuales (WhatsApp del panel) siguen disponibles sin marcarse enviados.
        return cita_id, extra.get('token')
    fecha, hora = reservas.normalizar_fecha(fecha), reservas.normalizar_hora(hora)
    email_pendiente_pago(nombre, email, servicio, fecha, hora, cita_id, extra.get('exigencia'))
    whatsapp_nueva_cita(cita_id, nombre, servicio, fecha, hora, direccion)
    ntfy_nueva_cita(cita_id, nombre, servicio, fecha, hora, direccion)
    enviar_email(config.GMAIL_USER,
        f'[NUEVA CITA #{cita_id}] {nombre} - {fecha} {hora}',
        _base_email(f'<p>Nueva solicitud: <b>#{cita_id}</b><br>'
                    f'Cliente: {nombre}<br>'
                    f'Servicio: {servicio}<br>'
                    f'Fecha: {fecha} a las {hora}<br>'
                    f'Tel: {telefono}<br>'
                    f'Email: {email}</p>'
                    f'<p><a href="https://nomadcuts.online/admin" style="color:#C9A84C;">'
                    f'Ver en panel admin</a></p>'))
    return cita_id, extra.get('token')


def _revisar_clasica(f, cambio=False):
    """No escribe. Solo se vuelve a enviar la lista de campos permitidos, con su propuesta."""
    db = get_db()
    sector_txt = ''
    datos = {k: f.get(k, '') for k in ('servicio', 'fecha', 'hora', 'telefono', 'nombre', 'email',
                                        'direccion', 'notas', 'cupon', 'canal_adquisicion', 'zona_id', 'profesional')}
    if sugerencias.activo(db):                       # UX-04.1: el sector abierto fija la zona también aquí
        sec = sugerencias.sector(db, f.get('sector'))
        if sec is None:
            raise reservas.FranjaNoDisponible('sector')
        datos.update(sector=str(sec['id']), zona_id=str(sec['zona_id']))
        sector_txt = sec['etiqueta']
    servicio = datos['servicio']
    if not any(v == servicio for v, _, _ in crm.SERVICIOS):
        raise reservas.FranjaNoDisponible('precio_invalido')
    fecha, hora = reservas.normalizar_fecha(datos['fecha']), reservas.normalizar_hora(datos['hora'])
    if not fecha or not hora:
        raise reservas.FranjaNoDisponible('fecha_invalida' if not fecha else 'hora_invalida')
    cup = datos['cupon'].strip().upper()[:30]
    precio = _precio_beneficio(db, datos['telefono'], servicio, cup, ahora_panama())
    base = pagos.centavos_de_precio(precio)
    z = datos['zona_id']
    zona = agenda.zona(db, int(z)) if agenda.logistica(db) and z.isdigit() else None
    if zona and not zona['activa']:
        zona = None
    recargo = int(zona['recargo_centavos'] or 0) if zona else 0
    if base is None:
        raise reservas.FranjaNoDisponible('precio_invalido')
    try:
        ex = cobro.exigencia(base + recargo)
    except cobro.ConfiguracionInvalida:
        raise reservas.FranjaNoDisponible('configuracion_cobro')
    propuesta = _huella_reserva(servicio, fecha, hora, z, datos['profesional'], cup, ex['total'],
                                 recargo, ex['al_reservar'], datos.get('sector', ''))
    return render_template('revisar_clasica.html', datos=datos, ex=ex, zona=zona, dinero=pagos.formatear,
                           recargo=recargo, propuesta=propuesta, cambio=cambio, sector_txt=sector_txt), (409 if cambio else 200)


@app.route('/agendar', methods=['GET', 'POST'])
def agendar():
    if request.method == 'POST':
        request.form['email']                      # /agendar sigue exigiendo el campo (400 si falta), como antes
        try:
            f = request.form
            for campo in ('servicio', 'fecha', 'hora', 'nombre', 'telefono'):
                if not f[campo].strip():
                    abort(400)
            if f.get('revisar') or not f.get('propuesta'):
                return _revisar_clasica(f, cambio=not f.get('revisar'))
            try:
                cita_id, _ = _reservar_web(f)
            except reservas.FranjaNoDisponible as e:
                if e.motivo == 'condiciones_cambiaron':
                    return _revisar_clasica(f, cambio=True)
                raise
        except reservas.FranjaNoDisponible as e:
            db = get_db()
            return render_template('agendar.html', error=reservas.MENSAJES[e.motivo], sectores=sugerencias.sectores(db),
                                   piloto_ux03=sugerencias.activo(db), canales=crm.CANALES_FORMULARIO, pedir_canal=crm.soporta_canal(db))
        f = request.form
        # Guarda datos en sesión para mostrarlos en la página de confirmación
        ex = getattr(g, 'ultima_exigencia', None) or {}
        session['cita_confirmada'] = {
            'cita_id': cita_id,
            'nombre':  f['nombre'],
            'servicio': f['servicio'],
            'fecha':   reservas.normalizar_fecha(f['fecha']),
            'hora':    reservas.normalizar_hora(f['hora']),
            # UX-02: la exigencia evaluada en la MISMA transacción (sesión firmada por el servidor), por si la base aún
            # no guarda el acuerdo (sin 0021). Nunca se reconstruye con el ajuste de hoy.
            'exigido': ex.get('al_reservar'), 'total': ex.get('total'),
        }
        return redirect(url_for('cita_pendiente'))

    return render_template('agendar.html', error=None, sectores=sugerencias.sectores(get_db()), piloto_ux03=sugerencias.activo(get_db()),
                           canales=crm.CANALES_FORMULARIO, pedir_canal=crm.soporta_canal(get_db()))


@app.route('/agendar/pendiente')
def cita_pendiente():
    """UX-02: resumen, texto manual, botón y aviso usan la MISMA cantidad efectiva, calculada con el acuerdo guardado y
    los pagos de la cita válida. Sin referencia de sesión no hay cita: se ofrece volver a consultar, sin cobro."""
    datos = session.pop('cita_confirmada', {})
    db = get_db()
    fila = db.execute('SELECT * FROM citas WHERE id=?', (datos['cita_id'],)).fetchone() \
        if str(datos.get('cita_id', '')).isdigit() else None
    if not fila:
        return render_template('cita_confirmada.html', sin_cita=True, anticipo=0, cita_id='', nombre='', servicio='',
                               fecha='', hora='', cobro=None)
    cita = dict(fila)
    if cita.get('anticipo_exigido_centavos') is None and isinstance(datos.get('exigido'), int) \
            and not cobro.persiste(db):
        cita.update(anticipo_exigido_centavos=datos['exigido'], total_acordado_centavos=datos.get('total'))
    p = cobro.presentar(cita, cobro.resumen(db, cita))
    anticipo = p['falta_anticipo'] if p['instrucciones'] else 0
    return render_template('cita_confirmada.html', sin_cita=False, anticipo=anticipo,
        anticipo_txt=pagos.formatear(anticipo) if anticipo else '',
        cobro=p, dinero=pagos.formatear,
        cita_id=cita['id'],
        nombre=datos.get('nombre', ''),
        servicio=datos.get('servicio', ''),
        fecha=datos.get('fecha', ''),
        hora=datos.get('hora', ''),
        yappy=config.YAPPY_NUMERO,
        yappy_boton_activo=config.YAPPY_BOTON_ACTIVO,
        yappy_merchant_id=config.YAPPY_MERCHANT_ID)


# ── Panel Admin ───────────────────────────────────────────────

def admin_requerido(f):
    """Decorador: redirige al login si no hay sesión admin."""
    from functools import wraps
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get('admin'):
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    return wrapper


_ACCIONES_ENLACE = {
    # acción → (estado destino, estados desde los que el enlace puede actuar)
    'ok': ('confirmada', ('pendiente_pago', 'por_revisar')),
    'no': ('rechazada', ('pendiente_pago', 'por_revisar')),
}
_TEXTO_ESTADO = {'confirmada': 'ya estaba confirmada', 'rechazada': 'ya estaba rechazada',
                 'completada': 'ya estaba completada', 'no_asistio': 'ya estaba marcada como no asistió'}


@app.route('/cita/<any(ok, no):accion>/<int:cita_id>/<token>', methods=['GET', 'POST'])
def cita_accion(accion, cita_id, token):
    """
    Enlace firmado (ntfy privado / WhatsApp del dueño). Paso L1:
      · GET  → solo muestra la cita y un botón; NUNCA modifica nada
               (las vistas previas automáticas de enlaces ya no pueden confirmar/rechazar).
      · POST → valida firma + CSRF + transición y ejecuta la acción una sola vez.
    Los enlaces ya enviados siguen funcionando: ahora piden un toque de confirmación.
    """
    if not seguridad.iguales(token, _wa_token(accion, cita_id)):
        return render_template('cita_accion.html', fase='invalido', cita=None, accion=accion), 403
    db = get_db()
    cita = db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone()
    if not cita:
        return render_template('cita_accion.html', fase='no_existe', cita=None, accion=accion), 404
    destino, desde = _ACCIONES_ENLACE[accion]
    pendiente = reservas.normalizar(cita['estado']) in desde

    if request.method == 'GET':
        fase = 'preguntar' if pendiente else 'resuelta'
        return render_template('cita_accion.html', fase=fase, cita=cita, accion=accion,
                               texto_estado=_TEXTO_ESTADO.get(cita['estado'], cita['estado']))

    try:
        if destino == 'rechazada':
            cambiado, antes = _cerrar_cita(db, cita_id, destino, desde=desde)
        else:
            cambiado, antes = reservas.cambiar_estado(db, cita_id, destino, desde=desde)
    except profesionales.AsignacionInvalida:
        cambiado, antes = False, cita              # nada se confirmó: la cita conserva su estado
    if not cambiado:
        actual = db.execute('SELECT estado FROM citas WHERE id=?', (cita_id,)).fetchone()['estado']
        return render_template('cita_accion.html', fase='resuelta', cita=cita, accion=accion,
                               texto_estado=_TEXTO_ESTADO.get(actual, actual))
    notificacion = _avisar_cliente(destino, antes, cita_id)
    return render_template('cita_accion.html', fase='hecho', cita=cita, accion=accion,
                           notificacion=notificacion)


def _avisar_cliente(destino, antes, cita_id):
    """Aviso al cliente tras un cambio REAL de estado. Devuelve 'enviada', 'omitida' o 'fallida'.
    · Confirmación: siempre que haya correo.
    · Rechazo: solo si venía de "pendiente de pago" (regla anterior: depósito no verificado)."""
    if not antes['email']:
        return 'omitida'
    db = get_db()
    actual = db.execute('SELECT * FROM citas WHERE id=?', (cita_id,)).fetchone()
    r = cobro.resumen(db, dict(actual)) if actual else None
    if destino == 'confirmada':
        # UX-02: «depósito verificado» solo con un depósito RECIBIDO en pagos; confirmar el horario no acredita dinero
        p = cobro.presentar(dict(actual), r) if actual else {}
        verificado = p.get('depositos', 0)
        pactado = p.get('pactado')
        simple = bool(verificado and not p.get('reembolsado') and not p.get('por_verificar')
                      and (pactado is None or verificado == pactado))
        extras = {}
        if p.get('caso') == 'confirmada_sin_anticipo' and verificado:
            extras['parcial'] = p['mensaje']
        return email_confirmacion_final(antes['nombre'], antes['email'], antes['servicio'],
                                        antes['fecha'], antes['hora'], cita_id,
                                        con_deposito=simple, **extras)
    if destino == 'rechazada' and reservas.normalizar(antes['estado']) == 'pendiente_pago':
        return email_rechazo(antes['nombre'], antes['email'], cita_id,
                             cobro.presentar(dict(actual), r) if actual else None)
    return 'omitida'

def _token_api(permitir_url=False):
    """Token de la petición y por dónde llegó.
    Orden: 'Authorization: Bearer' (recomendado) → 'X-API-Token' (heredado) → '?token=' (heredado, solo GET)."""
    auth = request.headers.get('Authorization', '')
    if auth:
        esquema, _, valor = auth.partition(' ')
        return (valor.strip(), 'bearer') if esquema.lower() == 'bearer' else ('', 'esquema-invalido')
    if request.headers.get('X-API-Token'):
        return request.headers.get('X-API-Token', ''), 'x-api-token'
    if permitir_url and request.args.get('token'):
        return request.args.get('token', ''), 'url'
    return '', 'ninguno'


def _avisar_via_heredada(via, ruta):
    """Deja rastro en los logs (sin el token) para saber cuándo n8n ya migró."""
    if via in ('x-api-token', 'url'):
        app.logger.warning('API %s autenticada por vía heredada: %s (migrar a Authorization: Bearer)', ruta, via)


@app.route('/api/citas')
def api_citas():
    '''Solo lectura, para el Chief of Staff (agente personal). Protegido por token.'''
    token, via = _token_api(permitir_url=config.API_PERMITIR_TOKEN_EN_URL)
    if not seguridad.iguales(token, config.CHIEF_OF_STAFF_TOKEN):
        return jsonify({'error': 'unauthorized'}), 401
    _avisar_via_heredada(via, 'GET /api/citas')
    db = get_db()
    citas = db.execute(
        'SELECT id, nombre, telefono, servicio, fecha, hora, estado, creado_en '
        'FROM citas ORDER BY creado_en DESC LIMIT 30'
    ).fetchall()
    return jsonify([dict(c) for c in citas])


def _mensaje_bloqueo(segundos):
    minutos = max(1, -(-segundos // 60))
    return f'Demasiados intentos fallidos. Espera {minutos} minuto{"s" if minutos != 1 else ""} e inténtalo de nuevo.'


@app.route('/admin/login', methods=['GET','POST'])
def admin_login():
    if request.method == 'POST':
        ip = seguridad.ip_cliente()
        espera = LIMITADOR_LOGIN.segundos_restantes(ip)
        if espera:
            return render_template('admin_login.html', error=_mensaje_bloqueo(espera)), 429
        intento = request.form.get('password', '')
        if seguridad.iguales(intento, config.ADMIN_PASSWORD):
            LIMITADOR_LOGIN.exito(ip)
            session.clear()                      # evita fijación de sesión
            session.permanent = True             # expira según ADMIN_SESION_HORAS
            session['admin'] = True
            return redirect(url_for('admin'))
        if LIMITADOR_LOGIN.fallo(ip):
            app.logger.warning('Login bloqueado temporalmente por intentos fallidos')
            return render_template('admin_login.html',
                                   error=_mensaje_bloqueo(config.LOGIN_BLOQUEO_SEG)), 429
        return render_template('admin_login.html', error='Contraseña incorrecta')
    return render_template('admin_login.html', error=None)


@app.route('/admin/salir', methods=['POST'])
def admin_salir():
    session.clear()
    return redirect(url_for('inicio'))


@app.route('/admin')
@admin_requerido
def admin():
    db   = get_db()
    hoy  = hoy_panama().isoformat()

    # Citas agrupadas
    pendientes  = db.execute(
        "SELECT * FROM citas WHERE estado='pendiente_pago' ORDER BY fecha,hora").fetchall()
    proximas    = db.execute(
        "SELECT * FROM citas WHERE estado='confirmada' AND fecha>=? ORDER BY fecha,hora LIMIT 30",
        (hoy,)).fetchall()
    # 01D · «Por cerrar» = metricas.pendientes_de_cierre (el servicio ya empezó, hora de Panamá), la misma
    # lista que cuenta el bloque «Hoy» y Métricas. Antes: confirmadas con fecha<=hoy, máximo 40.
    pasadas = list(reversed(metricas.pendientes_de_cierre(
        [dict(r) for r in db.execute("SELECT * FROM citas WHERE estado='confirmada'").fetchall()],
        ahora_panama())))
    por_revisar = db.execute(
        "SELECT * FROM citas WHERE estado='por_revisar' ORDER BY fecha,hora").fetchall()
    completadas_mes = db.execute(
        "SELECT COUNT(*) FROM citas WHERE estado='completada' AND fecha>=?",
        (hoy[:7] + '-01',)).fetchone()[0]
    rechazadas  = db.execute(
        "SELECT * FROM citas WHERE estado='rechazada' ORDER BY fecha DESC LIMIT 10").fetchall()

    # Horario semanal
    horario = {r['dia']: r for r in db.execute('SELECT * FROM horario').fetchall()}

    resenas = db.execute('SELECT * FROM resenas ORDER BY creado_en DESC').fetchall()

    # Citas de hoy confirmadas para la ruta del día
    citas_hoy = db.execute(
        "SELECT * FROM citas WHERE estado='confirmada' AND fecha=? ORDER BY hora",
        (hoy,)
    ).fetchall()

    datos_seg = seguimiento.cargar(db)
    return render_template('admin.html',
        seguimiento_n=len(seguimiento.cola(db, ahora_panama(), datos_seg)),
        asig=profesionales.tablero(db, ahora_panama())['cuentas'] if profesionales.activo(db) else None,
        pendientes=pendientes, proximas=proximas,
        pasadas=pasadas, rechazadas=rechazadas,
        horario=horario, dias=DIAS_SEMANA, hoy=hoy,
        resenas=resenas, citas_hoy=citas_hoy,
        por_revisar=por_revisar, completadas_mes=completadas_mes,
        ganado_mes=_resumen_dinero(
            db.execute("SELECT fecha, estado, precio FROM citas WHERE estado IN ('confirmada','completada')").fetchall(),
            hoy)['ganado_mes'])


def _resumen_dinero(citas, hoy):
    """Suma lo ganado (citas confirmadas ya realizadas) total y por mes."""
    mes_actual = hoy[:7]
    realizadas = [c for c in citas if crm.es_realizada(c, hoy) or
                  (c['estado'] == 'confirmada' and c['fecha'] == hoy)]
    proximas   = [c for c in citas if c['estado'] == 'confirmada' and c['fecha'] > hoy]
    por_mes = {}
    for c in realizadas:
        m = c['fecha'][:7]
        d = por_mes.setdefault(m, {'mes': m, 'citas': 0, 'total': 0.0})
        d['citas'] += 1
        d['total'] += c['precio'] or 0
    return {
        'ganado_total':     sum((c['precio'] or 0) for c in realizadas),
        'ganado_mes':       sum((c['precio'] or 0) for c in realizadas if c['fecha'][:7] == mes_actual),
        'citas_realizadas': len(realizadas),
        'citas_mes':        sum(1 for c in realizadas if c['fecha'][:7] == mes_actual),
        'por_cobrar':       sum((c['precio'] or 0) for c in proximas),
        'por_mes':          sorted(por_mes.values(), key=lambda d: d['mes'], reverse=True),
    }


@app.route('/admin/metricas')
@admin_requerido
def admin_metricas():
    """Dashboard de inteligencia de negocio (solo lectura). Todo se calcula con metricas.py
    sobre los datos reales; la hora de referencia es la de Panamá."""
    db = get_db()
    ahora = ahora_panama()
    hoy = ahora.date()
    clave, desde, hasta, error = metricas.resolver_periodo(
        request.args.get('p'), hoy, request.args.get('desde'), request.args.get('hasta'))
    citas, clientes = metricas.cargar(db)
    r = metricas.resumen(citas, hoy, clientes, desde, hasta)

    lista, _ = crm.resumen_clientes(db, hoy)            # reglas actuales del CRM (sellos sin cambios)
    meta = crm.SELLOS_PARA_GRATIS
    acciones = {
        'recuperar': seguimiento.cola(db, ahora),       # 01D: misma regla que el panel y la lista
        'beneficio': [c for c in lista if crm.cerca_de_beneficio(c)],
        'sin_cerrar': metricas.pendientes_de_cierre(citas, ahora),
        'por_revisar': sum(1 for c in citas if c['estado'] == 'por_revisar'),
        'pendiente_pago': sum(1 for c in citas if reservas.normalizar(c['estado']) == 'pendiente_pago'),
    }
    finanzas = None
    if pagos.disponible(db):                         # sin migración 0003: el dashboard sigue igual
        finanzas = pagos.resumen_periodo(pagos.cargar(db), citas, desde, hasta, ahora,
                                         pagos.registro_desde(db))
    return render_template(
        'admin_metricas.html', r=r, clave=clave, desde=desde, hasta=hasta, error=error, hoy=hoy,
        finanzas=finanzas, formatear=pagos.formatear, periodo_args=_args_periodo(clave),
        periodos=metricas.PERIODOS, hay_datos=bool(citas),
        serie=metricas.serie_servicios(citas, hoy, desde, hasta),
        valor=metricas.valor_servicios_completados(citas, hoy, desde, hasta),
        futuras=metricas.valor_reservas_futuras(citas, ahora),
        acciones=acciones, meta=meta,
        rango_desde=request.args.get('desde', ''), rango_hasta=request.args.get('hasta', ''))


# ── Pagos (fase 01C): solo registro de lo que el administrador verificó; no mueve dinero ──

USUARIO_ADMIN = 'admin'      # hoy hay un único administrador; con varios usuarios será su id


def _momento():
    return ahora_panama().isoformat(timespec='seconds')


@app.route('/admin/pagos')
@admin_requerido
def admin_pagos():
    db = get_db()
    if not pagos.disponible(db):
        return render_template('admin_pagos.html', disponible=False)
    hoy = hoy_panama()
    clave, desde, hasta, error = metricas.resolver_periodo(
        request.args.get('p'), hoy, request.args.get('desde'), request.args.get('hasta'))
    metodo = request.args.get('metodo') if request.args.get('metodo') in pagos.METODOS else ''
    estado = request.args.get('estado') if request.args.get('estado') in pagos.ESTADOS else ''
    cita_txt = (request.args.get('cita') or '').strip().lstrip('#')
    cita_id = int(cita_txt) if cita_txt.isdigit() else None
    if cita_txt and cita_id is None:
        error = (error + ' ' if error else '') + 'El número de cita debe ser un entero.'
    # 01C.1 · Totales y listado comparten filtros: los totales cubren TODO el conjunto filtrado y
    # solo las filas se paginan (antes los totales se sumaban sobre las primeras 300 filas).
    filtros = dict(desde=desde, hasta=hasta, metodo=metodo or None, estado=estado or None, cita_id=cita_id)
    totales = pagos.totales(db, **filtros)
    paginas = max((totales['registros'] + pagos.POR_PAGINA - 1) // pagos.POR_PAGINA, 1)
    pagina_txt = request.args.get('pagina', '1')
    pagina = min(max(int(pagina_txt), 1), paginas) if pagina_txt.isdigit() else 1
    offset = (pagina - 1) * pagos.POR_PAGINA
    movs = pagos.listar(db, limite=pagos.POR_PAGINA, offset=offset, **filtros)
    base_args = _args_periodo(clave)
    base_args.update({k: v for k, v in (('metodo', metodo), ('estado', estado), ('cita', cita_txt)) if v})
    return render_template('admin_pagos.html', disponible=True, movs=movs, t=totales, clave=clave,
                           desde=desde, hasta=hasta, error=error, hoy=hoy, periodos=metricas.PERIODOS,
                           metodo=metodo, estado=estado, cita=cita_txt, pagos=pagos,
                           registro_desde=pagos.registro_desde(db), pagina=pagina, paginas=paginas,
                           primero=offset + 1 if movs else 0, ultimo=offset + len(movs), base_args=base_args,
                           rango_desde=request.args.get('desde', ''), rango_hasta=request.args.get('hasta', ''))


def _args_periodo(clave):
    """Parámetros del periodo seleccionado, para conservarlo entre Métricas y Pagos y al paginar."""
    args = {'p': clave}
    if clave == 'rango':
        args['desde'] = request.args.get('desde', '')
        args['hasta'] = request.args.get('hasta', '')
    return args


def _ficha_cita(cita_id, error=None, form=None, codigo=200, ok=None):
    db = get_db()
    fila = db.execute('SELECT * FROM citas WHERE id = ?', (cita_id,)).fetchone()
    if fila is None:
        abort(404)
    cita = dict(fila)
    disponible = pagos.disponible(db)
    movs = pagos.movimientos(db, cita_id) if disponible else []
    desde_registro = pagos.registro_desde(db) if disponible else None
    for m in movs:
        m['reembolsable'] = pagos.reembolsable(movs, m['id'])
    contexto = dict(
        cita=cita, disponible=disponible, movs=movs,
        resumen=pagos.resumen_cita(cita, movs, registro_desde=desde_registro) if disponible else None,
        excedente_disponible=pagos.excedente_disponible(cita, movs) if disponible else 0,
        registro_desde=desde_registro,
        eventos=pagos.eventos(db, cita_id) if disponible else [],
        error=error, ok=ok if ok is not None else request.args.get('ok'),
        f=form or {}, pagos=pagos, clave_pago=pagos.nueva_clave(), clave_reembolso=pagos.nueva_clave(),
        tipo_inicial=(form or {}).get('tipo') or request.args.get('tipo') or '',
        metodo_inicial=(form or {}).get('metodo') or request.args.get('metodo') or '')
    # 02A · quién atiende (solo con la migración 0005 y el piloto activo). El aviso se muestra siempre
    # (02A.1: p. ej. «piloto desactivado» al enviar desde una pestaña anterior).
    piloto = profesionales.activo(db)
    contexto.update(piloto=piloto, aviso_asig=profesionales.MENSAJES.get(request.args.get('aviso_asig', '')))
    if piloto:
        contexto.update(PO=portal, eventos_portal=portal.eventos_cita(db, cita['id']))
        contexto.update(asig=profesionales.estado_cita(db, cita), PR=profesionales,
                        habilitados=[p for p in profesionales.listar(db) if p['estado'] == 'habilitado'],
                        clave_prop=pagos.nueva_clave(), ok_asig=request.args.get('ok_asig'))
    # Integral · N2 · estándar de servicio, incidencias, soporte y reseña verificada (con la migración 0014)
    contexto['sv'] = servicio.estado_servicio(db, cita_id)
    contexto['aviso_sv'] = servicio.MENSAJES.get(request.args.get('aviso_sv', ''))
    if recurrencia.disponible(db):                              # UX-05: solo el estado del permiso, nunca la ficha
        contexto['r5'] = {'estilo': estilo.estado_admin(db, cita, ahora_panama()), 'origen': recurrencia.origen_de(db, cita_id),
                          'sin_constancia': reservas.normalizar(cita['estado']) == 'completada' and recurrencia.activo(db) and
                          not recurrencia.cierre_valido(db, cita), 'cierre_abierto': acuerdos.cierre_pendiente(db, cita_id),
                          'aviso': recurrencia.MENSAJES.get(request.args.get('aviso_visita', '')),
                          'acreditada': recurrencia.quien_atendio(db, cita_id), 'personas': profesionales.listar(db)}
    # Integral · N1 · cobro recibido por un profesional (identificado por una persona; solo con liquidaciones)
    contexto['cobro_prof'] = profesionales.listar(db) if liquidaciones.activo(db) else None
    # Integral · O3 · zona, recargo y candidatos con disponibilidad y traslados (con la migración 0011)
    if agenda.logistica(db):
        contexto['lg'] = dict(zonas=agenda.zonas(db), zona=agenda.zona(db, cita.get('zona_id')),
                              tiempos=agenda.tiempos_cita(db, cita),
                              candidatos=agenda.candidatos(db, cita) if piloto else [],
                              aviso=logistica.MENSAJES.get(request.args.get('aviso_lg', '')), MOTIVOS=agenda.MOTIVOS,
                              retencion=agenda.retencion(db, cita_id), multiple=agenda.multiple(db))
    # Integral · O2 · reprogramación (con la migración 0010): comparación antes/después, conflictos y alternativas
    if reprogramacion.disponible(db):
        a = request.args
        previa = reprogramacion.vista_previa(db, cita_id, a.get('rp_fecha'), a.get('rp_hora'), ahora_panama()) \
            if a.get('rp_fecha') else None
        contexto['rp'] = dict(vista=reprogramacion.huella(db, cita), historial=reprogramacion.historial(db, cita_id),
                              solicitud=reprogramacion.solicitud_abierta(db, cita_id), previa=previa,
                              motivo=a.get('rp_motivo', ''), sol_id=a.get('rp_solicitud', ''),
                              aviso=reprogramacion.MENSAJES.get(a.get('aviso_rp', '')), ok=a.get('ok_rp'),
                              reprogramable=reservas.normalizar(cita.get('estado')) in reprogramacion.ESTADOS_REPROGRAMABLES,
                              MENSAJES=reprogramacion.MENSAJES)
    if operacion.disponible(db):                                # auditoría · P2: incidencias y alternativas de relevo
        a = request.args
        contexto['op'] = dict(inc=operacion.incidencia_de(db, cita_id), OP=operacion,
                              aviso=operacion.MENSAJES.get(a.get('aviso_inc', '')), ok=a.get('ok_inc'),
                              alternativas=operacion.alternativas_relevo(db, cita_id) if agenda.logistica(db) else [],
                              abierta=reservas.normalizar(cita.get('estado')) in ('pendiente_pago', 'por_revisar',
                                                                                  'confirmada', 'pendiente'))
    if piloto and sugerencias.activo(db):                          # UX-03: plazo, pausa y siguiente sugerencia
        pen, ahora = contexto['asig'].get('pendiente'), ahora_panama()
        abierta = not contexto['asig'].get('responsable') and not profesionales.es_cerrada(cita) and profesionales.es_futura(cita, ahora)
        afectada = saldos.afectada_de(db, pen['id']) if pen else None
        contexto['ux3'] = dict(
            pausados=saldos.pausados(db), ventana=sugerencias.ventana(db, pen['id']) if pen else None,
            vencida=bool(pen) and sugerencias.vencida(db, pen['id'], ahora),
            afectada=afectada if afectada and afectada['estado'] == 'abierta' else None, ETAPAS=saldos.ETAPAS,
            subsidio=abierta and saldos.sin_subsidio(cita), aviso=saldos.MENSAJES.get(request.args.get('aviso_saldo', '')),
            zona=profesionales.zona_publica(db, cita, None),
            siguiente=next(iter(sugerencias.opciones(db, cita, ahora)), None) if abierta and not pen else None)
    contexto['acuerdo_editable'] = cobro.persiste(db)              # UX-02: documentar el acuerdo de una cita sin él
    return render_template('admin_cita.html', **contexto), codigo


@app.route('/admin/cita/<int:cita_id>/reprogramar', methods=['POST'])
@admin_requerido
def admin_reprogramar(cita_id):
    """Integral · O2 · cambio de fecha y hora confirmado por el administrador (mismo id de cita)."""
    db, f = get_db(), request.form
    try:
        reprogramacion.reprogramar(db, cita_id, f.get('fecha'), f.get('hora'), f.get('motivo', ''), USUARIO_ADMIN,
                                   ahora_panama(), vista=_vista_formulario(db, f),
                                   solicitud_id=int(f['solicitud']) if (f.get('solicitud') or '').isdigit() else None)
    except reprogramacion.ReprogramacionInvalida as e:
        return redirect(url_for('admin_cita', cita_id=cita_id, aviso_rp=e.codigo, rp_fecha=f.get('fecha', ''),
                                rp_hora=f.get('hora', ''), rp_motivo=f.get('motivo', '')) + '#reprogramar')
    return redirect(url_for('admin_cita', cita_id=cita_id, ok_rp='1') + '#reprogramar')


@app.route('/admin/cita/<int:cita_id>/zona', methods=['POST'])
@admin_requerido
def admin_cita_zona(cita_id):
    """Integral · O3 · zona validada por el administrador (la dirección exacta la coordina solo él)."""
    db, f = get_db(), request.form
    try:
        logistica.fijar_zona_cita(db, cita_id, f.get('zona_id') or None, USUARIO_ADMIN, ahora_panama(),
                                  vista=_vista_formulario(db, f))
    except logistica.LogisticaInvalida as e:
        return redirect(url_for('admin_cita', cita_id=cita_id, aviso_lg=e.codigo) + '#zona')
    except profesionales.AsignacionInvalida as e:
        return redirect(url_for('admin_cita', cita_id=cita_id, aviso_asig=e.codigo) + '#asignacion')
    return redirect(url_for('admin_cita', cita_id=cita_id, ok_asig='zona') + '#zona')


MENSAJES_MODO = {
    'sin_migracion': 'El modo de agenda necesita la migración 0012.',
    'config': 'Para activar varias agendas hace falta AGENDA_MULTIPLE=1 (y la migración 0011).',
    'simultaneas': 'No se puede volver a una sola agenda mientras haya citas activas a la misma hora: '
                   'reprograma, reasigna o cierra una de cada par.',
    'modo': 'Modo desconocido.',
}


@app.route('/admin/logistica', methods=['GET', 'POST'])
@admin_requerido
def admin_logistica():
    """Integral · O3 · zonas (clave estable, recargo), matriz direccional de traslados, servicios y alias."""
    db, f = get_db(), request.form
    if not agenda.logistica(db):
        return render_template('admin_logistica.html', disponible=False), 409 if request.method == 'POST' else 200
    error, ahora = None, ahora_panama()
    if request.method == 'POST':
        accion = f.get('accion')
        try:
            if accion == 'zona':
                logistica.guardar_zona(db, f.get('clave'), f.get('nombre'), f.get('recargo'), USUARIO_ADMIN, ahora,
                                       activa=f.get('activa', '1') == '1',
                                       zona_id=int(f['zona_id']) if (f.get('zona_id') or '').isdigit() else None)
            elif accion == 'traslados':
                for clave, valor in f.items():
                    m = re.fullmatch(r't_(\d+)_(\d+)', clave)
                    if m and (m.group(1) != m.group(2) or (sugerencias.activo(db) and str(valor).strip() != '0')):
                        logistica.fijar_traslado(db, int(m.group(1)), int(m.group(2)), valor, USUARIO_ADMIN, ahora)
            elif accion == 'servicio':
                logistica.fijar_servicio(db, f.get('servicio'), f.get('duracion'), f.get('preparacion'),
                                         f.get('limpieza'), USUARIO_ADMIN, ahora)
            elif accion == 'modo':
                try:
                    agenda.cambiar_modo(db, f.get('modo'), USUARIO_ADMIN, ahora)
                except agenda.ModoBloqueado as e:
                    error = MENSAJES_MODO.get(e.codigo, e.codigo)
                    if e.simultaneas:
                        error += ' Citas simultáneas: ' + ', '.join(f'#{a} y #{b} ({d})' for d, a, b in e.simultaneas[:10])
                    raise logistica.LogisticaInvalida(error)
            elif accion == 'sector':                        # UX-03: sectores revisados, cada uno con su zona
                try:
                    sugerencias.guardar_sector(db, f.get('nombre'), f.get('tipo'), f.get('referencia'), f.get('zona_id'),
                                               USUARIO_ADMIN, ahora, sector_id=_entero(f.get('sector_id')),
                                               activo_=f.get('activo', '1') == '1')
                except sugerencias.SugerenciaInvalida as e:
                    error = str(e)
                    raise logistica.LogisticaInvalida(error)
            elif accion == 'alias':
                logistica.revisar_alias(db, f.get('texto'), int(f['zona_id']) if (f.get('zona_id') or '').isdigit()
                                        else None, USUARIO_ADMIN, ahora)
            return redirect(url_for('admin_logistica', ok=accion))
        except logistica.LogisticaInvalida as e:
            error = error or str(e)
    zonas = agenda.zonas(db, activas=False)
    modo = dict(base=agenda.modo_base(db), efectivo='multiple' if agenda.multiple(db) else 'global',
                config=config.AGENDA_MULTIPLE)
    servicios = {s: agenda.parametros_servicio(db, s) for s in profesionales.CATALOGO}
    return render_template('admin_logistica.html', disponible=True, zonas=zonas, matriz=logistica.matriz(db),
                           servicios=servicios, alias=logistica.alias_pendientes(db), error=error,
                           ok=request.args.get('ok'), f=f, modo=modo, piloto_ux03=sugerencias.activo(db),
                           sectores=sugerencias.cobertura_admin(db), TIPOS=sugerencias.TIPOS), 400 if error else 200


@app.route('/admin/profesionales/<int:pid>/disponibilidad', methods=['POST'])
@admin_requerido
def admin_disponibilidad(pid):
    """Integral · O3 · horario semanal con descansos, excepciones y cobertura. No cancela citas: avisa."""
    db, f, ahora = get_db(), request.form, ahora_panama()
    accion, afectadas = f.get('accion'), []
    try:
        if accion == 'semana':
            franjas = []
            for dia in range(7):
                for n in (1, 2):
                    ini, fin = f.get(f'd{dia}_i{n}', ''), f.get(f'd{dia}_f{n}', '')
                    if ini or fin:
                        franjas.append((dia, ini, fin))
            afectadas = logistica.fijar_semana(db, pid, franjas, ahora)
        elif accion == 'excepcion':
            afectadas = logistica.agregar_excepcion(db, pid, f.get('desde'), f.get('hasta'), f.get('tipo'),
                                                    f.get('inicio'), f.get('fin'), f.get('motivo'), USUARIO_ADMIN, ahora)
        elif accion == 'quitar_excepcion' and (f.get('exc_id') or '').isdigit():
            logistica.quitar_excepcion(db, int(f['exc_id']), pid)
        elif accion == 'cobertura':
            logistica.fijar_cobertura(db, pid, [z for z in f.getlist('zona') if z.isdigit()])
    except logistica.LogisticaInvalida as e:
        return redirect(url_for('admin_profesional', pid=pid, aviso_lg=e.codigo) + '#disponibilidad')
    return redirect(url_for('admin_profesional', pid=pid, ok='disponibilidad',
                            afectadas=','.join(str(a['cita_id']) for a in afectadas)) + '#disponibilidad')


@app.route('/admin/cita/<int:cita_id>/servicio', methods=['POST'])
@admin_requerido
def admin_cita_servicio(cita_id):
    """Integral · N2 · validar o rechazar el cierre, incidencias, casos de soporte y reseña registrada por Jesús."""
    db, f, ahora = get_db(), request.form, ahora_panama()
    accion = f.get('accion')
    try:
        if accion == 'validar_cierre':
            servicio.validar_cierre(db, cita_id, USUARIO_ADMIN, ahora)
        elif accion == 'rechazar_cierre':
            servicio.rechazar_cierre(db, cita_id, f.get('motivo'), USUARIO_ADMIN, ahora)
        elif accion == 'incidencia':
            servicio.registrar_incidencia(db, cita_id, f.get('tipo'), f.get('minutos'), f.get('detalle'), USUARIO_ADMIN, ahora)
        elif accion == 'caso':
            servicio.abrir_caso(db, cita_id, f.get('tipo'), f.get('descripcion'), USUARIO_ADMIN, ahora,
                                bloquea=f.get('bloquea', '1') == '1')
        elif accion == 'resolver_caso' and (f.get('caso_id') or '').isdigit():
            servicio.resolver_caso(db, int(f['caso_id']), f.get('resolucion'), USUARIO_ADMIN, ahora)
        elif accion == 'checklist':
            servicio.marcar_checklist(db, None, cita_id, f.get('momento'), f.getlist('item'), ahora, USUARIO_ADMIN)
        else:
            abort(400)
    except servicio.ServicioInvalido as e:
        return redirect(url_for('admin_cita', cita_id=cita_id, aviso_sv=e.codigo) + '#servicio')
    except profesionales.AsignacionInvalida as e:
        return redirect(url_for('admin_cita', cita_id=cita_id, aviso_asig=e.codigo) + '#asignacion')
    return redirect(url_for('admin_cita', cita_id=cita_id, ok_asig=accion) + '#servicio')


@app.route('/admin/resenas-verificadas', methods=['GET', 'POST'])
@admin_requerido
def admin_resenas_verificadas():
    db, f = get_db(), request.form
    if not servicio.disponible(db):
        return render_template('admin_resenas_verificadas.html', disponible=False), 409 if request.method == 'POST' else 200
    error = None
    if request.method == 'POST' and (f.get('resena_id') or '').isdigit():
        try:
            servicio.moderar(db, int(f['resena_id']), f.get('estado'), f.get('motivo'), USUARIO_ADMIN, ahora_panama())
            return redirect(url_for('admin_resenas_verificadas', ok=1))
        except servicio.ServicioInvalido as e:
            error = str(e)
    return render_template('admin_resenas_verificadas.html', disponible=True, lista=servicio.resenas(db), error=error,
                           ok=request.args.get('ok')), 400 if error else 200


@app.route('/admin/liquidaciones', methods=['GET', 'POST'])
@admin_requerido
def admin_liquidaciones():
    """Integral · N1 · tarifas de comisión y liquidaciones simuladas por profesional."""
    db, f, ahora = get_db(), request.form, ahora_panama()
    if not liquidaciones.activo(db):
        return render_template('admin_liquidaciones.html', activo=False), 409 if request.method == 'POST' else 200
    error, previa = None, None
    if request.method == 'POST':
        try:
            if f.get('accion') == 'tarifa':
                liquidaciones.crear_tarifa(db, f.get('porcentaje'), f.get('desde'), f.get('motivo'), USUARIO_ADMIN, ahora,
                                           profesional_id=f.get('profesional_id'), servicio=f.get('servicio'),
                                           hasta=f.get('hasta'))
                return redirect(url_for('admin_liquidaciones', ok='tarifa'))
            if f.get('accion') == 'borrador':
                liq = liquidaciones.crear_borrador(db, f.get('profesional_id'), f.get('desde'), f.get('hasta'),
                                                   USUARIO_ADMIN, ahora, f.get('nota'))
                return redirect(url_for('admin_liquidacion', liq_id=liq, ok='borrador'))
        except (liquidaciones.LiquidacionInvalida, ValueError) as e:
            error = str(e)
    a = request.args
    if a.get('profesional_id', '').isdigit() and a.get('desde') and a.get('hasta'):
        d, h = reservas.normalizar_fecha(a['desde']), reservas.normalizar_fecha(a['hasta'])
        if d and h and d <= h:
            lineas, bloqueadas = liquidaciones.candidatas(db, int(a['profesional_id']), d, h)
            previa = dict(lineas=lineas, bloqueadas=bloqueadas, totales=liquidaciones._totales(lineas),
                          pid=int(a['profesional_id']), desde=d, hasta=h)
    profs = [p for p in profesionales.listar(db) if p['rol'] != 'titular']
    return render_template('admin_liquidaciones.html', activo=True, L=liquidaciones, P=pagos, profs=profs,
                           catalogo=profesionales.CATALOGO, tarifas=liquidaciones.tarifas(db),
                           lista=liquidaciones.listar(db), previa=previa, error=error, ok=a.get('ok'),
                           hoy=hoy_panama().isoformat()), 400 if error else 200


@app.route('/admin/liquidaciones/<int:liq_id>', methods=['GET', 'POST'])
@admin_requerido
def admin_liquidacion(liq_id):
    db, f, ahora = get_db(), request.form, ahora_panama()
    if not liquidaciones.activo(db):
        return redirect(url_for('admin_liquidaciones'))
    liq = liquidaciones.obtener(db, liq_id)
    if liq is None:
        abort(404)
    error = None
    if request.method == 'POST':
        acciones = {'revision': liquidaciones.enviar_a_revision, 'cerrar': liquidaciones.cerrar,
                    'anular': liquidaciones.anular}
        try:
            if f.get('accion') == 'ajuste':
                liquidaciones.ajustar(db, liq_id, f.get('version', ''), f.get('monto'), f.get('motivo'), USUARIO_ADMIN,
                                      ahora)
            elif f.get('accion') in acciones:
                acciones[f['accion']](db, liq_id, f.get('version', ''), USUARIO_ADMIN, ahora)
            return redirect(url_for('admin_liquidacion', liq_id=liq_id, ok=f.get('accion')))
        except (liquidaciones.LiquidacionInvalida, ValueError) as e:
            error = str(e)
            liq = liquidaciones.obtener(db, liq_id)
    return render_template('admin_liquidacion.html', liq=liq, L=liquidaciones, P=pagos,
                           lineas=liquidaciones.lineas_de(db, liq_id), ajustes=liquidaciones.ajustes_de(db, liq_id),
                           cambios=liquidaciones.cambios_tras_cierre(db, liq_id) if liq['estado'] == 'cerrada' else [],
                           error=error, ok=request.args.get('ok')), 400 if error else 200


@app.route('/admin/reprogramacion/<int:sol_id>/rechazar', methods=['POST'])
@admin_requerido
def admin_rechazar_solicitud(sol_id):
    db = get_db()
    fila = db.execute('SELECT cita_id FROM cita_reprogramaciones WHERE id=?', (sol_id,)).fetchone() \
        if reprogramacion.disponible(db) else None
    if fila is None:
        abort(404)
    reprogramacion.resolver_solicitud(db, sol_id, 'rechazada', USUARIO_ADMIN, ahora_panama())
    return redirect(url_for('admin_cita', cita_id=fila[0], ok_rp='rechazada') + '#reprogramar')


@app.route('/admin/cita/<int:cita_id>/incidencia', methods=['POST'])
@admin_requerido
def admin_incidencia(cita_id):
    """Auditoría · P2: cancelación o «no se presentó» con parte, motivo y quién avisó. El anticipo queda en revisión."""
    f = request.form
    try:
        operacion.registrar_incidencia(get_db(), cita_id, f.get('tipo'), f.get('parte'), f.get('motivo'),
                                       f.get('aviso_por'), USUARIO_ADMIN, ahora_panama())
    except operacion.OperacionInvalida as e:
        return redirect(url_for('admin_cita', cita_id=cita_id, aviso_inc=e.codigo) + '#incidencia')
    avisos_cola.entregar_simulados(get_db(), ahora_panama())
    return redirect(url_for('admin_cita', cita_id=cita_id, ok_inc=1) + '#incidencia')


@app.route('/admin/operacion/resumen.csv')
@admin_requerido
def admin_operacion_csv():
    """UX-04.1 · resumen del piloto para una hoja de cálculo; sin datos personales."""
    hoy = hoy_panama()
    desde = reservas.leer_fecha(request.args.get('desde') or '') or hoy - timedelta(days=6)
    hasta = reservas.leer_fecha(request.args.get('hasta') or '') or hoy
    resp = Response(operacion.exportar_piloto(get_db(), desde, hasta), mimetype='text/csv; charset=utf-8')
    resp.headers['Content-Disposition'] = 'attachment; filename=nomadcuts-resumen.csv'
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/admin/operacion/regreso.csv')
@admin_requerido
def admin_regreso_csv():
    """UX-05 · medición del piloto, sin nombres, teléfonos, direcciones ni textos personales."""
    hoy = hoy_panama()
    desde = reservas.leer_fecha(request.args.get('desde') or '') or hoy - timedelta(days=29)
    hasta = reservas.leer_fecha(request.args.get('hasta') or '') or hoy
    t = medicion.tablero(get_db(), ahora_panama(), desde, hasta) if config.UX05_RECURRENCIA else None
    if t is None:
        abort(404)
    resp = Response(medicion.exportar(t), mimetype='text/csv; charset=utf-8')
    resp.headers['Content-Disposition'] = 'attachment; filename=nomadcuts-regreso.csv'
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/admin/operacion', methods=['GET', 'POST'])
@admin_requerido
def admin_operacion():
    """Auditoría · P2: anticipos en revisión (decisión humana), incidencias por parte y tablero operativo."""
    db, f, ahora = get_db(), request.form, ahora_panama()
    if not operacion.disponible(db):
        return render_template('admin_operacion.html', disponible=False), 409 if request.method == 'POST' else 200
    error = None
    if request.method == 'POST' and str(f.get('inc_id', '')).isdigit():
        try:
            operacion.revisar_anticipo(db, int(f['inc_id']), f.get('destino'), f.get('resolucion'), USUARIO_ADMIN, ahora)
            return redirect(url_for('admin_operacion', ok=1))
        except operacion.OperacionInvalida as e:
            error = operacion.MENSAJES.get(e.codigo, e.codigo)
    elif request.method == 'POST' and f.get('accion') in ('conciliar', 'coste', 'liberar_candidato', 'tiempo'):
        try:                                                  # revisión 0018 · D/B y costes opcionales
            cid = int(f.get('cita_id', ''))
            if f['accion'] == 'conciliar':
                acuerdos.conciliar(db, cid, int(f.get('profesional_id', '')), f.get('porcentaje'), f.get('motivo'),
                                   f.get('evidencia'), USUARIO_ADMIN, ahora, f.get('recargo_destino'))
            elif f['accion'] == 'tiempo' and recurrencia.disponible(db):
                medicion.registrar_tiempo(db, cid, f.get('motivo'), f.get('minutos'), USUARIO_ADMIN, ahora)
            elif f['accion'] == 'coste' and f.get('concepto') in medicion.CATEGORIAS and recurrencia.disponible(db):
                medicion.registrar_coste(db, cid, f['concepto'], f.get('monto'), USUARIO_ADMIN, ahora, bool(f.get('no_aplica')))
            elif f['accion'] == 'coste':
                operacion.registrar_coste(db, cid, f.get('concepto'), f.get('monto'), f.get('nota'), USUARIO_ADMIN, ahora)
            else:
                dbmod.iniciar_transaccion(db)
                agenda.liberar_candidato(db, cid, ahora)
                db.commit()
            return redirect(url_for('admin_operacion', ok=1))
        except ValueError:
            error = 'Revisa los datos.'
        except operacion.OperacionInvalida as e:
            error = operacion.MENSAJES.get(e.codigo, e.codigo)
        except liquidaciones.LiquidacionInvalida as e:
            error = liquidaciones.MENSAJES.get(e.codigo, e.codigo)
    hoy = ahora.date()
    desde = reservas.leer_fecha(request.args.get('desde', '')) or (hoy - timedelta(days=29))
    hasta = reservas.leer_fecha(request.args.get('hasta', '')) or (hoy + timedelta(days=30))   # incluye lo próximo
    accion = request.form.get('accion') if error else None                     # el error se ve en la parte donde ocurrió
    ver = {'conciliar': 'saldos', 'coste': 'saldos', 'tiempo': 'indicadores'}.get(accion) or (
        request.args.get('ver') if request.args.get('ver') in ('saldos', 'indicadores') else 'indicadores' if request.args.get('desde') else 'hoy')
    return render_template('admin_operacion.html', disponible=True, error=error, ok=request.args.get('ok'), ver=ver,
                           incidencias=operacion.incidencias(db), t=operacion.tablero_operativo(db, ahora, desde, hasta),
                           conciliar=operacion.por_conciliar(db), vencidos=agenda.candidatos_vencidos(db, ahora),
                           excepciones=operacion.excepciones_beneficio(db), costes=operacion.costes_disponibles(db),
                           m5=medicion.tablero(db, ahora, desde, hasta) if config.UX05_RECURRENCIA else None, MD=medicion,
                           motivos5=recurrencia.MOTIVOS, OP=operacion, f=pagos.formatear), 400 if error else 200


@app.route('/admin/profesionales/<int:pid>/calidad', methods=['POST'])
@admin_requerido
def admin_calidad(pid):
    """Auditoría · P2: hoja de evaluación de calidad con evidencia, vigencia y revisor."""
    f = request.form
    datos = {k: f.get(k) for k in ('herramientas', 'higiene', 'presentacion', 'puntualidad', 'evidencia', 'resultado',
                                   'vigente_hasta', 'notas', 'version')}
    datos['servicios'] = f.getlist('servicios')
    try:
        operacion.evaluar_calidad(get_db(), pid, datos, USUARIO_ADMIN, ahora_panama())
    except (operacion.OperacionInvalida, profesionales.AsignacionInvalida) as e:
        return redirect(url_for('admin_profesional', pid=pid, aviso=e.codigo) + '#calidad')
    return redirect(url_for('admin_profesional', pid=pid, ok='calidad') + '#calidad')


@app.route('/admin/liquidaciones/<int:liq_id>/exportar.csv')
@admin_requerido
def admin_liquidacion_csv(liq_id):
    """Auditoría · P2: resumen exportable (simulado) por profesional y periodo."""
    texto = operacion.exportar_liquidacion(get_db(), liq_id)
    if texto is None:
        abort(404)
    return Response(texto, mimetype='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename=liquidacion-simulada-{liq_id}.csv'})


@app.route('/admin/cita/<int:cita_id>')
@admin_requerido
def admin_cita(cita_id):
    return _ficha_cita(cita_id)


@app.route('/admin/cita/<int:cita_id>/acuerdo-cobro', methods=['POST'])
@admin_requerido
def admin_cita_acuerdo(cita_id):
    """UX-02: NomadCuts documenta el anticipo acordado de forma explícita para una cita SIN acuerdo guardado (canal
    manual/WhatsApp o anterior a 0021). Nunca sobrescribe uno existente; no crea pagos ni cambia el estado."""
    db = get_db()
    centavos = pagos.centavos_de_precio((request.form.get('monto') or '').replace(',', '.').strip())
    try:
        ok = centavos is not None and cobro.documentar_acuerdo(db, cita_id, centavos)
    except cobro.PrecioInvalido:
        ok = False
    if ok:
        db.commit()
    else:
        db.rollback()
    return redirect(url_for('admin_cita', cita_id=cita_id, ok='acuerdo' if ok else None,
                            error=None if ok else 'acuerdo') + '#pagos')


def _post_pago(cita_id, operacion, ok):
    db = get_db()
    if not pagos.disponible(db):
        return _ficha_cita(cita_id, error=pagos.MENSAJES['no_disponible'], codigo=409)
    try:
        _, creado = operacion(db)
    except pagos.PagoInvalido as e:
        return _ficha_cita(cita_id, error=str(e), form=request.form.to_dict(), codigo=400)
    return redirect(url_for('admin_cita', cita_id=cita_id, ok=ok if creado else 'repetido'))


@app.route('/admin/cita/<int:cita_id>/pago', methods=['POST'])
@admin_requerido
def registrar_pago(cita_id):
    f = request.form
    return _post_pago(cita_id, lambda db: pagos.registrar_pago(
        db, cita_id=cita_id, tipo=f.get('tipo', ''), metodo=f.get('metodo', ''), monto=f.get('monto', ''),
        clave=f.get('clave', ''), usuario=USUARIO_ADMIN, ahora=_momento(), receptor=f.get('receptor', 'plataforma'),
        referencia=f.get('referencia', ''), estado=f.get('estado', 'recibido'), nota=f.get('nota', ''),
        corrige_pago_id=f.get('corrige_pago_id') or None,
        profesional_id=(f.get('profesional_id') or None) if f.get('receptor') == 'profesional' else None), 'pago')


@app.route('/admin/cita/<int:cita_id>/reembolso', methods=['POST'])
@admin_requerido
def registrar_reembolso(cita_id):
    f = request.form
    db = get_db()
    pago_id = f.get('pago_id', '')
    if pagos.disponible(db) and not (pago_id.isdigit() and db.execute(
            'SELECT 1 FROM pagos WHERE id = ? AND cita_id = ?', (int(pago_id), cita_id)).fetchone()):
        return _ficha_cita(cita_id, error=pagos.MENSAJES['pago_inexistente'], form=f.to_dict(), codigo=400)
    return _post_pago(cita_id, lambda db: pagos.registrar_reembolso(
        db, pago_id=pago_id, monto=f.get('monto', ''), categoria=f.get('categoria', ''),
        devuelto_por=f.get('devuelto_por', 'plataforma'), metodo=f.get('metodo', ''), clave=f.get('clave', ''),
        usuario=USUARIO_ADMIN, motivo=f.get('motivo', ''), ahora=_momento(),
        referencia=f.get('referencia', ''), estado=f.get('estado', 'recibido')), 'reembolso')


@app.route('/admin/pago/<int:pago_id>/estado', methods=['POST'])
@admin_requerido
def cambiar_estado_pago(pago_id):
    db = get_db()
    if not pagos.disponible(db):
        abort(404)
    fila = db.execute('SELECT cita_id FROM pagos WHERE id = ?', (pago_id,)).fetchone()
    if fila is None:
        abort(404)
    try:
        pagos.cambiar_estado(db, pago_id, request.form.get('estado', ''), usuario=USUARIO_ADMIN,
                             motivo=request.form.get('motivo', ''), ahora=_momento())
    except pagos.PagoInvalido as e:
        return _ficha_cita(fila['cita_id'], error=str(e), codigo=400)
    return redirect(url_for('admin_cita', cita_id=fila['cita_id'], ok='estado'))


@app.route('/admin/historial')
@admin_requerido
def admin_historial():
    db  = get_db()
    hoy = hoy_panama().isoformat()
    estado = request.args.get('estado', '')
    todas = db.execute('SELECT * FROM citas ORDER BY fecha DESC, hora DESC').fetchall()
    citas = [c for c in todas if c['estado'] == estado] if estado else todas
    conteo = {}
    for c in todas:
        conteo[c['estado']] = conteo.get(c['estado'], 0) + 1
    return render_template('admin_historial.html',
        citas=citas, total=len(todas), conteo=conteo, estado=estado, hoy=hoy,
        dinero=_resumen_dinero(todas, hoy))


@app.route('/admin/cita/<int:cita_id>/precio', methods=['POST'])
@admin_requerido
def editar_precio(cita_id):
    try:
        profesionales.cambiar_precio(get_db(), cita_id, request.form.get('precio'), USUARIO_ADMIN,
                                     ahora_panama(), vista=request.form.get('vista'))
    except profesionales.AsignacionInvalida as e:
        if e.codigo == 'precio_invalido':
            return _ficha_cita(cita_id, error=str(e), codigo=400)
        return redirect(url_for('admin_cita', cita_id=cita_id, aviso_asig=e.codigo) + '#asignacion')
    if request.form.get('volver') == 'ficha':
        return redirect(url_for('admin_cita', cita_id=cita_id, ok_asig='precio') + '#asignacion')
    return redirect(url_for('admin_historial', estado=request.form.get('estado', '')) +
                    f'#cita-{cita_id}')


@app.route('/admin/confirmar/<int:cita_id>', methods=['POST'])
@admin_requerido
def confirmar_cita(cita_id):
    db = get_db()
    cambiado, antes = reservas.cambiar_estado(db, cita_id, 'confirmada')
    if cambiado:
        _avisar_cliente('confirmada', antes, cita_id)
    return redirect(url_for('admin'))

@app.route('/admin/rechazar/<int:cita_id>', methods=['POST'])
@admin_requerido
def rechazar_cita(cita_id):
    db = get_db()
    # Un solo intento, condicionado al estado exacto leído: si otra operación cambió la cita
    # primero (p. ej. la confirmó), el rechazo no se aplica y no se envía nada.
    try:
        cambiado, antes = _cerrar_cita(db, cita_id, 'rechazada')
    except profesionales.AsignacionInvalida as e:
        return redirect(url_for('admin_cita', cita_id=cita_id, aviso_asig=e.codigo) + '#asignacion')
    if cambiado:                                   # se notifica solo tras el éxito, una vez
        _avisar_cliente('rechazada', antes, cita_id)
    return redirect(url_for('admin'))

@app.route('/admin/resena/aprobar/<int:resena_id>', methods=['POST'])
@admin_requerido
def aprobar_resena(resena_id):
    db = get_db()
    db.execute('UPDATE resenas SET aprobada=1 WHERE id=?', (resena_id,))
    db.commit()
    return redirect(url_for('admin') + '#resenas')


@app.route('/admin/resena/borrar/<int:resena_id>', methods=['POST'])
@admin_requerido
def borrar_resena(resena_id):
    db = get_db()
    db.execute('DELETE FROM resenas WHERE id=?', (resena_id,))
    db.commit()
    return redirect(url_for('admin') + '#resenas')


@app.route('/admin/horario', methods=['POST'])
@admin_requerido
def guardar_horario():
    db = get_db()
    for dia in DIAS_SEMANA:
        activo      = 1 if request.form.get(f'activo_{dia}') else 0
        hora_inicio = reservas.normalizar_hora(request.form.get(f'inicio_{dia}', '08:00'))
        hora_fin    = reservas.normalizar_hora(request.form.get(f'fin_{dia}',    '18:00'))
        if not hora_inicio or not hora_fin:
            continue                        # valor ilegible: se conserva el horario guardado
        db.execute(
            'UPDATE horario SET activo=?, hora_inicio=?, hora_fin=? WHERE dia=?',
            (activo, hora_inicio, hora_fin, dia))
    db.commit()
    return redirect(url_for('admin') + '#horario')


# ── Registro de clientes (CRM) ────────────────────────────────

def _preferido(valor):
    """Profesional elegido por el cliente o el administrador (solo con agenda múltiple). Vacío = primera opción."""
    return int(valor) if str(valor or '').isdigit() else None


def _crear_cita_admin(db, f, origen, validar, historico=False, permite_excepcion=False):
    """Crea una cita desde el panel o la API: bloqueo del día → validar(db) → cliente + cita,
    en UNA transacción (reservas.reservar). Lanza reservas.FranjaNoDisponible.
    O4: con agenda múltiple valida por persona y retiene la primera opción disponible (salvo registros históricos)."""
    datos = dict(f)

    def escribir(db):
        datos['fecha'] = reservas.normalizar_fecha(datos.get('fecha'))
        datos['hora'] = reservas.normalizar_hora(datos.get('hora')) if datos.get('hora') else reservas.SIN_HORA
        return _escribir_cita_admin(db, datos, origen, permite_excepcion)
    if historico or not reservas.normalizar_hora(f.get('hora') or ''):
        return reservas.reservar(db, f.get('fecha'), validar, escribir)
    return agenda.reservar_cita(db, f.get('fecha'), f.get('hora'), f.get('servicio') or crm.SERVICIOS[0][0],
                                f.get('zona_id'), ahora_panama(), validar, escribir,
                                preferido=_preferido(f.get('profesional')), usuario=USUARIO_ADMIN)


def _beneficio_admin(db, f, servicio, cupon, permite_excepcion):
    """Revisión 0018 · A: el panel y la API validan la Tarjeta Nómada igual que la web. Solo el panel puede
    registrar una EXCEPCIÓN explícita (casilla + motivo), que queda auditada en beneficio_excepciones (0019).
    Devuelve None o (código, motivo) de la excepción. Beneficio no válido sin excepción → FranjaNoDisponible."""
    if crm.codigo_cupon(cupon) != 'TARJETA':
        return None
    try:
        crm.validar_cupon(db, f.get('telefono', ''), servicio, cupon, ahora_panama().date().isoformat())
        return None
    except crm.CuponInvalido as e:
        if not (permite_excepcion and f.get('excepcion_beneficio') and operacion.excepciones_disponibles(db)):
            raise reservas.FranjaNoDisponible(e.codigo)
        motivo = (f.get('excepcion_motivo') or '').strip()[:300]
        if not motivo:
            raise reservas.FranjaNoDisponible('excepcion_sin_motivo')
        return e.codigo, motivo


def _escribir_cita_admin(db, f, origen, permite_excepcion=False):
    servicio_b = f.get('servicio') or crm.SERVICIOS[0][0]
    excepcion = _beneficio_admin(db, f, servicio_b, (f.get('cupon') or '').strip().upper()[:30], permite_excepcion)
    tel = crm.guardar_cliente(db, f.get('telefono', ''), f.get('nombre', '').strip(),
                              f.get('email', '').strip(),
                              referido_por=f.get('referido_por', ''), canal=crm.normalizar_canal(f.get('canal_adquisicion')))
    servicio = f.get('servicio') or crm.SERVICIOS[0][0]
    cupon = (f.get('cupon') or '').strip().upper()[:30]
    try:
        precio = float(str(f.get('precio', '')).replace(',', '.'))
    except ValueError:
        precio = crm.precio_con_cupon(servicio, cupon)
    estado = f.get('estado') or 'confirmada'
    cur = db.execute(
        'INSERT INTO citas (nombre,email,telefono,servicio,fecha,hora,notas,direccion,precio,estado,'
        'origen,cupon,referido_por,tel) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (f.get('nombre', '').strip() or 'Cliente', f.get('email', '').strip(),
         f.get('telefono', '').strip(), servicio, f.get('fecha'), f.get('hora') or reservas.SIN_HORA,
         f.get('notas', '').strip(), f.get('direccion', '').strip(), precio, estado,
         origen, cupon, crm.normalizar_tel(f.get('referido_por', '')), tel))
    logistica.copiar_en_cita(db, cur.lastrowid, servicio, f.get('zona_id'))               # O3 (con 0011)
    if excepcion:
        operacion.registrar_excepcion_beneficio(db, cur.lastrowid, cupon, excepcion[0], excepcion[1], USUARIO_ADMIN,
                                                ahora_panama())
    return cur.lastrowid, tel


@app.route('/admin/nueva-cita', methods=['GET', 'POST'])
@admin_requerido
def admin_nueva_cita():
    db = get_db()
    hoy = hoy_panama().isoformat()
    if request.method == 'POST':
        f = request.form.to_dict()
        if not crm.normalizar_tel(f.get('telefono')) or not f.get('fecha'):
            return render_template('admin_nueva_cita.html', error='Falta el teléfono o la fecha.',
                                   f=f, servicios=crm.SERVICIOS, cupones=crm.CUPONES, hoy=hoy, excepciones=operacion.excepciones_disponibles(db), ok=None,
                                   canales=crm.CANALES_FORMULARIO, pedir_canal=crm.soporta_canal(db))
        historico = bool(f.get('realizada'))   # operación explícita: registrar un corte ya hecho
        hora = (f.get('hora') or '').strip()
        ahora = ahora_panama()

        def validar(db):
            if historico:
                # Nunca en el futuro (ni siquiera sin hora); fuera de horario sí se permite
                problema = reservas.validar_historico(f['fecha'], hora, ahora)
                if not problema and reservas.normalizar_hora(hora) not in (None, reservas.SIN_HORA):
                    problema = reservas.validar_franja(db, f['fecha'], hora, ahora,
                                                       permitir_pasado=True, ignorar_horario=True)
                return problema
            if not hora:
                return 'hora_invalida'
            return reservas.validar_franja(db, f['fecha'], hora, ahora)

        datos = dict(f, estado='completada' if historico else 'confirmada', hora=hora)
        try:
            _, tel = _crear_cita_admin(db, datos, f.get('origen') or 'whatsapp', validar, historico=historico,
                                       permite_excepcion=True)
        except reservas.FranjaNoDisponible as e:
            return render_template('admin_nueva_cita.html', error=reservas.MENSAJES[e.motivo],
                                   f=f, servicios=crm.SERVICIOS, cupones=crm.CUPONES, hoy=hoy, excepciones=operacion.excepciones_disponibles(db), ok=None,
                                   canales=crm.CANALES_FORMULARIO, pedir_canal=crm.soporta_canal(db))
        if f.get('seguir'):
            return redirect(url_for('admin_nueva_cita', ok=1))
        return redirect(url_for('admin_cliente', tel=tel, ok=1))
    f = {'fecha': hoy, 'origen': 'whatsapp'}
    # Integral · N3 · «Repetir servicio»: precarga servicio, zona y profesional (nada se reserva solo)
    for k in ('servicio', 'zona_id', 'profesional'):
        if request.args.get(k):
            f[k] = request.args[k]
    tel = request.args.get('tel', '')
    if tel:
        cl = db.execute('SELECT * FROM clientes WHERE tel=?', (crm.normalizar_tel(tel),)).fetchone()
        if cl:
            f.update(telefono=crm.tel_bonito(cl['tel']), nombre=cl['nombre'],
                     direccion=crm.direccion_ofrecida(db, cl['tel']), email=cl['email'])
    return render_template('admin_nueva_cita.html', error=None, f=f, ok=request.args.get('ok'),
                           servicios=crm.SERVICIOS, cupones=crm.CUPONES, hoy=hoy, excepciones=operacion.excepciones_disponibles(db),
                           canales=crm.CANALES_FORMULARIO, pedir_canal=crm.soporta_canal(db))


@app.route('/admin/api/cliente')
@admin_requerido
def admin_api_cliente():
    """Autocompletar por teléfono en el formulario de nueva cita."""
    db = get_db()
    tel = crm.normalizar_tel(request.args.get('tel', ''))
    if len(tel) < 10:
        return jsonify({})
    lista, _ = crm.resumen_clientes(db, hoy_panama())
    cl = next((c for c in lista if c['tel'] == tel), None)
    if not cl:
        return jsonify({'nuevo': True})
    return jsonify({'nombre': cl['nombre'], 'direccion': crm.direccion_ofrecida(db, tel), 'email': cl['email'],
                    'cortes': cl['cortes'], 'sellos': cl['sellos'],
                    'proximo_gratis': cl['proximo_gratis'], 'cumple_mes': cl['cumple_mes']})


@app.route('/admin/cita/<int:cita_id>/completar', methods=['POST'])
@admin_requerido
def completar_cita(cita_id):
    db = get_db()
    try:
        precio = max(0.0, float(request.form.get('precio', '').replace(',', '.')))
    except ValueError:
        precio = None
    # 02A/02A.1 · cita delegada: resolver la propuesta abierta e identificar al responsable; validación,
    # transición e invalidación de propuestas en una sola transacción.
    try:
        _cerrar_cita(db, cita_id, 'completada', precio=precio, ahora_estado=ahora_panama())
    except profesionales.AsignacionInvalida as e:
        return redirect(url_for('admin_cita', cita_id=cita_id, aviso_asig=e.codigo) + '#asignacion')
    return redirect(_volver(url_for('admin') + '#por-cerrar'))

@app.route('/admin/cita/<int:cita_id>/no-asistio', methods=['POST'])
@admin_requerido
def no_asistio_cita(cita_id):
    db = get_db()
    try:
        _cerrar_cita(db, cita_id, 'no_asistio', ahora_estado=ahora_panama())
    except profesionales.AsignacionInvalida as e:
        return redirect(url_for('admin_cita', cita_id=cita_id, aviso_asig=e.codigo) + '#asignacion')
    return redirect(_volver(url_for('admin') + '#por-cerrar'))


def _cerrar_cita(db, cita_id, nuevo, **kw):
    """02A.1 · transición + invalidación de propuestas atómicas (con el piloto activo). Cualquier error
    revierte TODO y se presenta como «cierre_fallido» (o el motivo de validación): no se notifica nada."""
    try:
        return profesionales.cerrar_cita(db, cita_id, nuevo, usuario=USUARIO_ADMIN, ahora=ahora_panama(), **kw)
    except profesionales.AsignacionInvalida:
        raise
    except Exception:
        app.logger.exception('Cita #%s: el cierre «%s» falló y se revirtió', cita_id, nuevo)
        raise profesionales.AsignacionInvalida('cierre_fallido')

@app.route('/admin/cita/<int:cita_id>/acreditar', methods=['POST'])
@admin_requerido
def admin_acreditar_visita(cita_id):
    """UX-05.1 · revisión humana de una visita completada sin constancia de cierre."""
    db, f = get_db(), request.form
    if not recurrencia.activo(db):
        abort(404)
    try:
        recurrencia.acreditar(db, cita_id, _entero(f.get('profesional_id')) or 0, f.get('motivo'), USUARIO_ADMIN, ahora_panama())
    except recurrencia.RecurrenciaInvalida as e:
        return redirect(url_for('admin_cita', cita_id=cita_id, aviso_visita=e.codigo) + '#visita')
    return redirect(url_for('admin_cita', cita_id=cita_id) + '#visita')


def _volver(defecto):
    v = request.form.get('volver', '')
    return v if v.startswith('/admin') else defecto


@app.route('/admin/clientes')
@admin_requerido
def admin_clientes():
    db = get_db()
    lista, totales = crm.resumen_clientes(db, hoy_panama())
    # 01D · «Por recuperar» = seguimiento.evaluar (la regla única); crm.recuperar ya no se muestra
    elegibles = {f['tel'] for f in seguimiento.cola(db, ahora_panama())}
    for c in lista:
        c['recuperar'] = c['tel'] in elegibles
    totales['recuperar'] = len(elegibles & {c['tel'] for c in lista})
    filtro = request.args.get('f', '')
    if filtro == 'recuperar':
        lista = [c for c in lista if c['recuperar']]
    elif filtro == 'gratis':
        lista = [c for c in lista if c['proximo_gratis']]
    elif filtro == 'beneficio':                      # disponible o a un sello de obtenerlo
        lista = [c for c in lista if crm.cerca_de_beneficio(c)]
    elif filtro == 'cumple':
        lista = [c for c in lista if c['cumple_mes']]
    return render_template('admin_clientes.html', clientes=lista, t=totales, filtro=filtro,
                           sellos_meta=crm.SELLOS_PARA_GRATIS)


@app.route('/admin/cliente/<tel>', methods=['GET', 'POST'])
@admin_requerido
def admin_cliente(tel):
    db = get_db()
    tel = crm.normalizar_tel(tel)
    if request.method == 'POST':
        db.execute('UPDATE clientes SET nombre=?, email=?, cumple=?, notas=?, referido_por=? '
                   'WHERE tel=?',
                   (request.form.get('nombre', '').strip(), request.form.get('email', '').strip(),
                    request.form.get('cumple', '').strip()[:5],
                    request.form.get('notas', '').strip(),
                    crm.normalizar_tel(request.form.get('referido_por', '')), tel))
        crm.fijar_direccion_perfil(db, tel, request.form.get('direccion', ''), request.form.get('direccion_autorizada'),
                                   USUARIO_ADMIN, ahora_panama())
        db.commit()
        return redirect(url_for('admin_cliente', tel=tel, guardado=1))
    lista, _ = crm.resumen_clientes(db, hoy_panama())
    cl = next((c for c in lista if c['tel'] == tel), None)
    if not cl:
        return redirect(url_for('admin_clientes'))
    nombres = {c['tel']: c['nombre'] for c in lista}
    referidos = [c for c in lista if c['referido_por'] == tel]
    alertas = {c['id']: crm.alerta_cupon(db, c) for c in cl['citas'] if c['cupon']}
    return render_template('admin_cliente.html', c=cl, dir_ofrecida=crm.direccion_ofrecida(db, tel), nombres=nombres, referidos=referidos,
                           seg=seguimiento.ficha(db, tel, ahora_panama()), seg_ok=seguimiento.disponible(db),
                           seg_revisar=_vinculos_a_revisar(db, tel),
                           seg_hist=seguimiento.historial(db, tel), S=seguimiento,
                           ultima_prof=profesionales.ultima_visita(db, tel) if profesionales.activo(db) else None,
                           aviso=_aviso(request.args.get('aviso')),
                           manana=(hoy_panama() + timedelta(days=1)).isoformat(),
                           alertas=alertas, hoy=hoy_panama().isoformat(),
                           sellos_meta=crm.SELLOS_PARA_GRATIS, cupones=crm.CUPONES,
                           guardado=request.args.get('guardado'), ok=request.args.get('ok'),
                           fid=_contexto_fidelizacion(db, tel))


def _contexto_fidelizacion(db, tel):
    """Integral · N3 · preferencias, Tarjeta Nómada por visita y «Repetir servicio» (preferencias: con 0015)."""
    hoy = hoy_panama()
    return dict(tarjeta=fidelizacion.tarjeta(db, tel, hoy), repetir=fidelizacion.repetir(db, tel, hoy),
                disponible=fidelizacion.disponible(db), pref=fidelizacion.preferencias(db, tel),
                profs=[p for p in profesionales.listar(db) if p['estado'] == 'habilitado'] if profesionales.activo(db) else [],
                zonas=agenda.zonas(db), catalogo=profesionales.CATALOGO,
                no_contactar=tel in fidelizacion.no_contactar(db))


@app.route('/admin/cliente/<tel>/preferencias', methods=['POST'])
@admin_requerido
def admin_cliente_preferencias(tel):
    db, f = get_db(), request.form
    try:
        fidelizacion.guardar_preferencias(db, tel, USUARIO_ADMIN, ahora_panama(), f.get('profesional_id'),
                                          f.get('servicio'), f.get('zona_id'))
    except fidelizacion.FidelizacionInvalida as e:
        return redirect(url_for('admin_cliente', tel=crm.normalizar_tel(tel), aviso_fid=e.codigo) + '#fidelizacion')
    return redirect(url_for('admin_cliente', tel=crm.normalizar_tel(tel), ok='preferencias') + '#fidelizacion')


@app.route('/m/paso', methods=['POST'])
def contar_paso_embudo():
    """Integral · N3 · contador AGREGADO por día (visita / inicio de reserva): sin cookies, sin IP, sin datos
    personales. Solo si la migración 0015 está aplicada y ANALITICA_PUBLICA no está apagada."""
    db = get_db()
    if config.ANALITICA_PUBLICA and fidelizacion.disponible(db):
        try:
            fidelizacion.contar_paso(db, request.form.get('paso', ''), hoy_panama())
        except fidelizacion.FidelizacionInvalida:
            return '', 400
    return '', 204


# ── Administración de la web nueva ──

@app.route('/admin/plataforma', methods=['GET', 'POST'])
@admin_requerido
def admin_plataforma():
    """Copia, actualización de la base y encendido de la web nueva. Cada petición trabaja unos segundos."""
    db, error, seguir = get_db(), None, False
    if request.method == 'POST':
        accion = request.form.get('accion')
        try:
            if accion == 'descargar':
                return Response(plataforma.descargar(db), mimetype='application/gzip', headers={
                    'Content-Disposition': f"attachment; filename=nomadcuts-copia-{ahora_panama().strftime('%Y-%m-%d-%H%M')}.json.gz",
                    'Cache-Control': 'no-store'})
            if accion == 'avanzar':
                seguir = bool(plataforma.avanzar(db, ahora_panama()))
            elif accion in ('encender', 'apagar'):
                plataforma.encender(db, accion == 'encender')
        except Exception as e:                          # se muestra el tipo, nunca datos; lo hecho queda y se puede repetir
            db.rollback()
            print(f'[plataforma] {type(e).__name__}: {e}')
            error, seguir = f'{type(e).__name__} · {str(e)[:120]}' if isinstance(e, RuntimeError) else type(e).__name__, False
        if not error and not seguir:
            return redirect(url_for('admin_plataforma'))
    resp = app.make_response(render_template('admin_plataforma.html', copia=plataforma.copia(db), faltan=plataforma.pendientes(db),
                                             encendida=plataforma.lista(db), error=error, seguir=seguir))
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/admin/web', methods=['GET', 'POST'])
@admin_requerido
def admin_web():
    db = get_db()
    if not web.disponible(db):
        return render_template('admin_web.html', sin_migracion=True, activa=False)
    ahora = ahora_panama()
    if request.method == 'POST':
        f, accion = request.form, request.form.get('accion')
        try:
            pid = int(f.get('profesional_id') or 0)
            if accion == 'perfil':
                web.guardar_perfil(db, pid, f.get('slug'), f.get('nombre_publico'), f.get('descripcion'),
                                   f.get('especialidades'), f.get('autoriza') == '1', USUARIO_ADMIN, ahora)
            elif accion in ('aprobar', 'retirar'):
                web.revisar_perfil(db, pid, 'aprobado' if accion == 'aprobar' else 'retirado', USUARIO_ADMIN, ahora)
            elif accion == 'subir':
                archivo = request.files.get('imagen')
                web.subir_imagen(db, pid, archivo.filename if archivo else '', archivo.read() if archivo else b'',
                                 f.get('descripcion'), USUARIO_ADMIN, ahora)
            elif accion == 'autorizar':
                web.autorizar_imagen(db, int(f.get('imagen_id') or 0), f.get('autoriza_profesional') == '1',
                                     f.get('aparece_cliente') == '1', f.get('autoriza_cliente') == '1',
                                     f.get('nota'), USUARIO_ADMIN, ahora)
            elif accion == 'nivel':
                niveles.fijar(db, pid, f.get('nivel'), USUARIO_ADMIN, ahora)
            elif accion == 'foto_perfil':
                web.elegir_foto(db, int(f.get('imagen_id') or 0), USUARIO_ADMIN, ahora)
            elif accion in ('publicar', 'retirar_imagen'):
                web.revisar_imagen(db, int(f.get('imagen_id') or 0),
                                   'publicada' if accion == 'publicar' else 'retirada', USUARIO_ADMIN, ahora)
            else:
                abort(400)
        except web.WebInvalida as e:
            return redirect(url_for('admin_web', aviso=e.codigo))
        except ValueError:
            return redirect(url_for('admin_web', aviso='no_existe'))
        return redirect(url_for('admin_web', ok=accion))
    import profesionales as PR
    return render_template('admin_web.html', sin_migracion=False, activa=web.activa(db), perfiles=web.perfiles(db),
                           imagenes=web.imagenes(db), fotos=web.fotos_perfil(db), con_niveles=niveles.activo(db), niveles_de=niveles.todos(db), profs=PR.listar(db) if PR.disponible(db) else [],
                           ok=request.args.get('ok'), aviso=web.MENSAJES.get(request.args.get('aviso')))


@app.route('/admin/solicitudes', methods=['GET', 'POST'])
@admin_requerido
def admin_solicitudes():
    db = get_db()
    if not postulaciones.disponible(db):
        abort(404)
    if request.method == 'POST':
        f = request.form
        try:
            sid = int(f.get('solicitud_id') or 0)
            if f.get('accion') == 'aprobar':
                postulaciones.aprobar(db, sid, {int(x) for x in f.getlist('fotos')}, f.get('nota'), USUARIO_ADMIN, ahora_panama())
            elif f.get('accion') == 'publicar':
                postulaciones.publicar(db, sid, {int(x) for x in f.getlist('fotos')}, f.get('verificado') == '1', f.get('abrir') == '1',
                                       f.get('nota'), USUARIO_ADMIN, ahora_panama())
            elif f.get('accion') == 'rechazar':
                postulaciones.rechazar(db, sid, f.get('confirmo') == '1', f.get('nota'), USUARIO_ADMIN, ahora_panama())
            else:
                abort(400)
        except ValueError:
            return redirect(url_for('admin_solicitudes', aviso='no_existe'))
        except postulaciones.PostulacionInvalida as e:
            return redirect(url_for('admin_solicitudes', aviso=e.codigo))
        return redirect(url_for('admin_solicitudes', ok=f.get('accion')) + f'#s{sid}')
    return render_template('admin_solicitudes.html', lista=postulaciones.listar(db), P=postulaciones, tel=crm.tel_bonito,
                           ok=request.args.get('ok'), aviso=postulaciones.MENSAJES.get(request.args.get('aviso')))


@app.route('/admin/solicitudes/foto/<int:img_id>')
@admin_requerido
def admin_solicitud_foto(img_id):
    r = postulaciones.foto(get_db(), img_id)
    if not r:
        abort(404)
    resp = send_file(r[0], mimetype=r[1])
    resp.headers['X-Content-Type-Options'], resp.headers['Cache-Control'] = 'nosniff', 'private, no-store'
    return resp


@app.route('/admin/web/foto/<int:img_id>')
@admin_requerido
def admin_web_foto(img_id):
    """Vista previa del portafolio en el panel, también antes de publicar."""
    f = next((i for i in web.imagenes(get_db()) if i['id'] == img_id), None)
    ruta = f and web.ruta_foto(get_db(), f['archivo'])
    if not ruta:
        abort(404)
    resp = send_file(ruta, mimetype=web.EXTENSIONES[os.path.splitext(ruta)[1].lower()])
    resp.headers['X-Content-Type-Options'], resp.headers['Cache-Control'] = 'nosniff', 'private, no-store'
    return resp


@app.route('/admin/avisos', methods=['GET', 'POST'])
@admin_requerido
def admin_avisos():
    db = get_db()
    if request.method == 'POST':
        if request.form.get('accion') == 'ciclo':                      # UX-04: una vuelta del ciclo automático
            r = automatizacion.ejecutar(db, ahora_panama())
            return redirect(url_for('admin_avisos', **({} if r is None else {'nuevos': sum(r.values())})))
        avisos_cola.entregar_simulados(db, ahora_panama())
        return redirect(url_for('admin_avisos', ok=1))
    return render_template('admin_avisos.html', filas=avisos_cola.bandeja(db), disponible=avisos_cola.disponible(db),
                           automatica=automatizacion.activa(db), nuevos=_entero(request.args.get('nuevos')),
                           ok=request.args.get('ok'))


@app.route('/admin/tablero')
@admin_requerido
def admin_tablero_integral():
    """Integral · N3 · indicadores con su fórmula, embudo y candidatos a «Repetir servicio» (sin «No contactar»)."""
    db = get_db()
    ahora = ahora_panama()
    return render_template('admin_tablero.html', t=fidelizacion.tablero(db, ahora),
                           candidatos=fidelizacion.candidatos_repetir(db, ahora.date()), crm=crm)


# ── Seguimiento (fase 01D): cola de recuperación, WhatsApp manual e historial ──
# Nada se envía desde el servidor: el borrador se abre (o no) en WhatsApp por decisión del
# administrador y solo «Ya envié el mensaje» registra el contacto.

def _aviso(codigo):
    """Solo textos conocidos (nunca se refleja lo que llega en la URL)."""
    propios = {'ok': '✓ Guardado.', 'enviado': '✓ Contacto registrado. El cliente sale de la cola hasta su próxima visita.',
               'repetido': 'Ese contacto ya estaba registrado; no se duplicó.'}
    return propios.get(codigo) or seguimiento.MENSAJES.get(codigo) or seguimiento.MOTIVOS.get(codigo) or ''


def _vinculos_a_revisar(db, tel):
    """{id de contacto: motivo} de los vínculos manuales que perdieron validez (solo lectura)."""
    if not seguimiento.disponible(db):
        return {}
    r = seguimiento.resultados(db, ahora_panama(), config.SEGUIMIENTO_VENTANA_DIAS)
    return {d['id']: d['revisar_vinculo'] for d in r['detalle'] if d['revisar_vinculo'] and d['tel'] == tel}


def _volver_seg(defecto):
    v = request.form.get('volver', '')
    return v if v.startswith('/admin') and not v.startswith('//') else defecto


def _post_seg(operacion, defecto):
    db = get_db()
    destino = _volver_seg(defecto)
    sep = '&' if '?' in destino else '?'
    try:
        operacion(db)
    except seguimiento.SeguimientoInvalido as e:
        return redirect(f'{destino}{sep}aviso={e.codigo}')
    return redirect(f'{destino}{sep}aviso=ok')


@app.route('/admin/seguimiento')
@admin_requerido
def admin_seguimiento():
    db = get_db()
    ahora = ahora_panama()
    datos = seguimiento.cargar(db)
    return render_template('admin_seguimiento.html', lista=seguimiento.cola(db, ahora, datos),
                           disponible=datos['migracion'], recientes=seguimiento.recientes(db, ahora),
                           umbral=seguimiento.UMBRAL_DIAS, S=seguimiento, aviso=_aviso(request.args.get('aviso')),
                           hoy=ahora.date())


@app.route('/admin/seguimiento/<tel>/preparar')
@admin_requerido
def preparar_seguimiento(tel):
    db = get_db()
    f = seguimiento.ficha(db, tel, ahora_panama())        # revalida antes de preparar
    if f is None:
        abort(404)
    if f['estado'] != 'elegible':
        return redirect(url_for('admin_cliente', tel=f['tel'], aviso=f['motivo']) + '#seguimiento')
    texto = seguimiento.borrador(f['nombre'], f['servicio'])
    # 01D.1 · sin enlace directo: «Abrir WhatsApp» consulta /verificar justo antes de salir. El texto
    # solo va en la URL externa de WhatsApp, nunca en URLs internas, y no se guarda.
    return render_template('admin_seguimiento_preparar.html', f=f, texto=texto, S=seguimiento,
                           verificar=url_for('verificar_seguimiento', tel=f['tel'], ciclo=f['ultima_visita'] or ''),
                           clave=pagos.nueva_clave(),
                           disponible=seguimiento.disponible(db), aviso=_aviso(request.args.get('aviso')))


@app.route('/admin/seguimiento/<tel>/verificar')
@admin_requerido
def verificar_seguimiento(tel):
    """Solo lectura: ¿se puede abrir WhatsApp ahora? (otra pestaña pudo marcar «No contactar»,
    posponer, registrar el envío o crear una cita). No registra ningún contacto."""
    r = seguimiento.verificar_apertura(get_db(), tel, request.args.get('ciclo', ''), ahora_panama())
    resp = jsonify(r)
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/admin/seguimiento/<tel>/enviado', methods=['POST'])
@admin_requerido
def seguimiento_enviado(tel):
    db = get_db()
    tel = crm.normalizar_tel(tel)
    try:
        _, nuevo = seguimiento.registrar_envio(db, tel, request.form.get('ciclo', ''), request.form.get('clave', ''),
                                               USUARIO_ADMIN, ahora_panama())
    except seguimiento.SeguimientoInvalido as e:
        if e.codigo == 'sin_autorizacion':
            return redirect(url_for('preparar_seguimiento', tel=tel, aviso=e.codigo))
        return redirect(url_for('admin_cliente', tel=tel, aviso=e.codigo) + '#seguimiento')
    return redirect(url_for('admin_seguimiento', aviso='enviado' if nuevo else 'repetido'))


@app.route('/admin/seguimiento/<tel>/preferencia', methods=['POST'])
@admin_requerido
def seguimiento_preferencia(tel):
    return _post_seg(lambda db: seguimiento.fijar_autorizacion(
        db, tel, request.form.get('valor', ''), USUARIO_ADMIN, ahora_panama(), request.form.get('motivo', '')),
        url_for('admin_cliente', tel=crm.normalizar_tel(tel)))


@app.route('/admin/seguimiento/<tel>/posponer', methods=['POST'])
@admin_requerido
def seguimiento_posponer(tel):
    if request.form.get('quitar'):
        op = lambda db: seguimiento.quitar_posposicion(db, tel, USUARIO_ADMIN, ahora_panama())
    else:
        op = lambda db: seguimiento.posponer(db, tel, request.form.get('hasta', ''), USUARIO_ADMIN, ahora_panama())
    return _post_seg(op, url_for('admin_cliente', tel=crm.normalizar_tel(tel)))


@app.route('/admin/seguimiento/contacto/<int:sid>/<any(anular, respuesta, vincular, desvincular):accion>',
           methods=['POST'])
@admin_requerido
def seguimiento_contacto(sid, accion):
    f = request.form
    ops = {
        'anular': lambda db: seguimiento.anular_envio(db, sid, f.get('motivo', ''), USUARIO_ADMIN, ahora_panama()),
        'respuesta': lambda db: seguimiento.registrar_respuesta(db, sid, USUARIO_ADMIN, ahora_panama()),
        'vincular': lambda db: seguimiento.vincular_cita(
            db, sid, int(f.get('cita_id')) if (f.get('cita_id') or '').isdigit() else 0, f.get('motivo', ''),
            USUARIO_ADMIN, ahora_panama(), config.SEGUIMIENTO_VENTANA_DIAS),
        'desvincular': lambda db: seguimiento.desvincular_cita(db, sid, f.get('motivo', ''), USUARIO_ADMIN,
                                                               ahora_panama()),
    }
    return _post_seg(ops[accion], url_for('admin_seguimiento'))


@app.route('/admin/seguimiento/resultados')
@admin_requerido
def admin_seguimiento_resultados():
    db = get_db()
    ahora = ahora_panama()
    desde = reservas.normalizar_fecha(request.args.get('desde'))
    hasta = reservas.normalizar_fecha(request.args.get('hasta'))
    d = date.fromisoformat(desde) if desde else None
    h = date.fromisoformat(hasta) if hasta else None
    error = ''
    if (request.args.get('desde') and not d) or (request.args.get('hasta') and not h) or (d and h and d > h):
        error, d, h = 'Rango de fechas inválido: se muestran todos los contactos.', None, None
    disponible = seguimiento.disponible(db)
    r = seguimiento.resultados(db, ahora, config.SEGUIMIENTO_VENTANA_DIAS, d, h) if disponible else None
    return render_template('admin_seguimiento_resultados.html', r=r, disponible=disponible, desde=d, hasta=h,
                           error=error, S=seguimiento)


# ── 02A · Profesionales y asignación de citas ──────────────────

def _form_prof():
    f = request.form
    return {'nombre': f.get('nombre'), 'rol': f.get('rol'), 'especialidad': f.get('especialidad'),
            'servicios': f.getlist('servicios'), 'zonas': f.get('zonas'), 'contacto': f.get('contacto')}


@app.route('/admin/profesionales', methods=['GET', 'POST'])
@admin_requerido
def admin_profesionales():
    db = get_db()
    activo, error, form = profesionales.activo(db), None, {}
    aviso = profesionales.MENSAJES.get(request.args.get('aviso', ''))
    if request.method == 'POST' and not activo:
        error = profesionales.MENSAJES['piloto_inactivo' if profesionales.disponible(db) else 'sin_migracion']
    elif request.method == 'POST':
        form = _form_prof()
        try:
            pid = profesionales.crear(db, form, USUARIO_ADMIN, ahora_panama())
            return redirect(url_for('admin_profesional', pid=pid, ok='alta'))
        except profesionales.AsignacionInvalida as e:
            error = str(e)
    return render_template('admin_profesionales.html', activo=activo, solicitudes=postulaciones.pendientes(db),
                           con_solicitudes=postulaciones.disponible(db), P=profesionales, db=db,
                           lista=profesionales.listar(db), error=error or aviso, f=form,
                           t=profesionales.titular(db) if activo else None), (409 if error and not activo else 400 if error else 200)


@app.route('/admin/profesionales/<int:pid>')
@admin_requerido
def admin_profesional(pid):
    db = get_db()
    if not profesionales.activo(db):
        return redirect(url_for('admin_profesionales', aviso=request.args.get('aviso')))
    p = profesionales.obtener(db, pid)
    if p is None:
        abort(404)
    hoy = hoy_panama()
    return _render_profesional(db, p, hoy)


def _contexto_disponibilidad(db, pid):
    """Integral · O3 · horario semanal, excepciones, cobertura y citas afectadas (solo con la migración 0011)."""
    if not agenda.logistica(db):
        return None
    semana = {d: [] for d in range(7)}
    for fr in logistica.semana(db, pid):
        semana[fr['dia']].append(fr)
    return dict(semana=semana, excepciones=logistica.excepciones(db, pid), zonas=agenda.zonas(db),
                cobertura=agenda.zonas_de(db, pid), afectadas=agenda.citas_afectadas(db, pid, ahora_panama()),
                DIAS=logistica.DIAS, TIPOS=logistica.TIPOS_EXCEPCION,
                aviso=logistica.MENSAJES.get(request.args.get('aviso_lg', '')))


def _render_profesional(db, p, hoy, enlace_invitacion=None, codigo=200):
    pid = p['id']
    afectadas = [c for c in profesionales.tablero(db, ahora_panama(), profesional=pid)['listas']['revisar']]
    aviso_cod = request.args.get('aviso', '')
    r = app.make_response((render_template(
        'admin_profesional.html', p=p, P=profesionales, rev=profesionales.ultima_revision(db, pid),
        hist=profesionales.historial_prof(db, pid), afectadas=afectadas, hoy=hoy,
        portal_activo=portal.activo(db), cuenta=portal.cuenta_de_prof(db, pid), enlace_invitacion=enlace_invitacion,
        sin_terceros=bool(enlace_invitacion),                # 02B.1: sin analítica ni scripts externos
        aviso=profesionales.MENSAJES.get(aviso_cod) or portal.MENSAJES.get(aviso_cod), ok=request.args.get('ok'),
        disp=_contexto_disponibilidad(db, pid),
        calidad=operacion.calidad(db, pid, hoy) if operacion.disponible(db) else False, OP=operacion),
        codigo))
    if enlace_invitacion:
        r.headers['Cache-Control'] = 'no-store'            # el enlace se muestra una sola vez
    return r


@app.route('/admin/profesionales/<int:pid>/portal/<any(crear, invitar, revocar):accion>', methods=['POST'])
@admin_requerido
def admin_profesional_portal(pid, accion):
    """02B · cuenta del portal: crear (con usuario), generar invitación de un solo uso, revocar acceso."""
    db, ahora = get_db(), ahora_panama()
    p = profesionales.obtener(db, pid) if profesionales.disponible(db) else None
    if p is None:
        abort(404)
    try:
        if accion == 'crear':
            portal.crear_cuenta(db, pid, request.form.get('usuario', ''), USUARIO_ADMIN, ahora)
            accion = 'invitar'                               # la cuenta nace con su primera invitación
        if accion == 'invitar':
            token = portal.nueva_invitacion(db, pid, USUARIO_ADMIN, ahora)
            enlace = url_for('portal_activar', _external=True) + '#t=' + token     # el token no viaja en la URL
            return _render_profesional(db, p, hoy_panama(), enlace_invitacion=enlace)
        portal.revocar(db, pid, USUARIO_ADMIN, ahora)
    except profesionales.AsignacionInvalida as e:
        return redirect(url_for('admin_profesional', pid=pid, aviso=e.codigo) + '#portal')
    return redirect(url_for('admin_profesional', pid=pid, ok='portal') + '#portal')


@app.route('/admin/profesionales/<int:pid>/<any(editar, revision, estado):accion>', methods=['POST'])
@admin_requerido
def admin_profesional_accion(pid, accion):
    db, f, ahora = get_db(), request.form, ahora_panama()
    try:
        if accion == 'editar':
            profesionales.editar(db, pid, _form_prof(), f.get('version', '0'), USUARIO_ADMIN, ahora)
        elif accion == 'revision':
            profesionales.registrar_revision(db, pid, f.get('muestra'), f.get('higiene'), f.get('puntualidad'),
                                             f.get('notas'), USUARIO_ADMIN, ahora)
        else:
            profesionales.cambiar_estado_prof(db, pid, f.get('nuevo'), f.get('version', '0'), USUARIO_ADMIN, ahora,
                                              f.get('motivo', ''))
    except profesionales.AsignacionInvalida as e:
        return redirect(url_for('admin_profesional', pid=pid, aviso=e.codigo))
    return redirect(url_for('admin_profesional', pid=pid, ok=accion))


def _vista_formulario(db, f):
    """Huella de la ficha que vio el administrador (02B.1 / integral O1). Si el formulario la trae, siempre se
    revalida dentro de la escritura. Con el portal en uso, un formulario sin huella es de una pestaña anterior; con
    el portal apagado, las integraciones antiguas sin huella siguen funcionando (flujo manual de 02A.1)."""
    vista = f.get('vista')
    if vista is None and profesionales.portal_en_uso(db):
        vista = ''
    return vista


@app.route('/admin/cita/<int:cita_id>/asignacion/<any(asumir, proponer, reasignar, equivalencia):accion>', methods=['POST'])
@admin_requerido
def admin_cita_asignacion(cita_id, accion):
    db, f, ahora = get_db(), request.form, ahora_panama()
    vista = _vista_formulario(db, f)
    try:
        if accion == 'asumir':
            profesionales.asumir(db, cita_id, f.get('version', '0'), USUARIO_ADMIN, ahora, f.get('motivo', ''),
                                 f.get('revision_servicio', ''), vista=vista)
        elif accion == 'equivalencia':
            profesionales.validar_equivalencia(db, cita_id, f.get('revision_servicio', ''), f.get('version', '0'),
                                               USUARIO_ADMIN, ahora)
        elif accion == 'proponer':
            profesionales.proponer(db, cita_id, int(f.get('profesional') or 0), f.get('zona'), f.get('clave'),
                                   USUARIO_ADMIN, ahora, f.get('revision_servicio', ''), vista=vista)
        else:
            profesionales.asignar(db, cita_id, int(f.get('profesional') or 0), f.get('version', '0'), USUARIO_ADMIN,
                                  ahora, motivo=f.get('motivo', ''), zona_validada=bool(f.get('zona_validada')),
                                  revision_servicio=f.get('revision_servicio', ''), vista=vista)
    except profesionales.AsignacionInvalida as e:
        return redirect(url_for('admin_cita', cita_id=cita_id, aviso_asig=e.codigo) + '#asignacion')
    return redirect(url_for('admin_cita', cita_id=cita_id, ok_asig=accion) + '#asignacion')


@app.route('/admin/propuesta/<int:prop_id>/<any(aceptar, rechazar, retirar):accion>', methods=['POST'])
@admin_requerido
def admin_propuesta(prop_id, accion):
    db, f, ahora = get_db(), request.form, ahora_panama()
    fila = db.execute('SELECT cita_id FROM propuestas WHERE id=?', (prop_id,)).fetchone() \
        if profesionales.disponible(db) else None
    if fila is None:
        abort(404)
    vista = _vista_formulario(db, f)
    try:
        if accion == 'aceptar':
            profesionales.aceptar(db, prop_id, bool(f.get('zona_validada')), USUARIO_ADMIN, ahora, f.get('motivo', ''),
                                  origen='portal' if f.get('origen') == 'portal' else 'externo', vista=vista)
        elif accion == 'rechazar':
            profesionales.rechazar(db, prop_id, f.get('motivo'), f.get('detalle', ''), USUARIO_ADMIN, ahora,
                                   vista=vista)
        else:
            profesionales.retirar(db, prop_id, f.get('motivo', ''), USUARIO_ADMIN, ahora, vista=vista)
    except profesionales.AsignacionInvalida as e:
        return redirect(url_for('admin_cita', cita_id=fila[0], aviso_asig=e.codigo) + '#asignacion')
    return redirect(url_for('admin_cita', cita_id=fila[0], ok_asig=accion) + '#asignacion')


def _fecha_arg(nombre):
    try:
        return date.fromisoformat(request.args.get(nombre, ''))
    except ValueError:
        return None


@app.route('/admin/asignaciones')
@admin_requerido
def admin_asignaciones():
    db = get_db()
    if not profesionales.activo(db):
        return redirect(url_for('admin_profesionales'))
    f = request.args.get('f', 'por_asignar')
    f = f if f in profesionales.CATEGORIAS else 'por_asignar'
    try:
        prof = int(request.args.get('profesional') or 0) or None
    except ValueError:
        prof = None
    desde, hasta = _fecha_arg('desde'), _fecha_arg('hasta')
    t = profesionales.tablero(db, ahora_panama(), profesional=prof, desde=desde, hasta=hasta)
    return render_template('admin_asignaciones.html', t=t, f=f, P=profesionales, prof=prof, desde=desde, hasta=hasta,
                           lista_prof=profesionales.listar(db))


@app.route('/admin/profesionales/resumen')
@admin_requerido
def admin_profesionales_resumen():
    db = get_db()
    if not profesionales.activo(db):
        return redirect(url_for('admin_profesionales'))
    desde, hasta = _fecha_arg('desde'), _fecha_arg('hasta')
    return render_template('admin_profesionales_resumen.html', r=profesionales.resumen(db, desde, hasta),
                           P=profesionales, desde=desde, hasta=hasta)


# ── 02B · Conformidad del cliente y relevos (administrador) ───

@app.route('/admin/cita/<int:cita_id>/conformidad', methods=['POST'])
@admin_requerido
def admin_conformidad(cita_id):
    db, f = get_db(), request.form
    try:
        prop_id = int(f.get('propuesta') or 0)
        fila = db.execute('SELECT cita_id FROM propuestas WHERE id=?', (prop_id,)).fetchone() \
            if profesionales.disponible(db) else None
        if fila is None or fila[0] != cita_id:
            raise profesionales.AsignacionInvalida('formulario_obsoleto')
        portal.registrar_conformidad(db, prop_id, f.get('tipo'), f.get('nota', ''), USUARIO_ADMIN, ahora_panama(),
                                     vista=f.get('vista', ''))
    except profesionales.AsignacionInvalida as e:
        return redirect(url_for('admin_cita', cita_id=cita_id, aviso_asig=e.codigo) + '#asignacion')
    return redirect(url_for('admin_cita', cita_id=cita_id, ok_asig='conformidad') + '#asignacion')


@app.route('/admin/cita/<int:cita_id>/regularizar', methods=['POST'])
@admin_requerido
def admin_regularizar(cita_id):
    """02B.1 · cambio de condiciones tras una asignación firme: registra las condiciones actuales cuando ya hay
    reconfirmación del profesional y conformidad del cliente (o la declaración del administrador)."""
    db, f = get_db(), request.form
    try:
        profesionales.regularizar(db, cita_id, int(f.get('version') or 0), f.get('vista', ''), USUARIO_ADMIN,
                                  ahora_panama(), atestado=bool(f.get('atestado')))
    except (profesionales.AsignacionInvalida, profesionales.SinMigracion) as e:
        return redirect(url_for('admin_cita', cita_id=cita_id, aviso_asig=getattr(e, 'codigo', 'sin_migracion'))
                        + '#asignacion')
    return redirect(url_for('admin_cita', cita_id=cita_id, ok_asig='regularizar') + '#asignacion')


@app.route('/admin/relevo/<int:relevo_id>/resolver', methods=['POST'])
@admin_requerido
def admin_resolver_relevo(relevo_id):
    db = get_db()
    fila = db.execute('SELECT cita_id FROM relevo_solicitudes WHERE id=?', (relevo_id,)).fetchone() \
        if portal.disponible(db) else None
    if fila is None:
        abort(404)
    try:
        portal.resolver_relevo(db, relevo_id, request.form.get('resolucion', ''), USUARIO_ADMIN, ahora_panama())
    except profesionales.AsignacionInvalida as e:
        return redirect(url_for('admin_cita', cita_id=fila[0], aviso_asig=e.codigo) + '#asignacion')
    return redirect(url_for('admin_cita', cita_id=fila[0], ok_asig='relevo') + '#asignacion')


# ── 02B · Portal privado del profesional ──────────────────────

LIMITADOR_PORTAL = seguridad.LimitadorIntentos(
    maximo=config.LOGIN_MAX_INTENTOS, ventana=config.LOGIN_VENTANA_SEG, bloqueo=config.LOGIN_BLOQUEO_SEG)


@app.after_request
def _portal_privado(resp):
    if request.path == '/portal' or request.path.startswith('/portal/'):
        resp.headers['X-Robots-Tag'] = 'noindex, nofollow'
        resp.headers['Cache-Control'] = 'no-store'
        resp.headers['Referrer-Policy'] = 'no-referrer'
    return resp


def portal_requerido(f):
    """La identidad sale de la sesión. Cuenta revocada o reactivada (versión distinta), portal apagado o
    perfil inexistente → la sesión deja de valer en la siguiente petición, también en pestañas anteriores."""
    from functools import wraps

    @wraps(f)
    def wrapper(*args, **kwargs):
        db = get_db()
        if not portal.activo(db):
            return render_template('portal_no_disponible.html'), 404
        cuenta = portal.cuenta_de_sesion(db, session.get('portal'))
        if cuenta is None:
            session.pop('portal', None)
            return redirect(url_for('portal_entrar'))
        g.cuenta = cuenta
        return f(*args, **kwargs)
    return wrapper


def _portal_ctx(**kw):
    db = get_db()
    return dict(cuenta=g.cuenta, PO=portal, PR=profesionales, puede_responder=portal.puede_responder(db, g.cuenta),
                puede_actuar=portal.puede_actuar(db, g.cuenta), aviso=portal.mensaje(request.args.get('aviso', ''))
                if request.args.get('aviso') else None, ok=request.args.get('ok'),
                saldo_pendiente=saldos.pendiente(db, g.cuenta['profesional_id']) if saldos.activo(db) else 0,
                saldo_activo=saldos.activo(db), f=pagos.formatear, METODOS_ABONO=saldos.METODOS, **kw)


@app.route('/portal/entrar', methods=['GET', 'POST'])
def portal_entrar():
    db = get_db()
    if not portal.activo(db):
        return render_template('portal_no_disponible.html'), 404
    error = None
    if request.method == 'POST':
        ip = seguridad.ip_cliente()
        espera = LIMITADOR_PORTAL.segundos_restantes(ip)
        if espera:
            return render_template('portal_entrar.html', error=_mensaje_bloqueo(espera)), 429
        cuenta = portal.autenticar(db, request.form.get('usuario', ''), request.form.get('clave', ''), ahora_panama())
        if cuenta:
            LIMITADOR_PORTAL.exito(ip)
            session.clear()                                   # evita fijación de sesión (y cierra el panel)
            session.permanent = True
            session['portal'] = {'c': cuenta['id'], 'v': cuenta['version_sesion']}
            return redirect(url_for('portal_propuestas'))
        sid = postulaciones.autenticar(db, request.form.get('usuario', ''), request.form.get('clave', ''))
        if sid:                                                  # 0028: su perfil todavía está en revisión
            LIMITADOR_PORTAL.exito(ip)
            session.clear()
            session['barbero'] = sid
            return redirect(url_for('mi_perfil'))
        if LIMITADOR_PORTAL.fallo(ip):
            return render_template('portal_entrar.html', error=_mensaje_bloqueo(config.LOGIN_BLOQUEO_SEG)), 429
        error = 'Usuario o contraseña incorrectos.'
    return render_template('portal_entrar.html', error=error, puede_crear=postulaciones.activa(db)), (401 if error else 200)


@app.route('/portal/activar', methods=['GET', 'POST'])
def portal_activar():
    """El token llega en el fragmento (#t=…), que el navegador no envía al servidor; un pequeño script lo
    pasa al formulario. Así no queda en registros de acceso ni en el historial del servidor."""
    db = get_db()
    if not portal.activo(db):
        return render_template('portal_no_disponible.html'), 404
    error = None
    if request.method == 'POST':
        try:
            portal.activar(db, request.form.get('token', ''), request.form.get('clave', ''),
                           request.form.get('clave2', ''), ahora_panama())
            session.clear()
            return redirect(url_for('portal_entrar', ok='activada'))
        except profesionales.AsignacionInvalida as e:
            error = portal.mensaje(e.codigo)
    return render_template('portal_activar.html', error=error), (400 if error else 200)


@app.route('/portal/salir', methods=['POST'])
def portal_salir():
    db = get_db()
    cuenta = portal.cuenta_de_sesion(db, session.get('portal')) if portal.activo(db) else None
    if cuenta:
        portal.registrar_salida(db, cuenta, ahora_panama())
    session.pop('portal', None)
    return redirect(url_for('portal_entrar'))


@app.route('/portal')
@portal_requerido
def portal_inicio():
    return redirect(url_for('portal_propuestas'))


@app.route('/portal/propuestas')
@portal_requerido
def portal_propuestas():
    return render_template('portal_propuestas.html',
                           **_portal_ctx(propuestas=portal.propuestas_de(get_db(), g.cuenta, ahora_panama())))


@app.route('/portal/propuesta/<int:prop_id>/<any(disponible, declinar):accion>', methods=['POST'])
@portal_requerido
def portal_responder(prop_id, accion):
    db, f, ahora = get_db(), request.form, ahora_panama()
    try:
        if accion == 'disponible':
            portal.responder_disponible(db, g.cuenta, prop_id, f.get('condiciones', ''), bool(f.get('puede_servicio')),
                                        bool(f.get('puede_traslado')), ahora, oferta_vista=f.get('oferta', ''))
        else:
            portal.declinar(db, g.cuenta, prop_id, f.get('motivo'), f.get('detalle', ''), ahora)
    except profesionales.AsignacionInvalida as e:
        return redirect(url_for('portal_propuestas', aviso=e.codigo))
    return redirect(url_for('portal_propuestas', ok=accion))


@app.route('/portal/agenda')
@portal_requerido
def portal_agenda():
    return render_template('portal_agenda.html', **_portal_ctx(agenda=portal.agenda_de(get_db(), g.cuenta, ahora_panama())))


@app.route('/portal/cita/<int:cita_id>')
@portal_requerido
def portal_cita(cita_id):
    d = portal.cita_de(get_db(), g.cuenta, cita_id, ahora_panama())
    if d is None:
        abort(404)
    return render_template('portal_cita.html', **_portal_ctx(
        c=d, sv=servicio.estado_servicio(get_db(), cita_id), es_hoy=d['fecha'] == ahora_panama().date().isoformat(),
        estilo=estilo.para_profesional(get_db(), g.cuenta['profesional_id'], cita_id, ahora_panama())))


@app.route('/portal/cita/<int:cita_id>/servicio', methods=['POST'])
@portal_requerido
def portal_servicio(cita_id):
    """Integral · N2 · «En camino», «Llegué», lista de verificación y solicitud de cierre."""
    db, f, ahora = get_db(), request.form, ahora_panama()
    pid, actor = g.cuenta['profesional_id'], f"portal:{g.cuenta['usuario']}"
    try:
        accion = f.get('accion')
        if accion in ('en_camino', 'llegue'):
            servicio.marcar_hito(db, pid, cita_id, accion, ahora, actor)
        elif accion in ('checklist_antes', 'checklist_despues'):
            servicio.marcar_checklist(db, pid, cita_id, accion.split('_')[1], f.getlist('item'), ahora, actor)
        elif accion == 'solicitar_cierre':
            servicio.solicitar_cierre(db, pid, cita_id, f.get('nota', ''), ahora, actor)
        else:
            abort(400)
    except servicio.ServicioInvalido as e:
        return redirect(url_for('portal_cita', cita_id=cita_id, aviso_sv=e.codigo) + '#servicio')
    return redirect(url_for('portal_cita', cita_id=cita_id, ok=accion) + '#servicio')


@app.route('/portal/cita/<int:cita_id>/relevo', methods=['POST'])
@portal_requerido
def portal_relevo(cita_id):
    db, f = get_db(), request.form
    try:
        portal.solicitar_relevo(db, g.cuenta, cita_id, f.get('motivo'), f.get('detalle', ''), ahora_panama())
    except profesionales.AsignacionInvalida as e:
        return redirect(url_for('portal_agenda', aviso=e.codigo))
    return redirect(url_for('portal_agenda', ok='relevo'))


@app.route('/portal/cita/<int:cita_id>/confirmar-cambios', methods=['POST'])
@portal_requerido
def portal_confirmar_cambios(cita_id):
    try:
        portal.confirmar_cambios(get_db(), g.cuenta, cita_id, request.form.get('condiciones', ''), ahora_panama(),
                                 oferta_vista=request.form.get('oferta', ''))
    except profesionales.AsignacionInvalida as e:
        return redirect(url_for('portal_agenda', aviso=e.codigo))
    return redirect(url_for('portal_agenda', ok='cambios'))


DIAS_PORTAL = ('Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo')


@app.route('/portal/disponibilidad', methods=['GET', 'POST'])
@portal_requerido
def portal_disponibilidad():
    """Auditoría · P2: el profesional gestiona SU horario semanal (dos tramos por día = descanso), ausencias y
    bloqueos. Las citas que dejan de estar cubiertas se muestran (no se cancelan); NomadCuts las ve en el panel."""
    db, f, ahora = get_db(), request.form, ahora_panama()
    pid = g.cuenta['profesional_id']
    if not agenda.logistica(db):
        abort(404)
    if request.method == 'POST':
        if not portal.puede_actuar(db, g.cuenta):
            return redirect(url_for('portal_disponibilidad', aviso='perfil_no_activo'))
        try:
            accion = f.get('accion')
            if accion == 'semana':
                franjas = []
                for d in range(7):
                    for t in ('1', '2'):
                        ini, fin = f.get(f'ini_{d}_{t}', '').strip(), f.get(f'fin_{d}_{t}', '').strip()
                        if ini or fin:
                            franjas.append((d, ini, fin))
                logistica.fijar_semana(db, pid, franjas, ahora)
            elif accion == 'excepcion':
                logistica.agregar_excepcion(db, pid, f.get('desde'), f.get('hasta'), f.get('tipo'), f.get('inicio'),
                                            f.get('fin'), f.get('motivo', ''), f"portal:{g.cuenta['usuario']}", ahora)
            elif accion in ('salida', 'actual') and sugerencias.activo(db):      # UX-03: desde dónde sale (nunca su casa)
                sugerencias.fijar_salida(db, pid, f.get('fecha'), _entero(f.get('zona_id')), f"portal:{g.cuenta['usuario']}",
                                         ahora, tipo='turno' if accion == 'salida' else 'actual')
            elif accion == 'quitar' and str(f.get('exc_id', '')).isdigit():
                logistica.quitar_excepcion(db, int(f['exc_id']), pid)
            else:
                abort(400)
        except (logistica.LogisticaInvalida, sugerencias.SugerenciaInvalida) as e:
            return render_template('portal_disponibilidad.html', **_portal_ctx(
                error=logistica.MENSAJES.get(e.codigo) or str(e), **_disp_ctx(db, pid, ahora))), 400
        return redirect(url_for('portal_disponibilidad', ok=accion))
    return render_template('portal_disponibilidad.html', **_portal_ctx(error=None, **_disp_ctx(db, pid, ahora)))


def _disp_ctx(db, pid, ahora):
    tramos = {d: [] for d in range(7)}
    for x in logistica.semana(db, pid):
        tramos[x['dia']].append(x)
    return dict(dias=DIAS_PORTAL, tramos=tramos, excepciones=logistica.excepciones(db, pid),
                tipos=logistica.TIPOS_EXCEPCION, afectadas=agenda.citas_afectadas(db, pid, ahora),
                salidas=sugerencias.salidas(db, pid, ahora), zonas=agenda.zonas(db), hoy=ahora.date().isoformat(),
                piloto_ux03=sugerencias.activo(db), ubicacion_min=config.UBICACION_RECIENTE_MIN)


@app.route('/portal/saldo', methods=['GET', 'POST'])
@portal_requerido
def portal_saldo():
    """UX-03 · «Te quedan $X por entregar»: citas, abonos y revisión. Disponible también con el perfil en pausa."""
    db, f, ahora = get_db(), request.form, ahora_panama()
    if not saldos.activo(db):
        abort(404)
    pid, actor, error = g.cuenta['profesional_id'], f"portal:{g.cuenta['usuario']}", None
    if request.method == 'POST':
        try:
            if f.get('accion') == 'abono':
                saldos.registrar_abono(db, pid, f.get('importe'), f.get('metodo'), f.get('referencia'), f.get('clave'), actor, ahora)
            elif f.get('accion') == 'revision' and _entero(f.get('obligacion')):
                saldos.solicitar_revision(db, pid, int(f['obligacion']), f.get('motivo'), actor, ahora)
            else:
                abort(400)
            return redirect(url_for('portal_saldo', ok=f['accion']))
        except saldos.SaldoInvalido as e:
            error = str(e)
    return render_template('portal_saldo.html', **_portal_ctx(
        s=saldos.resumen(db, pid, ahora), error=error, clave=pagos.nueva_clave(), form=f if error else {})), 400 if error else 200


@app.route('/admin/saldos', methods=['GET', 'POST'])
@admin_requerido
def admin_saldos():
    """UX-03 · Jesús verifica abonos, resuelve revisiones y ve qué solicitudes detuvo una pausa. Nada mueve dinero."""
    db, f, ahora = get_db(), request.form, ahora_panama()
    if not saldos.activo(db):
        return render_template('admin_saldos.html', disponible=False), 409 if request.method == 'POST' else 200
    error, n = None, _entero(f.get('id'))
    if request.method == 'POST':
        try:
            accion = f.get('accion')
            if not n:
                abort(400)
            if accion == 'verificar':
                saldos.verificar_abono(db, n, USUARIO_ADMIN, ahora)
            elif accion == 'rechazar':
                saldos.rechazar_abono(db, n, f.get('motivo'), USUARIO_ADMIN, ahora)
            elif accion == 'anular':
                saldos.anular_abono(db, n, f.get('motivo'), USUARIO_ADMIN, ahora)
            elif accion == 'resolver':
                saldos.resolver_revision(db, n, f.get('decision'), f.get('motivo'), USUARIO_ADMIN, ahora)
            else:
                abort(400)
            return redirect(url_for('admin_saldos', ok=accion))
        except saldos.SaldoInvalido as e:
            error = str(e)
    desde = _fecha_arg('desde') or ahora.date() - timedelta(days=60)
    hasta = _fecha_arg('hasta') or ahora.date() + timedelta(days=14)          # incluye lo ya solicitado
    return render_template('admin_saldos.html', disponible=True, t=saldos.tablero(db, ahora), error=error,
                           i=sugerencias.indicadores(db, desde, hasta, ahora.date()), desde=desde, hasta=hasta, METODOS=saldos.METODOS,
                           ok=request.args.get('ok'), f=pagos.formatear), 400 if error else 200


@app.route('/admin/propuesta/<int:prop_id>/mantener', methods=['POST'])
@admin_requerido
def admin_mantener_afectada(prop_id):
    """UX-03 · revisión explícita de una cita que ambos habían aceptado antes de la pausa."""
    db = get_db()
    p = db.execute('SELECT cita_id FROM propuestas WHERE id=?', (prop_id,)).fetchone() if saldos.activo(db) else None
    if p is None:
        abort(404)
    try:
        saldos.mantener_afectada(db, prop_id, request.form.get('motivo'), USUARIO_ADMIN, ahora_panama())
    except saldos.SaldoInvalido as e:
        return redirect(url_for('admin_cita', cita_id=p[0], aviso_saldo=e.codigo) + '#asignacion')
    return redirect(url_for('admin_cita', cita_id=p[0], ok_asig='mantener') + '#asignacion')


@app.route('/admin/simulador')
@admin_requerido
def admin_simulador():
    """UX-03 · Base/Pro y crédito por fidelidad: SOLO cálculo (GET). No guarda, no cobra y no activa nada."""
    if not saldos.activo(get_db()):
        abort(404)
    a, error = request.args, None
    campos = {'ticket': '30', 'servicios': '20', 'base': '20', 'pro': '15', 'cuota': '19', 'visitas': '5', 'canje': '30',
              'credito': '5', 'coste': '1', 'coste_titular': '0'}
    v = {k: (a.get(k) or d).strip()[:10] for k, d in campos.items()}
    titular = a.get('titular') == '1'
    try:
        c = {k: int(v[k]) if k in ('servicios', 'visitas') else logistica.centavos(v[k]) for k in v}
        if c['servicios'] > 1000 or c['visitas'] > 100:
            raise ValueError
        plan = simulacion.planes(c['ticket'], c['servicios'], c['base'], c['pro'], c['cuota'])
        ciclos = {n: simulacion.ciclo(c['ticket'], c['visitas'], c['canje'], x, c['coste'], c['base'], titular=titular,
                                      coste_titular=c['coste_titular'])
                  for n, x in (('sin', 0), ('credito', min(c['credito'], c['canje'])), ('gratis', c['canje']))}
    except (ValueError, logistica.LogisticaInvalida):
        plan = ciclos = None
        error = 'Usa números positivos con hasta dos decimales.'
    return render_template('admin_simulador.html', v=v, titular=titular, plan=plan, ciclos=ciclos, error=error,
                           S=simulacion, f=pagos.formatear), 400 if error else 200


@app.route('/portal/resumen')
@portal_requerido
def portal_resumen():
    hoy, desde, hasta = portal.hoy_y_periodo(ahora_panama())
    desde, hasta = _fecha_arg('desde') or desde, _fecha_arg('hasta') or hasta
    return render_template('portal_resumen.html', **_portal_ctx(
        r=portal.resumen_de(get_db(), g.cuenta, desde, hasta),
        historial=portal.historial_de(get_db(), g.cuenta, desde, hasta),
        nivel=fidelizacion.nivel_profesional(get_db(), g.cuenta['profesional_id'], hoy)))   # N3 · beneficios


@app.route('/api/citas', methods=['POST'])
def api_crear_cita():
    """
    Para automatizaciones (n8n + WhatsApp): crea una cita 'por_revisar' que el barbero
    confirma desde el panel. Header 'Authorization: Bearer <AUTOMATION_TOKEN>'
    (se acepta temporalmente 'X-API-Token' por compatibilidad con n8n).
    JSON: telefono, nombre, servicio, fecha (YYYY-MM-DD), hora, direccion, notas, cupon,
    referido_por, origen.
    """
    token, via = _token_api(permitir_url=False)
    if not seguridad.iguales(token, config.AUTOMATION_TOKEN):
        return jsonify({'error': 'unauthorized'}), 401
    _avisar_via_heredada(via, 'POST /api/citas')
    f = {k: str(v) for k, v in (request.get_json(silent=True) or {}).items() if v is not None}
    if not crm.normalizar_tel(f.get('telefono')) or not reservas.normalizar_fecha(f.get('fecha')):
        return jsonify({'error': 'telefono y fecha (YYYY-MM-DD) son obligatorios'}), 400
    validos = [v for v, _, _ in crm.SERVICIOS]
    if f.get('servicio') not in validos:
        f['servicio'] = next((v for v, n, _ in crm.SERVICIOS
                              if n.lower() == f.get('servicio', '').lower()), validos[0])
    ahora = ahora_panama()
    f['estado'] = 'por_revisar'
    f.pop('precio', None)
    hora = f.get('hora', '')
    f['hora'] = reservas.normalizar_hora(hora) or hora
    try:
        cita_id, tel = _crear_cita_admin(
            get_db(), f, (f.get('origen') or 'whatsapp-auto')[:20],
            lambda db: reservas.validar_franja(db, f['fecha'], hora, ahora))
    except reservas.FranjaNoDisponible as e:
        return jsonify({'error': 'horario_no_disponible', 'motivo': e.motivo,
                        'detalle': reservas.MENSAJES[e.motivo]}), 409
    return jsonify({'ok': True, 'cita_id': cita_id, 'cliente': tel}), 201


# ── Ruta de demo (temporal) ───────────────────────────────────

@app.route('/demo/pago')
def demo_pago():
    session['cita_confirmada'] = {
        'cita_id': 42,
        'nombre':  'Jesus Vasquez',
        'servicio': 'Corte + Barba — $25',
        'fecha':   '2026-06-28',
        'hora':    '10:00',
    }
    return redirect(url_for('cita_pendiente'))


# ── Arranque ──────────────────────────────────────────────────

# Se ejecuta al importar el módulo (tanto python app.py como gunicorn)
init_db()

if __name__ == '__main__':
    init_db()
    port = int(os.environ.get('PORT', 5001))
    debug = os.environ.get('RENDER') is None  # debug solo en local
    print(f'\n✂  NomadCuts → http://localhost:{port}')
    print(f'🔐 Admin      → http://localhost:{port}/admin\n')
    app.run(debug=debug, host='0.0.0.0', port=port)
