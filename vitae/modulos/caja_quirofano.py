"""Caja Quirófano (VM, sólo efectivo): igual que Caja Administración, pero de Vitae Medical.

- Ingresos con recibo (numeración propia 00001…), pesos y dólares por separado (dólares con la cotización
  del día escrita a mano). Sale la **rendición a Germán** (usuario gvaldez) y, desde dic-2026, las **salidas**:
  pagos a instrumentadores, circulante o enfermera (con la cirugía de Agenda Quirófano) y compras en efectivo a
  proveedores (no tocan Proveedores VM).
- La rendición queda «pendiente de confirmar» hasta que Germán toca «Recibido»; recién ahí entra como ingreso
  en **Caja VM** (concepto «RENDICIÓN CAJA QUIRÓFANO», con la referencia de la rendición; nunca dos veces).
- Mismo historial de cambios, anulaciones, análisis mes a mes e importación de Excel que Caja Administración.

No se copia el código: se carga el de Caja Administración con otros datos (``_CFG_CAJA``), así cualquier
mejora de una caja vale para las dos.
"""
from __future__ import annotations

import importlib.util
import sys
from typing import Any

from vitae.modulos import caja_administracion as _base

CONFIG: dict[str, Any] = {
    "nombre": "Caja Quirófano",
    "tabla": "caja_quirofano",
    "tabla_historial": "caja_quirofano_historial",
    "tabla_destino": "caja_vm",
    "destino": "Caja VM",
    "destino_largo": "Caja VM",
    "editores": {"gvaldez", "rchar"},
    "quien": "Germán",
    "empresa": "Vitae Medical",
    "prefijo_id": "CQ",
    "clave": "cq",
    "concepto_rendicion": "RENDICIÓN CAJA QUIRÓFANO",
    "salidas": True,  # pagos al personal de la cirugía y compras a proveedores en efectivo (Ramiro, dic-2026)
}
USUARIOS_RENDICION = {"gvaldez"}  # a quien se le rinde (además, rchar ve y corrige todo)


def _cargar() -> Any:
    nombre = f"{__name__}._caja"
    spec = importlib.util.spec_from_file_location(nombre, _base.__file__)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    mod.__dict__["_CFG_CAJA"] = CONFIG
    sys.modules[nombre] = mod
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


_caja = _cargar()
globals().update({k: v for k, v in vars(_caja).items() if not k.startswith("__") and k not in {"_CFG", "_CFG_CAJA"}})
