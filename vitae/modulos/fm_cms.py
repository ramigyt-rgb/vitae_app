"""Facturación Médicos · CMS: importar la planilla «Facturación» que baja el CMS y analizarla.

La planilla (una por profesional, por matrícula) trae una fila por presentación, agrupadas por mes de presentación
(«Año : 2026, Mesfac : 11» … «Suma»): N° de facturación, fecha de presentación, tipo, obra social, período de la
prestación (MMAAAA), consultas, importe, N° de liquidación (0 = todavía no liquidada; puede venir «3048;3058») y
total liquidado. Se guarda en ``fm_facturas`` como canal CMS (una fila por presentación, ``cms_nro``):

- Se vuelve a subir cada mes (entera o sólo lo nuevo): lo que ya está no se copia; si el CMS lo liquidó desde la
  última vez se actualiza (liquidación, liquidado, «Cobrada» y la fecha de esa subida como fecha de cobro).
- Lo que se marcó a mano como anulado no se toca.
- Diferencia = importe − liquidado (positiva = débito; negativa = el CMS pagó de más). Menos de $ 1 no cuenta.
"""
from __future__ import annotations

import io
import re
import unicodedata
from datetime import date, datetime
from typing import Any

import pandas as pd

from vitae.core.helpers import nombre_mes_es
from vitae.modulos import facturacion_medicos as fm

VISTAS = ["Registros", "Análisis", "Importar planilla"]
ORIGEN = "Planilla CMS"
_PREPAGAS = {"IPS": "IPS", "IPSS": "IPS", "SANCOR": "SANCOR", "AVALIAN": "AVALIAN", "MEDIFE": "MEDIFE",
             "OMINT": "OMINT", "PREVENCION": "PREVENCIÓN SALUD", "BOREAL": "BOREAL", "NOBIS": "NOBIS",
             "MEDICUS": "MEDICUS", "SWISS": "SWISS MEDICAL", "GALENO": "GALENO", "OSDE": "OSDE"}
_SUFIJOS = {"VALID", "VALIDACION", "SP", "CONS", "CONS.", "ON", "LINE", "CATEG", "PADRON", "TOKEN", "MAN",
            "AMBULATORIO", "RECIPROCIDA", "S.A.", "SA", "S."}


def _txt(v: Any) -> str:
    return fm._txt(v)


def _sin_tildes(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def _num(v: Any) -> float:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v) if v == v else 0.0
    return float(fm.money(v))


def grupo_os(nombre: str) -> str:
    """«IPSS CONS VALID», «IPS AMBULATORIO (B)» → IPS; «SANCOR VALID SP» → SANCOR; «PODER JUDICIAL CATEG» →
    PODER JUDICIAL. El nombre completo (el plan) se guarda igual."""
    n = re.sub(r"\(B\)", " ", _sin_tildes(_txt(nombre)).upper())
    n = re.sub(r"\s+", " ", n).strip()
    if not n:
        return "SIN OBRA SOCIAL"
    primera = n.split(" ")[0]
    if primera in _PREPAGAS:
        return _PREPAGAS[primera]
    p = n.split(" ")
    while len(p) > 1 and p[-1] in _SUFIJOS:
        p.pop()
    return " ".join(p)


def _periodo_cms(v: Any) -> str:
    """«112026» / «11/2026» / «11-2026» → 2026-11."""
    d = re.sub(r"\D", "", _txt(v))
    if not d:
        return ""
    if len(d) == 5:
        d = "0" + d
    if len(d) == 6 and 1 <= int(d[:2]) <= 12:
        return f"{d[2:]}-{d[:2]}"
    if len(d) == 6 and 1 <= int(d[4:]) <= 12:  # 202611
        return f"{d[:4]}-{d[4:]}"
    return ""


def _fecha(v: Any) -> str:
    if isinstance(v, (datetime, date)):
        return v.strftime("%Y-%m-%d")
    return fm._fecha_iso(v)


def _liq(v: Any) -> str:
    t = _txt(v).replace(",", ";").replace(" ", "")
    if re.fullmatch(r"\d+(\.0+)?", t):
        t = str(int(float(t)))
    return "" if t in ("", "0") else t


