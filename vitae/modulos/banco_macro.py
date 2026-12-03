"""Banco Macro VMR: el extracto del banco manda.

- **Lectura** del Excel que emite el Macro («Últimos Movimientos», JasperReports .xls; también .xlsx/.csv con el
  mismo encabezado): cuenta, moneda, empresa (CUIT), y cada movimiento con fecha, N° de referencia, causal,
  concepto, importe (con signo) y saldo. Viene del más nuevo al más viejo; se guarda en orden.
- **Pestaña** ``banco_macro_vmr`` (formato de ``caja.py``): cada movimiento del extracto es una fila con
  ``fuente = Extracto`` y su clave (fecha, referencia, causal, concepto, importe, saldo): reimportar no duplica. Se
  pueden importar extractos más nuevos o más viejos en cualquier orden: cada importación reordena (``banco_orden``) y
  vuelve a armar el SALDO INICIAL (el saldo antes del movimiento más viejo) y, si entre dos extractos faltan
  movimientos, una fila «MOVIMIENTOS SIN IMPORTAR» por la diferencia (se va sola al importar ese período). Así la
  suma de la pestaña siempre da el saldo del banco. Cuando hay extracto,
  ``caja.preparar`` cuenta **sólo** las filas del extracto: el saldo de la app = el del banco (Panel y Evolución
  también).
- **Lo que anota la app** en la pestaña (pagos a proveedores por banco, cobros de medicamentos, crio aceptados…)
  queda como **previsto**: se concilia solo con el movimiento del extracto del mismo sentido e importe en fecha
  cercana (o a mano); lo que no aparece queda «pendiente de ver en el banco».
- **Rubros** por causal y concepto (impuestos Ley 25.413, IIBB SIRCREB, IVA, comisiones, intereses, ARCA, cobros
  de obras sociales, entre cuentas propias, transferencias, cheques, préstamos, tarjeta, embargos). El IVA de una
  comisión va con su comisión (mismo N° de referencia y causal).
- **Cobros de obras sociales** («TEF DATANET PR <nombre> <CUIT>»): se asocian con facturas de Prácticas VMR
  (``banco_macro_cobros``); ver ``asociar_cobro``.
"""
from __future__ import annotations

import io
import json
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable

import pandas as pd

TABLA = "banco_macro_vmr"
TABLA_COBROS = "banco_macro_cobros"
EXTRACTO = "Extracto"
ANTERIOR = "Anterior"  # lo cargado a mano antes de que mande el extracto: sigue contando (Banco Galicia VM)
COL_FUENTE, COL_CLAVE = "fuente", "banco_clave"
EXTRAS = ["fuente", "banco_clave", "banco_ref", "causal", "saldo_banco", "rubro_banco", "cuit", "cuenta_banco",
          "conciliado_con", "importado_el", "importado_por", "banco_orden"]
INICIAL, HUECO = "INICIAL|", "HUECO|"  # filas que arma la app (no vienen del banco)
CONCEPTO_HUECO = "MOVIMIENTOS SIN IMPORTAR"
COLS_COBROS = ["id", "banco_clave", "fecha", "importe", "obra_social", "cuit", "facturas", "cobrado", "diferencia",
               "estado", "previo", "usuario", "creado_el", "anulado_por", "anulado_el"]
ASOCIADO, REVISADO, ANULADO = "Asociado", "Revisado sin facturas", "Anulado"

# Rubros
R_LEY = "Impuesto débitos y créditos"
R_IIBB = "IIBB (SIRCREB)"
R_IVA = "IVA"
R_COMISION = "Comisiones y mantenimiento"
R_INTERES = "Intereses por descubierto"
R_ARCA = "ARCA / AFIP"
R_OS = "Cobro obra social"
R_PROPIA = "Entre cuentas propias"
R_TR_IN = "Transferencia recibida"
R_TR_OUT = "Transferencia enviada"
R_CHEQUE = "Cheques"
R_PRESTAMO = "Préstamos"
R_TARJETA = "Tarjeta de crédito"
R_EMBARGO = "Embargos"
R_OTRO = "Otros"
# Banco Galicia VM (dic-2026)
R_PROVEEDOR = "Pago a proveedor"
R_SUELDOS = "Sueldos"
R_SERVICIOS = "Servicios (luz, débitos)"
R_DGR = "DGR Salta"
R_CMS = "Liquidación Círculo Médico"
R_VMR = "Vitae Medicina Reproductiva"  # otra empresa: ni ingreso ni gasto de VM (Ramiro: «VMR es aparte de VM»)
COSTO_BANCARIO = [R_LEY, R_IIBB, R_IVA, R_COMISION, R_INTERES]
NO_OPERATIVOS = [R_PROPIA, R_VMR]


def _txt(v: Any) -> str:
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    s = str(v).strip()
    return "" if s.lower() in {"nan", "none", "nat", "<na>"} else s


