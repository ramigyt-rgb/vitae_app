"""Facturación VMR / VM: las facturas de ARCA (emitidas y recibidas) de cada empresa.

- Una pestaña por empresa (``arca_vmr`` / ``arca_vm``), con las emitidas y las recibidas (``sentido``).
- Se cargan desde «Mis Comprobantes» de ARCA (Excel o CSV de emitidos o recibidos). Cada comprobante se
  reconoce por sentido + tipo + punto de venta + número (+ CUIT del emisor en las recibidas): subir el mismo
  archivo dos veces no duplica nada. ``origen`` dice de dónde vino (por ahora «Mis Comprobantes»), para sumar
  después una carga automática sin cambiar el modelo.
- El CUIT del archivo queda en cada fila: un archivo de VM nunca entra en VMR ni al revés.
- Control: las emitidas se cruzan con Prácticas (N° de factura) y las recibidas con Cuenta corriente
  (punto de venta y número del comprobante del proveedor).
- Notas de crédito restan. Lo que está en dólares va aparte: nunca se suma con pesos.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from datetime import date, datetime
from typing import Any, Callable

import pandas as pd

EMITIDA = "Emitida"
RECIBIDA = "Recibida"
ORIGEN_MC = "Mis Comprobantes"
TABLAS = {"arca_vmr": "VMR", "arca_vm": "VM"}
OTRA = {"arca_vmr": "arca_vm", "arca_vm": "arca_vmr"}
PRACTICAS = {"arca_vmr": "facturacion_vmr", "arca_vm": "facturacion_vm"}
CUENTA_CORRIENTE = {"arca_vmr": "cuenta_corriente_vmr", "arca_vm": "cuenta_corriente_vm"}
NOMBRE = {"arca_vmr": "Facturación VMR", "arca_vm": "Facturación VM"}

COLUMNAS = ["id", "sentido", "fecha", "tipo_codigo", "tipo", "punto_venta", "numero", "numero_hasta", "cae",
            "cuit", "doc_tipo", "doc_numero", "contraparte", "moneda", "tipo_cambio", "neto_gravado", "no_gravado",
            "exento", "otros_tributos", "iva", "total", "origen", "importado_el", "importado_por"]

TIPOS = {
    1: "Factura A", 2: "Nota de Débito A", 3: "Nota de Crédito A", 4: "Recibo A", 5: "Nota de Venta A",
    6: "Factura B", 7: "Nota de Débito B", 8: "Nota de Crédito B", 9: "Recibo B", 10: "Nota de Venta B",
    11: "Factura C", 12: "Nota de Débito C", 13: "Nota de Crédito C", 15: "Recibo C",
    19: "Factura E", 20: "Nota de Débito E", 21: "Nota de Crédito E",
    51: "Factura M", 52: "Nota de Débito M", 53: "Nota de Crédito M", 54: "Recibo M",
    81: "Tique Factura A", 82: "Tique Factura B", 83: "Tique", 111: "Tique Factura C",
    112: "Tique Nota de Crédito A", 113: "Tique Nota de Crédito B", 114: "Tique Nota de Crédito C",
    201: "Factura de Crédito Electrónica A", 202: "Nota de Débito FCE A", 203: "Nota de Crédito FCE A",
    206: "Factura de Crédito Electrónica B", 207: "Nota de Débito FCE B", 208: "Nota de Crédito FCE B",
    211: "Factura de Crédito Electrónica C", 212: "Nota de Débito FCE C", 213: "Nota de Crédito FCE C",
}
_POR_NOMBRE = {re.sub(r"\s+", " ", v.lower()): k for k, v in TIPOS.items()}


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def _txt(v: Any) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _norm(v: Any) -> str:
    t = unicodedata.normalize("NFKD", _txt(v).lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9%,]+", " ", t)).strip()


def numero(v: Any) -> float:
    """Importe de Mis Comprobantes: número de Excel, «1.234,56», «1234.56» o «-1.234,56»."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    t = _txt(v).replace("$", "").replace("US", "").replace(" ", "")
    if not t:
        return 0.0
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif t.count(".") > 1:
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return 0.0


def _entero(v: Any) -> int:
    d = re.sub(r"\D", "", _txt(v).split(",")[0].split(".")[0] if isinstance(v, str) else _txt(v))
    return int(d) if d else 0


def _fecha(v: Any) -> str:
    if isinstance(v, (datetime, date, pd.Timestamp)):
        return pd.Timestamp(v).strftime("%Y-%m-%d")
    t = _txt(v)
    if not t:
        return ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", t):
        f = pd.to_datetime(t[:10], errors="coerce")
    else:
        f = pd.to_datetime(t, dayfirst=True, errors="coerce")
    if pd.isna(f) and re.fullmatch(r"\d{5}(\.0)?", t):  # número de serie de Excel
        f = pd.Timestamp("1899-12-30") + pd.Timedelta(days=int(float(t)))
    return f.strftime("%Y-%m-%d") if pd.notna(f) else ""


