"""Foja Quirúrgica ↔ Farmacia: medicamentos y descartables usados en la cirugía.

Al confirmar la parte «Medicamentos y descartables» se registra una **Provisión a paciente** en Farmacia (igual que
la que se carga a mano en Farmacia → Provisión por paciente) y se descuenta el **Stock Quirófano**. Al reabrirla se
registra la **Anulación de provisión** y el stock vuelve. ``id_provision`` = ``FQ-<N° de foja>``.

Las pestañas ``farmacia`` (catálogo con los dos stocks) y ``farmacia_movimientos`` se leen y escriben con los nombres
de columna normalizados, como hace el módulo Farmacia al guardar.
"""
from __future__ import annotations

import unicodedata
import uuid
from datetime import datetime
from typing import Any

import pandas as pd

T_STOCK = "farmacia"
T_MOV = "farmacia_movimientos"
PROVISION, ANULACION = "Provisión a paciente", "Anulación de provisión"
COL_MOV = ["id_movimiento", "id_provision", "fecha", "hora", "sector", "tipo", "id_articulo", "articulo", "cantidad",
           "stock_anterior", "stock_nuevo", "sector_destino", "stock_destino_anterior", "stock_destino_nuevo", "lote",
           "vencimiento", "paciente", "documento", "historia_clinica", "procedimiento", "cirujano", "anestesista",
           "responsable", "motivo", "observaciones"]
_ALIAS = {"id": "id_articulo", "producto": "articulo", "insumo": "articulo", "medicamento": "articulo",
          "nombre": "articulo", "stock_qx": "stock_quirofano", "stock_quirofano_actual": "stock_quirofano"}


class ErrorFarmacia(Exception):
    pass


