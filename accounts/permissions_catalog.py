"""Catálogo oficial de permisos granulares de NOVO Health.

Los permisos de los roles institucionales se validan siempre contra este registro
para evitar claves arbitrarias o permisos implícitos.
"""

PERMISSIONS: dict[str, str] = {
    # Core / Organización / Identidad
    'core.tenant.view': 'Consultar configuración institucional',
    'core.tenant.manage': 'Administrar configuración institucional',
    'core.branch.view': 'Consultar sedes de la institución',
    'core.branch.manage': 'Crear y editar sedes de la institución',
    'core.role.view': 'Consultar roles institucionales',
    'core.role.manage': 'Crear y editar roles institucionales',
    'core.membership.view': 'Consultar membresías de usuarios',
    'core.membership.manage': 'Crear, suspender o revocar membresías',
    'core.grant.view': 'Consultar asignaciones de roles y alcances',
    'core.grant.manage': 'Asignar y revocar roles por sede o institución',
    'core.audit.view': 'Consultar bitácora de auditoría institucional',
    'core.document.view': 'Consultar y descargar documentos autorizados',
    'core.document.manage': 'Cargar y versionar documentos privados',
    'core.catalog.view': 'Consultar catálogos versionados (CIE, CUPS, medicamentos, territorios)',
    'core.catalog.manage': 'Importar, aprobar y retirar versiones de catálogos',
    'core.practitioner.view': 'Consultar profesionales, servicios y asignaciones',
    'core.practitioner.manage': 'Registrar y gestionar profesionales, servicios y asignaciones',
    # Pacientes y Agenda
    'patients.view': 'Consultar directorio e identidad de pacientes',
    'patients.manage': 'Registrar y actualizar pacientes y afiliaciones',
    'patients.record.view': 'Consultar expediente longitudinal del paciente',
    'scheduling.view': 'Consultar agenda y disponibilidad',
    'scheduling.manage': 'Crear, reprogramar y cancelar citas',
    'admissions.manage': 'Gestionar admisiones y autorizaciones',
    # Clínica y Farmacia
    'clinical.encounter.view': 'Consultar atenciones y notas clínicas',
    'clinical.encounter.manage': 'Abrir, documentar, cerrar y agregar adendas clínicas',
    'clinical.order.manage': 'Emitir órdenes médicas y prescripciones',
    'clinical.delivery.manage': 'Registrar prestaciones efectivas',
    'pharmacy.dispensation.manage': 'Registrar dispensaciones y reversos',
    # Finanzas, RIPS e Interoperabilidad
    'billing.view': 'Consultar contratos, tarifas y facturas',
    'billing.manage': 'Liquidar, emitir FEV y gestionar notas/ajustes',
    'rips.manage': 'Generar, importar, prevalidar y enviar FEV-RIPS',
    'interoperability.manage': 'Generar, validar y transmitir RDA/FHIR',
    # NOVO Trace, Integrity y Analítica
    'trace.view': 'Consultar recorridos asistenciales y alertas',
    'trace.alert.manage': 'Asignar, investigar y cerrar alertas de seguimiento',
    'integrity.view': 'Consultar conciliaciones clínico-financieras',
    'integrity.manage': 'Revisar y resolver hallazgos de conciliación',
    'analytics.view': 'Consultar indicadores institucionales',
}

ALL_PERMISSION_KEYS: frozenset[str] = frozenset(PERMISSIONS.keys())


def validate_permission_list(permissions: list[str]) -> list[str]:
    if not isinstance(permissions, list):
        raise TypeError('Los permisos deben enviarse como una lista de claves.')

    invalid = sorted({p for p in permissions if not isinstance(p, str) or p not in ALL_PERMISSION_KEYS})
    if invalid:
        raise ValueError(f'Permisos no reconocidos: {", ".join(invalid)}')

    return sorted(set(permissions))
