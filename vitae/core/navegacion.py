"""Estructura del menú: grupos de módulos, íconos y nombres de empresas.

Lo usan el menú lateral (app.py) y el encabezado de cada módulo, para que
ambos muestren siempre el mismo grupo e ícono.
"""
from __future__ import annotations

EMPRESAS = {
    "VMR": "Vitae Medicina Reproductiva",
    "VM": "Vitae Medical",
    "VITAE": "Vitae",
}

GRUPOS: list[tuple[str, list[tuple[str, str]]]] = [
    ("Análisis", [
        ("Evolución anual", ":material/query_stats:"),
    ]),
    ("Facturación y cobros", [
        ("Prácticas VMR", ":material/receipt_long:"),
        ("Prácticas VM", ":material/receipt_long:"),
        ("Facturación VMR", ":material/request_quote:"),
        ("Facturación VM", ":material/request_quote:"),
    ]),
    ("Cajas y bancos", [
        ("Caja VMR", ":material/point_of_sale:"),
        ("Caja Administración", ":material/payments:"),
        ("Caja VM", ":material/point_of_sale:"),
        ("Caja Quirófano", ":material/payments:"),
    ]),
    ("Deudas y pagos", [
        ("Deuda total", ":material/monitoring:"),
        ("Proveedores VMR", ":material/account_balance_wallet:"),
        ("Proveedores VM", ":material/account_balance_wallet:"),
        ("Honorarios Médicos VMR", ":material/medical_information:"),
        ("Deudas Impositivas VMR", ":material/gavel:"),
        ("Deudas Impositivas VM", ":material/gavel:"),
        ("Planes de pagos y préstamos", ":material/credit_score:"),
        ("Pagos pendientes Vitae", ":material/pending_actions:"),
        ("Gastos comunes", ":material/shopping_cart:"),
        ("Vencimientos", ":material/event_upcoming:"),
    ]),
    ("Inversiones", [
        ("Inversiones", ":material/trending_up:"),
    ]),
    ("Operación clínica", [
        ("Criopreservación", ":material/ac_unit:"),
        ("Medicamentos Fertilidad", ":material/vaccines:"),
        ("Agenda Quirófano", ":material/calendar_month:"),
        ("Foja Quirúrgica", ":material/assignment:"),
        ("Farmacia", ":material/medication:"),
        ("Gine Vitae", ":material/female:"),
        ("Mamografía", ":material/medical_services:"),
        ("Presupuestos VMR", ":material/request_page:"),
        ("Presupuestos VM", ":material/request_page:"),
    ]),
    ("Contratos y tareas", [
        ("Contratos", ":material/contract:"),
        ("Convenios", ":material/handshake:"),
        ("Valores Alquileres", ":material/real_estate_agent:"),
        ("Tareas Pendientes", ":material/task_alt:"),
    ]),
]

ICONO_POR_DEFECTO = ":material/folder:"
# Módulos que viven dentro de otro (no van en el menú): Banco Macro VMR es una pestaña de Caja VMR (dic-2026)
DENTRO_DE = {"Banco Macro VMR": "Caja VMR", "Banco Galicia VM": "Caja VM"}
# Para los administradores viven dentro de su caja (pestaña); quien no es administrador (paoa, Germán) las sigue
# viendo solas en el menú (Ramiro, dic-2026)
DENTRO_DE_ADMIN = {"Caja Administración": "Caja VMR", "Caja Quirófano": "Caja VM"}


def grupo_de(modulo: str) -> str | None:
    for grupo, modulos in GRUPOS:
        if any(nombre == modulo for nombre, _ in modulos):
            return grupo
    return None


def icono_de(modulo: str) -> str:
    for _, modulos in GRUPOS:
        for nombre, icono in modulos:
            if nombre == modulo:
                return icono
    return ICONO_POR_DEFECTO
