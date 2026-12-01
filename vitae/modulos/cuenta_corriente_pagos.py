"""Pagos de Cuenta corriente VMR / VM vinculados con las cajas y los bancos.

Cada pago a un proveedor queda registrado en su pestaña ``<cuenta corriente>_pagos`` y, según cómo se pagó,
sale solo de la caja o del banco de la MISMA empresa (VMR nunca toca cajas de VM ni al revés):

- Efectivo → Caja VMR (caja interna Efectivo) / Caja VM.
- Mercado Pago (sólo VMR) → Caja VMR, caja interna Mercado Pago.
- Banco → Banco Galicia VM (siempre en pesos: una factura en dólares se paga con la cotización del día y sale
  el importe en pesos). En VMR el pago por banco sólo queda anotado: Banco Macro VMR se carga únicamente con su
  extracto (Ramiro, dic-2026).
- Otro, sin descontar → salda la factura sin tocar ninguna caja.

El movimiento de la caja lleva ``[CC:<id del pago>]`` en observaciones: así nunca se carga dos veces y al
anular el pago se saca de la caja y vuelve el saldo a la factura.
"""
from __future__ import annotations

import uuid
from typing import Any

import pandas as pd

from vitae.modulos import caja as cj

EFECTIVO = "Efectivo"
BANCO = "Banco"
MERCADO_PAGO = "Mercado Pago"
OTRO = "Otro, sin descontar"
ACTIVO = "Activo"
ANULADO = "Anulado"

# forma → (pestaña, caja interna, nombre para mostrar, medio en la caja)
DESDE: dict[str, dict[str, tuple[str, str, str, str]]] = {
    "cuenta_corriente_vmr": {
        EFECTIVO: ("caja_vmr", cj.EFECTIVO, "Caja VMR", "Efectivo"),
        MERCADO_PAGO: ("caja_vmr", cj.MERCADO_PAGO, "Caja VMR · Mercado Pago", "Mercado Pago"),
    },
    "cuenta_corriente_vm": {
        EFECTIVO: ("caja_vm", cj.EFECTIVO, "Caja VM", "Efectivo"),
        BANCO: ("banco_galicia_vm", cj.EFECTIVO, "Banco Galicia VM", "Transferencia"),
    },
}
SOLO_PESOS = {BANCO, MERCADO_PAGO}
# formas que no escriben en ninguna caja (el banco figura después con su extracto)
SIN_CAJA: dict[str, list[str]] = {"cuenta_corriente_vmr": [BANCO]}
BANCOS_DE_ANTES = {"banco_macro_vmr"}  # pagos viejos que sí escribían ahí

COLUMNAS = ["id", "fecha", "factura_id", "proveedor", "comprobante", "tipo", "moneda", "importe", "forma",
            "destino", "caja_interna", "moneda_salida", "importe_salida", "cotizacion", "estado", "usuario",
            "creado_el", "anulado_por", "anulado_el", "motivo"]


def tabla_pagos(tabla: str) -> str:
    return f"{tabla}_pagos"


def formas(tabla: str) -> list[str]:
    f = [*DESDE.get(tabla, {}), *SIN_CAJA.get(tabla, []), OTRO]
    orden = [EFECTIVO, BANCO, MERCADO_PAGO, OTRO]
    return sorted(f, key=lambda x: orden.index(x) if x in orden else len(orden))


def destino(tabla: str, forma: str) -> tuple[str, str, str, str] | None:
    return DESDE.get(tabla, {}).get(forma)


def tablas_destino(tabla: str) -> list[str]:
    """Cajas a leer para registrar y anular (incluye el banco donde escribían los pagos de antes)."""
    viejos = BANCOS_DE_ANTES if tabla == "cuenta_corriente_vmr" else set()
    return sorted({v[0] for v in DESDE.get(tabla, {}).values()} | viejos)


def ref(pid: str) -> str:
    return f"[CC:{pid}]"


def _txt(v: Any) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()


def _num(v: Any) -> float:
    try:
        return float(str(v).replace(",", ".")) if _txt(v) else 0.0
    except ValueError:
        return 0.0


