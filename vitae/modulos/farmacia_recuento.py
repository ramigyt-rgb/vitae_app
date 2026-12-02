"""Farmacia → Recuento: contar en el momento y dejar el stock real igual a lo contado (como el Control físico de
Medicamentos Fertilidad).

- Se elige el stock (Quirófano o Farmacia) y la lista: **Descartables**, **Medicamentos** o **Suturas** (las 15
  categorías se agrupan: ver ``lista_de``). Un **filtro** busca en la lista (artículo o lote).
- Un renglón por **lote** (``farmacia_lotes``): artículo, lote, vencimiento, lo que dice el sistema y lo contado.
  «Contado» arranca con lo del sistema: se corrige sólo lo que no coincide; lo que no se toca queda como está.
  Se pueden corregir lote y vencimiento, agregar renglones (otro lote, o un artículo que no figuraba) y borrar
  renglones (ese lote ya no está).
- Lo corregido se guarda **al final** con «Guardar recuento» (aunque se haya cambiado de filtro en el medio). El
  stock del artículo queda = suma de sus lotes; en el artículo queda el lote que vence primero; cada artículo que
  cambió queda en ``farmacia_movimientos`` como «Recuento» (quién, cuándo, antes y después).
- **Acta en PDF** y **Para pedir** (lo que quedó debajo del mínimo). Sólo lo hace ``rchar``.
"""
from __future__ import annotations

import io
import re
import unicodedata
from datetime import datetime
from typing import Any, Callable

import pandas as pd

from vitae.modulos import farmacia_lotes as fl

USUARIOS = {"rchar"}
LISTAS = ["Descartables", "Medicamentos", "Suturas"]
SECTORES = {"Quirófano": "quirofano", "Farmacia": "farmacia"}
TIPO = "Recuento"
K = "farm_rec"
COLS = ["_k", "Artículo", "Lote", "Vence", "Modificado", "Sistema", "Contado"]

_MEDICAMENTOS = {"medicamentos", "anestesia", "antibioticos", "analgesicos y antiinflamatorios", "soluciones y sueros"}


