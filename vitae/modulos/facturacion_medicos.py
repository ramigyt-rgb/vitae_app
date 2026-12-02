"""Facturación Médicos: la facturación que Ramiro le hace a cada profesional (CMS, facturación propia, OSDE, OSPE, Swiss Medical).

- Sólo lo ve el usuario ``rchar`` (vitae/vistas.py → render_facturacion_medicos_pagina).
- Información del profesional, aparte de Vitae: sus pestañas (``fm_*``) no forman parte de los módulos de Vitae,
  ni del Panel general, ni de la IA, ni de los permisos de los demás usuarios.
- Por profesional: total facturado (por canal y por mes), honorarios del facturador (5 % de lo facturado,
  o el porcentaje del profesional), pagos del profesional al facturador y saldo.
- Cada factura guarda su porcentaje: si después se cambia el del profesional, lo ya facturado no se recalcula.
"""
from __future__ import annotations

import re
import time
import unicodedata
import uuid
from datetime import date, datetime, timedelta
from io import BytesIO
from typing import Any, Callable

import pandas as pd

from vitae.core.helpers import leer_fechas_ar, money, nombre_mes_es

TABLA_FACTURAS = "fm_facturas"
TABLA_PAGOS = "fm_pagos"
TABLA_PROFESIONALES = "fm_profesionales"
TABLA_ARCA = "fm_arca"  # facturas emitidas y recibidas de cada profesional (Mis Comprobantes de su CUIT)
TABLA_ADJUNTOS = "fm_adjuntos"  # índice de archivos (PDF de facturas, escaneos)
TABLA_DATOS = "fm_adjuntos_datos"  # los archivos, partidos en celdas (vitae/core/archivos.py)
TABLA_RECEPTORES = "fm_receptores"  # a qué canal va cada receptor de ARCA (cuando el nombre no lo dice)
TABLAS = (TABLA_FACTURAS, TABLA_PAGOS, TABLA_PROFESIONALES, TABLA_ARCA, TABLA_ADJUNTOS, TABLA_RECEPTORES)

CANALES = ["CMS", "Facturación propia", "OSDE", "OSPE", "Swiss Medical"]
ESTADOS = ["Pendiente de cobro", "Cobrada", "Reclamar", "Anulada"]
SWISS = "Swiss Medical"
SWISS_PROFESIONAL = "Dr. Adrián Char"  # Swiss Medical sólo va con la facturación del Dr. Char (la carga Ramiro)
SWISS_DIAS = 60  # Swiss paga a los 60 días, el primer día hábil del mes
ATRASO_DIAS = 61  # OSPE / OSDE / Swiss: atrasada desde los 61 días sin cobrar


def primer_habil(anio: int, mes: int) -> date:
    """Primer día hábil del mes (sin sábados, domingos, 1/1 ni 1/5)."""
    d = date(anio, mes, 1)
    while d.weekday() >= 5 or (d.month, d.day) in {(1, 1), (5, 1)}:
        d += timedelta(days=1)
    return d


def pago_swiss(fecha: Any) -> pd.Timestamp:
    """Cuándo paga Swiss una factura: a los 60 días, el primer día hábil del mes (si los 60 días caen justo el
    día 1, ese mes; si no, el mes siguiente). Factura 10/09 → 09/11 → 01/12."""
    f = pd.to_datetime(fecha, errors="coerce")
    if pd.isna(f):
        return pd.NaT
    t = (f + pd.Timedelta(days=SWISS_DIAS)).date()
    if t.day == 1 and t == primer_habil(t.year, t.month):
        return pd.Timestamp(t)
    a, m = (t.year + 1, 1) if t.month == 12 else (t.year, t.month + 1)
    if t.day == 1:  # el 1 no era hábil: el primer hábil de ese mismo mes
        a, m = t.year, t.month
    return pd.Timestamp(primer_habil(a, m))
MEDIOS = ["Transferencia", "Efectivo", "Cheque", "Otro"]
PORCENTAJE_DEFECTO = 5.0
PROFESIONALES_INICIALES = ["Dr. Adrián Char", "Dra. Graciela Soler"]
# El % del facturador corre desde las facturas de esa fecha (antes no se cobra). Se cambia en «Profesionales».
# Desde qué facturas corre el % del facturador (lo dijo Ramiro; después se edita en Profesionales). Char: desde
# feb-2024 (el histórico de ARCA de antes queda sólo para análisis); Soler: desde 01/12/2026.
PORCENTAJE_DESDE_INICIAL = {"Dra. Graciela Soler": "2026-12-01", "Dr. Adrián Char": "2024-02-01"}

COL_FACTURAS = ["id", "profesional", "canal", "periodo", "fecha", "numero", "detalle", "importe", "porcentaje",
                "estado", "fecha_cobro", "observaciones", "creado_en", "codigo", "obra_social", "valor", "cantidad",
                "arca_id", "receptor", "cms_nro", "prestacion", "liquidacion", "liquidado"]
CMS = "CMS"
COL_PAGOS = ["id", "profesional", "fecha", "importe", "medio", "periodo", "comprobante", "observaciones", "creado_en"]
COL_PROFESIONALES = ["id", "nombre", "cuit", "porcentaje", "activo", "observaciones", "porcentaje_desde", "matricula",
                     "desde_ajustado"]
COL_ARCA = ["profesional", "id", "sentido", "fecha", "tipo_codigo", "tipo", "punto_venta", "numero", "numero_hasta",
            "cae", "cuit", "doc_tipo", "doc_numero", "contraparte", "moneda", "tipo_cambio", "neto_gravado",
            "no_gravado", "exento", "otros_tributos", "iva", "total", "origen", "importado_el", "importado_por"]
COL_ADJUNTOS = ["id", "profesional", "ref_tipo", "ref_id", "tipo_doc", "nombre", "mime", "tamano", "desde", "hasta",
                "partes", "comprimido", "huella", "estado", "creado_por", "creado_en"]
COLUMNAS = {TABLA_FACTURAS: COL_FACTURAS, TABLA_PAGOS: COL_PAGOS, TABLA_PROFESIONALES: COL_PROFESIONALES,
            TABLA_ARCA: COL_ARCA, TABLA_ADJUNTOS: COL_ADJUNTOS,
            TABLA_RECEPTORES: ["id", "doc", "nombre", "canal"]}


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


def nuevo_id(prefijo: str) -> str:
    return f"{prefijo}-{uuid.uuid4().hex[:10].upper()}"


def pesos(v: Any) -> str:
    x = float(v or 0)
    s = f"{abs(x):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"-$ {s}" if x < 0 else f"$ {s}"


def _pct(v: Any) -> float:
    t = _txt(v).replace("%", "").replace(",", ".")
    try:
        return float(t) if t else PORCENTAJE_DEFECTO
    except ValueError:
        return PORCENTAJE_DEFECTO


def _activo(v: Any) -> bool:
    t = _txt(v).lower()
    return t not in {"false", "0", "no", "inactivo"}


def _fecha_iso(v: Any) -> str:
    try:
        if v is None or pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    if isinstance(v, (date, datetime, pd.Timestamp)):
        return pd.Timestamp(v).strftime("%Y-%m-%d")
    f = leer_fechas_ar(pd.Series([v])).iloc[0]
    return "" if pd.isna(f) else f.strftime("%Y-%m-%d")