def tipo_de(v: Any) -> tuple[int, str]:
    """«11 - Factura C», «11», «Factura C» → (11, «Factura C»)."""
    t = _txt(v)
    m = re.match(r"\s*(\d{1,3})\b", t)
    if m:
        cod = int(m.group(1))
        return cod, TIPOS.get(cod, re.sub(r"^\s*\d+\s*-\s*", "", t) or f"Tipo {cod}")
    cod = _POR_NOMBRE.get(re.sub(r"\s+", " ", t.lower()), 0)
    return cod, TIPOS.get(cod, t)


def es_credito(tipo: Any) -> bool:
    return "credito" in _norm(tipo) and "factura de credito" not in _norm(tipo)


def letra(tipo: Any) -> str:
    m = re.search(r"\b([ABCEM])\s*$", _txt(tipo))
    return m.group(1) if m else ""


def moneda_de(v: Any) -> str:
    t = _norm(v)
    if t in {"", "$", "pes", "ars", "peso", "pesos"}:
        return "ARS"
    if t.startswith(("dol", "usd", "us", "u s")) or "dolar" in t:
        return "USD"
    return t.upper()[:6] or "ARS"


def cuit_fmt(v: Any) -> str:
    d = re.sub(r"\D", "", _txt(v))
    return f"{d[:2]}-{d[2:10]}-{d[10:]}" if len(d) == 11 else d


def comprobante(f: pd.Series | dict[str, Any]) -> str:
    pv, nro = _entero(f.get("punto_venta")), _entero(f.get("numero"))
    return f"{f.get('tipo', '')} {pv:05d}-{nro:08d}".strip()


def clave(sentido: str, tipo_codigo: Any, pv: Any, nro: Any, doc: Any) -> str:
    d = re.sub(r"\D", "", _txt(doc)) if sentido == RECIBIDA else ""
    return f"{sentido[0]}-{_entero(tipo_codigo)}-{_entero(pv)}-{_entero(nro)}" + (f"-{d}" if d else "")


# ---------------------------------------------------------------------------
# Lectura de «Mis Comprobantes»
# ---------------------------------------------------------------------------
def _filas_archivo(nombre: str, contenido: bytes) -> list[list[Any]]:
    n = nombre.lower()
    if n.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        try:
            ws.reset_dimensions()
        except Exception:
            pass
        return [list(r) for r in ws.iter_rows(values_only=True)]
    if n.endswith(".xls"):
        df = pd.read_excel(io.BytesIO(contenido), header=None, dtype=object)
        return df.where(df.notna(), None).values.tolist()
    for cod in ("utf-8-sig", "latin-1"):
        try:
            texto = contenido.decode(cod)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover
        texto = contenido.decode("utf-8", errors="replace")
    sep = ";" if texto.count(";") >= texto.count(",") else ","
    return [r for r in csv.reader(io.StringIO(texto), delimiter=sep)]


def _columnas(enc: list[str]) -> dict[str, Any]:
    n = [_norm(c) for c in enc]

    def uno(*pruebas: Callable[[str], bool]) -> int | None:
        for prueba in pruebas:
            for i, c in enumerate(n):
                if c and prueba(c):
                    return i
        return None

    col = {
        "fecha": uno(lambda c: c.startswith("fecha")),
        "tipo": uno(lambda c: c.startswith("tipo") and "doc" not in c and "cambio" not in c),
        "pv": uno(lambda c: "punto de venta" in c or c in {"pto vta", "punto venta"}),
        "numero": uno(lambda c: c.startswith("numero desde") or c.startswith("nro desde"),
                      lambda c: c in {"numero", "nro", "numero de comprobante", "nro comprobante"}),
        "hasta": uno(lambda c: c.startswith("numero hasta") or c.startswith("nro hasta")),
        "cae": uno(lambda c: "autorizacion" in c or c in {"cae", "cod autorizacion"}),
        "doc_tipo": uno(lambda c: c.startswith("tipo doc")),
        "doc_nro": uno(lambda c: c.startswith(("nro doc", "numero doc", "nro de doc", "cuit"))),
        "contraparte": uno(lambda c: c.startswith("denominacion")),
        "tc": uno(lambda c: "tipo cambio" in c or "tipo de cambio" in c),
        "moneda": uno(lambda c: c == "moneda" or c.startswith("moneda")),
        "neto": uno(lambda c: c in {"imp neto gravado", "imp neto gravado total", "neto gravado", "total neto gravado",
                                    "imp total neto gravado"}),
        "no_gravado": uno(lambda c: "no gravado" in c),
        "exento": uno(lambda c: "exent" in c),
        "otros": uno(lambda c: "otros tributos" in c),
        "iva": uno(lambda c: c in {"iva", "total iva", "imp iva", "imp total iva"}),
        "total": uno(lambda c: c in {"imp total", "importe total", "total", "imp total comprobante"}),
    }
    # Formato nuevo: neto e IVA por alícuota (se suman si no hay columna de total)
    col["netos"] = [i for i, c in enumerate(n) if ("neto grav" in c) and i != col["neto"]] if col["neto"] is None else []
    col["ivas"] = [i for i, c in enumerate(n) if re.fullmatch(r"(imp )?iva \d+[,.]?\d*%?", c)] if col["iva"] is None else []
    col["receptor"] = any("receptor" in c for c in n)
    col["emisor"] = any("emisor" in c for c in n)
    return col