def _norm(v: Any) -> str:
    t = unicodedata.normalize("NFKD", str(v if v is not None else "").strip().lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def _num(v: Any) -> float:
    try:
        x = float(str(v).replace(",", ".")) if str(v).strip() not in ("", "nan", "None", "<NA>") else 0.0
        return 0.0 if x != x else x
    except ValueError:
        return 0.0


def _vacio(v: Any) -> bool:
    if v is None:
        return True
    try:
        if pd.isna(v):
            return True
    except (TypeError, ValueError):
        pass
    return str(v).strip() == ""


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


def articulos(stock: pd.DataFrame, lista: str) -> pd.DataFrame:
    """Artículos activos de la lista (id, nombre, unidad, mínimos)."""
    if stock is None or stock.empty:
        return pd.DataFrame(columns=["id_articulo", "articulo", "unidad", "stock_minimo_quirofano",
                                     "stock_minimo_farmacia"])
    x = stock[stock["activo"].map(_activo) & stock["categoria"].map(lista_de).eq(lista)]
    x = x[x["articulo"].astype(str).str.strip() != ""].copy()
    for c in ("unidad", "stock_minimo_quirofano", "stock_minimo_farmacia"):
        if c not in x.columns:
            x[c] = ""
    return x.sort_values("articulo", key=lambda s: s.map(_norm), kind="stable").reset_index(drop=True)


def fecha_corta(v: Any) -> str:
    """«2026-12-02 11:20:05» (o 2/12/2026) → «02/12/2026»; vacío si no es una fecha."""
    t = "" if _vacio(v) else str(v).strip()
    if not t:
        return ""
    try:
        f = pd.to_datetime(t, format="ISO8601") if re.match(r"^\d{4}-\d{2}-\d{2}", t) else \
            pd.to_datetime(t, dayfirst=True)
    except (ValueError, TypeError):
        return ""
    return "" if pd.isna(f) else f.strftime("%d/%m/%Y")


def filas_base(stock: pd.DataFrame, lotes: pd.DataFrame, sector: str, lista: str,
               guardados: pd.DataFrame | None = None) -> pd.DataFrame:
    """Un renglón por lote (los lotes ya conciliados con el stock) de los artículos activos de la lista. Un artículo
    sin stock aparece igual (con 0) para poder contarlo. «Modificado» = cuándo se tocó por última vez el lote guardado
    (``guardados``, la pestaña tal cual); si todavía no está guardado, la última actualización del artículo."""
    a = articulos(stock, lista)
    cols = ["_k", "id_lote", "id_articulo", "Artículo", "Unidad", "Mínimo", "Lote", "Vence", "vencimiento", "Modificado",
            "Sistema"]
    g0 = fl.normalizar(guardados) if isinstance(guardados, pd.DataFrame) and len(guardados) else fl.normalizar(None)
    fecha_lote = dict(zip(g0["id"], g0["actualizado_el"]))
    if a.empty:
        return pd.DataFrame(columns=cols)
    lt = lotes[(lotes["sector"] == sector) & lotes["id_articulo"].isin(set(a["id_articulo"].astype(str)))] \
        if lotes is not None and len(lotes) else fl.normalizar(None)
    filas = []
    for _, r in a.iterrows():
        aid = str(r["id_articulo"])
        g = fl._orden_fefo(lt[lt["id_articulo"] == aid]) if len(lt) else lt
        minimo = _num(r.get(f"stock_minimo_{sector}"))
        del_articulo = fecha_corta(r.get("ultima_actualizacion"))
        if len(g):
            for _, x in g.iterrows():
                filas.append({"_k": x["id"], "id_lote": x["id"], "id_articulo": aid, "Artículo": r["articulo"],
                              "Unidad": r.get("unidad", ""), "Mínimo": minimo, "Lote": x["lote"],
                              "Vence": fl.venc_txt(x["vencimiento"]), "vencimiento": x["vencimiento"],
                              "Modificado": fecha_corta(fecha_lote.get(x["id"])) or del_articulo,
                              "Sistema": float(x["cantidad"])})
        else:
            filas.append({"_k": f"A:{aid}", "id_lote": "", "id_articulo": aid, "Artículo": r["articulo"],
                          "Unidad": r.get("unidad", ""), "Mínimo": minimo, "Lote": "", "Vence": "", "vencimiento": "",
                          "Modificado": del_articulo, "Sistema": 0.0})
    return pd.DataFrame(filas, columns=cols)


# ---------------------------------------------------------------------------
# Lo corregido (queda guardado mientras se cambia de filtro, hasta «Guardar recuento»)
# ---------------------------------------------------------------------------
def pendientes_vacios() -> dict[str, Any]:
    return {"cambios": {}, "borrados": [], "nuevos": {}}


def hay_pendientes(p: dict[str, Any]) -> bool:
    return bool(p["cambios"] or p["borrados"] or p["nuevos"])


def _coincide(fila: dict[str, Any], filtro: str) -> bool:
    if not filtro.strip():
        return True
    texto = _norm(f"{fila.get('Artículo', '')} {fila.get('Lote', '')}")
    return all(t in texto for t in _norm(filtro).split())


def vista(base: pd.DataFrame, pend: dict[str, Any], filtro: str = "") -> pd.DataFrame:
    """Lo que se muestra en la tabla: el sistema con lo ya corregido, filtrado."""
    filas = []
    borrados = set(pend["borrados"])
    for r in base.to_dict("records"):
        if r["_k"] in borrados:
            continue
        v = {"_k": r["_k"], "Artículo": r["Artículo"], "Lote": r["Lote"], "Vence": r["Vence"],
             "Modificado": r.get("Modificado", ""), "Sistema": float(r["Sistema"]), "Contado": float(r["Sistema"])}
        v.update(pend["cambios"].get(r["_k"], {}))
        if _coincide(v, filtro):
            filas.append(v)
    for k, v in pend["nuevos"].items():
        fila = {"_k": k, "Modificado": "", "Sistema": 0.0, **v}
        if _coincide(fila, filtro):
            filas.append(fila)
    return pd.DataFrame(filas, columns=COLS)


def _valores(r: dict[str, Any]) -> dict[str, Any]:
    cont = r.get("Contado")
    return {"Artículo": "" if _vacio(r.get("Artículo")) else str(r.get("Artículo")).strip(),
            "Lote": "" if _vacio(r.get("Lote")) else str(r.get("Lote")).strip().upper(),
            "Vence": "" if _vacio(r.get("Vence")) else str(r.get("Vence")).strip(),
            "Contado": None if _vacio(cont) else _num(cont)}


def capturar(mostrado: pd.DataFrame, editado: pd.DataFrame, pend: dict[str, Any], base: pd.DataFrame,
             apertura: int) -> dict[str, Any]:
    """Pasa lo que se editó en la tabla (sobre ``mostrado``) a lo corregido."""
    p = {"cambios": dict(pend["cambios"]), "borrados": list(pend["borrados"]), "nuevos": dict(pend["nuevos"])}
    sistema = {r["_k"]: r for r in base.to_dict("records")}
    mostrados = [k for k in mostrado["_k"] if isinstance(k, str)]
    vistos = set()
    prefijo = f"N{apertura}_"
    p["nuevos"] = {k: v for k, v in p["nuevos"].items() if not k.startswith(prefijo)}
    n_nuevo = 0
    for r in editado.to_dict("records"):
        k = r.get("_k")
        v = _valores(r)
        if isinstance(k, str) and k in mostrados:
            vistos.add(k)
            if k.startswith("N"):
                p["nuevos"][k] = v
                continue
            s = sistema.get(k)
            if s is None:
                continue
            igual = (v["Artículo"] == s["Artículo"] and v["Lote"] == str(s["Lote"]).upper()
                     and v["Vence"] == s["Vence"] and v["Contado"] is not None
                     and abs(v["Contado"] - float(s["Sistema"])) < 1e-9)
            if igual:
                p["cambios"].pop(k, None)
            else:
                p["cambios"][k] = v
            if k in p["borrados"]:
                p["borrados"].remove(k)
        elif not (isinstance(k, str) and k):
            if not v["Artículo"] and v["Contado"] in (None, 0.0) and not v["Lote"] and not v["Vence"]:
                continue  # renglón nuevo vacío
            p["nuevos"][f"{prefijo}{n_nuevo}"] = v
            n_nuevo += 1
    for k in mostrados:
        if k in vistos:
            continue
        if k.startswith("N"):
            p["nuevos"].pop(k, None)
        else:
            p["cambios"].pop(k, None)
            if k not in p["borrados"]:
                p["borrados"].append(k)
    return p


# ---------------------------------------------------------------------------
# Guardar
# ---------------------------------------------------------------------------
def aplicar(stock: pd.DataFrame, lotes: pd.DataFrame, movs: pd.DataFrame, sector: str, lista: str,
            base: pd.DataFrame, pend: dict[str, Any], usuario: str, ahora: datetime | None = None
            ) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, list[dict[str, Any]], str]:
    """Deja el stock y los lotes iguales a lo contado. → (stock, lotes, movimientos, renglones del acta, error)."""
    if not puede(usuario):
        raise PermissionError("El recuento lo hace sólo rchar.")
    ahora = ahora or datetime.now()
    sello = ahora.strftime("%Y-%m-%d %H:%M:%S")
    arts = articulos(stock, lista)
    por_nombre: dict[str, str] = {}
    for aid, n in zip(arts["id_articulo"].astype(str), arts["articulo"]):
        por_nombre.setdefault(_norm(n), aid)
    nombre_de = dict(zip(arts["id_articulo"].astype(str), arts["articulo"]))
    sistema = {r["_k"]: r for r in base.to_dict("records")}
    finales: list[dict[str, Any]] = []  # lotes que quedan en el alcance (artículos de la lista)
    acta: list[dict[str, Any]] = []

    def leer(v: dict[str, Any], n: str) -> tuple[str, str, str, float] | str:
        aid = por_nombre.get(_norm(v.get("Artículo")))
        if not aid:
            return f"{n}: elegí el artículo." if not v.get("Artículo") else f"{n}: «{v['Artículo']}» no está en la lista."
        venc = fl.vencimiento(v.get("Vence"))
        if venc is None:
            return f"{n}: el vencimiento «{v['Vence']}» no se entiende (escribilo como 10/2026)."
        cant = v.get("Contado")
        cant = 0.0 if cant is None else float(cant)
        if cant < 0:
            return f"{n}: la cantidad no puede ser negativa."
        return aid, str(v.get("Lote") or "").upper(), venc, cant

    borrados = set(pend["borrados"])
    for k, s in sistema.items():
        cambio = pend["cambios"].get(k)
        if k in borrados:
            if s["Sistema"] > 1e-9 or s["id_lote"]:
                acta.append({"Artículo": s["Artículo"], "Lote": s["Lote"], "Vence": s["Vence"], "Sistema": s["Sistema"],
                             "Contado": 0.0, "Diferencia": -float(s["Sistema"]), "nota": "ya no está"})
            continue
        if cambio is None:
            continue  # no se tocó: queda igual (no entra al acta de cambios)
        r = leer(cambio, f"«{s['Artículo']}»")
        if isinstance(r, str):
            return stock, lotes, movs, [], r
        aid, lote, venc, cant = r
        nota = "artículo corregido" if aid != s["id_articulo"] else (
            "lote / vencimiento corregido" if (lote, venc) != (str(s["Lote"]).upper(), s["vencimiento"]) else "")
        mismo = aid == s["id_articulo"]
        acta.append({"Artículo": nombre_de.get(aid, cambio["Artículo"]), "Lote": lote, "Vence": fl.venc_txt(venc),
                     "Sistema": float(s["Sistema"]) if mismo else 0.0, "Contado": cant,
                     "Diferencia": cant - (float(s["Sistema"]) if mismo else 0.0), "nota": nota})
        if not mismo and s["Sistema"] > 1e-9:
            acta.append({"Artículo": s["Artículo"], "Lote": s["Lote"], "Vence": s["Vence"], "Sistema": s["Sistema"],
                         "Contado": 0.0, "Diferencia": -float(s["Sistema"]), "nota": "pasó a otro artículo"})
    for i, v in enumerate(pend["nuevos"].values(), start=1):
        r = leer(v, f"Renglón nuevo {i}")
        if isinstance(r, str):
            return stock, lotes, movs, [], r
        aid, lote, venc, cant = r
        if cant <= 1e-9:
            continue
        acta.append({"Artículo": nombre_de.get(aid, v["Artículo"]), "Lote": lote, "Vence": fl.venc_txt(venc),
                     "Sistema": 0.0, "Contado": cant, "Diferencia": cant, "nota": "nuevo"})

    # Todos los lotes del alcance como quedan: los no tocados + los corregidos + los nuevos.
    for k, s in sistema.items():
        if k in borrados:
            continue
        cambio = pend["cambios"].get(k)
        if cambio is None:
            if s["Sistema"] > 1e-9:
                finales.append({"id": s["id_lote"] or fl.nuevo_id(), "id_articulo": s["id_articulo"],
                                "lote": str(s["Lote"]).upper(), "vencimiento": s["vencimiento"],
                                "cantidad": float(s["Sistema"])})
            continue
        aid, lote, venc, cant = leer(cambio, "")  # ya validado arriba
        finales.append({"id": s["id_lote"] or fl.nuevo_id(), "id_articulo": aid, "lote": lote, "vencimiento": venc,
                        "cantidad": cant})
    for v in pend["nuevos"].values():
        aid, lote, venc, cant = leer(v, "")
        finales.append({"id": fl.nuevo_id(), "id_articulo": aid, "lote": lote, "vencimiento": venc, "cantidad": cant})
    # Mismo artículo, lote y vencimiento en dos renglones: se suman.
    juntos: dict[tuple[str, str, str], dict[str, Any]] = {}
    for f in finales:
        kk = (f["id_articulo"], f["lote"], f["vencimiento"])
        if kk in juntos:
            juntos[kk]["cantidad"] += f["cantidad"]
        else:
            juntos[kk] = dict(f)
    finales = [f for f in juntos.values() if f["cantidad"] > 1e-9]

    alcance = set(arts["id_articulo"].astype(str))
    lt = fl.normalizar(lotes)
    lt = lt[~((lt["sector"] == sector) & lt["id_articulo"].isin(alcance))]
    nuevos_lotes = pd.DataFrame([{**f, "sector": sector, "actualizado_por": usuario, "actualizado_el": sello}
                                 for f in finales], columns=fl.COLUMNAS)
    previos = {r["id"]: r for r in fl.normalizar(lotes).to_dict("records")}
    for i, r in nuevos_lotes.iterrows():  # lo que no cambió conserva quién y cuándo lo tocó
        p = previos.get(r["id"])
        if p is not None and (p["lote"], p["vencimiento"], round(p["cantidad"], 6)) == \
                (r["lote"], r["vencimiento"], round(r["cantidad"], 6)) and p["id_articulo"] == r["id_articulo"]:
            nuevos_lotes.at[i, "actualizado_por"], nuevos_lotes.at[i, "actualizado_el"] = \
                p["actualizado_por"], p["actualizado_el"]
    lt2 = pd.concat([lt, nuevos_lotes], ignore_index=True)[fl.COLUMNAS]

    st_ = stock.copy()
    col = f"stock_{sector}"
    st_[col] = st_[col].astype(object)
    if "ultima_actualizacion" in st_.columns:
        st_["ultima_actualizacion"] = st_["ultima_actualizacion"].astype(object)
    totales = {aid: 0.0 for aid in alcance}
    for f in finales:
        totales[f["id_articulo"]] = totales.get(f["id_articulo"], 0.0) + f["cantidad"]
    nombre_sector = "Quirófano" if sector == "quirofano" else "Farmacia"
    filas_mov = []
    pos = {str(i): k for k, i in zip(st_.index, st_["id_articulo"].astype(str))}
    antes_lotes: dict[str, list[tuple[str, str, float]]] = {}
    for r in base.to_dict("records"):
        if r["id_lote"]:
            antes_lotes.setdefault(r["id_articulo"], []).append(
                (str(r["Lote"]).upper(), r["vencimiento"], round(float(r["Sistema"]), 6)))
    for aid, total in totales.items():
        k = pos.get(aid)
        if k is None:
            continue
        anterior = _num(st_.at[k, col])
        despues = sorted((f["lote"], f["vencimiento"], round(f["cantidad"], 6)) for f in finales
                         if f["id_articulo"] == aid)
        if abs(total - anterior) < 1e-9 and despues == sorted(antes_lotes.get(aid, [])):
            continue
        st_.at[k, col] = float(total)
        if "ultima_actualizacion" in st_.columns:
            st_.at[k, "ultima_actualizacion"] = sello
        detalle = "; ".join(f"{l_ or 's/lote'} {fl.venc_txt(v_) or 's/venc'}: {_cant(q)}" for l_, v_, q in despues)
        primero = fl.primero(nuevos_lotes, aid, sector) if len(nuevos_lotes) else None
        filas_mov.append({
            "id_movimiento": f"MOV-{fl.nuevo_id()[3:]}", "fecha": ahora.strftime("%Y-%m-%d"),
            "hora": ahora.strftime("%H:%M:%S"), "sector": nombre_sector, "tipo": TIPO, "id_articulo": aid,
            "articulo": nombre_de.get(aid, aid), "cantidad": float(total - anterior), "stock_anterior": anterior,
            "stock_nuevo": float(total), "lote": primero[0] if primero else "",
            "vencimiento": primero[1] if primero else "", "responsable": usuario,
            "motivo": f"Recuento de {lista.lower()} · {nombre_sector}",
            "observaciones": f"Lotes: {detalle}" if detalle else "Sin stock"})
    st_ = fl.sincronizar_campos(st_, lt2[lt2["sector"] == sector])
    mv = movs.copy() if isinstance(movs, pd.DataFrame) else pd.DataFrame()
    if filas_mov:
        nuevas = pd.DataFrame(filas_mov)
        for c in mv.columns:
            if c not in nuevas.columns:
                nuevas[c] = 0.0 if c in ("stock_destino_anterior", "stock_destino_nuevo") else ""
        mv = pd.concat([mv, nuevas[list(mv.columns) + [c for c in nuevas.columns if c not in mv.columns]]],
                       ignore_index=True)
    return st_, lt2, mv, acta, ""