def _norm(v: Any) -> str:
    t = unicodedata.normalize("NFKD", _txt(v).lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def numero(v: Any) -> float:
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return 0.0 if v != v else float(v)
    t = _txt(v).replace("$", "").replace(" ", "")
    if not t:
        return 0.0
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()")
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif t.count(".") > 1:
        t = t.replace(".", "")
    try:
        x = float(t)
    except ValueError:
        return 0.0
    return -x if neg else x


def pesos(v: float) -> str:
    v = round(float(v), 2)
    s = f"{abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if v < 0 else ''}$ {s}"


def _fecha(v: Any) -> pd.Timestamp:
    if isinstance(v, (int, float)) and not isinstance(v, bool) and 20000 < float(v) < 80000:
        return pd.Timestamp("1899-12-30") + pd.Timedelta(days=int(v))
    if isinstance(v, (datetime, date, pd.Timestamp)):
        return pd.Timestamp(v).normalize()
    t = _txt(v)
    if not t:
        return pd.NaT
    if re.match(r"^\d{4}-\d{2}-\d{2}", t):
        return pd.to_datetime(t[:10], errors="coerce")
    return pd.to_datetime(t, dayfirst=True, errors="coerce")


# ---------------------------------------------------------------------------
# Lectura del extracto
# ---------------------------------------------------------------------------
_LINEA_PDF = re.compile(r"^(\d{2}/\d{2}/\d{4}) (\S+) (\d+) (.*?) ?\$ ?(-?[\d.]+,\d{2}) \$ ?(-?[\d.]+,\d{2})\s*$")


def _filas_pdf(contenido: bytes) -> list[list[Any]]:
    """PDF «Últimos Movimientos» del Macro (lo único que da para meses anteriores) → las mismas filas que el Excel.
    Los renglones que van con otro (IVA de una comisión) vienen con espacios de más antes del concepto."""
    from pypdf import PdfReader

    lector = PdfReader(io.BytesIO(contenido))
    lineas = [ln for pag in lector.pages for ln in (pag.extract_text() or "").splitlines()]
    texto = "\n".join(lineas)
    filas: list[list[Any]] = []
    tipo = next((ln.strip() for ln in lineas if _norm(ln) in ("cuenta corriente", "caja de ahorro")), "")
    cuenta = re.search(r"(?m)^\s*(\d{12,20})\s*$", texto)
    moneda = re.search(r"(?m)^\s*(PESOS|DOLARES|DÓLARES)\s*$", texto, flags=re.I)
    filas += [["Tipo", tipo], ["Número", cuenta.group(1) if cuenta else ""], ["Moneda", moneda.group(1) if moneda else ""],
              ["Fecha", "Nro. de Referencia", "Causal", "Concepto", "Importe", "Saldo"]]
    for ln in lineas:
        r = _LINEA_PDF.match(ln.rstrip())
        if r:
            filas.append([r.group(1), r.group(2), r.group(3), r.group(4).rstrip(), r.group(5), r.group(6)])
    for ln in lineas:
        t = ln.strip()
        if t.lower().startswith("fecha de descarga") or t.lower().startswith("empresa:"):
            filas.append([re.sub(r"\s+\d+ de \d+$", "", t)])
    return filas


def _filas(nombre: str, contenido: bytes) -> list[list[Any]]:
    n = nombre.lower()
    if n.endswith(".pdf") or contenido[:5] == b"%PDF-":
        return _filas_pdf(contenido)
    if n.endswith(".csv") or n.endswith(".txt"):
        texto = contenido.decode("utf-8", errors="ignore") if b"\xef\xbb\xbf" in contenido[:3] or True else ""
        sep = ";" if texto.count(";") > texto.count(",") else ","
        return [l_.split(sep) for l_ in texto.splitlines()]
    if contenido[:4] == b"PK\x03\x04":  # xlsx
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        try:
            ws.reset_dimensions()
        except Exception:
            pass
        return [list(r) for r in ws.iter_rows(values_only=True)]
    import xlrd

    libro = xlrd.open_workbook(file_contents=contenido)
    sh = libro.sheet_by_index(0)
    filas = []
    for r in range(sh.nrows):
        fila = []
        for c in range(sh.ncols):
            v = sh.cell_value(r, c)
            if sh.cell_type(r, c) == xlrd.XL_CELL_DATE:
                v = xlrd.xldate_as_datetime(v, libro.datemode)
            fila.append(v)
        filas.append(fila)
    return filas


def leer_extracto(nombre: str, contenido: bytes) -> dict[str, Any]:
    """→ {cuenta, tipo, moneda, empresa, cuit_empresa, descarga, movimientos (DataFrame en orden cronológico),
    error}."""
    out: dict[str, Any] = {"cuenta": "", "tipo": "", "moneda": "", "empresa": "", "cuit_empresa": "", "descarga": "",
                           "movimientos": pd.DataFrame(), "error": ""}
    try:
        filas = _filas(nombre, contenido)
    except Exception as exc:
        out["error"] = f"No pude abrir el archivo ({type(exc).__name__})."
        return out
    enc, cols = None, {}
    for i, f in enumerate(filas):
        textos = [_norm(v) for v in f]
        par = [t for t in textos if t]
        if not par:
            continue
        rotulo = par[0]
        valor = next((_txt(v) for v in f[1:] if _txt(v)), "")
        if rotulo in ("tipo", "numero", "moneda") and valor and enc is None:
            out[{"tipo": "tipo", "numero": "cuenta", "moneda": "moneda"}[rotulo]] = valor
        if "fecha" in textos and "importe" in textos and "saldo" in textos and enc is None:
            enc = i
            for j, t in enumerate(textos):
                for k, nom in (("fecha", "fecha"), ("referencia", "nro de referencia"), ("causal", "causal"),
                               ("concepto", "concepto"), ("importe", "importe"), ("saldo", "saldo")):
                    if t == nom or (k == "referencia" and "referencia" in t):
                        cols.setdefault(k, j)
        t0 = _txt(f[0]) if f else ""
        if t0.lower().startswith("fecha de descarga"):
            out["descarga"] = t0.split(":", 1)[1].strip() if ":" in t0 else t0
        if t0.lower().startswith("empresa"):
            m = re.search(r"(\d{11})\s*-\s*(.+)$", t0)
            if m:
                out["cuit_empresa"], out["empresa"] = m.group(1), m.group(2).strip()
    if enc is None or not {"fecha", "importe", "saldo", "concepto"} <= set(cols):
        out["error"] = "No encontré la tabla de movimientos (Fecha, Concepto, Importe, Saldo)."
        return out
    movs = []
    for f in filas[enc + 1:]:
        def val(k: str) -> Any:
            j = cols.get(k)
            return f[j] if j is not None and j < len(f) else ""
        fe = _fecha(val("fecha"))
        if pd.isna(fe):
            continue
        conc_crudo = "" if val("concepto") is None else str(val("concepto"))
        movs.append({"fecha": fe, "referencia": _txt(val("referencia")).split(".")[0],
                     "causal": _txt(val("causal")).split(".")[0], "concepto": conc_crudo.rstrip(),
                     "importe": round(numero(val("importe")), 2), "saldo": round(numero(val("saldo")), 2)})
    if not movs:
        out["error"] = "El archivo no tiene movimientos."
        return out
    m = pd.DataFrame(movs).iloc[::-1].reset_index(drop=True)  # el banco lo da del más nuevo al más viejo
    if len(m) > 1 and m["fecha"].iloc[0] > m["fecha"].iloc[-1]:  # ya venía en orden cronológico
        m = m.iloc[::-1].reset_index(drop=True)
    m["hijo"] = m["concepto"].str.startswith(" ")
    m["concepto"] = m["concepto"].str.strip()
    m["rubro"] = rubros(m, out["cuit_empresa"])
    m["cuit"] = m["concepto"].map(cuit_de)
    m["clave"] = [clave(r) for r in m.to_dict("records")]
    out["movimientos"] = m
    return out


def cuit_de(concepto: Any) -> str:
    m = re.search(r"(?<!\d)(\d{11})(?!\d)", _txt(concepto))
    return m.group(1) if m else ""


def clave(r: dict[str, Any]) -> str:
    f = r["fecha"].strftime("%Y-%m-%d") if isinstance(r["fecha"], pd.Timestamp) else _txt(r["fecha"])[:10]
    return f"{f}|{r['referencia']}|{r['causal']}|{_norm(r['concepto'])}|{float(r['importe']):.2f}|{float(r['saldo']):.2f}"


def rubro_de(causal: Any, concepto: Any, importe: float, cuit_empresa: str = "") -> str:
    c, t = _txt(causal), _norm(concepto)
    if "25413" in t or c in ("1684", "1685"):
        return R_LEY
    if "sircreb" in t or "iibb" in t or c == "4337":
        return R_IIBB
    if t.startswith("debito fiscal iva") or t.startswith("iva "):
        return R_IVA
    if "inter" in t and "adel" in t or c == "4":
        return R_INTERES
    if "mantenimiento" in t or t.startswith("comision") or "comision" in t:
        return R_COMISION
    if t in ("afip", "arca") or "pagos afip" in t or "pagos arca" in t or c == "23":
        return R_ARCA
    if "embargo" in t:
        return R_EMBARGO
    if "prestamo" in t:
        return R_PRESTAMO
    if "tarjeta" in t:
        return R_TARJETA
    if "cheque" in t:
        return R_CHEQUE
    propio = bool(cuit_empresa) and cuit_empresa in _txt(concepto).replace("-", "")
    if propio or "numero de operacion" in t or c in ("4333", "4334", "4604"):
        return R_PROPIA
    if (t.startswith("ccerr") or c == "3956") and importe > 0:  # AVALIAN, IPS: cobros de obras sociales
        return R_OS
    if t.startswith("tef datanet pr") or c == "2027":
        return R_OS if importe > 0 else R_TR_OUT
    if "transf" in t or "tef" in t:
        return R_TR_IN if importe > 0 else R_TR_OUT
    return R_OTRO


def rubros(m: pd.DataFrame, cuit_empresa: str = "") -> list[str]:
    """Rubro de cada movimiento; el IVA y las percepciones de una comisión van al rubro IVA pero con su comisión
    (mismo N° de referencia y causal) se ve en el detalle."""
    out = []
    for r in m.to_dict("records"):
        out.append(rubro_de(r.get("causal"), r.get("concepto"), float(r.get("importe") or 0), cuit_empresa))
    return out


def destino_transferencia(concepto: Any) -> str:
    """«TRANSF 30715550802 FAC» → «Factura»; «HON» → «Honorarios»; «VAR» → «Varios»."""
    t = _txt(concepto).upper().split()
    fin = t[-1] if t else ""
    return {"FAC": "Factura", "HON": "Honorarios", "VAR": "Varios", "ALQ": "Alquiler", "SUE": "Sueldos",
            "CUO": "Cuota", "SER": "Servicios", "PRE": "Préstamo"}.get(fin, "")


def obra_social_de(concepto: Any) -> str:
    """«TEF DATANET PR OSDE ORG SERV DIRE 30546741253» → «OSDE ORG SERV DIRE». En el Galicia el concepto es
    «Descripción · Quién · …»: el que paga es la segunda parte."""
    partes = [p_.strip() for p_ in _txt(concepto).split(" · ")]
    if len(partes) > 1 and partes[1]:
        return re.sub(r"\s+", " ", re.sub(r"(?<!\d)\d{11}(?!\d)", "", partes[1])).strip()
    t = re.sub(r"(?<!\d)\d{11}(?!\d)", "", _txt(concepto))
    t = re.sub(r"^\s*(TEF\s+DATANET\s+PR|CCERR)\s+", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()


def cadena(m: pd.DataFrame, saldo_inicial: float | None = None) -> list[dict[str, Any]]:
    """Controla que cada saldo = saldo anterior + importe. Devuelve los cortes (faltan movimientos entre medio)."""
    cortes = []
    prev = saldo_inicial
    for r in m.to_dict("records"):
        if prev is not None and abs(prev + r["importe"] - r["saldo"]) > 0.01:
            cortes.append({"fecha": r["fecha"], "concepto": r["concepto"], "esperado": round(prev + r["importe"], 2),
                           "saldo": r["saldo"], "diferencia": round(r["saldo"] - prev - r["importe"], 2)})
        prev = r["saldo"]
    return cortes


# ---------------------------------------------------------------------------
# Pestaña
# ---------------------------------------------------------------------------
def es_extracto(raw: pd.DataFrame | None) -> pd.Series:
    if not isinstance(raw, pd.DataFrame) or raw.empty or COL_FUENTE not in raw.columns:
        return pd.Series(False, index=raw.index if isinstance(raw, pd.DataFrame) else None, dtype=bool)
    return raw[COL_FUENTE].map(_txt).str.lower().eq(EXTRACTO.lower())


def es_anterior(raw: pd.DataFrame | None) -> pd.Series:
    if not isinstance(raw, pd.DataFrame) or raw.empty or COL_FUENTE not in raw.columns:
        return pd.Series(False, index=raw.index if isinstance(raw, pd.DataFrame) else None, dtype=bool)
    return raw[COL_FUENTE].map(_txt).str.lower().eq(ANTERIOR.lower())


def claves(raw: pd.DataFrame | None) -> set[str]:
    if not isinstance(raw, pd.DataFrame) or COL_CLAVE not in raw.columns:
        return set()
    return set(raw.loc[es_extracto(raw), COL_CLAVE].map(_txt)) - {""}


def es_armada(raw: pd.DataFrame) -> pd.Series:
    """Filas del extracto que arma la app: SALDO INICIAL y movimientos sin importar."""
    if COL_CLAVE not in raw.columns:
        return pd.Series(False, index=raw.index, dtype=bool)
    c = raw[COL_CLAVE].map(_txt)
    return es_extracto(raw) & (c.str.startswith(INICIAL) | c.str.startswith(HUECO))


def clave_corta(c: Any) -> str:
    """Clave sin el concepto (el PDF del banco lo corta): fecha|referencia|causal|importe|saldo."""
    p = _txt(c).split("|")
    return "|".join(p[:3] + p[-2:]) if len(p) >= 6 else _txt(c)


def _suave(fecha: Any, causal: Any, concepto: Any, importe: Any, con_concepto: bool = True) -> str:
    """Un movimiento sin su saldo ni su referencia: el banco reordena los del mismo día entre una bajada y otra (y
    cambia el saldo de cada uno), así que el mismo movimiento puede venir con otro saldo."""
    f = pd.Timestamp(fecha).strftime("%Y-%m-%d") if not pd.isna(pd.Timestamp(fecha)) else _txt(fecha)[:10]
    return f"{f}|{_txt(causal)}|{_norm(concepto) if con_concepto else ''}|{float(importe):.2f}"


def _con_saldo(fecha: Any, importe: Any, saldo: Any) -> str:
    """Día, importe y saldo del banco: dos renglones con los tres iguales son el mismo movimiento."""
    f = pd.Timestamp(fecha).strftime("%Y-%m-%d") if not pd.isna(pd.Timestamp(fecha)) else _txt(fecha)[:10]
    return f"{f}|{float(importe):.2f}|{float(saldo):.2f}"


def _emparejar(raw: pd.DataFrame | None, leido: dict[str, Any]) -> tuple[pd.DataFrame, dict[int, dict[str, Any]]]:
    """Lo nuevo del archivo y lo que ya estaba con otro saldo u orden (índice de la fila guardada → renglón del
    archivo). Primero la clave exacta y la corta; después fecha, código, concepto e importe; después sin concepto."""
    m = leido["movimientos"]
    if m.empty:
        return m.assign(_k=pd.Series(dtype=int)), {}
    ya = claves(raw)
    cortas = {clave_corta(c) for c in ya}
    guardados0 = movimientos(raw)
    guardados0 = guardados0[~guardados0["inicial"]] if len(guardados0) else guardados0
    con_saldo = {_con_saldo(r["fecha"], r["importe"], r["saldo"]) for r in guardados0.to_dict("records")}
    vistos: set[str] = set()
    exactas_m, cortas_m = set(m["clave"]), set(m["clave"].map(clave_corta))
    guardados = movimientos(raw)
    guardados = guardados[~guardados["inicial"]] if len(guardados) else guardados
    libres = [r for r in guardados.to_dict("records")
              if r["clave"] not in exactas_m and clave_corta(r["clave"]) not in cortas_m]
    pools: list[dict[str, list[int]]] = [{}, {}]
    for r in libres:
        for n, con in enumerate((True, False)):
            pools[n].setdefault(_suave(r["fecha"], r["causal"], r["concepto"], r["importe"], con), []).append(int(r["_i"]))
    usados: set[int] = set()
    nuevos, actualizar = [], {}
    for k, r in enumerate(m.to_dict("records")):
        cs = _con_saldo(r["fecha"], r["importe"], r["saldo"])
        if r["clave"] in ya or clave_corta(r["clave"]) in cortas or cs in con_saldo or cs in vistos:
            vistos.add(cs)
            continue  # ya está (mismo día, importe y saldo del banco: es el mismo movimiento) o viene dos veces
        vistos.add(cs)
        hallado = None
        for n, con in enumerate((True, False)):
            for i in pools[n].get(_suave(r["fecha"], r["causal"], r["concepto"], r["importe"], con), []):
                if i not in usados:
                    hallado = i
                    break
            if hallado is not None:
                break
        if hallado is None:
            nuevos.append(k)
        else:
            usados.add(hallado)
            actualizar[hallado] = {**r, "_k": k}
    return m.iloc[nuevos].assign(_k=nuevos).reset_index(drop=True), actualizar


def _nuevos(raw: pd.DataFrame | None, leido: dict[str, Any]) -> pd.DataFrame:
    return _emparejar(raw, leido)[0]


def plan_importacion(raw: pd.DataFrame | None, leido: dict[str, Any]) -> dict[str, Any]:
    """Qué entra: movimientos nuevos (sin los que ya están), cómo queda el saldo inicial y controles."""
    m = leido["movimientos"]
    nuevos = _nuevos(raw, leido)
    hay_extracto = bool(es_extracto(raw).any()) if isinstance(raw, pd.DataFrame) and len(raw) else False
    cuentas = set(raw.loc[es_extracto(raw), "cuenta_banco"].map(_txt)) - {""} \
        if hay_extracto and "cuenta_banco" in raw.columns else set()
    aviso_cuenta = (f"El archivo es de la cuenta {leido['cuenta']} y lo importado antes es de {', '.join(cuentas)}."
                    if cuentas and leido["cuenta"] and leido["cuenta"] not in cuentas else "")
    # Cómo queda todo junto: saldo inicial (si cambia) y huecos entre extractos
    inicial, huecos_antes, huecos = None, 0.0, []
    if len(nuevos):
        antes = movimientos(raw)
        ini_antes = antes.loc[antes["inicial"] & ~antes["hueco"], "saldo"] if len(antes) else pd.Series(dtype=float)
        huecos_antes = round(float(antes.loc[antes["hueco"], "importe"].sum()), 2) if len(antes) else 0.0
        sim, _ = importar(raw, leido, usuario="")
        despues = movimientos(sim)
        ini = despues.loc[despues["inicial"] & ~despues["hueco"], "saldo"]
        if len(ini) and (ini_antes.empty or abs(float(ini.iloc[0]) - float(ini_antes.iloc[0])) > 0.005
                         or despues["fecha"].iloc[0] != antes["fecha"].iloc[0]):
            inicial = round(float(ini.iloc[0]), 2)
        huecos = despues[despues["hueco"]][["fecha", "importe"]].to_dict("records")
    total_huecos = round(sum(h["importe"] for h in huecos), 2)
    return {"nuevos": nuevos, "repetidos": int(len(m) - len(nuevos)), "inicial": inicial,
            "desde": m["fecha"].min(), "hasta": m["fecha"].max(), "cortes": cadena(m),
            "anterior": bool(len(nuevos) and hay_extracto and nuevos["fecha"].min() < _primera_fecha(raw)),
            "huecos": huecos, "huecos_antes": huecos_antes,
            "empalme": None if not huecos or abs(total_huecos - huecos_antes) < 0.01 else total_huecos,
            "aviso_cuenta": aviso_cuenta, "saldo_final": float(m["saldo"].iloc[-1])}


def _primera_fecha(raw: pd.DataFrame | None) -> pd.Timestamp:
    mv = movimientos(raw)
    mv = mv[~mv["inicial"]]
    return mv["fecha"].min() if len(mv) else pd.Timestamp.max


def importar(raw: pd.DataFrame | None, leido: dict[str, Any], *, usuario: str, ahora: str = "") -> tuple[pd.DataFrame, int]:
    """Agrega los movimientos nuevos del extracto (más nuevos o más viejos que lo importado) y rearma el orden, el
    saldo inicial y los huecos entre extractos."""
    from vitae.modulos import caja as cj

    nuevos_m, actualizar = _emparejar(raw, leido)
    out = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    if nuevos_m.empty and not actualizar:
        return out, 0
    # lo que ya estaba con otro saldo u orden: manda el archivo nuevo (sin duplicar)
    rehechas: dict[str, int] = {}
    for i, r in actualizar.items():
        out.at[i, COL_CLAVE] = r["clave"]
        out.at[i, "saldo_banco"] = f"{float(r['saldo']):.2f}"
        if "banco_ref" in out.columns:
            out.at[i, "banco_ref"] = r["referencia"]
        rehechas[r["clave"]] = int(r["_k"])
    sello = ahora or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    anterior = bool(es_extracto(out).any()) and nuevos_m["fecha"].min() < _primera_fecha(out) if len(out) else False
    # Orden de lo que ya estaba
    previos = movimientos(out)
    previos = previos[~previos["inicial"]]
    por_clave = {c: k for k, c in enumerate(previos["clave"])}  # los índices cambian al sacar las filas armadas
    if len(out):
        out = out[~es_armada(out)]
    out = out.reset_index(drop=True) if len(out) else out
    # (fecha, grupo, posición): el mismo día, primero lo del extracto más viejo
    clave_orden: dict[int, tuple] = {}
    if len(out) and COL_CLAVE in out.columns:
        x = out[es_extracto(out)]
        d = cj.preparar(x)
        for i, c, f in zip(x.index, x[COL_CLAVE].map(_txt), d["_fecha"]):
            clave_orden[int(i)] = ((f, 0 if anterior else 1, rehechas[c]) if c in rehechas
                                   else (f, 1 if anterior else 0, por_clave.get(c, 0)))
    for r in nuevos_m.to_dict("records"):
        imp = float(r["importe"])
        out = cj.fila_nueva(out, fecha=r["fecha"], concepto=r["concepto"], entrada=max(imp, 0.0),
                            salida=max(-imp, 0.0), medio="Banco", observaciones="", inicial=False)
        i = _completar(out, leido, sello, usuario,
                       {"banco_clave": r["clave"], "banco_ref": r["referencia"], "causal": r["causal"],
                        "saldo_banco": f"{float(r['saldo']):.2f}", "rubro_banco": r["rubro"], "cuit": r["cuit"]},
                       credito=imp > 0)
        clave_orden[i] = (pd.Timestamp(r["fecha"]), 0 if anterior else 1, int(r["_k"]))
    # Orden global, saldo inicial y huecos sobre la cadena completa
    orden = sorted(clave_orden, key=lambda i: clave_orden[i])
    out = _cadena(out, orden, {i: v[0] for i, v in clave_orden.items()}, leido, sello, usuario)
    return out, len(nuevos_m) + (1 if (anterior or not len(previos)) else 0)


_ANOTACIONES = ("observaciones", "responsable", "conciliado_con", "rubro")


def sin_repetidos(raw: pd.DataFrame | None) -> tuple[pd.DataFrame | None, int]:
    """Saca los movimientos del extracto que quedaron dos veces (Ramiro, 3/12/2026: al importar un extracto con días
    que ya estaban, el banco los traía en otro orden y con otro saldo, y entraban de nuevo). El mismo movimiento
    (fecha, código, concepto e importe) puede repetirse de verdad dentro de un mismo extracto: se deja la cantidad que
    trae la importación que más tiene y, de las repetidas, la importación más nueva. Lo anotado a mano (quién,
    observación, conciliación) pasa a la que queda. Después se rearman el orden, el saldo inicial y los huecos."""
    if not isinstance(raw, pd.DataFrame) or raw.empty or COL_CLAVE not in raw.columns:
        return raw, 0
    mv = movimientos(raw)
    mv = mv[~mv["inicial"]] if len(mv) else mv
    if mv.empty:
        return raw, 0
    imp_el = raw.get("importado_el", pd.Series("", index=raw.index)).map(_txt)
    out = raw.copy()
    sacar: list[int] = []

    def pasar_anotaciones(quedan: list[int], van: list[int]) -> None:
        for c in _ANOTACIONES:
            if c not in out.columns:
                continue
            vacio = {"", "general"} if c == "rubro" else {""}  # el rubro «General» es el de siempre
            for j in van:
                v = _txt(out.at[j, c])
                destino = next((q for q in quedan if _txt(out.at[q, c]).lower() in vacio), None)
                if v.lower() not in vacio and destino is not None:
                    out.at[destino, c] = v

    # 1) idénticos: mismo día, importe y saldo del banco (el saldo corrido no se repite en dos movimientos)
    iguales: dict[str, list[int]] = {}
    for r in mv.to_dict("records"):
        iguales.setdefault(_con_saldo(r["fecha"], r["importe"], r["saldo"]), []).append(int(r["_i"]))
    for filas in iguales.values():
        if len(filas) > 1:
            orden_f = sorted(filas, key=lambda i: (imp_el[i], i), reverse=True)
            pasar_anotaciones(orden_f[:1], orden_f[1:])
            sacar.extend(orden_f[1:])
    mv = mv[~mv["_i"].isin(sacar)]
    # 2) el mismo movimiento con otro saldo (otra bajada, otro orden del día)
    grupos: dict[str, list[int]] = {}
    for r in mv.to_dict("records"):
        grupos.setdefault(_suave(r["fecha"], r["causal"], r["concepto"], r["importe"]), []).append(int(r["_i"]))
    for filas in grupos.values():
        if len(filas) < 2:
            continue
        por_vez: dict[str, int] = {}
        for i in filas:
            por_vez[imp_el[i]] = por_vez.get(imp_el[i], 0) + 1
        quedan_n = max(por_vez.values())
        if len(filas) <= quedan_n:
            continue
        orden = sorted(filas, key=lambda i: (imp_el[i], i), reverse=True)  # la importación más nueva primero
        quedan, van = orden[:quedan_n], orden[quedan_n:]
        pasar_anotaciones(quedan, van)
        sacar.extend(van)
    if not sacar:
        return raw, 0
    out = out.drop(index=sacar)
    out = out[~es_armada(out)].reset_index(drop=True)
    m2 = movimientos(out)
    m2 = m2[~m2["inicial"]]
    orden = [int(i) for i in m2["_i"]]
    fechas = dict(zip(orden, m2["fecha"]))
    cuenta = next((c for c in out.get("cuenta_banco", pd.Series(dtype=str)).map(_txt) if c), "")
    sello = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return _cadena(out, orden, fechas, {"cuenta": cuenta}, sello, "app"), len(sacar)


def _encadenar(out: pd.DataFrame, orden: list[int], fechas: dict[int, Any]) -> list[int]:
    """Dentro de cada día, el orden que encadena los saldos del banco (saldo anterior + importe = saldo). Entre
    extractos bajados en distinto momento el banco ordena distinto los movimientos del mismo día; sin esto aparecían
    «movimientos sin importar» que no existen (Ramiro, 3/12/2026). Lo que no encadena queda en el orden que traía."""
    from vitae.modulos import caja as cj

    if not orden:
        return orden
    col = cj.columnas(out)

    def datos(i: int) -> tuple[float, float]:
        imp = numero(out.at[i, col["ingreso"]]) - numero(out.at[i, col["egreso"]])
        return round(imp, 2), round(numero(out.at[i, "saldo_banco"]), 2)

    dias: dict[Any, list[int]] = {}
    for i in orden:
        dias.setdefault(pd.Timestamp(fechas[i]).normalize(), []).append(i)
    res: list[int] = []
    prev: float | None = None
    for dia in sorted(dias):
        quedan = list(dias[dia])
        while quedan:
            elegido = None
            if prev is not None:
                elegido = next((i for i in quedan if abs(datos(i)[1] - datos(i)[0] - prev) < 0.01), None)
            if elegido is None:  # inicio de la cadena del día: el que no sigue a ningún otro de los que quedan
                saldos = [datos(j)[1] for j in quedan]
                elegido = next((i for i in quedan
                                if not any(abs(datos(i)[1] - datos(i)[0] - s_) < 0.01 for s_ in saldos)), quedan[0])
            res.append(elegido)
            quedan.remove(elegido)
            prev = datos(elegido)[1]
    return res


def rearmar(raw: pd.DataFrame | None) -> tuple[pd.DataFrame | None, bool]:
    """Vuelve a armar el orden, el saldo inicial y los huecos de un extracto ya importado. Devuelve si cambió algo
    (los «movimientos sin importar» o el orden)."""
    if not isinstance(raw, pd.DataFrame) or raw.empty or COL_CLAVE not in raw.columns or not es_extracto(raw).any():
        return raw, False
    antes = movimientos(raw)
    out = raw[~es_armada(raw)].reset_index(drop=True)
    m2 = movimientos(out)
    m2 = m2[~m2["inicial"]]
    if m2.empty:
        return raw, False
    orden = [int(i) for i in m2["_i"]]
    cuenta = next((c for c in out.get("cuenta_banco", pd.Series(dtype=str)).map(_txt) if c), "")
    sello = next((c for c in raw.loc[es_armada(raw), "importado_el"].map(_txt) if c), "") \
        if "importado_el" in raw.columns else ""
    nuevo = _cadena(out, orden, dict(zip(orden, m2["fecha"])), {"cuenta": cuenta},
                    sello or datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "app")
    despues = movimientos(nuevo)
    firma = lambda m: [(c, round(float(i), 2)) for c, i in zip(m["clave"], m["importe"])]  # noqa: E731
    return nuevo, firma(antes) != firma(despues)


def _cadena(out: pd.DataFrame, orden: list[int], fechas: dict[int, Any], leido: dict[str, Any], sello: str,
            usuario: str) -> pd.DataFrame:
    """Numera el orden y arma el SALDO INICIAL y los «movimientos sin importar» con los saldos del banco."""
    from vitae.modulos import caja as cj

    orden = _encadenar(out, orden, fechas)
    for pos, i in enumerate(orden, start=1):
        out.at[i, "banco_orden"] = str(pos)
    # Saldo inicial y huecos sobre la cadena completa
    col = cj.columnas(out)
    prev = None
    armadas: list[tuple[dict[str, Any], dict[str, str]]] = []
    for pos, i in enumerate(orden, start=1):
        imp = numero(out.at[i, col["ingreso"]]) - numero(out.at[i, col["egreso"]])
        saldo = numero(out.at[i, "saldo_banco"])
        f = fechas[i]
        antes = round(saldo - imp, 2)
        if prev is None:
            armadas.append(({"fecha": f, "concepto": "SALDO INICIAL", "entrada": max(antes, 0.0),
                             "salida": max(-antes, 0.0), "inicial": True,
                             "observaciones": "Saldo del banco antes del primer movimiento importado"},
                            {"banco_clave": f"{INICIAL}{f:%Y-%m-%d}", "saldo_banco": f"{antes:.2f}", "rubro_banco": "",
                             "banco_orden": "0"}))
        elif abs(prev - antes) > 0.01:
            dif = round(antes - prev, 2)
            armadas.append(({"fecha": f, "concepto": CONCEPTO_HUECO, "entrada": max(dif, 0.0), "salida": max(-dif, 0.0),
                             "inicial": False,
                             "observaciones": "Diferencia con el banco: falta importar el extracto de este período"},
                            {"banco_clave": f"{HUECO}{f:%Y-%m-%d}|{pos}", "saldo_banco": f"{antes:.2f}",
                             "rubro_banco": "", "banco_orden": f"{pos - 0.5}"}))
        prev = saldo
    for base, extra in armadas:
        out = cj.fila_nueva(out, fecha=base["fecha"], concepto=base["concepto"], entrada=base["entrada"],
                            salida=base["salida"], medio="Banco", observaciones=base["observaciones"],
                            inicial=base["inicial"])
        _completar(out, leido, sello, usuario, extra, credito=base["entrada"] > 0)
    return out


def _completar(out: pd.DataFrame, leido: dict[str, Any], sello: str, usuario: str, extra: dict[str, str], *,
               credito: bool) -> int:
    for c in EXTRAS:
        if c not in out.columns:
            out[c] = ""
    i = int(out.index[-1])
    out.at[i, COL_FUENTE] = EXTRACTO
    out.at[i, "cuenta_banco"] = leido.get("cuenta", "")
    out.at[i, "importado_el"], out.at[i, "importado_por"] = sello, usuario
    for k, v in extra.items():
        out.at[i, k] = v
    if "tipo_movimiento" in out.columns:
        out.at[i, "tipo_movimiento"] = ("Impuesto" if extra.get("rubro_banco") in (R_LEY, R_IIBB, R_IVA)
                                        else "Crédito" if credito else "Débito")
    return i


def movimientos(raw: pd.DataFrame | None) -> pd.DataFrame:
    """Los movimientos del extracto guardados (en orden), con lo necesario para la pantalla."""
    cols = ["_i", "fecha", "concepto", "importe", "saldo", "rubro", "referencia", "causal", "cuit", "clave", "inicial",
            "hueco"]
    vacio = pd.DataFrame(columns=cols).astype({"inicial": bool, "hueco": bool, "importe": float, "saldo": float})
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        return vacio
    from vitae.modulos import caja as cj

    x = raw[es_extracto(raw)]
    if x.empty:
        return vacio
    d = cj.preparar(x)
    m = pd.DataFrame({"_i": x.index, "fecha": d["_fecha"].values, "concepto": d["_concepto"].values,
                      "importe": (d["_entrada"] - d["_salida"]).values,
                      "saldo": x.get("saldo_banco", pd.Series("", index=x.index)).map(numero).values,
                      "rubro": x.get("rubro_banco", pd.Series("", index=x.index)).map(_txt).values,
                      "referencia": x.get("banco_ref", pd.Series("", index=x.index)).map(_txt).values,
                      "causal": x.get("causal", pd.Series("", index=x.index)).map(_txt).values,
                      "cuit": x.get("cuit", pd.Series("", index=x.index)).map(_txt).values,
                      "clave": x[COL_CLAVE].map(_txt).values, "inicial": d["_inicial"].values.astype(bool)})
    # Movimientos sin importar: cuentan para el saldo, no son ingreso ni gasto
    m["hueco"] = m["clave"].str.startswith(HUECO).astype(bool)
    m["inicial"] = (m["inicial"] | m["hueco"]).astype(bool)
    m["_orden"] = (x["banco_orden"].map(lambda v: numero(v) if _txt(v) else float("nan")).values
                   if "banco_orden" in x.columns else float("nan"))
    m["rubro"] = [r or ("" if ini else rubro_de(c, t, i)) for r, ini, c, t, i in
                  zip(m["rubro"], m["inicial"], m["causal"], m["concepto"], m["importe"])]
    if m["_orden"].isna().all():  # importado antes de banco_orden: el orden de la pestaña
        m["_orden"] = 0.0
    return m.sort_values(["fecha", "_orden", "_i"], kind="stable").drop(columns="_orden").reset_index(drop=True)


def saldo_banco(raw: pd.DataFrame | None) -> tuple[float | None, pd.Timestamp | None]:
    m = movimientos(raw)
    if m.empty:
        return None, None
    u = m.iloc[-1]
    return float(u["saldo"]), u["fecha"]


def saldo_banco_m(m: pd.DataFrame) -> tuple[float, pd.Timestamp]:
    u = m.iloc[-1]
    return float(u["saldo"]), u["fecha"]


def saldos_diarios(m: pd.DataFrame) -> pd.DataFrame:
    """Saldo al cierre de cada día y el mínimo del día (el banco puede quedar en descubierto en el medio)."""
    if m.empty:
        return pd.DataFrame(columns=["fecha", "saldo", "minimo"])
    g = m.groupby("fecha", sort=True)
    return pd.DataFrame({"fecha": list(g.groups), "saldo": g["saldo"].last().values, "minimo": g["saldo"].min().values})


def resumen(m: pd.DataFrame, mes: str | None = None) -> dict[str, Any]:
    x = m[~m["inicial"]] if len(m) else m
    if mes and len(x):
        x = x[x["fecha"].dt.to_period("M").astype(str) == mes]
    op = x[~x["rubro"].isin(NO_OPERATIVOS)] if len(x) else x
    costo = x[x["rubro"].isin(COSTO_BANCARIO)] if len(x) else x
    dias = saldos_diarios(m[m["fecha"].dt.to_period("M").astype(str) == mes] if mes and len(m) else m)
    return {"entradas": float(op.loc[op["importe"] > 0, "importe"].sum()) if len(op) else 0.0,
            "salidas": float(-op.loc[op["importe"] < 0, "importe"].sum()) if len(op) else 0.0,
            "propias_netas": float(x.loc[x["rubro"].isin(NO_OPERATIVOS), "importe"].sum()) if len(x) else 0.0,
            "costo": float(-costo["importe"].sum()) if len(costo) else 0.0,
            "costo_detalle": ({r: float(-costo.loc[costo["rubro"] == r, "importe"].sum()) for r in COSTO_BANCARIO
                               if (costo["rubro"] == r).any()} if len(costo) else {}),
            "dias_descubierto": int((dias["minimo"] < 0).sum()) if len(dias) else 0,
            "minimo": float(dias["minimo"].min()) if len(dias) else 0.0, "movimientos": int(len(x))}


def por_rubro(m: pd.DataFrame, mes: str | None = None) -> pd.DataFrame:
    x = m[~m["inicial"]] if len(m) else m
    if mes and len(x):
        x = x[x["fecha"].dt.to_period("M").astype(str) == mes]
    if x.empty:
        return pd.DataFrame(columns=["Rubro", "Entradas", "Salidas", "Neto", "Movimientos"])
    g = x.groupby("rubro")
    t = pd.DataFrame({"Rubro": list(g.groups), "Entradas": g["importe"].apply(lambda s: s[s > 0].sum()).values,
                      "Salidas": g["importe"].apply(lambda s: -s[s < 0].sum()).values,
                      "Neto": g["importe"].sum().values, "Movimientos": g.size().values})
    return t.sort_values("Salidas", ascending=False).reset_index(drop=True)


def meses(m: pd.DataFrame) -> list[str]:
    return sorted({str(f.to_period("M")) for f in m["fecha"] if pd.notna(f)}, reverse=True) if len(m) else []


# ---------------------------------------------------------------------------
# Conciliación con lo que anota la app
# ---------------------------------------------------------------------------
def previstos(raw: pd.DataFrame | None) -> pd.DataFrame:
    """Lo que anotó la app (o a mano) en la pestaña y no es del extracto."""
    cols = ["_i", "fecha", "concepto", "importe", "observaciones", "conciliado_con"]
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        return pd.DataFrame(columns=cols)
    from vitae.modulos import caja as cj

    x = raw[~es_extracto(raw) & ~es_anterior(raw)]
    if x.empty:
        return pd.DataFrame(columns=cols)
    d = cj.preparar(x)
    d = d[~d["_inicial"] & ((d["_entrada"] > 0) | (d["_salida"] > 0))]
    return pd.DataFrame({"_i": d.index, "fecha": d["_fecha"].values, "concepto": d["_concepto"].values,
                         "importe": (d["_entrada"] - d["_salida"]).values, "observaciones": d["_obs"].values,
                         "conciliado_con": [(_txt(raw.at[i, "conciliado_con"]) if "conciliado_con" in raw.columns
                                             else "") for i in d.index]}).reset_index(drop=True)


def conciliar(m: pd.DataFrame, p: pd.DataFrame, *, antes: int = 3, despues: int = 15) -> dict[int, str]:
    """Previsto (índice de la pestaña) → clave del movimiento del banco. Primero lo conciliado a mano; después
    mismo sentido e importe, con el banco entre 3 días antes y 15 después; el más cercano; uno a uno."""
    out: dict[int, str] = {}
    if p.empty or m.empty:
        return out
    usados: set[str] = set()
    validas = set(m["clave"])
    for r in p.to_dict("records"):  # a mano: varios anotados pueden ir con un mismo movimiento (pago de 3 facturas)
        c = r["conciliado_con"]
        if c and c in validas:
            out[int(r["_i"])] = c
            usados.add(c)
    cand = m[~m["inicial"]]
    for r in sorted(p.to_dict("records"), key=lambda r_: (r_["fecha"] if pd.notna(r_["fecha"]) else pd.Timestamp.max)):
        if int(r["_i"]) in out or pd.isna(r["fecha"]):
            continue
        x = cand[((cand["importe"] - r["importe"]).abs() < 0.01) & ~cand["clave"].isin(usados)]
        if x.empty:
            continue
        dias = (x["fecha"] - r["fecha"]).dt.days
        x = x[(dias >= -antes) & (dias <= despues)]
        if x.empty:
            continue
        mejor = x.iloc[(x["fecha"] - r["fecha"]).dt.days.abs().argsort().iloc[0]]
        out[int(r["_i"])] = mejor["clave"]
        usados.add(mejor["clave"])
    return out


def pendientes(m: pd.DataFrame, p: pd.DataFrame, enlaces: dict[int, str], *, dias_viejos: int = 30) -> pd.DataFrame:
    """Previstos que no aparecen en el banco (desde un mes antes del primer movimiento importado)."""
    if p.empty:
        return p.assign(estado=[])
    x = p[~p["_i"].isin(list(enlaces))]
    if len(m):
        desde = m["fecha"].min() - timedelta(days=dias_viejos)
        x = x[x["fecha"].isna() | (x["fecha"] >= desde)]
    return x.reset_index(drop=True)


def marcar_conciliado(raw: pd.DataFrame, indice: int, clave_banco: str) -> pd.DataFrame:
    out = raw.copy()
    if "conciliado_con" not in out.columns:
        out["conciliado_con"] = ""
    out.at[indice, "conciliado_con"] = clave_banco
    if "conciliado" in out.columns:
        out.at[indice, "conciliado"] = "SI" if clave_banco else ""
    return out


# ---------------------------------------------------------------------------
# Cobros de obras sociales ↔ facturas de Prácticas VMR
# ---------------------------------------------------------------------------
def normalizar_cobros(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    if len(x.columns) == 1 and _norm(x.columns[0]) == "sin datos":
        x = pd.DataFrame()
    for c in COLS_COBROS:
        if c not in x.columns:
            x[c] = ""
    x = x[COLS_COBROS].astype(object)
    for c in COLS_COBROS:
        x[c] = x[c].map(_txt)
    return x[x["id"] != ""].reset_index(drop=True)


def cobros_os(m: pd.DataFrame, cobros: pd.DataFrame | None, rubros_cobro: tuple[str, ...] = (R_OS,)
              ) -> pd.DataFrame:
    """Cada cobro de obra social del extracto con su estado (sin asociar / asociado / revisado)."""
    c = normalizar_cobros(cobros)
    c = c[c["estado"] != ANULADO]
    por = {r["banco_clave"]: r for r in c.to_dict("records")}
    x = m[m["rubro"].isin(rubros_cobro) & (m["importe"] > 0)] if len(m) else m
    filas = []
    for r in x.to_dict("records"):
        a = por.get(r["clave"])
        filas.append({"clave": r["clave"], "fecha": r["fecha"], "importe": r["importe"], "cuit": r["cuit"],
                      "pagador": obra_social_de(r["concepto"]), "estado": a["estado"] if a else "Sin asociar",
                      "obra_social": a["obra_social"] if a else "", "cobro_id": a["id"] if a else "",
                      "facturas": a["facturas"] if a else ""})
    return pd.DataFrame(filas, columns=["clave", "fecha", "importe", "cuit", "pagador", "estado", "obra_social",
                                        "cobro_id", "facturas"])


def obras_sociales_practicas(d: pd.DataFrame) -> list[str]:
    if d is None or d.empty:
        return []
    return sorted({_txt(o) for o in d["_obra_social"] if _txt(o)}, key=_norm)


def sugerir_obra_social(pagador: str, cuit: str, practicas: pd.DataFrame, cobros: pd.DataFrame | None,
                        arca: pd.DataFrame | None = None) -> str:
    """1) La que se eligió antes para ese CUIT; 2) ARCA: facturas emitidas a ese CUIT → su obra social en Prácticas;
    3) el nombre: la obra social de Prácticas cuyas palabras están en el nombre del pagador."""
    c = normalizar_cobros(cobros)
    c = c[(c["cuit"] == cuit) & (c["obra_social"] != "") & (c["estado"] != ANULADO)] if cuit else c.iloc[0:0]
    if len(c):
        return c.iloc[-1]["obra_social"]
    if cuit and isinstance(arca, pd.DataFrame) and len(arca) and len(practicas):
        try:
            from vitae.modulos import arca as ar

            a = ar.preparar(arca)
            a = a[(a["sentido"] == ar.EMITIDA) & (a["doc_numero"].map(lambda v: re.sub(r"\D", "", _txt(v))) == cuit)]
            if len(a):
                nros = set(a["_nro"])
                p = practicas[practicas["_numero_factura"].map(lambda v: ar.numero_partes(v)[1]).isin(nros)]
                if len(p):
                    return p["_obra_social"].map(_txt).value_counts().index[0]
        except Exception:
            pass
    nom = set(_norm(pagador).split())
    mejor, puntos = "", 0
    for o in obras_sociales_practicas(practicas):
        toks = set(_norm(o).split())
        if toks and toks <= nom:
            if len(toks) > puntos:
                mejor, puntos = o, len(toks)
    if mejor:
        return mejor
    primera = _norm(pagador).split()[:1]
    for o in obras_sociales_practicas(practicas):
        if primera and _norm(o).split()[:1] == primera:
            return o
    return ""


def facturas_pendientes(d: pd.DataFrame, obra_social: str, hasta: pd.Timestamp | None = None) -> pd.DataFrame:
    """Facturas de Prácticas VMR de la obra social con saldo (una fila por N° de factura; las conjuntas juntas)."""
    cols = ["numero", "fecha", "pacientes", "filas", "importe", "pendiente"]
    if d is None or d.empty or not obra_social:
        return pd.DataFrame(columns=cols)
    os_n = _norm(obra_social)
    x = d[(d["_obra_social"].map(_norm) == os_n) & ~d["_cancelado"] & (d["_pendiente"] > 0.004)
          & (d["_numero_factura"].map(_txt) != "")]
    if hasta is not None and "_fecha_factura" in x.columns:
        x = x[x["_fecha_factura"].isna() | (x["_fecha_factura"] <= hasta + pd.Timedelta(days=1))]
    if x.empty:
        return pd.DataFrame(columns=cols)
    filas = []
    for num, g in x.groupby(x["_numero_factura"].map(_txt), sort=False):
        ff = g["_fecha_factura"].dropna() if "_fecha_factura" in g.columns else pd.Series(dtype="datetime64[ns]")
        filas.append({"numero": num, "fecha": ff.min() if len(ff) else pd.NaT,
                      "pacientes": ", ".join(sorted({_txt(p) for p in g["_paciente"]}))[:120],
                      "filas": [int(i) for i in g.index], "importe": round(float(g["_monto"].sum()), 2),
                      "pendiente": round(float(g["_pendiente"].sum()), 2)})
    return pd.DataFrame(filas, columns=cols).sort_values("fecha", na_position="last").reset_index(drop=True)


def sugerir_facturas(f: pd.DataFrame, importe: float, tolerancia: float = 1.0) -> list[str]:
    """Qué facturas cubre el cobro: una o dos o tres que sumen justo; si no, las más viejas hasta el importe."""
    if f.empty:
        return []
    from itertools import combinations

    pend = list(zip(f["numero"], f["pendiente"]))[:30]
    for n in (1, 2, 3):
        for comb in combinations(pend, n):
            if abs(sum(v for _, v in comb) - importe) <= tolerancia:
                return [k for k, _ in comb]
    total, elegidas = 0.0, []
    for k, v in pend:
        if total + v <= importe + tolerancia:
            elegidas.append(k)
            total += v
    return elegidas


def asociar_cobro(raw_practicas: pd.DataFrame, cobros: pd.DataFrame | None, mov: dict[str, Any], obra_social: str,
                  elegidas: list[dict[str, Any]], *, usuario: str, ahora: str = "", hoy: date | None = None
                  ) -> tuple[pd.DataFrame | None, pd.DataFrame | None, str]:
    """Marca cobradas en Prácticas VMR las facturas elegidas ({numero, cobrado}) con la fecha del banco. Lo que se
    cobró de menos en cada factura queda como débito a reclamar. Guarda la asociación (y lo que había antes, para
    deshacer). → (prácticas, cobros, error)."""
    from vitae.modulos import control_facturacion as cf
    from vitae.modulos import facturacion_fichas as ff

    if not elegidas:
        return None, None, "Elegí al menos una factura."
    d, cols = cf.preparar(raw_practicas, hoy)
    total = round(sum(float(e["cobrado"]) for e in elegidas), 2)
    if abs(total - float(mov["importe"])) > 1.0:
        return None, None, (f"Lo asociado ({pesos(total)}) no coincide con el cobro del banco "
                            f"({pesos(mov['importe'])}): faltan {pesos(mov['importe'] - total)}.")
    cambios, detalle, previo = [], [], []
    for e in elegidas:
        g = d[(d["_numero_factura"].map(_txt) == _txt(e["numero"])) & ~d["_cancelado"] & (d["_pendiente"] > 0.004)]
        if g.empty:
            return None, None, f"La factura {e['numero']} ya no tiene saldo."
        saldo = float(g["_pendiente"].sum())
        cobrado = float(e["cobrado"])
        if cobrado > saldo + 1.0:
            return None, None, f"Factura {e['numero']}: lo cobrado es más que su saldo ({pesos(saldo)})."
        # Lo de menos se reparte entre los pacientes de la factura según su saldo.
        cobrados = {int(i): float(g.at[i, "_pendiente"]) * (cobrado / saldo if saldo else 0.0) for i in g.index}
        cambios += ff.cambios_factura_cobro(d, list(g.index), mov["fecha"], cobrados)
        for i in g.index:
            previo.append({"fila": int(i), **{k: _txt(raw_practicas.at[i, c]) if c and c in raw_practicas.columns else ""
                                               for k, c in (("estado", cols.get("estado") or "estado"),
                                                            ("fecha_pago", cols.get("fecha_pago") or "fecha_pago"),
                                                            ("debito", cols.get("debito") or "debito"),
                                                            ("debito_estado", cols.get("debito_estado") or "debito_estado"),
                                                            ("debito_motivo", cols.get("debito_motivo") or "debito_motivo"))}})
        detalle.append({"numero": e["numero"], "saldo": round(saldo, 2), "cobrado": round(cobrado, 2)})
    cambios += [{"fila": c["fila"], "campo": "debito_motivo", "valor": "Diferencia en el cobro del banco"}
                for c in list(cambios) if c["campo"] == "debito_estado"]
    nueva = cf.aplicar(raw_practicas, cols, cambios, hoy)
    cb = normalizar_cobros(cobros)
    fila = {"id": f"BC-{uuid.uuid4().hex[:10].upper()}", "banco_clave": mov["clave"],
            "fecha": pd.Timestamp(mov["fecha"]).strftime("%Y-%m-%d"), "importe": f"{float(mov['importe']):.2f}",
            "obra_social": obra_social, "cuit": _txt(mov.get("cuit")), "facturas": json.dumps(detalle, ensure_ascii=False),
            "cobrado": f"{total:.2f}", "diferencia": f"{sum(x['saldo'] - x['cobrado'] for x in detalle):.2f}",
            "estado": ASOCIADO, "previo": json.dumps(previo, ensure_ascii=False), "usuario": usuario,
            "creado_el": ahora or datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "anulado_por": "", "anulado_el": ""}
    return nueva, pd.concat([cb, pd.DataFrame([fila])], ignore_index=True)[COLS_COBROS], ""


def revisar_sin_facturas(cobros: pd.DataFrame | None, mov: dict[str, Any], obra_social: str, motivo: str, *,
                         usuario: str, ahora: str = "") -> tuple[pd.DataFrame | None, str]:
    """El cobro no es de facturas de Prácticas VMR (p. ej. anticipo o de otro concepto): queda revisado."""
    if not _txt(motivo):
        return None, "Escribí qué es."
    cb = normalizar_cobros(cobros)
    fila = {c: "" for c in COLS_COBROS}
    fila.update({"id": f"BC-{uuid.uuid4().hex[:10].upper()}", "banco_clave": mov["clave"],
                 "fecha": pd.Timestamp(mov["fecha"]).strftime("%Y-%m-%d"), "importe": f"{float(mov['importe']):.2f}",
                 "obra_social": obra_social, "cuit": _txt(mov.get("cuit")), "estado": REVISADO,
                 "facturas": json.dumps([{"nota": _txt(motivo)}], ensure_ascii=False), "usuario": usuario,
                 "creado_el": ahora or datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
    return pd.concat([cb, pd.DataFrame([fila])], ignore_index=True)[COLS_COBROS], ""


def deshacer_cobro(raw_practicas: pd.DataFrame, cobros: pd.DataFrame | None, cobro_id: str, *, usuario: str,
                   ahora: str = "", hoy: date | None = None) -> tuple[pd.DataFrame | None, pd.DataFrame | None, str]:
    """Vuelve las facturas como estaban antes de asociarlas y anula la asociación."""
    from vitae.modulos import control_facturacion as cf

    cb = normalizar_cobros(cobros)
    idx = cb.index[cb["id"] == cobro_id]
    if not len(idx):
        return None, None, "No encontré la asociación."
    i = idx[0]
    if cb.at[i, "estado"] == ANULADO:
        return None, None, "Ya estaba deshecha."
    nueva = raw_practicas
    if cb.at[i, "estado"] == ASOCIADO:
        _, cols = cf.preparar(raw_practicas, hoy)
        try:
            previo = json.loads(cb.at[i, "previo"] or "[]")
        except ValueError:
            previo = []
        cambios = [{"fila": p["fila"], "campo": k, "valor": p.get(k, "")} for p in previo
                   for k in ("estado", "fecha_pago", "debito", "debito_estado", "debito_motivo")
                   if p["fila"] in raw_practicas.index]
        nueva = cf.aplicar(raw_practicas, cols, cambios, hoy)
    cb.at[i, "estado"], cb.at[i, "anulado_por"] = ANULADO, usuario
    cb.at[i, "anulado_el"] = ahora or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return nueva, cb, ""


def control_por_obra_social(d: pd.DataFrame, cobros_m: pd.DataFrame) -> pd.DataFrame:
    """Por obra social: lo facturado pendiente en Prácticas VMR y lo cobrado en el banco (asociado o no)."""
    filas = []
    pend = d[~d["_cancelado"] & (d["_pendiente"] > 0.004) & (d["_numero_factura"].map(_txt) != "")] \
        if d is not None and len(d) else pd.DataFrame(columns=["_obra_social", "_pendiente"])
    oss = set(pend["_obra_social"].map(_txt)) | set(cobros_m["obra_social"]) - {""}
    for o in sorted(oss, key=_norm):
        p = pend[pend["_obra_social"].map(_norm) == _norm(o)]
        c = cobros_m[cobros_m["obra_social"].map(_norm) == _norm(o)]
        filas.append({"Obra social": o, "Facturado pendiente": round(float(p["_pendiente"].sum()), 2),
                      "Facturas pendientes": int(p["_numero_factura"].nunique()) if len(p) else 0,
                      "Cobrado en el banco (asociado)": round(float(c.loc[c["estado"] == ASOCIADO, "importe"].sum()), 2)})
    return pd.DataFrame(filas, columns=["Obra social", "Facturado pendiente", "Facturas pendientes",
                                        "Cobrado en el banco (asociado)"])


def excel(m: pd.DataFrame, p: pd.DataFrame | None = None) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="xlsxwriter") as w:
        t = m.assign(fecha=m["fecha"].dt.strftime("%d/%m/%Y"))[
            ["fecha", "concepto", "rubro", "importe", "saldo", "referencia", "causal", "cuit"]]
        t.columns = ["Fecha", "Concepto", "Rubro", "Importe", "Saldo", "Referencia", "Causal", "CUIT"]
        t.to_excel(w, sheet_name="Movimientos", index=False)
        por_rubro(m).to_excel(w, sheet_name="Por rubro", index=False)
        if p is not None and len(p):
            p.assign(fecha=p["fecha"].dt.strftime("%d/%m/%Y")).drop(columns=["_i"], errors="ignore").to_excel(
                w, sheet_name="Pendientes", index=False)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Cada cuenta bancaria con extracto (Banco Macro VMR, Banco Galicia VM)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Cuenta:
    nombre: str              # «Banco Macro VMR»
    banco: str               # «Banco Macro»
    empresa: str             # «VMR» / «VM»
    tabla: str
    tabla_cobros: str
    practicas: str           # facturacion_vmr / facturacion_vm
    arca: str
    k: str                   # prefijo de claves de pantalla
    lector: Callable[[str, bytes], dict[str, Any]]
    archivo: str             # cómo se llama el archivo que se sube
    tipos: tuple[str, ...] = ("xls", "xlsx", "csv", "pdf")
    rubros_cobro: tuple[str, ...] = (R_OS,)
    proveedores: str = ""    # cuenta corriente para vincular pagos a proveedores ("" = no)
    tabla_pagos_banco: str = ""
    caja: str = ""           # la caja con la que hay pases
    secciones_extra: tuple[str, ...] = field(default_factory=tuple)
    importador: Callable[..., tuple[pd.DataFrame, int]] | None = None  # None = ``importar``
    desde: Any = None        # el extracto manda desde esta fecha (lo anterior del archivo no se importa)
    planilla: bool = False   # detalle del mes como la caja, con Quién y Observación editables


MACRO = Cuenta(nombre="Banco Macro VMR", banco="Banco Macro", empresa="VMR", tabla=TABLA, tabla_cobros=TABLA_COBROS,
               practicas="facturacion_vmr", arca="arca_vmr", k="bmacro", lector=leer_extracto,
               archivo="Extracto del Banco Macro (Últimos Movimientos)", caja="caja_vmr")