def normalizar(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    for c in COLUMNAS:
        if c not in x.columns:
            x[c] = ""
    x = x[COLUMNAS + [c for c in x.columns if c not in COLUMNAS]].fillna("").astype(str)
    x = x[x["id"].str.strip() != ""].reset_index(drop=True)
    x["estado"] = x["estado"].where(x["estado"].str.strip() != "", ACTIVO)
    return x


def disponible(raw_caja: pd.DataFrame | None, tabla_caja: str, interna: str, moneda: str,
               hoy: pd.Timestamp | None = None) -> float:
    """Saldo de la planilla del mes (como lo muestra la caja), de la caja interna si corresponde."""
    if not isinstance(raw_caja, pd.DataFrame) or raw_caja.empty:
        return 0.0
    d = cj.preparar(raw_caja, dolar_por_texto=tabla_caja == "caja_vmr")
    if len(cj.cajas_internas(tabla_caja)) > 1 and tabla_caja.startswith("caja_"):
        d = cj.de_caja(d, interna)
    mes = str(pd.Period(hoy if hoy is not None else pd.Timestamp.today(), freq="M"))
    return cj.saldo_planilla(d, mes, moneda)


def validar(moneda_factura: str, forma: str, en_pesos: bool, cotizacion: float) -> str:
    if moneda_factura == "USD" and forma in SOLO_PESOS and not en_pesos:
        return f"Por {forma.lower()} se paga en pesos: poné la cotización del día."
    if moneda_factura == "USD" and en_pesos and cotizacion <= 0:
        return "Poné la cotización del día para pasar los dólares a pesos."
    return ""


def _fila_caja(raw: pd.DataFrame, *, tabla: str, forma: str, fecha: Any, proveedor: str, comprobante: str,
               importe: float, moneda: str, cobro: bool, pid: str, nota: str) -> pd.DataFrame:
    _, interna, _, medio = DESDE[tabla][forma]
    concepto = f"{'COBRO' if cobro else 'PAGO'} {proveedor} · {comprobante}".strip(" ·")
    obs = " · ".join(p for p in (f"Cuenta corriente {ref(pid)}", nota) if p)
    out = cj.fila_nueva(raw, fecha=fecha, concepto=concepto, entrada=importe if cobro else 0.0,
                        salida=0.0 if cobro else importe, moneda=moneda, medio=medio, observaciones=obs,
                        caja=interna, categoria="Ingreso" if cobro else "Egreso")
    if "tipo_movimiento" in out.columns:  # Banco Macro VMR (planilla vieja)
        out.iloc[-1, out.columns.get_loc("tipo_movimiento")] = "Crédito" if cobro else "Débito"
    return out


def registrar(d: pd.DataFrame, pagos_raw: pd.DataFrame | None, cajas: dict[str, pd.DataFrame | None],
              pagos: dict[str, float], *, tabla: str, fecha: Any, forma: str, usuario: str,
              en_pesos: bool = False, cotizacion: float = 0.0, ahora: str = ""
              ) -> tuple[pd.DataFrame | None, pd.DataFrame | None, dict[str, pd.DataFrame], int, str]:
    """Registra los pagos (id de factura → importe en la moneda de la factura): salda las facturas, anota
    cada pago y, si la forma lo pide, saca la plata de la caja o del banco de la misma empresa."""
    from vitae.modulos import cuenta_corriente as cc

    if forma not in formas(tabla):
        return None, None, {}, 0, "Esa forma de pago no corresponde a esta empresa."
    x = cc.normalizar(cc.para_guardar(d)) if "_clave" in d.columns else cc.normalizar(d)
    p = normalizar(pagos_raw)
    nuevas: dict[str, pd.DataFrame] = {}
    filas, aplicar = [], {}
    fecha_ts = cc.una_fecha(fecha)
    fecha_iso = fecha_ts.strftime("%Y-%m-%d") if pd.notna(fecha_ts) else ""
    sello = ahora or pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
    for fid, imp in pagos.items():
        sel = x.index[x["id"].eq(fid)]
        if not len(sel) or not imp or imp <= 0:
            continue
        f = x.loc[sel[0]]
        imp = round(min(float(imp), float(f["saldo"])) if float(f["saldo"]) > 0.004 else float(imp), 2)
        if imp <= 0:
            continue
        err = validar(f["moneda"], forma, en_pesos, cotizacion)
        if err:
            return None, None, {}, 0, err
        pasa = f["moneda"] == "USD" and en_pesos
        mon_sal = "ARS" if pasa else f["moneda"]
        imp_sal = round(imp * cotizacion, 2) if pasa else imp
        pid = f"CCP-{uuid.uuid4().hex[:10]}"
        dest = destino(tabla, forma)
        if dest:
            t_caja = dest[0]
            base = nuevas.get(t_caja)
            if base is None:
                base = cajas.get(t_caja)
                base = base.copy() if isinstance(base, pd.DataFrame) else pd.DataFrame()
            nota = f"US$ {imp:,.2f} a {cotizacion:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") if pasa else ""
            nuevas[t_caja] = _fila_caja(base, tabla=tabla, forma=forma, fecha=fecha_iso, proveedor=f["proveedor"],
                                        comprobante=f["comprobante"], importe=imp_sal, moneda=mon_sal,
                                        cobro=f["tipo"] == "A cobrar", pid=pid, nota=nota)
        filas.append({"id": pid, "fecha": fecha_iso, "factura_id": fid, "proveedor": f["proveedor"],
                      "comprobante": f["comprobante"], "tipo": f["tipo"], "moneda": f["moneda"], "importe": f"{imp:.2f}",
                      "forma": forma, "destino": dest[0] if dest else "", "caja_interna": dest[1] if dest else "",
                      "moneda_salida": mon_sal if dest else "", "importe_salida": f"{imp_sal:.2f}" if dest else "",
                      "cotizacion": f"{cotizacion:.2f}" if pasa else "", "estado": ACTIVO, "usuario": usuario,
                      "creado_el": sello, "anulado_por": "", "anulado_el": "", "motivo": ""})
        aplicar[fid] = imp
    if not filas:
        return None, None, {}, 0, ""
    nuevo, n = cc.registrar_pagos(x, aplicar, fecha)
    p = pd.concat([p, pd.DataFrame(filas)], ignore_index=True).fillna("").astype(str)
    return nuevo, p, nuevas, n, ""