def _col(valor: Any) -> str:
    t = unicodedata.normalize("NFKD", str(valor or "").strip().lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    for a, b in {" ": "_", "-": "_", "/": "_", ".": "", "(": "", ")": "", "°": "", "º": ""}.items():
        t = t.replace(a, b)
    while "__" in t:
        t = t.replace("__", "_")
    return t.strip("_")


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


def _si(v: Any) -> bool:
    return _txt(v).lower() not in {"false", "0", "no", "falso"}


def stock(raw: pd.DataFrame | None) -> pd.DataFrame:
    """La pestaña de Farmacia con columnas normalizadas (como la guarda Farmacia)."""
    d = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    d = d.astype(object).rename(columns={c: _col(c) for c in d.columns})
    for a, b in _ALIAS.items():
        if a in d.columns and b not in d.columns:
            d = d.rename(columns={a: b})
    for c in ("id_articulo", "articulo", "categoria", "unidad", "lote_quirofano", "vencimiento_quirofano", "activo",
              "ultima_actualizacion"):
        if c not in d.columns:
            d[c] = ""
    if "stock_quirofano" not in d.columns:
        d["stock_quirofano"] = 0.0
    sin = d["id_articulo"].map(_txt) == ""
    if sin.any():
        d.loc[sin, "id_articulo"] = [f"ART-{uuid.uuid4().hex[:8].upper()}" for _ in range(int(sin.sum()))]
    return d.reset_index(drop=True)


def catalogo(raw: pd.DataFrame | None) -> pd.DataFrame:
    """Artículos activos: id, artículo, categoría, unidad y stock de quirófano (orden alfabético)."""
    d = stock(raw)
    if d.empty:
        return pd.DataFrame(columns=["id_articulo", "articulo", "categoria", "unidad", "stock_quirofano"])
    d = d[d["activo"].map(lambda v: _txt(v) == "" or _si(v)) & (d["articulo"].map(_txt) != "")]
    out = pd.DataFrame({"id_articulo": d["id_articulo"].map(_txt), "articulo": d["articulo"].map(_txt),
                        "categoria": d["categoria"].map(_txt), "unidad": d["unidad"].map(_txt),
                        "stock_quirofano": d["stock_quirofano"].map(_num)})
    return out.sort_values("articulo", key=lambda s: s.str.lower()).reset_index(drop=True)


def movimientos(raw: pd.DataFrame | None) -> pd.DataFrame:
    d = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    d = d.astype(object).rename(columns={c: _col(c) for c in d.columns})
    for c in COL_MOV:
        if c not in d.columns:
            d[c] = ""
    return d[COL_MOV + [c for c in d.columns if c not in COL_MOV]].reset_index(drop=True)


def id_provision(numero_foja: str) -> str:
    return f"FQ-{numero_foja}"


def neto_provisto(raw_mov: pd.DataFrame | None, idp: str) -> dict[str, float]:
    """Lo que la provisión tiene descontado hoy (provisiones − anulaciones) por artículo."""
    m = movimientos(raw_mov)
    m = m[m["id_provision"].map(_txt) == idp]
    out: dict[str, float] = {}
    for r in m.to_dict("records"):
        signo = 1 if r["tipo"] == PROVISION else (-1 if r["tipo"] == ANULACION else 0)
        out[_txt(r["id_articulo"])] = out.get(_txt(r["id_articulo"]), 0.0) + signo * _num(r["cantidad"])
    return {k: v for k, v in out.items() if abs(v) > 1e-9}


def _ahora() -> datetime:
    try:
        from vitae.core import fecha

        return fecha.ahora()
    except Exception:
        return datetime.now()


def _mover(raw_stock: pd.DataFrame | None, raw_mov: pd.DataFrame | None, idp: str, cambios: dict[str, float],
           tipo: str, info: dict[str, str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """``cambios``: id_articulo → cantidad (positiva = sale del stock)."""
    st_ = stock(raw_stock)
    mv = movimientos(raw_mov)
    ahora = _ahora()
    filas = []
    faltan = []
    for aid, cant in cambios.items():
        idx = st_.index[st_["id_articulo"].map(_txt) == aid]
        if not len(idx):
            faltan.append(f"{info.get('_nombres', {}).get(aid, aid)} (ya no está en Farmacia)")
            continue
        i = idx[0]
        antes = _num(st_.at[i, "stock_quirofano"])
        despues = antes - cant if tipo == PROVISION else antes + cant
        if despues < -1e-9:
            faltan.append(f"{_txt(st_.at[i, 'articulo'])} (hay {antes:g}, se usan {cant:g})")
            continue
        st_.at[i, "stock_quirofano"] = round(despues, 4)
        st_.at[i, "ultima_actualizacion"] = ahora.strftime("%Y-%m-%d %H:%M:%S")
        fila = {c: "" for c in COL_MOV}
        fila.update({"id_movimiento": f"MOV-{uuid.uuid4().hex[:10].upper()}", "id_provision": idp,
                     "fecha": ahora.strftime("%Y-%m-%d"), "hora": ahora.strftime("%H:%M:%S"), "sector": "Quirófano",
                     "tipo": tipo, "id_articulo": aid, "articulo": _txt(st_.at[i, "articulo"]), "cantidad": cant,
                     "stock_anterior": antes, "stock_nuevo": round(despues, 4),
                     "lote": _txt(st_.at[i, "lote_quirofano"]), "vencimiento": _txt(st_.at[i, "vencimiento_quirofano"])})
        fila.update({k: v for k, v in info.items() if k in COL_MOV})
        filas.append(fila)
    if faltan:
        raise ErrorFarmacia("No alcanza el Stock Quirófano: " + "; ".join(faltan) + ". Corregí la cantidad o "
                            "cargá el ingreso en Farmacia.")
    return st_, pd.concat([mv, pd.DataFrame(filas)], ignore_index=True) if filas else mv


def registrar(raw_stock: pd.DataFrame | None, raw_mov: pd.DataFrame | None, numero_foja: str,
              items: list[dict[str, Any]], info: dict[str, str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Provisión de la foja: descuenta lo que falta descontar (si ya había una, sólo la diferencia)."""
    idp = id_provision(numero_foja)
    quiero: dict[str, float] = {}
    for it in items:
        aid, cant = _txt(it.get("id_articulo")), _num(it.get("cantidad"))
        if aid and cant > 0:
            quiero[aid] = quiero.get(aid, 0.0) + cant
    ya = neto_provisto(raw_mov, idp)
    sale = {a: c - ya.get(a, 0.0) for a, c in quiero.items() if c - ya.get(a, 0.0) > 1e-9}
    vuelve = {a: ya[a] - quiero.get(a, 0.0) for a in ya if ya[a] - quiero.get(a, 0.0) > 1e-9}
    info = dict(info, motivo=f"Foja quirúrgica {numero_foja}")
    st_, mv = raw_stock, raw_mov
    if vuelve:
        st_, mv = _mover(st_, mv, idp, vuelve, ANULACION, info)
    if sale:
        st_, mv = _mover(st_, mv, idp, sale, PROVISION, info)
    return stock(st_), movimientos(mv)


def anular(raw_stock: pd.DataFrame | None, raw_mov: pd.DataFrame | None, numero_foja: str,
           info: dict[str, str]) -> tuple[pd.DataFrame, pd.DataFrame] | None:
    """Devuelve al stock todo lo descontado por la foja (None si no había nada)."""
    idp = id_provision(numero_foja)
    ya = neto_provisto(raw_mov, idp)
    if not ya:
        return None
    st_, mv = _mover(raw_stock, raw_mov, idp, {a: c for a, c in ya.items() if c > 0}, ANULACION,
                     dict(info, motivo=f"Foja quirúrgica {numero_foja} reabierta"))
    return stock(st_), movimientos(mv)
