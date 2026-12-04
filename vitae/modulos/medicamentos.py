"""Medicamentos Fertilidad (VMR): stock por lote, ingresos, entregas, préstamos y precios.

Como las planillas STOCK GENERAL / ENTREGA DE MEDICAMENTOS / PRECIOS, pero todo vinculado:

- **Stock**: no se escribe a mano; sale de los movimientos (``med_movimientos``) por medicamento, grupo
  (FIV óvulos propios / Ovodonación / Sobrantes) y lote, con su vencimiento. Los movimientos con
  ``historico`` (ingresos y entregas viejos importados) no cuentan para el stock: el stock de la planilla
  entra como «Stock inicial».
- **Ingresos**: cada factura de proveedor se crea sola en Proveedores VMR (o se vincula si ya está).
  Si el ingreso no tiene valor (lo cargó alguien que no ve costos), queda para completar.
- **Entregas**: Particular (cobro en efectivo $/US$ o Mercado Pago → Caja Administración con recibo y rubro
  «Medicación»; banco → sólo anotado, figura con el extracto de Banco Macro VMR),
  OSDE (sólo registro: consumo por paciente y costo), Préstamo (la paciente lo devuelve con el mismo
  medicamento; aviso a los 7 días) y Uso interno. El lote lo propone la app: el que vence primero.
- **Precios**: costo a 30 / 60 / 90 días, % y precio de venta (sugerido = costo de referencia + %,
  redondeado a $ 500 para arriba), precio farmacia y Kairos como referencia.
"""
from __future__ import annotations

import io
import re
import unicodedata
import uuid
from datetime import date, datetime
from typing import Any

import pandas as pd

TABLA = "med_movimientos"
TABLA_CATALOGO = "med_catalogo"
TABLA_PRECIOS = "med_precios_historial"

FIV, OVO, SOBRANTES = "FIV óvulos propios", "Ovodonación", "Sobrantes"
GRUPOS = [FIV, OVO, SOBRANTES]
_COL_MIN = {FIV: "minimo_fiv", OVO: "minimo_ovodonacion", SOBRANTES: "minimo_sobrantes"}

STOCK_INICIAL, INGRESO, ENTREGA, PRESTAMO, DEVOLUCION, AJUSTE, TRASPASO, CONTROL = (
    "Stock inicial", "Ingreso", "Entrega", "Préstamo", "Devolución", "Ajuste", "Traspaso", "Control")
PARTICULAR, OSDE, USO_INTERNO, SIN_DATO = "Particular", "OSDE", "Uso interno", "Sin dato"
MODALIDADES = [PARTICULAR, OSDE, PRESTAMO, USO_INTERNO]
EFECTIVO, EFECTIVO_USD, MERCADO_PAGO, BANCO = "Efectivo", "Efectivo en dólares", "Mercado Pago", "Banco"
FORMAS_COBRO = [EFECTIVO, EFECTIVO_USD, MERCADO_PAGO, BANCO]
REF_BANCO = "Banco Macro (extracto)"  # cobrado por banco: no se escribe en ningún lado, figura con el extracto
TABLA_CAJA_VMR = "caja_vmr"  # el efectivo de medicación entra en Caja VMR → Efectivo (parte Efectivo Medicación)
ACTIVO, ANULADO = "Activo", "Anulado"
DIAS_PRESTAMO = 7
ORIGEN_PLANILLA = "Planilla"
TABLA_BANCO = "banco_macro_vmr"
TABLA_CC = "cuenta_corriente_vmr"

COLS_CATALOGO = ["id", "nombre", "proveedor", "costo_30", "costo_60", "costo_90", "porcentaje", "precio_venta",
                 "precio_farmacia", "precio_kairos", "fecha_precio", "minimo_fiv", "minimo_ovodonacion",
                 "minimo_sobrantes", "observacion", "activo"]
COLS_MOV = ["id", "fecha", "tipo", "med_id", "medicamento", "grupo", "lote", "vencimiento", "cantidad", "paciente",
            "modalidad", "precio_unitario", "costo_unitario", "importe", "forma_cobro", "ref_cobro", "proveedor",
            "factura", "ref_cc", "entrega_id", "remito", "devolver_antes", "prestamo_ref", "historico", "origen",
            "estado", "motivo", "observaciones", "usuario", "creado_el"]
COLS_PRECIOS = ["fecha", "med_id", "medicamento", "campo", "antes", "despues", "usuario"]
_PRECIOS = ["costo_30", "costo_60", "costo_90", "porcentaje", "precio_venta", "precio_farmacia", "precio_kairos"]
_SALIDAS = {ENTREGA, PRESTAMO}


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def _txt(v: Any) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _sin_acentos(v: Any) -> str:
    t = unicodedata.normalize("NFKD", _txt(v))
    return "".join(c for c in t if not unicodedata.combining(c))


def numero(v: Any) -> float:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    t = _txt(v).replace("$", "").replace(" ", "").replace("%", "")
    if not t or t in {"-", "—"}:
        return 0.0
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif t.count(".") > 1 or re.fullmatch(r"-?\d{1,3}\.\d{3}", t):
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return 0.0


def pesos(v: float, dec: int = 2) -> str:
    s = f"{abs(v):,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if v < 0 else ''}$ {s}"


def _iso(v: Any) -> str:
    f = fecha(v)
    return f.strftime("%Y-%m-%d") if pd.notna(f) else ""


def fecha(v: Any) -> pd.Timestamp:
    """«17-12-25», «5-12-25», «2026-11-30», fecha de Excel → día."""
    if isinstance(v, (datetime, date, pd.Timestamp)):
        return pd.Timestamp(v).normalize()
    t = _txt(v)
    if not t:
        return pd.NaT
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", t):
        return pd.to_datetime(t[:10], errors="coerce")
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", t)
    if m:
        d, mo, a = (int(x) for x in m.groups())
        a = a + 2000 if a < 100 else a
        try:
            return pd.Timestamp(a, mo, d)
        except ValueError:
            return pd.NaT
    return pd.to_datetime(t, dayfirst=True, errors="coerce")


def vencimiento(v: Any) -> pd.Timestamp:
    """«12-25» / «8-27» = fin de ese mes; «30-4-26» / «31-10-26» = ese día."""
    if isinstance(v, (datetime, date, pd.Timestamp)):
        return pd.Timestamp(v).normalize()
    t = re.sub(r"\(.*?\)", "", _txt(v)).strip()
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{2,4})", t)
    if m:
        mo, a = int(m.group(1)), int(m.group(2))
        a = a + 2000 if a < 100 else a
        if 1 <= mo <= 12:
            return pd.Timestamp(a, mo, 1) + pd.offsets.MonthEnd(0)
        return pd.NaT
    return fecha(t)


def _venc_txt(v: Any) -> str:
    f = pd.to_datetime(v, errors="coerce") if not isinstance(v, pd.Timestamp) else v
    if pd.isna(f):
        return ""
    return f.strftime("%m/%Y") if (f + pd.Timedelta(days=1)).day == 1 else f.strftime("%d/%m/%Y")


def _ahora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _nuevo_id(prefijo: str = "MED") -> str:
    return f"{prefijo}-{uuid.uuid4().hex[:10].upper()}"


# ---------------------------------------------------------------------------
# Catálogo y nombres
# ---------------------------------------------------------------------------
def _numeros(nombre: str) -> list[str]:
    out = []
    for n in re.findall(r"\d+(?:[.,]\d+)?", _txt(nombre)):
        if re.fullmatch(r"\d{1,3}\.\d{3}", n):  # 6.500 UI
            n = n.replace(".", "")
        v = float(n.replace(",", "."))
        out.append(f"{v:g}")
    return out


def marca(nombre: str) -> str:
    for tok in re.findall(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]+", _sin_acentos(nombre).upper()):
        if len(tok) >= 3:
            return re.sub(r"(.)\1+", r"\1", tok)  # LIFECELL = LIFECEL, FOLLITIME = FOLITIME
    return ""