def _filas_del_archivo(nombre: str, contenido: bytes) -> list[list[Any]]:
    n = nombre.lower()
    if n.endswith(".csv") or n.endswith(".txt"):
        texto = contenido.decode("utf-8-sig", errors="ignore") if b"\xef\xbb\xbf" in contenido[:3] else \
            contenido.decode("latin-1")
        sep = ";" if texto.count(";") > texto.count(",") else ","
        return pd.read_csv(io.StringIO(texto), sep=sep, header=None, dtype=str, keep_default_na=False).values.tolist()
    if n.endswith(".xls"):
        return pd.read_excel(io.BytesIO(contenido), header=None, engine="xlrd").astype(object).values.tolist()
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    mejor: list[list[Any]] = []
    for ws in wb.worksheets:
        try:
            ws.reset_dimensions()
        except Exception:
            pass
        filas = [list(r) for r in ws.iter_rows(values_only=True)]
        if any(_es_encabezado(f) for f in filas[:30]):
            return filas
        mejor = mejor or filas
    return mejor


def _clave_col(v: Any) -> str:
    return re.sub(r"[^a-z]", "", _sin_tildes(_txt(v)).lower())


def _es_encabezado(fila: list[Any]) -> bool:
    k = {_clave_col(c) for c in fila}
    return "facturacion" in k and "obrasocial" in k and "importe" in k


_COLS = {"facturacion": "nro", "presentacion": "fecha", "tipo": "tipo", "obrasocial": "os", "periodo": "periodo",
         "cons": "cons", "consultas": "cons", "importe": "importe", "nliq": "liq", "liq": "liq", "totliq": "liquidado",
         "mat": "mat", "matricula": "mat"}


def leer_planilla(nombre: str, contenido: bytes) -> dict[str, Any]:
    """→ {filas (DataFrame), matriculas, control (DataFrame: mes, planilla, leído), error}."""
    out: dict[str, Any] = {"filas": pd.DataFrame(), "matriculas": [], "control": pd.DataFrame(), "error": ""}
    try:
        filas = _filas_del_archivo(nombre, contenido)
    except Exception as exc:
        out["error"] = f"No pude abrir el archivo ({type(exc).__name__})."
        return out
    i0 = next((i for i, f in enumerate(filas) if _es_encabezado(f)), None)
    if i0 is None:
        out["error"] = "No encontré los títulos de la planilla del CMS (Facturación, Obra Social, Importe)."
        return out
    pos = {}
    for j, c in enumerate(filas[i0]):
        k = _COLS.get(_clave_col(c))
        if k and k not in pos:
            pos[k] = j
    if not {"nro", "fecha", "os", "importe"} <= set(pos):
        out["error"] = "A la planilla le faltan columnas (Facturación, Presentación, Obra Social o Importe)."
        return out

    def val(f: list[Any], k: str) -> Any:
        j = pos.get(k)
        return f[j] if j is not None and j < len(f) else None

    datos, control, mes, suma_leida = [], [], "", 0.0
    for f in filas[i0 + 1:]:
        f = list(f) + [None] * 3
        texto = " ".join(_txt(c) for c in f if _txt(c))
        m = re.search(r"A[nñ]o\s*:\s*(\d{4}).*?Mesfac\s*:\s*(\d{1,2})", texto, re.I)
        if m:
            mes, suma_leida = f"{m.group(1)}-{int(m.group(2)):02d}", 0.0
            continue
        if re.match(r"^\s*suma", _txt(f[0]) or texto, re.I) and not re.fullmatch(r"\d+", _txt(val(f, "nro"))):
            control.append({"mes": mes, "planilla": _num(val(f, "importe")), "leido": round(suma_leida, 2)})
            continue
        nro = re.sub(r"\.0+$", "", _txt(val(f, "nro")))
        if not re.fullmatch(r"\d+", nro):
            continue
        imp = _num(val(f, "importe"))
        suma_leida += imp
        datos.append({"cms_nro": nro, "fecha": _fecha(val(f, "fecha")), "tipo": _txt(val(f, "tipo")),
                      "obra_social": re.sub(r"\s+", " ", _txt(val(f, "os"))).upper(),
                      "prestacion": _periodo_cms(val(f, "periodo")), "cantidad": _num(val(f, "cons")),
                      "importe": imp, "liquidacion": _liq(val(f, "liq")), "liquidado": _num(val(f, "liquidado")),
                      "matricula": re.sub(r"\.0+$", "", _txt(val(f, "mat")))})
    if not datos:
        out["error"] = "La planilla no tiene presentaciones."
        return out
    df = pd.DataFrame(datos).drop_duplicates("cms_nro", keep="last").reset_index(drop=True)
    out["filas"] = df
    out["matriculas"] = sorted({m for m in df["matricula"] if m})
    out["control"] = pd.DataFrame(control)
    return out


