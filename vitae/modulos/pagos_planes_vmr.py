"""Pagos pendientes ↔ Planes de pagos y préstamos VMR (Ramiro, 4/12/2026).

El renglón «Planes de pagos y préstamos · Vitae Medicina Reproductiva» de cada planilla mensual toma el monto y lo
pagado de Planes de pagos (sólo VMR; VM no se mezcla) y muestra el detalle de cada cuota:

- Cuotas de la planilla del mes: las de ese mes más las de meses anteriores que seguían sin pagar.
- Pagada: marcada en Planes (con fecha de pago hasta ese mes). Una atrasada que se pagó en el mes figura pagada ahí.
- Registrar el pago en Pagos pendientes marca esas cuotas como pagadas en Planes (y al revés: lo que se marca en
  Planes se ve en Pagos pendientes).
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

import pandas as pd

from vitae.modulos import pagos_pendientes as pp
from vitae.modulos import planes as pl

EMPRESA = "VMR"
COLS = ["id", "acreedor", "identificador", "unidad", "periodo", "importe", "estado", "pagada", "fecha_pago"]


def _mes_fecha(t: Any) -> str:
    t = pp._texto(t)
    if not t:
        return ""
    f = pd.to_datetime(t[:10], errors="coerce") if re.match(r"^\d{4}-\d{1,2}", t) else \
        pd.to_datetime(t, dayfirst=True, errors="coerce")
    return "" if pd.isna(f) else str(pd.Period(f, freq="M"))


def cuotas_del_mes(planes_raw: pd.DataFrame | None, mes: str) -> pd.DataFrame:
    """Cuotas VMR que van en la planilla de ``mes`` (AAAA-MM), en orden de período."""
    if not re.fullmatch(r"\d{4}-\d{2}", str(mes or "")):
        return pd.DataFrame(columns=COLS)
    c = pl.cuotas(pl.normalizar(planes_raw))
    c = c[c["empresa"] == EMPRESA]
    if c.empty:
        return pd.DataFrame(columns=COLS)
    fp = c["fecha_pago"].map(_mes_fecha)
    pagada_ok = c["estado"] == pl.PAGADA
    pagada_en_mes = pagada_ok & ((fp == "") | (fp <= mes))
    previas = (c["periodo"] < mes) & (~pagada_ok | (fp >= mes))
    x = c[(c["periodo"] == mes) | previas].assign(_pag=pagada_en_mes)
    out = pd.DataFrame({
        "id": x["id_registro"], "acreedor": x["acreedor"], "identificador": x["identificador"], "unidad": x["unidad"],
        "periodo": x["periodo"], "importe": x["importe_cuota"].astype(float),
        "estado": [pl.PAGADA if p else ("Atrasada" if per < mes and e == pl.PENDIENTE else
                                        (e if e == pl.IMPAGA else pl.PENDIENTE))
                   for p, per, e in zip(x["_pag"], x["periodo"], x["estado"])],
        "pagada": x["_pag"].astype(bool), "fecha_pago": x["fecha_pago"]})
    return out.sort_values(["periodo", "acreedor", "identificador"], kind="stable").reset_index(drop=True)


def vincular(d: pd.DataFrame, planes_raw: pd.DataFrame | None) -> pd.DataFrame:
    """Pagos pendientes (normalizado) con el renglón de planes VMR de cada mes calculado desde Planes; el detalle
    queda en la columna ``_planes`` (lista de cuotas)."""
    if d is None or d.empty:
        return d
    out = d.copy()
    out["_planes"] = [None] * len(out)
    hechos: set[str] = set()
    for i, f in out.iterrows():
        if not pp.es_renglon_planes_vmr(f) or f["mes"] in hechos:
            continue
        hechos.add(f["mes"])
        q = cuotas_del_mes(planes_raw, f["mes"])
        imp = round(float(q["importe"].sum()), 2)
        pag = round(float(q.loc[q["pagada"], "importe"].sum()), 2)
        out.at[i, "importe"], out.at[i, "pagado"] = imp, pag
        out.at[i, "saldo"] = max(round(imp - pag, 2), 0.0)
        out.at[i, "estado"] = pp.estado_de(imp, pag, f["categoria"])
        if re.fullmatch(r"\d{4}-\d{2}", str(f["mes"])):
            out.at[i, "periodo"] = f"{int(f['mes'][5:])}/{f['mes'][2:4]}"
        out.at[i, "_planes"] = q.to_dict("records")
    return out


def pagar(planes_raw: pd.DataFrame | None, cuotas: list[dict[str, Any]], cuando: date) -> pd.DataFrame:
    """Marca esas cuotas (de ``cuotas_del_mes``) como pagadas en Planes, con fecha dd/mm/aaaa → pestaña lista para
    guardar. Se buscan por id y, si la pestaña no tenía ids, por plan y período."""
    d = pl.normalizar(planes_raw)
    ids = set(d["id_registro"])
    elegidas = []
    for q in cuotas:
        if q["id"] in ids:
            elegidas.append(q["id"])
            continue
        m = d[(d["empresa"] == EMPRESA) & (d["registro_clase"] == pl.CUOTA) & (d["acreedor"] == q["acreedor"])
              & (d["identificador"] == q["identificador"]) & (d["unidad"] == q["unidad"]) & (d["periodo"] == q["periodo"])]
        elegidas += list(m["id_registro"])
    return pl.para_guardar(pl.marcar(d, elegidas, pl.PAGADA, cuando.strftime("%d/%m/%Y")))
