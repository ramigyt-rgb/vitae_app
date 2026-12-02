# =========================================================
# DEFINICIÓN DE MÓDULOS
# =========================================================
from typing import Any, Dict

MODULES: Dict[str, Dict[str, Any]] = {
    "Caja VMR": {
        "table": "caja_vmr",
        "empresa": "VMR",
        "tipo": "flujo",
        "descripcion": "Caja de efectivo de Vitae Medicina Reproductiva: entradas (ingreso) y salidas (egreso) por mes, en pesos o dólares (moneda). Las filas SALDO INICIAL marcan con cuánto arranca un mes y no son entradas. Rubro: Alquileres, Caja gastos comunes o General. Responsable = de quién es el movimiento.",
        "fields": [
            ("fecha", "date", True),
            ("concepto", "text", True),
            ("ingreso", "money", False),
            ("egreso", "money", False),
            ("moneda", "select", False, ["ARS", "USD"]),
            ("rubro", "select", False, ["General", "Alquileres", "Caja gastos comunes"]),
            ("responsable", "text", False),
            ("medio", "select", False, ["Efectivo", "Transferencia", "Tarjeta", "Cheque", "Otro"]),
            ("categoria", "select", False, ["Ingreso", "Egreso", "Saldo inicial", "Retiro", "Aporte", "Otro"]),
            ("observaciones", "textarea", False),
        ],
    },
    "Banco Macro VMR": {
        "table": "banco_macro_vmr",
        "empresa": "VMR",
        "tipo": "flujo",
        "descripcion": "Movimientos bancarios de Banco Macro pertenecientes a VMR.",
        "fields": [
            ("fecha", "date", True),
            ("concepto", "text", True),
            ("tipo_movimiento", "select", True, ["Crédito", "Débito", "Transferencia", "Débito automático", "Impuesto", "Otro"]),
            ("referencia", "text", False),
            ("ingreso", "money", False),
            ("egreso", "money", False),
            ("conciliado", "bool", False),
            ("observaciones", "textarea", False),
        ],
    },
    "Proveedores VMR": {
        "table": "cuenta_corriente_vmr",
        "empresa": "VMR",
        "tipo": "cuenta_corriente",
        "descripcion": "Proveedores de VMR: facturas, pagos y saldos en pesos y en dólares.",
        "notas_ia": ("Una fila por factura (fecha, proveedor, comprobante) con monto, pagado y saldo = lo que falta "
                     "pagar. «moneda» separa pesos (ARS) de dólares (USD): nunca sumar ARS con USD. «Proveedores a "
                     "pagar» = suma del saldo por proveedor y moneda. fecha_pago = cuándo se pagó. oculta = SI: fila "
                     "oculta en la planilla (historial, ya pagada)."),
        "fields": [
            ("fecha", "date", True),
            ("proveedor", "text", True),
            ("comprobante", "text", True),
            ("moneda", "select", True, ["ARS", "USD"]),
            ("monto", "money", True),
            ("pagado", "money", False),
            ("saldo", "money", False),
            ("fecha_pago", "date", False),
            ("vencimiento", "date", False),
            ("tipo", "select", False, ["A pagar", "A cobrar"]),
            ("observacion", "text", False),
            ("oculta", "text", False),
        ],
    },

    "Agenda Quirófano": {

        "table": "agenda_quirofano",
    
        "empresa": "VM",
    
        "tipo": "quirófano",
    
        "descripcion": "Agenda diaria, semanal y mensual de cirugías.",
    
        "fields": [

        ("fecha", "date", True),
    
        ("hora_inicio", "text", True),
    
        ("hora_fin", "text", True),
    
        ("duracion_min", "number", True),
    
        ("sala", "select", True, ["Quirófano 1"]),
    
        ("paciente", "text", True),
    
        ("procedimiento", "text", True),
    
        ("medico", "text", True),
    
        ("anestesista", "text", False),
    
        ("estado", "select", True,
    
         ["Programada", "En curso", "Finalizada", "Suspendida", "Cancelada"]),
    
        ("observaciones", "textarea", False),
    
    ],
  },
    "Evolución anual": {
        "table": "evolucion_indices",
        "empresa": "VITAE",
        "tipo": "evolucion",
        "descripcion": "Evolución año contra año de todos los números de Vitae (VMR, VM y total) en pesos, pesos "
                       "ajustados por inflación (IPC del INDEC) y dólares. La pestaña guarda la inflación mensual y el "
                       "dólar promedio de cada mes.",
        "fields": [
            ("mes", "text", True),
            ("inflacion", "number", False),
            ("dolar_oficial", "money", False),
            ("dolar_blue", "money", False),
            ("origen", "text", False),
            ("actualizado_el", "text", False),
        ],
    },
    "Foja Quirúrgica": {
        "table": "foja_quirurgica",
        "empresa": "VM",
        "tipo": "foja",
        "descripcion": "Foja quirúrgica digital (historia clínica de la cirugía). Datos de salud: no los usa la IA.",
        "fields": [
            ("numero", "text", True),
            ("fecha", "date", True),
            ("paciente", "text", True),
            ("procedimiento", "text", False),
        ],
    },
    "Prácticas VMR": {
        "table": "facturacion_vmr",
        "empresa": "VMR",
        "tipo": "facturacion",
        "descripcion": "Control de facturación de procedimientos/pacientes de VMR según planilla quirófano.",
        "fields": [
            ("mes", "date", True),
            ("afiliado", "text", True),
            ("obra_social", "text", True),
            ("procedimiento", "text", True),
            ("medico_responsable", "text", True),
            ("fecha_factura", "date", False),
            ("numero_factura", "text", False),
            ("vencimiento", "date", False),
            ("fecha_pago", "text", False),
            ("valor_pesos", "money", False),
            ("valor_usd", "money", False),
            ("estado", "select", True, ["Pendiente", "Completo", "Parcial", "Vencido", "Anulado"]),
            ("observaciones", "textarea", False),
        ],
    },
    "Presupuestos VMR": {
        "table": "presupuestos_vmr",
        "empresa": "VMR",
        "tipo": "presupuestos",
        "descripcion": "Presupuestos de VMR a pacientes particulares (IVA 21 % discriminado) u obras sociales (IVA "
                       "incluido, sin discriminar). Datos de pacientes: no los usa la IA.",
        "fields": [
            ("numero", "text", True),
            ("fecha", "date", True),
            ("destinatario", "select", True, ["Particular", "Obra social"]),
            ("paciente", "text", False),
            ("obra_social", "text", False),
            ("titulo", "text", False),
            ("total", "money", False),
            ("estado", "select", True, ["Pendiente", "Aceptado", "Rechazado", "Anulado"]),
        ],
    },
    "Presupuestos VM": {
        "table": "presupuestos_vm",
        "empresa": "VM",
        "tipo": "presupuestos",
        "descripcion": "Presupuestos de VM (cirugías por ítems) a pacientes particulares (IVA 21 % discriminado) u "
                       "obras sociales (IVA incluido, sin discriminar). Datos de pacientes: no los usa la IA.",
        "fields": [
            ("numero", "text", True),
            ("fecha", "date", True),
            ("destinatario", "select", True, ["Particular", "Obra social"]),
            ("paciente", "text", False),
            ("obra_social", "text", False),
            ("titulo", "text", False),
            ("total", "money", False),
            ("estado", "select", True, ["Pendiente", "Aceptado", "Rechazado", "Anulado"]),
        ],
    },
    "Medicamentos Fertilidad": {
        "table": "med_movimientos",
        "empresa": "VMR",
        "tipo": "medicamentos",
        "descripcion": "Medicamentos de fertilidad de VMR: cada fila es un movimiento (tipo Stock inicial, Ingreso, "
                       "Entrega, Préstamo, Devolución, Ajuste, Traspaso, Control) de un medicamento, grupo (FIV óvulos "
                       "propios, Ovodonación, Sobrantes), lote y vencimiento; cantidad positiva entra y negativa sale. El "
                       "stock = suma de cantidad sin los anulados ni los historico=SI. modalidad de la entrega: "
                       "Particular (cobrada: importe, forma_cobro), OSDE (sólo registro), Préstamo (devolver_antes) o Uso "
                       "interno. Precios y mínimos en med_catalogo.",
        "fields": [
            ("fecha", "date", True),
            ("tipo", "select", True, ["Stock inicial", "Ingreso", "Entrega", "Préstamo", "Devolución", "Ajuste",
                                      "Traspaso", "Control"]),
            ("medicamento", "text", True),
            ("grupo", "select", False, ["FIV óvulos propios", "Ovodonación", "Sobrantes"]),
            ("lote", "text", False),
            ("vencimiento", "date", False),
            ("cantidad", "number", True),
            ("paciente", "text", False),
            ("modalidad", "select", False, ["Particular", "OSDE", "Préstamo", "Uso interno"]),
            ("importe", "money", False),
        ],
    },
    "Criopreservación": {
        "table": "criopreservacion",
        "empresa": "VMR",
        "tipo": "criopreservacion",
        "descripcion": "Embriones, óvulos y semen criopreservados y su mantenimiento anual (vence a los 12 meses de la "
                       "crio y después cada año). Datos de salud con nombre y DNI: no los usa la IA.",
        "fields": [
            ("fecha_crio", "date", True),
            ("tipo", "select", True, ["Embriones", "Óvulos", "Semen"]),
            ("paciente", "text", True),
            ("cantidad", "number", False),
            ("obra_social", "text", False),
            ("observaciones", "textarea", False),
        ],
    },
    "Caja Quirófano": {
        "table": "caja_quirofano",
        "empresa": "VM",
        "tipo": "caja_quirofano",
        "descripcion": "Caja en efectivo de quirófano de Vitae Medical: ingresos de pacientes con recibo y rendiciones de "
                       "dinero a Germán (gvaldez), que son la única salida. Pesos y dólares por separado. Una rendición "
                       "confirmada ya está sumada en Caja VM: no sumar las dos. historico=true no cuenta para el saldo.",
        "fields": [
            ("fecha", "date", True),
            ("tipo", "select", True, ["Ingreso", "Egreso", "Rendición a Germán"]),
            ("paciente", "text", False),
            ("concepto", "text", False),
            ("moneda", "select", True, ["ARS", "USD"]),
            ("importe", "money", True),
            ("observaciones", "textarea", False),
        ],
    },
    "Caja Administración": {
        "table": "caja_administracion",
        "empresa": "VMR",
        "tipo": "caja_administracion",
        "descripcion": "Caja en efectivo de recepción de VMR (la manejan las administrativas): ingresos de pacientes "
                       "con recibo (numero_recibo) y rendiciones de dinero a Ramiro, que son la única salida (tipo). Pesos y dólares "
                       "por separado (moneda; cotizacion = la del día para los dólares). historico=true son ingresos "
                       "viejos importados del Excel: sirven para el análisis mes a mes pero NO para el saldo. "
                       "estado Anulado no cuenta. Una rendición confirmada ya está sumada en Caja VMR Efectivo: no "
                       "sumar las dos.",
        "fields": [
            ("fecha", "date", True),
            ("tipo", "select", True, ["Ingreso", "Egreso", "Rendición a Ramiro"]),
            ("paciente", "text", False),
            ("dni", "text", False),
            ("concepto", "text", False),
            ("moneda", "select", True, ["ARS", "USD"]),
            ("importe", "money", True),
            ("cotizacion", "money", False),
            ("observaciones", "textarea", False),
        ],
    },
    "Caja VM": {
        "table": "caja_vm",
        "empresa": "VM",
        "tipo": "flujo",
        "descripcion": "Caja de efectivo de Vitae Medical: entradas (ingreso) y salidas (egreso) por mes, en pesos o dólares (moneda). Las filas SALDO INICIAL marcan con cuánto arranca un mes y no son entradas. Rubro: Alquileres, Caja gastos comunes o General. Responsable = de quién es el movimiento.",
        "fields": [
            ("fecha", "date", True),
            ("concepto", "text", True),
            ("ingreso", "money", False),
            ("egreso", "money", False),
            ("moneda", "select", False, ["ARS", "USD"]),
            ("rubro", "select", False, ["General", "Alquileres", "Caja gastos comunes"]),
            ("responsable", "text", False),
            ("medio", "select", False, ["Efectivo", "Transferencia", "Tarjeta", "Cheque", "Otro"]),
            ("categoria", "select", False, ["Ingreso", "Egreso", "Saldo inicial", "Retiro", "Aporte", "Otro"]),
            ("observaciones", "textarea", False),
        ],
    },
    "Banco Galicia VM": {
        "table": "banco_galicia_vm",
        "empresa": "VM",
        "tipo": "flujo",
        "descripcion": "Movimientos bancarios de Banco Galicia pertenecientes a VM.",
        "fields": [
            ("fecha", "date", True),
            ("concepto", "text", True),
            ("tipo_movimiento", "select", True, ["Crédito", "Débito", "Transferencia", "Débito automático", "Impuesto", "Otro"]),
            ("referencia", "text", False),
            ("ingreso", "money", False),
            ("egreso", "money", False),
            ("conciliado", "bool", False),
            ("observaciones", "textarea", False),
        ],
    },
    "Proveedores VM": {
        "table": "cuenta_corriente_vm",
        "empresa": "VM",
        "tipo": "cuenta_corriente",
        "descripcion": "Proveedores de VM: facturas, pagos y saldos en pesos y en dólares.",
        "notas_ia": ("Una fila por factura (fecha, proveedor, comprobante) con monto, pagado y saldo = lo que falta "
                     "pagar. «moneda» separa pesos (ARS) de dólares (USD): nunca sumar ARS con USD. «Proveedores a "
                     "pagar» = suma del saldo por proveedor y moneda. fecha_pago = cuándo se pagó. oculta = SI: fila "
                     "oculta en la planilla (historial, ya pagada)."),
        "fields": [
            ("fecha", "date", True),
            ("proveedor", "text", True),
            ("comprobante", "text", True),
            ("moneda", "select", True, ["ARS", "USD"]),
            ("monto", "money", True),
            ("pagado", "money", False),
            ("saldo", "money", False),
            ("fecha_pago", "date", False),
            ("vencimiento", "date", False),
            ("tipo", "select", False, ["A pagar", "A cobrar"]),
            ("observacion", "text", False),
            ("oculta", "text", False),
        ],
    },
    "Prácticas VM": {
        "table": "facturacion_vm",
        "empresa": "VM",
        "tipo": "facturacion",
        "descripcion": "Control de facturación de procedimientos/pacientes de Vitae Medical según planilla quirófano.",
        "fields": [
            ("mes", "date", True),
            ("afiliado", "text", True),
            ("obra_social", "text", True),
            ("procedimiento", "text", True),
            ("medico_responsable", "text", True),
            ("fecha_factura", "date", False),
            ("numero_factura", "text", False),
            ("vencimiento", "date", False),
            ("fecha_pago", "text", False),
            ("valor_pesos", "money", False),
            ("valor_usd", "money", False),
            ("estado", "select", True, ["Pendiente", "Completo", "Parcial", "Vencido", "Anulado"]),
            ("observaciones", "textarea", False),
        ],
    },
    "Facturación VMR": {
        "table": "arca_vmr",
        "empresa": "VMR",
        "tipo": "arca",
        "descripcion": "Facturas de ARCA de Vitae Medicina Reproductiva (Mis Comprobantes): sentido Emitida (a obras "
                       "sociales y pacientes) o Recibida (de proveedores). tipo (Factura A/B/C, Nota de Crédito…; las notas "
                       "de crédito vienen en negativo), punto_venta, numero, cae, doc_numero = CUIT de la otra parte, "
                       "contraparte = su nombre, moneda (ARS / USD: nunca sumar dólares con pesos), neto_gravado, iva, "
                       "total. Es el registro fiscal; la facturación de prácticas está en Prácticas VMR.",
        "fields": [
            ("sentido", "select", True, ["Emitida", "Recibida"]),
            ("fecha", "date", True),
            ("tipo", "text", True),
            ("punto_venta", "text", True),
            ("numero", "text", True),
            ("cae", "text", False),
            ("doc_numero", "text", False),
            ("contraparte", "text", False),
            ("moneda", "select", False, ["ARS", "USD"]),
            ("neto_gravado", "money", False),
            ("iva", "money", False),
            ("total", "money", True),
        ],
    },
    "Facturación VM": {
        "table": "arca_vm",
        "empresa": "VM",
        "tipo": "arca",
        "descripcion": "Facturas de ARCA de Vitae Medical (Mis Comprobantes): sentido Emitida o Recibida. tipo (las notas "
                       "de crédito vienen en negativo), punto_venta, numero, cae, doc_numero = CUIT de la otra parte, "
                       "contraparte, moneda (nunca sumar dólares con pesos), neto_gravado, iva, total. Es el registro "
                       "fiscal; la facturación de prácticas está en Prácticas VM.",
        "fields": [
            ("sentido", "select", True, ["Emitida", "Recibida"]),
            ("fecha", "date", True),
            ("tipo", "text", True),
            ("punto_venta", "text", True),
            ("numero", "text", True),
            ("cae", "text", False),
            ("doc_numero", "text", False),
            ("contraparte", "text", False),
            ("moneda", "select", False, ["ARS", "USD"]),
            ("neto_gravado", "money", False),
            ("iva", "money", False),
            ("total", "money", True),
        ],
    },
    "Deudas Impositivas VMR": {
        "table": "deudas_impositivas_vmr",
        "empresa": "VMR",
        "tipo": "deuda",
        "descripcion": "IVA, Ganancias, cargas sociales, autónomos, monotributo u otros impuestos VMR.",
        "fields": [
            ("fecha", "date", True),
            ("impuesto", "select", True, ["IVA", "Ganancias", "Ingresos Brutos", "SUSS", "Monotributo", "Autónomos", "Municipal", "Otro"]),
            ("periodo", "text", True),
            ("importe", "money", True),
            ("pagado", "money", False),
            ("vencimiento", "date", True),
            ("estado", "select", True, ["Pendiente", "Parcial", "Pagado", "Plan de pago", "Vencido"]),
            ("observaciones", "textarea", False),
        ],
    },
    "Deudas Impositivas VM": {
        "table": "deudas_impositivas_vm",
        "empresa": "VM",
        "tipo": "deuda",
        "descripcion": "IVA, Ganancias, cargas sociales, autónomos, monotributo u otros impuestos VM.",
        "fields": [
            ("fecha", "date", True),
            ("impuesto", "select", True, ["IVA", "Ganancias", "Ingresos Brutos", "SUSS", "Monotributo", "Autónomos", "Municipal", "Otro"]),
            ("periodo", "text", True),
            ("importe", "money", True),
            ("pagado", "money", False),
            ("vencimiento", "date", True),
            ("estado", "select", True, ["Pendiente", "Parcial", "Pagado", "Plan de pago", "Vencido"]),
            ("observaciones", "textarea", False),
        ],
    },
    "Planes de pagos y préstamos": {
        "table": "planes_pagos_prestamos",
        "empresa": "VITAE",
        "tipo": "deuda",
        "descripcion": "Planes AFIP/ARCA, bancos, financieras, préstamos internos y externos.",
        "fields": [
            ("fecha", "date", True),
            ("empresa", "select", True, ["VMR", "VM", "VITAE"]),
            ("acreedor", "text", True),
            ("detalle", "text", True),
            ("cuotas_totales", "int", False),
            ("cuotas_pagadas", "int", False),
            ("importe_total", "money", True),
            ("saldo", "money", True),
            ("proximo_vencimiento", "date", False),
            ("estado", "select", True, ["Activo", "Finalizado", "Mora", "Refinanciado"]),
            ("observaciones", "textarea", False),
        ],
    },
    "Pagos pendientes Vitae": {
        "table": "pagos_pendientes_vitae",
        "empresa": "VITAE",
        "tipo": "pago_pendiente",
        "descripcion": "Planilla mensual de lo que hay que pagar: qué se debe, qué se pagó y qué caja se hace cargo de cada gasto. Cada mes repite lo impago del anterior: la deuda actual es el saldo del último mes.",
        "fields": [
            ("mes", "text", True),
            ("categoria", "text", True),
            ("concepto", "text", True),
            ("periodo", "text", False),
            ("importe", "money", True),
            ("pagado", "money", False),
            ("saldo", "money", False),
            ("cubre", "select", False, ["VMR", "VM", "Gine Vitae"]),
            ("estado", "select", False, ["Pendiente", "Parcial", "Pagado", "Sin monto", "Referencia"]),
            ("observaciones", "textarea", False),
        ],
    },
    "Gastos comunes": {
        "table": "gastos_comunes",
        "empresa": "VITAE",
        "tipo": "gasto",
        "descripcion": "Gastos compartidos entre VMR y VM.",
        "fields": [
            ("fecha", "date", True),
            ("rubro", "select", True, ["Luz", "Agua", "Gas", "Internet", "Limpieza", "Mantenimiento", "Sueldos", "Insumos", "Alquiler", "Otro"]),
            ("concepto", "text", True),
            ("importe", "money", True),
            ("porcentaje_vmr", "number", False),
            ("porcentaje_vm", "number", False),
            ("pagado", "bool", False),
            ("observaciones", "textarea", False),
        ],
    },
    "Vencimientos": {
        "table": "vencimientos",
        "empresa": "VITAE",
        "tipo": "vencimiento",
        "descripcion": "Documentos, habilitaciones, pólizas, mantenimientos y dominios: cuándo vence cada uno y qué hay que renovar.",
        "fields": [
            ("documento", "text", True),
            ("vencimiento", "date", False),
            ("categoria", "select", False, ["Mantenimiento y seguridad", "Habilitaciones", "Seguros", "Web y dominios",
                                            "Convenios", "Personal", "Otros"]),
            ("renovacion", "select", False, ["", "Mensual", "Bimestral", "Trimestral", "Cuatrimestral", "Semestral",
                                             "Anual", "Cada 2 años", "Cada 3 años", "Cada 5 años", "Única"]),
            ("aviso_dias", "int", False),
            ("responsable", "text", False),
            ("estado", "select", False, ["", "En trámite", "Archivado"]),
            ("importe", "money", False),
            ("observaciones", "textarea", False),
        ],
    },
    "Mamografía": {
        "table": "mamografia",
        "empresa": "VITAE",
        "tipo": "unidad_negocio",
        "descripcion": "Unidad de Mamografía: facturación por el Círculo Médico de Salta, OSDE, presentaciones, ingresos, gastos y resultado.",
        "fields": [
            ("registro", "select", True, ["Factura CMS", "OSDE", "Presentación", "Ingreso", "Gasto"]),
            ("fecha", "date", False),
            ("detalle", "text", False),
            ("obra_social", "text", False),
            ("numero", "text", False),
            ("periodo", "text", False),
            ("mes_facturacion", "text", False),
            ("tipo_doc", "text", False),
            ("formulario", "text", False),
            ("cons", "text", False),
            ("cantidad", "int", False),
            ("importe", "money", False),
            ("medio", "text", False),
            ("categoria", "text", False),
            ("fecha_facturacion", "date", False),
            ("observaciones", "textarea", False),
        ],
    },
    "Valores Alquileres": {
        "table": "valores_alquileres",
        "empresa": "VITAE",
        "tipo": "contrato_valor",
        "descripcion": "Alquileres de consultorios: valor de cada médico por mes, servicio WPP, cobros, deudas y aumentos.",
        "fields": [
            ("medico", "text", True),
            ("periodo", "text", True),
            ("condicion", "select", True, ["Con cargo", "Sin cargo", "A cuenta", "Baja"]),
            ("alquiler", "money", False),
            ("servicio", "money", False),
            ("estado", "select", False, ["Pendiente", "Cobrado", "Parcial", "Compensado"]),
            ("cobrado", "money", False),
            ("fecha_cobro", "date", False),
            ("medio", "text", False),
            ("observaciones", "textarea", False),
        ],
    },
    "Inversiones": {
        "table": "inversiones",
        "empresa": "VITAE",
        "tipo": "inversion",
        "descripcion": "Inversores en la empresa (y prospectos). El cronograma está en inversiones_movimientos: "
                       "aportes de capital, intereses mensuales (pagado true/false) y devolución de capital al final "
                       "del plazo. Moneda por inversor: no sumar dólares con pesos.",
        "fields": [
            ("nombre", "text", True),
            ("estado", "select", True, ["Activo", "Prospecto", "Sin respuesta", "Descartado", "Finalizado"]),
            ("moneda", "select", True, ["USD", "ARS"]),
            ("tasa_mensual", "number", False),
            ("plazo_meses", "number", False),
            ("fecha_inicio", "date", False),
            ("contacto", "text", False),
            ("monto_potencial", "money", False),
            ("observaciones", "textarea", False),
        ],
    },
    "Tareas Pendientes": {
        "table": "tareas_pendientes",
        "empresa": "VITAE",
        "tipo": "tarea",
        "descripcion": "Tareas de Vitae como la planilla TAREAS PENDIENTES: fecha, tarea, prioridad (ALTA, MEDIA, "
                       "BAJA), estado (PENDIENTE, INCOMPLETO = abiertas; COMPLETO = hecha) y observaciones; "
                       "opcionales responsable y fecha_limite (vencida si está abierta y ya pasó).",
        "fields": [
            ("fecha", "date", False),
            ("tarea", "text", True),
            ("prioridad", "select", True, ["ALTA", "MEDIA", "BAJA"]),
            ("estado", "select", True, ["PENDIENTE", "INCOMPLETO", "COMPLETO"]),
            ("observaciones", "textarea", False),
            ("responsable", "text", False),
            ("fecha_limite", "date", False),
        ],
    },
    "Deuda total": {
        "table": "deuda_total_cortes",
        "empresa": "VITAE",
        "tipo": "deuda",
        "descripcion": "Cortes de deuda de VMR y VM como la planilla DEUDA TOTAL: una fila por corte (AAAA-MM), empresa, "
                       "grupo (ARCA, DGR, Sindicatos, Municipalidad, Bancos y préstamos, Proveedores, Edificio, "
                       "Honorarios, Otros), concepto, moneda e importe. El total de un corte es la suma de sus conceptos "
                       "por moneda (nunca sumar USD con ARS). Las filas con grupo CONTROL son el TOTAL que decía la "
                       "planilla, sólo para comparar: no se suman.",
        "fields": [
            ("corte", "text", True),
            ("empresa", "select", True, ["VMR", "VM"]),
            ("grupo", "select", True, ["ARCA", "DGR", "Sindicatos", "Municipalidad", "Bancos y préstamos",
                                       "Proveedores", "Edificio", "Honorarios", "Otros"]),
            ("concepto", "text", True),
            ("moneda", "select", True, ["ARS", "USD"]),
            ("importe", "money", True),
            ("nota", "text", False),
        ],
    },
    "Contratos": {
        "table": "contratos",
        "empresa": "VITAE",
        "tipo": "contrato",
        "descripcion": "Contratos con profesionales, proveedores, alquileres, servicios y convenios.",
        "fields": [
            ("fecha", "date", True),
            ("empresa", "select", True, ["VMR", "VM", "VITAE"]),
            ("contraparte", "text", True),
            ("tipo_contrato", "select", True, ["Profesional", "Proveedor", "Alquiler", "Servicio", "Convenio", "Otro"]),
            ("detalle", "text", True),
            ("inicio", "date", False),
            ("fin", "date", False),
            ("valor", "money", False),
            ("estado", "select", True, ["Vigente", "Vencido", "A renovar", "Finalizado"]),
            ("archivo_link", "text", False),
            ("observaciones", "textarea", False),
        ],
    },
    "Honorarios Médicos VMR": {
        "table": "honorarios_medicos",
        "empresa": "VITAE",
        "tipo": "honorario",
        "descripcion": "Honorarios por médico, prestación, estado de pago y empresa.",
        "fields": [
            ("fecha", "date", True),
            ("empresa", "select", True, ["VMR", "VM", "VITAE"]),
            ("medico", "text", True),
            ("paciente", "text", False),
            ("procedimiento", "text", True),
            ("importe", "money", True),
            ("pagado", "money", False),
            ("fecha_pago", "date", False),
            ("estado", "select", True, ["Pendiente", "Parcial", "Pagado"]),
            ("observaciones", "textarea", False),
        ],
    },
    "Farmacia": {

        "empresa": "VITAE",

        "table": "farmacia",

        "descripcion": (

            "Control profesional de medicamentos, "

            "insumos, vencimientos y existencias."

        ),

        "fields": [],

    },
    "Gine Vitae": {
        "table": "gine_vitae",
        "empresa": "VM",
        "tipo": "unidad_medica",
        "descripcion": "Gestión de pacientes, prácticas, derivaciones y cirugías de la unidad Gine Vitae.",
        "fields": [
            ("fecha", "date", True),
            ("paciente", "text", True),
            ("dni", "text", False),
            ("telefono", "text", False),
            ("medico", "text", False),
            ("obra_social", "text", False),
            ("practica", "select", True, ["Consulta", "Control anual", "PAP", "Colposcopía", "HPV", "Ecografía", "Histeroscopía", "LEEP", "DIU", "Cirugía", "Otro"]),
            ("estado", "select", True, ["Pendiente", "Turno dado", "Realizado", "Derivado a quirófano", "Cancelado"]),
            ("importe", "money", False),
            ("cobrado", "money", False),
            ("proxima_accion", "text", False),
            ("observaciones", "textarea", False),
        ],
    },
}