def control_sumas(leido: dict[str, Any]) -> pd.DataFrame:
    """Meses en los que lo leído no da igual a la «Suma» de la planilla (debería estar vacío)."""
    c = leido.get("control")
    if c is None or c.empty:
        return pd.DataFrame()
    return c[(c["planilla"] - c["leido"]).abs() > 0.5]


def importar(fac_raw: pd.DataFrame | None, prof: pd.DataFrame, leido: dict[str, Any], elegido: str, *,
             hoy: date | None = None) -> dict[str, Any]:
    """Une la planilla con lo cargado. → {fac, prof (si se le anotó la matrícula), nuevas, liquidadas,
    iguales, profesional, error}."""
    hoy = hoy or date.today()
    out: dict[str, Any] = {"fac": None, "prof": None, "nuevas": 0, "liquidadas": 0, "iguales": 0,
                           "profesional": "", "error": ""}
    if leido.get("error"):
        out["error"] = leido["error"]
        return out
    mats = leido.get("matriculas") or []
    if len(mats) > 1:
        out["error"] = f"La planilla tiene varias matrículas ({', '.join(mats)}): bajala de a un profesional."
        return out
    mat = mats[0] if mats else ""
    p2 = prof.copy()
    por_mat = p2[p2["matricula"].map(lambda v: re.sub(r"\D", "", _txt(v))) == re.sub(r"\D", "", mat)] if mat else p2.iloc[0:0]
    quien = por_mat.iloc[0]["nombre"] if len(por_mat) else ""
    if quien and elegido and quien != elegido:
        out["error"] = f"Esa planilla es de la matrícula {mat}, que es de {quien}, no de {elegido}."
        return out
    quien = quien or elegido
    if not quien:
        out["error"] = "Elegí de qué profesional es la planilla."
        return out
    i = p2.index[p2["nombre"] == quien]
    if mat and len(i) and not _txt(p2.at[i[0], "matricula"]):
        p2.at[i[0], "matricula"] = mat
        out["prof"] = p2
    elif mat and len(i) and re.sub(r"\D", "", _txt(p2.at[i[0], "matricula"])) != re.sub(r"\D", "", mat):
        out["error"] = f"{quien} tiene cargada la matrícula {p2.at[i[0], 'matricula']} y la planilla es de la {mat}."
        return out
    pct = fm.porcentaje_de(p2, quien)
    x = fm.normalizar(fac_raw, fm.TABLA_FACTURAS)
    ya = {n: k for k, n in zip(x.index, x["cms_nro"]) if n}
    ahora, sello = hoy.strftime("%Y-%m-%d"), datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    nuevas = []
    for _, r in leido["filas"].iterrows():
        cobrada = bool(r["liquidacion"])
        if r["cms_nro"] in ya:
            k = ya[r["cms_nro"]]
            if x.at[k, "estado"].lower().startswith("anul"):
                out["iguales"] += 1
                continue
            antes = x.at[k, "liquidacion"]
            if cobrada and (not antes or antes != r["liquidacion"] or fm.money(x.at[k, "liquidado"]) != round(r["liquidado"], 2)):
                x.at[k, "liquidacion"] = r["liquidacion"]
                x.at[k, "liquidado"] = f"{r['liquidado']:.2f}"
                x.at[k, "estado"] = "Cobrada"
                if not antes and not x.at[k, "fecha_cobro"]:
                    x.at[k, "fecha_cobro"] = ahora  # se liquidó entre la subida anterior y ésta
                out["liquidadas"] += 1
            else:
                out["iguales"] += 1
            continue
        fila = {c: "" for c in fm.COL_FACTURAS}
        fila.update({"id": f"CMS{r['cms_nro']}", "profesional": quien, "canal": fm.CMS, "fecha": r["fecha"],
                     "detalle": r["tipo"], "importe": f"{r['importe']:.2f}",
                     "cantidad": f"{r['cantidad']:g}" if r["cantidad"] else "", "obra_social": r["obra_social"],
                     "porcentaje": f"{pct:g}", "estado": "Cobrada" if cobrada else fm.ESTADOS[0],
                     "observaciones": ORIGEN, "creado_en": sello, "cms_nro": r["cms_nro"],
                     "prestacion": r["prestacion"], "liquidacion": r["liquidacion"],
                     "liquidado": f"{r['liquidado']:.2f}" if cobrada else ""})
        nuevas.append(fila)
    out["nuevas"] = len(nuevas)
    out["fac"] = pd.concat([x, pd.DataFrame(nuevas)], ignore_index=True) if nuevas else x
    out["profesional"] = quien
    return out


