"""Farmacia → Recuento: contar el stock en el momento y dejar el stock real igual a lo contado.

- Tres listas: **Descartables**, **Medicamentos** y **Suturas** (las 15 categorías se agrupan: ver ``lista_de``).
- Se elige el stock (Quirófano o Farmacia) y se anota lo contado de cada artículo activo de esa lista.
- **Lo que no se anota se toma como 0** (lo pidió Ramiro); antes de guardar se ve cuántos quedan en 0.
- Al guardar, el stock de ese sector queda igual a lo contado y cada diferencia queda en
  ``farmacia_movimientos`` como «Recuento» (stock anterior, nuevo, quién y cuándo). Lote y vencimiento no se tocan.
- Sólo lo hace el usuario ``rchar``.
"""
from __future__ import annotations

import unicodedata
import uuid
from datetime import datetime
from typing import Any, Callable

import pandas as pd

USUARIOS = {"rchar"}
LISTAS = ["Descartables", "Medicamentos", "Suturas"]
SECTORES = {"Quirófano": "quirofano", "Farmacia": "farmacia"}
TIPO = "Recuento"
K = "farm_rec"

_MEDICAMENTOS = {"medicamentos", "anestesia", "antibioticos", "analgesicos y antiinflamatorios", "soluciones y sueros"}


