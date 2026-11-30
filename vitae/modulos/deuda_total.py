"""Deuda total: los cortes de deuda de VMR y VM, como la planilla «DEUDA TOTAL», con evolución y análisis.

La planilla: un bloque por corte (fecha), con DEUDA IMPOSITIVA VITAE MEDICINA REPRODUCTIVA y VITAE MEDICAL.
Cada bloque lista los conceptos por grupo (ARCA: F 931, IVA, planes de pago · DGR: actividades
económicas · SINDICATOS: ATSA-FATSA · MUNICIPALIDAD: TISHH · préstamos, anticipos, proveedores, gastos
comunes, edificio, ACLISASA, honorarios…) con su nota («sin intereses», «según facturación», «4,75%…»),
y TOTAL $ / TOTAL USD.

Pestaña ``deuda_total_cortes``: una fila por corte × empresa × concepto (importe y moneda). Los totales de
la planilla se guardan aparte (``grupo = CONTROL``) sólo para comparar: el total real es la suma de todo.
Pesos y dólares nunca se suman.
"""
from __future__ import annotations

import html
import io
import re
import unicodedata
import uuid
from datetime import date, datetime
from typing import Any, Callable

import pandas as pd

TABLA = "deuda_total_cortes"
EMPRESAS = {"VMR": "Vitae Medicina Reproductiva", "VM": "Vitae Medical"}
GRUPOS = ["ARCA", "DGR", "Sindicatos", "Municipalidad", "Bancos y préstamos", "Proveedores", "Edificio",
          "Honorarios", "Otros"]
NATURALEZA = {"ARCA": "Fiscal", "DGR": "Fiscal", "Municipalidad": "Fiscal", "Sindicatos": "Laboral",
              "Bancos y préstamos": "Financiera", "Proveedores": "Comercial", "Edificio": "Comercial",
              "Honorarios": "Comercial", "Otros": "Comercial"}
COLOR_GRUPO = {"ARCA": "#8C2853", "DGR": "#B5306B", "Sindicatos": "#C58A32", "Municipalidad": "#D9A55B",
               "Bancos y préstamos": "#2F6F8F", "Proveedores": "#4F7CAC", "Edificio": "#2F7D4F",
               "Honorarios": "#6E8F3A", "Otros": "#8A7F85"}
CONTROL = "CONTROL"
COLUMNAS = ["id", "corte", "fecha_corte", "empresa", "grupo", "concepto", "moneda", "importe", "nota", "orden",
            "creado_el", "origen", "modo"]
_TITULOS_EMPRESA = {"medicina reproductiva": "VMR", "medical": "VM"}
_ENCABEZADOS_GRUPO = {"arca": "ARCA", "afip": "ARCA", "dgr": "DGR", "rentas": "DGR", "sindicatos": "Sindicatos",
                      "municipalidad": "Municipalidad"}


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def _txt(v: Any) -> str:
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    t = str(v).strip()
    return "" if t.lower() in {"nan", "none", "nat"} else t


def _norm(v: Any) -> str:
    t = unicodedata.normalize("NFKD", _txt(v).lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9%]+", " ", t).strip()


def numero(v: Any) -> float:
    if isinstance(v, bool):
        return 0.0
    if isinstance(v, (int, float)):
        return 0.0 if pd.isna(v) else float(v)
    t = _txt(v)
    if not re.search(r"\d", t) or re.search(r"[a-zA-Z]{3,}", t.replace("USD", "").replace("US", "")):
        return 0.0
    if re.search(r"\d\s*/\s*\d", t):
        return 0.0  # una fecha («11/25», «31/7/25»), no un importe
    t = re.sub(r"[^\d,.\-]", "", t)
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(",", ".") if len(t.split(",")[-1]) != 3 else t.replace(",", "")
    elif t.count(".") > 1 or (t.count(".") == 1 and len(t.split(".")[-1]) == 3):
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return 0.0


def dinero(v: float, moneda: str = "ARS", dec: int = 2) -> str:
    x = float(v or 0)
    s = f"{abs(x):,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if x < 0 else "") + ("US$ " if moneda == "USD" else "$ ") + s


_MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
          "noviembre", "diciembre"]


def nombre_corte(c: str) -> str:
    try:
        p = pd.Period(c, freq="M")
        return f"{_MESES[p.month - 1][:3]}-{str(p.year)[2:]}"
    except Exception:
        return c


def nombre_corte_largo(c: str) -> str:
    try:
        p = pd.Period(c, freq="M")
        return f"{_MESES[p.month - 1].capitalize()} {p.year}"
    except Exception:
        return c


def eje_fechas(cs: list[str]) -> pd.DatetimeIndex:
    """Eje de los gráficos en orden de fecha (con texto se ordenaría alfabéticamente: abr, ago, dic…)."""
    return pd.DatetimeIndex([pd.Period(c, freq="M").to_timestamp() for c in cs], name="Corte")


def corte_de(v: Any) -> str:
    """«Hasta 31/7/25», «11/25», «3/26», «2026-11», «noviembre 2026» → AAAA-MM."""
    if isinstance(v, (date, datetime, pd.Timestamp)):
        return str(pd.Timestamp(v).to_period("M"))
    t = _norm(v)
    m = re.search(r"(\d{1,2}) (\d{1,2}) (\d{2,4})", t)
    if m:
        a = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        return f"{a}-{int(m[2]):02d}"
    m = re.search(r"(\d{4}) (\d{1,2})", t)
    if m and 1 <= int(m[2]) <= 12:
        return f"{m[1]}-{int(m[2]):02d}"
    m = re.search(r"(?<!\d)(\d{1,2}) (\d{2,4})(?!\d)", t)
    if m and 1 <= int(m[1]) <= 12:
        a = int(m[2]) + (2000 if len(m[2]) == 2 else 0)
        return f"{a}-{int(m[1]):02d}"
    for i, mes in enumerate(_MESES):
        if mes in t or (len(t) >= 3 and t.startswith(mes[:3])):
            m = re.search(r"(\d{2,4})", t)
            if m:
                a = int(m[1]) + (2000 if len(m[1]) == 2 else 0)
                return f"{a}-{i + 1:02d}"
    return ""


def grupo_de(concepto: str, seccion: str = "") -> str:
    """El grupo de un concepto (la sección de la planilla manda; si no, por el nombre)."""
    if seccion in GRUPOS:
        return seccion
    t = _norm(concepto)
    palabras = set(t.split())
    if "proveedor" in t or "proveedores" in palabras:
        return "Proveedores"
    if palabras & {"iva", "arca", "afip", "f931", "ganancias", "ganancia"} or "f 931" in t or "plan de pago" in t \
            or "planes de pago" in t:
        return "ARCA"
    if "actividades economicas" in t or "dgr" in t or "ingresos brutos" in t:
        return "DGR"
    if "atsa" in t or "sindic" in t or "fatsa" in t:
        return "Sindicatos"
    if "tish" in t or "municip" in t:
        return "Municipalidad"
    if "prestamo" in t or "banco" in t:
        return "Bancos y préstamos"
    if "proveedor" in t:
        return "Proveedores"
    if "edificio" in t or "gastos comunes" in t:
        return "Edificio"
    if "honorario" in t:
        return "Honorarios"
    return "Otros"


def moneda_de(concepto: str) -> str:
    return "USD" if re.search(r"\busd\b|u\$s|us\$|dolar", _norm(concepto) + " " + _txt(concepto).lower()) else "ARS"