# ---------------------------------------------------------------------------
# Análisis
# ---------------------------------------------------------------------------
def preparar(fac: pd.DataFrame) -> pd.DataFrame:
    """Las presentaciones de CMS (no anuladas) con grupo de obra social, liquidado, diferencia y atraso."""
    c = fac[(fac["canal"] == fm.CMS) & ~fac["_anulada"]].copy()
    c["_grupo"] = c["obra_social"].map(grupo_os)
    c["_liquidada"] = c["_cobrada"] | (c["liquidacion"] != "")
    c["_liquidado"] = [fm.money(l) if l else (i if cob else 0.0)
                       for l, i, cob in zip(c["liquidado"], c["_facturado"], c["_liquidada"])]
    c["_liquidado"] = c["_liquidado"].astype(float)
    dif = (c["_facturado"] - c["_liquidado"]).where(c["_liquidada"], 0.0)
    c["_diferencia"] = dif.where(dif.abs() >= 1, 0.0).astype(float)
    c["_cons"] = c["_cantidad"].astype(float)
    pres = pd.to_datetime(c["prestacion"] + "-01", errors="coerce")
    c["_atraso"] = ((c["_fecha"].dt.year - pres.dt.year) * 12 + (c["_fecha"].dt.month - pres.dt.month)).astype("float")
    c["_anio"] = c["_fecha"].dt.year
    return c


def _ventana(c: pd.DataFrame, hasta: pd.Timestamp, meses: int, atras: int = 0) -> pd.DataFrame:
    fin = hasta - pd.DateOffset(months=atras)
    return c[(c["_fecha"] > fin - pd.DateOffset(months=meses)) & (c["_fecha"] <= fin)]


def _var(a: float, b: float) -> float | None:
    return (a / b - 1) * 100 if b else None


def indicadores(c: pd.DataFrame, hoy: date) -> dict[str, Any]:
    h = pd.Timestamp(hoy)
    u12, p12 = _ventana(c, h, 12), _ventana(c, h, 12, 12)
    anio, anio_ant = c[c["_anio"] == hoy.year], c[(c["_anio"] == hoy.year - 1) & (c["_fecha"] <= h - pd.DateOffset(years=1))]
    meses_u12 = max(1, u12["_periodo"].nunique())
    cons = float(u12["_cons"].sum())
    pend = c[~c["_liquidada"]]
    liq = u12[u12["_liquidada"]]
    top = u12.groupby("_grupo")["_facturado"].sum().sort_values(ascending=False)
    return {"u12": float(u12["_facturado"].sum()), "p12": float(p12["_facturado"].sum()),
            "var12": _var(float(u12["_facturado"].sum()), float(p12["_facturado"].sum())),
            "anio": float(anio["_facturado"].sum()), "anio_ant": float(anio_ant["_facturado"].sum()),
            "var_anio": _var(float(anio["_facturado"].sum()), float(anio_ant["_facturado"].sum())),
            "promedio_mes": float(u12["_facturado"].sum()) / meses_u12, "consultas": cons,
            "consultas_ant": float(p12["_cons"].sum()),
            "por_consulta": float(u12.loc[u12["_cons"] > 0, "_facturado"].sum()) / cons if cons else 0.0,
            "pendiente": float(pend["_facturado"].sum()), "pendientes": len(pend),
            "debitos": float(liq["_diferencia"].clip(lower=0).sum()),
            "debito_pct": float(liq["_diferencia"].clip(lower=0).sum()) / float(liq["_facturado"].sum()) * 100
            if float(liq["_facturado"].sum()) else 0.0,
            "top3": float(top.head(3).sum()) / float(top.sum()) * 100 if float(top.sum()) else 0.0,
            "obras": int(u12["_grupo"].nunique()),
            "atraso": float(u12["_atraso"].dropna().mean()) if u12["_atraso"].notna().any() else 0.0}