def _norm(v: Any) -> str:
    t = unicodedata.normalize("NFKD", str(v if v is not None else "").strip().lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def _num(v: Any) -> float:
    try:
        x = float(str(v).replace(",", ".")) if str(v).strip() not in ("", "nan", "None") else 0.0
        return 0.0 if x != x else x
    except ValueError:
        return 0.0


def _activo(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    return _norm(v) not in {"false", "0", "no", "falso"}


def puede(usuario: str) -> bool:
    return str(usuario or "").strip().lower() in USUARIOS


def lista_de(categoria: Any) -> str:
    """Medicamentos = medicamentos, anestesia, antibióticos, analgésicos y sueros; Suturas = suturas;
    Descartables = todo lo demás (descartables, curaciones, protección, insumos, limpieza, otros)."""
    c = _norm(categoria)
    if c in _MEDICAMENTOS or c.startswith(("medicament", "anestes", "antibiot", "analges", "solucion", "suero")):
        return "Medicamentos"
    if c.startswith("sutura"):
        return "Suturas"
    return "Descartables"


def planilla(stock: pd.DataFrame, sector: str, lista: str) -> pd.DataFrame:
    """Los artículos activos de la lista con lo que dice el sistema (``sector``: quirofano / farmacia)."""
    cols = ["id_articulo", "Artículo", "Unidad", "Sistema"]
    if stock is None or stock.empty:
        return pd.DataFrame(columns=cols)
    x = stock[stock["activo"].map(_activo) & stock["categoria"].map(lista_de).eq(lista)]
    x = x[x["articulo"].astype(str).str.strip() != ""]
    out = pd.DataFrame({"id_articulo": x["id_articulo"].astype(str).values,
                        "Artículo": x["articulo"].astype(str).values,
                        "Unidad": x.get("unidad", pd.Series("", index=x.index)).astype(str).values,
                        "Sistema": x[f"stock_{sector}"].map(_num).values})
    return out.sort_values("Artículo", key=lambda s: s.map(_norm), kind="stable").reset_index(drop=True)


def cambios(base: pd.DataFrame, contado: dict[str, Any]) -> pd.DataFrame:
    """Diferencias: lo no anotado (vacío) se toma como 0."""
    filas = []
    for _, r in base.iterrows():
        v = contado.get(r["id_articulo"])
        anotado = v is not None and not (isinstance(v, float) and v != v) and str(v).strip() != ""
        nuevo = max(_num(v), 0.0) if anotado else 0.0
        if abs(nuevo - r["Sistema"]) > 1e-9:
            filas.append({"id_articulo": r["id_articulo"], "Artículo": r["Artículo"], "Sistema": r["Sistema"],
                          "Contado": nuevo, "Diferencia": nuevo - r["Sistema"], "anotado": anotado})
    return pd.DataFrame(filas, columns=["id_articulo", "Artículo", "Sistema", "Contado", "Diferencia", "anotado"])


def aplicar(stock: pd.DataFrame, movs: pd.DataFrame, sector: str, lista: str, base: pd.DataFrame,
            contado: dict[str, Any], usuario: str, ahora: datetime | None = None
            ) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Deja el stock igual a lo contado. → (stock, movimientos, cambios)."""
    if not puede(usuario):
        raise PermissionError("El recuento lo hace sólo rchar.")
    ahora = ahora or datetime.now()
    dif = cambios(base, contado)
    st_ = stock.copy()
    col = f"stock_{sector}"
    nombre_sector = "Quirófano" if sector == "quirofano" else "Farmacia"
    filas = []
    pos = {str(i): k for k, i in zip(st_.index, st_["id_articulo"].astype(str))}
    for _, r in dif.iterrows():
        k = pos.get(r["id_articulo"])
        if k is None:
            continue
        st_[col] = st_[col].astype(object)
        st_.at[k, col] = float(r["Contado"])
        if "ultima_actualizacion" in st_.columns:
            st_["ultima_actualizacion"] = st_["ultima_actualizacion"].astype(object)
            st_.at[k, "ultima_actualizacion"] = ahora.strftime("%Y-%m-%d %H:%M:%S")
        filas.append({
            "id_movimiento": f"MOV-{uuid.uuid4().hex[:10].upper()}", "fecha": ahora.strftime("%Y-%m-%d"),
            "hora": ahora.strftime("%H:%M:%S"), "sector": nombre_sector, "tipo": TIPO,
            "id_articulo": r["id_articulo"], "articulo": r["Artículo"], "cantidad": float(r["Diferencia"]),
            "stock_anterior": float(r["Sistema"]), "stock_nuevo": float(r["Contado"]), "responsable": usuario,
            "motivo": f"Recuento de {lista.lower()} · {nombre_sector}",
            "observaciones": "" if r["anotado"] else "Sin anotar en el recuento: queda en 0",
        })
    mv = movs.copy() if isinstance(movs, pd.DataFrame) else pd.DataFrame()
    if filas:
        nuevas = pd.DataFrame(filas)
        for c in mv.columns:
            if c not in nuevas.columns:
                nuevas[c] = 0.0 if c in ("stock_destino_anterior", "stock_destino_nuevo") else ""
        mv = pd.concat([mv, nuevas[list(mv.columns) + [c for c in nuevas.columns if c not in mv.columns]]],
                       ignore_index=True)
    return st_, mv, dif


def _cant(v: float) -> str:
    return f"{int(v):,}".replace(",", ".") if float(v).is_integer() else f"{v:,.2f}".replace(",", "X").replace(
        ".", ",").replace("X", ".")


def render(st: Any, *, stock: pd.DataFrame, movs: pd.DataFrame, usuario: str,
           guardar: Callable[[pd.DataFrame, pd.DataFrame, str], Any]) -> None:
    if not puede(usuario):
        st.info("El recuento lo hace sólo rchar.")
        return
    aviso = st.session_state.pop(f"{K}_aviso", None)
    if aviso:
        st.success(aviso)
    c1, c2 = st.columns([1, 1.6])
    sector_txt = c1.segmented_control("Stock", list(SECTORES), key=f"{K}_sector", default="Quirófano") or "Quirófano"
    lista = c2.segmented_control("Lista", LISTAS, key=f"{K}_lista", default="Descartables") or "Descartables"
    sector = SECTORES[sector_txt]
    base = planilla(stock, sector, lista)
    if base.empty:
        st.info(f"No hay artículos activos de {lista.lower()}.")
        return
    precargar = st.toggle("Empezar con lo que dice el sistema", key=f"{K}_pre")
    version = st.session_state.get(f"{K}_v", 0)
    tabla = base[["Artículo", "Unidad", "Sistema"]].copy()
    tabla["Contado"] = base["Sistema"].astype(float) if precargar else pd.Series([None] * len(base), dtype="float")
    ed = st.data_editor(
        tabla, key=f"{K}_ed_{sector}_{lista}_{int(precargar)}_{version}", hide_index=True, use_container_width=True,
        disabled=["Artículo", "Unidad", "Sistema"], height=min(42 + 35 * len(tabla), 620),
        column_config={"Sistema": st.column_config.NumberColumn("Sistema", format="%g"),
                       "Contado": st.column_config.NumberColumn("Contado", min_value=0, step=1, format="%g")})
    contado = dict(zip(base["id_articulo"], ed["Contado"].tolist()))
    dif = cambios(base, contado)
    anotados = sum(1 for v in ed["Contado"] if v is not None and v == v)
    a_cero = dif[~dif["anotado"]] if len(dif) else dif
    st.markdown(f"**{anotados} de {len(base)} anotados** · {len(dif)} cambian"
                + (f" · **{len(a_cero)} sin anotar quedan en 0**" if len(a_cero) else ""))
    if len(dif):
        with st.expander(f"Ver los {len(dif)} cambios", expanded=len(dif) <= 12):
            st.dataframe(pd.DataFrame({
                "Artículo": dif["Artículo"], "Sistema": dif["Sistema"].map(_cant), "Contado": dif["Contado"].map(_cant),
                "Diferencia": [("+" if d > 0 else "") + _cant(d) for d in dif["Diferencia"]],
                "": ["sin anotar" if not a else "" for a in dif["anotado"]]}), hide_index=True, use_container_width=True)
    if st.button(f"Guardar recuento de {lista.lower()} · {sector_txt}", key=f"{K}_g", type="primary",
                 icon=":material/inventory:", use_container_width=True, disabled=not len(dif)):
        try:
            nuevo_stock, nuevos_movs, d = aplicar(stock, movs, sector, lista, base, contado, usuario)
        except PermissionError as exc:
            st.error(str(exc))
            return
        if guardar(nuevo_stock, nuevos_movs, f"Recuento guardado: {len(d)} artículos actualizados."):
            st.session_state[f"{K}_v"] = version + 1
            st.session_state[f"{K}_aviso"] = f"Recuento de {lista.lower()} ({sector_txt}) guardado: {len(d)} cambios."
            st.rerun()
