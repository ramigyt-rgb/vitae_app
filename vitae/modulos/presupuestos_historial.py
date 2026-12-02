"""Registro de cambios de Presupuestos VMR / VM (Ramiro, dic-2026: «siempre con registros»).

Todo lo que se guarda desde el módulo —presupuestos (altas, ediciones, cambios de estado, anulaciones) y la lista de
precios (prácticas, códigos, obras sociales, valores)— queda en ``presupuestos_<empresa>_historial``: quién, cuándo, qué
y el antes → después de cada campo. Se arma comparando la pestaña antes y después de guardar, así no depende de qué
pantalla hizo el cambio. Nada se borra del historial.
"""
from __future__ import annotations

import json
from typing import Any, Callable

import pandas as pd

COLUMNAS = ["fecha_hora", "usuario", "seccion", "id", "referencia", "accion", "campo", "antes", "despues"]
ALTA, EDICION, ESTADO, BAJA = "Alta", "Edición", "Estado", "Baja"

# Columnas que se llenan solas: no son un cambio de la persona
_SOLAS = {"creado_por", "creado_el", "modificado_por", "modificado_el", "actualizado_por", "actualizado_el", "usuario",
          "subtotal", "iva", "total", "total_ars", "total_usd", "orden"}
NOMBRES = {"numero": "N°", "fecha": "Fecha", "vigencia_dias": "Válido (días)", "destinatario": "Para",
           "paciente": "Paciente", "dni": "DNI", "obra_social": "Obra social", "titulo": "Concepto", "items": "Renglones",
           "estado": "Estado", "observaciones": "Observaciones", "motivo_estado": "Motivo", "moneda": "Moneda",
           "cotizacion": "Cotización", "cotizacion_el": "Cotización del", "categoria": "Categoría", "item": "Ítem",
           "precio_particular": "Particular US$", "precio_obra_social": "Obra social", "precio_no_convenida":
           "No convenidas US$", "lleva_iva": "IVA particular", "activo": "Activo", "nombres_practicas":
           "Nombres en Prácticas", "nombre": "Nombre", "regla": "Regla", "base": "Base", "porcentaje": "Porcentaje",
           "nombres": "Otros nombres", "activa": "Activa", "practica_id": "Práctica", "obra_id": "Obra social",
           "codigo": "Código", "cantidad": "Cantidad", "valor": "Valor", "desde": "Desde", "origen": "Origen"}
_REFERENCIA = ("numero", "item", "nombre", "practica_id")


def tabla(empresa: str) -> str:
    return f"presupuestos_{empresa.lower()}_historial"


def secciones(empresa: str) -> dict[str, str]:
    """Pestañas del módulo que se registran → cómo se llaman en el historial."""
    from vitae.modulos import lista_precios as lp
    from vitae.modulos import presupuestos as pr

    t = lp.tablas(empresa)
    return {pr.EMPRESAS[empresa]["tabla"]: "Presupuestos", t["precios"]: "Lista de precios",
            t["obras"]: "Obras sociales", t["recetas"]: "Códigos", t["valores"]: "Valores"}


def _txt(v: Any) -> str:
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    s = str(v).strip()
    return s[:-2] if s.endswith(".0") and s[:-2].lstrip("-").isdigit() else s