def por_mes(c: pd.DataFrame) -> pd.DataFrame:
    """Mes de presentación: facturado, consultas, presentaciones, año anterior y promedio móvil de 3 meses."""
    if c.empty:
        return pd.DataFrame()
    g = c.groupby("_periodo").agg(Facturado=("_facturado", "sum"), Consultas=("_cons", "sum"),
                                  Presentaciones=("id", "count")).sort_index()
    idx = pd.period_range(g.index.min(), g.index.max(), freq="M").strftime("%Y-%m")
    g = g.reindex(idx, fill_value=0)
    g["Promedio 3 meses"] = g["Facturado"].rolling(3, min_periods=1).mean()
    ant = {f"{int(m[:4]) + 1}{m[4:]}": v for m, v in g["Facturado"].items()}
    g["Año anterior"] = [ant.get(m) for m in g.index]
    g["Var. vs año anterior %"] = [(_var(v, a) if a else None) for v, a in zip(g["Facturado"], g["Año anterior"])]
    return g.reset_index().rename(columns={"index": "Mes"})


def por_anio(c: pd.DataFrame) -> pd.DataFrame:
    if c.empty:
        return pd.DataFrame()
    g = c.groupby("_anio").agg(Facturado=("_facturado", "sum"), Consultas=("_cons", "sum"),
                               Presentaciones=("id", "count"), Meses=("_periodo", "nunique"),
                               Liquidado=("_liquidado", "sum")).sort_index()
    g["Promedio por mes"] = g["Facturado"] / g["Meses"].clip(lower=1)
    g["Var. %"] = g["Facturado"].pct_change() * 100
    g.index = g.index.astype(int).astype(str)
    return g.reset_index().rename(columns={"_anio": "Año"})


def por_obra_social(c: pd.DataFrame, hoy: date) -> pd.DataFrame:
    """Por obra social (agrupada): facturado total, participación, consultas, $ por consulta, últimos 12 meses
    contra los 12 anteriores, débitos y pendiente."""
    if c.empty:
        return pd.DataFrame()
    h = pd.Timestamp(hoy)
    u12, p12 = _ventana(c, h, 12), _ventana(c, h, 12, 12)
    filas = []
    total_u12 = float(u12["_facturado"].sum())
    for g, x in c.groupby("_grupo"):
        a, b = float(u12.loc[u12["_grupo"] == g, "_facturado"].sum()), float(p12.loc[p12["_grupo"] == g, "_facturado"].sum())
        cc = x[x["_cons"] > 0]
        liq = x[x["_liquidada"]]
        filas.append({"Obra social": g, "Últimos 12 meses": a, "% del total": a / total_u12 * 100 if total_u12 else 0.0,
                      "12 meses anteriores": b, "Var. %": _var(a, b), "Total histórico": float(x["_facturado"].sum()),
                      "Consultas": float(x["_cons"].sum()),
                      "$ por consulta": float(cc["_facturado"].sum()) / float(cc["_cons"].sum()) if len(cc) else None,
                      "Débitos": float(liq["_diferencia"].clip(lower=0).sum()),
                      "Pendiente": float(x.loc[~x["_liquidada"], "_facturado"].sum()),
                      "Planes": ", ".join(sorted(set(x["obra_social"])))})
    return pd.DataFrame(filas).sort_values(["Últimos 12 meses", "Total histórico"], ascending=False).reset_index(drop=True)


def valor_consulta(c: pd.DataFrame, hoy: date, minimo: int = 3) -> pd.DataFrame:
    """Lo que paga cada obra social por consulta: hace un año, ahora y el aumento (sólo presentaciones con
    consultas; promedio ponderado de los últimos 3 meses de cada punta)."""
    x = c[c["_cons"] > 0]
    if x.empty:
        return pd.DataFrame()
    h = pd.Timestamp(hoy)
    filas = []
    for g, y in x.groupby("_grupo"):
        if len(y) < minimo:
            continue
        ahora, antes = _ventana(y, h, 3), _ventana(y, h, 3, 12)
        if ahora.empty:
            ahora = y[y["_fecha"] == y["_fecha"].max()]
        va = float(ahora["_facturado"].sum()) / float(ahora["_cons"].sum())
        vb = float(antes["_facturado"].sum()) / float(antes["_cons"].sum()) if len(antes) and float(antes["_cons"].sum()) else None
        filas.append({"Obra social": g, "Hace un año": vb, "Ahora": va, "Aumento %": _var(va, vb) if vb else None,
                      "Última presentación": y["_fecha"].max().strftime("%d/%m/%Y") if pd.notna(y["_fecha"].max()) else ""})
    if not filas:
        return pd.DataFrame()
    return pd.DataFrame(filas).sort_values("Ahora", ascending=False).reset_index(drop=True)