def leer_mis_comprobantes(nombre: str, contenido: bytes) -> dict[str, Any]:
    """Archivo de Mis Comprobantes → filas normalizadas + sentido y CUIT detectados."""
    filas = _filas_archivo(nombre, contenido)
    titulo = " ".join(_txt(c) for r in filas[:3] for c in r if _txt(c))
    fila_enc = next((i for i, r in enumerate(filas[:15]) if any(_norm(c).startswith("fecha") for c in r)
                     and any(_norm(c) in {"imp total", "importe total", "total"} for c in r)), None)
    if fila_enc is None:
        return {"error": "No encontré los encabezados de Mis Comprobantes (Fecha, Tipo, Punto de Venta, Imp. Total).",
                "filas": pd.DataFrame(columns=COLUMNAS)}
    enc = [_txt(c) for c in filas[fila_enc]]
    col = _columnas(enc)
    if col["tipo"] is None or col["pv"] is None or col["numero"] is None:
        return {"error": "Al archivo le faltan las columnas Tipo, Punto de Venta o Número.",
                "filas": pd.DataFrame(columns=COLUMNAS)}
    tn = _norm(titulo + " " + nombre)
    if "recibid" in tn or (col["emisor"] and not col["receptor"]):
        sentido = RECIBIDA
    elif "emitid" in tn or col["receptor"]:
        sentido = EMITIDA
    else:
        sentido = ""
    m = re.search(r"(\d{2})-?(\d{8})-?(\d)\b", titulo)
    cuit = "".join(m.groups()) if m else ""

    def val(r: list[Any], k: str) -> Any:
        i = col[k]
        return r[i] if i is not None and i < len(r) else None

    salida = []
    for r in filas[fila_enc + 1:]:
        if not r or not any(_txt(c) for c in r):
            continue
        cod, tipo = tipo_de(val(r, "tipo"))
        pv, nro = _entero(val(r, "pv")), _entero(val(r, "numero"))
        if not (cod or tipo) or not nro:
            continue
        neto = numero(val(r, "neto")) if col["neto"] is not None else sum(numero(r[i]) for i in col["netos"] if i < len(r))
        iva = numero(val(r, "iva")) if col["iva"] is not None else sum(numero(r[i]) for i in col["ivas"] if i < len(r))
        signo = -1.0 if es_credito(tipo) else 1.0

        def s(x: float) -> float:
            return round(signo * abs(x), 2)

        doc = re.sub(r"\D", "", _txt(val(r, "doc_nro")))
        salida.append({
            "id": clave(sentido or "?", cod, pv, nro, doc), "sentido": sentido, "fecha": _fecha(val(r, "fecha")),
            "tipo_codigo": str(cod or ""), "tipo": tipo, "punto_venta": str(pv), "numero": str(nro),
            "numero_hasta": str(_entero(val(r, "hasta")) or ""), "cae": _txt(val(r, "cae")), "cuit": cuit,
            "doc_tipo": _txt(val(r, "doc_tipo")), "doc_numero": doc, "contraparte": _txt(val(r, "contraparte")).upper(),
            "moneda": moneda_de(val(r, "moneda")), "tipo_cambio": f"{numero(val(r, 'tc')) or 1:.6g}",
            "neto_gravado": f"{s(neto):.2f}", "no_gravado": f"{s(numero(val(r, 'no_gravado'))):.2f}",
            "exento": f"{s(numero(val(r, 'exento'))):.2f}", "otros_tributos": f"{s(numero(val(r, 'otros'))):.2f}",
            "iva": f"{s(iva):.2f}", "total": f"{s(numero(val(r, 'total'))):.2f}", "origen": ORIGEN_MC,
        })
    df = pd.DataFrame(salida, columns=[c for c in COLUMNAS if c not in ("importado_el", "importado_por")])
    return {"sentido": sentido, "cuit": cuit, "filas": df, "titulo": titulo[:160], "error": ""}