# ---------------------------------------------------------------------------
# Lectura y cálculos
# ---------------------------------------------------------------------------
def normalizar(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    if len(x.columns) == 1 and _norm(x.columns[0]) == "sin datos":
        x = pd.DataFrame()
    for c in COLUMNAS:
        if c not in x.columns:
            x[c] = ""
    x = x[COLUMNAS + [c for c in x.columns if c not in COLUMNAS]].astype(object)
    x = x.where(pd.notnull(x), "")
    for c in x.columns:
        x[c] = x[c].map(_txt)
    x["corte"] = x["corte"].map(lambda v: corte_de(v) if v else "")
    x = x[(x["corte"] != "") & (x["concepto"] != "")].reset_index(drop=True)
    x.loc[~x["empresa"].isin(list(EMPRESAS)), "empresa"] = "VMR"
    x.loc[~x["moneda"].isin(["ARS", "USD"]), "moneda"] = x.loc[~x["moneda"].isin(["ARS", "USD"]), "concepto"].map(moneda_de)
    sin_grupo = ~x["grupo"].isin(GRUPOS + [CONTROL])
    x.loc[sin_grupo, "grupo"] = x.loc[sin_grupo, "concepto"].map(grupo_de)
    sin = x["id"] == ""
    if sin.any():
        import hashlib

        x.loc[sin, "id"] = [f"DT-{hashlib.md5(f'{c}|{e}|{k}|{i}'.encode()).hexdigest()[:10].upper()}"
                            for i, c, e, k in zip(x.index[sin], x.loc[sin, "corte"], x.loc[sin, "empresa"],
                                                  x.loc[sin, "concepto"])]
    return x


def preparar(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = normalizar(raw)
    x["_importe"] = x["importe"].map(numero).astype(float)
    x["_orden"] = x["orden"].map(numero).astype(float)
    x["_control"] = (x["grupo"] == CONTROL).astype(bool)
    x["_naturaleza"] = x["grupo"].map(NATURALEZA).fillna("")
    return x


def cortes(d: pd.DataFrame) -> list[str]:
    return sorted(set(d["corte"]))


def deuda(d: pd.DataFrame) -> pd.DataFrame:
    """Las filas de deuda (sin los totales de control)."""
    return d[~d["_control"]]


def totales(d: pd.DataFrame) -> pd.DataFrame:
    """Por corte: total $ y USD (real = suma de todo), por empresa, y el total que decía la planilla."""
    filas = []
    dd = deuda(d)
    for c in cortes(d):
        x = dd[dd["corte"] == c]
        ctl = d[(d["corte"] == c) & d["_control"]]
        fila = {"corte": c, "Corte": nombre_corte(c), "ARS": float(x.loc[x["moneda"] == "ARS", "_importe"].sum()),
                "USD": float(x.loc[x["moneda"] == "USD", "_importe"].sum())}
        for e in EMPRESAS:
            fila[f"ARS {e}"] = float(x.loc[(x["moneda"] == "ARS") & (x["empresa"] == e), "_importe"].sum())
            fila[f"USD {e}"] = float(x.loc[(x["moneda"] == "USD") & (x["empresa"] == e), "_importe"].sum())
        pl_ars = ctl.loc[ctl["moneda"] == "ARS", "_importe"]
        pl_usd = ctl.loc[ctl["moneda"] == "USD", "_importe"]
        fila["Planilla ARS"] = float(pl_ars.sum()) if len(pl_ars) else None
        fila["Planilla USD"] = float(pl_usd.sum()) if len(pl_usd) else None
        filas.append(fila)
    t = pd.DataFrame(filas)
    if not t.empty:
        t["Var ARS"] = t["ARS"].diff()
        t["Var %"] = (t["ARS"].pct_change() * 100).round(1)
    return t


def por_grupo(d: pd.DataFrame, corte: str, moneda: str = "ARS") -> pd.DataFrame:
    x = deuda(d)
    x = x[(x["corte"] == corte) & (x["moneda"] == moneda)]
    g = x.groupby("grupo")["_importe"].sum()
    out = pd.DataFrame({"Grupo": g.index, "Importe": g.values})
    tot = out["Importe"].sum()
    out["%"] = (out["Importe"] / tot * 100).round(1) if tot else 0.0
    out["Naturaleza"] = out["Grupo"].map(NATURALEZA)
    orden = {g_: i for i, g_ in enumerate(GRUPOS)}
    return out.sort_values("Grupo", key=lambda s: s.map(orden)).reset_index(drop=True)


def matriz(d: pd.DataFrame, empresa: str, moneda: str | None = None) -> pd.DataFrame:
    """Como la planilla pero en el tiempo: una fila por concepto (en su grupo) y una columna por corte."""
    x = deuda(d)
    x = x[x["empresa"] == empresa]
    if moneda:
        x = x[x["moneda"] == moneda]
    if x.empty:
        return pd.DataFrame()
    cs = cortes(d)
    orden_g = {g_: i for i, g_ in enumerate(GRUPOS)}
    claves = (x.assign(_k=x["concepto"].map(_norm))
              .sort_values(["_orden", "corte"])
              .drop_duplicates("_k", keep="last"))
    claves = claves.assign(_g=claves["grupo"].map(orden_g).fillna(99)).sort_values(["_g", "_orden"], kind="mergesort")
    filas = []
    for _, k in claves.iterrows():
        f = {"Grupo": k["grupo"], "Concepto": k["concepto"], "Moneda": k["moneda"]}
        mismos = x[x["concepto"].map(_norm) == _norm(k["concepto"])]
        for c in cs:
            v = mismos.loc[mismos["corte"] == c, "_importe"]
            f[c] = float(v.sum()) if len(v) else None
        ult = mismos.sort_values("corte").iloc[-1]
        f["Nota"] = ult["nota"]
        filas.append(f)
    return pd.DataFrame(filas)


def variaciones(d: pd.DataFrame, desde: str, hasta: str, moneda: str = "ARS") -> pd.DataFrame:
    """Cuánto cambió cada concepto entre dos cortes (lo que más bajó primero)."""
    x = deuda(d)
    x = x[x["moneda"] == moneda]
    a = x[x["corte"] == desde].groupby(["empresa", x["concepto"].map(_norm)])["_importe"].sum()
    b = x[x["corte"] == hasta].groupby(["empresa", x["concepto"].map(_norm)])["_importe"].sum()
    nombres = dict(zip(zip(x["empresa"], x["concepto"].map(_norm)), x["concepto"]))
    claves = sorted(set(a.index) | set(b.index))
    filas = []
    for k in claves:
        va, vb = float(a.get(k, 0.0)), float(b.get(k, 0.0))
        filas.append({"Empresa": k[0], "Concepto": nombres.get(k, k[1]), "Antes": va, "Ahora": vb,
                      "Variación": vb - va, "%": round((vb - va) / va * 100, 1) if va else None})
    return pd.DataFrame(filas).sort_values("Variación").reset_index(drop=True) if filas else pd.DataFrame()


def tendencia(t: pd.DataFrame, moneda: str = "ARS") -> dict[str, Any]:
    """Ritmo de baja (por mes, entre el primer y el último corte, y entre los dos últimos) y cuándo llegaría a
    cero si sigue igual (lineal por mínimos cuadrados sobre los cortes)."""
    t = t[t[moneda] > 0] if not t.empty else t
    if len(t) < 2:
        return {"hay": False}
    p = [pd.Period(c, freq="M") for c in t["corte"]]
    meses = [(x - p[0]).n for x in p]
    y = list(t[moneda])
    total_meses = meses[-1] or 1
    por_mes = (y[-1] - y[0]) / total_meses
    ult_meses = (meses[-1] - meses[-2]) or 1
    por_mes_ult = (y[-1] - y[-2]) / ult_meses
    n = len(y)
    mx, my = sum(meses) / n, sum(y) / n
    den = sum((m - mx) ** 2 for m in meses)
    pend = sum((m - mx) * (v - my) for m, v in zip(meses, y)) / den if den else 0.0
    base = my - pend * mx
    cero = None
    if pend < 0:
        mes_cero = -base / pend
        cero = str(p[0] + int(round(mes_cero)))
    proy = {k: max(base + pend * (meses[-1] + k), 0.0) for k in (6, 12)}
    return {"hay": True, "por_mes": por_mes, "por_mes_ultimo": por_mes_ult, "pendiente": pend, "cero": cero,
            "proy_6": proy[6], "proy_12": proy[12], "baja_total": y[0] - y[-1],
            "baja_pct": (y[0] - y[-1]) / y[0] * 100 if y[0] else 0.0, "desde": t["corte"].iloc[0],
            "hasta": t["corte"].iloc[-1]}


def plan_pago(deuda_actual: float, pago_mensual: float, desde: str) -> dict[str, Any]:
    """Si se pagan X por mes (sin intereses nuevos): en cuántos meses se cancela y el cronograma."""
    if pago_mensual <= 0 or deuda_actual <= 0:
        return {"meses": None, "fin": None, "cronograma": pd.DataFrame()}
    filas, saldo_, k = [], deuda_actual, 0
    inicio = pd.Period(desde, freq="M")
    while saldo_ > 0.004 and k < 240:
        k += 1
        pago = min(pago_mensual, saldo_)
        saldo_ -= pago
        filas.append({"Mes": nombre_corte(str(inicio + k)), "_fecha": (inicio + k).to_timestamp(), "Pago": pago,
                      "Queda": saldo_})
    return {"meses": k, "fin": str(inicio + k), "cronograma": pd.DataFrame(filas)}


def control_planilla(d: pd.DataFrame) -> pd.DataFrame:
    """Diferencias entre el TOTAL que decía la planilla y la suma real de cada corte (con lo que no sumaba)."""
    t = totales(d)
    filas = []
    for _, r in t.iterrows():
        for mon in ("ARS", "USD"):
            pl = r.get(f"Planilla {mon}")
            if pl is None or pd.isna(pl):
                continue
            dif = r[mon] - pl
            if abs(dif) > 0.004:
                filas.append({"Corte": r["Corte"], "Moneda": mon, "Planilla": pl, "Suma real": r[mon], "Diferencia": dif})
    return pd.DataFrame(filas)


def resumen(d: pd.DataFrame) -> dict[str, Any]:
    t = totales(d)
    if t.empty:
        return {"hay": False}
    u = t.iloc[-1]
    a = t.iloc[-2] if len(t) > 1 else None
    return {"hay": True, "corte": u["corte"], "ars": float(u["ARS"]), "usd": float(u["USD"]),
            "por_empresa": {e: {"ars": float(u[f"ARS {e}"]), "usd": float(u[f"USD {e}"])} for e in EMPRESAS},
            "var_ars": float(u["ARS"] - a["ARS"]) if a is not None else None,
            "var_pct": float((u["ARS"] - a["ARS"]) / a["ARS"] * 100) if a is not None and a["ARS"] else None,
            "anterior": a["corte"] if a is not None else None, "cortes": int(len(t)),
            "tendencia": tendencia(t)}


# ---------------------------------------------------------------------------
# Cambios
# ---------------------------------------------------------------------------
def guardar_corte(raw: pd.DataFrame | None, corte: str, filas: pd.DataFrame, *, fecha_corte: Any = None,
                  modo: str = "manual", ahora: datetime | None = None) -> pd.DataFrame:
    """Reemplaza el corte con las filas dadas (Empresa, Grupo, Concepto, Moneda, Importe, Nota, Origen). Conserva los
    totales de control que tuviera. ``modo`` = auto (corte automático de fin de mes, se puede actualizar solo) o
    manual (alguien lo guardó: no se toca más)."""
    from vitae.core import fecha as fx

    x = normalizar(raw)
    ctl = x[(x["corte"] == corte) & (x["grupo"] == CONTROL)]
    previa = x[(x["corte"] == corte) & (x["grupo"] != CONTROL)]
    x = x[x["corte"] != corte]
    ahora = (ahora or fx.ahora()).strftime("%Y-%m-%d %H:%M:%S")
    if not fecha_corte and len(previa):
        fecha_corte = next((f for f in previa["fecha_corte"] if f), None)
    nuevas = []
    for k, (_, r) in enumerate(filas.iterrows()):
        concepto = _txt(r.get("Concepto"))
        imp = numero(r.get("Importe"))
        if not concepto:
            continue
        mon = _txt(r.get("Moneda")) if _txt(r.get("Moneda")) in ("ARS", "USD") else moneda_de(concepto)
        nuevas.append({"id": f"DT-{uuid.uuid4().hex[:10].upper()}", "corte": corte,
                       "fecha_corte": pd.Timestamp(fecha_corte).strftime("%Y-%m-%d") if fecha_corte else "",
                       "empresa": _txt(r.get("Empresa")) if _txt(r.get("Empresa")) in EMPRESAS else "VMR",
                       "grupo": _txt(r.get("Grupo")) if _txt(r.get("Grupo")) in GRUPOS else grupo_de(concepto),
                       "concepto": concepto.upper(), "moneda": mon, "importe": f"{imp:.2f}" if imp else "",
                       "nota": _txt(r.get("Nota")), "orden": str(k), "creado_el": ahora,
                       "origen": _txt(r.get("Origen")) or "Manual", "modo": modo})
    out = pd.concat([x, ctl, pd.DataFrame(nuevas, columns=x.columns)], ignore_index=True)
    return out.sort_values(["corte", "orden"], key=lambda s: s.map(numero) if s.name == "orden" else s,
                           kind="mergesort").reset_index(drop=True)


def borrar_corte(raw: pd.DataFrame | None, corte: str) -> pd.DataFrame:
    x = normalizar(raw)
    return x[x["corte"] != corte].reset_index(drop=True)


def filas_editor(d: pd.DataFrame, corte: str | None) -> pd.DataFrame:
    """Las filas de un corte para editar (o del último, para armar uno nuevo)."""
    cols = ["Empresa", "Grupo", "Concepto", "Moneda", "Importe", "Nota", "Origen"]
    if not corte:
        return pd.DataFrame(columns=cols)
    x = deuda(d)
    x = x[x["corte"] == corte].sort_values("_orden", kind="mergesort")
    return pd.DataFrame({"Empresa": x["empresa"], "Grupo": x["grupo"], "Concepto": x["concepto"], "Moneda": x["moneda"],
                         "Importe": x["_importe"], "Nota": x["nota"],
                         "Origen": [o or "Manual" for o in x["origen"]]}).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Importar la planilla «DEUDA TOTAL» (bloques por corte, uno al lado del otro)
# ---------------------------------------------------------------------------
def _celdas(contenido: bytes, nombre: str = "") -> list[list[Any]]:
    if nombre.lower().endswith(".csv"):
        df = pd.read_csv(io.BytesIO(contenido), header=None, dtype=object, sep=None, engine="python")
        return df.where(pd.notnull(df), None).values.tolist()
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(contenido), data_only=True, read_only=True)
    # El libro entero (GestionVitae) tiene muchas hojas: primero la que se llama DEUDA TOTAL; si no, la que tenga
    # los bloques «DEUDA IMPOSITIVA VITAE … REPRODUCTIVA / MEDICAL».
    hojas = sorted(wb.worksheets, key=lambda w: 0 if _norm(w.title) == "deuda total" else
                   1 if "deuda total" in _norm(w.title) else 2)
    for ws in hojas:
        try:
            ws.reset_dimensions()  # Sheets a veces exporta mal el tamaño de la hoja y se cortan filas/columnas
        except AttributeError:
            pass
        filas = [list(r) for r in ws.iter_rows(values_only=True)]
        if any("deuda" in _norm(c) and ("reproductiva" in _norm(c) or "medical" in _norm(c))
               for f in filas[:80] for c in f if isinstance(c, str)):
            return filas
    return []


def hojas_de(contenido: bytes, nombre: str = "") -> list[str]:
    if nombre.lower().endswith(".csv"):
        return []
    try:
        from openpyxl import load_workbook

        return list(load_workbook(io.BytesIO(contenido), read_only=True).sheetnames)
    except Exception:
        return []


def leer_planilla(contenido: bytes, nombre: str = "") -> pd.DataFrame:
    """Todos los cortes de la hoja: cada bloque «DEUDA IMPOSITIVA VITAE …» con su fecha arriba del valor."""
    m = _celdas(contenido, nombre)
    filas_n = len(m)
    ancho = max((len(r) for r in m), default=0)
    m = [list(r) + [None] * (ancho - len(r)) for r in m]
    titulos = [(i, j) for i in range(filas_n) for j in range(ancho)
               if "deuda" in _norm(m[i][j]) and ("reproductiva" in _norm(m[i][j]) or "medical" in _norm(m[i][j]))]
    salida = []
    cortes_col: dict[int, tuple[str, str]] = {}
    for i, j in sorted(titulos, key=lambda t: (t[1], t[0])):
        empresa = next((e for k, e in _TITULOS_EMPRESA.items() if k in _norm(m[i][j])), "VMR")
        # columnas: concepto = la del título; valor = la primera a la derecha con fecha o números; nota = la siguiente
        col_c = j
        col_v = None
        for jj in range(col_c + 1, min(col_c + 5, ancho)):
            vals = [numero(m[r][jj]) for r in range(i + 1, min(i + 25, filas_n))]
            if sum(1 for v in vals if v > 0) >= 2:
                col_v = jj
                break
        if col_v is None:
            continue
        col_n = col_v + 1 if col_v + 1 < ancho else None
        # fecha del corte: arriba del valor (fila del título o la siguiente); el del bloque VMR vale para el VM
        etiqueta = next((_txt(m[r][col_v]) if not isinstance(m[r][col_v], (datetime, date)) else
                         pd.Timestamp(m[r][col_v]).strftime("%m/%y")
                         for r in range(max(i - 1, 0), min(i + 3, filas_n)) if corte_de(m[r][col_v])), "")
        corte = corte_de(etiqueta)
        if not corte and col_v in cortes_col:
            corte, etiqueta = cortes_col[col_v]
        if not corte and col_v + 1 < ancho:
            # sin fecha arriba del valor: el mes de la columna de notas («julio 25»)
            etiqueta = next((_txt(m[r][col_v + 1]) for r in range(i, min(i + 3, filas_n)) if corte_de(m[r][col_v + 1])), "")
            corte = corte_de(etiqueta)
        if not corte and col_v in cortes_col:
            corte, etiqueta = cortes_col[col_v]
        if not corte:
            continue
        cortes_col[col_v] = (corte, etiqueta)
        nota_col = _txt(m[i + 1][col_n]) if col_n is not None and i + 1 < filas_n else ""
        seccion = ""
        orden = 0
        for r in range(i + 1, filas_n):
            etq = _txt(m[r][col_c])
            n_etq = _norm(etq)
            if "deuda" in n_etq and ("reproductiva" in n_etq or "medical" in n_etq):
                break
            if not etq:
                seccion = ""  # una fila vacía cierra la sección (ARCA, DGR…)
                continue
            valor = m[r][col_v]
            nota = _txt(m[r][col_n]) if col_n is not None else ""
            if n_etq.startswith("total"):
                mon = "USD" if "usd" in n_etq else "ARS"
                if numero(valor) > 0:
                    salida.append({"corte": corte, "empresa": "VMR", "grupo": CONTROL,
                                   "concepto": f"TOTAL PLANILLA {mon}", "moneda": mon, "importe": numero(valor),
                                   "nota": etiqueta, "orden": 999})
                if mon == "USD":
                    break
                continue
            if n_etq in _ENCABEZADOS_GRUPO and numero(valor) <= 0:
                seccion = _ENCABEZADOS_GRUPO[n_etq]
                continue
            imp = numero(valor)
            nota_valor = numero(m[r][col_n]) if col_n is not None else 0.0
            if imp <= 0 and nota_valor > 0:
                # el importe está en la columna de notas (p. ej. «julio 25»)
                imp, nota = nota_valor, f"valor de la columna «{nota_col}»" if nota_col else ""
            if imp <= 0 and not nota:
                continue
            orden += 1
            # el nombre manda; la sección sólo para lo que el nombre no dice (y se cierra al cambiar de tema)
            por_nombre = grupo_de(etq)
            if por_nombre != "Otros":
                grupo = por_nombre
                if seccion and por_nombre != seccion:
                    seccion = ""
            else:
                grupo = seccion or "Otros"
            salida.append({"corte": corte, "empresa": empresa, "grupo": grupo, "concepto": etq.upper(),
                           "moneda": moneda_de(etq), "importe": imp, "nota": "" if numero(nota) else nota, "orden": orden})
    out = pd.DataFrame(salida, columns=["corte", "empresa", "grupo", "concepto", "moneda", "importe", "nota", "orden"])
    # los totales de control son de la empresa VITAE (los dos bloques): uno por corte y moneda
    if not out.empty:
        ctl = out["grupo"] == CONTROL
        out.loc[ctl, "empresa"] = "VMR"
        out = pd.concat([out[~ctl], out[ctl].drop_duplicates(["corte", "moneda"], keep="last")], ignore_index=True)
    return out


def importar(raw: pd.DataFrame | None, leidas: pd.DataFrame, *, reemplazar: bool = True) -> tuple[pd.DataFrame, list[str]]:
    """Carga los cortes leídos; los cortes que ya estaban se reemplazan (si ``reemplazar``) o se dejan."""
    x = normalizar(raw)
    cs = sorted(set(leidas["corte"]))
    if not reemplazar:
        cs = [c for c in cs if c not in set(x["corte"])]
    x = x[~x["corte"].isin(cs)]
    from vitae.core import fecha as fx

    ahora = fx.sello()
    nuevas = leidas[leidas["corte"].isin(cs)].copy()
    nuevas = pd.DataFrame({"id": [f"DT-{uuid.uuid4().hex[:10].upper()}" for _ in range(len(nuevas))],
                           "corte": nuevas["corte"].values, "fecha_corte": "", "empresa": nuevas["empresa"].values,
                           "grupo": nuevas["grupo"].values, "concepto": nuevas["concepto"].values,
                           "moneda": nuevas["moneda"].values, "importe": [f"{v:.2f}" if v else "" for v in nuevas["importe"]],
                           "nota": nuevas["nota"].values, "orden": [str(int(o)) for o in nuevas["orden"]],
                           "creado_el": ahora, "origen": "Planilla", "modo": "manual"})
    return pd.concat([x, nuevas[x.columns.intersection(nuevas.columns)]], ignore_index=True), cs


# ---------------------------------------------------------------------------
# Exportar
# ---------------------------------------------------------------------------
def excel(d: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    t = totales(d)
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        if not t.empty:
            t.drop(columns=["corte"]).to_excel(w, sheet_name="Evolución", index=False)
        for e in EMPRESAS:
            mt = matriz(d, e)
            if not mt.empty:
                mt.rename(columns={c: nombre_corte(c) for c in cortes(d)}).to_excel(w, sheet_name=f"Planilla {e}", index=False)
        if not t.empty:
            por_grupo(d, t.iloc[-1]["corte"]).to_excel(w, sheet_name="Composición", index=False)
            if len(t) > 1:
                variaciones(d, t.iloc[0]["corte"], t.iloc[-1]["corte"]).to_excel(w, sheet_name="Variaciones", index=False)
        cp = control_planilla(d)
        if not cp.empty:
            cp.to_excel(w, sheet_name="Control planilla", index=False)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
_CSS = """<style>
.dt2-k{display:grid;grid-template-columns:repeat(auto-fit,minmax(185px,1fr));gap:.6rem;margin:.1rem 0 .9rem}
.dt2-k div{border:1px solid #E8E3E6;border-radius:12px;padding:.6rem .85rem;background:#fff}
.dt2-k span{display:block;font-size:.7rem;text-transform:uppercase;letter-spacing:.04em;color:#8A7F85;font-weight:600}
.dt2-k b{font-size:1.28rem;color:#1F1A1D;font-variant-numeric:tabular-nums}
.dt2-k small{display:block;font-size:.75rem;color:#8A7F85}
.dt2-k .ok small{color:#2F7D4F}.dt2-k .mal small{color:#B14E5E}
.dt2-bar{display:flex;height:12px;border-radius:999px;overflow:hidden;background:#F1ECEF;margin:.3rem 0 .5rem}
.dt2-bar i{display:block;height:100%}
.dt2-ley{display:flex;flex-wrap:wrap;gap:.35rem .9rem;font-size:.78rem;color:#3A3236;margin-bottom:.8rem}
.dt2-ley span{display:inline-flex;align-items:center;gap:.3rem}.dt2-ley i{width:10px;height:10px;border-radius:3px;display:inline-block}
.dt2-pl{border:1px solid #E8E3E6;border-radius:10px;overflow:auto;margin-bottom:1rem;background:#fff}
.dt2-pl table{border-collapse:collapse;width:100%;font-size:.8rem;font-variant-numeric:tabular-nums}
.dt2-pl th{background:#E9B6C8;color:#3A1426;font-weight:800;padding:.35rem .5rem;text-align:right;white-space:nowrap;
 position:sticky;top:0}
.dt2-pl th:first-child{text-align:left}
.dt2-pl td{padding:.26rem .5rem;border-top:1px solid #F1ECEF;text-align:right;white-space:nowrap}
.dt2-pl td:first-child{text-align:left;white-space:normal;min-width:240px}
.dt2-pl tr.g td{font-weight:800;color:#3A1426;background:#FBF8FA;font-size:.74rem;letter-spacing:.03em}
.dt2-pl tr.t td{font-weight:800;background:#D9EAD3;border-top:2px solid #9BC48B}
.dt2-pl td.up{color:#B14E5E}.dt2-pl td.dn{color:#2F7D4F}
.dt2-pl td small{display:block;color:#8A7F85;font-size:.68rem;font-weight:400}
.dt2-pl .tit{background:#E9B6C8;color:#3A1426;text-align:center !important;font-size:.8rem;letter-spacing:.02em}
.dt2-corte table{max-width:980px}
.dt2-corte td.nota{text-align:left;color:#6E6268;font-size:.74rem;white-space:normal}
.dt2-pl tr.pl td{background:#FFF6E8;color:#7A5A1E;font-size:.76rem;text-align:left}
.dt2-pl tr.pl td:nth-child(2){text-align:right}
.dt2-pl tr.ya td{color:#8A7F85}
</style>"""


def _e(t: Any) -> str:
    return html.escape(_txt(t))


def _kpis(st: Any, items: list[tuple[str, str, str, str]]) -> None:
    st.markdown('<div class="dt2-k">' + "".join(f'<div class="{c}"><span>{_e(a)}</span><b>{_e(b)}</b><small>{_e(s)}</small></div>'
                                                 for a, b, s, c in items) + "</div>", unsafe_allow_html=True)


def html_planilla(d: pd.DataFrame, empresa: str, ultimos: int = 6) -> str:
    """La planilla de una empresa: conceptos por grupo × cortes, con TOTAL $ y TOTAL USD."""
    mt = matriz(d, empresa)
    if mt.empty:
        return ""
    cs = cortes(d)[-ultimos:]
    cab = "".join(f"<th>{_e(nombre_corte(c))}</th>" for c in cs)
    filas = [f'<div class="dt2-pl"><table><tr><th class="tit" colspan="{len(cs) + 2}">DEUDA VITAE '
             f'{_e(EMPRESAS[empresa].upper())}</th></tr><tr><th>Concepto</th>{cab}<th>Variación</th></tr>']
    grupo_act = None
    for _, r in mt.iterrows():
        if r["Grupo"] != grupo_act:
            grupo_act = r["Grupo"]
            filas.append(f'<tr class="g"><td colspan="{len(cs) + 2}">{_e(grupo_act.upper())}</td></tr>')
        celdas = []
        prev = None
        for c in cs:
            v = r.get(c)
            if v is None or pd.isna(v):
                celdas.append("<td></td>")
                continue
            cl = "" if prev is None else ("up" if v > prev + 0.5 else "dn" if v < prev - 0.5 else "")
            celdas.append(f'<td class="{cl}">{_e(dinero(v, r["Moneda"]))}</td>')
            prev = v
        vals = [r.get(c) for c in cs if r.get(c) is not None and not pd.isna(r.get(c))]
        var = (vals[-1] - vals[-2]) if len(vals) >= 2 and r.get(cs[-1]) is not None and not pd.isna(r.get(cs[-1])) else None
        var_txt = "" if var is None or abs(var) < 0.5 else ("+" if var > 0 else "−") + dinero(abs(var), r["Moneda"], 0)
        nota = f"<small>{_e(r['Nota'])}</small>" if r["Nota"] else ""
        filas.append(f'<tr><td>{_e(r["Concepto"])}{nota}</td>{"".join(celdas)}'
                     f'<td class="{"up" if var and var > 0 else "dn" if var and var < 0 else ""}">{_e(var_txt)}</td></tr>')
    x = deuda(d)
    x = x[x["empresa"] == empresa]
    for mon, et in (("ARS", "TOTAL $"), ("USD", "TOTAL USD")):
        vals = [float(x.loc[(x["corte"] == c) & (x["moneda"] == mon), "_importe"].sum()) for c in cs]
        if not any(vals):
            continue
        var = vals[-1] - vals[-2] if len(vals) > 1 else 0.0
        filas.append(f'<tr class="t"><td>{et}</td>' + "".join(f"<td>{_e(dinero(v, mon))}</td>" for v in vals)
                     + f'<td class="{"up" if var > 0.5 else "dn" if var < -0.5 else ""}">'
                       f'{_e(("+" if var > 0 else "−") + dinero(abs(var), mon, 0)) if abs(var) >= 0.5 else ""}</td></tr>')
    filas.append("</table></div>")
    return "".join(filas)


_SECCION_PLANILLA = {"ARCA": "ARCA", "DGR": "DGR", "Sindicatos": "SINDICATOS", "Municipalidad": "MUNICIPALIDAD"}


def html_corte(d: pd.DataFrame, corte: str) -> str:
    """Un corte como en la planilla: bloque VMR y bloque VM, con sus secciones, notas y TOTAL $ / TOTAL USD;
    al lado, lo que cambió contra el corte anterior."""
    cs = cortes(d)
    if corte not in cs:
        return ""
    ant = cs[cs.index(corte) - 1] if cs.index(corte) > 0 else None
    x = deuda(d)
    prev = x[x["corte"] == ant] if ant else x.iloc[0:0]
    x = x[x["corte"] == corte]

    def antes(e: str, concepto: str) -> float | None:
        if ant is None:
            return None
        v = prev[(prev["empresa"] == e) & (prev["concepto"].map(_norm) == _norm(concepto))]["_importe"]
        return float(v.sum()) if len(v) else 0.0

    def var_td(e: str, concepto: str, v: float, mon: str) -> str:
        a = antes(e, concepto)
        if a is None or abs(v - a) < 0.5:
            return "<td></td>"
        return (f'<td class="{"up" if v > a else "dn"}">{"+" if v > a else "−"}{_e(dinero(abs(v - a), mon, 0))}'
                f'{"<small>nuevo</small>" if a == 0 else ""}</td>')

    cab_var = f"vs {nombre_corte(ant)}" if ant else ""
    partes = ['<div class="dt2-pl dt2-corte"><table>']
    for e in EMPRESAS:
        xe = x[x["empresa"] == e].sort_values("_orden", kind="mergesort")
        if xe.empty:
            continue
        partes.append(f'<tr><th class="tit" colspan="4">DEUDA IMPOSITIVA VITAE {_e(EMPRESAS[e].upper())}</th></tr>'
                      f'<tr><th>Concepto</th><th>{_e(nombre_corte_largo(corte))}</th><th>Nota</th><th>{_e(cab_var)}</th></tr>')
        seccion = None
        for _, r in xe.iterrows():
            sec = _SECCION_PLANILLA.get(r["grupo"])
            if sec and sec != seccion:
                partes.append(f'<tr class="g"><td colspan="4">{sec}</td></tr>')
            seccion = sec
            v = float(r["_importe"])
            partes.append(f'<tr><td>{_e(r["concepto"])}</td><td>{_e(dinero(v, r["moneda"])) if v else ""}</td>'
                          f'<td class="nota">{_e(r["nota"])}</td>{var_td(e, r["concepto"], v, r["moneda"])}</tr>')
        if ant is not None:  # lo que estaba en el corte anterior y ya no figura
            for _, r in prev[prev["empresa"] == e].iterrows():
                if r["_importe"] > 0.5 and not (xe["concepto"].map(_norm) == _norm(r["concepto"])).any():
                    partes.append(f'<tr class="ya"><td>{_e(r["concepto"])}<small>ya no figura</small></td><td></td><td></td>'
                                  f'<td class="dn">−{_e(dinero(r["_importe"], r["moneda"], 0))}</td></tr>')
    t = totales(d).set_index("corte")
    for mon, et in (("ARS", "TOTAL $"), ("USD", "TOTAL USD")):
        v = float(t.loc[corte, mon])
        a = float(t.loc[ant, mon]) if ant else None
        dv = "" if a is None or abs(v - a) < 0.5 else (f'<td class="{"up" if v > a else "dn"}">{"+" if v > a else "−"}'
                                                        f'{_e(dinero(abs(v - a), mon, 0))}</td>')
        partes.append(f'<tr class="t"><td>{et}</td><td>{_e(dinero(v, mon))}</td><td></td>{dv or "<td></td>"}</tr>')
        pl = t.loc[corte, f"Planilla {mon}"]
        if pl is not None and not pd.isna(pl) and abs(float(pl) - v) > 0.004:
            partes.append(f'<tr class="pl"><td>TOTAL que decía la planilla</td><td>{_e(dinero(float(pl), mon))}</td>'
                          f'<td colspan="2">no sumaba {_e(dinero(v - float(pl), mon))}</td></tr>')
    partes.append("</table></div>")
    return "".join(partes)


def render(st: Any, *, leer: Callable[[], pd.DataFrame], guardar: Callable[[pd.DataFrame], Any],
           leer_anterior: Callable[[], pd.DataFrame | None] | None = None, hoy: date | None = None,
           armar: Callable[[str], tuple[pd.DataFrame, list[dict[str, str]]]] | None = None) -> None:
    from vitae.core import fecha as fx

    hoy = hoy or fx.hoy()
    st.markdown(_CSS, unsafe_allow_html=True)
    aviso = st.session_state.pop("dt2_aviso", None)
    if aviso:
        st.success(aviso)
    d = preparar(leer())
    ctx = {"leer": leer, "guardar": guardar, "hoy": hoy, "leer_anterior": leer_anterior, "armar": armar}
    secciones = ["Resumen", "Planilla", "Evolución", "Análisis", "Nuevo corte", "Editar corte", "Importar"]
    sec = st.segmented_control("Sección", secciones, default="Resumen", key="dt2_sec", label_visibility="collapsed") or "Resumen"
    if d.empty and sec not in ("Nuevo corte", "Importar"):
        st.info("Todavía no hay cortes. Traé la planilla en «Importar» o cargá el primero en «Nuevo corte».")
        return
    {"Resumen": _resumen, "Planilla": _planilla, "Evolución": _evolucion, "Análisis": _analisis,
     "Nuevo corte": _nuevo, "Editar corte": _editar, "Importar": _importar}[sec](st, d, ctx)


def _guardar(st: Any, ctx: dict[str, Any], df: pd.DataFrame, ok: str) -> None:
    try:
        ctx["guardar"](df)
    except Exception as exc:
        st.error(str(exc) if isinstance(exc, PermissionError) else f"No se pudo guardar ({type(exc).__name__}).")
        return
    st.session_state["dt2_aviso"] = ok
    st.rerun()


def _barra(st: Any, g: pd.DataFrame) -> None:
    if g.empty or g["Importe"].sum() <= 0:
        return
    st.markdown('<div class="dt2-bar">' + "".join(
        f'<i style="width:{p}%;background:{COLOR_GRUPO.get(n, "#999")}" title="{_e(n)}"></i>'
        for n, p in zip(g["Grupo"], g["%"])) + "</div>" + '<div class="dt2-ley">' + "".join(
        f'<span><i style="background:{COLOR_GRUPO.get(n, "#999")}"></i>{_e(n)} {p:.0f}% · {_e(dinero(v, "ARS", 0))}</span>'
        for n, p, v in zip(g["Grupo"], g["%"], g["Importe"])) + "</div>", unsafe_allow_html=True)


def _estado_corte(st: Any, d: pd.DataFrame, corte: str) -> None:
    """Advertencias del corte: conceptos que no están en ningún módulo y si lo armó la app sola."""
    x = deuda(d)
    x = x[x["corte"] == corte]
    falt = x[x["origen"] == "Corte anterior"]
    if len(falt):
        st.warning(f"Falta información en el corte de {nombre_corte_largo(corte)}: "
                   + " · ".join(f"{e} {c} ({dinero(v, m, 0)}, importe del corte anterior)"
                                for e, c, v, m in zip(falt["empresa"], falt["concepto"], falt["_importe"], falt["moneda"]))
                   + ". Cargalo en su módulo o corregilo en «Editar corte».", icon=":material/warning:")
    if len(x) and (x["modo"] == "auto").all():
        cuando = pd.to_datetime(x["creado_el"], errors="coerce").max()
        st.info(f"Corte automático de fin de mes, armado con los módulos"
                + (f" el {cuando:%d/%m/%Y a las %H:%M}" if pd.notna(cuando) else "") + ".", icon=":material/schedule:")


def _avisos(st: Any, avisos: list[dict[str, str]]) -> None:
    for a in avisos:
        getattr(st, a.get("nivel", "info"), st.info)(a["texto"])


def _resumen(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    r = resumen(d)
    tnd = r["tendencia"]
    var = r["var_ars"]
    _estado_corte(st, d, r["corte"])
    _kpis(st, [
        (f"Deuda total · {nombre_corte_largo(r['corte'])}", dinero(r["ars"], "ARS", 0),
         (f"+ {dinero(r['usd'], 'USD', 0)}" if r["usd"] else "sin deuda en dólares"), ""),
        ("Contra el corte anterior", ("−" if var < 0 else "+") + dinero(abs(var), "ARS", 0) if var is not None else "—",
         f"{r['var_pct']:+.1f}% desde {nombre_corte(r['anterior'])}" if var is not None and r["var_pct"] is not None else "",
         "ok" if var is not None and var < 0 else "mal" if var is not None and var > 0 else ""),
        ("Bajó desde el primer corte", dinero(tnd["baja_total"], "ARS", 0) if tnd.get("hay") else "—",
         f"{tnd['baja_pct']:.1f}% desde {nombre_corte(tnd['desde'])}" if tnd.get("hay") else "",
         "ok" if tnd.get("hay") and tnd["baja_total"] > 0 else "mal" if tnd.get("hay") else ""),
        ("Ritmo por mes", dinero(abs(tnd["por_mes"]), "ARS", 0) if tnd.get("hay") else "—",
         ("baja" if tnd.get("hay") and tnd["por_mes"] < 0 else "sube") + " en promedio" if tnd.get("hay") else "",
         "ok" if tnd.get("hay") and tnd["por_mes"] < 0 else "mal" if tnd.get("hay") else ""),
        ("A este ritmo, deuda cero en", nombre_corte_largo(tnd["cero"]) if tnd.get("cero") else "—",
         "tendencia de todos los cortes" if tnd.get("cero") else "la deuda no baja", ""),
    ])
    c1, c2 = st.columns(2)
    for col, e in zip((c1, c2), EMPRESAS):
        pe = r["por_empresa"][e]
        col.markdown(f"**{EMPRESAS[e]}** · {dinero(pe['ars'], 'ARS', 0)}"
                     + (f" + {dinero(pe['usd'], 'USD', 0)}" if pe["usd"] else ""))
    st.markdown("##### Composición del último corte")
    g = por_grupo(d, r["corte"])
    _barra(st, g)
    nat = g.groupby("Naturaleza")["Importe"].sum()
    st.caption(" · ".join(f"{k}: {dinero(v, 'ARS', 0)} ({v / g['Importe'].sum() * 100:.0f}%)" for k, v in nat.items())
               if g["Importe"].sum() else "")
    t = totales(d)
    if len(t) > 1:
        v = variaciones(d, t.iloc[-2]["corte"], t.iloc[-1]["corte"])
        v = v[v["Variación"].abs() > 0.5]
        if len(v):
            c3, c4 = st.columns(2)
            c3.markdown(f"##### Lo que más bajó desde {nombre_corte(t.iloc[-2]['corte'])}")
            c3.dataframe(v.head(5)[["Empresa", "Concepto", "Variación"]], hide_index=True, use_container_width=True,
                         column_config={"Variación": st.column_config.NumberColumn("Variación", format="$ %.0f")})
            c4.markdown("##### Lo que subió")
            sub = v[v["Variación"] > 0].sort_values("Variación", ascending=False).head(5)
            if len(sub):
                c4.dataframe(sub[["Empresa", "Concepto", "Variación"]], hide_index=True, use_container_width=True,
                             column_config={"Variación": st.column_config.NumberColumn("Variación", format="$ %.0f")})
            else:
                c4.caption("Nada subió.")
    cp = control_planilla(d)
    if not cp.empty:
        u = cp.iloc[-1]
        st.warning(f"La planilla decía {dinero(u['Planilla'], u['Moneda'])} en {u['Corte']}, pero la suma de los conceptos "
                   f"da {dinero(u['Suma real'], u['Moneda'])}: el TOTAL de la planilla deja afuera "
                   f"{dinero(u['Diferencia'], u['Moneda'])}. Detalle en «Análisis».")
    st.download_button("Descargar Excel completo", data=excel(d), file_name=f"deuda_total_{r['corte']}.xlsx",
                       icon=":material/download:", key="dt2_xls",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _planilla(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    cs = cortes(d)
    n = len(cs)
    c1, c2 = st.columns([1.2, 1])
    vista = c1.segmented_control("Vista", ["Por corte", "Cortes lado a lado"], default="Por corte", key="dt2_pl_v",
                                 label_visibility="collapsed") or "Por corte"
    if vista == "Por corte":
        corte = c2.selectbox("Corte", cs[::-1], key="dt2_pl_c", format_func=nombre_corte_largo, label_visibility="collapsed")
        st.markdown(html_corte(d, corte), unsafe_allow_html=True)
        return
    ult = c2.segmented_control("Cortes", ["Últimos 3", "Últimos 6", "Todos"], default="Últimos 6", key="dt2_pl_n",
                               label_visibility="collapsed") or "Últimos 6"
    k = {"Últimos 3": 3, "Últimos 6": 6, "Todos": n}[ult]
    for e in EMPRESAS:
        h = html_planilla(d, e, k)
        if h:
            st.markdown(h, unsafe_allow_html=True)
    t = totales(d).tail(k)
    if len(t):
        st.markdown('<div class="dt2-pl"><table><tr><th>VITAE</th>' + "".join(f"<th>{_e(c)}</th>" for c in t["Corte"])
                    + '</tr><tr class="t"><td>TOTAL $</td>' + "".join(f"<td>{_e(dinero(v))}</td>" for v in t["ARS"])
                    + '</tr><tr class="t"><td>TOTAL USD</td>' + "".join(f"<td>{_e(dinero(v, 'USD'))}</td>" for v in t["USD"])
                    + "</tr></table></div>", unsafe_allow_html=True)


def _evolucion(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    t = totales(d)
    eje = eje_fechas(list(t["corte"]))
    st.markdown("##### Deuda total en pesos por corte")
    st.line_chart(pd.DataFrame({"Total $": t["ARS"].values}, index=eje), height=240)
    st.markdown("##### Por empresa")
    st.bar_chart(pd.DataFrame({EMPRESAS[e]: t[f"ARS {e}"].values for e in EMPRESAS}, index=eje), height=240, stack=True)
    st.markdown("##### Por grupo")
    filas = []
    for c in cortes(d):
        g = por_grupo(d, c)
        filas.append(dict(zip(g["Grupo"], g["Importe"])))
    pg = pd.DataFrame(filas, index=eje_fechas(cortes(d))).fillna(0.0)
    st.bar_chart(pg[[g_ for g_ in GRUPOS if g_ in pg.columns]], height=280, stack=True)
    vista = t.drop(columns=["corte"]).copy()
    cfg = {c: st.column_config.NumberColumn(c, format="$ %.2f") for c in vista.columns if c.startswith(("ARS", "Var ARS", "Planilla ARS"))}
    cfg.update({c: st.column_config.NumberColumn(c, format="US$ %.2f") for c in vista.columns if c.startswith(("USD", "Planilla USD"))})
    cfg["Var %"] = st.column_config.NumberColumn("Var %", format="%.1f%%")
    st.dataframe(vista, hide_index=True, use_container_width=True, column_config=cfg)
    if (t["USD"] > 0).any():
        st.markdown("##### En dólares")
        st.bar_chart(pd.DataFrame({"USD": t["USD"].values}, index=eje), height=200)


def _analisis(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    t = totales(d)
    cs = list(t["corte"])
    c1, c2 = st.columns(2)
    desde = c1.selectbox("Desde", cs, index=0, key="dt2_an_d", format_func=nombre_corte_largo)
    hasta = c2.selectbox("Hasta", cs, index=len(cs) - 1, key="dt2_an_h", format_func=nombre_corte_largo)
    v = variaciones(d, desde, hasta)
    if not v.empty:
        tot_a, tot_b = v["Antes"].sum(), v["Ahora"].sum()
        _kpis(st, [("Deuda en pesos", dinero(tot_b, "ARS", 0), f"antes {dinero(tot_a, 'ARS', 0)}", ""),
                   ("Variación", ("−" if tot_b < tot_a else "+") + dinero(abs(tot_b - tot_a), "ARS", 0),
                    f"{(tot_b - tot_a) / tot_a * 100:+.1f}%" if tot_a else "", "ok" if tot_b < tot_a else "mal"),
                   ("Conceptos que bajaron", str(int((v["Variación"] < -0.5).sum())), "", "ok"),
                   ("Conceptos que subieron", str(int((v["Variación"] > 0.5).sum())), "", "mal" if (v["Variación"] > 0.5).any() else ""),
                   ("Nuevos", str(int(((v["Antes"] == 0) & (v["Ahora"] > 0)).sum())), "no estaban en el primer corte", ""),
                   ("Cancelados", str(int(((v["Antes"] > 0) & (v["Ahora"] == 0)).sum())), "ya no figuran", "ok")])
        st.dataframe(v, hide_index=True, use_container_width=True,
                     column_config={c: st.column_config.NumberColumn(c, format="$ %.0f") for c in ("Antes", "Ahora", "Variación")}
                     | {"%": st.column_config.NumberColumn("%", format="%.1f%%")})
    st.markdown("##### Concentración (último corte)")
    x = deuda(d)
    x = x[(x["corte"] == cs[-1]) & (x["moneda"] == "ARS")].sort_values("_importe", ascending=False)
    if len(x):
        tot = x["_importe"].sum()
        top = x.head(5)
        st.caption(f"Los 5 conceptos más grandes son el {top['_importe'].sum() / tot * 100:.0f}% de la deuda en pesos.")
        st.dataframe(pd.DataFrame({"Empresa": top["empresa"], "Concepto": top["concepto"], "Importe": top["_importe"],
                                   "% del total": (top["_importe"] / tot * 100).round(1)}),
                     hide_index=True, use_container_width=True,
                     column_config={"Importe": st.column_config.NumberColumn("Importe", format="$ %.0f")})
    tnd = tendencia(t)
    st.markdown("##### Proyección y plan de pago")
    if tnd.get("hay"):
        _kpis(st, [("Si sigue la tendencia, en 6 meses", dinero(tnd["proy_6"], "ARS", 0), "", ""),
                   ("En 12 meses", dinero(tnd["proy_12"], "ARS", 0), "", ""),
                   ("Último tramo", dinero(abs(tnd["por_mes_ultimo"]), "ARS", 0),
                    ("baja" if tnd["por_mes_ultimo"] < 0 else "sube") + " por mes entre los dos últimos cortes",
                    "ok" if tnd["por_mes_ultimo"] < 0 else "mal")])
    actual = float(t.iloc[-1]["ARS"])
    pago = st.number_input("¿Cuánto se puede pagar por mes?", min_value=0.0, value=float(round(abs(tnd.get("por_mes", 0.0)) or actual / 24, -4)),
                           step=500000.0, format="%.0f", key="dt2_pago")
    pp = plan_pago(actual, pago, cs[-1])
    if pp["meses"]:
        st.caption(f"Con {dinero(pago, 'ARS', 0)} por mes (sin intereses nuevos) la deuda en pesos de hoy se cancela en "
                   f"{pp['meses']} meses: {nombre_corte_largo(pp['fin'])}.")
        st.line_chart(pp["cronograma"].set_index("_fecha")[["Queda"]], height=200)
    cp = control_planilla(d)
    st.markdown("##### Control de la planilla")
    if cp.empty:
        st.caption("Los totales cargados coinciden con la suma de los conceptos.")
    else:
        st.dataframe(cp, hide_index=True, use_container_width=True,
                     column_config={c: st.column_config.NumberColumn(c, format="%.2f") for c in ("Planilla", "Suma real", "Diferencia")})
        st.caption("«Diferencia» es lo que el TOTAL de la planilla no sumaba (por ejemplo F 931 o anticipos agregados "
                   "después de armar la fórmula). El módulo siempre suma todo.")


def _editor(st: Any, base: pd.DataFrame, key: str) -> pd.DataFrame:
    cc = st.column_config
    if "Origen" not in base.columns:
        base = base.assign(Origen="Manual")
    return st.data_editor(base, key=key, num_rows="dynamic", hide_index=True, use_container_width=True,
                          column_config={"Empresa": cc.SelectboxColumn("Empresa", options=list(EMPRESAS), required=True),
                                         "Grupo": cc.SelectboxColumn("Grupo", options=GRUPOS),
                                         "Concepto": cc.TextColumn("Concepto", required=True),
                                         "Moneda": cc.SelectboxColumn("Moneda", options=["ARS", "USD"]),
                                         "Importe": cc.NumberColumn("Importe", format="%.2f", min_value=0.0),
                                         "Nota": cc.TextColumn("Nota"),
                                         "Origen": cc.TextColumn("De dónde sale", disabled=True)})


def _de_modulos(st: Any, ctx: dict[str, Any], corte: str, key: str, refrescar: bool = False
                ) -> tuple[pd.DataFrame, list[dict[str, str]]]:
    """El corte armado con los módulos (se guarda en la sesión para no releer todo en cada clic)."""
    k = f"{key}_{corte}"
    if refrescar or k not in st.session_state:
        try:
            st.session_state[k] = ctx["armar"](corte)
        except Exception as exc:
            st.session_state[k] = (pd.DataFrame(), [{"nivel": "error", "texto": f"No pude leer los módulos ({type(exc).__name__})."}])
    return st.session_state[k]


_MODULOS = "Datos de los módulos"


def _nuevo(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    hoy = ctx["hoy"]
    cs = cortes(d)
    c1, c2 = st.columns(2)
    fecha_c = c1.date_input("Fecha del corte", value=hoy, format="DD/MM/YYYY", key="dt2_n_f")
    corte = str(pd.Timestamp(fecha_c).to_period("M"))
    opciones = ([_MODULOS] if ctx.get("armar") else []) + ["(vacío)"] + cs[::-1]
    base_c = c2.selectbox("Partir de", opciones, key="dt2_n_base",
                          format_func=lambda c: c if c in (_MODULOS, "(vacío)") else f"Corte {nombre_corte_largo(c)}")
    if corte in cs:
        st.warning(f"Ya hay un corte de {nombre_corte_largo(corte)}: si guardás, se reemplaza.")
    if base_c == _MODULOS:
        refrescar = st.button("Volver a leer los módulos", key="dt2_n_ref", icon=":material/refresh:")
        base, avisos = _de_modulos(st, ctx, corte, "dt2_n_mod", refrescar)
        _avisos(st, avisos)
    else:
        base = filas_editor(d, None if base_c == "(vacío)" else base_c)
    ed = _editor(st, base, f"dt2_n_ed_{base_c}_{corte}")
    if len(ed):
        st.markdown(f"**Total:** {dinero(float(ed.loc[ed['Moneda'] != 'USD', 'Importe'].fillna(0).sum()), 'ARS')}"
                    + (f" + {dinero(float(ed.loc[ed['Moneda'] == 'USD', 'Importe'].fillna(0).sum()), 'USD')}"
                       if (ed["Moneda"] == "USD").any() else ""))
    if st.button("Guardar corte", type="primary", key="dt2_n_ok", icon=":material/save:"):
        st.session_state.pop(f"dt2_n_mod_{corte}", None)
        _guardar(st, ctx, guardar_corte(ctx["leer"](), corte, ed, fecha_corte=fecha_c),
                 f"Corte de {nombre_corte_largo(corte)} guardado.")


def _editar(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    cs = cortes(d)
    corte = st.selectbox("Corte", cs[::-1], key="dt2_e_c", format_func=nombre_corte_largo)
    _estado_corte(st, d, corte)
    clave_mod = f"dt2_e_mod_{corte}"
    if ctx.get("armar"):
        c1, c2 = st.columns(2)
        if c1.button("Actualizar con los datos de los módulos", key="dt2_e_traer", icon=":material/sync:",
                     use_container_width=True):
            _de_modulos(st, ctx, corte, "dt2_e_mod", refrescar=True)
        if clave_mod in st.session_state and c2.button("Descartar y volver a lo guardado", key="dt2_e_desc",
                                                       use_container_width=True):
            st.session_state.pop(clave_mod, None)
    if clave_mod in st.session_state:
        base, avisos = st.session_state[clave_mod]
        _avisos(st, avisos)
        key_ed = f"dt2_e_ed_{corte}_mod"
    else:
        base, key_ed = filas_editor(d, corte), f"dt2_e_ed_{corte}"
    ed = _editor(st, base, key_ed)
    c1, c2 = st.columns(2)
    if c1.button("Guardar cambios", type="primary", key="dt2_e_ok", use_container_width=True):
        st.session_state.pop(clave_mod, None)
        _guardar(st, ctx, guardar_corte(ctx["leer"](), corte, ed), "Corte actualizado.")
    with c2.popover("Borrar este corte", use_container_width=True, icon=":material/delete:"):
        st.caption(f"Se borra el corte de {nombre_corte_largo(corte)} completo.")
        if st.button("Sí, borrar", key="dt2_e_del"):
            _guardar(st, ctx, borrar_corte(ctx["leer"](), corte), "Corte borrado.")


def _vista_previa(st: Any, leidas: pd.DataFrame, d: pd.DataFrame) -> pd.DataFrame:
    """Lo que se va a guardar: un renglón por corte (conceptos, totales y control) y cada corte como la planilla."""
    dd = preparar(leidas.assign(importe=leidas["importe"].map(lambda v: f"{float(v):.2f}" if v else "")))
    t = totales(dd)
    estado = []
    for _, r in t.iterrows():
        pl = r["Planilla ARS"]
        if pl is None or pd.isna(pl):
            estado.append("sin TOTAL en la planilla")
        elif abs(r["ARS"] - pl) < 0.995:
            estado.append("coincide con la planilla")
        else:
            estado.append(f"la planilla no sumaba {dinero(r['ARS'] - pl)}")
    vista = pd.DataFrame({
        "Corte": [nombre_corte_largo(c) for c in t["corte"]],
        "Conceptos VMR": [int(((dd["corte"] == c) & ~dd["_control"] & (dd["empresa"] == "VMR")).sum()) for c in t["corte"]],
        "Conceptos VM": [int(((dd["corte"] == c) & ~dd["_control"] & (dd["empresa"] == "VM")).sum()) for c in t["corte"]],
        "Total $ (suma)": t["ARS"], "Total USD": t["USD"], "TOTAL $ planilla": t["Planilla ARS"], "Control": estado,
        "Ya estaba": ["sí" if c in set(cortes(d)) else "" for c in t["corte"]]})
    st.dataframe(vista, hide_index=True, use_container_width=True,
                 column_config={c: st.column_config.NumberColumn(c, format="%.2f")
                                for c in ("Total $ (suma)", "Total USD", "TOTAL $ planilla")})
    ver = st.selectbox("Ver cómo queda un corte", list(t["corte"])[::-1], key="dt2_imp_ver", format_func=nombre_corte_largo)
    st.markdown(html_corte(dd, ver), unsafe_allow_html=True)
    return t


def _importar(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    arch = st.file_uploader("Excel de la hoja «DEUDA TOTAL» (en Sheets: Archivo → Descargar → Microsoft Excel)",
                            type=["xlsx", "csv"], key="dt2_imp")
    if arch is not None:
        try:
            leidas = leer_planilla(arch.getvalue(), arch.name)
        except Exception as exc:
            st.error(f"No pude leer el archivo ({type(exc).__name__}: {exc}).")
            leidas = pd.DataFrame()
        if leidas.empty:
            st.warning("No encontré bloques «DEUDA IMPOSITIVA VITAE MEDICINA REPRODUCTIVA / MEDICAL» con su fecha "
                       f"(«Hasta 31/7/25», «11/25»…). Hojas del archivo: {', '.join(hojas_de(arch.getvalue(), arch.name)) or '—'}.")
        else:
            t = _vista_previa(st, leidas, d)
            ya = sorted(set(t["corte"]) & set(cortes(d)))
            reemplazar = st.checkbox("Reemplazar los cortes que ya estaban cargados", value=True, key="dt2_imp_r") if ya else True
            if st.button(f"Importar {len(t)} cortes", type="primary", key="dt2_imp_ok", icon=":material/upload:"):
                nuevo, cs = importar(ctx["leer"](), leidas, reemplazar=reemplazar)
                _guardar(st, ctx, nuevo, f"Importados {len(cs)} cortes." if cs else "No había cortes nuevos.")
    if ctx.get("leer_anterior") is not None:
        with st.expander("Traer lo cargado en la versión anterior del módulo"):
            if st.button("Buscar", key="dt2_ant"):
                st.session_state["dt2_ant_ver"] = True
            if st.session_state.get("dt2_ant_ver"):
                ant = ctx["leer_anterior"]()
                if ant is None or ant.empty:
                    st.info("No hay datos en la versión anterior.")
                else:
                    t = _vista_previa(st, ant, d)
                    if st.button(f"Traer {len(t)} cortes", type="primary", key="dt2_ant_ok"):
                        st.session_state.pop("dt2_ant_ver", None)
                        nuevo, cs = importar(ctx["leer"](), ant, reemplazar=False)
                        _guardar(st, ctx, nuevo, f"Traídos {len(cs)} cortes de la versión anterior.")