def evolucion_valor(c: pd.DataFrame, grupos: list[str]) -> pd.DataFrame:
    """$ por consulta por trimestre de presentación, para graficar."""
    x = c[(c["_cons"] > 0) & c["_grupo"].isin(grupos) & c["_fecha"].notna()].copy()
    if x.empty:
        return pd.DataFrame()
    x["_trim"] = x["_fecha"].dt.to_period("Q").astype(str)
    g = x.groupby(["_trim", "_grupo"])[["_facturado", "_cons"]].sum()
    g["v"] = g["_facturado"] / g["_cons"]
    return g["v"].unstack("_grupo").sort_index()


def pendientes(c: pd.DataFrame, hoy: date) -> pd.DataFrame:
    p = c[~c["_liquidada"]].sort_values("_fecha")
    return pd.DataFrame({"N° CMS": p["cms_nro"], "Presentación": p["_fecha"].dt.strftime("%d/%m/%Y"),
                         "Días": (pd.Timestamp(hoy) - p["_fecha"]).dt.days, "Obra social": p["obra_social"],
                         "Prestación": p["prestacion"].map(lambda m: nombre_mes_es(m) if m else ""),
                         "Consultas": p["_cons"], "Importe": p["_facturado"]})


def diferencias(c: pd.DataFrame) -> pd.DataFrame:
    d = c[c["_liquidada"] & (c["_diferencia"] != 0)].sort_values("_fecha", ascending=False)
    return pd.DataFrame({"N° CMS": d["cms_nro"], "Presentación": d["_fecha"].dt.strftime("%d/%m/%Y"),
                         "Obra social": d["obra_social"], "Importe": d["_facturado"], "Liquidado": d["_liquidado"],
                         "Diferencia": d["_diferencia"],
                         "%": (d["_diferencia"] / d["_facturado"].where(d["_facturado"] != 0) * 100).round(1),
                         "Liquidación": d["liquidacion"]})


def atrasadas(c: pd.DataFrame, meses: int = 2) -> pd.DataFrame:
    a = c[c["_atraso"] >= meses].sort_values("_fecha", ascending=False)
    return pd.DataFrame({"N° CMS": a["cms_nro"], "Presentación": a["_fecha"].dt.strftime("%d/%m/%Y"),
                         "Prestación": a["prestacion"].map(lambda m: nombre_mes_es(m) if m else ""),
                         "Meses de atraso": a["_atraso"].astype(int), "Obra social": a["obra_social"],
                         "Importe": a["_facturado"]})


def excel(c: pd.DataFrame, hoy: date) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for nombre, df in [("Por mes", por_mes(c)), ("Por año", por_anio(c)), ("Por obra social", por_obra_social(c, hoy)),
                           ("Valor consulta", valor_consulta(c, hoy)), ("Pendientes", pendientes(c, hoy)),
                           ("Diferencias", diferencias(c)), ("Presentado tarde", atrasadas(c))]:
            (df if len(df) else pd.DataFrame({"": ["Sin datos"]})).to_excel(w, sheet_name=nombre, index=False)
        pd.DataFrame({"N° CMS": c["cms_nro"], "Presentación": c["_fecha"].dt.strftime("%d/%m/%Y"),
                      "Obra social": c["obra_social"], "Grupo": c["_grupo"], "Prestación": c["prestacion"],
                      "Consultas": c["_cons"], "Importe": c["_facturado"], "Liquidación": c["liquidacion"],
                      "Liquidado": c["_liquidado"]}).to_excel(w, sheet_name="Presentaciones", index=False)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
def _pct_txt(v: float | None) -> str | None:
    return None if v is None or v != v else f"{v:+.1f} %"


def render(st: Any, almacen: Any, vista: str, fac: pd.DataFrame, prof: pd.DataFrame, nombres: list[str],
           hoy: date) -> None:
    if vista == "Importar planilla":
        _render_importar(st, almacen, prof, nombres, hoy)
    else:
        _render_analisis(st, fac, nombres, hoy)