def datos_acta(sector: str, lista: str, filas: list[dict[str, Any]], base: pd.DataFrame, usuario: str,
               ahora: datetime) -> dict[str, Any]:
    """El acta del recuento recién guardado: cada lote de la lista (también los que no cambiaron)."""
    minimo = {}
    for r in base.to_dict("records"):
        minimo.setdefault(r["Artículo"], (r["Unidad"], r["Mínimo"]))
    filas = [dict(f) for f in filas]
    for f in filas:
        f.setdefault("Unidad", minimo.get(f["Artículo"], ("", 0))[0])
        f["Mínimo"] = minimo.get(f["Artículo"], ("", 0.0))[1]
    filas = sorted(filas, key=lambda f: (_norm(f["Artículo"]), fl.vencimiento(f.get("Vence")) or "9999"))
    return {"sector": "Quirófano" if sector == "quirofano" else "Farmacia", "lista": lista, "fecha": ahora,
            "usuario": usuario, "filas": filas, "completo": True}


def para_pedir(filas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Por artículo (sumando sus lotes): lo que quedó debajo del mínimo (pedir = lo que falta) o en 0 sin mínimo."""
    tot: dict[str, dict[str, Any]] = {}
    for f in filas:
        t = tot.setdefault(f["Artículo"], {"Artículo": f["Artículo"], "Unidad": f.get("Unidad", ""), "Hay": 0.0,
                                            "Mínimo": _num(f.get("Mínimo", 0))})
        t["Hay"] += _num(f.get("Contado", 0))
    out = []
    for t in tot.values():
        if t["Mínimo"] > 0 and t["Hay"] < t["Mínimo"]:
            out.append({**t, "Pedir": t["Mínimo"] - t["Hay"]})
        elif t["Mínimo"] <= 0 and t["Hay"] <= 0:
            out.append({**t, "Mínimo": 0.0, "Pedir": None})
    return sorted(out, key=lambda f: (f["Pedir"] is None, _norm(f["Artículo"])))


def ultimo_recuento(movs: pd.DataFrame, sector: str, lista: str) -> datetime | None:
    """Cuándo se guardó el último recuento de esa lista en ese stock («Quirófano» / «Farmacia»)."""
    for a in actas_anteriores(movs):  # del más nuevo al más viejo
        if a["sector"] == sector and a["lista"] == lista:
            return a["fecha"]
    return None


def actas_anteriores(movs: pd.DataFrame) -> list[dict[str, Any]]:
    """Recuentos guardados, del más nuevo al más viejo (desde el historial: los artículos que cambiaron)."""
    if movs is None or movs.empty or "tipo" not in movs.columns:
        return []
    x = movs[movs["tipo"].astype(str) == TIPO]
    if x.empty:
        return []
    out = []
    for (f, h, sec, mot), g in x.groupby(["fecha", "hora", "sector", "motivo"], sort=False):
        lista = next((l_ for l_ in LISTAS if l_.lower() in str(mot).lower()), "")
        try:
            cuando = datetime.strptime(f"{str(f)[:10]} {str(h)[:8]}", "%Y-%m-%d %H:%M:%S")
        except ValueError:
            cuando = pd.to_datetime(f"{f} {h}", errors="coerce")
            cuando = cuando.to_pydatetime() if pd.notna(cuando) else datetime.now()
        filas = [{"Artículo": r["articulo"], "Unidad": "", "Lote": "", "Vence": "", "Sistema": _num(r["stock_anterior"]),
                  "Contado": _num(r["stock_nuevo"]), "Diferencia": _num(r["stock_nuevo"]) - _num(r["stock_anterior"]),
                  "nota": str(r.get("observaciones", "")).replace("Lotes: ", "")} for _, r in g.iterrows()]
        out.append({"sector": str(sec), "lista": lista, "fecha": cuando,
                    "usuario": str(g["responsable"].iloc[0]) if "responsable" in g.columns else "",
                    "filas": sorted(filas, key=lambda f_: _norm(f_["Artículo"])), "completo": False})
    return sorted(out, key=lambda a_: a_["fecha"], reverse=True)


# ---------------------------------------------------------------------------
# Acta en PDF
# ---------------------------------------------------------------------------
def _t(v: Any) -> str:
    s = str(v if v is not None else "")
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("−", "-")


def _cant(v: float) -> str:
    v = float(v)
    return f"{int(v):,}".replace(",", ".") if v.is_integer() else f"{v:,.2f}".replace(",", "X").replace(
        ".", ",").replace("X", ".")


def acta_pdf(acta: dict[str, Any], logo: Any = None) -> bytes:
    """Acta del recuento: encabezado, resumen, cada lote (sistema, contado, diferencia), para pedir y firmas."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    bordo, gris, verde, rojo = "#8C2853", "#6B5F66", "#2F7D4F", "#B14E5E"
    base = getSampleStyleSheet()
    E = {"t": ParagraphStyle("t", parent=base["Title"], fontName="Helvetica-Bold", fontSize=17, alignment=0,
                             textColor=colors.HexColor(bordo), leading=21, spaceAfter=2),
         "s": ParagraphStyle("s", parent=base["Normal"], fontName="Helvetica", fontSize=9.5, leading=12,
                             textColor=colors.HexColor(gris)),
         "n": ParagraphStyle("n", parent=base["Normal"], fontName="Helvetica", fontSize=8.2, leading=10),
         "nota": ParagraphStyle("nota", parent=base["Normal"], fontName="Helvetica-Oblique", fontSize=7.8,
                                leading=9.6, textColor=colors.HexColor(gris))}
    ancho = A4[0] - 3 * cm
    filas = acta.get("filas", [])
    cuando: datetime = acta["fecha"]
    titulo = Paragraph("Acta de recuento de stock", E["t"])
    sub = Paragraph(_t(f"Stock {acta['sector']} · {acta['lista'] or 'Recuento'} · {cuando:%d/%m/%Y %H:%M} · "
                       f"realizó {acta.get('usuario') or '—'}"), E["s"])
    c: list[Any] = []
    cab = [titulo, sub]
    if logo:
        try:
            img = Image(str(logo), width=1.5 * cm, height=1.5 * cm, kind="proportional")
            t = Table([[img, cab]], colWidths=[1.9 * cm, ancho - 1.9 * cm])
            t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                   ("LINEBELOW", (0, 0), (-1, -1), 1.2, colors.HexColor(bordo))]))
            c.append(t)
        except Exception:
            c += cab
    else:
        c += cab
    faltan = sum(-f["Diferencia"] for f in filas if f["Diferencia"] < 0)
    sobran = sum(f["Diferencia"] for f in filas if f["Diferencia"] > 0)
    con_dif = sum(1 for f in filas if abs(f["Diferencia"]) > 1e-9 or f.get("nota"))
    n_art = len({f["Artículo"] for f in filas})
    res = [["Artículos", "Renglones con cambios", "Unidades de menos", "Unidades de más"],
           [str(n_art), str(con_dif), _cant(faltan), _cant(sobran)]]
    tr = Table(res, colWidths=[ancho / 4] * 4)
    tr.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), "Helvetica"), ("FONTSIZE", (0, 0), (-1, 0), 7.8),
                            ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"), ("FONTSIZE", (0, 1), (-1, 1), 12),
                            ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor(gris)), ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#E2DADE")),
                            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    c += [Spacer(1, 10), tr, Spacer(1, 10)]
    datos = [["Artículo", "Lote", "Vence", "Sistema", "Contado", "Diferencia"]]
    estilo = [("FONTNAME", (0, 0), (-1, -1), "Helvetica"), ("FONTSIZE", (0, 0), (-1, -1), 8.2),
              ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F4F1F3")),
              ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#5E1A39")), ("ALIGN", (3, 0), (-1, -1), "RIGHT"),
              ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#E8E3E6")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
              ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5)]
    for k, f in enumerate(filas, start=1):
        d = f["Diferencia"]
        nota = f" <font color='#6B5F66'>({_t(f['nota'])})</font>" if f.get("nota") else ""
        datos.append([Paragraph(_t(f["Artículo"]) + nota, E["n"]), _t(f.get("Lote", "")), _t(f.get("Vence", "")),
                      _cant(f["Sistema"]), _cant(f["Contado"]), ("+" if d > 0 else "") + _cant(d) if abs(d) > 1e-9 else "—"])
        if abs(d) > 1e-9:
            estilo += [("TEXTCOLOR", (5, k), (5, k), colors.HexColor(verde if d > 0 else rojo)),
                       ("FONTNAME", (5, k), (5, k), "Helvetica-Bold")]
    t = Table(datos, colWidths=[ancho * p for p in (0.42, 0.14, 0.11, 0.11, 0.11, 0.11)], repeatRows=1)
    t.setStyle(TableStyle(estilo))
    c.append(t)
    if not acta.get("completo"):
        c.append(Paragraph("Acta armada desde el historial: figuran sólo los artículos que cambiaron.", E["nota"]))
    pedir = para_pedir(filas) if acta.get("completo") else []
    if pedir:
        h = ParagraphStyle("h", parent=base["Heading2"], fontName="Helvetica-Bold", fontSize=12,
                           textColor=colors.HexColor("#5E1A39"), spaceBefore=12, spaceAfter=4)
        dp = [["Artículo", "Unidad", "Hay", "Mínimo", "Pedir"]]
        for f in pedir:
            dp.append([Paragraph(_t(f["Artículo"]), E["n"]), _t(f["Unidad"]), _cant(f["Hay"]),
                       _cant(f["Mínimo"]) if f["Mínimo"] else "—",
                       _cant(f["Pedir"]) if f["Pedir"] is not None else "a definir"])
        tp = Table(dp, colWidths=[ancho * p for p in (0.46, 0.14, 0.13, 0.13, 0.14)], repeatRows=1)
        tp.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), "Helvetica"), ("FONTSIZE", (0, 0), (-1, -1), 8.4),
                                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F4F1F3")),
                                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#5E1A39")),
                                ("FONTNAME", (4, 1), (4, -1), "Helvetica-Bold"), ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
                                ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#E8E3E6")),
                                ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5)]))
        c += [Paragraph(f"Para pedir ({len(pedir)})", h), tp,
              Paragraph("Pedir = lo que falta para llegar al mínimo. «a definir»: quedó en 0 y no tiene mínimo cargado.",
                        E["nota"])]
    firmas = Table([["", "", ""], ["Realizó", "", "Controló"]], colWidths=[ancho * 0.4, ancho * 0.2, ancho * 0.4],
                   rowHeights=[1.6 * cm, None])
    firmas.setStyle(TableStyle([("LINEABOVE", (0, 1), (0, 1), 0.6, colors.black),
                                ("LINEABOVE", (2, 1), (2, 1), 0.6, colors.black), ("ALIGN", (0, 1), (-1, 1), "CENTER"),
                                ("FONTNAME", (0, 1), (-1, 1), "Helvetica"), ("FONTSIZE", (0, 1), (-1, 1), 8.5)]))
    c += [Spacer(1, 18), KeepTogether([firmas])]
    buf = io.BytesIO()

    def pie(canvas, doc):  # noqa: ANN001
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColorRGB(0.42, 0.37, 0.40)
        canvas.drawString(1.5 * cm, 1.0 * cm, f"Vitae · Farmacia · Acta de recuento {cuando:%d/%m/%Y %H:%M}")
        canvas.drawRightString(A4[0] - 1.5 * cm, 1.0 * cm, f"Página {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.5 * cm, rightMargin=1.5 * cm, topMargin=1.3 * cm,
                            bottomMargin=1.6 * cm, title="Acta de recuento de stock", author="Vitae")
    doc.build(c, onFirstPage=pie, onLaterPages=pie)
    return buf.getvalue()


