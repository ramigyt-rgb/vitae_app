"""Presupuestos VMR y Presupuestos VM: presupuestos a pacientes particulares o a obras sociales.

Reglas (las dio Ramiro; son internas, no van en pantalla):
- **Obra social**: los precios llevan el IVA 21 % incluido y **no se discrimina** (el PDF muestra sólo el total).
- **Particular**: el IVA 21 % va **discriminado** (subtotal + IVA + total). El precio de la lista es sin IVA; cada
  renglón dice si lleva IVA. Los medicamentos de fertilidad van con su **precio de venta** del catálogo de
  Medicamentos Fertilidad, que es final: no se les suma IVA.
- Cada empresa tiene su **lista de precios** (precio particular sin IVA y precio obra social con IVA incluido) y su
  numeración (``VMR-2026-0001`` / ``VM-2026-0001``). VMR y VM nunca se mezclan.
- VM se arma por ítems (honorarios, anestesia, quirófano, internación, insumos, medicamentos…).
- Estados: Pendiente, Aceptado, Rechazado, Anulado; un Pendiente con la validez cumplida se ve «Vencido».
- **Moneda** (Ramiro): el precio particular de la lista es de referencia en **dólares** (también puede estar en pesos);
  el de obra social, en pesos. El presupuesto a particular sale en **US$** (válido 30 días) o en **$** (válido 15
  días) si el paciente lo pide en pesos; a obra social, siempre en pesos con IVA incluido. La conversión usa el
  **dólar blue de Salta, venta** (``cotizacion.py``) y **queda fija** con la cotización del momento de emitirlo;
  dólares → pesos se redondea **a $ 100 para arriba** por renglón. Se guardan los dos totales (US$ y $) y la
  cotización usada; el PDF a particular muestra los dos, el de obra social sólo pesos.
- Acceso: Presupuestos VMR administradores y paoa; Presupuestos VM sólo administradores (``vistas`` / ``app``).
"""
from __future__ import annotations

import io
import json
import re
import unicodedata
import uuid
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd

IVA = 0.21
PARTICULAR, OBRA_SOCIAL = "Particular", "Obra social"
DESTINATARIOS = [PARTICULAR, OBRA_SOCIAL]
PENDIENTE, ACEPTADO, RECHAZADO, ANULADO, VENCIDO = "Pendiente", "Aceptado", "Rechazado", "Anulado", "Vencido"
ESTADOS = [PENDIENTE, ACEPTADO, RECHAZADO, ANULADO]
MEDICAMENTO = "Medicamento"
VIGENCIA_DIAS = 15
ARS, USD = "ARS", "USD"
MONEDAS = [USD, ARS]
SIMBOLO = {ARS: "$", USD: "US$"}
VIGENCIA = {ARS: 15, USD: 15}  # Ramiro (dic-2026): 15 días todos
REDONDEO_PESOS = 100

EMPRESAS: dict[str, dict[str, Any]] = {
    "VMR": {"tabla": "presupuestos_vmr", "precios": "presupuestos_vmr_precios", "prefijo": "VMR",
            "nombre": "Vitae Medicina Reproductiva", "modulo": "Presupuestos VMR", "medicamentos": True,
            "categorias": ["Práctica", "Laboratorio", "Honorarios", MEDICAMENTO, "Otro"]},
    "VM": {"tabla": "presupuestos_vm", "precios": "presupuestos_vm_precios", "prefijo": "VM",
           "nombre": "Vitae Medical", "modulo": "Presupuestos VM", "medicamentos": False,
           "categorias": ["Honorarios cirujano", "Ayudante", "Anestesia", "Derecho de quirófano", "Internación",
                          "Insumos", MEDICAMENTO, "Prótesis / material", "Estudios", "Otro"]},
}
TABLAS = {c["tabla"] for c in EMPRESAS.values()} | {c["precios"] for c in EMPRESAS.values()}

COLUMNAS = ["id", "numero", "fecha", "vigencia_dias", "destinatario", "paciente", "dni", "obra_social", "titulo",
            "items", "subtotal", "iva", "total", "estado", "observaciones", "motivo_estado", "creado_por", "creado_el",
            "modificado_por", "modificado_el", "moneda", "cotizacion", "cotizacion_el", "total_ars", "total_usd"]
COLS_PRECIOS = ["id", "categoria", "item", "precio_particular", "precio_obra_social", "lleva_iva", "activo",
                "actualizado_por", "actualizado_el", "moneda", "precio_no_convenida", "nombres_practicas"]
NO_CONVENIDA = "No convenida"
COLS_ITEMS = ["Categoría", "Detalle", "Cantidad", "Precio", "IVA"]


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
    if isinstance(v, (datetime, date, pd.Timestamp)):
        return pd.Timestamp(v).normalize()
    t = _txt(v)
    if not t:
        return pd.NaT
    if re.match(r"^\d{4}-\d{2}-\d{2}", t):
        return pd.to_datetime(t[:10], errors="coerce")
    return pd.to_datetime(t, dayfirst=True, errors="coerce")