# ---------------------------------------------------------------------------
# Modelo
# ---------------------------------------------------------------------------
def normalizar(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    for c in COLUMNAS:
        if c not in x.columns:
            x[c] = ""
    x = x[COLUMNAS].fillna("").astype(str)
    x = x[x["id"].str.strip() != ""].drop_duplicates("id", keep="last").reset_index(drop=True)
    return x


def preparar(raw: pd.DataFrame | None) -> pd.DataFrame:
    d = normalizar(raw)
    d["_fecha"] = pd.to_datetime(d["fecha"], errors="coerce")
    d["_mes"] = d["_fecha"].dt.strftime("%Y-%m").fillna("")
    for c in ("neto_gravado", "no_gravado", "exento", "otros_tributos", "iva", "total"):
        d[f"_{c}"] = d[c].map(numero).astype(float)
    d["_pv"] = d["punto_venta"].map(_entero)
    d["_nro"] = d["numero"].map(_entero)
    d["_credito"] = d["tipo"].map(es_credito).astype(bool)
    d["_letra"] = d["tipo"].map(letra)
    d["_comprobante"] = [comprobante(f) for f in d.to_dict("records")]
    return d


def unir(actual: pd.DataFrame | None, nuevas: pd.DataFrame, *, usuario: str = "", ahora: str = ""
         ) -> tuple[pd.DataFrame, int, int]:
    """Agrega lo nuevo; lo que ya estaba se actualiza (por si ARCA cambió algo). → (tabla, nuevas, iguales)."""
    a = normalizar(actual)
    n = nuevas.copy()
    for c in COLUMNAS:
        if c not in n.columns:
            n[c] = ""
    n = n[COLUMNAS].fillna("").astype(str).drop_duplicates("id", keep="last")
    sello = ahora or datetime.now().strftime("%Y-%m-%d %H:%M")
    ya = set(a["id"])
    es_nueva = ~n["id"].isin(ya)
    n.loc[es_nueva, "importado_el"] = sello
    n.loc[es_nueva, "importado_por"] = usuario
    if (~es_nueva).any():
        previas = a.set_index("id")
        for c in ("importado_el", "importado_por"):
            n.loc[~es_nueva, c] = n.loc[~es_nueva, "id"].map(previas[c])
    resto = a[~a["id"].isin(set(n["id"]))]
    out = pd.concat([resto, n], ignore_index=True)
    out = out.sort_values(["sentido", "fecha", "punto_venta", "numero"], kind="stable").reset_index(drop=True)
    return out, int(es_nueva.sum()), int((~es_nueva).sum())


def cuit_de(raw: pd.DataFrame | None) -> str:
    d = normalizar(raw)
    c = [x for x in d["cuit"] if x]
    return max(set(c), key=c.count) if c else ""


def validar_cuit(tabla: str, cuit_archivo: str, raw_propia: pd.DataFrame | None, raw_otra: pd.DataFrame | None) -> str:
    """Nunca mezclar VMR con VM: el CUIT del archivo tiene que ser el de esta empresa."""
    if not cuit_archivo:
        return ""
    otra = cuit_de(raw_otra)
    if otra and otra == cuit_archivo:
        return (f"Ese archivo es del CUIT {cuit_fmt(cuit_archivo)}, que es el de {NOMBRE[OTRA[tabla]]}. "
                f"Subilo en {NOMBRE[OTRA[tabla]]}.")
    propia = cuit_de(raw_propia)
    if propia and propia != cuit_archivo:
        return (f"Ese archivo es del CUIT {cuit_fmt(cuit_archivo)} y en {NOMBRE[tabla]} están las facturas del "
                f"CUIT {cuit_fmt(propia)}.")
    return ""


def resumen_mes(d: pd.DataFrame) -> pd.DataFrame:
    """Mes a mes: cantidad y total de emitidas y recibidas, en pesos (lo que está en dólares, aparte)."""
    if d.empty:
        return pd.DataFrame(columns=["Mes", "Emitidas", "Total emitido", "Recibidas", "Total recibido",
                                     "Emitido US$", "Recibido US$"])
    filas = []
    for mes, g in d[d["_mes"] != ""].groupby("_mes"):
        e, r = g[g["sentido"] == EMITIDA], g[g["sentido"] == RECIBIDA]
        filas.append({"Mes": mes,
                      "Emitidas": int(len(e)), "Total emitido": round(float(e.loc[e["moneda"] == "ARS", "_total"].sum()), 2),
                      "Recibidas": int(len(r)), "Total recibido": round(float(r.loc[r["moneda"] == "ARS", "_total"].sum()), 2),
                      "Emitido US$": round(float(e.loc[e["moneda"] == "USD", "_total"].sum()), 2),
                      "Recibido US$": round(float(r.loc[r["moneda"] == "USD", "_total"].sum()), 2)})
    return pd.DataFrame(filas).sort_values("Mes", ascending=False).reset_index(drop=True)


def por_contraparte(x: pd.DataFrame, moneda: str = "ARS", n: int = 15) -> pd.DataFrame:
    y = x[x["moneda"] == moneda]
    if y.empty:
        return pd.DataFrame(columns=["Nombre", "CUIT", "Comprobantes", "Total"])
    g = y.groupby(["contraparte", "doc_numero"], dropna=False).agg(Comprobantes=("id", "count"), Total=("_total", "sum"))
    g = g.reset_index().rename(columns={"contraparte": "Nombre", "doc_numero": "CUIT"})
    g["CUIT"] = g["CUIT"].map(cuit_fmt)
    return g.sort_values("Total", ascending=False).head(n).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Cruces
# ---------------------------------------------------------------------------
_NUM = re.compile(r"(\d{1,5})\s*[-–/ ]\s*(\d{1,8})")


def numero_partes(texto: Any) -> tuple[int, int]:
    """«00003-00001234», «FAC A 0008-18577», «3-1234» → (pv, número); «1234» → (0, 1234)."""
    t = _txt(texto)
    m = _NUM.search(t)
    if m:
        return int(m.group(1)), int(m.group(2))
    d = re.sub(r"\D", "", t)
    return (0, int(d)) if d and len(d) <= 8 else ((int(d[:-8]), int(d[-8:])) if len(d) > 8 else (0, 0))


def _letra_cc(texto: Any) -> str:
    m = re.search(r"\b(?:FAC|FC|FA|FACTURA|ND|NC|N/C|N/D)?\s*\b([ABCM])\b", _txt(texto).upper())
    return m.group(1) if m else ""


def cruce_practicas(d: pd.DataFrame, raw_practicas: pd.DataFrame | None) -> dict[str, pd.DataFrame]:
    """Emitidas de ARCA ↔ Prácticas (por N° de factura, sin notas de crédito)."""
    vacio = {"sin_arca": pd.DataFrame(), "sin_practica": pd.DataFrame(), "importe": pd.DataFrame(), "desde": None,
             "hasta": None}
    em = d[(d["sentido"] == EMITIDA) & ~d["_credito"]]
    if em.empty or not isinstance(raw_practicas, pd.DataFrame) or raw_practicas.empty:
        return vacio
    from vitae.modulos import facturacion as fx

    p, _ = fx._prepare_facturacion(raw_practicas)
    anul = p["_estado_norm"].astype(str).str.contains("anulad", na=False)
    p = p[~anul & p["_numero_factura"].astype(str).str.strip().ne("")].copy()
    partes = p["_numero_factura"].map(numero_partes)
    p["_pv"], p["_nro"] = [a for a, _ in partes], [b for _, b in partes]
    p = p[p["_nro"] > 0]
    desde, hasta = em["_fecha"].min(), em["_fecha"].max()
    claves_arca = {(a, b) for a, b in zip(em["_pv"], em["_nro"])}
    nros_arca = em["_nro"].value_counts()

    def en_arca(pv: int, nro: int) -> bool:
        return (pv, nro) in claves_arca if pv else bool(nros_arca.get(nro, 0))

    fecha_p = p["_fecha_factura"].combine_first(p["_fecha_base"])
    dentro = fecha_p.between(desde, hasta + pd.Timedelta(days=1)) | fecha_p.isna()
    sin = p[dentro & ~pd.Series([en_arca(a, b) for a, b in zip(p["_pv"], p["_nro"])], index=p.index)]
    sin_arca = pd.DataFrame({"Fecha factura": fecha_p[sin.index].dt.strftime("%d/%m/%Y"), "N° en Prácticas": sin["_numero_factura"],
                             "Paciente": sin["_paciente"], "Obra social": sin["_obra_social"],
                             "Importe": sin["_monto"].round(2)}).reset_index(drop=True)
    claves_p = {(a, b) for a, b in zip(p["_pv"], p["_nro"]) if a}
    nros_p = set(p.loc[p["_pv"] == 0, "_nro"])
    tiene = pd.Series([(a, b) in claves_p or b in nros_p for a, b in zip(em["_pv"], em["_nro"])], index=em.index)
    sp = em[~tiene]
    sin_practica = pd.DataFrame({"Fecha": sp["_fecha"].dt.strftime("%d/%m/%Y"), "Comprobante": sp["_comprobante"],
                                 "Receptor": sp["contraparte"], "Moneda": sp["moneda"],
                                 "Total": sp["_total"].round(2)}).reset_index(drop=True)
    # Importe: suma de las prácticas con ese número contra el total de la factura (sólo pesos)
    pe = p.copy()
    pe["_k"] = [(a, b) if a else (None, b) for a, b in zip(pe["_pv"], pe["_nro"])]
    filas = []
    for _, f in em[tiene & (em["moneda"] == "ARS")].iterrows():
        sel = pe[pe["_k"].map(lambda k, f=f: k == (f["_pv"], f["_nro"]) or (k[0] is None and k[1] == f["_nro"]))]
        suma = round(float(sel["_monto"].sum()), 2)
        if suma > 0 and abs(suma - f["_total"]) > 1:
            filas.append({"Comprobante": f["_comprobante"], "Receptor": f["contraparte"], "Total ARCA": round(f["_total"], 2),
                          "Suma en Prácticas": suma, "Diferencia": round(f["_total"] - suma, 2), "Prácticas": int(len(sel))})
    return {"sin_arca": sin_arca, "sin_practica": sin_practica, "importe": pd.DataFrame(filas), "desde": desde,
            "hasta": hasta}


def cruce_cuenta_corriente(d: pd.DataFrame, raw_cc: pd.DataFrame | None) -> dict[str, pd.DataFrame]:
    """Recibidas de ARCA ↔ Cuenta corriente (punto de venta y número del comprobante del proveedor)."""
    vacio = {"sin_cc": pd.DataFrame(), "sin_arca": pd.DataFrame(), "desde": None, "hasta": None}
    re_ = d[(d["sentido"] == RECIBIDA) & ~d["_credito"]]
    if re_.empty:
        return vacio
    from vitae.modulos import cuenta_corriente as cc

    c = cc.normalizar(raw_cc)
    c = c[c["tipo"].ne("A cobrar")].copy()
    partes = c["comprobante"].map(numero_partes)
    c["_pv"], c["_nro"] = [a for a, _ in partes], [b for _, b in partes]
    c["_letra"] = c["comprobante"].map(_letra_cc)
    claves_cc = {(a, b) for a, b in zip(c["_pv"], c["_nro"]) if b}
    tiene = pd.Series([(a, b) in claves_cc for a, b in zip(re_["_pv"], re_["_nro"])], index=re_.index)
    s = re_[~tiene]
    sin_cc = pd.DataFrame({"Fecha": s["_fecha"].dt.strftime("%d/%m/%Y"), "Comprobante": s["_comprobante"],
                           "Proveedor": s["contraparte"], "CUIT": s["doc_numero"].map(cuit_fmt), "Moneda": s["moneda"],
                           "Total": s["_total"].round(2)}).reset_index(drop=True)
    desde, hasta = re_["_fecha"].min(), re_["_fecha"].max()
    claves_arca = {(a, b) for a, b in zip(re_["_pv"], re_["_nro"])}
    dentro = c["_fecha"].between(desde, hasta + pd.Timedelta(days=1))
    falta = c[dentro & (c["_nro"] > 0) & ~pd.Series([(a, b) in claves_arca for a, b in zip(c["_pv"], c["_nro"])],
                                                     index=c.index)]
    sin_arca = pd.DataFrame({"Fecha": falta["_fecha"].dt.strftime("%d/%m/%Y"), "Proveedor": falta["proveedor"],
                             "Comprobante": falta["comprobante"], "Moneda": falta["moneda"],
                             "Monto": falta["monto"].round(2)}).reset_index(drop=True)
    return {"sin_cc": sin_cc, "sin_arca": sin_arca, "desde": desde, "hasta": hasta}


def excel(d: pd.DataFrame, nombre: str) -> bytes:
    buf = io.BytesIO()
    cols = {"fecha": "Fecha", "tipo": "Tipo", "punto_venta": "Punto de venta", "numero": "Número", "cae": "CAE",
            "doc_numero": "CUIT / Doc.", "contraparte": "Nombre", "moneda": "Moneda", "tipo_cambio": "Tipo de cambio",
            "_neto_gravado": "Neto gravado", "_no_gravado": "No gravado", "_exento": "Exento",
            "_otros_tributos": "Otros tributos", "_iva": "IVA", "_total": "Total"}
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for sentido, hoja in ((EMITIDA, "Emitidas"), (RECIBIDA, "Recibidas")):
            x = d[d["sentido"] == sentido]
            x[list(cols)].rename(columns=cols).to_excel(w, sheet_name=hoja, index=False)
        resumen_mes(d).to_excel(w, sheet_name="Por mes", index=False)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
SECCIONES = ["Resumen", "Emitidas", "Recibidas", "Control", "Importar"]


def _pesos(v: float, moneda: str = "ARS") -> str:
    s = f"{abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if v < 0 else ''}{'US$' if moneda == 'USD' else '$'} {s}"


def _mes_txt(m: str) -> str:
    try:
        from vitae.modulos.pagos_pendientes import nombre_mes

        return nombre_mes(m)
    except Exception:  # pragma: no cover
        return m


def _kpis(st: Any, items: list[tuple[str, str, str]]) -> None:
    try:
        from vitae.core.ui import tarjetas_kpi

        tarjetas_kpi([(a, b, c, "#8C2853") for a, b, c in items])
    except Exception:  # pragma: no cover
        for col, (a, b, c) in zip(st.columns(len(items)), items):
            col.metric(a, b, c)


def _lista(st: Any, d: pd.DataFrame, sentido: str, k: str, tabla: str) -> None:
    x = d[d["sentido"] == sentido]
    if x.empty:
        st.info("Todavía no hay facturas " + ("emitidas" if sentido == EMITIDA else "recibidas") + ". Cargalas en «Importar».")
        return
    meses = sorted({m for m in x["_mes"] if m}, reverse=True)
    c1, c2, c3 = st.columns([1.1, 1.3, 1.6])
    mes = c1.selectbox("Mes", ["Todos", *meses], key=f"{k}_mes", format_func=lambda m: "Todos los meses" if m == "Todos" else _mes_txt(m))
    tipos = sorted(set(x["tipo"]))
    tipo = c2.selectbox("Tipo", ["Todos", *tipos], key=f"{k}_tipo")
    buscar = c3.text_input("Buscar", key=f"{k}_buscar", placeholder="Nombre, CUIT, número…")
    if mes != "Todos":
        x = x[x["_mes"] == mes]
    if tipo != "Todos":
        x = x[x["tipo"] == tipo]
    if buscar.strip():
        b = _norm(buscar)
        x = x[[b in _norm(f"{a} {c} {n}") for a, c, n in zip(x["contraparte"], x["doc_numero"], x["_comprobante"])]]
    x = x.sort_values(["_fecha", "_pv", "_nro"], ascending=False)
    quien = "Receptor" if sentido == EMITIDA else "Emisor"
    for mon in ("ARS", "USD"):
        y = x[x["moneda"] == mon]
        if y.empty:
            continue
        st.markdown(f"**{len(y)} comprobantes · {_pesos(float(y['_total'].sum()), mon)}**"
                    + (f" · IVA {_pesos(float(y['_iva'].sum()), mon)}" if float(y["_iva"].abs().sum()) else "")
                    + (" · en dólares" if mon == "USD" else ""))
        st.dataframe(pd.DataFrame({
            "Fecha": y["_fecha"].dt.strftime("%d/%m/%Y"), "Comprobante": y["_comprobante"], quien: y["contraparte"],
            "CUIT / Doc.": y["doc_numero"].map(cuit_fmt), "Neto gravado": y["_neto_gravado"], "IVA": y["_iva"],
            "Total": y["_total"], "CAE": y["cae"]}), hide_index=True, use_container_width=True,
            column_config={c: st.column_config.NumberColumn(c, format="localized") for c in ("Neto gravado", "IVA", "Total")})
    if x.empty:
        st.info("No hay comprobantes con esos filtros.")


def render(st: Any, *, tabla: str, leer: Callable[[str], pd.DataFrame], guardar: Callable[[str, pd.DataFrame], Any],
           usuario: str = "", hoy: date | None = None) -> None:
    hoy = hoy or date.today()
    k = f"ar_{tabla}"
    aviso = st.session_state.pop(f"{k}_aviso", None)
    if aviso:
        st.success(aviso)

    def _leer(t: str) -> pd.DataFrame | None:
        try:
            return leer(t)
        except Exception:
            return None

    raw = _leer(tabla)
    d = preparar(raw)
    mes = hoy.strftime("%Y-%m")
    dm = d[d["_mes"] == mes]
    e, r = dm[(dm["sentido"] == EMITIDA) & (dm["moneda"] == "ARS")], dm[(dm["sentido"] == RECIBIDA) & (dm["moneda"] == "ARS")]
    ultima = d["_fecha"].max()
    cuit = cuit_de(raw)
    _kpis(st, [
        (f"Emitidas · {_mes_txt(mes)}", _pesos(float(e["_total"].sum())), f"{len(e)} comprobantes"),
        (f"Recibidas · {_mes_txt(mes)}", _pesos(float(r["_total"].sum())), f"{len(r)} comprobantes"),
        ("Último comprobante", ultima.strftime("%d/%m/%Y") if pd.notna(ultima) else "—",
         f"CUIT {cuit_fmt(cuit)}" if cuit else "Sin cargar"),
    ])
    seccion = st.segmented_control("Sección", SECCIONES, default=SECCIONES[0], key=f"{k}_seccion",
                                   label_visibility="collapsed") or SECCIONES[0]

    if seccion == "Resumen":
        if d.empty:
            st.info("Todavía no hay facturas. Cargá el Excel de Mis Comprobantes en «Importar».")
            return
        rm = resumen_mes(d)
        st.dataframe(rm.assign(Mes=rm["Mes"].map(_mes_txt)), hide_index=True, use_container_width=True,
                     column_config={c: st.column_config.NumberColumn(c, format="localized")
                                    for c in ("Total emitido", "Total recibido", "Emitido US$", "Recibido US$")})
        try:
            import plotly.graph_objects as go

            g = rm.sort_values("Mes").tail(12)
            fig = go.Figure([go.Bar(name="Emitido", x=g["Mes"].map(_mes_txt), y=g["Total emitido"], marker_color="#8C2853"),
                             go.Bar(name="Recibido", x=g["Mes"].map(_mes_txt), y=g["Total recibido"], marker_color="#C58A32")])
            fig.update_layout(barmode="group", height=320, margin=dict(l=10, r=10, t=10, b=10),
                              legend=dict(orientation="h", y=1.1))
            st.plotly_chart(fig, use_container_width=True)
        except Exception:
            pass
        meses = sorted({m for m in d["_mes"] if m}, reverse=True)
        per = st.selectbox("Período", ["Todo", *meses], key=f"{k}_res_mes",
                           format_func=lambda m: "Todo lo cargado" if m == "Todo" else _mes_txt(m))
        x = d if per == "Todo" else d[d["_mes"] == per]
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**A quién se factura**")
            st.dataframe(por_contraparte(x[x["sentido"] == EMITIDA]), hide_index=True, use_container_width=True,
                         column_config={"Total": st.column_config.NumberColumn("Total", format="localized")})
        with c2:
            st.markdown("**Proveedores**")
            st.dataframe(por_contraparte(x[x["sentido"] == RECIBIDA]), hide_index=True, use_container_width=True,
                         column_config={"Total": st.column_config.NumberColumn("Total", format="localized")})
        st.download_button("Descargar Excel", data=excel(d, NOMBRE[tabla]), file_name=f"{tabla}_{hoy:%Y-%m-%d}.xlsx",
                           icon=":material/download:", key=f"{k}_xls",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        return

    if seccion in ("Emitidas", "Recibidas"):
        _lista(st, d, EMITIDA if seccion == "Emitidas" else RECIBIDA, f"{k}_{seccion[:3].lower()}", tabla)
        return

    if seccion == "Control":
        if d.empty:
            st.info("Todavía no hay facturas para controlar.")
            return
        cp = cruce_practicas(d, _leer(PRACTICAS[tabla]))
        empresa = TABLAS[tabla]
        st.markdown(f"#### Emitidas ↔ Prácticas {empresa}")
        if cp["desde"] is None:
            st.info("Faltan facturas emitidas o registros en Prácticas para cruzar.")
        else:
            st.caption(f"Emitidas cargadas del {cp['desde']:%d/%m/%Y} al {cp['hasta']:%d/%m/%Y}.")
            _kpis(st, [("Prácticas con N° que no está en ARCA", str(len(cp["sin_arca"])), ""),
                       ("Facturas de ARCA sin práctica", str(len(cp["sin_practica"])), ""),
                       ("Importe distinto", str(len(cp["importe"])), "")])
            for t_, df_ in (("Prácticas con N° de factura que no está en ARCA", cp["sin_arca"]),
                            ("Facturas emitidas en ARCA que no tienen práctica", cp["sin_practica"]),
                            ("Importe distinto entre ARCA y Prácticas", cp["importe"])):
                if len(df_):
                    with st.expander(f"{t_} ({len(df_)})"):
                        st.dataframe(df_, hide_index=True, use_container_width=True)
        cr = cruce_cuenta_corriente(d, _leer(CUENTA_CORRIENTE[tabla]))
        st.markdown(f"#### Recibidas ↔ Cuenta Corriente {empresa}")
        if cr["desde"] is None:
            st.info("Faltan facturas recibidas para cruzar.")
        else:
            st.caption(f"Recibidas cargadas del {cr['desde']:%d/%m/%Y} al {cr['hasta']:%d/%m/%Y}.")
            _kpis(st, [("Recibidas que no están en Cuenta corriente", str(len(cr["sin_cc"])), ""),
                       ("En Cuenta corriente y no en ARCA", str(len(cr["sin_arca"])), "")])
            for t_, df_ in (("Facturas recibidas en ARCA que no están en Cuenta corriente", cr["sin_cc"]),
                            ("Facturas de Cuenta corriente que no aparecen en ARCA", cr["sin_arca"])):
                if len(df_):
                    with st.expander(f"{t_} ({len(df_)})"):
                        st.dataframe(df_, hide_index=True, use_container_width=True)
        return

    # ---- Importar ----------------------------------------------------------
    archivos = st.file_uploader("Mis Comprobantes (emitidos o recibidos)", type=["xlsx", "xls", "csv"],
                                accept_multiple_files=True, key=f"{k}_archivos")
    if not archivos:
        return
    otra = _leer(OTRA[tabla])
    lotes, errores = [], []
    for a in archivos:
        nombre = getattr(a, "name", "archivo")
        try:
            res = leer_mis_comprobantes(nombre, a.getvalue())
        except Exception as exc:
            errores.append(f"«{nombre}»: no lo pude leer ({type(exc).__name__}).")
            continue
        if res.get("error"):
            errores.append(f"«{nombre}»: {res['error']}")
            continue
        err_c = validar_cuit(tabla, res["cuit"], raw, otra)
        if err_c:
            errores.append(f"«{nombre}»: {err_c}")
            continue
        sentido = res["sentido"]
        if not sentido:
            sentido = st.radio(f"«{nombre}»: ¿son emitidas o recibidas?", [EMITIDA, RECIBIDA], horizontal=True,
                               key=f"{k}_sent_{nombre}")
            f_ = res["filas"].copy()
            f_["sentido"] = sentido
            f_["id"] = [clave(sentido, t_, p_, n_, d_) for t_, p_, n_, d_ in
                        zip(f_["tipo_codigo"], f_["punto_venta"], f_["numero"], f_["doc_numero"])]
            res["filas"] = f_
        lotes.append((nombre, sentido, res))
    for e_ in errores:
        st.error(e_)
    if not lotes:
        return
    nuevas = pd.concat([r_["filas"] for _, _, r_ in lotes], ignore_index=True)
    union, n_nuevas, n_iguales = unir(raw, nuevas, usuario=usuario)
    for nombre, sentido, r_ in lotes:
        f_ = preparar(r_["filas"])
        st.caption(f"«{nombre}»: {len(f_)} {sentido.lower()}s"
                   + (f" del {f_['_fecha'].min():%d/%m/%Y} al {f_['_fecha'].max():%d/%m/%Y}" if f_["_fecha"].notna().any() else "")
                   + (f" · CUIT {cuit_fmt(r_['cuit'])}" if r_["cuit"] else ""))
    _kpis(st, [("Nuevas", str(n_nuevas), "se agregan"), ("Ya estaban", str(n_iguales), "se actualizan")])
    with st.expander("Ver lo que leí"):
        v = preparar(nuevas)
        st.dataframe(pd.DataFrame({"Sentido": v["sentido"], "Fecha": v["_fecha"].dt.strftime("%d/%m/%Y"),
                                   "Comprobante": v["_comprobante"], "Nombre": v["contraparte"], "Moneda": v["moneda"],
                                   "Total": v["_total"]}), hide_index=True, use_container_width=True)
    if st.button("Guardar", type="primary", icon=":material/save:", key=f"{k}_guardar"):
        try:
            guardar(tabla, union)
        except Exception as exc:
            st.error(f"No se pudo guardar: {exc}" if isinstance(exc, PermissionError)
                     else f"No se pudo guardar ({type(exc).__name__}). Probá de nuevo.")
            return
        st.session_state[f"{k}_aviso"] = f"Guardado: {n_nuevas} comprobantes nuevos, {n_iguales} ya estaban."
        st.rerun()
