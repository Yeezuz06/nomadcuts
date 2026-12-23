"""
Migración 0001 — una sola cita activa por hora de inicio (fecha, hora).

    CREATE UNIQUE INDEX ux_citas_franja_activa ON citas (fecha, hora)
      WHERE estado <> 'rechazada' AND hora <> '00:00';

· Las citas rechazadas liberan la franja (se puede volver a reservar).
· Los registros históricos sin hora ('00:00') no chocan entre sí.
· Alcance: impide dos citas activas con el MISMO inicio. Los solapamientos con inicios
  distintos (10:00 y 10:30) los impide la aplicación; la protección en base de datos para
  ese caso está documentada en docs/sprint-01/informe-fase-01A.md (bloqueo por día / exclusión).
· Segura:
    - verificar() revisa fechas REALES de calendario, horas válidas, nulos, estados desconocidos
      y franjas duplicadas; aplicar() se niega si algo no está limpio.
    - Si ya existe un índice con ese nombre, se inspecciona (columnas, unicidad, condición parcial
      y, en Postgres, validez). Si no es exactamente el esperado, NO se registra la migración
      y NO se borra nada automáticamente: queda para revisión manual.
· Reversible: revertir() borra solo el índice si es el de esta migración, y el registro de versión.

PREPARADA, NO EJECUTADA. No se llama desde la app ni desde crear_esquema().
Uso previsto (fase futura, con aprobación, respaldo y ensayo en una rama de Neon):
    from migraciones import m0001_franja_activa_unica as m
    m.verificar(conn, 'postgres')          # solo lectura
    m.inspeccionar_indice(conn, 'postgres')
    m.aplicar(conn, 'postgres')            # CONCURRENTLY en Postgres
    m.revertir(conn, 'postgres')
"""

import re

VERSION = '0001'
NOMBRE = 'franja_activa_unica'
INDICE = 'ux_citas_franja_activa'
COLUMNAS = ('fecha', 'hora')
CONDICION = "estado <> 'rechazada' AND hora <> '00:00'"
MOTORES = ('sqlite', 'postgres')

ESTADOS_VALIDOS = frozenset({'pendiente_pago', 'por_revisar', 'confirmada', 'completada',
                             'no_asistio', 'rechazada', 'pendiente'})   # 'pendiente' = alias heredado

SQL_TABLA_VERSIONES = ('CREATE TABLE IF NOT EXISTS schema_migraciones ('
                       'version TEXT PRIMARY KEY, nombre TEXT NOT NULL, '
                       'aplicada_en TEXT DEFAULT CURRENT_TIMESTAMP)')

SQL_DUPLICADOS = (f'SELECT fecha, hora, COUNT(*) AS n FROM citas WHERE {CONDICION} '
                  'GROUP BY fecha, hora HAVING COUNT(*) > 1 ORDER BY fecha, hora')


class MigracionBloqueada(Exception):
    """Los datos o el índice existente impiden continuar; requiere decisión humana."""


def _motor(motor):
    if motor not in MOTORES:
        raise ValueError(f'motor desconocido: {motor}')
    return motor


def _tupla(fila):
    return tuple(fila[i] for i in range(len(fila)))


def sql_subida(motor):
    concurrente = 'CONCURRENTLY ' if _motor(motor) == 'postgres' else ''
    return (f'CREATE UNIQUE INDEX {concurrente}IF NOT EXISTS {INDICE} '
            f'ON citas ({", ".join(COLUMNAS)}) WHERE {CONDICION}')


def sql_bajada(motor):
    concurrente = 'CONCURRENTLY ' if _motor(motor) == 'postgres' else ''
    return f'DROP INDEX {concurrente}IF EXISTS {INDICE}'


# ── Verificación de datos (solo lectura) ─────────────────────

_FECHA = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_HORA = re.compile(r'^\d{2}:\d{2}$')


def _fecha_real(valor):
    from datetime import date
    if not isinstance(valor, str) or not _FECHA.match(valor):
        return False
    try:
        date.fromisoformat(valor)
        return True
    except ValueError:
        return False


def _hora_valida(valor):
    if not isinstance(valor, str) or not _HORA.match(valor):
        return False
    h, m = int(valor[:2]), int(valor[3:])
    return h <= 23 and m <= 59