def _iso(v: Any) -> str:
    f = fecha(v)
    return "" if pd.isna(f) else f.strftime("%Y-%m-%d")


def _ahora() -> str:
    from vitae.core import fecha as fx

    return fx.sello()


def pesos(v: float) -> str:
    v = round(float(v), 2)
    s = f"{abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if v < 0 else ''}$ {s}"


def dinero(v: float, moneda: str = ARS) -> str:
    """«$ 1.234,56» o «US$ 1.234,56»."""
    t = pesos(v)
    return t.replace("$", "US$", 1) if moneda == USD else t


def moneda_de(v: Any) -> str:
    return USD if _txt(v).upper().replace(" ", "") in {"USD", "US$", "U$S", "U$D", "DOLAR", "DOLARES", "DÓLAR",
                                                         "DÓLARES"} else ARS


def a_pesos(usd: float, cotizacion: float) -> float:
    """Dólares → pesos con la cotización, redondeado a $ 100 para arriba."""
    import math

    if not cotizacion or not usd:
        return 0.0
    return float(math.ceil(round(float(usd) * float(cotizacion) / REDONDEO_PESOS, 6)) * REDONDEO_PESOS)


def a_dolares(ars: float, cotizacion: float) -> float:
    return round(float(ars) / float(cotizacion), 2) if cotizacion and ars else 0.0


def convertir(v: float, de: str, a: str, cotizacion: float | None) -> float:
    if de == a or not v:
        return float(v or 0.0)
    if not cotizacion:
        raise SinCotizacion("Falta la cotización del dólar.")
    return a_pesos(v, cotizacion) if a == ARS else a_dolares(v, cotizacion)


class SinCotizacion(ValueError):
    """Se necesita pasar de una moneda a otra y no hay cotización."""


def _sin_datos(x: pd.DataFrame) -> bool:
    return len(x.columns) == 1 and _norm(x.columns[0]) == "sin datos"