def _periodo(v: Any, fecha: Any = None) -> str:
    t = _txt(v)
    if t:
        m = re.match(r"^(\d{4})[-/](\d{1,2})(?!\d)", t) or None
        if m and 1 <= int(m[2]) <= 12:
            return f"{m[1]}-{int(m[2]):02d}"
        m = re.match(r"^(\d{1,2})[-/](\d{4})$", t)
        if m and 1 <= int(m[1]) <= 12:
            return f"{m[2]}-{int(m[1]):02d}"
        f = leer_fechas_ar(pd.Series([t])).iloc[0]
        if pd.notna(f):
            return str(f.to_period("M"))
    f = leer_fechas_ar(pd.Series([fecha])).iloc[0] if _txt(fecha) else pd.NaT
    return "" if pd.isna(f) else str(f.to_period("M"))


def normalizar(df: pd.DataFrame | None, tabla: str) -> pd.DataFrame:
    """La pestaña con sus columnas (las que falten, vacías; las de más, se conservan al final)."""
    cols = COLUMNAS[tabla]
    x = df.copy() if isinstance(df, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    if len(x.columns) == 1 and str(x.columns[0]).lower() == "sin datos":
        x = pd.DataFrame()
    for c in cols:
        if c not in x.columns:
            x[c] = ""
    extra = [c for c in x.columns if c not in cols]
    x = x[cols + extra].copy()
    x = x.astype(object).where(pd.notnull(x), "")
    for c in x.columns:
        x[c] = x[c].map(_txt)
    clave = {TABLA_PROFESIONALES: "nombre", TABLA_RECEPTORES: "doc"}.get(tabla, "profesional")
    x = x[(x[clave] != "") | (x["id"] != "")].reset_index(drop=True)
    sin_id = x["id"] == ""
    if sin_id.any():
        pref = {TABLA_FACTURAS: "FM", TABLA_PAGOS: "PG", TABLA_PROFESIONALES: "PR", TABLA_ARCA: "AR",
                TABLA_ADJUNTOS: "AD", TABLA_RECEPTORES: "RC"}[tabla]
        x.loc[sin_id, "id"] = [nuevo_id(pref) for _ in range(int(sin_id.sum()))]
    return x


def profesionales(df: pd.DataFrame | None) -> pd.DataFrame:
    x = normalizar(df, TABLA_PROFESIONALES)
    if x.empty:
        x = pd.DataFrame([{"id": nuevo_id("PR"), "nombre": n, "cuit": "", "porcentaje": str(PORCENTAJE_DEFECTO),
                           "activo": "true", "observaciones": ""} for n in PROFESIONALES_INICIALES])
        x = normalizar(x, TABLA_PROFESIONALES)
    # Una sola vez por profesional (``desde_ajustado``): la fecha inicial, si no tenía; si después la borran a
    # mano en Profesionales, queda borrada.
    for i, n in x["nombre"].items():
        if n in PORCENTAJE_DESDE_INICIAL and not x.at[i, "desde_ajustado"]:
            if not x.at[i, "porcentaje_desde"]:
                x.at[i, "porcentaje_desde"] = PORCENTAJE_DESDE_INICIAL[n]
            x.at[i, "desde_ajustado"] = "1"
    return x


def desde_de(prof: pd.DataFrame | None, nombre: str) -> pd.Timestamp:
    if prof is None or prof.empty:
        return pd.NaT
    m = prof[prof["nombre"] == nombre]
    return pd.to_datetime(m.iloc[0]["porcentaje_desde"], errors="coerce") if len(m) else pd.NaT


def nombres_activos(prof: pd.DataFrame) -> list[str]:
    return [n for n, a in zip(prof["nombre"], prof["activo"]) if n and _activo(a)]


_TITULOS = {"dr", "dra", "doctor", "doctora", "lic", "lica"}


def _palabras(texto: Any) -> list[str]:
    t = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()
    return [w for w in re.split(r"[^a-z0-9]+", t) if w and w not in _TITULOS]


def nombres_de(nombres: list[str], profesional: str) -> list[str]:
    """Los profesionales de la lista que son ``profesional`` («Graciela Soler» → «Dra. Graciela Soler», «SOLER
    GRACIELA»…): todas sus palabras; si ninguno, el apellido (la última palabra) sólo si es uno solo."""
    buscadas = _palabras(profesional)
    if not buscadas:
        return []
    todas = [n for n in nombres if set(buscadas) <= set(_palabras(n))]
    if todas:
        return todas
    apellido = [n for n in nombres if buscadas[-1] in _palabras(n)]
    return apellido if len(apellido) == 1 else []


def porcentaje_de(prof: pd.DataFrame, nombre: str) -> float:
    m = prof[prof["nombre"] == nombre]
    return _pct(m.iloc[0]["porcentaje"]) if len(m) else PORCENTAJE_DEFECTO


# ---------------------------------------------------------------------------
# Cálculos
# ---------------------------------------------------------------------------
def preparar_facturas(df: pd.DataFrame | None, prof: pd.DataFrame | None = None, hoy: date | None = None) -> pd.DataFrame:
    """Con ``prof``, las facturas anteriores a la fecha desde la que corre el % del profesional no generan
    honorarios (el % guardado en cada factura se respeta del resto).

    Swiss Medical paga siempre en fecha (``pago_swiss``): pendiente con la fecha de pago ya pasada = cobrada
    (``_cobro_auto``). Si alguna no la pagaron, se marca «Reclamar» y queda pendiente."""
    x = normalizar(df, TABLA_FACTURAS)
    x["_valor"] = x["valor"].map(money).astype(float)
    x["_cantidad"] = x["cantidad"].map(money).astype(float)
    x["_importe"] = x["importe"].map(money).astype(float)
    # CMS: el importe es valor × cantidad (si el renglón los tiene).
    por_linea = (x["_valor"] > 0) & (x["_cantidad"] > 0)
    x.loc[por_linea, "_importe"] = (x.loc[por_linea, "_valor"] * x.loc[por_linea, "_cantidad"]).round(2)
    x["_pct"] = x["porcentaje"].map(_pct).astype(float)
    x["_fecha"] = leer_fechas_ar(x["fecha"])
    x["_periodo"] = [_periodo(p, f) for p, f in zip(x["periodo"], x["fecha"])]
    x["_anulada"] = x["estado"].str.lower().str.startswith("anul")
    x["_cobrada"] = x["estado"].str.lower().str.startswith("cobrad") & ~x["_anulada"]
    x["_pago_esperado"] = pd.Series(pd.NaT, index=x.index, dtype="datetime64[ns]")
    sw = x["canal"] == SWISS
    if sw.any():
        x.loc[sw, "_pago_esperado"] = x.loc[sw, "_fecha"].map(pago_swiss)
    hoy_ts = pd.Timestamp(hoy or date.today())
    x["_cobro_auto"] = (sw & x["estado"].str.lower().str.startswith("pendiente") & x["_pago_esperado"].notna()
                        & (x["_pago_esperado"] <= hoy_ts)).astype(bool)
    x.loc[x["_cobro_auto"], "_cobrada"] = True
    x["_fecha_cobro"] = leer_fechas_ar(x["fecha_cobro"])
    x.loc[x["_cobro_auto"], "_fecha_cobro"] = x.loc[x["_cobro_auto"], "_pago_esperado"]
    x["_facturado"] = x["_importe"].where(~x["_anulada"], 0.0)
    x["_cobrado"] = [float(money(c)) if _txt(c) else float(f) for c, f in zip(x["liquidado"], x["_facturado"])]
    x["_cobrado"] = x["_cobrado"].where(x["_cobrada"], 0.0).astype(float)
    if prof is not None and not prof.empty and len(x):
        desde = x["profesional"].map(lambda n: desde_de(prof, n))
        antes = desde.notna() & x["_fecha"].notna() & (x["_fecha"] < desde)
        x.loc[antes, "_pct"] = 0.0
    x["_honorarios"] = (x["_facturado"] * x["_pct"] / 100).round(2)
    return x


def preparar_pagos(df: pd.DataFrame | None) -> pd.DataFrame:
    x = normalizar(df, TABLA_PAGOS)
    x["_importe"] = x["importe"].map(money).astype(float)
    x["_fecha"] = leer_fechas_ar(x["fecha"])
    x["_periodo"] = [_periodo(p, f) for p, f in zip(x["periodo"], x["fecha"])]
    return x


def filtrar(x: pd.DataFrame, *, profesional: str = "", anio: str = "", mes: str = "") -> pd.DataFrame:
    m = pd.Series(True, index=x.index)
    if profesional:
        m &= x["profesional"] == profesional
    if anio:
        m &= x["_periodo"].str[:4] == str(anio)
    if mes:
        m &= x["_periodo"] == mes
    return x[m]


def resumen(fac: pd.DataFrame, pag: pd.DataFrame, nombres: list[str]) -> pd.DataFrame:
    """Por profesional: facturado (y por canal), honorarios del facturador, pagado y saldo."""
    todos = list(dict.fromkeys(list(nombres) + [n for n in fac["profesional"] if n] + [n for n in pag["profesional"] if n]))
    filas = []
    for n in todos:
        f = fac[fac["profesional"] == n]
        p = pag[pag["profesional"] == n]
        fila: dict[str, Any] = {"Profesional": n, "Facturas": int((~f["_anulada"]).sum()),
                                "Facturado": float(f["_facturado"].sum())}
        for c in CANALES:
            fila[c] = float(f.loc[f["canal"] == c, "_facturado"].sum())
        otros = float(f.loc[~f["canal"].isin(CANALES), "_facturado"].sum())
        if otros:
            fila["Otros"] = otros
        fila["Pendiente de cobro"] = float(f.loc[~f["_cobrada"], "_facturado"].sum())
        fila["Honorarios facturador"] = float(f["_honorarios"].sum())
        fila["Pagado"] = float(p["_importe"].sum())
        fila["Saldo"] = round(fila["Honorarios facturador"] - fila["Pagado"], 2)
        filas.append(fila)
    out = pd.DataFrame(filas)
    if not out.empty and "Otros" in out.columns:
        out["Otros"] = out["Otros"].fillna(0.0)
    return out


def por_mes(fac: pd.DataFrame, pag: pd.DataFrame, profesional: str) -> pd.DataFrame:
    """Cuenta corriente mensual del profesional: lo facturado, los honorarios, lo pagado y el saldo acumulado."""
    f = fac[fac["profesional"] == profesional]
    p = pag[pag["profesional"] == profesional]
    meses = sorted({m for m in list(f["_periodo"]) + list(p["_periodo"]) if m})
    filas, acumulado = [], 0.0
    for m in meses:
        fm = f[f["_periodo"] == m]
        hon = float(fm["_honorarios"].sum())
        pagado = float(p.loc[p["_periodo"] == m, "_importe"].sum())
        acumulado = round(acumulado + hon - pagado, 2)
        filas.append({"Mes": nombre_mes_es(m), "_periodo": m, "Facturado": float(fm["_facturado"].sum()),
                      "Honorarios facturador": hon, "Pagado": pagado, "Saldo del mes": round(hon - pagado, 2),
                      "Saldo acumulado": acumulado})
    return pd.DataFrame(filas)


def movimientos(fac: pd.DataFrame, pag: pd.DataFrame, profesional: str) -> pd.DataFrame:
    """Debe (honorarios de cada mes) y haber (cada pago), en orden, con el saldo."""
    filas = []
    for _, r in por_mes(fac, pag, profesional).iterrows():
        if r["Honorarios facturador"]:
            fin = pd.Period(r["_periodo"], freq="M").end_time.normalize()
            filas.append({"_f": fin, "_o": 0, "Fecha": fin.strftime("%d/%m/%Y"),
                          "Concepto": f"Honorarios {r['Mes']} ({pesos(r['Facturado'])} facturado)",
                          "Debe": r["Honorarios facturador"], "Haber": 0.0})
    p = pag[pag["profesional"] == profesional]
    for _, r in p.iterrows():
        f = r["_fecha"]
        concepto = "Pago" + (f" · {r['medio']}" if r["medio"] else "") + (f" · {r['comprobante']}" if r["comprobante"] else "")
        filas.append({"_f": f if pd.notna(f) else pd.Timestamp.max.normalize(), "_o": 1,
                      "Fecha": f.strftime("%d/%m/%Y") if pd.notna(f) else "", "Concepto": concepto,
                      "Debe": 0.0, "Haber": float(r["_importe"])})
    out = pd.DataFrame(filas, columns=["_f", "_o", "Fecha", "Concepto", "Debe", "Haber"])
    if out.empty:
        return out.drop(columns=["_f", "_o"]).assign(Saldo=pd.Series(dtype=float))
    out = out.sort_values(["_f", "_o"], kind="mergesort").reset_index(drop=True)
    out["Saldo"] = (out["Debe"] - out["Haber"]).cumsum().round(2)
    return out.drop(columns=["_f", "_o"])


# ---------------------------------------------------------------------------
# Altas, cambios y bajas (devuelven la pestaña completa para guardar)
# ---------------------------------------------------------------------------
def agregar_factura(raw: pd.DataFrame | None, *, profesional: str, canal: str, fecha: Any, importe: Any,
                    periodo: str = "", numero: str = "", detalle: str = "", porcentaje: float | None = None,
                    estado: str = "Pendiente de cobro", observaciones: str = "") -> tuple[pd.DataFrame | None, str]:
    """(pestaña nueva, error)."""
    x = normalizar(raw, TABLA_FACTURAS)
    imp = money(importe)
    if not _txt(profesional):
        return None, "Elegí el profesional."
    if not _txt(canal):
        return None, "Elegí el canal (CMS, facturación propia, OSDE, OSPE o Swiss Medical)."
    if canal == SWISS and profesional != SWISS_PROFESIONAL:
        return None, f"Swiss Medical va sólo con la facturación de {SWISS_PROFESIONAL}."
    if imp <= 0:
        return None, "El importe tiene que ser mayor a cero."
    f = _fecha_iso(fecha)
    if not f:
        return None, "Falta la fecha de la factura."
    num = _txt(numero)
    if num:
        rep = x[(x["profesional"] == profesional) & (x["canal"] == canal) & (x["numero"].str.upper() == num.upper())
                & ~x["estado"].str.lower().str.startswith("anul")]
        if len(rep):
            return None, f"La factura {num} de {profesional} ({canal}) ya está cargada."
    fila = {"id": nuevo_id("FM"), "profesional": profesional, "canal": canal, "periodo": _periodo(periodo, f),
            "fecha": f, "numero": num, "detalle": _txt(detalle), "importe": f"{imp:.2f}",
            "porcentaje": f"{(PORCENTAJE_DEFECTO if porcentaje is None else float(porcentaje)):g}",
            "estado": estado or ESTADOS[0], "fecha_cobro": "", "observaciones": _txt(observaciones),
            "creado_en": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    return pd.concat([x, pd.DataFrame([fila])], ignore_index=True), ""


def agregar_cms(raw: pd.DataFrame | None, *, profesional: str, codigo: str, valor: Any, cantidad: Any,
                obra_social: str, fecha: Any, porcentaje: float | None = None,
                estado: str = "Pendiente de cobro") -> tuple[pd.DataFrame | None, str]:
    """Un renglón de liquidación de CMS: código, valor, cantidad, obra social y fecha (importe = valor × cantidad)."""
    x = normalizar(raw, TABLA_FACTURAS)
    val, cant = money(valor), money(cantidad)
    if not _txt(profesional):
        return None, "Elegí el profesional."
    if not _txt(codigo):
        return None, "Falta el código."
    if val <= 0:
        return None, "El valor tiene que ser mayor a cero."
    if cant <= 0:
        return None, "La cantidad tiene que ser mayor a cero."
    if not _txt(obra_social):
        return None, "Falta la obra social."
    f = _fecha_iso(fecha)
    if not f:
        return None, "Falta la fecha."
    fila = {c: "" for c in COL_FACTURAS}
    fila.update({"id": nuevo_id("FM"), "profesional": profesional, "canal": CMS, "periodo": _periodo("", f),
                 "fecha": f, "codigo": _txt(codigo), "obra_social": _txt(obra_social).upper(), "valor": f"{val:.2f}",
                 "cantidad": f"{cant:g}", "importe": f"{val * cant:.2f}",
                 "porcentaje": f"{(PORCENTAJE_DEFECTO if porcentaje is None else float(porcentaje)):g}",
                 "estado": estado or ESTADOS[0], "creado_en": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
    return pd.concat([x, pd.DataFrame([fila])], ignore_index=True), ""


def cms_por_obra_social(fac: pd.DataFrame) -> pd.DataFrame:
    """CMS por obra social y por mes (importe liquidado), con total por obra social y por mes."""
    c = fac[(fac["canal"] == CMS) & ~fac["_anulada"] & (fac["_periodo"] != "")]
    if c.empty:
        return pd.DataFrame()
    os_ = c["obra_social"].where(c["obra_social"] != "", "SIN OBRA SOCIAL")
    t = c.assign(_os=os_).pivot_table(index="_os", columns="_periodo", values="_facturado", aggfunc="sum",
                                      fill_value=0.0)
    t = t[sorted(t.columns)]
    t.columns = [nombre_mes_es(m) for m in t.columns]
    t["Total"] = t.sum(axis=1)
    t = t.sort_values("Total", ascending=False)
    t.loc["TOTAL"] = t.sum(axis=0)
    return t.reset_index().rename(columns={"_os": "Obra social"})


def agregar_pago(raw: pd.DataFrame | None, *, profesional: str, fecha: Any, importe: Any, medio: str = "",
                 periodo: str = "", comprobante: str = "", observaciones: str = "") -> tuple[pd.DataFrame | None, str]:
    x = normalizar(raw, TABLA_PAGOS)
    imp = money(importe)
    if not _txt(profesional):
        return None, "Elegí el profesional."
    if imp <= 0:
        return None, "El importe tiene que ser mayor a cero."
    f = _fecha_iso(fecha)
    if not f:
        return None, "Falta la fecha del pago."
    fila = {"id": nuevo_id("PG"), "profesional": profesional, "fecha": f, "importe": f"{imp:.2f}",
            "medio": _txt(medio), "periodo": _periodo(periodo, f), "comprobante": _txt(comprobante),
            "observaciones": _txt(observaciones), "creado_en": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    return pd.concat([x, pd.DataFrame([fila])], ignore_index=True), ""


def aplicar_edicion(raw: pd.DataFrame | None, tabla: str, editada: pd.DataFrame) -> pd.DataFrame:
    """Aplica una tabla editada (columna ``id`` + columnas de la pestaña + ``Borrar``) a la pestaña completa."""
    x = normalizar(raw, tabla)
    if editada is None or editada.empty:
        return x
    e = editada.copy()
    borrar = set(e.loc[e.get("Borrar", pd.Series(False, index=e.index)).fillna(False).astype(bool), "id"])
    x = x[~x["id"].isin(borrar)].reset_index(drop=True)
    pos = {i: k for k, i in enumerate(x["id"])}
    for _, r in e.iterrows():
        k = pos.get(r["id"])
        if k is None:
            continue
        for c in COLUMNAS[tabla]:
            if c in ("id", "creado_en", "arca_id", "cms_nro", "prestacion", "liquidacion", "liquidado") or c not in e.columns:
                continue
            v = r[c]
            if c in ("fecha", "fecha_cobro", "porcentaje_desde"):
                v = _fecha_iso(v)
            elif c in ("importe", "valor"):
                v = f"{money(v):.2f}" if _txt(v) or c == "importe" else ""
            elif c == "cantidad":
                v = f"{money(v):g}" if _txt(v) else ""
            elif c == "porcentaje":
                v = f"{_pct(v):g}"
            elif c == "activo":
                v = "true" if bool(v) and _txt(v).lower() not in {"false", "0", "no"} else "false"
            elif c == "periodo":
                v = _periodo(v, r["fecha"] if "fecha" in e.columns else x.at[k, "fecha"])
            else:
                v = _txt(v)
            x.at[k, c] = v
    if tabla == TABLA_FACTURAS:
        # CMS: con valor y cantidad, el importe es valor × cantidad.
        val, cant = x["valor"].map(money), x["cantidad"].map(money)
        linea = (val > 0) & (cant > 0)
        x.loc[linea, "importe"] = (val[linea] * cant[linea]).map(lambda v: f"{v:.2f}")
        x["obra_social"] = x["obra_social"].str.upper()
        # Cobrada sin fecha de cobro: hoy. Vuelve a pendiente: sin fecha de cobro.
        cob = x["estado"].str.lower().str.startswith("cobrad")
        # (lo liquidado por el CMS sin fecha conocida queda sin fecha: no es de hoy)
        x.loc[cob & (x["fecha_cobro"] == "") & (x["liquidacion"] == ""), "fecha_cobro"] = date.today().strftime("%Y-%m-%d")
        x.loc[~cob, "fecha_cobro"] = ""
    return x


def liquidacion_excel(fac: pd.DataFrame, pag: pd.DataFrame, profesional: str, mes: str = "") -> bytes:
    """Excel con la liquidación del profesional (de un mes o de todo): facturas, pagos y resumen."""
    f = filtrar(fac, profesional=profesional, mes=mes)
    p = filtrar(pag, profesional=profesional, mes=mes)
    r = resumen(f, p, [profesional])
    facturas = pd.DataFrame({
        "Fecha": f["_fecha"].dt.strftime("%d/%m/%Y"), "Mes": f["_periodo"], "Canal": f["canal"], "N° factura": f["numero"],
        "Código": f["codigo"], "Obra social": f["obra_social"], "Valor": f["_valor"].where(f["_valor"] > 0),
        "Cantidad": f["_cantidad"].where(f["_cantidad"] > 0),
        "Detalle": f["detalle"], "Estado": f["estado"], "Importe": f["_importe"], "%": f["_pct"],
        "Honorarios facturador": f["_honorarios"]})
    pagos = pd.DataFrame({"Fecha": p["_fecha"].dt.strftime("%d/%m/%Y"), "Mes": p["_periodo"], "Medio": p["medio"],
                          "Comprobante": p["comprobante"], "Importe": p["_importe"], "Observaciones": p["observaciones"]})
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        r.to_excel(w, sheet_name="Resumen", index=False)
        facturas.to_excel(w, sheet_name="Facturas", index=False)
        cms = cms_por_obra_social(f)
        if not cms.empty:
            cms.to_excel(w, sheet_name="CMS por obra social", index=False)
        pagos.to_excel(w, sheet_name="Pagos", index=False)
        if not mes:
            por_mes(fac, pag, profesional).drop(columns=["_periodo"], errors="ignore").to_excel(
                w, sheet_name="Por mes", index=False)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Almacenamiento: planilla propia (secreto FACTURACION_MEDICOS_SHEET_ID) o, si no, pestañas fm_* de la principal
# ---------------------------------------------------------------------------
class Almacen:
    def __init__(self, sheet_id: str = "", leer: Callable[[str], pd.DataFrame] | None = None,
                 guardar: Callable[[str, pd.DataFrame], Any] | None = None):
        self.sheet_id = sheet_id
        self._leer, self._guardar = leer, guardar
        self._cache: dict[str, tuple[float, pd.DataFrame]] = {}

    def _hoja(self, tabla: str):
        import gspread

        from vitae.core.database import get_gs_client

        archivo = get_gs_client().open_by_key(self.sheet_id)
        try:
            return archivo.worksheet(tabla)
        except gspread.WorksheetNotFound:
            cols = COLUMNAS.get(tabla)
            ws = archivo.add_worksheet(title=tabla, rows=500, cols=len(cols) if cols else 3)
            if cols:
                ws.update([cols], "A1", value_input_option="RAW")
            return ws

    def hoja(self, tabla: str):
        """La pestaña de Google (para los archivos, que se leen y escriben por partes)."""
        if self.sheet_id:
            return self._hoja(tabla)
        from vitae.core.database import get_or_create_worksheet

        return get_or_create_worksheet(tabla)

    def leer(self, tabla: str) -> pd.DataFrame:
        c = self._cache.get(tabla)
        if c and time.time() - c[0] < 30:
            return c[1].copy()
        if self.sheet_id:
            valores = self._hoja(tabla).get_all_values()
            df = (pd.DataFrame([v + [""] * (len(valores[0]) - len(v)) for v in valores[1:]], columns=valores[0])
                  if len(valores) > 1 else pd.DataFrame(columns=valores[0] if valores else COLUMNAS[tabla]))
        else:
            df = self._leer(tabla) if self._leer else pd.DataFrame()
        df = normalizar(df, tabla)
        self._cache[tabla] = (time.time(), df)
        return df.copy()

    def guardar(self, tabla: str, df: pd.DataFrame) -> None:
        df = normalizar(df, tabla)
        if self.sheet_id:
            ws = self._hoja(tabla)
            datos = [list(df.columns)] + df.astype(str).values.tolist()
            ws.clear()
            ws.update(datos, "A1", value_input_option="RAW")
        elif self._guardar:
            self._guardar(tabla, df)
        self._cache[tabla] = (time.time(), df)


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
SECCIONES = ["Resumen", "Facturas", "CMS", "OSPE", "OSDE", "Swiss Medical", "Honorarios VMR", "ARCA", "Cobranzas",
             "Pagos", "Cuenta corriente", "Documentos", "Profesionales"]


def _filtro_periodo(st: Any, fac: pd.DataFrame, pag: pd.DataFrame, key: str) -> tuple[str, str]:
    periodos = sorted({m for m in list(fac["_periodo"]) + list(pag["_periodo"]) if m}, reverse=True)
    anios = sorted({m[:4] for m in periodos}, reverse=True)
    c1, c2 = st.columns(2)
    anio = c1.selectbox("Año", ["Todos"] + anios, key=f"{key}_anio")
    anio = "" if anio == "Todos" else anio
    meses = [m for m in periodos if not anio or m.startswith(anio)]
    mes = c2.selectbox("Mes", ["Todos"] + meses, key=f"{key}_mes",
                       format_func=lambda m: m if m == "Todos" else nombre_mes_es(m))
    return anio, ("" if mes == "Todos" else mes)


COLOR = "#8C2853"


def _porcentaje_txt(v: Any, signo: bool = False) -> str:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return ""
    if x != x:
        return ""
    return (f"{x:+.1f}" if signo else f"{x:.1f}").replace(".", ",") + " %"


def _tarjetas(st: Any, items: list[tuple]) -> None:
    """Fila de tarjetas (título, valor, pie[, color]): los importes largos entran enteros (st.metric los corta)."""
    filas = [(t[0], str(t[1]), str(t[2] or "") if len(t) > 2 else "", t[3] if len(t) > 3 else COLOR) for t in items]
    try:
        from vitae.core.ui import tarjetas_kpi

        tarjetas_kpi(filas)
    except Exception:
        for col, (a, b, c, _) in zip(st.columns(len(filas)), filas):
            col.metric(a, b, c or None, delta_color="off")


def _tabla_pesos(st: Any, df: pd.DataFrame, columnas_pesos: list[str], column_config: dict | None = None,
                 porcentajes: list[str] | None = None, variaciones: list[str] | None = None, **k: Any) -> None:
    """Tabla con los importes como en Argentina ($ 1.234.567,89) y los % con coma, sin perder el orden numérico."""
    cfg = dict(column_config or {})
    plata = [c for c in columnas_pesos if c in df.columns]
    pct = [c for c in (porcentajes or []) if c in df.columns]
    var = [c for c in (variaciones or []) if c in df.columns]
    datos: Any = df
    if len(df) and (plata or pct or var):
        try:
            fmt = {c: (lambda v: "" if v is None or v != v else pesos(v)) for c in plata}
            fmt.update({c: (lambda v: _porcentaje_txt(v)) for c in pct})
            fmt.update({c: (lambda v: _porcentaje_txt(v, True)) for c in var})
            datos = df.style.format(fmt)
        except Exception:
            datos = df
            cfg = {**{c: st.column_config.NumberColumn(c, format="$ %.2f") for c in plata}, **cfg}
    st.dataframe(datos, hide_index=True, use_container_width=True, column_config=cfg, **k)


def _guardar(st: Any, almacen: Almacen, tabla: str, df: pd.DataFrame, ok: str) -> None:
    try:
        almacen.guardar(tabla, df)
    except Exception as exc:
        st.error(f"No se pudo guardar ({type(exc).__name__}). No se cambió nada.")
        return
    st.session_state["fm_aviso"] = ok
    st.rerun()


def elegir(w: Any, label: str, opciones: list[str], key: str, **k: Any) -> Any:
    """Selector de profesional: si arriba ya se eligió uno (queda una sola opción real), no se muestra."""
    reales = [o for o in opciones if o not in ("Todos", "Todas")]
    if len(reales) == 1:
        return reales[0]
    return w.selectbox(label, opciones, key=key, **k)


def _meses_para_elegir(hoy: date) -> list[str]:
    actual = pd.Period(hoy, freq="M")
    return [str(actual + 1)] + [str(actual - i) for i in range(0, 24)]


def render(st: Any, almacen: Almacen, hoy: date | None = None, solo: str | None = None) -> None:
    """``solo``: el usuario ve sólo ese profesional (p. ej. gsoler → Graciela Soler) y no la sección Profesionales."""
    hoy = hoy or date.today()
    aviso = st.session_state.pop("fm_aviso", None)
    if aviso:
        st.success(aviso)
    from vitae.modulos import facturacion_medicos_pro as pro

    prof = profesionales(almacen.leer(TABLA_PROFESIONALES))
    try:  # las emitidas en ARCA a OSPE y OSDE pasan solas a Facturas (sin duplicar)
        nuevo, n = pro.vincular_automatico(almacen, prof)
        if n:
            almacen.guardar(TABLA_FACTURAS, nuevo)
            st.success(f"OSPE / OSDE: {n} factura(s) de ARCA actualizadas solas (las de más de "
                       f"{ATRASO_DIAS} días, como cobradas).")
    except Exception:
        pass
    fac = preparar_facturas(almacen.leer(TABLA_FACTURAS), prof, hoy)
    pag = preparar_pagos(almacen.leer(TABLA_PAGOS))
    nombres = nombres_activos(prof)
    if solo is not None:
        nombres = nombres_de(nombres, solo)
        if not nombres:
            st.info(f"Todavía no hay datos de {solo}.")
            return
    if nombres:  # todo lo de abajo es de un profesional
        quien = st.segmented_control("Profesional", nombres, default=nombres[0], key="fm_profesional",
                                     label_visibility="collapsed") or nombres[0]
        if quien not in nombres:
            quien = nombres[0]
        fac, pag, nombres = fac[fac["profesional"] == quien], pag[pag["profesional"] == quien], [quien]
    hon_vmr = None
    if len(nombres) == 1:
        try:  # lo que VMR facturó de sus prácticas y su 20 % (Honorarios médicos)
            from vitae.modulos import fm_honorarios

            hon_vmr = fm_honorarios.datos(almacen, nombres[0])
        except Exception:
            hon_vmr = None
    secciones = [s_ for s_ in SECCIONES if (s_ != SWISS or SWISS_PROFESIONAL in nombres)
                 and (solo is None or s_ != "Profesionales")
                 and (s_ != "Honorarios VMR" or (hon_vmr is not None and len(hon_vmr)))]
    pro.kpis(st, fac, pag, hoy, hon_vmr)
    seccion = st.segmented_control("Sección", secciones, default="Resumen", key="fm_seccion",
                                   label_visibility="collapsed") or "Resumen"
    if seccion not in secciones:
        seccion = "Resumen"
    if seccion == "Resumen":
        pro.render_resumen(st, almacen, fac, pag, prof, nombres, hoy, hon_vmr)
    elif seccion == "Honorarios VMR":
        from vitae.modulos import fm_honorarios

        fm_honorarios.render(st, almacen, nombres[0], hoy)
    elif seccion == "CMS":
        from vitae.modulos import fm_cms

        vista_cms = st.segmented_control("CMS", fm_cms.VISTAS, default=fm_cms.VISTAS[0], key="fm_cms_vista",
                                         label_visibility="collapsed") or fm_cms.VISTAS[0]
        if vista_cms == "Registros":
            _render_cms(st, almacen, fac, prof, nombres, hoy)
            pro.adjuntos_cms(st, almacen, fac)
        else:
            fm_cms.render(st, almacen, vista_cms, fac, prof, nombres, hoy)
    elif seccion in ("OSPE", "OSDE", SWISS):
        from vitae.modulos import fm_obras

        fm_obras.render(st, almacen, seccion, fac, prof, nombres, hoy)
    elif seccion == "Facturas":
        _render_facturas(st, almacen, fac[fac["canal"] != CMS], prof, nombres, hoy)
        pro.adjuntos_facturas(st, almacen, fac[fac["canal"] != CMS])
    elif seccion == "ARCA":
        pro.render_arca(st, almacen, fac, prof, nombres, hoy)
    elif seccion == "Cobranzas":
        pro.render_cobranzas(st, almacen, fac, nombres, hoy)
    elif seccion == "Pagos":
        _render_pagos(st, almacen, fac, pag, nombres, hoy)
    elif seccion == "Cuenta corriente":
        _render_cuenta(st, fac, pag, nombres)
        pro.liquidacion_pdf_boton(st, fac, pag, nombres)
    elif seccion == "Documentos":
        pro.render_documentos(st, almacen, fac, nombres)
    elif solo is None:
        _render_profesionales(st, almacen, prof)


def _render_resumen(st: Any, fac: pd.DataFrame, pag: pd.DataFrame, nombres: list[str]) -> None:
    anio, mes = _filtro_periodo(st, fac, pag, "fm_res")
    f, p = filtrar(fac, anio=anio, mes=mes), filtrar(pag, anio=anio, mes=mes)
    r = resumen(f, p, nombres)
    tot = {k: float(r[k].sum()) if k in r.columns else 0.0
           for k in ("Facturado", "Honorarios facturador", "Pagado", "Saldo", "Pendiente de cobro")}
    c = st.columns(4)
    c[0].metric("Total facturado", pesos(tot["Facturado"]))
    c[1].metric("Honorarios facturador", pesos(tot["Honorarios facturador"]))
    c[2].metric("Pagado por los profesionales", pesos(tot["Pagado"]))
    c[3].metric("Saldo a cobrar", pesos(tot["Saldo"]))
    for _, fila in r.iterrows():
        with st.container(border=True):
            st.markdown(f"#### {fila['Profesional']}")
            k = st.columns(4)
            k[0].metric("Facturado", pesos(fila["Facturado"]), f"{int(fila['Facturas'])} facturas", delta_color="off")
            k[1].metric("Honorarios facturador", pesos(fila["Honorarios facturador"]))
            k[2].metric("Pagado", pesos(fila["Pagado"]))
            k[3].metric("Saldo", pesos(fila["Saldo"]))
            canales = pd.DataFrame([{"Canal": cn, "Facturado": float(fila.get(cn, 0.0) or 0.0)}
                                    for cn in CANALES + (["Otros"] if "Otros" in r.columns else [])])
            _tabla_pesos(st, canales, ["Facturado"])
            if fila["Pendiente de cobro"]:
                st.caption(f"Pendiente de cobro: {pesos(fila['Pendiente de cobro'])}")


def _render_cms(st: Any, almacen: Almacen, fac: pd.DataFrame, prof: pd.DataFrame, nombres: list[str],
                hoy: date) -> None:
    cms = fac[fac["canal"] == CMS]
    obras = sorted({o for o in cms["obra_social"] if o})
    with st.expander("Cargar liquidación CMS", expanded=cms.empty):
        with st.form("fm_nuevo_cms", clear_on_submit=True):
            a, b, c = st.columns(3)
            profesional = elegir(a, "Profesional", nombres, key="fm_cms_prof")
            codigo = b.text_input("Código", key="fm_cms_codigo")
            fecha = c.date_input("Fecha", value=hoy, format="DD/MM/YYYY", key="fm_cms_fecha")
            d, e, g = st.columns(3)
            valor = d.number_input("Valor", min_value=0.0, step=100.0, format="%.2f", key="fm_cms_valor")
            cantidad = e.number_input("Cantidad", min_value=0.0, value=1.0, step=1.0, format="%g", key="fm_cms_cantidad")
            obra = g.selectbox("Obra social", obras + ["Otra…"], key="fm_cms_os")
            otra = st.text_input("Obra social (si es otra)", key="fm_cms_os_otra")
            enviar = st.form_submit_button("Guardar", type="primary", use_container_width=True)
        if enviar:
            nuevo, error = agregar_cms(almacen.leer(TABLA_FACTURAS), profesional=profesional or "", codigo=codigo,
                                       valor=valor, cantidad=cantidad,
                                       obra_social=otra if (obra == "Otra…" or _txt(otra)) else obra, fecha=fecha,
                                       porcentaje=porcentaje_de(prof, profesional or ""))
            if error:
                st.error(error)
            else:
                _guardar(st, almacen, TABLA_FACTURAS, nuevo, "Liquidación CMS guardada.")
    f1, f2 = st.columns(2)
    quien = elegir(f1, "Profesional", ["Todos"] + nombres, key="fm_cms_f_prof")
    os_f = f2.selectbox("Obra social", ["Todas"] + obras, key="fm_cms_f_os")
    anio, mes = _filtro_periodo(st, cms, cms.iloc[0:0], "fm_cms_f")
    x = filtrar(cms, profesional="" if quien == "Todos" else quien, anio=anio, mes=mes)
    if os_f != "Todas":
        x = x[x["obra_social"] == os_f]
    if x.empty:
        st.info("No hay liquidaciones de CMS con estos filtros.")
        return
    _tarjetas(st, [("Presentado CMS", pesos(x["_facturado"].sum()), f"{len(x)} registros"),
                   ("Honorarios del facturador", pesos(x["_honorarios"].sum()), ""),
                   ("Consultas / prestaciones", f"{x.loc[~x['_anulada'], '_cantidad'].sum():,.0f}".replace(",", "."), "")])
    st.markdown("##### Por obra social y mes")
    tabla = cms_por_obra_social(x)
    _tabla_pesos(st, tabla, [col for col in tabla.columns if col != "Obra social"])
    st.markdown("##### Registros")
    x = x.sort_values("_fecha", ascending=False, na_position="last", kind="mergesort")
    vista = pd.DataFrame({
        "id": x["id"], "cms_nro": x["cms_nro"], "codigo": x["codigo"], "valor": x["_valor"], "cantidad": x["_cantidad"],
        "obra_social": x["obra_social"], "fecha": x["_fecha"].dt.date, "importe": x["_importe"],
        "profesional": x["profesional"], "estado": x["estado"], "Borrar": False})
    cc = st.column_config
    editada = st.data_editor(
        vista, key="fm_cms_editor", hide_index=True, use_container_width=True, disabled=["id", "importe", "cms_nro"],
        column_order=[k for k in vista.columns if k != "id"],
        column_config={
            "cms_nro": cc.TextColumn("N° CMS"), "codigo": cc.TextColumn("Código"), "valor": cc.NumberColumn("Valor", format="$ %.2f", min_value=0.0),
            "cantidad": cc.NumberColumn("Cantidad", min_value=0.0, format="%g"),
            "obra_social": cc.TextColumn("Obra social"), "fecha": cc.DateColumn("Fecha", format="DD/MM/YYYY"),
            "importe": cc.NumberColumn("Importe", format="$ %.2f"),
            "profesional": cc.SelectboxColumn("Profesional", options=list(dict.fromkeys(nombres + list(x["profesional"])))),
            "estado": cc.SelectboxColumn("Estado", options=ESTADOS), "Borrar": cc.CheckboxColumn("Borrar")})
    if st.button("Guardar cambios", type="primary", key="fm_cms_guardar"):
        e = editada.copy()
        e["periodo"] = ""  # el mes sale de la fecha
        _guardar(st, almacen, TABLA_FACTURAS, aplicar_edicion(almacen.leer(TABLA_FACTURAS), TABLA_FACTURAS, e),
                 "Cambios guardados.")


def _render_facturas(st: Any, almacen: Almacen, fac: pd.DataFrame, prof: pd.DataFrame, nombres: list[str],
                     hoy: date) -> None:
    with st.expander("Cargar factura", expanded=fac.empty):
        with st.form("fm_nueva_factura", clear_on_submit=True):
            a, b, c = st.columns(3)
            profesional = elegir(a, "Profesional", nombres, key="fm_nf_prof")
            canal = b.selectbox("Canal", [c for c in CANALES if c != CMS], key="fm_nf_canal")
            fecha = c.date_input("Fecha de la factura", value=hoy, format="DD/MM/YYYY", key="fm_nf_fecha")
            d, e, g = st.columns(3)
            numero = d.text_input("N° de factura", key="fm_nf_numero")
            importe = e.number_input("Importe", min_value=0.0, step=1000.0, format="%.2f", key="fm_nf_importe")
            periodo = g.selectbox("Mes de la prestación", _meses_para_elegir(hoy), index=1, key="fm_nf_periodo",
                                  format_func=nombre_mes_es)
            h, i = st.columns([2, 1])
            detalle = h.text_input("Detalle", key="fm_nf_detalle")
            estado = i.selectbox("Estado", ESTADOS, key="fm_nf_estado")
            obs = st.text_input("Observaciones", key="fm_nf_obs")
            enviar = st.form_submit_button("Guardar factura", type="primary", use_container_width=True)
        if enviar:
            nuevo, error = agregar_factura(almacen.leer(TABLA_FACTURAS), profesional=profesional or "", canal=canal,
                                           fecha=fecha, importe=importe, periodo=periodo, numero=numero,
                                           detalle=detalle, porcentaje=porcentaje_de(prof, profesional or ""),
                                           estado=estado, observaciones=obs)
            if error:
                st.error(error)
            else:
                _guardar(st, almacen, TABLA_FACTURAS, nuevo, "Factura guardada.")
    f1, f2 = st.columns(2)
    quien = elegir(f1, "Profesional", ["Todos"] + nombres, key="fm_fac_prof")
    canal_f = f2.selectbox("Canal", ["Todos"] + [c for c in CANALES if c != CMS], key="fm_fac_canal")
    anio, mes = _filtro_periodo(st, fac, fac.iloc[0:0], "fm_fac")
    x = filtrar(fac, profesional="" if quien == "Todos" else quien, anio=anio, mes=mes)
    if canal_f != "Todos":
        x = x[x["canal"] == canal_f]
    x = x.sort_values("_fecha", ascending=False, na_position="last", kind="mergesort")
    if x.empty:
        st.info("No hay facturas con estos filtros.")
        return
    _tarjetas(st, [("Facturado", pesos(x["_facturado"].sum()), f"{len(x)} facturas"),
                   ("Honorarios del facturador", pesos(x["_honorarios"].sum()), ""),
                   ("Pendiente de cobro", pesos(x.loc[~x["_cobrada"], "_facturado"].sum()), "")])
    vista = pd.DataFrame({
        "id": x["id"], "fecha": x["_fecha"].dt.date, "profesional": x["profesional"], "canal": x["canal"],
        "periodo": x["_periodo"], "numero": x["numero"], "detalle": x["detalle"], "importe": x["_importe"],
        "porcentaje": x["_pct"], "honorarios": x["_honorarios"], "estado": x["estado"],
        "fecha_cobro": leer_fechas_ar(x["fecha_cobro"]).dt.date, "observaciones": x["observaciones"], "Borrar": False})
    cc = st.column_config
    editada = st.data_editor(
        vista, key="fm_fac_editor", hide_index=True, use_container_width=True, disabled=["id", "honorarios"],
        column_order=[k for k in vista.columns if k != "id"],
        column_config={
            "fecha": cc.DateColumn("Fecha", format="DD/MM/YYYY"), "profesional": cc.SelectboxColumn(
                "Profesional", options=list(dict.fromkeys(nombres + list(x["profesional"])))),
            "canal": cc.SelectboxColumn("Canal", options=list(dict.fromkeys(CANALES + list(x["canal"])))),
            "periodo": cc.TextColumn("Mes (AAAA-MM)"), "numero": cc.TextColumn("N° factura"),
            "detalle": cc.TextColumn("Detalle"), "importe": cc.NumberColumn("Importe", format="$ %.2f", min_value=0.0),
            "porcentaje": cc.NumberColumn("%", format="%.2f", min_value=0.0, max_value=100.0),
            "honorarios": cc.NumberColumn("Honorarios", format="$ %.2f"),
            "estado": cc.SelectboxColumn("Estado", options=ESTADOS),
            "fecha_cobro": cc.DateColumn("Cobrada el", format="DD/MM/YYYY"),
            "observaciones": cc.TextColumn("Observaciones"), "Borrar": cc.CheckboxColumn("Borrar")})
    if st.button("Guardar cambios", type="primary", key="fm_fac_guardar"):
        _guardar(st, almacen, TABLA_FACTURAS,
                 aplicar_edicion(almacen.leer(TABLA_FACTURAS), TABLA_FACTURAS, editada), "Cambios guardados.")


def _render_pagos(st: Any, almacen: Almacen, fac: pd.DataFrame, pag: pd.DataFrame, nombres: list[str],
                  hoy: date) -> None:
    r = resumen(fac, pag, nombres)
    r = r[(r["Facturado"] != 0) | (r["Pagado"] != 0)] if not r.empty else r
    if not r.empty:
        _tarjetas(st, [(f"Saldo {fila['Profesional']}", pesos(fila["Saldo"]),
                        f"honorarios {pesos(fila['Honorarios facturador'])} · pagado {pesos(fila['Pagado'])}")
                       for _, fila in r.iterrows()])
    with st.expander("Registrar pago del profesional", expanded=pag.empty):
        with st.form("fm_nuevo_pago", clear_on_submit=True):
            a, b, c = st.columns(3)
            profesional = elegir(a, "Profesional", nombres, key="fm_np_prof")
            fecha = b.date_input("Fecha del pago", value=hoy, format="DD/MM/YYYY", key="fm_np_fecha")
            importe = c.number_input("Importe", min_value=0.0, step=1000.0, format="%.2f", key="fm_np_importe")
            d, e, g = st.columns(3)
            medio = d.selectbox("Medio", MEDIOS, key="fm_np_medio")
            periodo = e.selectbox("Corresponde al mes", _meses_para_elegir(hoy), index=1, key="fm_np_periodo",
                                  format_func=nombre_mes_es)
            comprobante = g.text_input("Comprobante", key="fm_np_comp")
            obs = st.text_input("Observaciones", key="fm_np_obs")
            enviar = st.form_submit_button("Guardar pago", type="primary", use_container_width=True)
        if enviar:
            nuevo, error = agregar_pago(almacen.leer(TABLA_PAGOS), profesional=profesional or "", fecha=fecha,
                                        importe=importe, medio=medio, periodo=periodo, comprobante=comprobante,
                                        observaciones=obs)
            if error:
                st.error(error)
            else:
                _guardar(st, almacen, TABLA_PAGOS, nuevo, "Pago registrado.")
    quien = elegir(st, "Profesional", ["Todos"] + nombres, key="fm_pag_prof")
    x = filtrar(pag, profesional="" if quien == "Todos" else quien)
    x = x.sort_values("_fecha", ascending=False, na_position="last", kind="mergesort")
    if x.empty:
        st.info("Todavía no hay pagos registrados.")
        return
    vista = pd.DataFrame({"id": x["id"], "fecha": x["_fecha"].dt.date, "profesional": x["profesional"],
                          "importe": x["_importe"], "medio": x["medio"], "periodo": x["_periodo"],
                          "comprobante": x["comprobante"], "observaciones": x["observaciones"], "Borrar": False})
    cc = st.column_config
    editada = st.data_editor(
        vista, key="fm_pag_editor", hide_index=True, use_container_width=True, disabled=["id"],
        column_order=[k for k in vista.columns if k != "id"],
        column_config={
            "fecha": cc.DateColumn("Fecha", format="DD/MM/YYYY"),
            "profesional": cc.SelectboxColumn("Profesional", options=list(dict.fromkeys(nombres + list(x["profesional"])))),
            "importe": cc.NumberColumn("Importe", format="$ %.2f", min_value=0.0),
            "medio": cc.SelectboxColumn("Medio", options=list(dict.fromkeys(MEDIOS + list(x["medio"])))),
            "periodo": cc.TextColumn("Mes (AAAA-MM)"), "comprobante": cc.TextColumn("Comprobante"),
            "observaciones": cc.TextColumn("Observaciones"), "Borrar": cc.CheckboxColumn("Borrar")})
    if st.button("Guardar cambios", type="primary", key="fm_pag_guardar"):
        _guardar(st, almacen, TABLA_PAGOS, aplicar_edicion(almacen.leer(TABLA_PAGOS), TABLA_PAGOS, editada),
                 "Cambios guardados.")


def _render_cuenta(st: Any, fac: pd.DataFrame, pag: pd.DataFrame, nombres: list[str]) -> None:
    todos = list(dict.fromkeys(nombres + [n for n in fac["profesional"] if n] + [n for n in pag["profesional"] if n]))
    if not todos:
        st.info("Todavía no hay profesionales.")
        return
    quien = elegir(st, "Profesional", todos, key="fm_cc_prof")
    pm = por_mes(fac, pag, quien)
    saldo = float(pm["Saldo acumulado"].iloc[-1]) if len(pm) else 0.0
    _tarjetas(st, [("Saldo a cobrarle", pesos(saldo), quien)])
    if pm.empty:
        st.info("Sin facturas ni pagos todavía.")
        return
    st.markdown("##### Por mes")
    _tabla_pesos(st, pm.drop(columns=["_periodo"]),
                 ["Facturado", "Honorarios facturador", "Pagado", "Saldo del mes", "Saldo acumulado"])
    st.markdown("##### Movimientos")
    _tabla_pesos(st, movimientos(fac, pag, quien), ["Debe", "Haber", "Saldo"])
    meses = list(pm["_periodo"])[::-1]
    mes = st.selectbox("Liquidación", ["Todo"] + meses, key="fm_cc_liq",
                       format_func=lambda m: "Todo" if m == "Todo" else nombre_mes_es(m))
    sufijo = "todo" if mes == "Todo" else mes
    st.download_button("Descargar liquidación (Excel)", liquidacion_excel(fac, pag, quien, "" if mes == "Todo" else mes),
                       file_name=f"liquidacion_{quien.replace(' ', '_').replace('.', '')}_{sufijo}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="fm_cc_descarga")


def _render_profesionales(st: Any, almacen: Almacen, prof: pd.DataFrame) -> None:
    vista = pd.DataFrame({"id": prof["id"], "nombre": prof["nombre"], "cuit": prof["cuit"], "matricula": prof["matricula"],
                          "porcentaje": prof["porcentaje"].map(_pct),
                          "porcentaje_desde": pd.to_datetime(prof["porcentaje_desde"], errors="coerce").dt.date,
                          "activo": prof["activo"].map(_activo), "observaciones": prof["observaciones"],
                          "desde_ajustado": prof["desde_ajustado"]})
    cc = st.column_config
    editada = st.data_editor(
        vista, key="fm_prof_editor", hide_index=True, use_container_width=True, num_rows="dynamic",
        column_order=["nombre", "cuit", "matricula", "porcentaje", "porcentaje_desde", "activo", "observaciones"],
        column_config={"nombre": cc.TextColumn("Profesional", required=True), "cuit": cc.TextColumn("CUIT"),
                       "matricula": cc.TextColumn("Matrícula"),
                       "porcentaje": cc.NumberColumn("% facturador", min_value=0.0, max_value=100.0, format="%.2f"),
                       "porcentaje_desde": cc.DateColumn("% desde (facturas)", format="DD/MM/YYYY"),
                       "activo": cc.CheckboxColumn("Activo"), "observaciones": cc.TextColumn("Observaciones")})
    if st.button("Guardar profesionales", type="primary", key="fm_prof_guardar"):
        e = editada.copy()
        e["id"] = [i if _txt(i) else nuevo_id("PR") for i in e.get("id", pd.Series([""] * len(e)))]
        e["porcentaje"] = e["porcentaje"].map(lambda v: f"{_pct(v):g}")
        e["activo"] = e["activo"].map(lambda v: "true" if bool(v) else "false")
        e["porcentaje_desde"] = e["porcentaje_desde"].map(_fecha_iso)
        e = e[e["nombre"].map(_txt) != ""]
        _guardar(st, almacen, TABLA_PROFESIONALES, e, "Profesionales guardados.")
