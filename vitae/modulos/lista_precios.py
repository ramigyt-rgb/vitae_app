"""Lista de precios de Presupuestos VMR / VM con una columna por obra social (sin Streamlit).

Reglas (las dio Ramiro; internas):
- Cada práctica tiene **sus** valores: **Particular** y **No convenidas** (referencia en US$ o $; salen en dólares o
  en pesos con el blue del día) y uno por cada obra social **convenida** (en pesos, IVA incluido), que es el que se
  usa para facturar.
- Cada obra social se actualiza con una **regla**:
  - **Nomenclador IPS**: el archivo del nomenclador de IPS (se baja cada mes); **Archivo OSDE**: los anexos que
    manda OSDE. Los dos usan los códigos del nomenclador, pero cada obra social arma distinto (una FIV para IPS es
    estimulación + aspiración y FIV-ICSI + transferencia; para OSDE, un módulo): cada práctica tiene su **receta**
    de códigos × cantidad por obra social y el valor sale solo de cada archivo nuevo.
  - **Igual a** otra (Avalian = IPS) y **% sobre** otra (OSPE = IPS + 30 %): se calculan.
  - **Aumento mensual** (Swiss Medical): un % sobre todas sus prácticas desde una fecha.
  - **A mano** (Medife).
- **VMR** cobra el total del código; **VM** (quirófano) sólo los **gastos** (los honorarios los facturan los
  médicos). IPS: internación **Nivel 1**.
- Todo cambio de valor queda con su fecha de **vigencia** (historial): se presupuesta y se factura con el valor
  vigente a la fecha, y se puede comparar la evolución de cada obra social.
"""
from __future__ import annotations

import io
import re
import unicodedata
import uuid
from datetime import date, datetime
from typing import Any, Callable

import pandas as pd

IPS, OSDE = "IPS", "OSDE"
R_IPS, R_OSDE, R_IGUAL, R_PORC, R_AUMENTO, R_MANO = (
    "Nomenclador IPS", "Archivo OSDE", "Igual a", "% sobre", "Aumento mensual", "A mano")
REGLAS = [R_IPS, R_OSDE, R_IGUAL, R_PORC, R_AUMENTO, R_MANO]
FUENTE_DE_REGLA = {R_IPS: IPS, R_OSDE: OSDE}
DERIVADAS = (R_IGUAL, R_PORC)
NIVEL_IPS = "NIVEL 1"
COMPONENTE = {"VMR": "total", "VM": "gastos"}

COLS_OBRAS = ["id", "nombre", "regla", "base", "porcentaje", "nombres", "activa", "orden"]
COLS_RECETAS = ["practica_id", "obra_id", "codigo", "cantidad"]
COLS_VALORES = ["practica_id", "obra_id", "valor", "desde", "origen", "usuario", "creado_el"]
COLS_NOMENCLADOR = ["fuente", "codigo", "descripcion", "especialista", "ayudante", "anestesista", "instrumentadora",
                    "gastos", "total", "nivel", "vigencia", "archivo", "importado_el"]
TABLA_NOMENCLADOR = "nomenclador"

OBRAS_INICIALES = [
    {"id": "OSDE", "nombre": "OSDE", "regla": R_OSDE, "base": "", "porcentaje": "", "nombres": "OSDE"},
    {"id": "IPS", "nombre": "IPS", "regla": R_IPS, "base": "", "porcentaje": "",
     "nombres": "IPS, IPSS, INSTITUTO PROVINCIAL"},
    {"id": "OSPE", "nombre": "OSPE", "regla": R_PORC, "base": "IPS", "porcentaje": "30", "nombres": "OSPE"},
    {"id": "SWISS", "nombre": "Swiss Medical", "regla": R_AUMENTO, "base": "", "porcentaje": "",
     "nombres": "SWISS, SMG"},
    {"id": "AVALIAN", "nombre": "Avalian", "regla": R_IGUAL, "base": "IPS", "porcentaje": "", "nombres": "AVALIAN"},
    {"id": "MEDIFE", "nombre": "Medife", "regla": R_MANO, "base": "", "porcentaje": "", "nombres": "MEDIFE"},
]


def tablas(empresa: str) -> dict[str, str]:
    p = f"presupuestos_{empresa.lower()}"
    return {"precios": f"{p}_precios", "obras": f"{p}_obras", "recetas": f"{p}_recetas", "valores": f"{p}_valores"}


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
    s = str(v).replace("\xa0", " ").strip()
    return "" if s.lower() in {"nan", "none", "nat", "<na>"} else s


def _norm(v: Any) -> str:
    t = unicodedata.normalize("NFKD", _txt(v).lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _compacto(v: Any) -> str:
    return _norm(v).replace(" ", "")


def numero(v: Any) -> float:
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return 0.0 if v != v else float(v)
    t = _txt(v).replace("$", "").replace(" ", "")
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


def _si(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    return _norm(v) in {"si", "s", "true", "1", "x", "verdadero"}


def fecha(v: Any) -> pd.Timestamp:
    if v is None or v is pd.NaT or (isinstance(v, float) and v != v):
        return pd.NaT
    if isinstance(v, (datetime, date, pd.Timestamp)):
        return pd.Timestamp(v).normalize()
    t = _txt(v)
    if not t:
        return pd.NaT
    if re.match(r"^\d{4}-\d{2}-\d{2}", t):
        return pd.to_datetime(t[:10], errors="coerce")
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2})$", t)
    if m:
        return pd.Timestamp(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1)))
    return pd.to_datetime(t, dayfirst=True, errors="coerce")