def verificar(conn, motor):
    """
    Solo lectura. Devuelve:
      duplicados    [(fecha, hora, n)]  franjas activas repetidas
      nulos         [(id, campo)]       fecha / hora / estado nulos
      no_canonicas  [(id, fecha, hora)] fechas que no existen en el calendario (2027-02-30),
                                        formatos distintos de YYYY-MM-DD / HH:MM u horas imposibles
      estados       [(id, estado)]      estados desconocidos
    """
    _motor(motor)
    nulos, no_canonicas, estados = [], [], []
    for fila in conn.execute('SELECT id, fecha, hora, estado FROM citas ORDER BY id').fetchall():
        cid, fecha, hora, estado = _tupla(fila)
        for campo, valor in (('fecha', fecha), ('hora', hora), ('estado', estado)):
            if valor is None:
                nulos.append((cid, campo))
        if fecha is not None and hora is not None and not (_fecha_real(fecha) and _hora_valida(hora)):
            no_canonicas.append((cid, fecha, hora))
        if estado is not None and estado not in ESTADOS_VALIDOS:
            estados.append((cid, estado))
    duplicados = [_tupla(r) for r in conn.execute(SQL_DUPLICADOS).fetchall()]
    return {'duplicados': duplicados, 'nulos': nulos, 'no_canonicas': no_canonicas, 'estados': estados}


def datos_limpios(estado):
    return not any(estado.values())


# ── Inspección del índice existente ──────────────────────────

_LITERAL = re.compile(r"'(?:[^']|'')*'")


def _normalizar_fuera_de_literales(trozo):
    t = trozo.lower().replace('::text', '').replace('::character varying', '')
    t = re.sub(r'[()"\s]', '', t)
    return t.replace('!=', '<>')


def _normalizar_predicado(texto):
    """
    Forma comparable de una condición parcial. FUERA de los literales: minúsculas, sin casts
    ::text, paréntesis, comillas dobles ni espacios, y '!=' ≡ '<>'. DENTRO de los literales
    ('...') el contenido se conserva EXACTO: 'RECHAZADA' no es 'rechazada', ni 'rechazada ' es
    'rechazada' (las comparaciones de texto en SQL distinguen mayúsculas y espacios).
    """
    texto = texto or ''
    partes, pos = [], 0
    for m in _LITERAL.finditer(texto):
        partes.append(_normalizar_fuera_de_literales(texto[pos:m.start()]))
        partes.append(m.group(0))
        pos = m.end()
    partes.append(_normalizar_fuera_de_literales(texto[pos:]))
    return ''.join(partes)


def inspeccionar_indice(conn, motor):
    """
    {'existe': bool, 'correcto': bool, 'problemas': [..]} del índice INDICE.
    Correcto = único, sobre exactamente (fecha, hora), con la condición parcial esperada y,
    en Postgres, válido y listo (indisvalid / indisready).
    """
    _motor(motor)
    problemas = []
    if motor == 'sqlite':
        fila = conn.execute("SELECT sql, tbl_name FROM sqlite_master WHERE type='index' AND name=?",
                            (INDICE,)).fetchone()
        if fila is None:
            return {'existe': False, 'correcto': False, 'problemas': []}
        sql, tabla = _tupla(fila)
        if tabla != 'citas':
            problemas.append(f'el índice pertenece a la tabla {tabla}')
        lista = {_tupla(r)[1]: _tupla(r) for r in conn.execute('PRAGMA index_list(citas)').fetchall()}
        info = lista.get(INDICE)
        if info is None or not info[2]:
            problemas.append('no es UNIQUE')
        if info is None or not info[4]:
            problemas.append('no es parcial')
        columnas = tuple(_tupla(r)[2] for r in conn.execute(f'PRAGMA index_info({INDICE})').fetchall())
        if columnas != COLUMNAS:
            problemas.append(f'columnas {columnas} en vez de {COLUMNAS}')
        m = re.search(r'\bWHERE\b(.*)$', sql or '', re.I | re.S)
        predicado = m.group(1) if m else ''
    else:
        fila = conn.execute(
            "SELECT ix.indisunique, ix.indisvalid, ix.indisready, t.relname, "
            "       pg_get_expr(ix.indpred, ix.indrelid), "
            "       ARRAY(SELECT a.attname FROM unnest(ix.indkey) WITH ORDINALITY AS k(attnum, ord) "
            "             JOIN pg_attribute a ON a.attrelid = ix.indrelid AND a.attnum = k.attnum "
            "             ORDER BY k.ord)::text "
            "FROM pg_class i JOIN pg_index ix ON ix.indexrelid = i.oid "
            "JOIN pg_class t ON t.oid = ix.indrelid "
            "WHERE i.relname = ? AND i.relkind = 'i'", (INDICE,)).fetchone()
        if fila is None:
            return {'existe': False, 'correcto': False, 'problemas': []}
        unico, valido, listo, tabla, predicado, columnas_txt = _tupla(fila)
        if tabla != 'citas':
            problemas.append(f'el índice pertenece a la tabla {tabla}')
        if not unico:
            problemas.append('no es UNIQUE')
        if not valido or not listo:
            problemas.append('índice INVÁLIDO en Postgres (p. ej. CREATE INDEX CONCURRENTLY interrumpido)')
        columnas = tuple(c for c in (columnas_txt or '').strip('{}').split(',') if c)
        if columnas != COLUMNAS:
            problemas.append(f'columnas {columnas} en vez de {COLUMNAS}')
        if not predicado:
            problemas.append('no es parcial')
    if predicado and _normalizar_predicado(predicado) != _normalizar_predicado(CONDICION):
        problemas.append('condición parcial distinta de la esperada')
    return {'existe': True, 'correcto': not problemas, 'problemas': problemas}