def nombre_acta(acta: dict[str, Any]) -> str:
    lista = (acta.get("lista") or "recuento").lower()
    sector = "quirofano" if acta.get("sector") == "Quirófano" else "farmacia"
    return f"acta_recuento_{lista}_{sector}_{acta['fecha']:%Y%m%d_%H%M}.pdf"


def _boton_acta(st: Any, acta: dict[str, Any], clave: str, etiqueta: str = "Acta en PDF") -> None:
    k = f"{K}_pdf_{clave}"
    if st.button(etiqueta, key=f"{k}_b", icon=":material/picture_as_pdf:", use_container_width=True):
        try:
            from vitae.core.config import LOGO_PATH
            logo = LOGO_PATH if LOGO_PATH.exists() else None
        except Exception:
            logo = None
        try:
            st.session_state[k] = acta_pdf(acta, logo)
        except Exception as exc:
            if type(exc).__name__ in {"RerunException", "StopException"}:
                raise
            st.error(f"No se pudo armar el PDF ({type(exc).__name__}).")
    if st.session_state.get(k):
        import streamlit.components.v1 as components

        from vitae.core.descarga import html_botones

        nombre = nombre_acta(acta)
        components.html(html_botones(st.session_state[k], nombre, "Acta", mime="application/pdf", titulo=nombre),
                        height=64)


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
def render(st: Any, *, stock: pd.DataFrame, movs: pd.DataFrame, usuario: str,
           guardar: Callable[[pd.DataFrame, pd.DataFrame, str], Any], lotes: pd.DataFrame | None = None,
           guardar_lotes: Callable[[pd.DataFrame], Any] | None = None) -> None:
    if not puede(usuario):
        st.info("El recuento lo hace sólo rchar.")
        return
    aviso = st.session_state.pop(f"{K}_aviso", None)
    if aviso:
        st.success(aviso)
    ultima = st.session_state.get(f"{K}_acta")
    if ultima:
        _boton_acta(st, ultima, "ultima", f"Acta del recuento de {ultima['lista'].lower()} · {ultima['sector']} "
                                          f"({ultima['fecha']:%d/%m %H:%M})")
        pedir = para_pedir(ultima["filas"])
        if pedir:
            with st.expander(f"Para pedir · {ultima['lista'].lower()} {ultima['sector']} ({len(pedir)})", expanded=True):
                st.dataframe(pd.DataFrame({
                    "Artículo": [f["Artículo"] for f in pedir], "Unidad": [f["Unidad"] for f in pedir],
                    "Hay": [_cant(f["Hay"]) for f in pedir],
                    "Mínimo": [_cant(f["Mínimo"]) if f["Mínimo"] else "—" for f in pedir],
                    "Pedir": [_cant(f["Pedir"]) if f["Pedir"] is not None else "a definir" for f in pedir]}),
                    hide_index=True, use_container_width=True)
    c1, c2 = st.columns([1, 1.6])
    sector_txt = c1.segmented_control("Stock", list(SECTORES), key=f"{K}_sector", default="Quirófano") or "Quirófano"
    lista = c2.segmented_control("Lista", LISTAS, key=f"{K}_lista", default="Descartables") or "Descartables"
    sector = SECTORES[sector_txt]
    lt = fl.conciliar(stock, lotes)  # los lotes acompañan lo que se usó desde el último guardado
    base = filas_base(stock, lt, sector, lista, guardados=lotes)
    if base.empty:
        st.info(f"No hay artículos activos de {lista.lower()}.")
        _anteriores(st, movs)
        return
    version = st.session_state.get(f"{K}_v", 0)
    kp = f"{K}_pend_{sector}_{lista}_{version}"
    pend = st.session_state.get(kp) or pendientes_vacios()
    filtro = st.text_input("Buscar", key=f"{K}_buscar", placeholder="Buscar artículo o lote",
                           label_visibility="collapsed")
    firma = (sector, lista, _norm(filtro), version)
    previo = st.session_state.get(f"{K}_mostrado")
    claves = set(base["_k"])
    vigente = isinstance(previo, pd.DataFrame) and all(
        k in claves for k in previo["_k"] if isinstance(k, str) and not k.startswith("N"))
    if st.session_state.get(f"{K}_firma") != firma or not vigente:  # renglones que ya no existen: se rearma
        st.session_state[f"{K}_ap"] = st.session_state.get(f"{K}_ap", 0) + 1
        st.session_state[f"{K}_firma"] = firma
        st.session_state[f"{K}_mostrado"] = vista(base, pend, filtro)
    apertura = st.session_state[f"{K}_ap"]
    mostrado = st.session_state[f"{K}_mostrado"]
    nombres = list(articulos(stock, lista)["articulo"].astype(str))
    cc = st.column_config
    ed = st.data_editor(
        mostrado, key=f"{K}_ed_{apertura}", hide_index=True, use_container_width=True, num_rows="dynamic",
        column_order=["Artículo", "Lote", "Vence", "Modificado", "Sistema", "Contado"], disabled=["Modificado", "Sistema"],
        height=min(42 + 35 * (len(mostrado) + 1), 620),
        column_config={"Artículo": cc.SelectboxColumn("Artículo", options=nombres, required=True),
                       "Lote": cc.TextColumn("Lote"),
                       "Vence": cc.TextColumn("Vence", help="Mes y año, por ejemplo 10/2026"),
                       "Modificado": cc.TextColumn("Últ. modificación"),
                       "Sistema": cc.NumberColumn("Sistema", format="%g"),
                       "Contado": cc.NumberColumn("Contado", min_value=0, step=1, format="%g")})
    pend = capturar(mostrado, ed, pend, base, apertura)
    st.session_state[kp] = pend
    n_cambios = len(pend["cambios"]) + len(pend["borrados"]) + len(pend["nuevos"])
    ult = ultimo_recuento(movs, sector_txt, lista)
    st.markdown(f"**{base['id_articulo'].nunique()} artículos · {len(base)} renglones** · "
                + (f"{n_cambios} corregidos" if n_cambios else "sin correcciones")
                + (f" · Último recuento: **{ult:%d/%m/%Y %H:%M}**" if ult else " · Sin recuentos anteriores"))
    if n_cambios:
        filas = []
        sist = {r["_k"]: r for r in base.to_dict("records")}
        for k, v in pend["cambios"].items():
            s = sist.get(k, {})
            filas.append({"Artículo": v.get("Artículo"), "Lote": v.get("Lote"), "Vence": v.get("Vence"),
                          "Sistema": _cant(s.get("Sistema", 0)), "Contado": _cant(v["Contado"] or 0), "": "corregido"})
        for k in pend["borrados"]:
            s = sist.get(k, {})
            filas.append({"Artículo": s.get("Artículo"), "Lote": s.get("Lote"), "Vence": s.get("Vence"),
                          "Sistema": _cant(s.get("Sistema", 0)), "Contado": "0", "": "ya no está"})
        for v in pend["nuevos"].values():
            filas.append({"Artículo": v.get("Artículo"), "Lote": v.get("Lote"), "Vence": v.get("Vence"), "Sistema": "0",
                          "Contado": _cant(v["Contado"] or 0), "": "nuevo"})
        with st.expander(f"Ver lo corregido ({n_cambios})", expanded=n_cambios <= 10):
            st.dataframe(pd.DataFrame(filas), hide_index=True, use_container_width=True)
    g1, g2 = st.columns([3, 1])
    if g1.button(f"Guardar recuento de {lista.lower()} · {sector_txt}", key=f"{K}_g", type="primary",
                 icon=":material/inventory:", use_container_width=True, disabled=not n_cambios):
        ahora = datetime.now()
        try:
            st2, lt2, mv2, acta, err = aplicar(stock, lt, movs, sector, lista, base, pend, usuario, ahora)
        except PermissionError as exc:
            st.error(str(exc))
            return
        if err:
            st.error(err)
            return
        try:
            if guardar_lotes is not None:
                guardar_lotes(lt2)  # primero los lotes: al guardar el stock ya suman lo mismo
        except Exception as exc:
            if type(exc).__name__ in {"RerunException", "StopException"}:
                raise
            st.error(f"No se pudieron guardar los lotes ({type(exc).__name__}).")
            return
        if guardar(st2, mv2, "Recuento guardado."):
            tocados = set(pend["cambios"]) | set(pend["borrados"])
            completo = acta + [{"Artículo": r["Artículo"], "Lote": r["Lote"], "Vence": r["Vence"],
                                "Sistema": r["Sistema"], "Contado": r["Sistema"], "Diferencia": 0.0, "nota": ""}
                               for r in base.to_dict("records") if r["_k"] not in tocados]
            st.session_state[f"{K}_v"] = version + 1
            st.session_state[f"{K}_acta"] = datos_acta(sector, lista, completo, base, usuario, ahora)
            st.session_state.pop(f"{K}_pdf_ultima", None)
            st.session_state[f"{K}_aviso"] = f"Recuento de {lista.lower()} ({sector_txt}) guardado."
            st.rerun()
    if n_cambios and g2.button("Descartar", key=f"{K}_desc", use_container_width=True):
        st.session_state[kp] = pendientes_vacios()
        st.session_state.pop(f"{K}_firma", None)
        st.rerun()
    _anteriores(st, movs)


def _anteriores(st: Any, movs: pd.DataFrame) -> None:
    actas = actas_anteriores(movs)
    if not actas:
        return
    with st.expander("Actas de recuentos anteriores"):
        etiquetas = [f"{a['fecha']:%d/%m/%Y %H:%M} · {a['lista'] or 'Recuento'} · {a['sector']} · {len(a['filas'])} cambios"
                     for a in actas]
        i = st.selectbox("Recuento", range(len(actas)), key=f"{K}_ant", format_func=lambda j: etiquetas[j])
        _boton_acta(st, actas[int(i)], f"ant_{int(i)}")