def _render_importar(st: Any, almacen: Any, prof: pd.DataFrame, nombres: list[str], hoy: date) -> None:
    c1, c2 = st.columns([1, 2])
    elegido = fm.elegir(c1, "Profesional", nombres, key="fm_cmsi_prof")
    archivo = c2.file_uploader("Planilla «Facturación» del CMS", type=["xlsx", "xls", "csv"], key="fm_cmsi_up")
    if archivo is None:
        return
    leido = leer_planilla(getattr(archivo, "name", "planilla.xlsx"), archivo.getvalue())
    res = importar(almacen.leer(fm.TABLA_FACTURAS), prof, leido, elegido, hoy=hoy)
    if res["error"]:
        st.error(res["error"])
        return
    mal = control_sumas(leido)
    if len(mal):
        st.warning("En estos meses lo leído no da igual a la «Suma» de la planilla: "
                   + ", ".join(f"{nombre_mes_es(m)} ({fm.pesos(a)} contra {fm.pesos(b)})"
                               for m, a, b in zip(mal["mes"], mal["leido"], mal["planilla"])))
    f = leido["filas"]
    st.markdown(f"**{res['profesional']}** · {len(f)} presentaciones de "
                f"{nombre_mes_es(min(f['fecha'])[:7])} a {nombre_mes_es(max(f['fecha'])[:7])} · {fm.pesos(f['importe'].sum())}")
    c = st.columns(3)
    c[0].metric("Nuevas", res["nuevas"])
    c[1].metric("Liquidadas desde la última vez", res["liquidadas"])
    c[2].metric("Ya estaban", res["iguales"])
    if res["nuevas"] + res["liquidadas"] == 0:
        st.success("Está todo cargado.")
        return
    if st.button("Guardar", type="primary", key="fm_cmsi_ok"):
        try:
            almacen.guardar(fm.TABLA_FACTURAS, res["fac"])
            if res["prof"] is not None:
                almacen.guardar(fm.TABLA_PROFESIONALES, res["prof"])
        except Exception as exc:
            st.error(f"No se pudo guardar ({type(exc).__name__}).")
            return
        st.session_state["fm_aviso"] = f"CMS: {res['nuevas']} presentaciones nuevas, {res['liquidadas']} liquidadas."
        st.rerun()