# ── Registro de versión ──────────────────────────────────────

def _rollback(conn):
    try:
        conn.rollback()
    except Exception:
        pass


def aplicada(conn):
    try:
        fila = conn.execute('SELECT version FROM schema_migraciones WHERE version=?', (VERSION,)).fetchone()
    except Exception:
        _rollback(conn)
        return False
    return fila is not None


def _registrar(conn):
    conn.execute(SQL_TABLA_VERSIONES)
    if not aplicada(conn):
        conn.execute('INSERT INTO schema_migraciones (version, nombre) VALUES (?, ?)', (VERSION, NOMBRE))


def _desregistrar(conn):
    conn.execute(SQL_TABLA_VERSIONES)
    conn.execute('DELETE FROM schema_migraciones WHERE version=?', (VERSION,))


def _autocommit(conn, valor):
    """CREATE/DROP INDEX CONCURRENTLY no puede ir dentro de una transacción en Postgres."""
    real = getattr(conn, '_conn', conn)
    if hasattr(real, 'autocommit'):
        anterior = real.autocommit
        real.autocommit = valor
        return anterior
    return None


def _ddl(conn, motor, sql):
    conn.commit()
    if motor == 'postgres':
        anterior = _autocommit(conn, True)
        try:
            conn.execute(sql)
        finally:
            _autocommit(conn, anterior)
    else:
        conn.execute(sql)
        conn.commit()


# ── Subida y bajada ──────────────────────────────────────────

def aplicar(conn, motor):
    _motor(motor)
    previo = inspeccionar_indice(conn, motor)
    if previo['existe'] and not previo['correcto']:
        _desregistrar(conn)
        conn.commit()
        raise MigracionBloqueada('ya existe un índice con ese nombre que no es el esperado: '
                                 + '; '.join(previo['problemas']) + ' (no se borra automáticamente)')
    datos = verificar(conn, motor)
    if not datos_limpios(datos):
        raise MigracionBloqueada(
            f"{len(datos['duplicados'])} franjas duplicadas, {len(datos['nulos'])} valores nulos, "
            f"{len(datos['no_canonicas'])} fechas/horas inválidas y {len(datos['estados'])} estados desconocidos")
    if not previo['existe']:
        try:
            _ddl(conn, motor, sql_subida(motor))
        except Exception:
            _rollback(conn)
            raise
    final = inspeccionar_indice(conn, motor)
    if not final['correcto']:
        _desregistrar(conn)
        conn.commit()
        raise MigracionBloqueada('el índice quedó incorrecto o inválido: ' + '; '.join(final['problemas'])
                                 + ' (no se registra la migración; revisar y borrar a mano)')
    _registrar(conn)
    conn.commit()


def revertir(conn, motor):
    """Borra el índice solo si es el de esta migración (o una versión inválida de él) y el registro.
    Un índice con el mismo nombre pero otra definición NO se toca: MigracionBloqueada."""
    _motor(motor)
    estado = inspeccionar_indice(conn, motor)
    propio = estado['correcto'] or (
        estado['existe'] and all(p.startswith('índice INVÁLIDO') for p in estado['problemas']))
    if estado['existe'] and not propio:
        raise MigracionBloqueada('el índice existente no es el de esta migración: '
                                 + '; '.join(estado['problemas']) + ' (no se borra automáticamente)')
    if estado['existe']:
        _ddl(conn, motor, sql_bajada(motor))
    _desregistrar(conn)
    conn.commit()