def _limpia(df: pd.DataFrame | None) -> pd.DataFrame:
    x = df.copy() if isinstance(df, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    if len(x.columns) == 1 and _txt(x.columns[0]).lower() == "sin datos":
        x = pd.DataFrame()
    x = x.astype(object).where(pd.notnull(x), "") if len(x.columns) else x
    for c in x.columns:
        x[c] = x[c].map(_txt)
    if len(x.columns):
        x = x[(x != "").any(axis=1)]
    return x.reset_index(drop=True)


def renglones_texto(valor: Any) -> str:
    """Los renglones de un presupuesto (JSON) en algo legible: «2 × Ecografía $ 30.000; …»."""
    try:
        lista = json.loads(_txt(valor) or "[]")
    except (TypeError, ValueError):
        return _txt(valor)
    partes = []
    for i in lista if isinstance(lista, list) else []:
        if not isinstance(i, dict):
            continue
        cant = _txt(i.get("cant")) or "1"
        precio = i.get("precio")
        try:
            p = f" $ {float(precio):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        except (TypeError, ValueError):
            p = ""
        partes.append(f"{cant} × {_txt(i.get('det'))}{p}")
    return "; ".join(partes)


def _valor(col: str, v: Any) -> str:
    return renglones_texto(v) if col == "items" else _txt(v)


def _referencia(fila: dict[str, Any]) -> str:
    for c in _REFERENCIA:
        if _txt(fila.get(c)):
            extra = f" · {_txt(fila.get('obra_id'))}" if c == "practica_id" and _txt(fila.get("obra_id")) else ""
            return _txt(fila.get(c)) + extra
    return _txt(fila.get("id"))


def _resumen(fila: dict[str, Any]) -> str:
    partes = []
    for c, v in fila.items():
        if c in _SOLAS or c == "id" or not _txt(v):
            continue
        partes.append(f"{NOMBRES.get(c, c)}: {_valor(c, v)}")
    return " · ".join(partes)


def cambios(antes: pd.DataFrame | None, despues: pd.DataFrame | None, *, seccion: str, usuario: str,
            ahora: str) -> list[dict[str, str]]:
    """Un renglón por cambio. Con columna ``id``: altas, bajas y cada campo cambiado; sin ``id`` (códigos, valores):
    renglones que aparecen o desaparecen."""
    a, d = _limpia(antes), _limpia(despues)
    base = {"fecha_hora": ahora, "usuario": usuario, "seccion": seccion}
    out: list[dict[str, str]] = []
    if "id" in d.columns and (d["id"] != "").all() and ("id" in a.columns or a.empty):
        pa = {r["id"]: r for r in a.to_dict("records")} if len(a) else {}
        pd_ = {r["id"]: r for r in d.to_dict("records")}
        for id_, r in pd_.items():
            if id_ not in pa:
                out.append({**base, "id": id_, "referencia": _referencia(r), "accion": ALTA, "campo": "",
                            "antes": "", "despues": _resumen(r)})
                continue
            v = pa[id_]
            for c in dict.fromkeys(list(v) + list(r)):
                if c in _SOLAS or c == "id":
                    continue
                x, y = _txt(v.get(c)), _txt(r.get(c))
                if x == y:
                    continue
                if c == "items" and renglones_texto(x) == renglones_texto(y):
                    continue
                out.append({**base, "id": id_, "referencia": _referencia(r), "accion": ESTADO if c == "estado" else EDICION,
                            "campo": NOMBRES.get(c, c), "antes": _valor(c, x), "despues": _valor(c, y)})
        for id_, v in pa.items():
            if id_ not in pd_:
                out.append({**base, "id": id_, "referencia": _referencia(v), "accion": BAJA, "campo": "",
                            "antes": _resumen(v), "despues": ""})
        return out
    cols = list(dict.fromkeys(list(a.columns) + list(d.columns)))
    clave = [c for c in cols if c not in _SOLAS]

    def tuplas(x: pd.DataFrame) -> dict[tuple, dict[str, Any]]:
        if x.empty:
            return {}
        x = x.reindex(columns=cols, fill_value="")
        return {tuple(r[c] for c in clave): r for r in x.to_dict("records")}

    ta, td = tuplas(a), tuplas(d)
    for k, r in td.items():
        if k not in ta:
            out.append({**base, "id": "", "referencia": _referencia(r), "accion": ALTA, "campo": "", "antes": "",
                        "despues": _resumen(r)})
    for k, r in ta.items():
        if k not in td:
            out.append({**base, "id": "", "referencia": _referencia(r), "accion": BAJA, "campo": "",
                        "antes": _resumen(r), "despues": ""})
    return out


def agregar(hist: pd.DataFrame | None, filas: list[dict[str, str]]) -> pd.DataFrame:
    h = _limpia(hist)
    for c in COLUMNAS:
        if c not in h.columns:
            h[c] = ""
    nuevo = pd.DataFrame(filas, columns=COLUMNAS)
    return pd.concat([h[COLUMNAS], nuevo], ignore_index=True) if len(nuevo) else h[COLUMNAS]


def con_registro(empresa: str, leer: Callable[[str], Any], guardar: Callable[[str, pd.DataFrame], Any], usuario: str,
                 ahora: Callable[[], str] | None = None) -> Callable[[str, pd.DataFrame], Any]:
    """``guardar`` que además deja el registro de lo que cambió en las pestañas del módulo."""
    regs = secciones(empresa)
    t_hist = tabla(empresa)

    def _sello() -> str:
        if ahora is not None:
            return ahora()
        from vitae.modulos import presupuestos as pr

        return pr._ahora()

    def _leer(t: str) -> pd.DataFrame | None:
        try:
            x = leer(t)
            return x if isinstance(x, pd.DataFrame) else None
        except Exception:
            return None

    def guardar_con_registro(t: str, df: pd.DataFrame) -> Any:
        sec = regs.get(str(t).lower())
        filas = cambios(_leer(t), df, seccion=sec, usuario=usuario, ahora=_sello()) if sec else []
        res = guardar(t, df)
        if filas:
            guardar(t_hist, agregar(_leer(t_hist), filas))
        return res

    return guardar_con_registro


def preparar(hist: pd.DataFrame | None) -> pd.DataFrame:
    h = agregar(hist, [])
    h["_orden"] = range(len(h))
    return h.sort_values("_orden", ascending=False).drop(columns="_orden").reset_index(drop=True)