def _render_analisis(st: Any, fac: pd.DataFrame, nombres: list[str], hoy: date) -> None:
    todo = preparar(fac)
    con_datos = [n for n in nombres if (todo["profesional"] == n).any()]
    if not con_datos:
        st.info("Todavía no hay presentaciones del CMS. Subí la planilla en «Importar planilla».")
        return
    c1, c2 = st.columns(2)
    quien = fm.elegir(c1, "Profesional", con_datos, key="fm_cmsa_prof")
    c = todo[todo["profesional"] == quien]
    obras = ["Todas"] + sorted(set(c["_grupo"]))
    os_ = c2.selectbox("Obra social", obras, key="fm_cmsa_os")
    if os_ != "Todas":
        c = c[c["_grupo"] == os_]
    k = indicadores(c, hoy)
    def contra(v: float | None, texto: str) -> str:
        return f"{fm._porcentaje_txt(v, True)} {texto}" if v is not None and v == v else ""

    fm._tarjetas(st, [("Últimos 12 meses", fm.pesos(k["u12"]), contra(k["var12"], "contra los 12 anteriores")),
                      (f"En {hoy.year}", fm.pesos(k["anio"]), contra(k["var_anio"], f"contra {hoy.year - 1} a esta fecha")),
                      ("Promedio por mes", fm.pesos(k["promedio_mes"]), "últimos 12 meses"),
                      ("Consultas", f"{k['consultas']:,.0f}".replace(",", "."),
                       contra(_var(k["consultas"], k["consultas_ant"]), "contra los 12 anteriores"))])
    fm._tarjetas(st, [("$ por consulta", fm.pesos(k["por_consulta"]), "promedio de los últimos 12 meses"),
                      ("Sin liquidar", fm.pesos(k["pendiente"]), f"{k['pendientes']} presentaciones", "#C7798F"),
                      ("Débitos", fm.pesos(k["debitos"]), f"{fm._porcentaje_txt(k['debito_pct'])} de lo liquidado (12 meses)", "#C7798F"),
                      ("3 obras sociales principales", fm._porcentaje_txt(k["top3"]).replace(",0 %", " %"),
                       f"del total, entre {k['obras']} obras sociales")])
    m = por_mes(c)
    try:
        import plotly.graph_objects as go

        mm = m.tail(24)
        fig = go.Figure()
        fig.add_bar(x=[nombre_mes_es(x) for x in mm["Mes"]], y=mm["Facturado"], name="Facturado", marker_color="#8C2853")
        fig.add_scatter(x=[nombre_mes_es(x) for x in mm["Mes"]], y=mm["Promedio 3 meses"], name="Promedio 3 meses",
                        mode="lines", line=dict(color="#4A3F45", width=2))
        fig.add_scatter(x=[nombre_mes_es(x) for x in mm["Mes"]], y=mm["Año anterior"], name="Año anterior",
                        mode="lines", line=dict(color="#B9A9B1", dash="dot"))
        fig.update_layout(height=330, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h", y=1.12),
                          separators=",.", plot_bgcolor="rgba(0,0,0,0)", yaxis=dict(gridcolor="#EFE8EB", tickprefix="$ "))
        st.plotly_chart(fig, use_container_width=True)
    except Exception:
        pass
    t1, t2, t3, t4, t5 = st.tabs(["Por obra social", "Valor de la consulta", "Mes a mes y por año",
                                  "Sin liquidar y débitos", "Presentado tarde"])
    with t1:
        o = por_obra_social(c, hoy)
        fm._tabla_pesos(st, o, ["Últimos 12 meses", "12 meses anteriores", "Total histórico", "$ por consulta",
                                "Débitos", "Pendiente"],
                        column_config={"% del total": st.column_config.ProgressColumn("% del total", format="%.0f %%",
                                                                                     min_value=0, max_value=100),
                                       "Consultas": st.column_config.NumberColumn("Consultas", format="%d")},
                        variaciones=["Var. %"])
    with t2:
        v = valor_consulta(c, hoy)
        fm._tabla_pesos(st, v, ["Hace un año", "Ahora"], variaciones=["Aumento %"])
        principales = list(por_obra_social(c, hoy)["Obra social"].head(5))
        e = evolucion_valor(c, principales)
        if len(e):
            try:
                import plotly.graph_objects as go

                fig = go.Figure([go.Scatter(x=list(e.index), y=e[g], name=g, mode="lines+markers") for g in e.columns])
                fig.update_layout(height=300, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h", y=1.15),
                                  yaxis_title="$ por consulta", separators=",.", plot_bgcolor="rgba(0,0,0,0)",
                                  yaxis=dict(gridcolor="#EFE8EB", tickprefix="$ "))
                st.plotly_chart(fig, use_container_width=True)
            except Exception:
                pass
    with t3:
        a = por_anio(c)
        fm._tabla_pesos(st, a, ["Facturado", "Liquidado", "Promedio por mes"], variaciones=["Var. %"])
        mv = m.iloc[::-1].assign(Mes=lambda d: d["Mes"].map(nombre_mes_es))
        fm._tabla_pesos(st, mv, ["Facturado", "Promedio 3 meses", "Año anterior"], variaciones=["Var. vs año anterior %"])
    with t4:
        p = pendientes(c, hoy)
        st.markdown(f"##### Sin liquidar ({len(p)})")
        if len(p):
            fm._tabla_pesos(st, p, ["Importe"])
        d = diferencias(c)
        st.markdown(f"##### Liquidado distinto de lo presentado ({len(d)})")
        if len(d):
            fm._tabla_pesos(st, d, ["Importe", "Liquidado", "Diferencia"], porcentajes=["%"])
    with t5:
        at = atrasadas(c)
        fm._tarjetas(st, [("Atraso promedio en presentar", f"{k['atraso']:.1f} meses".replace(".", ","),
                           "entre el mes de la prestación y la presentación (12 meses)")])
        if len(at):
            fm._tabla_pesos(st, at, ["Importe"])
        else:
            st.success("Nada presentado con más de un mes de atraso.")
    st.download_button("Descargar análisis (Excel)", data=excel(c, hoy),
                       file_name=f"cms_{quien.replace(' ', '_').replace('.', '')}_{hoy:%Y%m%d}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       icon=":material/download:", key="fm_cmsa_xls", on_click="ignore")
