"""Farmacia: varios lotes (con su vencimiento) por artículo y por stock (Quirófano / Farmacia).

Ramiro: «puedo tener 10 ketorolac con 3 vencimientos distintos».

- Pestaña ``farmacia_lotes``: un renglón por artículo × stock × lote × vencimiento con su cantidad.
- El stock del artículo (``stock_quirofano`` / ``stock_farmacia`` en ``farmacia``) es la suma de sus lotes. El resto de
  Farmacia (consumos, provisiones de la Foja, ingresos, transferencias) sigue moviendo ese total; los lotes lo
  acompañan solos (``conciliar``): lo que baja se descuenta del lote que **vence primero**; lo que sube entra en el
  lote y vencimiento que tiene el artículo (el que se cargó con el ingreso) o en uno nuevo.
- En el artículo (``lote_<stock>`` / ``vencimiento_<stock>``) queda el lote que vence primero: así Stock y las
  alertas de vencimiento muestran el más próximo.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import pandas as pd

TABLA = "farmacia_lotes"
COLUMNAS = ["id", "id_articulo", "sector", "lote", "vencimiento", "cantidad", "actualizado_por", "actualizado_el"]
SECTORES = ("quirofano", "farmacia")


def _txt(v: Any) -> str:
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    s = str(v).strip()
    return "" if s.lower() in {"nan", "none", "nat"} else s


def _num(v: Any) -> float:
    try:
        x = float(str(v).replace(",", ".")) if _txt(v) else 0.0
        return 0.0 if x != x else x
    except ValueError:
        return 0.0


def vencimiento(v: Any) -> str:
    """«10/2026», «10-26», «31/10/2026», «2026-10-31», fecha → «AAAA-MM-DD» ('' si está vacío; None si no se entiende)."""
    from vitae.modulos.medicamentos import vencimiento as _venc

    if not _txt(v):
        return ""
    f = _venc(v)
    return None if pd.isna(f) else pd.Timestamp(f).strftime("%Y-%m-%d")  # type: ignore[return-value]


def venc_txt(v: Any) -> str:
    from vitae.modulos.medicamentos import _venc_txt

    return _venc_txt(v) if _txt(v) else ""


def nuevo_id() -> str:
    return f"LT-{uuid.uuid4().hex[:10].upper()}"


def id_estable(*partes: Any) -> str:
    """Id de un lote que todavía no está guardado: siempre el mismo para los mismos datos. Si cambiara en cada
    recarga de la pantalla, lo corregido en el Recuento quedaría atado a un renglón que ya no existe."""
    import hashlib

    return "LT-" + hashlib.sha1("|".join(_txt(p) for p in partes).encode("utf-8")).hexdigest()[:10].upper()


def normalizar(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    for c in COLUMNAS:
        if c not in x.columns:
            x[c] = ""
    x = x[COLUMNAS].astype(object).where(lambda d: d.notna(), "")
    for c in COLUMNAS:
        x[c] = x[c].map(_txt)
    x = x[(x["id_articulo"] != "") & x["sector"].isin(SECTORES)].reset_index(drop=True)
    sin = x["id"] == ""
    if sin.any():
        x.loc[sin, "id"] = [id_estable("sin-id", i, r["id_articulo"], r["sector"], r["lote"], r["vencimiento"])
                            for i, r in x[sin].iterrows()]
    x["vencimiento"] = [vencimiento(v) or "" for v in x["vencimiento"]]
    x["lote"] = x["lote"].str.upper()
    x["cantidad"] = x["cantidad"].map(_num)
    return x


def _orden_fefo(x: pd.DataFrame) -> pd.DataFrame:
    """El que vence primero adelante; los sin vencimiento al final."""
    return x.assign(_v=x["vencimiento"].replace("", "9999-12-31")).sort_values(["_v", "lote"]).drop(columns="_v")


def conciliar(stock: pd.DataFrame, lotes: pd.DataFrame | None, *, usuario: str = "", ahora: str = "") -> pd.DataFrame:
    """Lotes que suman exactamente el stock de cada artículo y sector (ver arriba)."""
    sello = ahora or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lt = normalizar(lotes)
    if stock is None or stock.empty:
        return lt.iloc[0:0]
    ids = set(stock["id_articulo"].map(_txt))
    lt = lt[lt["id_articulo"].isin(ids)]
    salida = []
    por = {k: g for k, g in lt.groupby(["id_articulo", "sector"])} if len(lt) else {}
    for _, art in stock.iterrows():
        aid = _txt(art.get("id_articulo"))
        if not aid:
            continue
        for sec in SECTORES:
            objetivo = max(_num(art.get(f"stock_{sec}")), 0.0)
            g = por.get((aid, sec))
            g = _orden_fefo(g.copy()) if g is not None else lt.iloc[0:0].copy()
            total = float(g["cantidad"].sum()) if len(g) else 0.0
            if abs(total - objetivo) > 1e-9:
                if total > objetivo:  # se usó: sale del que vence primero
                    falta = total - objetivo
                    for i in g.index:
                        if falta <= 1e-9:
                            break
                        q = g.at[i, "cantidad"]
                        saca = min(q, falta)
                        g.at[i, "cantidad"] = q - saca
                        g.at[i, "actualizado_el"], g.at[i, "actualizado_por"] = sello, usuario or "automático"
                        falta -= saca
                else:  # entró: al lote que tiene cargado el artículo (o uno nuevo)
                    suma = objetivo - total
                    lote = _txt(art.get(f"lote_{sec}")).upper()
                    venc = vencimiento(art.get(f"vencimiento_{sec}")) or ""
                    igual = g[(g["lote"] == lote) & (g["vencimiento"] == venc)]
                    if len(igual):
                        i = igual.index[0]
                        g.at[i, "cantidad"] = g.at[i, "cantidad"] + suma
                        g.at[i, "actualizado_el"], g.at[i, "actualizado_por"] = sello, usuario or "automático"
                    else:
                        g = pd.concat([g, pd.DataFrame([{
                            "id": id_estable(aid, sec, lote, venc), "id_articulo": aid, "sector": sec, "lote": lote,
                            "vencimiento": venc,
                            "cantidad": suma, "actualizado_por": usuario or "automático", "actualizado_el": sello}])],
                            ignore_index=True)
            salida.append(g[g["cantidad"] > 1e-9])
    out = pd.concat(salida, ignore_index=True) if salida else lt.iloc[0:0]
    return out[COLUMNAS].reset_index(drop=True)


def primero(lotes: pd.DataFrame, id_articulo: str, sector: str) -> tuple[str, str] | None:
    """(lote, vencimiento) del lote con stock que vence primero."""
    g = lotes[(lotes["id_articulo"] == id_articulo) & (lotes["sector"] == sector) & (lotes["cantidad"] > 1e-9)]
    if g.empty:
        return None
    r = _orden_fefo(g).iloc[0]
    return r["lote"], r["vencimiento"]


def sincronizar_campos(stock: pd.DataFrame, lotes: pd.DataFrame) -> pd.DataFrame:
    """En el artículo queda el lote que vence primero (sólo los que tienen lotes)."""
    s = stock.copy()
    for sec in SECTORES:
        cl, cv = f"lote_{sec}", f"vencimiento_{sec}"
        for c in (cl, cv):
            if c not in s.columns:
                s[c] = ""
            s[c] = s[c].astype(object)
        for i, aid in zip(s.index, s["id_articulo"].map(_txt)):
            p = primero(lotes, aid, sec)
            if p is not None:
                s.at[i, cl], s.at[i, cv] = p
    return s


def al_guardar_stock(antes: pd.DataFrame | None, nuevo: pd.DataFrame, lotes: pd.DataFrame | None, *,
                     usuario: str = "", ahora: str = "") -> tuple[pd.DataFrame, pd.DataFrame]:
    """Lo que hace Farmacia al guardar el stock: los lotes acompañan el total y el artículo muestra el más próximo.
    Si se corrigió a mano el lote o vencimiento de un artículo que tiene un solo lote (sin cambiar la cantidad), se
    corrige ese lote. → (stock, lotes)."""
    from vitae.modulos import foja_farmacia as ff

    a = ff.stock(antes) if isinstance(antes, pd.DataFrame) and len(antes) else None
    lt = normalizar(lotes)
    if a is not None and len(lt):
        previo = {(_txt(r["id_articulo"])): r for _, r in a.iterrows()}
        for _, r in nuevo.iterrows():
            aid = _txt(r.get("id_articulo"))
            v = previo.get(aid)
            if v is None:
                continue
            for sec in SECTORES:
                if abs(_num(v.get(f"stock_{sec}")) - _num(r.get(f"stock_{sec}"))) > 1e-9:
                    continue
                lote_n, venc_n = _txt(r.get(f"lote_{sec}")).upper(), vencimiento(r.get(f"vencimiento_{sec}")) or ""
                lote_a, venc_a = _txt(v.get(f"lote_{sec}")).upper(), vencimiento(v.get(f"vencimiento_{sec}")) or ""
                if (lote_n, venc_n) == (lote_a, venc_a):
                    continue
                g = lt[(lt["id_articulo"] == aid) & (lt["sector"] == sec)]
                if len(g) == 1:
                    lt.loc[g.index, ["lote", "vencimiento"]] = [lote_n, venc_n]
    lt2 = conciliar(nuevo, lt, usuario=usuario, ahora=ahora)
    return sincronizar_campos(nuevo, lt2), lt2


def iguales(a: pd.DataFrame | None, b: pd.DataFrame | None) -> bool:
    x, y = normalizar(a), normalizar(b)
    if len(x) != len(y):
        return False
    cols = ["id", "id_articulo", "sector", "lote", "vencimiento", "cantidad"]
    return x[cols].sort_values("id").reset_index(drop=True).equals(y[cols].sort_values("id").reset_index(drop=True))