def normalizar_catalogo(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    for c in COLS_CATALOGO:
        if c not in x.columns:
            x[c] = ""
    x = x[COLS_CATALOGO + [c for c in x.columns if c not in COLS_CATALOGO]].fillna("").astype(str)
    x = x[(x["id"].str.strip() != "") & (x["nombre"].str.strip() != "")].reset_index(drop=True)
    x["activo"] = x["activo"].where(x["activo"].str.strip() != "", "SI")
    return x


def buscar_med(cat: pd.DataFrame, nombre: str, *, usados: set[str] | None = None) -> str | None:
    """Id del medicamento del catálogo que corresponde a ese nombre (marca + números), o None."""
    if cat.empty or not _txt(nombre):
        return None
    usados = usados or set()
    m, nums = marca(nombre), _numeros(nombre)
    exacto = cat[cat["nombre"].map(lambda n: _sin_acentos(n).upper().strip()) == _sin_acentos(nombre).upper().strip()]
    if len(exacto):
        return exacto.iloc[0]["id"]
    cand = cat[cat["nombre"].map(marca) == m] if m else cat.iloc[0:0]
    cand = cand[~cand["id"].isin(usados)]
    if cand.empty:
        return None
    cn = cand["nombre"].map(_numeros)
    igual = cand[cn.map(lambda n: n == nums)]
    if len(igual) == 1:
        return igual.iloc[0]["id"]
    primero = cand[cn.map(lambda n: bool(n) and bool(nums) and n[0] == nums[0])]
    if len(primero) == 1:
        return primero.iloc[0]["id"]
    # «MENOPUR 75 UI X 1» va con «MENOPUR 75 UI.» y no con «MENOPUR 75 UI X 5»
    compat = primero[primero["nombre"].map(_numeros).map(lambda n: n == nums[:len(n)] or nums == n[:len(nums)])]
    if len(compat) == 1:
        return compat.iloc[0]["id"]
    comodin = cand[cn.map(lambda n: not n or not nums)]
    if len(comodin) == 1 and (not nums or len(cand) == 1 or not cn.map(bool).any()):
        return comodin.iloc[0]["id"]
    return None


def alta_catalogo(cat: pd.DataFrame, nombre: str, **datos: Any) -> tuple[pd.DataFrame, str]:
    x = normalizar_catalogo(cat)
    fila = {c: "" for c in x.columns}
    fila.update({"id": _nuevo_id("MC"), "nombre": re.sub(r"\s+", " ", _txt(nombre)).strip().upper(), "activo": "SI"})
    fila.update({k: _txt(v) for k, v in datos.items() if k in fila})
    return pd.concat([x, pd.DataFrame([fila], columns=x.columns)], ignore_index=True), fila["id"]


def costo_referencia(f: pd.Series | dict[str, Any]) -> float:
    for c in ("costo_90", "costo_60", "costo_30"):
        v = numero(f.get(c))
        if v > 0:
            return v
    return 0.0


def precio_sugerido(f: pd.Series | dict[str, Any], redondeo: int = 500) -> float:
    """Costo de referencia (90 días, si no 60, si no 30) + %, redondeado para arriba."""
    base = costo_referencia(f)
    if base <= 0:
        return 0.0
    v = base * (1 + numero(f.get("porcentaje")) / 100)
    return float(-(-v // redondeo) * redondeo) if redondeo else round(v, 2)


def margen(f: pd.Series | dict[str, Any]) -> float | None:
    base, venta = costo_referencia(f), numero(f.get("precio_venta"))
    return round((venta / base - 1) * 100, 1) if base > 0 and venta > 0 else None


def cambiar_precios(cat: pd.DataFrame, hist: pd.DataFrame | None, cambios: dict[str, dict[str, Any]], *,
                    usuario: str) -> tuple[pd.DataFrame, pd.DataFrame, int]:
    """Cambia precios (id → {campo: valor}) y deja el antes / después en el historial."""
    x = normalizar_catalogo(cat)
    h = hist.copy() if isinstance(hist, pd.DataFrame) else pd.DataFrame(columns=COLS_PRECIOS)
    filas, n = [], 0
    hoy = date.today().isoformat()
    for mid, campos in cambios.items():
        sel = x.index[x["id"] == mid]
        if not len(sel):
            continue
        i = sel[0]
        for campo, v in campos.items():
            if campo not in _PRECIOS:
                continue
            nuevo = f"{numero(v):.2f}" if numero(v) else ""
            if numero(x.at[i, campo]) == numero(nuevo):
                continue
            filas.append({"fecha": _ahora(), "med_id": mid, "medicamento": x.at[i, "nombre"], "campo": campo,
                          "antes": x.at[i, campo], "despues": nuevo, "usuario": usuario})
            x.at[i, campo] = nuevo
            x.at[i, "fecha_precio"] = hoy
            n += 1
    if filas:
        h = pd.concat([h, pd.DataFrame(filas)], ignore_index=True)
    return x, h.fillna("").astype(str), n


COLS_TABLA_PRECIOS = {"Costo 30 días": "costo_30", "Costo 60 días": "costo_60", "Costo 90 días": "costo_90",
                      "%": "porcentaje", "Precio de venta": "precio_venta", "Farmacia": "precio_farmacia",
                      "Kairos": "precio_kairos"}


def editar_lista_precios(cat: pd.DataFrame, hist: pd.DataFrame | None, mov: pd.DataFrame | None,
                         editado: pd.DataFrame, mostrados: list[str], *, usuario: str
                         ) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, int], str]:
    """La tabla de precios editada entera: nombre, proveedor y precios de cada medicamento; renglones nuevos = alta en
    el catálogo; renglones borrados (de los ``mostrados``) = se sacan del catálogo, o se desactivan si tienen
    movimientos (para no perder el historial del stock). → (catálogo, historial, cuántos, error)."""
    x = normalizar_catalogo(cat)
    ids_ed = [_txt(i) for i in editado.get("_id", pd.Series(dtype=object))]
    nombres = [re.sub(r"\s+", " ", _txt(n)).strip().upper() for n in editado.get("Medicamento", [])]
    usados = [n for n in nombres if n]
    if len(set(usados)) != len(usados):
        return x, hist if isinstance(hist, pd.DataFrame) else pd.DataFrame(columns=COLS_PRECIOS), {}, \
            "Hay dos medicamentos con el mismo nombre."
    otros = set(x.loc[~x["id"].isin(mostrados), "nombre"].str.upper())  # los inactivos no se muestran
    repetidos = [n for n in usados if n in otros]
    if repetidos:
        return x, hist if isinstance(hist, pd.DataFrame) else pd.DataFrame(columns=COLS_PRECIOS), {}, \
            f"«{repetidos[0]}» ya está en el catálogo (desactivado)."
    cuenta = {"nombres": 0, "precios": 0, "nuevos": 0, "borrados": 0, "desactivados": 0}
    cambios: dict[str, dict[str, Any]] = {}
    for r, mid, nom in zip(editado.to_dict("records"), ids_ed, nombres):
        if not nom:
            continue
        precios = {campo: r.get(col) for col, campo in COLS_TABLA_PRECIOS.items() if col in r}
        precios = {k: (0 if v is None or (isinstance(v, float) and pd.isna(v)) else v) for k, v in precios.items()}
        prov = _txt(r.get("Proveedor"))
        if mid and mid in set(x["id"]):
            i = x.index[x["id"] == mid][0]
            if x.at[i, "nombre"] != nom or x.at[i, "proveedor"] != prov:
                cuenta["nombres"] += 1
            x.at[i, "nombre"], x.at[i, "proveedor"] = nom, prov
            cambios[mid] = precios
        else:
            x, nid = alta_catalogo(x, nom, proveedor=prov, **{k: (f"{numero(v):.2f}" if numero(v) else "")
                                                               for k, v in precios.items()})
            if any(numero(v) for v in precios.values()):
                x.loc[x["id"] == nid, "fecha_precio"] = date.today().isoformat()
            cuenta["nuevos"] += 1
    x, h, n = cambiar_precios(x, hist, cambios, usuario=usuario)
    cuenta["precios"] = n
    m = normalizar_mov(mov)
    con_mov = set(m["med_id"])
    for mid in set(mostrados) - set(i for i in ids_ed if i):
        if mid in con_mov:
            x.loc[x["id"] == mid, "activo"] = "NO"
            cuenta["desactivados"] += 1
        else:
            x = x[x["id"] != mid]
            cuenta["borrados"] += 1
    return x.reset_index(drop=True), h, cuenta, ""


def unir_medicamentos(cat: pd.DataFrame, mov: pd.DataFrame | None, queda: str, sale: str) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    """Dos nombres que son el mismo medicamento: los movimientos pasan a ``queda`` y ``sale`` se borra."""
    x = normalizar_catalogo(cat)
    if queda == sale or queda not in set(x["id"]) or sale not in set(x["id"]):
        return x, normalizar_mov(mov), "Elegí dos medicamentos distintos."
    m = normalizar_mov(mov)
    nombre = x.set_index("id").at[queda, "nombre"]
    sel = m["med_id"] == sale
    m.loc[sel, "med_id"], m.loc[sel, "medicamento"] = queda, nombre
    a, b = x.index[x["id"] == queda][0], x.index[x["id"] == sale][0]
    for c in COLS_CATALOGO:  # completa lo que le falte al que queda
        if c not in ("id", "nombre") and not _txt(x.at[a, c]) and _txt(x.at[b, c]):
            x.at[a, c] = x.at[b, c]
    return x.drop(index=b).reset_index(drop=True), m, ""


# ---------------------------------------------------------------------------
# Movimientos y stock
# ---------------------------------------------------------------------------
def normalizar_mov(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    for c in COLS_MOV:
        if c not in x.columns:
            x[c] = ""
    x = x[COLS_MOV + [c for c in x.columns if c not in COLS_MOV]].fillna("").astype(str)
    x = x[x["id"].str.strip() != ""].reset_index(drop=True)
    x["estado"] = x["estado"].where(x["estado"].str.strip() != "", ACTIVO)
    return x


def preparar(raw: pd.DataFrame | None) -> pd.DataFrame:
    d = normalizar_mov(raw)
    d["_fecha"] = pd.to_datetime(d["fecha"].map(fecha), errors="coerce")
    d["_venc"] = pd.to_datetime(d["vencimiento"], errors="coerce")
    d["_cant"] = d["cantidad"].map(numero).astype(float)
    d["_precio"] = d["precio_unitario"].map(numero).astype(float)
    d["_costo"] = d["costo_unitario"].map(numero).astype(float)
    d["_importe"] = d["importe"].map(numero).astype(float)
    d["_activo"] = (d["estado"] != ANULADO).astype(bool)
    d["_historico"] = d["historico"].str.upper().isin(["SI", "SÍ", "TRUE", "1"]).astype(bool)
    d["_cuenta"] = (d["_activo"] & ~d["_historico"]).astype(bool)
    d["_mes"] = d["_fecha"].dt.strftime("%Y-%m").fillna("")
    return d


def lotes(d: pd.DataFrame) -> pd.DataFrame:
    """Stock por medicamento, grupo, lote y vencimiento (sólo lo que queda > 0)."""
    x = d[d["_cuenta"]] if "_cuenta" in d.columns else preparar(d)
    if x.empty:
        return pd.DataFrame(columns=["med_id", "medicamento", "grupo", "lote", "vencimiento", "venc_ts", "cantidad"])
    g = x.groupby(["med_id", "grupo", "lote", "vencimiento"], dropna=False).agg(
        cantidad=("_cant", "sum"), medicamento=("medicamento", "last")).reset_index()
    g = g[g["cantidad"] > 0.0001].copy()
    g["venc_ts"] = pd.to_datetime(g["vencimiento"], errors="coerce")
    return g.sort_values(["medicamento", "grupo", "venc_ts"], na_position="last").reset_index(drop=True)


def stock(d: pd.DataFrame, cat: pd.DataFrame, hoy: date | None = None, dias_aviso: int = 90) -> pd.DataFrame:
    """Una fila por medicamento y grupo: cantidad, próximo vencimiento, lotes, mínimo y estado."""
    hoy_ts = pd.Timestamp(hoy or date.today())
    c = normalizar_catalogo(cat).set_index("id")
    lt = lotes(d)
    filas = []
    claves = {(m, g) for m, g in zip(lt["med_id"], lt["grupo"])}
    for mid, f in c.iterrows():  # también los que tienen mínimo y nada de stock
        for g in GRUPOS:
            if numero(f.get(_COL_MIN[g])) > 0:
                claves.add((mid, g))
    for mid, g in sorted(claves, key=lambda k: (str(c["nombre"].get(k[0], k[0])), GRUPOS.index(k[1]) if k[1] in GRUPOS else 9)):
        sel = lt[(lt["med_id"] == mid) & (lt["grupo"] == g)]
        vigentes = sel[~(sel["venc_ts"] < hoy_ts)]
        vencidos = sel[sel["venc_ts"] < hoy_ts]
        cant = float(sel["cantidad"].sum())
        prox = vigentes["venc_ts"].min() if len(vigentes) else pd.NaT
        minimo = numero(c[_COL_MIN.get(g, "minimo_fiv")].get(mid, "")) if mid in c.index else 0.0
        if len(vencidos):
            estado = "Vencido"
        elif minimo and cant - float(vencidos["cantidad"].sum()) < minimo:
            estado = "Bajo mínimo"
        elif pd.notna(prox) and (prox - hoy_ts).days <= dias_aviso:
            estado = "Por vencer"
        elif cant <= 0:
            estado = "Sin stock"
        else:
            estado = "OK"
        filas.append({
            "med_id": mid, "Medicamento": c["nombre"].get(mid, sel["medicamento"].iloc[0] if len(sel) else mid),
            "Grupo": g, "Cantidad": cant, "Vigentes": float(vigentes["cantidad"].sum()),
            "Vence": prox, "Lotes": " / ".join(f"{r.lote or 's/lote'} ({r.cantidad:g}) {_venc_txt(r.venc_ts)}".strip()
                                               for r in sel.itertuples()),
            "Mínimo": minimo, "Estado": estado,
            "Observación": c["observacion"].get(mid, "") if mid in c.index else ""})
    return pd.DataFrame(filas, columns=["med_id", "Medicamento", "Grupo", "Cantidad", "Vigentes", "Vence", "Lotes",
                                        "Mínimo", "Estado", "Observación"])


def costo_lote(d: pd.DataFrame, cat: pd.DataFrame, med_id: str, lote: str) -> float:
    """Costo unitario del lote (de su ingreso); si no, el último costo del medicamento o el de la lista."""
    ing = d[(d["med_id"] == med_id) & (d["tipo"] == INGRESO) & d["_activo"] & (d["_costo"] > 0)]
    con_lote = ing[ing["lote"] == lote]
    if len(con_lote):
        return float(con_lote["_costo"].iloc[-1])
    if len(ing):
        return float(ing.sort_values("_fecha")["_costo"].iloc[-1])
    c = normalizar_catalogo(cat).set_index("id")
    return costo_referencia(c.loc[med_id]) if med_id in c.index else 0.0


def asignar_lotes(d: pd.DataFrame, med_id: str, grupo: str, cantidad: float, hoy: date | None = None
                  ) -> tuple[list[dict[str, Any]], str]:
    """Reparte la cantidad entre los lotes vigentes del grupo, primero el que vence antes."""
    hoy_ts = pd.Timestamp(hoy or date.today())
    lt = lotes(d)
    sel = lt[(lt["med_id"] == med_id) & (lt["grupo"] == grupo) & ~(lt["venc_ts"] < hoy_ts)]
    sel = sel.sort_values("venc_ts", na_position="last")
    falta, out = float(cantidad), []
    for r in sel.itertuples():
        if falta <= 0:
            break
        q = min(falta, float(r.cantidad))
        out.append({"lote": r.lote, "vencimiento": r.vencimiento, "cantidad": q})
        falta -= q
    if falta > 0.0001:
        disp = float(sel["cantidad"].sum())
        return out, f"No alcanza: hay {disp:g} vigentes en {grupo}."
    return out, ""


def _fila(**k: Any) -> dict[str, Any]:
    f = {c: "" for c in COLS_MOV}
    f.update({"id": _nuevo_id(), "estado": ACTIVO, "creado_el": _ahora()})
    def fmt(v: Any) -> str:
        if isinstance(v, float):
            return str(int(v)) if v.is_integer() else f"{v:.4f}".rstrip("0").rstrip(".")
        return _txt(v)

    f.update({c: fmt(v) for c, v in k.items() if c in f})
    return f


def _agregar(mov: pd.DataFrame | None, filas: list[dict[str, Any]]) -> pd.DataFrame:
    m = normalizar_mov(mov)
    return pd.concat([m, pd.DataFrame(filas, columns=m.columns)], ignore_index=True).fillna("").astype(str)


def siguiente_remito(mov: pd.DataFrame | None) -> int:
    m = normalizar_mov(mov)
    nums = [int(x) for x in m["remito"] if re.fullmatch(r"\d+", x)]
    return (max(nums) if nums else 0) + 1


# ---------------------------------------------------------------------------
# Ingresos (y Proveedores VMR)
# ---------------------------------------------------------------------------
def _comprobante_cc(factura: str) -> str:
    t = re.sub(r"\s+", " ", _txt(factura)).upper()
    return t if not t or t.startswith(("FAC", "FC", "ND", "NC")) else f"FAC {t}"


def registrar_ingreso(mov: pd.DataFrame | None, cat: pd.DataFrame, raw_cc: pd.DataFrame | None, *, fecha_: Any,
                      proveedor: str, factura: str, grupo: str, lineas: list[dict[str, Any]], usuario: str
                      ) -> tuple[pd.DataFrame | None, pd.DataFrame | None, str, str]:
    """Líneas: med_id, cantidad, lote, vencimiento, valor (total de la línea, IVA incluido; puede faltar).
    → (movimientos, cuenta corriente o None si no cambia, aviso, error)."""
    from vitae.modulos import arca
    from vitae.modulos import cuenta_corriente as cc

    c = normalizar_catalogo(cat).set_index("id")
    proveedor = re.sub(r"\s+", " ", _txt(proveedor)).upper()
    filas, total, sin_valor = [], 0.0, 0
    for ln in lineas:
        mid, q = _txt(ln.get("med_id")), numero(ln.get("cantidad"))
        if not mid or q <= 0:
            continue
        if mid not in c.index:
            return None, None, "", "Hay un medicamento que no está en el catálogo."
        venc = vencimiento(ln.get("vencimiento"))
        if pd.isna(venc):
            return None, None, "", f"Falta el vencimiento de {c.at[mid, 'nombre']}."
        valor = numero(ln.get("valor"))
        sin_valor += valor <= 0
        total += valor
        filas.append(_fila(fecha=_iso(fecha_), tipo=INGRESO, med_id=mid, medicamento=c.at[mid, "nombre"], grupo=grupo,
                           lote=_txt(ln.get("lote")).upper(), vencimiento=venc.strftime("%Y-%m-%d"), cantidad=q,
                           costo_unitario=f"{valor / q:.2f}" if valor > 0 else "", importe=f"{valor:.2f}" if valor else "",
                           proveedor=proveedor, factura=_txt(factura).upper(), usuario=usuario))
    if not filas:
        return None, None, "", "Cargá al menos un medicamento con cantidad."
    nuevo_cc, aviso = None, ""
    if _txt(factura) and proveedor and total > 0 and sin_valor == 0:
        nuevo_cc, ref, aviso = vincular_cc(raw_cc, proveedor, factura, fecha_, total)
        for f in filas:
            f["ref_cc"] = ref
    elif _txt(factura) and sin_valor:
        aviso = "Sin el valor de la factura: queda para completar y recién ahí pasa a Proveedores VMR."
    return _agregar(mov, filas), nuevo_cc, aviso, ""


def vincular_cc(raw_cc: pd.DataFrame | None, proveedor: str, factura: str, fecha_: Any, total: float
                ) -> tuple[pd.DataFrame | None, str, str]:
    """Busca la factura en Proveedores VMR (proveedor + punto de venta y número); si no está, la crea."""
    from vitae.modulos import arca
    from vitae.modulos import cuenta_corriente as cc

    d = cc.normalizar(raw_cc)
    pv, nro = arca.numero_partes(factura)
    m = marca(proveedor)
    for _, f in d.iterrows():
        if (pv, nro) == arca.numero_partes(f["comprobante"]) and nro and marca(f["proveedor"]) == m:
            dif = abs(float(f["monto"]) - total)
            return None, f["id"], ("Factura vinculada con la que ya estaba en Proveedores VMR"
                                   + (f" (allá figura {pesos(float(f['monto']))})" if dif > 1 else "") + ".")
    comp = _comprobante_cc(factura)
    nueva = cc.fila(_iso(fecha_), proveedor, comp, "ARS", round(total, 2), observacion="Medicamentos Fertilidad")
    out = cc.agregar(d, [nueva])
    ref = out.loc[out["_clave"] == cc.clave(proveedor, comp, "ARS"), "id"].iloc[0]
    return cc.para_guardar(out), ref, f"Factura {comp} de {proveedor} cargada en Proveedores VMR ({pesos(total)})."


def ingresos_sin_valor(d: pd.DataFrame) -> pd.DataFrame:
    return d[(d["tipo"] == INGRESO) & d["_activo"] & ~d["_historico"] & (d["_importe"] <= 0)]


def completar_valores(mov: pd.DataFrame | None, raw_cc: pd.DataFrame | None, valores: dict[str, float]
                      ) -> tuple[pd.DataFrame, pd.DataFrame | None, list[str]]:
    """Valor de los ingresos que quedaron sin valor; cuando la factura queda completa, va a Cuenta Corriente."""
    m = normalizar_mov(mov)
    for mid, v in valores.items():
        sel = m.index[m["id"] == mid]
        if len(sel) and numero(v) > 0:
            i = sel[0]
            m.at[i, "importe"] = f"{numero(v):.2f}"
            m.at[i, "costo_unitario"] = f"{numero(v) / max(numero(m.at[i, 'cantidad']), 1):.2f}"
    d = preparar(m)
    nuevo_cc, avisos = raw_cc, []
    cambio = False
    ing = d[(d["tipo"] == INGRESO) & d["_activo"] & ~d["_historico"] & (d["factura"] != "") & (d["ref_cc"] == "")]
    for (prov, fac), g in ing.groupby(["proveedor", "factura"]):
        if (g["_importe"] <= 0).any():
            continue
        base = nuevo_cc if nuevo_cc is not None else raw_cc
        cc_n, ref, aviso = vincular_cc(base, prov, fac, g["_fecha"].min(), float(g["_importe"].sum()))
        if cc_n is not None:
            nuevo_cc, cambio = cc_n, True
        m.loc[m["id"].isin(g["id"]), "ref_cc"] = ref
        avisos.append(aviso)
    return m, (nuevo_cc if cambio else None), avisos


# ---------------------------------------------------------------------------
# Entregas, préstamos y devoluciones
# ---------------------------------------------------------------------------
def registrar_entrega(mov: pd.DataFrame | None, cat: pd.DataFrame, *, fecha_: Any, paciente: str, modalidad: str,
                      grupo: str, lineas: list[dict[str, Any]], usuario: str, forma_cobro: str = "",
                      devolver_antes: Any = None, observaciones: str = "", hoy: date | None = None
                      ) -> tuple[pd.DataFrame | None, dict[str, Any], str]:
    """Líneas: med_id y cantidad (los lotes los propone la app, o vienen en ``lotes``: [{lote, vencimiento,
    cantidad}]). → (movimientos, resumen de la entrega, error)."""
    if not _txt(paciente):
        return None, {}, "Escribí el nombre de la paciente."
    if modalidad not in MODALIDADES:
        return None, {}, "Elegí la modalidad."
    if modalidad == PARTICULAR and forma_cobro not in FORMAS_COBRO:
        return None, {}, "Elegí cómo pagó (efectivo o banco)."
    d = preparar(mov)
    c = normalizar_catalogo(cat).set_index("id")
    entrega_id, remito = _nuevo_id("ENT"), str(siguiente_remito(mov))
    tipo = PRESTAMO if modalidad == PRESTAMO else ENTREGA
    dev = _iso(devolver_antes) if modalidad == PRESTAMO else ""
    if modalidad == PRESTAMO and not dev:
        dev = (fecha(fecha_) + pd.Timedelta(days=DIAS_PRESTAMO)).strftime("%Y-%m-%d")
    filas, total, detalle = [], 0.0, []
    for ln in lineas:
        mid, q = _txt(ln.get("med_id")), numero(ln.get("cantidad"))
        if not mid or q <= 0:
            continue
        if mid not in c.index:
            return None, {}, "Hay un medicamento que no está en el catálogo."
        partes = ln.get("lotes")
        if not partes:
            partes, err = asignar_lotes(d, mid, grupo, q, hoy)
            if err:
                return None, {}, f"{c.at[mid, 'nombre']}: {err}"
        precio = numero(c.at[mid, "precio_venta"])
        for p in partes:
            qq = numero(p["cantidad"])
            costo = costo_lote(d, cat, mid, _txt(p.get("lote")))
            imp = round(precio * qq, 2) if modalidad in (PARTICULAR, OSDE) else 0.0
            total += imp if modalidad == PARTICULAR else 0.0
            filas.append(_fila(fecha=_iso(fecha_), tipo=tipo, med_id=mid, medicamento=c.at[mid, "nombre"], grupo=grupo,
                               lote=_txt(p.get("lote")), vencimiento=_txt(p.get("vencimiento")), cantidad=-qq,
                               paciente=re.sub(r"\s+", " ", _txt(paciente)).upper(), modalidad=modalidad,
                               precio_unitario=f"{precio:.2f}" if precio else "", costo_unitario=f"{costo:.2f}" if costo else "",
                               importe=f"{imp:.2f}" if imp else "", forma_cobro=forma_cobro if modalidad == PARTICULAR else "",
                               entrega_id=entrega_id, remito=remito, devolver_antes=dev, usuario=usuario,
                               observaciones=observaciones))
        detalle.append(f"{c.at[mid, 'nombre']} x{q:g}")
    if not filas:
        return None, {}, "Cargá al menos un medicamento con cantidad."
    return _agregar(mov, filas), {"entrega_id": entrega_id, "remito": remito, "total": round(total, 2),
                                  "detalle": ", ".join(detalle), "devolver_antes": dev}, ""


def registrar_cobro(mov: pd.DataFrame, entrega_id: str, *, forma: str, caja: pd.DataFrame | None,
                    caja_hist: pd.DataFrame | None, banco: pd.DataFrame | None = None, usuario: str = "",
                    caja_vmr: pd.DataFrame | None = None, dolares: float = 0.0, cotizacion: float = 0.0
                    ) -> tuple[pd.DataFrame, dict[str, pd.DataFrame], str, str]:
    """Ramiro (dic-2026): todo cobro pasa por **Caja Administración** con recibo y rubro «Medicación»:
    efectivo $ o US$ (se rinde aparte → Caja VMR · Efectivo Medicación) y Mercado Pago (queda pendiente hasta que
    Ramiro lo confirma → Caja VMR · Mercado Pago). **Banco**: no se escribe nada (Banco Macro VMR se carga sólo con su
    extracto); queda anotado en la entrega. → (movimientos con la referencia, pestañas a guardar, id en Caja
    Administración o «», error). ``banco`` y ``caja_vmr`` quedan por compatibilidad."""
    from vitae.modulos import caja_administracion as ca

    m = normalizar_mov(mov)
    sel = m[(m["entrega_id"] == entrega_id) & (m["estado"] != ANULADO)]
    if sel.empty:
        return m, {}, "", "No encontré la entrega."
    total = round(float(sel["importe"].map(numero).sum()), 2)
    if total <= 0:
        return m, {}, "", ""
    f0 = sel.iloc[0]
    detalle = ", ".join(f"{n} x{abs(numero(q)):g}" for n, q in sel.groupby("medicamento")["cantidad"]
                        .apply(lambda s: s.map(numero).sum()).items())
    concepto = f"Medicamentos: {detalle}"[:180]
    ref = f"[MED:{entrega_id}]"
    if forma == BANCO:
        m.loc[m["entrega_id"] == entrega_id, "ref_cobro"] = REF_BANCO
        return m, {}, "", ""
    if forma not in (EFECTIVO, EFECTIVO_USD, MERCADO_PAGO):
        return m, {}, "", "Elegí cómo pagó."
    usd = forma == EFECTIVO_USD
    if usd and (not dolares or dolares <= 0):
        return m, {}, "", "Escribí cuántos dólares entregó."
    obs = f"{ref} Remito {f0['remito']}"
    if usd and cotizacion:
        obs += f" · {pesos(total)} a US$ 1 = {pesos(cotizacion)}"
    c2, h2, caja_id, err = ca.alta(caja, caja_hist, usuario=usuario, tipo=ca.INGRESO, fecha_=f0["fecha"],
                                   importe=round(float(dolares), 2) if usd else total, moneda="USD" if usd else "ARS",
                                   cotizacion=cotizacion if usd else "", paciente=f0["paciente"], concepto=concepto,
                                   observaciones=obs, rubro=ca.MEDICACION,
                                   medio=ca.MERCADO_PAGO if forma == MERCADO_PAGO else ca.EFECTIVO)
    if err:
        return m, {}, "", err
    m.loc[m["entrega_id"] == entrega_id, "ref_cobro"] = caja_id
    return m, {ca.TABLA: c2, ca.TABLA_HISTORIAL: h2}, caja_id, ""


def anular_entrega(mov: pd.DataFrame, entrega_id: str, motivo: str, *, usuario: str, caja: pd.DataFrame | None = None,
                   caja_hist: pd.DataFrame | None = None, banco: pd.DataFrame | None = None,
                   caja_vmr: pd.DataFrame | None = None) -> tuple[pd.DataFrame | None, dict[str, pd.DataFrame], str]:
    """La medicación vuelve al stock; el cobro se anula en la caja o sale del banco / de Caja VMR."""
    from vitae.modulos import caja_administracion as ca

    if not _txt(motivo):
        return None, {}, "Escribí el motivo."
    m = normalizar_mov(mov)
    sel = m.index[(m["entrega_id"] == entrega_id) & (m["estado"] != ANULADO)]
    if not len(sel):
        return None, {}, "No encontré la entrega (o ya está anulada)."
    if ((m["prestamo_ref"] == entrega_id) & (m["estado"] != ANULADO)).any():
        return None, {}, "Ese préstamo ya tiene devoluciones: anulá primero las devoluciones."
    extra: dict[str, pd.DataFrame] = {}
    ref = m.at[sel[0], "ref_cobro"]
    if ref == REF_BANCO:
        pass  # cobrado por banco: no había nada escrito
    elif ref == TABLA_BANCO:  # entregas de antes (escribían en Banco Macro VMR)
        b = banco.copy() if isinstance(banco, pd.DataFrame) else pd.DataFrame()
        if len(b):
            marca_ = b.apply(lambda r: any(f"[MED:{entrega_id}]" in _txt(v) for v in r), axis=1)
            extra[TABLA_BANCO] = b[~marca_].reset_index(drop=True)
    elif ref == TABLA_CAJA_VMR:
        # En Caja VMR no se borra la fila (el N° de recibo es la fila): sale lo mismo de Efectivo Medicación.
        from vitae.modulos import caja as cj

        c = caja_vmr.copy() if isinstance(caja_vmr, pd.DataFrame) else pd.DataFrame()
        fila = cobro_en_caja_vmr(c, entrega_id)
        if fila is not None:
            d = cj.preparar(c.iloc[[fila]])
            r = d.iloc[0]
            extra[TABLA_CAJA_VMR] = cj.fila_nueva(
                c, fecha=date.today(), concepto=f"ANULACIÓN COBRO MEDICAMENTOS {_txt(m.at[sel[0], 'paciente'])}",
                salida=float(r["_entrada"]), moneda=r["_moneda"], quien=_txt(m.at[sel[0], "paciente"]), medio="Efectivo",
                observaciones=f"Anula [MED:{entrega_id}] · {_txt(motivo)}", caja=cj.EFECTIVO,
                frasco=cj.EFECTIVO_MEDICACION, categoria="Egreso")
    elif ref:
        c2, h2, err = ca.anular(caja, caja_hist, ref, f"Entrega de medicamentos anulada: {motivo}", usuario=usuario)
        if err:
            return None, {}, err
        extra[ca.TABLA], extra[ca.TABLA_HISTORIAL] = c2, h2
    m.loc[sel, "estado"] = ANULADO
    m.loc[sel, "motivo"] = _txt(motivo)
    return m, extra, ""


def cobro_en_caja_vmr(caja_vmr: pd.DataFrame | None, entrega_id: str) -> int | None:
    """Posición (fila) del cobro en efectivo de una entrega en Caja VMR, o None."""
    if not isinstance(caja_vmr, pd.DataFrame) or caja_vmr.empty:
        return None
    marca_ = f"[MED:{entrega_id}]"
    for pos, (_, r) in enumerate(caja_vmr.iterrows()):
        if any(marca_ in _txt(v) and not _txt(v).startswith("Anula") for v in r):
            return pos
    return None


def prestamos(d: pd.DataFrame, hoy: date | None = None, cat: pd.DataFrame | None = None) -> pd.DataFrame:
    """Préstamos con lo prestado, lo devuelto, lo que falta y si ya pasó la fecha. Valor (Ramiro, 4/12/2026): al
    precio de venta de hoy (``cat``); si el medicamento no tiene precio, al del día del préstamo."""
    hoy_ts = pd.Timestamp(hoy or date.today())
    p = d[(d["tipo"] == PRESTAMO) & d["_activo"]]
    if p.empty:
        return pd.DataFrame(columns=["entrega_id", "remito", "Fecha", "Paciente", "med_id", "Medicamento", "Prestado",
                                     "Devuelto", "Falta", "Devolver antes", "Días de atraso", "Abierto", "Precio",
                                     "Valor prestado", "Valor que falta"])
    venta = {} if cat is None else dict(zip(normalizar_catalogo(cat)["id"], normalizar_catalogo(cat)["precio_venta"].map(numero)))
    dv = d[(d["tipo"] == DEVOLUCION) & d["_activo"]]
    filas = []
    for (eid, mid), g in p.groupby(["entrega_id", "med_id"]):
        prest = float(-g["_cant"].sum())
        dev = float(dv[(dv["prestamo_ref"] == eid) & (dv["med_id"] == mid)]["_cant"].sum())
        falta = max(prest - dev, 0.0)
        limite = pd.to_datetime(g["devolver_antes"].iloc[0], errors="coerce")
        atraso = int((hoy_ts - limite).days) if pd.notna(limite) and falta > 0 and hoy_ts > limite else 0
        precio = float(venta.get(mid) or 0.0) or float(g["precio_unitario"].map(numero).max() or 0.0)
        filas.append({"entrega_id": eid, "remito": g["remito"].iloc[0], "Fecha": g["_fecha"].iloc[0],
                      "Paciente": g["paciente"].iloc[0], "med_id": mid, "Medicamento": g["medicamento"].iloc[0],
                      "Prestado": prest, "Devuelto": dev, "Falta": falta, "Devolver antes": limite,
                      "Días de atraso": atraso, "Abierto": falta > 0, "Precio": precio,
                      "Valor prestado": round(prest * precio, 2), "Valor que falta": round(falta * precio, 2)})
    return pd.DataFrame(filas).sort_values(["Abierto", "Días de atraso", "Fecha"], ascending=[False, False, True]).reset_index(drop=True)


def registrar_devolucion(mov: pd.DataFrame | None, cat: pd.DataFrame, *, entrega_id: str, med_id: str, cantidad: float,
                         lote: str, vencimiento_: Any, fecha_: Any, usuario: str, grupo: str = ""
                         ) -> tuple[pd.DataFrame | None, str]:
    d = preparar(mov)
    pr = prestamos(d)
    sel = pr[(pr["entrega_id"] == entrega_id) & (pr["med_id"] == med_id)]
    if sel.empty:
        return None, "No encontré ese préstamo."
    falta = float(sel["Falta"].iloc[0])
    if numero(cantidad) <= 0 or numero(cantidad) > falta + 0.0001:
        return None, f"La cantidad tiene que ser entre 1 y {falta:g}."
    venc = vencimiento(vencimiento_)
    if pd.isna(venc):
        return None, "Falta el vencimiento de lo que devuelve."
    orig = d[(d["entrega_id"] == entrega_id) & (d["med_id"] == med_id)].iloc[0]
    fila = _fila(fecha=_iso(fecha_), tipo=DEVOLUCION, med_id=med_id, medicamento=orig["medicamento"],
                 grupo=grupo or orig["grupo"], lote=_txt(lote).upper(), vencimiento=venc.strftime("%Y-%m-%d"),
                 cantidad=numero(cantidad), paciente=orig["paciente"], modalidad=PRESTAMO, prestamo_ref=entrega_id,
                 costo_unitario=orig["costo_unitario"], usuario=usuario)
    return _agregar(mov, [fila]), ""


def ajustar(mov: pd.DataFrame | None, conteo: list[dict[str, Any]], *, motivo: str, usuario: str, fecha_: Any,
            grupo: str = "") -> tuple[pd.DataFrame | None, int, str]:
    """Control físico: por lote, lo contado contra lo del sistema; la diferencia queda como ajuste. El control
    queda anotado (fecha de revisión) aunque no haya diferencias."""
    if not _txt(motivo):
        return None, 0, "Escribí el motivo del ajuste (por ejemplo, control del mes)."
    filas = [_fila(fecha=_iso(fecha_), tipo=CONTROL, grupo=grupo, cantidad=0.0, motivo=_txt(motivo), usuario=usuario)] if grupo else []
    for c in conteo:
        dif = round(numero(c.get("contado")) - numero(c.get("sistema")), 4)
        if abs(dif) < 0.0001:
            continue
        filas.append(_fila(fecha=_iso(fecha_), tipo=AJUSTE, med_id=c["med_id"], medicamento=c.get("medicamento", ""),
                           grupo=c["grupo"], lote=_txt(c.get("lote")), vencimiento=_txt(c.get("vencimiento")),
                           cantidad=dif, motivo=_txt(motivo), usuario=usuario))
    if not filas:
        return mov, 0, ""
    return _agregar(mov, filas), sum(1 for f in filas if f["tipo"] == AJUSTE), ""


def corregir_stock(original: pd.DataFrame, editado: pd.DataFrame, cat: pd.DataFrame, *, grupo: str) -> tuple[list[dict[str, Any]], str]:
    """Control físico editable: compara la tabla del sistema (``original``: _k, med_id, Medicamento, Lote,
    vencimiento, Sistema) con la editada (Medicamento, Lote, Vence, Contado; filas nuevas sin ``_k``; las
    borradas no vienen). → (ajustes a guardar, error).

    - Misma clave (medicamento, lote, vencimiento): ajusta la diferencia.
    - Cambió el medicamento, el lote o el vencimiento: sale todo lo del sistema de la clave vieja y entra lo
      contado en la nueva (dos ajustes «Corrección»).
    - Fila borrada: sale todo. Fila nueva: entra lo contado."""
    c = normalizar_catalogo(cat)
    por_nombre = {}
    for i, n in zip(c["id"], c["nombre"]):
        por_nombre.setdefault(_txt(n), i)
    nombre_de = dict(zip(c["id"], c["nombre"]))
    ajustes: list[dict[str, Any]] = []

    def clave(med_id: str, lote: str, venc: str) -> tuple[str, str, str]:
        return med_id, _txt(lote).upper(), venc

    def leer(r: pd.Series, n: int, mid_original: str = "") -> tuple[tuple[str, str, str] | None, float, str]:
        nombre = _txt(r.get("Medicamento"))
        if not nombre:
            return None, 0.0, f"Fila {n}: falta el medicamento."
        # El id resuelto (tabla de Sobrantes) o, si el nombre no cambió, el del renglón (aunque el catálogo lo
        # llame distinto); si no, por el nombre del catálogo.
        mid = _txt(r.get("_mid")) or mid_original or por_nombre.get(nombre)
        if mid is None:
            return None, 0.0, f"Fila {n}: «{nombre}» no está en la lista de medicamentos."
        vt = _txt(r.get("Vence"))
        venc = vencimiento(vt) if vt else pd.NaT
        if vt and pd.isna(venc):
            return None, 0.0, f"Fila {n}: el vencimiento «{vt}» no se entiende (escribilo como 10/2026)."
        cont = r.get("Contado")
        cant = 0.0 if cont is None or (isinstance(cont, float) and cont != cont) else numero(cont)
        if cant < 0:
            return None, 0.0, f"Fila {n}: la cantidad no puede ser negativa."
        return clave(mid, _txt(r.get("Lote")), venc.strftime("%Y-%m-%d") if pd.notna(venc) else ""), cant, ""

    def ajuste(k: tuple[str, str, str], q: float, motivo: str) -> None:
        if abs(q) >= 0.0001:
            ajustes.append({"med_id": k[0], "medicamento": nombre_de.get(k[0], k[0]), "grupo": grupo, "lote": k[1],
                            "vencimiento": k[2], "cantidad": round(q, 4), "motivo": motivo})

    orig = original.set_index("_k")
    vistos = set()
    e = editado.reset_index(drop=True)
    for n, r in e.iterrows():
        k_orig = r.get("_k")
        mid_original = ""
        if isinstance(k_orig, str) and k_orig in orig.index and \
                _txt(r.get("Medicamento")) == _txt(orig.loc[k_orig, "Medicamento"]):
            mid_original = _txt(orig.loc[k_orig, "med_id"])
        nueva, cant, err = leer(r, n + 1, mid_original)
        if err:
            if (k_orig is None or (isinstance(k_orig, float) and k_orig != k_orig)) and not _txt(r.get("Medicamento")) \
                    and not numero(r.get("Contado")):
                continue  # fila nueva vacía
            return [], err
        if k_orig is None or (isinstance(k_orig, float) and k_orig != k_orig) or k_orig not in orig.index:
            ajuste(nueva, cant, "Alta en control físico")
            continue
        vistos.add(k_orig)
        o = orig.loc[k_orig]
        vieja = (o["med_id"], _txt(o["Lote"]), _txt(o["vencimiento"]))  # tal cual está guardada
        vv = vencimiento(o["vencimiento"]) if _txt(o["vencimiento"]) else pd.NaT
        igual = clave(o["med_id"], o["Lote"], vv.strftime("%Y-%m-%d") if pd.notna(vv) else "")
        sistema = float(numero(o["Sistema"]))
        if nueva == igual:
            ajuste(vieja, cant - sistema, "Control físico")
        else:
            ajuste(vieja, -sistema, "Corrección de datos (sale)")
            ajuste(nueva, cant, "Corrección de datos (entra)")
    for k_orig, o in orig.iterrows():
        if k_orig not in vistos:
            ajuste((o["med_id"], _txt(o["Lote"]), _txt(o["vencimiento"])), -float(numero(o["Sistema"])), "Baja en control físico")
    return ajustes, ""


# ---------------------------------------------------------------------------
# Sobrantes: su propia planilla (lo que se edita ahí es el stock de sobrantes)
# ---------------------------------------------------------------------------
TABLA_SOBRANTES = "med_sobrantes_notas"
COLS_SOBRANTES = ["med_id", "lote", "vencimiento", "observacion", "actualizado_por", "actualizado_el"]


def _clave_sob(med_id: Any, lote: Any, venc: Any) -> str:
    v = vencimiento(venc) if _txt(venc) else pd.NaT
    return f"{_txt(med_id)}|{_txt(lote).upper()}|{v.strftime('%Y-%m-%d') if pd.notna(v) else ''}"


def normalizar_sobrantes(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    for c in COLS_SOBRANTES:
        if c not in x.columns:
            x[c] = ""
    return x[COLS_SOBRANTES].fillna("").astype(str).reset_index(drop=True)


def tabla_sobrantes(d: pd.DataFrame, cat: pd.DataFrame, notas: pd.DataFrame | None = None) -> pd.DataFrame:
    """La planilla de Sobrantes: un renglón por medicamento, lote y vencimiento con lo que hay."""
    lt = lotes(d)
    y = lt[lt["grupo"] == SOBRANTES].reset_index(drop=True)
    nombre_cat = dict(zip(normalizar_catalogo(cat)["id"], normalizar_catalogo(cat)["nombre"]))
    obs = {_clave_sob(r["med_id"], r["lote"], r["vencimiento"]): r["observacion"]
           for _, r in normalizar_sobrantes(notas).iterrows()}
    t = pd.DataFrame({
        "_k": [f"S{i}" for i in range(len(y))], "med_id": y["med_id"].astype(str),
        "Medicamento": [nombre_cat.get(m) or n for m, n in zip(y["med_id"], y["medicamento"])],
        "Cantidad": y["cantidad"].astype(float), "Lote": y["lote"].astype(str),
        "Vence": y["venc_ts"].map(_venc_txt), "Observación": [obs.get(_clave_sob(m, l_, v), "") for m, l_, v in
                                                              zip(y["med_id"], y["lote"], y["vencimiento"])],
        "vencimiento": y["vencimiento"].astype(str), "Sistema": y["cantidad"].astype(float)})
    return columnas_texto(t, ("_k", "med_id", "Medicamento", "Lote", "Vence", "Observación", "vencimiento"))


def columnas_texto(t: pd.DataFrame, cols: Any) -> pd.DataFrame:
    """Columnas de texto siempre como texto. Sin renglones, pandas las arma como números y la tabla editable de
    Streamlit no deja escribir texto en una columna numérica: la sección daba error y no mostraba nada."""
    t = t.copy()
    for c in cols:
        if c in t.columns:
            t[c] = t[c].astype(object).where(t[c].notna(), "").astype(str)
    return t


def aplicar_sobrantes(original: pd.DataFrame, editado: pd.DataFrame, cat: pd.DataFrame, mov: pd.DataFrame | None,
                      notas: pd.DataFrame | None, *, usuario: str, fecha_: Any, ahora: str = ""
                      ) -> tuple[dict[str, pd.DataFrame], list[dict[str, Any]], str]:
    """Guarda la planilla de Sobrantes: cantidades, altas, bajas y cambios de medicamento, lote o vencimiento pasan a
    ser ajustes del stock; un medicamento escrito que no está en la lista se suma solo. → (pestañas, ajustes, error)."""
    c = normalizar_catalogo(cat)
    e = editado.copy().reset_index(drop=True)
    orig = original.set_index("_k") if len(original) else original
    mids, nombres, nuevos = [], [], []
    for _, r in e.iterrows():
        nombre = re.sub(r"\s+", " ", _txt(r.get("Medicamento"))).strip()
        k = r.get("_k")
        if not nombre:
            mids.append("")
            nombres.append("")
            continue
        if isinstance(k, str) and len(orig) and k in orig.index and nombre == _txt(orig.loc[k, "Medicamento"]):
            mids.append(_txt(orig.loc[k, "med_id"]))
            nombres.append(nombre)
            continue
        mid = buscar_med(c, nombre)
        if mid is None:
            c, mid = alta_catalogo(c, nombre)
            nuevos.append(nombre.upper())
        mids.append(mid)
        nombres.append(dict(zip(c["id"], c["nombre"])).get(mid, nombre))
    e["_mid"] = mids
    e["Medicamento"] = nombres
    e["Contado"] = e.get("Cantidad")
    ajustes, err = corregir_stock(original.assign(Contado=original.get("Sistema")), e, c, grupo=SOBRANTES)
    if err:
        return {}, [], err
    pestanas: dict[str, pd.DataFrame] = {}
    if ajustes:
        m2, err2 = guardar_correccion(mov, ajustes, grupo=SOBRANTES, motivo="Sobrantes", usuario=usuario, fecha_=fecha_)
        if err2:
            return {}, [], err2
        pestanas[TABLA] = m2
    if nuevos:
        pestanas[TABLA_CATALOGO] = c
    # Observaciones: una por renglón que queda (por medicamento, lote y vencimiento).
    sello = ahora or _ahora()
    previas = {_clave_sob(r["med_id"], r["lote"], r["vencimiento"]): r for _, r in normalizar_sobrantes(notas).iterrows()}
    filas = []
    for _, r in e.iterrows():
        if not r["_mid"] or not _txt(r.get("Observación")):
            continue
        cant = r.get("Cantidad")
        if cant is None or (isinstance(cant, float) and cant != cant) or numero(cant) <= 0:
            continue
        v = vencimiento(r.get("Vence")) if _txt(r.get("Vence")) else pd.NaT
        venc = v.strftime("%Y-%m-%d") if pd.notna(v) else ""
        k = _clave_sob(r["_mid"], r.get("Lote"), venc)
        antes = previas.get(k)
        igual = antes is not None and _txt(antes["observacion"]) == _txt(r.get("Observación"))
        filas.append({"med_id": r["_mid"], "lote": _txt(r.get("Lote")).upper(), "vencimiento": venc,
                      "observacion": _txt(r.get("Observación")),
                      "actualizado_por": antes["actualizado_por"] if igual else usuario,
                      "actualizado_el": antes["actualizado_el"] if igual else sello})
    nueva_notas = pd.DataFrame(filas, columns=COLS_SOBRANTES)
    if not nueva_notas.equals(normalizar_sobrantes(notas)) and (len(nueva_notas) or len(normalizar_sobrantes(notas))):
        pestanas[TABLA_SOBRANTES] = nueva_notas
    return pestanas, ajustes, ""


def guardar_correccion(mov: pd.DataFrame | None, ajustes: list[dict[str, Any]], *, grupo: str, motivo: str,
                       usuario: str, fecha_: Any) -> tuple[pd.DataFrame | None, str]:
    """Anota el control del grupo y los ajustes (el motivo general va antes del de cada fila)."""
    if not _txt(motivo):
        return None, "Escribí el motivo (por ejemplo, control del mes)."
    filas = [_fila(fecha=_iso(fecha_), tipo=CONTROL, grupo=grupo, cantidad=0.0, motivo=_txt(motivo), usuario=usuario)]
    for a in ajustes:
        filas.append(_fila(fecha=_iso(fecha_), tipo=AJUSTE, med_id=a["med_id"], medicamento=a["medicamento"],
                           grupo=a["grupo"], lote=a["lote"], vencimiento=a["vencimiento"], cantidad=float(a["cantidad"]),
                           motivo=f"{_txt(motivo)} · {a['motivo']}", usuario=usuario))
    return _agregar(mov, filas), ""


def ultimo_control(d: pd.DataFrame) -> dict[str, pd.Timestamp]:
    x = d[(d["tipo"].isin([CONTROL, STOCK_INICIAL])) & d["_activo"]]
    return {g: x.loc[x["grupo"] == g, "_fecha"].max() for g in GRUPOS}


def traspasar(mov: pd.DataFrame | None, *, med_id: str, medicamento: str, lote: str, vencimiento_: str, desde: str,
              hacia: str, cantidad: float, usuario: str, fecha_: Any) -> tuple[pd.DataFrame | None, str]:
    """Pasa unidades de un grupo a otro (por ejemplo, de Sobrantes a FIV)."""
    d = preparar(mov)
    lt = lotes(d)
    sel = lt[(lt["med_id"] == med_id) & (lt["grupo"] == desde) & (lt["lote"] == lote) & (lt["vencimiento"] == vencimiento_)]
    disp = float(sel["cantidad"].sum())
    if desde == hacia or numero(cantidad) <= 0 or numero(cantidad) > disp + 0.0001:
        return None, f"Se pueden pasar entre 1 y {disp:g}."
    q = numero(cantidad)
    base = dict(fecha=_iso(fecha_), tipo=TRASPASO, med_id=med_id, medicamento=medicamento, lote=lote,
                vencimiento=vencimiento_, motivo=f"{desde} → {hacia}", usuario=usuario)
    return _agregar(mov, [_fila(**base, grupo=desde, cantidad=-q), _fila(**base, grupo=hacia, cantidad=q)]), ""


# ---------------------------------------------------------------------------
# Consumo, ventas y valorización
# ---------------------------------------------------------------------------
def consumo(d: pd.DataFrame, *, mes: str = "", modalidad: str = "") -> pd.DataFrame:
    """Entregas (sin préstamos) por paciente y medicamento: cantidad, costo y valor a precio de venta."""
    x = d[(d["tipo"] == ENTREGA) & d["_activo"] & ~d["_historico"]]
    if mes:
        x = x[x["_mes"] == mes]
    if modalidad:
        x = x[x["modalidad"] == modalidad]
    if x.empty:
        return pd.DataFrame(columns=["Paciente", "Modalidad", "Medicamento", "Cantidad", "Costo", "Valor venta"])
    x = x.assign(_q=-x["_cant"], _ct=-x["_cant"] * x["_costo"], _vv=-x["_cant"] * x["_precio"])
    g = x.groupby(["paciente", "modalidad", "medicamento"]).agg(Cantidad=("_q", "sum"), Costo=("_ct", "sum"),
                                                                 Valor=("_vv", "sum")).reset_index()
    g = g.rename(columns={"paciente": "Paciente", "modalidad": "Modalidad", "medicamento": "Medicamento",
                          "Valor": "Valor venta"})
    return g.sort_values(["Paciente", "Medicamento"]).reset_index(drop=True)


def ventas_mes(d: pd.DataFrame) -> pd.DataFrame:
    x = d[(d["tipo"] == ENTREGA) & d["_activo"] & ~d["_historico"]]
    if x.empty:
        return pd.DataFrame(columns=["Mes", "Unidades", "Ventas particulares", "Costo de lo entregado",
                                     "Margen particulares", "Consumo OSDE (costo)", "Uso interno (costo)"])
    filas = []
    for mes, g in x.groupby("_mes"):
        part = g[g["modalidad"] == PARTICULAR]
        costo = float((-g["_cant"] * g["_costo"]).sum())
        filas.append({"Mes": mes, "Unidades": float(-g["_cant"].sum()),
                      "Ventas particulares": round(float(part["_importe"].sum()), 2),
                      "Costo de lo entregado": round(costo, 2),
                      "Margen particulares": round(float(part["_importe"].sum() - (-part["_cant"] * part["_costo"]).sum()), 2),
                      "Consumo OSDE (costo)": round(float((-g.loc[g["modalidad"] == OSDE, "_cant"]
                                                            * g.loc[g["modalidad"] == OSDE, "_costo"]).sum()), 2),
                      "Uso interno (costo)": round(float((-g.loc[g["modalidad"] == USO_INTERNO, "_cant"]
                                                          * g.loc[g["modalidad"] == USO_INTERNO, "_costo"]).sum()), 2)})
    return pd.DataFrame(filas).sort_values("Mes", ascending=False).reset_index(drop=True)


def valorizado(d: pd.DataFrame, cat: pd.DataFrame) -> dict[str, float]:
    lt = lotes(d)
    c = normalizar_catalogo(cat).set_index("id")
    costo = venta = 0.0
    for r in lt.itertuples():
        costo += float(r.cantidad) * costo_lote(d, cat, r.med_id, r.lote)
        venta += float(r.cantidad) * (numero(c.at[r.med_id, "precio_venta"]) if r.med_id in c.index else 0.0)
    return {"costo": round(costo, 2), "venta": round(venta, 2)}


def mas_movidos(d: pd.DataFrame, n: int = 10) -> pd.DataFrame:
    x = d[(d["tipo"] == ENTREGA) & d["_activo"]]
    if x.empty:
        return pd.DataFrame(columns=["Medicamento", "Unidades"])
    return (x.assign(_q=-x["_cant"]).groupby("medicamento")["_q"].sum().sort_values(ascending=False).head(n)
            .reset_index().rename(columns={"medicamento": "Medicamento", "_q": "Unidades"}))


def costo_cambiado(d: pd.DataFrame, cat: pd.DataFrame, tolerancia: float = 0.02) -> pd.DataFrame:
    """Medicamentos cuyo último ingreso costó distinto que el costo de la lista de precios."""
    c = normalizar_catalogo(cat).set_index("id")
    ing = d[(d["tipo"] == INGRESO) & d["_activo"] & (d["_costo"] > 0)].sort_values("_fecha")
    filas = []
    for mid, g in ing.groupby("med_id"):
        if mid not in c.index:
            continue
        ult, lista = float(g["_costo"].iloc[-1]), numero(c.at[mid, "costo_30"]) or costo_referencia(c.loc[mid])
        if lista > 0 and abs(ult / lista - 1) > tolerancia:
            filas.append({"med_id": mid, "Medicamento": c.at[mid, "nombre"], "Costo en la lista": lista,
                          "Último ingreso": ult, "Fecha": g["_fecha"].iloc[-1], "Variación %": round((ult / lista - 1) * 100, 1)})
    return pd.DataFrame(filas)


# ---------------------------------------------------------------------------
# PDF: stock para los médicos y remito de entrega
# ---------------------------------------------------------------------------
BORDO = "#8C2853"


def _logo(logo: Any) -> Any:
    if logo is None:
        return None
    try:
        from reportlab.lib.utils import ImageReader

        return ImageReader(str(logo) if not isinstance(logo, (bytes, bytearray)) else io.BytesIO(logo))
    except Exception:
        return None


def _encabezado(c: Any, ancho: float, alto: float, titulo: str, subtitulo: str, img: Any) -> float:
    from reportlab.lib import colors
    from reportlab.lib.units import mm

    m = 14 * mm
    if img is not None:
        try:
            iw, ih = img.getSize()
            h = 16 * mm
            c.drawImage(img, ancho - m - h * iw / ih, alto - m - h, h * iw / ih, h, mask="auto")
        except Exception:
            pass
    c.setFillColor(colors.HexColor(BORDO))
    c.setFont("Helvetica-Bold", 15)
    c.drawString(m, alto - m - 7 * mm, titulo)
    c.setFillColor(colors.HexColor("#6B5F66"))
    c.setFont("Helvetica", 9.5)
    c.drawString(m, alto - m - 13 * mm, subtitulo)
    return alto - m - 24 * mm


def pdf_stock(st_: pd.DataFrame, *, hoy: date | None = None, logo: Any = None) -> bytes:
    """Stock disponible (sin vencidos ni precios) para mandar a los médicos."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    hoy = hoy or date.today()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    ancho, alto = A4
    c.setTitle(f"Stock medicamentos {hoy:%d-%m-%Y}")
    img = _logo(logo)
    m = 14 * mm
    y = _encabezado(c, ancho, alto, "STOCK MEDICAMENTOS · MEDICINA REPRODUCTIVA",
                    f"Vitae Medicina Reproductiva · disponible al {hoy:%d/%m/%Y}", img)
    cols = [(m, "Medicamento"), (m + 110 * mm, "Disponibles"), (m + 140 * mm, "Vence")]
    x = st_[st_["Vigentes"] > 0] if len(st_) else st_
    if x.empty:
        c.setFont("Helvetica", 11)
        c.drawString(m, y, "Sin stock disponible.")
    for g in GRUPOS:
        sel = x[x["Grupo"] == g] if len(x) else x
        if sel.empty:
            continue
        if y < 40 * mm:
            c.showPage()
            y = alto - m
        c.setFillColor(colors.HexColor("#E4F1D8"))
        c.rect(m, y - 2 * mm, ancho - 2 * m, 7 * mm, stroke=0, fill=1)
        c.setFillColor(colors.HexColor("#1F1A1D"))
        c.setFont("Helvetica-Bold", 10.5)
        c.drawString(m + 2 * mm, y, g.upper())
        y -= 8 * mm
        c.setFont("Helvetica-Bold", 9)
        c.setFillColor(colors.HexColor("#6B5F66"))
        for xx, t in cols:
            c.drawString(xx + 2 * mm, y, t)
        y -= 5.5 * mm
        c.setFont("Helvetica", 10)
        c.setFillColor(colors.HexColor("#1F1A1D"))
        for r in sel.itertuples():
            if y < 20 * mm:
                c.showPage()
                y = alto - m
                c.setFont("Helvetica", 10)
            c.drawString(cols[0][0] + 2 * mm, y, str(r.Medicamento)[:62])
            c.drawRightString(cols[1][0] + 22 * mm, y, f"{r.Vigentes:g}")
            c.drawString(cols[2][0] + 2 * mm, y, _venc_txt(r.Vence))
            c.setStrokeColor(colors.HexColor("#E8E3E6"))
            c.line(m, y - 2 * mm, ancho - m, y - 2 * mm)
            y -= 6.5 * mm
        y -= 4 * mm
    c.setFont("Helvetica-Oblique", 8)
    c.setFillColor(colors.HexColor("#8A7F85"))
    c.drawString(m, 10 * mm, "Disponibilidad sujeta a cambios. Consultar con administración antes de indicar.")
    c.save()
    return buf.getvalue()


def lista_venta(cat: pd.DataFrame) -> pd.DataFrame:
    """Medicamentos activos con su precio de venta (el que se cobra al paciente particular)."""
    c = normalizar_catalogo(cat)
    c = c[c["activo"].str.upper() != "NO"]
    t = pd.DataFrame({"med_id": c["id"], "Medicamento": c["nombre"], "Precio de venta": c["precio_venta"].map(numero),
                      "Actualizado": c["fecha_precio"]})
    return t.sort_values("Medicamento", key=lambda s_: s_.map(lambda v: _sin_acentos(v).lower())).reset_index(drop=True)


def pdf_precios_venta(cat: pd.DataFrame, *, hoy: date | None = None, logo: Any = None) -> bytes:
    """Lista de precios de venta de los medicamentos (sin costos)."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    hoy = hoy or date.today()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    ancho, alto = A4
    c.setTitle(f"Precios de venta medicamentos {hoy:%d-%m-%Y}")
    img = _logo(logo)
    m = 14 * mm
    y = _encabezado(c, ancho, alto, "PRECIOS DE VENTA · MEDICAMENTOS DE FERTILIDAD",
                    f"Vitae Medicina Reproductiva · vigentes al {hoy:%d/%m/%Y}", img)
    t = lista_venta(cat)
    t = t[t["Precio de venta"] > 0]

    def cabecera(y_: float) -> float:
        c.setFillColor(colors.HexColor("#F4F1F3"))
        c.rect(m, y_ - 2 * mm, ancho - 2 * m, 7 * mm, stroke=0, fill=1)
        c.setFillColor(colors.HexColor("#5E1A39"))
        c.setFont("Helvetica-Bold", 9.5)
        c.drawString(m + 2 * mm, y_, "Medicamento")
        c.drawRightString(ancho - m - 2 * mm, y_, "Precio de venta")
        return y_ - 8 * mm

    y = cabecera(y)
    if t.empty:
        c.setFont("Helvetica", 11)
        c.drawString(m, y, "Sin precios de venta cargados.")
    for nombre, precio in zip(t["Medicamento"], t["Precio de venta"]):
        if y < 20 * mm:
            c.showPage()
            y = cabecera(alto - m)
        c.setFillColor(colors.HexColor("#1F1A1D"))
        c.setFont("Helvetica", 10)
        c.drawString(m + 2 * mm, y, str(nombre)[:70])
        c.setFont("Helvetica-Bold", 10.5)
        c.drawRightString(ancho - m - 2 * mm, y, pesos(float(precio)))
        c.setStrokeColor(colors.HexColor("#E8E3E6"))
        c.line(m, y - 2 * mm, ancho - m, y - 2 * mm)
        y -= 6.8 * mm
    c.setFont("Helvetica-Oblique", 8)
    c.setFillColor(colors.HexColor("#8A7F85"))
    c.drawString(m, 10 * mm, "Precios sujetos a cambios sin previo aviso.")
    c.save()
    return buf.getvalue()


def pdf_remito(filas: pd.DataFrame, *, logo: Any = None) -> bytes:
    """Remito de entrega (como «Control entrega medicamentos»): fecha, paciente, lote, descripción,
    vencimiento, cantidad y firmas."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    ancho, alto = A4
    f0 = filas.iloc[0]
    fe = fecha(f0["fecha"])
    c.setTitle(f"Remito {f0['remito']}")
    m = 14 * mm
    sub = f"Remito N° {_txt(f0['remito']).zfill(5)} · {fe:%d/%m/%Y} · {f0['modalidad']}"
    y = _encabezado(c, ancho, alto, "CONTROL ENTREGA MEDICAMENTOS", sub, _logo(logo))
    c.setFont("Helvetica", 11)
    c.setFillColor(colors.HexColor("#1F1A1D"))
    c.drawString(m, y, f"Paciente: {f0['paciente']}")
    y -= 9 * mm
    xs = [m, m + 24 * mm, m + 62 * mm, m + 140 * mm, m + 165 * mm]
    tit = ["FECHA", "N° LOTE", "DESCRIPCIÓN", "VENCIMIENTO", "CANT."]
    c.setFillColor(colors.HexColor("#FBE4D8"))
    c.rect(m, y - 2 * mm, ancho - 2 * m, 7 * mm, stroke=0, fill=1)
    c.setFillColor(colors.HexColor("#1F1A1D"))
    c.setFont("Helvetica-Bold", 9)
    for xx, t in zip(xs, tit):
        c.drawString(xx + 1.5 * mm, y, t)
    y -= 7 * mm
    c.setFont("Helvetica", 10)
    for _, r in filas.iterrows():
        vals = [f"{fecha(r['fecha']):%d/%m/%Y}", _txt(r["lote"]), _txt(r["medicamento"])[:42],
                _venc_txt(pd.to_datetime(r["vencimiento"], errors="coerce")), f"{abs(numero(r['cantidad'])):g}"]
        for xx, v in zip(xs, vals):
            c.drawString(xx + 1.5 * mm, y, v)
        c.setStrokeColor(colors.HexColor("#E8E3E6"))
        c.line(m, y - 2 * mm, ancho - m, y - 2 * mm)
        y -= 6.5 * mm
    if _txt(f0["devolver_antes"]):
        y -= 4 * mm
        c.setFont("Helvetica-Bold", 10.5)
        c.setFillColor(colors.HexColor(BORDO))
        c.drawString(m, y, f"PRÉSTAMO: devolver el mismo medicamento antes del {fecha(f0['devolver_antes']):%d/%m/%Y}.")
    y = max(y - 30 * mm, 30 * mm)
    c.setStrokeColor(colors.HexColor("#1F1A1D"))
    c.setFillColor(colors.HexColor("#1F1A1D"))
    c.setFont("Helvetica-Bold", 9)
    for x0, t in ((m, "FIRMA PACIENTE"), (ancho / 2 + 10 * mm, "FIRMA ADMINISTRACIÓN")):
        c.line(x0, y, x0 + 70 * mm, y)
        c.drawString(x0, y - 5 * mm, t)
    c.save()
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Importar las planillas de Ramiro (STOCK GENERAL, ENTREGA DE MEDICAMENTOS, PRECIOS)
# ---------------------------------------------------------------------------
def _hojas(contenido: bytes, nombre: str = "") -> dict[str, list[list[Any]]]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    out = {}
    for ws in wb.worksheets:
        try:
            ws.reset_dimensions()
        except Exception:
            pass
        out[ws.title] = [list(r) for r in ws.iter_rows(values_only=True)]
    return out


def _n(v: Any) -> str:
    return re.sub(r"\s+", " ", _sin_acentos(v).lower().replace("º", "").replace("°", "")).strip()


def _cols(fila: list[Any], *pruebas: tuple[str, Any]) -> dict[str, int]:
    out = {}
    for i, v in enumerate(fila):
        t = _n(v)
        for k, p in pruebas:
            if k not in out and t and p(t):
                out[k] = i
    return out


def _partes(t: str) -> list[str]:
    """Separa por «/» sin romper lotes como «FSH3-024/3» (los pedazos cortos van con el anterior)."""
    out: list[str] = []
    for p in [p.strip() for p in _txt(t).split("/")]:
        if not p:
            continue
        if out and len(re.sub(r"\(.*?\)", "", p).strip()) < 3:
            out[-1] = f"{out[-1]}/{p}"
        else:
            out.append(p)
    return out


def _qty_paren(t: str) -> list[tuple[str, float | None]]:
    out = []
    for parte in _partes(t):
        m = re.match(r"(.*?)\s*\((\d+(?:[.,]\d+)?)\)\s*$", parte)
        out.append((m.group(1).strip(), numero(m.group(2))) if m else (parte, None))
    return out


def separar_lotes(cantidad: float, venc_txt: Any, lote_txt: Any) -> tuple[list[dict[str, Any]], bool]:
    """«3-26(2) / 10-26(60)» + «D04949(2) / D14114 (56)» con 58 → dos lotes. → (lotes, revisar)."""
    if cantidad <= 0:
        return [], False
    if isinstance(venc_txt, (datetime, date)):
        vencs = [(venc_txt, None)]
    else:
        vencs = _qty_paren(venc_txt)
    lots = _qty_paren(lote_txt)
    n = max(len(vencs), len(lots), 1)
    if len(lots) > 1 and len(vencs) <= 1 and all(q is None for _, q in lots) and all(q is None for _, q in vencs):
        v = vencimiento(vencs[0][0]) if vencs else pd.NaT
        return [{"lote": " / ".join(l for l, _ in lots), "vencimiento": v, "cantidad": cantidad}], True
    qv = [vencs[i][1] if i < len(vencs) else None for i in range(n)]
    ql = [lots[i][1] if i < len(lots) else None for i in range(n)]

    def completar(qs: list[float | None]) -> list[float] | None:
        faltan = [i for i, q in enumerate(qs) if q is None]
        base = sum(q for q in qs if q is not None)
        if len(faltan) > 1:
            return None
        out = [q if q is not None else max(cantidad - base, 0.0) for q in qs]
        return out if abs(sum(out) - cantidad) < 0.0001 else None

    qs = completar(ql) or completar(qv)
    revisar = qs is None
    if qs is None:  # no cierra: lo primero con lo que diga, el resto al último
        qs = [q or 0.0 for q in (qv if any(q is not None for q in qv) else ql)]
        qs[-1] = max(cantidad - sum(qs[:-1]), 0.0)
    out = []
    for i in range(n):
        v = vencimiento(vencs[i][0] if i < len(vencs) else (vencs[-1][0] if vencs else ""))
        lote = lots[i][0] if i < len(lots) else ""
        if qs[i] > 0:
            out.append({"lote": lote.upper(), "vencimiento": v, "cantidad": qs[i]})
    if qv.count(None) < n and ql.count(None) < n and any(a is not None and b is not None and a != b for a, b in zip(qv, ql)):
        revisar = True
    return out, revisar


def leer_planilla(contenido: bytes, nombre: str = "") -> dict[str, Any]:
    """El libro entero → stock (por grupo y lote), precios, ingresos y entregas anteriores."""
    hojas = _hojas(contenido, nombre)
    stock_, precios_, ingresos_, entregas_ = [], [], [], []
    for _, filas in hojas.items():
        i = 0
        while i < len(filas):
            fila = filas[i]
            t = [_n(v) for v in fila]
            # PRECIOS
            if any(x == "listado medicamentos" for x in t):
                col = _cols(fila, ("nombre", lambda x: x == "listado medicamentos"), ("fecha", lambda x: x == "fecha"),
                            ("proveedor", lambda x: x == "proveedor"), ("c30", lambda x: "costo" in x and "30" in x),
                            ("c60", lambda x: "costo" in x and "60" in x), ("c90", lambda x: "costo" in x and "90" in x),
                            ("venta", lambda x: x == "precio venta"), ("farmacia", lambda x: "farmacia" in x),
                            ("kairos", lambda x: "kayros" in x or "kairos" in x))
                ult = max(col.values())
                for f in filas[i + 1:]:
                    if not f or col["nombre"] >= len(f) or not _txt(f[col["nombre"]]):
                        if f and any(_txt(v) for v in f):
                            continue
                        break
                    pct = None
                    for v in f[ult + 1: ult + 4]:
                        if v is None or _txt(v) == "":
                            continue
                        p = numero(v)
                        pct = p * 100 if isinstance(v, (int, float)) and p <= 5 else p
                        break

                    def g(k: str) -> Any:
                        return f[col[k]] if k in col and col[k] < len(f) else None

                    precios_.append({"nombre": _txt(g("nombre")), "fecha": _iso(g("fecha")), "proveedor": _txt(g("proveedor")).upper(),
                                     "costo_30": numero(g("c30")), "costo_60": numero(g("c60")), "costo_90": numero(g("c90")),
                                     "precio_venta": numero(g("venta")), "precio_farmacia": numero(g("farmacia")),
                                     "precio_kairos": numero(g("kairos")), "porcentaje": pct or 0.0})
                i += 1
                continue
            # STOCK (encabezados de grupo)
            if "cantidad" in t and "vencimiento" in t and any("lote" in x for x in t) and any(
                    x in ("fiv ovulos propios", "ovodonacion", "sobrantes") for x in t):
                gname = next(x for x in t if x in ("fiv ovulos propios", "ovodonacion", "sobrantes"))
                grupo = {"fiv ovulos propios": FIV, "ovodonacion": OVO, "sobrantes": SOBRANTES}[gname]
                col = _cols(fila, ("nombre", lambda x: x == gname), ("cant", lambda x: x == "cantidad"),
                            ("venc", lambda x: x == "vencimiento"), ("lote", lambda x: "lote" in x),
                            ("min", lambda x: x.startswith("minimo")), ("obs", lambda x: x.startswith("observacion")),
                            ("rev", lambda x: "revision" in x))
                j = i + 1
                while j < len(filas):
                    f = filas[j]
                    tt = [_n(v) for v in f]
                    if not f or not any(_txt(v) for v in f) or ("cantidad" in tt and "vencimiento" in tt):
                        break
                    if col["nombre"] < len(f) and _txt(f[col["nombre"]]):
                        def g(k: str, f=f) -> Any:
                            return f[col[k]] if k in col and col[k] < len(f) else None
                        rev = g("rev")
                        es_fecha = pd.notna(fecha(rev))
                        obs = " ".join(x for x in (_txt(g("obs")), "" if es_fecha else _txt(rev)) if x)
                        stock_.append({"nombre": _txt(g("nombre")), "grupo": grupo, "cantidad": numero(g("cant")),
                                       "venc": g("venc"), "lote": g("lote"), "minimo": numero(g("min")),
                                       "observacion": obs, "revision": _iso(rev) if es_fecha else ""})
                    j += 1
                i = j
                continue
            # INGRESO MEDICAMENTOS
            if "descripcion" in t and "cantidad" in t and any("factura" in x for x in t):
                col = _cols(fila, ("nombre", lambda x: x == "descripcion"), ("cant", lambda x: x == "cantidad"),
                            ("venc", lambda x: x == "vencimiento"), ("lote", lambda x: "lote" in x),
                            ("fecha", lambda x: "recepcion" in x or x == "fecha"), ("prov", lambda x: x == "proveedor"),
                            ("fac", lambda x: "factura" in x), ("valor", lambda x: x.startswith("valor")))
                j = i + 1
                while j < len(filas) and filas[j] and any(_txt(v) for v in filas[j]):
                    f = filas[j]

                    def g(k: str, f=f) -> Any:
                        return f[col[k]] if k in col and col[k] < len(f) else None
                    if _txt(g("nombre")):
                        ingresos_.append({"nombre": _txt(g("nombre")), "cantidad": numero(g("cant")), "venc": g("venc"),
                                          "lote": _txt(g("lote")).upper(), "fecha": _iso(g("fecha")),
                                          "proveedor": _txt(g("prov")).upper(), "factura": _txt(g("fac")).upper(),
                                          "valor": numero(g("valor"))})
                    j += 1
                i = j
                continue
            # CONTROL ENTREGA
            if "paciente" in t and "descripcion" in t and "cantidad" in t:
                col = _cols(fila, ("fecha", lambda x: x == "fecha"), ("pac", lambda x: x == "paciente"),
                            ("lote", lambda x: "lote" in x), ("nombre", lambda x: x == "descripcion"),
                            ("venc", lambda x: x == "vencimiento"), ("cant", lambda x: x == "cantidad"))
                j = i + 1
                while j < len(filas) and filas[j] and any(_txt(v) for v in filas[j]):
                    f = filas[j]

                    def g(k: str, f=f) -> Any:
                        return f[col[k]] if k in col and col[k] < len(f) else None
                    if _txt(g("nombre")) and _txt(g("pac")):
                        entregas_.append({"fecha": _iso(g("fecha")), "paciente": _txt(g("pac")).upper(),
                                          "lote": _txt(g("lote")).upper(), "nombre": _txt(g("nombre")),
                                          "venc": g("venc"), "cantidad": numero(g("cant"))})
                    j += 1
                i = j
                continue
            i += 1
    return {"stock": stock_, "precios": precios_, "ingresos": ingresos_, "entregas": entregas_}


def importar(leido: dict[str, Any], cat: pd.DataFrame | None, mov: pd.DataFrame | None, *, usuario: str,
             hoy: date | None = None) -> dict[str, Any]:
    """Arma catálogo y movimientos desde la planilla. Lo importado antes desde la planilla se reemplaza; lo
    cargado en la app queda."""
    hoy = hoy or date.today()
    c = normalizar_catalogo(cat)
    m = normalizar_mov(mov)
    m = m[m["origen"] != ORIGEN_PLANILLA].reset_index(drop=True)
    filas, revisar, sin_match = [], [], []

    def med(nombre: str, usados: set[str], **datos: Any) -> str:
        nonlocal c
        mid = buscar_med(c, nombre, usados=usados)
        if mid is None:
            c, mid = alta_catalogo(c, nombre, **datos)
        usados.add(mid)
        return mid

    # 1) Stock (primero: sus nombres son los del día a día)
    for s in leido.get("stock", []):
        usados: set[str] = set()
        mid = med(s["nombre"], usados)
        i = c.index[c["id"] == mid][0]
        if s["minimo"]:
            c.at[i, _COL_MIN[s["grupo"]]] = f"{s['minimo']:g}"
        if s["observacion"]:
            c.at[i, "observacion"] = s["observacion"]
        ls, rv = separar_lotes(s["cantidad"], s["venc"], s["lote"])
        if rv:
            revisar.append(f"{s['nombre']} ({s['grupo']}): lotes o cantidades que no cierran; revisalo en el control físico.")
        for l in ls:
            filas.append(_fila(fecha=s["revision"] or hoy.isoformat(), tipo=STOCK_INICIAL, med_id=mid,
                               medicamento=c.at[i, "nombre"], grupo=s["grupo"], lote=l["lote"],
                               vencimiento=l["vencimiento"].strftime("%Y-%m-%d") if pd.notna(l["vencimiento"]) else "",
                               cantidad=l["cantidad"], origen=ORIGEN_PLANILLA, usuario=usuario,
                               observaciones="Revisar lotes" if rv else ""))
    # 2) Precios
    usados_p: set[str] = set()
    for p in leido.get("precios", []):
        mid = med(p["nombre"], usados_p)
        i = c.index[c["id"] == mid][0]
        for k in ("costo_30", "costo_60", "costo_90", "precio_venta", "precio_farmacia", "precio_kairos", "porcentaje"):
            if p[k]:
                c.at[i, k] = f"{p[k]:.2f}"
        if p["proveedor"]:
            c.at[i, "proveedor"] = p["proveedor"]
        if p["fecha"]:
            c.at[i, "fecha_precio"] = p["fecha"]
    # 3) Ingresos y entregas anteriores (historial: no cambian el stock, que ya vino contado)
    for g_ in leido.get("ingresos", []):
        mid = buscar_med(c, g_["nombre"])
        if mid is None:
            sin_match.append(g_["nombre"])
            c, mid = alta_catalogo(c, g_["nombre"], proveedor=g_["proveedor"])
        v = vencimiento(g_["venc"])
        nom = c.set_index("id").at[mid, "nombre"]
        filas.append(_fila(fecha=g_["fecha"], tipo=INGRESO, med_id=mid, medicamento=nom, grupo=FIV, lote=g_["lote"],
                           vencimiento=v.strftime("%Y-%m-%d") if pd.notna(v) else "", cantidad=g_["cantidad"],
                           costo_unitario=f"{g_['valor'] / g_['cantidad']:.2f}" if g_["valor"] and g_["cantidad"] else "",
                           importe=f"{g_['valor']:.2f}" if g_["valor"] else "", proveedor=g_["proveedor"],
                           factura=g_["factura"], historico="SI", origen=ORIGEN_PLANILLA, usuario=usuario))
        i = c.index[c["id"] == mid][0]
        if g_["proveedor"] and not c.at[i, "proveedor"]:
            c.at[i, "proveedor"] = g_["proveedor"]
    for e in leido.get("entregas", []):
        mid = buscar_med(c, e["nombre"])
        if mid is None:
            sin_match.append(e["nombre"])
            c, mid = alta_catalogo(c, e["nombre"])
        v = vencimiento(e["venc"])
        nom = c.set_index("id").at[mid, "nombre"]
        filas.append(_fila(fecha=e["fecha"], tipo=ENTREGA, med_id=mid, medicamento=nom, grupo=FIV, lote=e["lote"],
                           vencimiento=v.strftime("%Y-%m-%d") if pd.notna(v) else "", cantidad=-abs(e["cantidad"]),
                           paciente=e["paciente"], modalidad=SIN_DATO, historico="SI", origen=ORIGEN_PLANILLA,
                           usuario=usuario))
    out = _agregar(m, filas)
    return {"catalogo": c, "movimientos": out, "revisar": revisar, "sin_match": sorted(set(sin_match)),
            "n_stock": sum(1 for f in filas if f["tipo"] == STOCK_INICIAL), "n_precios": len(leido.get("precios", [])),
            "n_ingresos": len(leido.get("ingresos", [])), "n_entregas": len(leido.get("entregas", []))}
