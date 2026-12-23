"""
Base común para las migraciones posteriores a 0008 (documento maestro).

Mismo contrato que las migraciones históricas (que NO se modifican): aplicar / revertir / inspeccionar /
aplicada / MigracionBloqueada. Nunca se ejecutan solas.
· aplicar(): atómica e idempotente; exige sus dependencias (no hay modo parcialmente migrado).
· revertir(): se niega si hay registros (protege el historial) o si otra migración posterior depende de ella.
"""

from datetime import datetime, timedelta, timezone

PANAMA = timezone(timedelta(hours=-5))
SQL_TABLA_VERSIONES = ('CREATE TABLE IF NOT EXISTS schema_migraciones ('
                       'version TEXT PRIMARY KEY, nombre TEXT NOT NULL, '
                       'aplicada_en TEXT DEFAULT CURRENT_TIMESTAMP)')


# Columnas que una migración POSTERIOR añade a tablas creadas por otra (0017 amplía tablas de 0014 y 0016).
# La inspección de la migración original las admite: no son «una forma inesperada».
AMPLIACIONES = {
    'cita_hitos': {'profesional_id', 'version'},
    'cita_checklist': {'profesional_id', 'version'},
    'cita_cierres': {'profesional_id', 'version'},
    'cliente_decisiones': {'condiciones', 'revision'},
    'agenda_retenciones': {'tipo'},                     # 0019 amplía la tabla de 0012
    'cita_acuerdos': {'recargo_destino'},               # 0020 amplía las tablas de 0017 y 0019
    'remuneracion_ofertas': {'recargo_destino', 'huella'},
    'cita_conciliaciones': {'recargo_destino'},
}


class MigracionBloqueada(Exception):
    """El estado actual impide continuar; requiere decisión humana."""


def pk(motor):
    return 'BIGSERIAL PRIMARY KEY' if motor == 'postgres' else 'INTEGER PRIMARY KEY AUTOINCREMENT'


def columnas(conn, motor, tabla):
    if motor == 'postgres':
        filas = conn.execute('SELECT column_name FROM information_schema.columns WHERE table_name = ?',
                             (tabla,)).fetchall()
        return {f[0] for f in filas}
    return {tuple(f)[1] for f in conn.execute(f'PRAGMA table_info({tabla})').fetchall()}


def version_aplicada(conn, version):
    try:
        return conn.execute('SELECT 1 FROM schema_migraciones WHERE version=?', (version,)).fetchone() is not None
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return False


def iniciar(conn, motor):
    conn.commit()
    if motor == 'sqlite':
        conn.execute('BEGIN IMMEDIATE')


