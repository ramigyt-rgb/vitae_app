"""Historial de cambios: quién cambió qué, cuándo, y cómo estaba antes.

Se usa en Medicamentos Fertilidad (``med_auditoria``) y Farmacia (``farmacia_auditoria``). Cada vez que esos módulos
guardan una pestaña, se compara la pestaña de antes con la nueva por su clave y se anota una fila por alta, baja o
campo cambiado, con fecha y hora (Argentina) y el usuario. Las filas se AGREGAN al final de la pestaña del historial
(no se reescribe), así el historial no se puede pisar desde la pantalla. Nunca frena el guardado: si no se puede
anotar, se sigue igual.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Iterable

import pandas as pd

COLUMNAS = ["fecha_hora", "usuario", "pestana", "id", "registro", "accion", "campo", "antes", "despues"]
ALTA, BAJA, CAMBIO = "Alta", "Baja", "Cambio"
VEN_HISTORIAL = {"rchar"}  # el historial de cambios lo ve sólo rchar (Medicamentos Fertilidad y Farmacia)
_MAX = 300


def _txt(v: Any) -> str:
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    s = str(v).strip()
    if s.lower() in {"nan", "none", "nat"}:
        return ""
    if s.endswith(".0") and s[:-2].lstrip("-").isdigit():
        s = s[:-2]  # 5.0 = 5 (no es un cambio)
    return s


def puede_ver(usuario: str) -> bool:
    return str(usuario or "").strip().lower() in VEN_HISTORIAL


def _comparable(s: str) -> str:
    """TRUE = True, «2026-10-31 00:00:00» = «2026-10-31»."""
    t = s.lower()
    if t.endswith(" 00:00:00"):
        t = t[:-9]
    return t


def _ahora() -> str:
    try:
        from vitae.core import fecha

        return fecha.ahora().strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _resumen(fila: dict[str, Any], campos: Iterable[str]) -> str:
    partes = [f"{c}={_txt(fila.get(c))}" for c in campos if _txt(fila.get(c))]
    return "; ".join(partes)[:_MAX]


def diferencias(antes: pd.DataFrame | None, despues: pd.DataFrame | None, *, pestana: str, usuario: str,
                clave: str | Callable[[dict[str, Any]], str], registro: str | Callable[[dict[str, Any]], str] = "",
                ignorar: Iterable[str] = (), ahora: str = "") -> list[dict[str, str]]:
    """Filas de historial entre dos versiones de una pestaña (comparadas por ``clave``)."""
    sello = ahora or _ahora()
    ign = set(ignorar)

    def registros(df: pd.DataFrame | None) -> dict[str, dict[str, Any]]:
        if not isinstance(df, pd.DataFrame) or df.empty:
            return {}
        out: dict[str, dict[str, Any]] = {}
        for i, r in enumerate(df.to_dict("records")):
            k = clave(r) if callable(clave) else _txt(r.get(clave))
            out[k or f"#fila{i + 1}"] = r
        return out

    a, d = registros(antes), registros(despues)

    def nombre(r: dict[str, Any]) -> str:
        return (registro(r) if callable(registro) else _txt(r.get(registro)) if registro else "")[:120]

    filas: list[dict[str, str]] = []
    base = {"fecha_hora": sello, "usuario": usuario or "", "pestana": pestana}
    for k, r in d.items():
        if k not in a:
            campos = [c for c in r if c not in ign]
            filas.append({**base, "id": k, "registro": nombre(r), "accion": ALTA, "campo": "", "antes": "",
                          "despues": _resumen(r, campos)})
            continue
        viejo = a[k]
        for c in r:
            if c in ign:
                continue
            x, y = _txt(viejo.get(c)), _txt(r.get(c))
            if x != y and _comparable(x) != _comparable(y):
                try:
                    if float(x.replace(",", ".")) == float(y.replace(",", ".")):
                        continue  # mismo número escrito distinto
                except ValueError:
                    pass
                filas.append({**base, "id": k, "registro": nombre(r), "accion": CAMBIO, "campo": c,
                              "antes": x[:_MAX], "despues": y[:_MAX]})
    for k, r in a.items():
        if k not in d:
            campos = [c for c in r if c not in ign]
            filas.append({**base, "id": k, "registro": nombre(r), "accion": BAJA, "campo": "",
                          "antes": _resumen(r, campos), "despues": ""})
    return filas


def anotar(pestana_historial: str, filas: list[dict[str, str]]) -> bool:
    """Agrega las filas al final de la pestaña del historial (la crea si no está). → True si se anotó."""
    if not filas:
        return True
    try:
        from vitae.core import database as db

        ws = db.get_or_create_worksheet(pestana_historial)
        valores = [[_txt(f.get(c)) for c in COLUMNAS] for f in filas]
        primera = ws.row_values(1) if hasattr(ws, "row_values") else []
        if not primera:
            ws.append_rows([COLUMNAS] + valores, value_input_option="RAW")
        elif primera == ["Sin datos"]:
            ws.update([COLUMNAS] + valores)
        else:
            ws.append_rows(valores, value_input_option="RAW")
        with db._cache_lock:
            db._cache_tablas.pop(pestana_historial, None)
        return True
    except Exception as exc:  # pragma: no cover - sin conexión: no frena el guardado
        print(f"[auditoria] no se pudo anotar en {pestana_historial}: {type(exc).__name__}")
        return False


def normalizar(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    for c in COLUMNAS:
        if c not in x.columns:
            x[c] = ""
    x = x[COLUMNAS].fillna("").astype(str)
    return x[x["fecha_hora"].str.strip() != ""].sort_values("fecha_hora", ascending=False).reset_index(drop=True)


ETIQUETAS = {"fecha_hora": "Fecha y hora", "usuario": "Usuario", "pestana": "Dónde", "registro": "Qué",
             "accion": "Acción", "campo": "Campo", "antes": "Antes", "despues": "Después"}


def render(st: Any, raw: pd.DataFrame | None, *, clave: str, nombres_pestana: dict[str, str] | None = None) -> None:
    """Historial con filtros por usuario, fecha y texto."""
    h = normalizar(raw)
    if h.empty:
        st.info("Todavía no hay cambios registrados.")
        return
    nombres_pestana = nombres_pestana or {}
    c1, c2, c3 = st.columns([1, 1, 2])
    usuarios = ["Todos"] + sorted({u for u in h["usuario"] if u})
    u = c1.selectbox("Usuario", usuarios, key=f"{clave}_u")
    dias = c2.selectbox("Desde", ["Hoy", "7 días", "30 días", "Todo"], index=2, key=f"{clave}_d")
    buscar = c3.text_input("Buscar", key=f"{clave}_b", placeholder="Artículo, lote, campo…")
    x = h
    if u != "Todos":
        x = x[x["usuario"] == u]
    if dias != "Todo":
        n = {"Hoy": 0, "7 días": 7, "30 días": 30}[dias]
        desde = (pd.Timestamp(_ahora()[:10]) - pd.Timedelta(days=n)).strftime("%Y-%m-%d")
        x = x[x["fecha_hora"].str[:10] >= desde]
    if buscar.strip():
        t = buscar.strip().lower()
        x = x[x.apply(lambda r: t in " ".join(map(str, r.values)).lower(), axis=1)]
    vista = x.drop(columns=["id"]).copy()
    vista["pestana"] = vista["pestana"].map(lambda p: nombres_pestana.get(p, p))
    st.caption(f"{len(x)} cambios")
    st.dataframe(vista.rename(columns=ETIQUETAS), hide_index=True, use_container_width=True, height=520)
