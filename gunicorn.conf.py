# Un proceso (memoria del plan) con varios hilos: una página lenta ya no detiene a las demás visitas.
import os

workers = int(os.environ.get('WEB_CONCURRENCY') or 1)
threads = 4
timeout = 30