class Migracion:
    """Migración que crea tablas nuevas (`tablas`: nombre → (columnas esperadas, función sql(motor) → [sql])).
    `requiere`: versiones previas obligatorias. `extra_subida/extra_bajada`: pasos adicionales sobre tablas
    existentes (p. ej. ampliar una restricción), con su propia comprobación en `extra_ok`."""

    def __init__(self, version, nombre, tablas, requiere=(), extra_subida=None, extra_bajada=None, extra_ok=None,
                 extra_filas=None, semilla=()):
        self.VERSION, self.NOMBRE, self.tablas, self.requiere = version, nombre, tablas, tuple(requiere)
        self.TABLAS = tuple(tablas)
        self.semilla = tuple(semilla)          # tablas cuya fila inicial no cuenta como dato (la crea la migración)
        self.extra_subida, self.extra_bajada, self.extra_ok, self.extra_filas = \
            extra_subida, extra_bajada, extra_ok, extra_filas

    def _motor(self, motor):
        if motor not in ('sqlite', 'postgres'):
            raise ValueError(f'motor desconocido: {motor}')
        return motor

    def sql_subida(self, motor):
        self._motor(motor)
        return [s for t in self.TABLAS for s in self.tablas[t][1](motor)]

    def inspeccionar(self, conn, motor):
        self._motor(motor)
        existentes, problemas, filas = [], [], 0
        for t in self.TABLAS:
            cols = columnas(conn, motor, t)
            if cols:
                existentes.append(t)
                esperadas = set(self.tablas[t][0])
                if not (esperadas <= cols and cols - esperadas <= AMPLIACIONES.get(t, set())):
                    problemas.append(f'{t}: columnas distintas a las esperadas')
                elif not problemas and t not in self.semilla:
                    filas += conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]
        extra = self.extra_ok(conn, motor) if self.extra_ok else True
        if self.extra_filas and extra:
            filas += self.extra_filas(conn, motor)
        return {'existentes': existentes, 'completa': len(existentes) == len(self.TABLAS) and not problemas and extra,
                'problemas': problemas, 'filas': filas, 'extra': extra}

    def aplicada(self, conn):
        return version_aplicada(conn, self.VERSION)

    def aplicar(self, conn, motor, ahora=None):
        estado = self.inspeccionar(conn, motor)
        if estado['completa'] and self.aplicada(conn):
            return False
        faltan = [v for v in self.requiere if not version_aplicada(conn, v)]
        if faltan:
            raise MigracionBloqueada(f'{self.VERSION} requiere antes: ' + ', '.join(faltan))
        if estado['existentes'] or (self.extra_ok and estado['extra']):
            raise MigracionBloqueada('ya existen partes de esta migración (' + ', '.join(estado['existentes']) + ') '
                                     + '; '.join(estado['problemas']) + ' — no se modifican automáticamente')
        momento = (ahora or datetime.now(PANAMA)).isoformat(timespec='seconds')
        iniciar(conn, motor)
        try:
            for sql in self.sql_subida(motor):
                conn.execute(sql)
            if self.extra_subida:
                self.extra_subida(conn, motor)
            conn.execute(SQL_TABLA_VERSIONES)
            conn.execute('INSERT INTO schema_migraciones (version, nombre, aplicada_en) VALUES (?, ?, ?)',
                         (self.VERSION, self.NOMBRE, momento))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        if not self.inspeccionar(conn, motor)['completa']:
            raise MigracionBloqueada('las tablas quedaron con una forma inesperada')
        return True

    def revertir(self, conn, motor, posteriores=()):
        estado = self.inspeccionar(conn, motor)
        if estado['problemas']:
            raise MigracionBloqueada('las tablas existentes no son las de esta migración; no se eliminan')
        dependientes = [v for v in dict.fromkeys((*posteriores, *_que_requieren(self.VERSION))) if version_aplicada(conn, v)]
        if dependientes:
            raise MigracionBloqueada('revierte antes: ' + ', '.join(dependientes))
        if estado['filas']:
            raise MigracionBloqueada(f"hay {estado['filas']} registros: no se eliminan. Revertir no es posible.")
        iniciar(conn, motor)
        try:
            for t in reversed(self.TABLAS):
                if t in estado['existentes']:
                    conn.execute(f'DROP TABLE {t}')
            if self.extra_bajada and estado['extra']:
                self.extra_bajada(conn, motor)
            conn.execute(SQL_TABLA_VERSIONES)
            conn.execute('DELETE FROM schema_migraciones WHERE version=?', (self.VERSION,))
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def _que_requieren(version):
    """Versiones posteriores que declaran depender de `version` (UX-04.1: no se revierte una base bajo otra).
    Desde la 0022; las anteriores conservan su contrato histórico (`posteriores` explícito)."""
    from migraciones import registro
    if version < '0022':
        return []
    return [m.VERSION for m in map(registro.modulo, registro.ORDEN)
            if version in getattr(getattr(m, 'MIGRACION', None), 'requiere', ())]


def exportar(m, espacio):
    """Expone la migración con la interfaz de módulo de las históricas."""
    espacio.update(VERSION=m.VERSION, NOMBRE=m.NOMBRE, TABLAS=m.TABLAS, MOTORES=('sqlite', 'postgres'),
                   MigracionBloqueada=MigracionBloqueada, aplicar=m.aplicar, revertir=m.revertir,
                   inspeccionar=m.inspeccionar, aplicada=m.aplicada, sql_subida=m.sql_subida, MIGRACION=m)


def recuperacion(cols):
    """(respaldo, vaciar, restaurar) para las tablas de `cols` {tabla: columnas}, en orden de dependencia.
    Solo para recuperaciones LOCALES documentadas y bases temporales."""
    def respaldo(conn):
        return {t: [[f[i] for i in range(len(c))] for f in
                    conn.execute(f"SELECT {', '.join(c)} FROM {t} ORDER BY 1").fetchall()] for t, c in cols.items()}

    def vaciar(conn):
        for t in reversed(list(cols)):
            conn.execute(f'DELETE FROM {t}')
        conn.commit()

    def restaurar(conn, datos, motor):
        if any(conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in cols):
            raise MigracionBloqueada('las tablas ya tienen datos: no se restaura encima')
        n = 0
        try:
            for t, c in cols.items():
                for f in datos.get(t, []):
                    conn.execute(f"INSERT INTO {t} ({', '.join(c)}) VALUES ({', '.join('?' * len(c))})", tuple(f))
                    n += 1
                if motor == 'postgres' and 'id' in c and datos.get(t):
                    conn.execute(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), (SELECT MAX(id) FROM {t}))")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return n
    return respaldo, vaciar, restaurar