# ---------------------------------------------------------------------------
# Pestañas
# ---------------------------------------------------------------------------
def normalizar(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    if _sin_datos(x):
        x = pd.DataFrame()
    for c in COLUMNAS:
        if c not in x.columns:
            x[c] = ""
    x = x[COLUMNAS + [c for c in x.columns if c not in COLUMNAS]].astype(object)
    for c in x.columns:
        x[c] = x[c].map(_txt)
    x = x[x["id"] != ""].reset_index(drop=True)
    x.loc[x["estado"] == "", "estado"] = PENDIENTE
    x.loc[x["destinatario"] == "", "destinatario"] = PARTICULAR
    x["moneda"] = x["moneda"].map(lambda v: USD if _txt(v).upper() == USD else ARS)
    return x


def normalizar_precios(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    if _sin_datos(x):
        x = pd.DataFrame()
    for c in COLS_PRECIOS:
        if c not in x.columns:
            x[c] = ""
    x = x[COLS_PRECIOS].astype(object)
    for c in x.columns:
        x[c] = x[c].map(_txt)
    x = x[x["item"] != ""].reset_index(drop=True)
    x.loc[x["lleva_iva"] == "", "lleva_iva"] = "SI"
    x.loc[x["activo"] == "", "activo"] = "SI"
    x["moneda"] = x["moneda"].map(lambda v: USD if _txt(v).upper() == USD else ARS)  # precio particular
    sin = x["id"] == ""
    if sin.any():
        x.loc[sin, "id"] = [f"PP-{uuid.uuid4().hex[:8].upper()}" for _ in range(int(sin.sum()))]
    return x


def preparar(raw: pd.DataFrame | None, hoy: date | None = None) -> pd.DataFrame:
    """Presupuestos con fecha, validez, montos y el estado que se ve (un Pendiente vencido se ve «Vencido»)."""
    x = normalizar(raw)
    hoy_ts = pd.Timestamp(hoy or date.today())
    x["_fecha"] = pd.to_datetime(x["fecha"].map(fecha), errors="coerce")
    dias = x["vigencia_dias"].map(numero).where(lambda s: s > 0, VIGENCIA_DIAS)
    x["_vence"] = x["_fecha"] + pd.to_timedelta(dias, unit="D")
    x["_total"] = x["total"].map(numero).astype(float)  # en la moneda del presupuesto
    x["_moneda"] = x["moneda"]
    x["_cotizacion"] = x["cotizacion"].map(numero).astype(float)
    x["_total_ars"] = [numero(a) if _txt(a) else (t if m == ARS else 0.0)
                       for a, t, m in zip(x["total_ars"], x["_total"], x["moneda"])]
    x["_total_usd"] = [numero(u) if _txt(u) else (t if m == USD else 0.0)
                       for u, t, m in zip(x["total_usd"], x["_total"], x["moneda"])]
    x["_total_ars"] = x["_total_ars"].astype(float)
    x["_total_usd"] = x["_total_usd"].astype(float)
    x["_estado"] = [VENCIDO if e == PENDIENTE and pd.notna(v) and v < hoy_ts else e
                    for e, v in zip(x["estado"], x["_vence"])]
    return x.sort_values(["_fecha", "numero"], ascending=False, na_position="last").reset_index(drop=True)


# ---------------------------------------------------------------------------
# Ítems y cuentas
# ---------------------------------------------------------------------------
def items_vacios() -> pd.DataFrame:
    return pd.DataFrame({"Categoría": pd.Series(dtype=object), "Detalle": pd.Series(dtype=object),
                         "Cantidad": pd.Series(dtype=float), "Precio": pd.Series(dtype=float),
                         "IVA": pd.Series(dtype=bool)})


def limpiar_items(df: pd.DataFrame | None) -> pd.DataFrame:
    """Renglones con detalle (cantidad vacía = 1, precio vacío = 0), con los tipos de la tabla editable."""
    if df is None or len(df) == 0:
        return items_vacios()
    filas = []
    for r in df.to_dict("records"):
        det = _txt(r.get("Detalle"))
        if not det:
            continue
        cant = numero(r.get("Cantidad"))
        filas.append({"Categoría": _txt(r.get("Categoría")) or "Otro", "Detalle": det,
                      "Cantidad": cant if cant > 0 else 1.0, "Precio": max(numero(r.get("Precio")), 0.0),
                      "IVA": _si(r.get("IVA"))})
    return pd.DataFrame(filas, columns=COLS_ITEMS).astype({"Categoría": object, "Detalle": object,
                                                           "Cantidad": float, "Precio": float, "IVA": bool}) \
        if filas else items_vacios()


def items_json(items: pd.DataFrame) -> str:
    it = limpiar_items(items)
    return json.dumps([{"cat": r["Categoría"], "det": r["Detalle"], "cant": r["Cantidad"], "precio": r["Precio"],
                        "iva": bool(r["IVA"])} for r in it.to_dict("records")], ensure_ascii=False)


def items_de(texto: Any) -> pd.DataFrame:
    try:
        lista = json.loads(_txt(texto) or "[]")
    except (TypeError, ValueError):
        lista = []
    return limpiar_items(pd.DataFrame([{"Categoría": i.get("cat"), "Detalle": i.get("det"), "Cantidad": i.get("cant"),
                                        "Precio": i.get("precio"), "IVA": i.get("iva")} for i in lista
                                       if isinstance(i, dict)]))


def calcular(items: pd.DataFrame, destinatario: str) -> dict[str, Any]:
    """Particular: subtotal sin IVA + IVA 21 % de los renglones que lo llevan. Obra social: el total (IVA incluido,
    sin discriminar)."""
    it = limpiar_items(items)
    it["Importe"] = (it["Cantidad"] * it["Precio"]).round(2)
    subtotal = round(float(it["Importe"].sum()), 2)
    if destinatario == OBRA_SOCIAL:
        return {"items": it, "subtotal": subtotal, "iva": 0.0, "total": subtotal, "discrimina": False}
    iva = round(float(it.loc[it["IVA"], "Importe"].sum()) * IVA, 2)
    return {"items": it, "subtotal": subtotal, "iva": iva, "total": round(subtotal + iva, 2), "discrimina": True}


def precio_de(fila: dict[str, Any] | pd.Series, destinatario: str, moneda: str = ARS,
              cotizacion: float | None = None, convenido: float | None = None) -> tuple[float, bool]:
    """(precio, lleva IVA) de un renglón de la lista (reglas de Ramiro, dic-2026). Los presupuestos van en pesos:
    - Particular: su valor de referencia en US$ × dólar blue del día (IVA aparte, en el total).
    - Obra social **no convenida** (o convenida sin valor para esa práctica): el valor «No convenidas» en US$ ×
      dólar blue × 1,21 (el IVA va incluido, sin discriminar); si no tiene, el particular.
    - Obra social **convenida** (``convenido`` = su valor vigente en $): ese valor, sin IVA aparte.
    Los pesos que salen del dólar se redondean a $ 100 para arriba. Una fila vieja cargada en $ se toma en $."""
    part, iva = numero(fila.get("precio_particular")), _si(fila.get("lleva_iva"))
    nc = numero(fila.get("precio_no_convenida"))
    mon = moneda_de(fila.get("moneda"))
    if destinatario == OBRA_SOCIAL:
        if convenido is not None and convenido > 0:
            return convertir(float(convenido), ARS, moneda, cotizacion), False
        os_viejo = numero(fila.get("precio_obra_social"))
        if mon != USD and not nc and os_viejo > 0:  # fila vieja en $: su precio de obra social, IVA incluido
            return convertir(os_viejo, ARS, moneda, cotizacion), False
        base = nc if nc > 0 else part
        if not base:
            return 0.0, False
        if not nc and not iva:  # sin valor «No convenidas» y la práctica no lleva IVA: el particular tal cual
            base = base / (1 + IVA)
        if mon == USD:
            if not cotizacion:
                raise SinCotizacion("Falta la cotización del dólar.")
            ars = a_pesos(base * (1 + IVA), cotizacion)
        else:
            ars = a_pesos(base * (1 + IVA), 1.0)
        return convertir(ars, ARS, moneda, cotizacion), False
    if mon == USD:
        return (round(part, 2) if moneda == USD else convertir(part, USD, ARS, cotizacion)), iva
    return convertir(part, ARS, moneda, cotizacion), iva


def lleva_dolares(destinatario: str, convenida: bool) -> bool:
    """Particular y obra social no convenida: total en $ y en US$ (con el blue del día). Convenida: sólo $."""
    return destinatario == PARTICULAR or not convenida


def en_pesos_hoy(fila: dict[str, Any] | pd.Series, cotizacion: float | None) -> tuple[float | None, float | None]:
    """(particular $, no convenidas $) de una práctica con el dólar de hoy, para ver en la lista de precios."""
    try:
        part = precio_de(fila, PARTICULAR, ARS, cotizacion)[0] if numero(fila.get("precio_particular")) else None
    except SinCotizacion:
        part = None
    try:
        nc = precio_de(fila, OBRA_SOCIAL, ARS, cotizacion)[0] if numero(fila.get("precio_no_convenida")) else None
    except SinCotizacion:
        nc = None
    return part, nc


def renglones_de_lista(precios: pd.DataFrame | None, ids: list[str], destinatario: str, moneda: str = ARS,
                       cotizacion: float | None = None, convenidos: dict[str, float] | None = None) -> pd.DataFrame:
    """``convenidos``: id de práctica → valor vigente de la obra social convenida del presupuesto."""
    p = normalizar_precios(precios).set_index("id")
    filas = []
    for i in ids:
        if i not in p.index:
            continue
        f = p.loc[i]
        precio, _ = precio_de(f, destinatario, moneda, cotizacion, (convenidos or {}).get(i))
        filas.append({"Categoría": f["categoria"] or "Otro", "Detalle": f["item"], "Cantidad": 1.0, "Precio": precio,
                      "IVA": _si(f["lleva_iva"])})  # la marca queda aunque sea obra social (por si se cambia)
    return limpiar_items(pd.DataFrame(filas, columns=COLS_ITEMS))


def renglones_medicamentos(catalogo: pd.DataFrame | None, ids: list[str], moneda: str = ARS,
                           cotizacion: float | None = None) -> pd.DataFrame:
    """Medicamentos de fertilidad con su precio de venta en pesos (final: sin IVA aparte); en un presupuesto en
    dólares, pasado con la cotización."""
    from vitae.modulos import medicamentos as md

    c = md.normalizar_catalogo(catalogo).set_index("id")
    filas = [{"Categoría": MEDICAMENTO, "Detalle": c.at[i, "nombre"], "Cantidad": 1.0,
              "Precio": convertir(md.numero(c.at[i, "precio_venta"]), ARS, moneda, cotizacion), "IVA": False}
             for i in ids if i in c.index]
    return limpiar_items(pd.DataFrame(filas, columns=COLS_ITEMS))


def con_destinatario(items: pd.DataFrame, antes: str, ahora: str, precios: pd.DataFrame | None = None,
                     moneda: str = ARS, cotizacion: float | None = None,
                     convenidos: dict[str, float] | None = None) -> pd.DataFrame:
    """Al pasar de particular a obra social (o al revés): lo que está en la lista de precios toma el precio de la
    lista para el nuevo destinatario; lo demás que lleva IVA lo suma o lo saca. ``moneda`` = la del presupuesto
    (a obra social siempre pesos)."""
    it = limpiar_items(items)
    if antes == ahora or it.empty:
        return it
    lista = {(_norm(r["categoria"] or "Otro"), _norm(r["item"])): r for r in normalizar_precios(precios).to_dict("records")}
    for i, r in it.iterrows():
        f = lista.get((_norm(r["Categoría"]), _norm(r["Detalle"])))
        if f is not None:
            it.at[i, "Precio"] = precio_de(f, ahora, moneda, cotizacion, (convenidos or {}).get(f["id"]))[0]
        elif r["IVA"]:
            it.at[i, "Precio"] = round(r["Precio"] * (1 + IVA) if ahora == OBRA_SOCIAL else r["Precio"] / (1 + IVA), 2)
    return it


def con_moneda(items: pd.DataFrame, antes: str, ahora: str, destinatario: str, precios: pd.DataFrame | None,
               cotizacion: float | None, convenidos: dict[str, float] | None = None) -> pd.DataFrame:
    """Al cambiar la moneda del presupuesto: lo de la lista toma su precio de referencia pasado a la nueva moneda;
    lo demás (agregado a mano, medicamentos) se convierte con la cotización."""
    it = limpiar_items(items)
    if antes == ahora or it.empty:
        return it
    lista = {(_norm(r["categoria"] or "Otro"), _norm(r["item"])): r for r in normalizar_precios(precios).to_dict("records")}
    for i, r in it.iterrows():
        f = lista.get((_norm(r["Categoría"]), _norm(r["Detalle"])))
        if f is not None:
            it.at[i, "Precio"] = precio_de(f, destinatario, ahora, cotizacion, (convenidos or {}).get(f["id"]))[0]
        else:
            it.at[i, "Precio"] = convertir(r["Precio"], antes, ahora, cotizacion)
    return it


def repreciar(items: pd.DataFrame, destinatario: str, moneda: str, precios: pd.DataFrame | None,
              cotizacion: float | None, convenidos: dict[str, float] | None = None) -> pd.DataFrame:
    """Lo que viene de la lista toma su precio para este destinatario / obra social / moneda (al cambiar de obra
    social); lo agregado a mano queda igual."""
    it = limpiar_items(items)
    if it.empty:
        return it
    lista = {(_norm(r["categoria"] or "Otro"), _norm(r["item"])): r for r in normalizar_precios(precios).to_dict("records")}
    for i, r in it.iterrows():
        f = lista.get((_norm(r["Categoría"]), _norm(r["Detalle"])))
        if f is not None:
            it.at[i, "Precio"] = precio_de(f, destinatario, moneda, cotizacion, (convenidos or {}).get(f["id"]))[0]
    return it


def equivalente(total: float, moneda: str, cotizacion: float | None) -> tuple[float, float]:
    """(total en pesos, total en dólares) de un presupuesto: el de su moneda tal cual y el otro con la cotización
    (0 si no hay cotización)."""
    if moneda == USD:
        return (a_pesos(total, cotizacion) if cotizacion else 0.0), round(float(total), 2)
    return round(float(total), 2), (a_dolares(total, cotizacion) if cotizacion else 0.0)


# ---------------------------------------------------------------------------
# Alta, edición y estado
# ---------------------------------------------------------------------------
def siguiente_numero(raw: pd.DataFrame | None, prefijo: str, anio: int) -> str:
    x = normalizar(raw)
    pat = re.compile(rf"^{re.escape(prefijo)}-{anio}-(\d+)$")
    nums = [int(m.group(1)) for m in (pat.match(n) for n in x["numero"]) if m]
    return f"{prefijo}-{anio}-{(max(nums) + 1 if nums else 1):04d}"


def validar(datos: dict[str, Any], items: pd.DataFrame) -> str:
    if datos.get("destinatario") not in DESTINATARIOS:
        return "Elegí si es para un particular o una obra social."
    if datos.get("moneda") == USD and not numero(datos.get("cotizacion")):
        return "Falta la cotización del dólar."
    if not _txt(datos.get("paciente")) and not _txt(datos.get("obra_social")):
        return "Poné el paciente o la obra social."
    if datos.get("destinatario") == OBRA_SOCIAL and not _txt(datos.get("obra_social")):
        return "Poné la obra social."
    if pd.isna(fecha(datos.get("fecha"))):
        return "Falta la fecha."
    if limpiar_items(items).empty:
        return "Agregá al menos un renglón."
    return ""


def _fila(datos: dict[str, Any], items: pd.DataFrame) -> dict[str, str]:
    cuenta = calcular(items, datos["destinatario"])
    moneda = USD if datos.get("moneda") == USD else ARS  # obra social convenida: la pantalla la deja en pesos
    cot = numero(datos.get("cotizacion"))
    ars, usd = equivalente(cuenta["total"], moneda, cot)
    return {"moneda": moneda, "cotizacion": f"{cot:.2f}" if cot else "", "cotizacion_el": _txt(datos.get("cotizacion_el")),
            "total_ars": f"{ars:.2f}" if ars or moneda == ARS else "", "total_usd": f"{usd:.2f}" if usd or moneda == USD else "",
            "fecha": _iso(datos.get("fecha")),
            "vigencia_dias": str(int(numero(datos.get("vigencia_dias")) or VIGENCIA.get(moneda, VIGENCIA_DIAS))),
            "destinatario": datos["destinatario"], "paciente": _txt(datos.get("paciente")).upper(),
            "dni": _txt(datos.get("dni")), "obra_social": _txt(datos.get("obra_social")).upper(),
            "titulo": _txt(datos.get("titulo")), "items": items_json(items), "subtotal": f"{cuenta['subtotal']:.2f}",
            "iva": f"{cuenta['iva']:.2f}", "total": f"{cuenta['total']:.2f}",
            "observaciones": _txt(datos.get("observaciones"))}


def alta(raw: pd.DataFrame | None, empresa: str, datos: dict[str, Any], items: pd.DataFrame, *, usuario: str,
         ahora: str = "") -> tuple[pd.DataFrame | None, str, str]:
    """→ (pestaña, id nuevo, error)."""
    err = validar(datos, items)
    if err:
        return None, "", err
    x = normalizar(raw)
    cfg = EMPRESAS[empresa]
    f = fecha(datos.get("fecha"))
    fila = {c: "" for c in x.columns}
    fila.update(_fila(datos, items))
    fila.update({"id": f"PR-{uuid.uuid4().hex[:10].upper()}", "numero": siguiente_numero(x, cfg["prefijo"], f.year),
                 "estado": PENDIENTE, "creado_por": usuario, "creado_el": ahora or _ahora()})
    return pd.concat([x, pd.DataFrame([fila], columns=x.columns)], ignore_index=True), fila["id"], ""


def editar(raw: pd.DataFrame | None, id_: str, datos: dict[str, Any], items: pd.DataFrame, *, usuario: str,
           ahora: str = "") -> tuple[pd.DataFrame | None, str]:
    err = validar(datos, items)
    if err:
        return None, err
    x = normalizar(raw)
    idx = x.index[x["id"] == id_]
    if not len(idx):
        return None, "No encontré el presupuesto."
    i = idx[0]
    if x.at[i, "estado"] == ANULADO:
        return None, "Está anulado: no se edita."
    for k, v in _fila(datos, items).items():
        x.at[i, k] = v
    x.at[i, "modificado_por"], x.at[i, "modificado_el"] = usuario, ahora or _ahora()
    return x, ""


def cambiar_estado(raw: pd.DataFrame | None, id_: str, estado: str, *, usuario: str, motivo: str = "",
                   ahora: str = "") -> tuple[pd.DataFrame | None, str]:
    if estado not in ESTADOS:
        return None, "Estado desconocido."
    if estado == ANULADO and not _txt(motivo):
        return None, "Escribí el motivo."
    x = normalizar(raw)
    idx = x.index[x["id"] == id_]
    if not len(idx):
        return None, "No encontré el presupuesto."
    i = idx[0]
    x.at[i, "estado"], x.at[i, "motivo_estado"] = estado, _txt(motivo)
    x.at[i, "modificado_por"], x.at[i, "modificado_el"] = usuario, ahora or _ahora()
    return x, ""


def duplicar(raw: pd.DataFrame | None, id_: str) -> tuple[dict[str, Any], pd.DataFrame]:
    """Datos e ítems de un presupuesto para armar uno nuevo igual (fecha de hoy)."""
    x = normalizar(raw)
    f = x[x["id"] == id_]
    if f.empty:
        return {}, items_vacios()
    r = f.iloc[0]
    return ({"destinatario": r["destinatario"], "paciente": r["paciente"], "dni": r["dni"],
             "obra_social": r["obra_social"], "titulo": r["titulo"], "observaciones": r["observaciones"],
             "vigencia_dias": int(numero(r["vigencia_dias"]) or VIGENCIA.get(r["moneda"], VIGENCIA_DIAS)),
             "moneda": r["moneda"], "cotizacion": numero(r["cotizacion"]), "cotizacion_el": r["cotizacion_el"]},
            items_de(r["items"]))


def resumen(d: pd.DataFrame, hoy: date | None = None) -> dict[str, Any]:
    """Pendientes (vigentes), aceptados del mes y la tasa de aceptación de los que ya tienen respuesta. Los totales,
    por moneda (nunca se suman dólares con pesos)."""
    hoy_ts = pd.Timestamp(hoy or date.today())
    mes = hoy_ts.to_period("M")
    pend = d[d["_estado"] == PENDIENTE]
    acep = d[d["_estado"] == ACEPTADO]
    acep_mes = acep[acep["_fecha"].dt.to_period("M") == mes] if len(acep) else acep
    respondidos = d[d["_estado"].isin([ACEPTADO, RECHAZADO, VENCIDO])]

    def por_moneda(x: pd.DataFrame) -> dict[str, float]:
        return {m: float(x.loc[x["_moneda"] == m, "_total"].sum()) if len(x) else 0.0 for m in (ARS, USD)}

    return {"pendientes": len(pend), "pendientes_total": por_moneda(pend),
            "aceptados_mes": len(acep_mes), "aceptados_mes_total": por_moneda(acep_mes),
            "tasa": (len(acep) / len(respondidos) * 100) if len(respondidos) else None,
            "vencidos": int((d["_estado"] == VENCIDO).sum())}


# ---------------------------------------------------------------------------
# Lista de precios
# ---------------------------------------------------------------------------
def tabla_precios(precios: pd.DataFrame | None) -> pd.DataFrame:
    p = normalizar_precios(precios)
    return pd.DataFrame({"_id": p["id"].astype(str), "Categoría": p["categoria"].astype(str), "Ítem": p["item"].astype(str),
                         "Moneda": p["moneda"].map(SIMBOLO).astype(str),
                         "Particular (sin IVA)": p["precio_particular"].map(numero).astype(float),
                         "Obra social (IVA incluido)": p["precio_obra_social"].map(numero).astype(float),
                         "Lleva IVA": p["lleva_iva"].map(_si).astype(bool),
                         "Activo": p["activo"].map(_si).astype(bool)})


def aplicar_precios(precios: pd.DataFrame | None, editado: pd.DataFrame, *, usuario: str,
                    ahora: str = "") -> tuple[pd.DataFrame, str]:
    previos = {r["id"]: r for r in normalizar_precios(precios).to_dict("records")}
    filas, vistos = [], set()
    sello = ahora or _ahora()
    for r in editado.to_dict("records"):
        item = _txt(r.get("Ítem"))
        if not item:
            continue
        clave = (_norm(r.get("Categoría")), _norm(item))
        if clave in vistos:
            return normalizar_precios(precios), f"«{item}» está dos veces en la misma categoría."
        vistos.add(clave)
        id_ = _txt(r.get("_id")) or f"PP-{uuid.uuid4().hex[:8].upper()}"
        p = previos.get(id_)
        part = numero(r.get("Particular", r.get("Particular (sin IVA)")))
        os_ = numero(r["Obra social (IVA incluido)"]) if "Obra social (IVA incluido)" in r else \
            numero(p["precio_obra_social"]) if p is not None else 0.0
        nc = numero(r["No convenidas"]) if "No convenidas" in r else \
            numero(p["precio_no_convenida"]) if p is not None else 0.0
        if part < 0 or os_ < 0 or nc < 0:
            return normalizar_precios(precios), f"«{item}»: el precio no puede ser negativo."
        nombres = _txt(r["Nombres en Prácticas"]) if "Nombres en Prácticas" in r else \
            (p["nombres_practicas"] if p is not None else "")
        fila = {"id": id_, "categoria": _txt(r.get("Categoría")) or "Otro", "item": item,
                "precio_particular": f"{part:.2f}" if part else "", "precio_obra_social": f"{os_:.2f}" if os_ else "",
                "lleva_iva": "SI" if _si(r.get("Lleva IVA")) else "NO",
                "activo": "SI" if (r.get("Activo") is None or _si(r.get("Activo"))) else "NO",
                "actualizado_por": usuario, "actualizado_el": sello,
                # sin columna «Moneda» (lista de precios nueva): particular y no convenidas, siempre en US$
                "moneda": moneda_de(r.get("Moneda")) if _txt(r.get("Moneda")) else USD,
                "precio_no_convenida": f"{nc:.2f}" if nc else "",
                "nombres_practicas": nombres}
        if p is not None and all(p[c] == fila[c] for c in ("categoria", "item", "precio_particular",
                                                           "precio_obra_social", "lleva_iva", "activo", "moneda",
                                                           "precio_no_convenida", "nombres_practicas")):
            fila["actualizado_por"], fila["actualizado_el"] = p["actualizado_por"], p["actualizado_el"]
        filas.append(fila)
    return pd.DataFrame(filas, columns=COLS_PRECIOS), ""


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------
def _e(v: Any) -> str:
    return _txt(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _cant(v: float) -> str:
    return f"{v:g}".replace(".", ",")


def pdf(fila: dict[str, Any] | pd.Series, empresa: str, logo: Any = None) -> bytes:
    """Presupuesto en A4: empresa, número, fecha y validez, a quién, el detalle y los totales (particular con IVA
    discriminado; obra social, sólo el total)."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    cfg = EMPRESAS[empresa]
    r = dict(fila)
    bordo, gris = "#8C2853", "#6B5F66"
    base = getSampleStyleSheet()
    E = {"t": ParagraphStyle("t", parent=base["Title"], fontName="Helvetica-Bold", fontSize=18, alignment=0,
                             textColor=colors.HexColor(bordo), leading=22, spaceAfter=0),
         "s": ParagraphStyle("s", parent=base["Normal"], fontName="Helvetica", fontSize=9.5, leading=12,
                             textColor=colors.HexColor(gris)),
         "n": ParagraphStyle("n", parent=base["Normal"], fontName="Helvetica", fontSize=9.2, leading=11.5),
         "b": ParagraphStyle("b", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=10, leading=13),
         "obs": ParagraphStyle("obs", parent=base["Normal"], fontName="Helvetica", fontSize=8.8, leading=11.5,
                               textColor=colors.HexColor("#3A3236"))}
    ancho = A4[0] - 3.2 * cm
    f = fecha(r.get("fecha"))
    dias = int(numero(r.get("vigencia_dias")) or VIGENCIA_DIAS)
    vence = f + timedelta(days=dias) if pd.notna(f) else None
    cab_txt = [Paragraph("Presupuesto", E["t"]),
               Paragraph(_e(f"{cfg['nombre']} · N° {r.get('numero', '')}"), E["s"])]
    c: list[Any] = []
    if logo:
        try:
            img = Image(str(logo), width=2.2 * cm, height=1.6 * cm, kind="proportional")
            t = Table([[cab_txt, img]], colWidths=[ancho - 2.6 * cm, 2.6 * cm])
            t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                                   ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                                   ("LINEBELOW", (0, 0), (-1, -1), 1.2, colors.HexColor(bordo)),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
            c.append(t)
        except Exception:
            c += cab_txt
    else:
        c += cab_txt
    para = []
    if _txt(r.get("paciente")):
        para.append(("Paciente", _txt(r.get("paciente")) + (f" · DNI {_txt(r.get('dni'))}" if _txt(r.get("dni")) else "")))
    if _txt(r.get("obra_social")):
        para.append(("Obra social", _txt(r.get("obra_social"))))
    para.append(("Fecha", f"{f:%d/%m/%Y}" if pd.notna(f) else ""))
    if vence is not None:
        para.append(("Válido hasta", f"{vence:%d/%m/%Y}"))
    if _txt(r.get("titulo")):
        para.append(("Concepto", _txt(r.get("titulo"))))
    datos = Table([[Paragraph(f"<font color='{gris}'>{_e(k)}</font>", E["n"]), Paragraph(_e(v), E["b"])] for k, v in para],
                  colWidths=[3.2 * cm, ancho - 3.2 * cm])
    datos.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]))
    c += [Spacer(1, 10), datos, Spacer(1, 10)]
    dest = _txt(r.get("destinatario")) or PARTICULAR
    mon = USD if _txt(r.get("moneda")).upper() == USD else ARS
    cot = numero(r.get("cotizacion"))
    cuenta = calcular(items_de(r.get("items")), dest)
    it = cuenta["items"]
    filas = [["Detalle", "Cant.", "Precio unitario", "Importe"]]
    for x in it.to_dict("records"):
        det = _e(x["Detalle"])
        if x["Categoría"] and _norm(x["Categoría"]) not in _norm(x["Detalle"]):
            det = f"{det} <font color='{gris}' size='8'>· {_e(x['Categoría'])}</font>"
        filas.append([Paragraph(det, E["n"]), _cant(x["Cantidad"]), dinero(x["Precio"], mon), dinero(x["Importe"], mon)])
    estilo = [("FONTNAME", (0, 0), (-1, -1), "Helvetica"), ("FONTSIZE", (0, 0), (-1, -1), 9.2),
              ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F4F1F3")),
              ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#5E1A39")), ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
              ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#E8E3E6")),
              ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5)]
    tabla = Table(filas, colWidths=[ancho * p for p in (0.52, 0.1, 0.19, 0.19)], repeatRows=1)
    tabla.setStyle(TableStyle(estilo))
    c.append(tabla)
    tot = []
    if cuenta["discrimina"]:
        tot += [["Subtotal", dinero(cuenta["subtotal"], mon)], [f"IVA {IVA * 100:g} %", dinero(cuenta["iva"], mon)]]
    tot.append(["Total", dinero(cuenta["total"], mon)])
    n_tot = len(tot) - 1
    dol = bool(cot) and (dest == PARTICULAR or mon == USD or numero(r.get("total_usd")) > 0)
    if dol:  # particular y no convenida: también en dólares (obra social convenida: sólo pesos)
        ars, usd = equivalente(cuenta["total"], mon, cot)
        tot.append(["Total US$" if mon == ARS else "Total $", dinero(usd, USD) if mon == ARS else pesos(ars)])
    tt = Table(tot, colWidths=[ancho * 0.25, ancho * 0.2], hAlign="RIGHT")
    tt.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), "Helvetica"), ("FONTSIZE", (0, 0), (-1, -1), 10),
                            ("ALIGN", (0, 0), (-1, -1), "RIGHT"), ("FONTNAME", (0, n_tot), (-1, -1), "Helvetica-Bold"),
                            ("FONTSIZE", (0, n_tot), (-1, -1), 12.5), ("TEXTCOLOR", (0, n_tot), (-1, -1), colors.HexColor(bordo)),
                            ("LINEABOVE", (0, n_tot), (-1, n_tot), 0.8, colors.HexColor(bordo)),
                            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    c += [Spacer(1, 6), KeepTogether([tt])]
    if dol:
        cuando = _txt(r.get("cotizacion_el"))
        c += [Spacer(1, 4), Paragraph(
            f"Dólar blue Salta (venta){(' del ' + _e(cuando)) if cuando else ''}: US$ 1 = {_e(pesos(cot))}",
            ParagraphStyle("eq", parent=E["s"], alignment=2))]
    if _txt(r.get("observaciones")):
        c += [Spacer(1, 12), Paragraph("<b>Observaciones</b>", E["n"]),
              Paragraph(_e(r.get("observaciones")).replace("\n", "<br/>"), E["obs"])]
    c += [Spacer(1, 14), Paragraph(f"Presupuesto válido por {dias} días desde su emisión. Los valores pueden "
                                   "modificarse según la evolución del tratamiento.", E["s"])]
    buf = io.BytesIO()

    def pie(canvas, doc):  # noqa: ANN001
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColorRGB(0.42, 0.37, 0.40)
        canvas.drawString(1.6 * cm, 1.0 * cm, f"{cfg['nombre']} · Presupuesto N° {r.get('numero', '')}")
        canvas.drawRightString(A4[0] - 1.6 * cm, 1.0 * cm, f"Página {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.6 * cm, rightMargin=1.6 * cm, topMargin=1.4 * cm,
                            bottomMargin=1.8 * cm, title=f"Presupuesto {r.get('numero', '')}", author="Vitae")
    doc.build(c, onFirstPage=pie, onLaterPages=pie)
    return buf.getvalue()


def nombre_pdf(fila: dict[str, Any] | pd.Series) -> str:
    quien = _norm(fila.get("paciente") or fila.get("obra_social")).replace(" ", "_")[:30]
    return f"presupuesto_{_txt(fila.get('numero')).lower()}{'_' + quien if quien else ''}.pdf"