def _iso(v: Any) -> str:
    f = fecha(v)
    return "" if pd.isna(f) else f.strftime("%Y-%m-%d")


def codigo(v: Any) -> str:
    """«110475\xa0», «110475.0», «11.04.75» → «110475»."""
    t = _txt(v)
    if re.fullmatch(r"\d+\.0+", t):
        t = t.split(".")[0]
    return re.sub(r"\D", "", t)


def _ahora() -> str:
    try:
        from vitae.core import fecha as fx

        return fx.sello()
    except Exception:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _tabla(raw: pd.DataFrame | None, cols: list[str]) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    for c in cols:
        if c not in x.columns:
            x[c] = ""
    x = x[cols].astype(object)
    for c in x.columns:
        x[c] = x[c].map(_txt)
    return x.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Obras sociales (columnas)
# ---------------------------------------------------------------------------
def normalizar_obras(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = _tabla(raw, COLS_OBRAS)
    x = x[x["nombre"] != ""]
    if x.empty and not (isinstance(raw, pd.DataFrame) and len(raw.columns)):
        x = pd.DataFrame(OBRAS_INICIALES).assign(activa="SI")
        x["orden"] = [str(i + 1) for i in range(len(x))]
        x = _tabla(x, COLS_OBRAS)
    sin = x["id"] == ""
    if sin.any():
        x.loc[sin, "id"] = [nuevo_id_obra(n, set(x["id"])) for n in x.loc[sin, "nombre"]]
    x.loc[x["activa"] == "", "activa"] = "SI"
    x.loc[~x["regla"].isin(REGLAS), "regla"] = R_MANO
    x["_orden"] = x["orden"].map(numero)
    return x.sort_values(["_orden", "nombre"]).drop(columns="_orden").reset_index(drop=True)


def nuevo_id_obra(nombre: str, usados: set[str]) -> str:
    base = re.sub(r"[^A-Z0-9]", "", _norm(nombre).upper())[:12] or "OS"
    i, cand = 1, base
    while cand in usados:
        i += 1
        cand = f"{base}{i}"
    return cand


def obras_activas(obras: pd.DataFrame | None) -> pd.DataFrame:
    o = normalizar_obras(obras)
    return o[o["activa"].map(_si)].reset_index(drop=True)


def obra_de_texto(obras: pd.DataFrame | None, texto: Any) -> str | None:
    """«OSDE 210», «I.P.S. SALTA», «SMG» → id de la obra social configurada (por sus nombres), o None."""
    c = _compacto(texto)
    if not c:
        return None
    mejor, largo = None, 0
    for r in obras_activas(obras).to_dict("records"):
        for alias in [r["nombre"], *[a for a in re.split(r"[,;/]", r["nombres"]) if a.strip()]]:
            a = _compacto(alias)
            if a and (c == a or c.startswith(a) or (len(a) >= 4 and a in c)) and len(a) > largo:
                mejor, largo = r["id"], len(a)
    return mejor


def validar_obras(o: pd.DataFrame) -> str:
    ids = set(o["id"])
    for r in o.to_dict("records"):
        if r["regla"] in DERIVADAS:
            if not r["base"] or r["base"] not in ids or r["base"] == r["id"]:
                return f"{r['nombre']}: elegí de qué obra social toma los valores."
            if r["regla"] == R_PORC and not _txt(r["porcentaje"]):
                return f"{r['nombre']}: poné el %."
    # sin ciclos (A = B, B = A)
    base = dict(zip(o["id"], o["base"]))
    regla = dict(zip(o["id"], o["regla"]))
    for i in ids:
        vistos, j = set(), i
        while regla.get(j) in DERIVADAS:
            if j in vistos:
                return "Hay obras sociales que se toman los valores entre sí."
            vistos.add(j)
            j = base.get(j, "")
    if o["nombre"].map(_norm).duplicated().any():
        return "Hay dos obras sociales con el mismo nombre."
    return ""


# ---------------------------------------------------------------------------
# Nomenclador (IPS y OSDE)
# ---------------------------------------------------------------------------
def normalizar_nomenclador(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = _tabla(raw, COLS_NOMENCLADOR)
    return x[(x["codigo"] != "") & (x["fuente"] != "")].reset_index(drop=True)


def _fila_nom(fuente: str, cod: Any, desc: Any, esp: Any = 0, ayu: Any = 0, ane: Any = 0, ins: Any = 0, gas: Any = 0,
              tot: Any = 0, nivel: Any = "", vig: Any = "", archivo: str = "") -> dict[str, Any]:
    def n(v: Any) -> float:
        return round(numero(v), 2)

    return {"fuente": fuente, "codigo": codigo(cod), "descripcion": re.sub(r"\s+", " ", _txt(desc)),
            "especialista": n(esp), "ayudante": n(ayu), "anestesista": n(ane),
            "instrumentadora": n(ins), "gastos": n(gas), "total": n(tot), "nivel": _txt(nivel).upper(),
            "vigencia": _iso(vig), "archivo": archivo}


def leer_ips(contenido: bytes, nombre: str = "") -> dict[str, Any]:
    """Nomenclador de IPS (.xls/.xlsx): «NOMENCLADOR AL dd/mm/aaaa», Codigo, Descripción, Especialista, Ayudante,
    Anestesista, Gastos, Total, Nivel. Internación: sólo Nivel 1."""
    filas = _filas_excel(contenido, nombre)
    vig = ""
    enc, cols = None, {}
    for i, f in enumerate(filas[:30]):
        txt = " ".join(_txt(v) for v in f)
        m = re.search(r"(\d{1,2}/\d{1,2}/\d{4})", txt)
        if m and not vig and "nomenclador" in _norm(txt):
            vig = m.group(1)
        t = [_norm(v) for v in f]
        if "codigo" in t and any(x.startswith("descripcion") for x in t):
            enc = i
            for j, v in enumerate(t):
                for k in ("codigo", "especialista", "ayudante", "anestesista", "gastos", "nivel"):
                    if v == k:
                        cols[k] = j
                if v.startswith("descripcion"):
                    cols["descripcion"] = j
                if v.startswith("total"):
                    cols["total"] = j
                    m = re.search(r"(\d{1,2}/\d{1,2}/\d{4})", " ".join(_txt(x) for x in f[j:j + 1]))
                    vig = vig or (m.group(1) if m else "")
            break
    if enc is None or not {"codigo", "total"} <= set(cols):
        return {"error": "No parece el nomenclador de IPS (falta Codigo / Total).", "filas": pd.DataFrame()}
    out = []
    for f in filas[enc + 1:]:
        def v(k: str) -> Any:
            j = cols.get(k)
            return f[j] if j is not None and j < len(f) else ""
        cod = codigo(v("codigo"))
        if not cod:
            continue
        nivel = _txt(v("nivel")).upper()
        if nivel and nivel != NIVEL_IPS:
            continue
        out.append(_fila_nom(IPS, cod, v("descripcion"), v("especialista"), v("ayudante"), v("anestesista"), 0,
                             v("gastos"), v("total"), nivel, vig, nombre))
    return {"error": "" if out else "El archivo no tiene códigos.", "fuente": IPS, "vigencia": _iso(vig),
            "filas": pd.DataFrame(out, columns=COLS_NOMENCLADOR[:-1])}


def leer_osde(contenido: bytes, nombre: str = "") -> dict[str, Any]:
    """Anexo de OSDE (.csv con «;»): Plan; Código; Descripción; Tipo; Honorarios Especialista; Cantidad de
    ayudantes; Honorarios Ayudante/s; Honorarios Anestesista; Honorarios Instrumentadora; Gastos; Total; Vigencia."""
    texto = None
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            texto = contenido.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if texto is None:
        return {"error": "No pude leer el archivo.", "filas": pd.DataFrame()}
    lineas = [l_ for l_ in texto.splitlines() if l_.strip()]
    if not lineas:
        return {"error": "El archivo está vacío.", "filas": pd.DataFrame()}
    sep = ";" if lineas[0].count(";") >= lineas[0].count(",") else ","
    enc_ = [_norm(c) for c in lineas[0].split(sep)]
    if "codigo" not in enc_ or "total" not in enc_:
        return {"error": "No parece un anexo de OSDE (falta Código / Total).", "filas": pd.DataFrame()}

    def col(*nombres: str) -> int | None:
        for n in nombres:
            for j, c in enumerate(enc_):
                if c == n or c.startswith(n):
                    return j
        return None

    ix = {"codigo": col("codigo"), "descripcion": col("descripcion"), "esp": col("honorarios especialista"),
          "ayu": col("honorarios ayudante"), "ane": col("honorarios anestesista"),
          "ins": col("honorarios instrumentadora"), "gas": col("gastos"), "tot": col("total"), "vig": col("vigencia")}
    out = []
    for l_ in lineas[1:]:
        f = l_.split(sep)

        def v(k: str) -> Any:
            j = ix.get(k)
            return f[j] if j is not None and j < len(f) else ""
        cod = codigo(v("codigo"))
        if not cod:
            continue
        out.append(_fila_nom(OSDE, cod, v("descripcion"), v("esp"), v("ayu"), v("ane"), v("ins"), v("gas"), v("tot"),
                             "", v("vig"), nombre))
    d = pd.DataFrame(out, columns=COLS_NOMENCLADOR[:-1])
    return {"error": "" if out else "El archivo no tiene códigos.", "fuente": OSDE,
            "vigencia": max(d["vigencia"]) if len(d) else "", "filas": d}


def leer_archivo(nombre: str, contenido: bytes) -> dict[str, Any]:
    """Reconoce si es el nomenclador de IPS o un anexo de OSDE."""
    n = nombre.lower()
    if n.endswith(".csv") or n.endswith(".txt"):
        return leer_osde(contenido, nombre)
    return leer_ips(contenido, nombre)


def _filas_excel(contenido: bytes, nombre: str = "") -> list[list[Any]]:
    if contenido[:4] == b"PK\x03\x04":
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        try:
            ws.reset_dimensions()
        except Exception:
            pass
        return [list(r) for r in ws.iter_rows(values_only=True)]
    import xlrd

    sh = xlrd.open_workbook(file_contents=contenido).sheet_by_index(0)
    return [sh.row_values(r) for r in range(sh.nrows)]


def unir_nomenclador(raw: pd.DataFrame | None, leido: dict[str, Any], *, ahora: str = "") -> pd.DataFrame:
    """Lo nuevo reemplaza al mismo código de la misma fuente; lo que no viene en el archivo queda (OSDE manda varios
    anexos)."""
    x = normalizar_nomenclador(raw)
    nuevo = leido["filas"].copy()
    nuevo["importado_el"] = ahora or _ahora()
    for c in COLS_NOMENCLADOR:
        nuevo[c] = nuevo[c].map(lambda v: f"{v:.2f}" if isinstance(v, float) else _txt(v))
    clave = set(zip(nuevo["fuente"], nuevo["codigo"]))
    x = x[[(f, c) not in clave for f, c in zip(x["fuente"], x["codigo"])]]
    return pd.concat([x, nuevo[COLS_NOMENCLADOR]], ignore_index=True)


def valor_codigo(n: pd.Series | dict[str, Any], componente: str) -> float:
    """VMR: el total. VM: los gastos (si el código no los separa —sólo total, sin honorarios— el total)."""
    tot = numero(n.get("total"))
    if componente != "gastos":
        return tot
    gas = numero(n.get("gastos"))
    if gas > 0:
        return gas
    hon = sum(numero(n.get(k)) for k in ("especialista", "ayudante", "anestesista", "instrumentadora"))
    return tot if hon == 0 else 0.0


def indice(nom: pd.DataFrame | None, fuente: str) -> dict[str, dict[str, Any]]:
    x = normalizar_nomenclador(nom)
    x = x[x["fuente"] == fuente]
    return {r["codigo"]: r for r in x.to_dict("records")}


def buscar(nom: pd.DataFrame | None, texto: str, fuente: str | None = None, n: int = 40) -> pd.DataFrame:
    x = normalizar_nomenclador(nom)
    if fuente:
        x = x[x["fuente"] == fuente]
    toks = _norm(texto).split()
    if toks:
        cod = codigo(texto)
        m = [bool(all(t in _norm(d) for t in toks) or (cod and c.startswith(cod)))
             for d, c in zip(x["descripcion"], x["codigo"])]
        x = x[m]
    return x.head(n).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Recetas (práctica × obra social → códigos)
# ---------------------------------------------------------------------------
def normalizar_recetas(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = _tabla(raw, COLS_RECETAS)
    x["codigo"] = x["codigo"].map(codigo)
    x = x[(x["practica_id"] != "") & (x["obra_id"] != "") & (x["codigo"] != "")]
    x["cantidad"] = x["cantidad"].map(lambda v: f"{numero(v) or 1:g}")
    return x.reset_index(drop=True)


def receta_valor(recetas: pd.DataFrame, practica_id: str, obra_id: str, idx: dict[str, dict[str, Any]],
                 componente: str) -> tuple[float | None, str, list[str]]:
    """(valor, vigencia más nueva de sus códigos, códigos que faltan en el archivo)."""
    r = recetas[(recetas["practica_id"] == practica_id) & (recetas["obra_id"] == obra_id)]
    if r.empty:
        return None, "", []
    total, vig, faltan = 0.0, "", []
    for c, q in zip(r["codigo"], r["cantidad"]):
        n = idx.get(c)
        if n is None:
            faltan.append(c)
            continue
        total += valor_codigo(n, componente) * (numero(q) or 1)
        vig = max(vig, n.get("vigencia") or "")
    if faltan and total == 0:
        return None, vig, faltan
    return round(total, 2), vig, faltan


# Prácticas de fertilidad sugeridas (VMR) con su receta para IPS y OSDE: un punto de partida que Ramiro revisa.
SUGERIDAS: dict[str, list[dict[str, Any]]] = {"VMR": [
    {"item": "FIV / ICSI", "nombres": "FIV, FIV ICSI, ICSI", IPS: [("110106", 1), ("110108", 1), ("110109", 1)],
     OSDE: [("110475", 1)]},
    {"item": "Aspiración folicular", "nombres": "ASPIRACION FOLICULAR, PUNCION FOLICULAR",
     IPS: [("110106", 1), ("110108", 1)], OSDE: [("110482", 1)]},
    {"item": "Transferencia embrionaria (TE)", "nombres": "TE, TRANSFERENCIA EMBRIONARIA", IPS: [("110109", 1)],
     OSDE: []},
    {"item": "Transferencia de criopreservados (TEC)", "nombres": "TEC", IPS: [("110110", 1)],
     OSDE: [("110484", 1)]},
    {"item": "Inseminación intrauterina (IIU)", "nombres": "IIU, INSEMINACION", IPS: [("110106", 1), ("110107", 1)],
     OSDE: [("110474", 1)]},
    {"item": "Ovodonación (FIV OVO)", "nombres": "FIV OVO, OVODONACION",
     IPS: [("110106", 1), ("110111", 1), ("110108", 1), ("110109", 1)], OSDE: [("110478", 1)]},
    {"item": "FIV con semen de donante (FIV SDA)", "nombres": "FIV SDA",
     IPS: [("110106", 1), ("110112", 1), ("110108", 1), ("110109", 1)], OSDE: [("110479", 1)]},
    {"item": "FIV OVO con semen de donante (FIV OVO SDA)", "nombres": "FIV OVO SDA", IPS: [], OSDE: [("110476", 1)]},
    {"item": "Criopreservación de embriones (por año)", "nombres": "CRIO, CRIOPRESERVACION, MANTENIMIENTO",
     IPS: [], OSDE: [("110480", 1)]},
    {"item": "Criopreservación de semen (por año)", "nombres": "CRIOPRESERVACION DE SEMEN", IPS: [],
     OSDE: [("110481", 1)]},
]}


def cargar_sugeridas(empresa: str, precios: pd.DataFrame | None, obras: pd.DataFrame | None,
                     recetas: pd.DataFrame | None, *, usuario: str = "") -> tuple[pd.DataFrame, pd.DataFrame, int]:
    """Agrega las prácticas sugeridas que falten (sin valores propios) y sus recetas de IPS / OSDE.
    → (precios, recetas, cuántas prácticas se agregaron)."""
    from vitae.modulos import presupuestos as pr

    p = pr.normalizar_precios(precios)
    r = normalizar_recetas(recetas)
    o = normalizar_obras(obras)
    obra_de = {fuente: list(o.loc[o["regla"] == regla, "id"]) for regla, fuente in FUENTE_DE_REGLA.items()}
    existentes = {_norm(i): pid for i, pid in zip(p["item"], p["id"])}
    nuevas_p, nuevas_r, n = [], [], 0
    sello = _ahora()
    for s_ in SUGERIDAS.get(empresa, []):
        pid = existentes.get(_norm(s_["item"]))
        if pid is None:
            pid = f"PP-{uuid.uuid4().hex[:8].upper()}"
            nuevas_p.append({c: "" for c in pr.COLS_PRECIOS} | {
                "id": pid, "categoria": "Práctica", "item": s_["item"], "nombres_practicas": s_["nombres"],
                "lleva_iva": "SI", "activo": "SI", "moneda": pr.USD, "actualizado_por": usuario,
                "actualizado_el": sello})
            n += 1
        for fuente in (IPS, OSDE):
            for oid in obra_de.get(fuente, []):
                if ((r["practica_id"] == pid) & (r["obra_id"] == oid)).any():
                    continue
                nuevas_r += [{"practica_id": pid, "obra_id": oid, "codigo": c, "cantidad": f"{q:g}"}
                             for c, q in s_[fuente]]
    p = pd.concat([p, pd.DataFrame(nuevas_p, columns=pr.COLS_PRECIOS)], ignore_index=True) if nuevas_p else p
    r = pd.concat([r, pd.DataFrame(nuevas_r, columns=COLS_RECETAS)], ignore_index=True) if nuevas_r else r
    return p[pr.COLS_PRECIOS], r, n


def guardar_recetas(recetas: pd.DataFrame | None, practica_id: str, obra_id: str, editado: pd.DataFrame) -> pd.DataFrame:
    """Reemplaza la receta de una práctica para una obra social (tabla Código / Cantidad)."""
    r = normalizar_recetas(recetas)
    r = r[~((r["practica_id"] == practica_id) & (r["obra_id"] == obra_id))]
    nuevas = [{"practica_id": practica_id, "obra_id": obra_id, "codigo": codigo(c), "cantidad": f"{numero(q) or 1:g}"}
              for c, q in zip(editado.get("Código", []), editado.get("Cantidad", [])) if codigo(c)]
    return pd.concat([r, pd.DataFrame(nuevas, columns=COLS_RECETAS)], ignore_index=True)


# ---------------------------------------------------------------------------
# Valores con vigencia
# ---------------------------------------------------------------------------
def normalizar_valores(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = _tabla(raw, COLS_VALORES)
    x["desde"] = x["desde"].map(_iso)
    return x[(x["practica_id"] != "") & (x["obra_id"] != "") & (x["desde"] != "")].reset_index(drop=True)


def anotar_valores(raw: pd.DataFrame | None, nuevos: list[dict[str, Any]], *, usuario: str = "",
                   ahora: str = "") -> pd.DataFrame:
    """Agrega valores (práctica, obra social, valor, desde); el mismo práctica × obra × desde se reemplaza."""
    x = normalizar_valores(raw)
    if not nuevos:
        return x
    sello = ahora or _ahora()
    n = pd.DataFrame([{"practica_id": v["practica_id"], "obra_id": v["obra_id"], "valor": f"{float(v['valor']):.2f}",
                       "desde": _iso(v["desde"]), "origen": _txt(v.get("origen")), "usuario": usuario,
                       "creado_el": sello} for v in nuevos], columns=COLS_VALORES)
    clave = set(zip(n["practica_id"], n["obra_id"], n["desde"]))
    x = x[[(a, b, c) not in clave for a, b, c in zip(x["practica_id"], x["obra_id"], x["desde"])]]
    return pd.concat([x, n], ignore_index=True)


class Lista:
    """Todo lo necesario para saber el valor de una práctica para una obra social en una fecha."""

    def __init__(self, empresa: str, precios: pd.DataFrame | None, obras: pd.DataFrame | None,
                 recetas: pd.DataFrame | None, valores: pd.DataFrame | None, nomenclador: pd.DataFrame | None = None):
        from vitae.modulos import presupuestos as pr

        self.empresa = empresa
        self.componente = COMPONENTE.get(empresa, "total")
        self.precios = pr.normalizar_precios(precios)
        self.obras = normalizar_obras(obras)
        self.recetas = normalizar_recetas(recetas)
        self.valores = normalizar_valores(valores)
        self.nom = normalizar_nomenclador(nomenclador)
        self._obra = {r["id"]: r for r in self.obras.to_dict("records")}
        v = self.valores.assign(_v=self.valores["valor"].map(numero))
        self._hist: dict[tuple[str, str], list[tuple[str, float]]] = {}
        for p, o, d, val in sorted(zip(v["practica_id"], v["obra_id"], v["desde"], v["_v"]), key=lambda t: t[2]):
            self._hist.setdefault((p, o), []).append((d, val))

    def obra(self, obra_id: str) -> dict[str, Any] | None:
        return self._obra.get(obra_id)

    def guardado(self, practica_id: str, obra_id: str, f: Any = None) -> tuple[float | None, str]:
        h = self._hist.get((practica_id, obra_id), [])
        lim = _iso(f) if f is not None else "9999-12-31"
        ok = [(d, v) for d, v in h if d <= lim]
        return (ok[-1][1], ok[-1][0]) if ok else (None, "")

    def valor(self, practica_id: str, obra_id: str, f: Any = None, _prof: int = 0) -> tuple[float | None, str]:
        """(valor vigente a la fecha, desde cuándo). Las derivadas se calculan de su base."""
        o = self._obra.get(obra_id)
        if o is None or _prof > 6:
            return None, ""
        if o["regla"] in DERIVADAS:
            v, d = self.valor(practica_id, o["base"], f, _prof + 1)
            if v is None:
                return None, ""
            if o["regla"] == R_PORC:
                v = round(v * (1 + numero(o["porcentaje"]) / 100), 2)
            return v, d
        return self.guardado(practica_id, obra_id, f)

    def historia(self, practica_id: str, obra_id: str) -> list[tuple[str, float]]:
        o = self._obra.get(obra_id)
        if o is None:
            return []
        if o["regla"] in DERIVADAS:
            base = self.historia(practica_id, o["base"])
            k = 1 + numero(o["porcentaje"]) / 100 if o["regla"] == R_PORC else 1
            return [(d, round(v * k, 2)) for d, v in base]
        return self._hist.get((practica_id, obra_id), [])

    # -- archivos --------------------------------------------------------------
    def recalcular(self, fuente: str, nom: pd.DataFrame | None = None, *,
                   solo: set[str] | None = None) -> tuple[list[dict[str, Any]], pd.DataFrame]:
        """Valores nuevos de las obras sociales que se actualizan con el archivo de ``fuente`` (IPS / OSDE): para
        cada práctica con receta. → (valores para anotar, detalle antes / ahora para mostrar)."""
        idx = indice(nom if nom is not None else self.nom, fuente)
        nuevos, det = [], []
        for o in self.obras.to_dict("records"):
            if FUENTE_DE_REGLA.get(o["regla"]) != fuente:
                continue
            for pid in sorted(set(self.recetas.loc[self.recetas["obra_id"] == o["id"], "practica_id"])):
                if solo is not None and pid not in solo:
                    continue
                v, vig, faltan = receta_valor(self.recetas, pid, o["id"], idx, self.componente)
                antes, _ = self.guardado(pid, o["id"])
                det.append({"practica_id": pid, "Práctica": self.nombre_practica(pid), "Obra social": o["nombre"],
                            "Antes": antes, "Ahora": v, "Vigencia": vig,
                            "Faltan códigos": ", ".join(faltan)})
                if v is None or not vig:
                    continue
                prev = self.guardado(pid, o["id"], vig)[0]
                if prev is not None and abs(prev - v) < 0.005:
                    continue
                nuevos.append({"practica_id": pid, "obra_id": o["id"], "valor": v, "desde": vig,
                               "origen": f"{fuente} {vig[:7]}"})
        d = pd.DataFrame(det, columns=["practica_id", "Práctica", "Obra social", "Antes", "Ahora", "Vigencia",
                                       "Faltan códigos"])
        if len(d):
            d["Aumento %"] = [((a2 / a1 - 1) * 100) if a1 and a2 else None for a1, a2 in zip(d["Antes"], d["Ahora"])]
        return nuevos, d

    def nombre_practica(self, pid: str) -> str:
        p = self.precios[self.precios["id"] == pid]
        return f"{p['item'].iloc[0]}" if len(p) else pid

    # -- tabla ancha -----------------------------------------------------------
    def tabla(self, f: Any = None, cotizacion: float | None = None) -> pd.DataFrame:
        """Una fila por práctica: Particular (US$) y su $ al blue de hoy, No convenidas (US$, sin IVA) y su $ de hoy
        (× 1,21, IVA incluido), y una columna en $ por obra social activa (vigente). Una fila vieja cargada en $ se
        muestra pasada a US$ con la cotización (``_en_pesos`` la marca)."""
        from vitae.modulos import presupuestos as pr

        p = self.precios
        viejo = (p["moneda"] != pr.USD).to_numpy()
        cot = float(cotizacion or 0.0)

        def usd(col: str) -> list[float | None]:
            out: list[float | None] = []
            for v, vj in zip(p[col].map(numero), viejo):
                if not v:
                    out.append(None)
                elif vj:
                    out.append(round(v / cot, 2) if cot else None)
                else:
                    out.append(round(v, 2))
            return out

        hoy = [pr.en_pesos_hoy(r, cot or None) for r in p.to_dict("records")]
        t = pd.DataFrame({"_id": p["id"].astype(str), "Categoría": p["categoria"].astype(str),
                          "Ítem": p["item"].astype(str),
                          "Particular": pd.Series(usd("precio_particular"), dtype=float),
                          "Particular $": pd.Series([h[0] for h in hoy], dtype=float),
                          "No convenidas": pd.Series(usd("precio_no_convenida"), dtype=float),
                          "No convenidas $": pd.Series([h[1] for h in hoy], dtype=float),
                          "Lleva IVA": p["lleva_iva"].map(_si).astype(bool),
                          "Nombres en Prácticas": p["nombres_practicas"].astype(str),
                          "Activo": p["activo"].map(_si).astype(bool),
                          "_en_pesos": pd.Series(viejo & ((p["precio_particular"].map(numero) > 0)
                                                          | (p["precio_no_convenida"].map(numero) > 0)).to_numpy(),
                                                 dtype=bool)})
        for o in obras_activas(self.obras).to_dict("records"):
            t[o["nombre"]] = [self.valor(pid, o["id"], f)[0] for pid in t["_id"]]
            t[o["nombre"]] = t[o["nombre"]].astype(float)
        return t

    def comparar(self, base_id: str, f: Any = None) -> pd.DataFrame:
        """Cada obra social contra una (en %), y la más alta / más baja de cada práctica."""
        t = self.tabla(f)
        activas = obras_activas(self.obras)
        nombres = list(activas["nombre"])
        b = self._obra.get(base_id)
        out = t[["Categoría", "Ítem"] + nombres].copy()
        if b is not None and b["nombre"] in t.columns:
            for n in nombres:
                if n != b["nombre"]:
                    out[f"{n} vs {b['nombre']} %"] = [((v / w - 1) * 100) if pd.notna(v) and pd.notna(w) and w else None
                                                      for v, w in zip(t[n], t[b["nombre"]])]
        vals = t[nombres].astype(float)
        out["Más alta"] = [vals.iloc[i].idxmax() if vals.iloc[i].notna().any() else "" for i in range(len(vals))]
        out["Más baja"] = [vals.iloc[i].idxmin() if vals.iloc[i].notna().any() else "" for i in range(len(vals))]
        return out

    def aumentos(self) -> pd.DataFrame:
        """Por obra social, cada vigencia nueva: cuánto aumentó (mediana de sus prácticas) contra la anterior."""
        filas = []
        for o in self.obras.to_dict("records"):
            por_fecha: dict[str, list[float]] = {}
            for pid in self.precios["id"]:
                h = self.historia(pid, o["id"])
                for (d0, v0), (d1, v1) in zip(h, h[1:]):
                    if v0:
                        por_fecha.setdefault(d1, []).append((v1 / v0 - 1) * 100)
            for d, l_ in sorted(por_fecha.items()):
                filas.append({"Obra social": o["nombre"], "Desde": pd.Timestamp(d), "Prácticas": len(l_),
                              "Aumento %": float(pd.Series(l_).median())})
        return pd.DataFrame(filas, columns=["Obra social", "Desde", "Prácticas", "Aumento %"])

    # -- prácticas ----------------------------------------------------------------
    def practica_de_texto(self, procedimiento: Any) -> str | None:
        """Procedimiento de Prácticas («FIV», «TE», «Aspiración folicular») → id de la práctica de la lista (por sus
        nombres en Prácticas, o su nombre)."""
        c = _norm(procedimiento)
        if not c:
            return None
        toks = frozenset(c.split())
        for p in self.precios[self.precios["activo"].map(_si)].to_dict("records"):
            nombres = [n for n in re.split(r"[,;/]", p.get("nombres_practicas") or "") if n.strip()] or [p["item"]]
            for n in nombres:
                if _norm(n) == c or frozenset(_norm(n).split()) == toks:
                    return p["id"]
        return None

    def convenido(self, procedimiento: Any, obra_social: Any, f: Any = None) -> dict[str, Any] | None:
        """Valor convenido vigente para un renglón de Prácticas, o None."""
        oid = obra_de_texto(self.obras, obra_social)
        pid = self.practica_de_texto(procedimiento)
        if not oid or not pid:
            return None
        v, desde = self.valor(pid, oid, f)
        if v is None:
            return None
        return {"valor": v, "desde": desde, "obra": self._obra[oid]["nombre"], "practica": self.nombre_practica(pid)}


def aumento(lista: Lista, obra_id: str, porcentaje: float, desde: Any) -> list[dict[str, Any]]:
    """Swiss Medical: todas sus prácticas suben un % desde una fecha (sobre el valor vigente a esa fecha)."""
    nuevos = []
    for pid in lista.precios["id"]:
        v, _ = lista.guardado(pid, obra_id, desde)
        if v:
            nuevos.append({"practica_id": pid, "obra_id": obra_id, "valor": round(v * (1 + porcentaje / 100), 2),
                           "desde": _iso(desde), "origen": f"Aumento {porcentaje:g} %"})
    return nuevos


def cambios_a_mano(lista: Lista, editado: pd.DataFrame, desde: Any) -> list[dict[str, Any]]:
    """Las columnas de obras sociales que se cargan a mano (A mano / Aumento mensual) editadas en la tabla."""
    nuevos = []
    for o in obras_activas(lista.obras).to_dict("records"):
        if o["regla"] not in (R_MANO, R_AUMENTO) or o["nombre"] not in editado.columns:
            continue
        for pid, v in zip(editado["_id"], editado[o["nombre"]]):
            if not _txt(pid) or v is None or (isinstance(v, float) and pd.isna(v)):
                continue
            v = numero(v)
            antes, _ = lista.guardado(_txt(pid), o["id"], desde)
            if v > 0 and (antes is None or abs(antes - v) >= 0.005):
                nuevos.append({"practica_id": _txt(pid), "obra_id": o["id"], "valor": v, "desde": _iso(desde),
                               "origen": "A mano"})
    return nuevos


# ---------------------------------------------------------------------------
# Control de Prácticas (facturado por debajo del convenido)
# ---------------------------------------------------------------------------
def control(lista: Lista, d: pd.DataFrame, *, tolerancia: float = 1.0) -> pd.DataFrame:
    """Renglones de Prácticas (preparadas con ``control_facturacion.preparar``) facturados por debajo del valor
    convenido vigente a la fecha de la prestación."""
    cols = ["Fecha", "Paciente", "Obra social", "Procedimiento", "N° factura", "Facturado", "Convenido", "Diferencia",
            "Vigente desde"]
    if d is None or d.empty:
        return pd.DataFrame(columns=cols)
    x = d[~d["_cancelado"] & (d["_monto"] > 0)] if "_cancelado" in d.columns else d
    filas = []
    cache: dict[tuple[str, str, str], dict[str, Any] | None] = {}
    for r in x.to_dict("records"):
        f = r.get("_prestacion")
        k = (_txt(r.get("_procedimiento")), _txt(r.get("_obra_social")), _iso(f))
        if k not in cache:
            cache[k] = lista.convenido(k[0], k[1], f if pd.notna(f) else None)
        c = cache[k]
        if not c:
            continue
        monto = float(r.get("_monto") or 0)
        if monto < c["valor"] - tolerancia:
            filas.append({"Fecha": f, "Paciente": r.get("_paciente", ""), "Obra social": r.get("_obra_social", ""),
                          "Procedimiento": r.get("_procedimiento", ""), "N° factura": r.get("_numero_factura", ""),
                          "Facturado": monto, "Convenido": c["valor"], "Diferencia": round(c["valor"] - monto, 2),
                          "Vigente desde": pd.Timestamp(c["desde"]) if c["desde"] else pd.NaT})
    return pd.DataFrame(filas, columns=cols).sort_values("Fecha", ascending=False).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Para Prácticas (importe sugerido): la lista de la empresa desde la base
# ---------------------------------------------------------------------------
_CACHE: dict[str, tuple[float, Lista]] = {}


def lista_de(empresa: str | None, leer: Callable[[str], Any] | None = None, *, segundos: int = 60) -> Lista | None:
    """La lista de precios de VMR / VM (con caché corta). None si no se puede leer o está vacía."""
    import time

    emp = str(empresa or "").upper()
    if emp not in COMPONENTE:
        return None
    c = _CACHE.get(emp)
    if c and time.time() - c[0] < segundos and leer is None:
        return c[1]
    try:
        if leer is None:
            from vitae.core.database import get_df as leer  # type: ignore[no-redef]
        t = tablas(emp)

        def _l(n: str) -> pd.DataFrame | None:
            try:
                v = leer(n)
                return v if isinstance(v, pd.DataFrame) else None
            except Exception:
                return None
        precios = _l(t["precios"])
        if precios is None or precios.empty:
            return None
        lst = Lista(emp, precios, _l(t["obras"]), _l(t["recetas"]), _l(t["valores"]))
    except Exception:
        return None
    _CACHE[emp] = (time.time(), lst)
    return lst


def olvidar() -> None:
    _CACHE.clear()