def anular(d: pd.DataFrame, pagos_raw: pd.DataFrame | None, cajas: dict[str, pd.DataFrame | None], pid: str, *,
           usuario: str, motivo: str = "", ahora: str = ""
           ) -> tuple[pd.DataFrame | None, pd.DataFrame | None, dict[str, pd.DataFrame], str]:
    """Anula un pago: la factura vuelve a tener ese saldo y el movimiento sale de la caja o el banco."""
    from vitae.modulos import cuenta_corriente as cc

    p = normalizar(pagos_raw)
    m = p.index[p["id"].eq(pid)]
    if not len(m):
        return None, None, {}, "No encontré el pago."
    i = m[0]
    if p.at[i, "estado"] == ANULADO:
        return None, None, {}, "Ese pago ya está anulado."
    x = cc.normalizar(cc.para_guardar(d)) if "_clave" in d.columns else cc.normalizar(d)
    sel = x.index[x["id"].eq(p.at[i, "factura_id"])]
    if len(sel):
        j = sel[0]
        x.at[j, "pagado"] = round(max(float(x.at[j, "pagado"]) - _num(p.at[i, "importe"]), 0.0), 2)
        x.at[j, "saldo"] = round(max(float(x.at[j, "monto"]) - float(x.at[j, "pagado"]), 0.0), 2)
        if x.at[j, "pagado"] < 0.005:
            x.at[j, "_pago"] = pd.NaT
    nuevas: dict[str, pd.DataFrame] = {}
    t_caja = p.at[i, "destino"]
    raw = cajas.get(t_caja) if t_caja else None
    if isinstance(raw, pd.DataFrame) and len(raw):  # nunca se escribe una caja que no se pudo leer
        marca = raw.apply(lambda r: any(ref(pid) in _txt(v) for v in r), axis=1)
        if marca.any():
            nuevas[t_caja] = raw[~marca].reset_index(drop=True)
    p.at[i, "estado"] = ANULADO
    p.at[i, "anulado_por"] = usuario
    p.at[i, "anulado_el"] = ahora or pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
    p.at[i, "motivo"] = motivo.strip()
    return cc.normalizar(cc.para_guardar(x)), p, nuevas, ""


def pendientes_en_caja(pagos_raw: pd.DataFrame | None, cajas: dict[str, pd.DataFrame | None]) -> list[str]:
    """Pagos activos que deberían estar en una caja y no están (por ejemplo, si alguien borró la fila)."""
    p = normalizar(pagos_raw)
    faltan = []
    for _, f in p[(p["estado"] == ACTIVO) & (p["destino"] != "") & ~p["destino"].isin(BANCOS_DE_ANTES)].iterrows():
        raw = cajas.get(f["destino"])
        if not isinstance(raw, pd.DataFrame) or not any(ref(f["id"]) in _txt(v) for c in raw.columns for v in raw[c]):
            faltan.append(f["id"])
    return faltan
