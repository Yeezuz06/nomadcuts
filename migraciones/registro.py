"""
Orden de las migraciones y ejecución controlada (documento maestro · COMPAT).

NINGUNA migración se ejecuta al arrancar la app. `aplicar_pendientes` sirve para instalar desde cero o actualizar
una base TEMPORAL/de demostración: salta las ya aplicadas (reejecución segura), respeta dependencias y se detiene
ante el primer bloqueo. Nunca se apunta a producción desde estas pruebas ni desde la demo.
"""
import importlib

ORDEN = ('m0001_franja_activa_unica', 'm0002_canal_adquisicion', 'm0003_pagos', 'm0004_seguimiento',
         'm0005_profesionales', 'm0006_equivalencias', 'm0007_portal_profesional', 'm0008_confirmaciones_portal',
         'm0009_revisiones_condiciones', 'm0010_reprogramaciones', 'm0011_logistica',
         'm0012_agenda_multiple', 'm0013_liquidaciones', 'm0014_servicio', 'm0015_fidelizacion', 'm0016_web',
         'm0017_acuerdos', 'm0018_operacion', 'm0019_piloto',
         'm0020_remuneracion', 'm0021_anticipo_pactado', 'm0022_eleccion_y_saldos',
         'm0023_sector_y_causas', 'm0024_recurrencia',
         'm0025_consentimiento_y_medicion', 'm0026_postulaciones', 'm0027_niveles', 'm0028_perfil_propio')
# Migraciones del documento maestro (posteriores a 0008), por si una herramienta necesita sus tablas.
INTEGRALES = tuple(m for m in ORDEN if m >= 'm0009')


# Columnas e índices que las migraciones integrales añaden a tablas existentes (para limpiar bases TEMPORALES).
COLUMNAS_CITAS = ('carril', 'recargo_centavos', 'zona_id', 'duracion_min', 'anticipo_exigido_centavos',
                  'total_acordado_centavos', 'acuerdo_cobro_origen')
INDICES = ('ux_citas_carril_activa',)


def modulo(nombre):
    return importlib.import_module(f'migraciones.{nombre}')


def tablas_integrales():
    """Tablas NUEVAS creadas por las migraciones posteriores a 0009 (para limpiar bases temporales de prueba)."""
    res = []
    for n in INTEGRALES:
        m = modulo(n)
        if n != 'm0009_revisiones_condiciones':
            res.extend(m.TABLAS)
    return res


def aplicar_una(conn, motor, nombre, ahora):
    m = modulo(nombre)
    return m.aplicar(conn, motor, **({'ahora': ahora} if 'ahora' in m.aplicar.__code__.co_varnames else {}))


def aplicar_pendientes(conn, motor, hasta=None, ahora=None):
    """Aplica en orden las migraciones aún no aplicadas (hasta `hasta`, inclusive). Devuelve las aplicadas."""
    hechas = []
    for n in ORDEN:
        m = modulo(n)
        aplicada = m.aplicada(conn) if hasattr(m, 'aplicada') else False
        if not aplicada:
            kw = {'ahora': ahora} if ahora is not None and 'ahora' in m.aplicar.__code__.co_varnames else {}
            if m.aplicar(conn, motor, **kw):
                hechas.append(n)
        if hasta and n.startswith(hasta):
            break
    return hechas
