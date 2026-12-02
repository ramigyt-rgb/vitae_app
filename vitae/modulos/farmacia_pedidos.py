"""Farmacia → Cotizaciones y Pedidos a proveedores (Vitae Medical).

Ramiro (dic-2026): «una pestaña Cotizaciones y otra Pedidos, donde vincule los proveedores y pueda hacer un listado
rápido con cantidades, separado en Medicamentos, Descartables y Suturas, y me arroje un PDF o una imagen para enviar al
proveedor: que sean institucionales, prolijos y claros». Membrete: sólo el logo (sin «Medical» al lado).

- ``farmacia_pedidos``: un renglón por artículo de cada documento (cotización o pedido) con su número, proveedor,
  estado, grupo y cantidad. Los datos del documento se repiten en cada renglón.
- ``farmacia_proveedores``: contacto de cada proveedor (los nombres salen de Proveedores VM).
- ``farmacia_pedidos_datos``: datos del pie (dónde y cuándo se entrega, a quién se responde).
"""
from __future__ import annotations

import io
import os
import re
import unicodedata
from datetime import date, datetime
from typing import Any, Iterable

import pandas as pd

TABLA = "farmacia_pedidos"
TABLA_PROVEEDORES = "farmacia_proveedores"
TABLA_DATOS = "farmacia_pedidos_datos"
TABLA_PROVEEDORES_VM = "cuenta_corriente_vm"

COTIZACION, PEDIDO = "Cotización", "Pedido"
PREFIJO = {COTIZACION: "COT", PEDIDO: "PED"}
TITULO_DOC = {COTIZACION: "SOLICITUD DE COTIZACIÓN", PEDIDO: "NOTA DE PEDIDO"}
ESTADOS = {COTIZACION: ["Enviada", "Respondida", "Pasada a pedido", "Cerrada"],
           PEDIDO: ["Enviado", "Recibido parcial", "Recibido", "Anulado"]}

MEDICAMENTOS, DESCARTABLES, SUTURAS = "Medicamentos", "Descartables", "Suturas"
GRUPOS = [MEDICAMENTOS, DESCARTABLES, SUTURAS]
_CAT_MEDICAMENTOS = {"medicamentos", "anestesia", "antibioticos", "analgesicos y antiinflamatorios",
                     "soluciones y sueros"}

COLS = ["numero", "tipo", "fecha", "proveedor", "estado", "grupo", "id_articulo", "articulo", "presentacion",
        "cantidad", "unidad", "nota", "observaciones", "entrega", "origen", "creado_por", "creado_el",
        "actualizado_por", "actualizado_el"]
COLS_PROVEEDORES = ["proveedor", "contacto", "telefono", "mail", "nota", "actualizado_por", "actualizado_el"]
COLS_DATOS = ["clave", "valor"]
DATOS = {"entrega": "Lugar de entrega", "horario": "Horario de recepción", "contacto": "Responde",
         "telefono": "Teléfono", "mail": "Mail"}

BORDO = "#8C2853"
BORDO_OSCURO = "#5E1A39"
GRIS = "#6B5F66"
FONDO = "#F7EFF3"
LINEA = "#E6D9DF"


# ---------------------------------------------------------------------------
# Lectura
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
    return "" if s.lower() in {"nan", "none", "nat"} else s


def _num(v: Any) -> float:
    t = _txt(v)
    if not t:
        return 0.0
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return 0.0


def _sin_acentos(v: Any) -> str:
    t = unicodedata.normalize("NFKD", _txt(v).lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def _si(v: Any) -> bool:
    return _sin_acentos(v) in {"true", "1", "si", "s", "yes", "x", "verdadero"}


def _tabla(raw: pd.DataFrame | None, cols: list[str]) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    if len(x.columns) == 1 and _sin_acentos(x.columns[0]) == "sin datos":
        x = pd.DataFrame()
    for c in cols:
        if c not in x.columns:
            x[c] = ""
    x = x[cols].astype(object)
    for c in cols:
        x[c] = x[c].map(_txt)
    return x.reset_index(drop=True)


def normalizar(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = _tabla(raw, COLS)
    x = x[(x["numero"] != "") & (x["articulo"] != "")].reset_index(drop=True)
    x["tipo"] = x["tipo"].map(lambda t: COTIZACION if _sin_acentos(t).startswith("cot") else PEDIDO)
    x["grupo"] = x["grupo"].map(lambda g: next((n for n in GRUPOS if _sin_acentos(n) == _sin_acentos(g)), DESCARTABLES))
    return x


def normalizar_proveedores(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = _tabla(raw, COLS_PROVEEDORES)
    x["proveedor"] = x["proveedor"].map(nombre_proveedor)
    return x[x["proveedor"] != ""].drop_duplicates("proveedor", keep="last").reset_index(drop=True)


def nombre_proveedor(v: Any) -> str:
    return re.sub(r"\s+", " ", _txt(v)).upper()


def datos(raw: pd.DataFrame | None) -> dict[str, str]:
    x = _tabla(raw, COLS_DATOS)
    out = {k: "" for k in DATOS}
    for r in x.to_dict("records"):
        if r["clave"] in out:
            out[r["clave"]] = r["valor"]
    return out


def tabla_datos(valores: dict[str, str]) -> pd.DataFrame:
    return pd.DataFrame([{"clave": k, "valor": _txt(valores.get(k))} for k in DATOS], columns=COLS_DATOS)


def proveedores(raw_vm: pd.DataFrame | None, contactos: pd.DataFrame | None = None,
                catalogo: pd.DataFrame | None = None) -> list[str]:
    """Los proveedores de VM (Proveedores VM), más los que se cargaron con su contacto y los del catálogo."""
    nombres: list[str] = []
    for df, col in ((raw_vm, "proveedor"), (contactos, "proveedor"), (catalogo, "proveedor")):
        if isinstance(df, pd.DataFrame) and len(df):
            cols = {str(c).strip().lower(): c for c in df.columns}
            if col in cols:
                nombres += [nombre_proveedor(v) for v in df[cols[col]]]
    return sorted({n for n in nombres if n})


def contacto(contactos: pd.DataFrame | None, proveedor: str) -> dict[str, str]:
    c = normalizar_proveedores(contactos)
    g = c[c["proveedor"] == nombre_proveedor(proveedor)]
    return g.iloc[0].to_dict() if len(g) else {k: "" for k in COLS_PROVEEDORES} | {"proveedor": proveedor}


def aplicar_contactos(previos: pd.DataFrame | None, editado: pd.DataFrame, *, usuario: str,
                      ahora: str) -> tuple[pd.DataFrame, str]:
    """Contactos de los proveedores editados en la pantalla. → (pestaña completa, error)."""
    prev = {r["proveedor"]: r for r in normalizar_proveedores(previos).to_dict("records")}
    filas, vistos = [], set()
    for r in editado.to_dict("records"):
        p = nombre_proveedor(r.get("Proveedor"))
        if not p:
            continue
        if p in vistos:
            return normalizar_proveedores(previos), f"«{p}» está dos veces."
        vistos.add(p)
        fila = {"proveedor": p, "contacto": _txt(r.get("Contacto")), "telefono": _txt(r.get("Teléfono")),
                "mail": _txt(r.get("Mail")), "nota": _txt(r.get("Nota")), "actualizado_por": usuario,
                "actualizado_el": ahora}
        a = prev.get(p)
        if a is not None and all(a[c] == fila[c] for c in ("contacto", "telefono", "mail", "nota")):
            fila["actualizado_por"], fila["actualizado_el"] = a["actualizado_por"], a["actualizado_el"]
        filas.append(fila)
    return pd.DataFrame(filas, columns=COLS_PROVEEDORES), ""


# ---------------------------------------------------------------------------
# Catálogo → listado rápido
# ---------------------------------------------------------------------------
def grupo_de(categoria: Any, articulo: Any = "") -> str:
    c = _sin_acentos(categoria)
    if "sutur" in c or "sutur" in _sin_acentos(articulo):
        return SUTURAS
    if c in _CAT_MEDICAMENTOS or c.startswith("medicam"):
        return MEDICAMENTOS
    return DESCARTABLES


def catalogo(stock: pd.DataFrame | None) -> pd.DataFrame:
    """Artículos activos del catálogo de Farmacia con su grupo, stock total y lo que falta para el mínimo."""
    cols = ["id_articulo", "articulo", "presentacion", "unidad", "proveedor", "grupo", "stock", "minimo", "falta"]
    if not isinstance(stock, pd.DataFrame) or stock.empty:
        return pd.DataFrame(columns=cols)
    s = stock.copy()
    s.columns = [str(c).strip().lower() for c in s.columns]

    def col(n: str) -> pd.Series:
        return s[n] if n in s.columns else pd.Series("", index=s.index)

    activo = col("activo").map(lambda v: _txt(v) == "" or _si(v))
    out = pd.DataFrame({
        "id_articulo": col("id_articulo").map(_txt), "articulo": col("articulo").map(_txt),
        "presentacion": col("presentacion").map(_txt), "unidad": col("unidad").map(_txt).replace("", "unidad"),
        "proveedor": col("proveedor").map(nombre_proveedor),
        "grupo": [grupo_de(c, a) for c, a in zip(col("categoria"), col("articulo"))],
        "stock": col("stock_quirofano").map(_num) + col("stock_farmacia").map(_num),
        "minimo": col("stock_minimo_quirofano").map(_num) + col("stock_minimo_farmacia").map(_num),
    })
    out = out[activo & (out["articulo"] != "")].copy()
    out["falta"] = (out["minimo"] - out["stock"]).clip(lower=0).round(2)
    out["_g"] = out["grupo"].map(GRUPOS.index)
    out["_a"] = out["articulo"].map(_sin_acentos)
    return out.sort_values(["_g", "_a"]).reset_index(drop=True)[cols]


def renglones(elegidos: Iterable[dict[str, Any]]) -> pd.DataFrame:
    """Lo cargado en la pantalla → renglones limpios (cantidad > 0), ordenados por grupo y artículo."""
    filas = []
    for r in elegidos:
        art = _txt(r.get("articulo"))
        cant = _num(r.get("cantidad"))
        if not art or cant <= 0:
            continue
        grupo = _txt(r.get("grupo"))
        filas.append({"grupo": grupo if grupo in GRUPOS else grupo_de("", art), "id_articulo": _txt(r.get("id_articulo")),
                      "articulo": art, "presentacion": _txt(r.get("presentacion")),
                      "cantidad": round(cant, 2), "unidad": _txt(r.get("unidad")) or "unidad",
                      "nota": _txt(r.get("nota"))})
    x = pd.DataFrame(filas, columns=["grupo", "id_articulo", "articulo", "presentacion", "cantidad", "unidad", "nota"])
    if x.empty:
        return x
    x["_g"] = x["grupo"].map(GRUPOS.index)
    x["_a"] = x["articulo"].map(_sin_acentos)
    return x.sort_values(["_g", "_a"]).drop(columns=["_g", "_a"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Documentos guardados
# ---------------------------------------------------------------------------
def siguiente_numero(raw: pd.DataFrame | None, tipo: str) -> str:
    x = normalizar(raw)
    pre = PREFIJO[tipo]
    nums = [int(m.group(1)) for n in x.loc[x["tipo"] == tipo, "numero"] if (m := re.fullmatch(rf"{pre}-(\d+)", n))]
    return f"{pre}-{(max(nums) + 1 if nums else 1):04d}"


def _fecha_iso(v: Any) -> str:
    if isinstance(v, (datetime, pd.Timestamp)):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, date):
        return v.isoformat()
    return _txt(v)


def alta(raw: pd.DataFrame | None, *, tipo: str, proveedor: str, items: pd.DataFrame, fecha: Any, usuario: str,
         ahora: str, observaciones: str = "", entrega: Any = "", origen: str = "") -> tuple[pd.DataFrame, str]:
    """Guarda un documento nuevo. → (pestaña completa, número)."""
    if tipo not in PREFIJO:
        raise ValueError("Tipo de documento desconocido.")
    proveedor = nombre_proveedor(proveedor)
    if not proveedor:
        raise ValueError("Elegí el proveedor.")
    if items is None or items.empty:
        raise ValueError("No hay artículos con cantidad.")
    x = normalizar(raw)
    numero = siguiente_numero(x, tipo)
    filas = [{"numero": numero, "tipo": tipo, "fecha": _fecha_iso(fecha), "proveedor": proveedor,
              "estado": ESTADOS[tipo][0], "grupo": r["grupo"], "id_articulo": r["id_articulo"],
              "articulo": r["articulo"], "presentacion": r["presentacion"], "cantidad": f"{float(r['cantidad']):g}",
              "unidad": r["unidad"], "nota": r["nota"], "observaciones": _txt(observaciones),
              "entrega": _fecha_iso(entrega), "origen": _txt(origen), "creado_por": usuario, "creado_el": ahora,
              "actualizado_por": usuario, "actualizado_el": ahora} for r in items.to_dict("records")]
    return pd.concat([x, pd.DataFrame(filas, columns=COLS)], ignore_index=True)[COLS], numero


def documentos(raw: pd.DataFrame | None, tipo: str | None = None) -> pd.DataFrame:
    """Un renglón por documento: número, fecha, proveedor, estado y cuántos artículos lleva."""
    x = normalizar(raw)
    if tipo:
        x = x[x["tipo"] == tipo]
    cols = ["numero", "tipo", "fecha", "proveedor", "estado", "renglones", "medicamentos", "descartables", "suturas",
            "origen", "creado_por"]
    if x.empty:
        return pd.DataFrame(columns=cols)
    g = x.groupby("numero", sort=False)
    out = g.agg(tipo=("tipo", "first"), fecha=("fecha", "first"), proveedor=("proveedor", "first"),
                estado=("estado", "first"), renglones=("articulo", "size"), origen=("origen", "first"),
                creado_por=("creado_por", "first")).reset_index()
    for n in GRUPOS:
        out[n.lower()] = out["numero"].map(x[x["grupo"] == n].groupby("numero").size()).fillna(0).astype(int)
    return out.sort_values(["fecha", "numero"], ascending=False).reset_index(drop=True)[cols]


def documento(raw: pd.DataFrame | None, numero: str) -> tuple[dict[str, str], pd.DataFrame]:
    x = normalizar(raw)
    g = x[x["numero"] == numero]
    if g.empty:
        raise ValueError(f"No existe {numero}.")
    cab = {c: g.iloc[0][c] for c in ("numero", "tipo", "fecha", "proveedor", "estado", "observaciones", "entrega",
                                     "origen", "creado_por")}
    items = g[["grupo", "id_articulo", "articulo", "presentacion", "cantidad", "unidad", "nota"]].copy()
    items["cantidad"] = items["cantidad"].map(_num)
    return cab, renglones(items.to_dict("records"))


def cambiar_estado(raw: pd.DataFrame | None, numero: str, estado: str, *, usuario: str, ahora: str) -> pd.DataFrame:
    x = normalizar(raw)
    m = x["numero"] == numero
    if not m.any():
        raise ValueError(f"No existe {numero}.")
    tipo = x.loc[m, "tipo"].iloc[0]
    if estado not in ESTADOS[tipo]:
        raise ValueError(f"Estado no válido para {tipo.lower()}: {estado}.")
    x.loc[m, "estado"] = estado
    x.loc[m, "actualizado_por"] = usuario
    x.loc[m, "actualizado_el"] = ahora
    return x


def pasar_a_pedido(raw: pd.DataFrame | None, numero: str, *, fecha: Any, usuario: str, ahora: str,
                   proveedor: str = "", items: pd.DataFrame | None = None) -> tuple[pd.DataFrame, str]:
    """Una cotización aceptada pasa a pedido (mismos artículos, o los que se ajusten). → (pestaña, número del pedido)."""
    cab, its = documento(raw, numero)
    if cab["tipo"] != COTIZACION:
        raise ValueError(f"{numero} no es una cotización.")
    nuevo, num = alta(raw, tipo=PEDIDO, proveedor=proveedor or cab["proveedor"],
                      items=its if items is None else items, fecha=fecha, usuario=usuario, ahora=ahora,
                      observaciones=cab["observaciones"], origen=numero)
    return cambiar_estado(nuevo, numero, "Pasada a pedido", usuario=usuario, ahora=ahora), num


# ---------------------------------------------------------------------------
# PDF e imagen
# ---------------------------------------------------------------------------
def _fecha_ar(v: Any) -> str:
    t = _txt(v)
    try:
        return pd.Timestamp(t).strftime("%d/%m/%Y") if t else ""
    except (ValueError, TypeError):
        return t


def _cant(v: Any) -> str:
    n = _num(v)
    return f"{n:,.0f}".replace(",", ".") if abs(n - round(n)) < 1e-9 else f"{n:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def texto_intro(tipo: str) -> str:
    if tipo == COTIZACION:
        return ("Solicitamos cotización de los artículos detallados, indicando precio unitario, marca, "
                "plazo de entrega y validez de la oferta.")
    return "Solicitamos la provisión de los artículos detallados a continuación."


def _lineas_pie(cab: dict[str, str], dat: dict[str, str]) -> list[tuple[str, str]]:
    pie = []
    if _txt(cab.get("entrega")):
        pie.append(("Entregar antes del", _fecha_ar(cab["entrega"])))
    for k in ("entrega", "horario", "contacto", "telefono", "mail"):
        if _txt(dat.get(k)):
            pie.append((DATOS[k], dat[k]))
    return pie


def _logo(logo: Any) -> str | None:
    ruta = str(logo) if logo else ""
    return ruta if ruta and os.path.exists(ruta) else None


def pdf(cab: dict[str, str], items: pd.DataFrame, *, contacto_prov: dict[str, str] | None = None,
        datos_pie: dict[str, str] | None = None, logo: Any = None) -> bytes:
    """Documento A4 para el proveedor: logo, tipo y número, proveedor, artículos por grupo y datos de entrega."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    tipo = cab["tipo"]
    con_precio = tipo == COTIZACION
    contacto_prov = contacto_prov or {}
    dat = datos_pie or {}
    bordo, oscuro, gris = colors.HexColor(BORDO), colors.HexColor(BORDO_OSCURO), colors.HexColor(GRIS)
    fondo, linea = colors.HexColor(FONDO), colors.HexColor(LINEA)
    ruta_logo = _logo(logo)
    ancho, alto = A4
    margen = 16 * mm

    def esc(t: Any) -> str:
        return (_txt(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

    st_n = ParagraphStyle("n", fontName="Helvetica", fontSize=9, leading=11.5, textColor=oscuro, alignment=TA_LEFT)
    st_c = ParagraphStyle("c", parent=st_n, fontSize=8.2, leading=10, textColor=gris)
    st_b = ParagraphStyle("b", parent=st_n, fontName="Helvetica-Bold")
    st_h = ParagraphStyle("h", parent=st_n, fontName="Helvetica-Bold", fontSize=7.5, textColor=gris)

    def encabezado(c: Any, doc: Any) -> None:
        c.saveState()
        y = alto - 14 * mm
        if ruta_logo:
            img = ImageReader(ruta_logo)
            iw, ih = img.getSize()
            h = 16 * mm
            c.drawImage(img, margen, y - h + 2 * mm, width=h * iw / ih, height=h, mask="auto")
        c.setFillColor(bordo)
        c.setFont("Helvetica-Bold", 15)
        c.drawRightString(ancho - margen, y - 3 * mm, TITULO_DOC[tipo])
        c.setFillColor(oscuro)
        c.setFont("Helvetica-Bold", 10.5)
        c.drawRightString(ancho - margen, y - 9 * mm, f"N° {cab['numero']}")
        c.setFont("Helvetica", 9)
        c.setFillColor(gris)
        c.drawRightString(ancho - margen, y - 14 * mm, f"Fecha {_fecha_ar(cab['fecha'])}")
        c.setStrokeColor(bordo)
        c.setLineWidth(1.4)
        c.line(margen, y - 18 * mm, ancho - margen, y - 18 * mm)
        # pie de página
        c.setStrokeColor(linea)
        c.setLineWidth(0.6)
        c.line(margen, 13 * mm, ancho - margen, 13 * mm)
        c.setFont("Helvetica", 7.5)
        c.setFillColor(gris)
        c.drawString(margen, 9 * mm, f"{TITULO_DOC[tipo].capitalize()} {cab['numero']} · {cab['proveedor']}")
        c.drawRightString(ancho - margen, 9 * mm, f"Página {doc.page}")
        c.restoreState()

    cuerpo: list[Any] = []
    # proveedor
    datos_prov = [f"<b>{esc(cab['proveedor'])}</b>"]
    if _txt(contacto_prov.get("contacto")):
        datos_prov.append(f"Atención: {esc(contacto_prov['contacto'])}")
    medios = " · ".join(esc(contacto_prov.get(k)) for k in ("telefono", "mail") if _txt(contacto_prov.get(k)))
    if medios:
        datos_prov.append(medios)
    t_prov = Table([[Paragraph("PROVEEDOR", st_h), Paragraph("<br/>".join(datos_prov), st_n)]],
                   colWidths=[30 * mm, ancho - 2 * margen - 30 * mm])
    t_prov.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), fondo), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                                ("LEFTPADDING", (0, 0), (-1, -1), 8)]))
    cuerpo += [t_prov, Spacer(1, 5 * mm), Paragraph(texto_intro(tipo), st_n), Spacer(1, 4 * mm)]

    util = ancho - 2 * margen
    if con_precio:
        anchos = [8 * mm, util - 8 * mm - 36 * mm - 20 * mm - 26 * mm - 24 * mm, 36 * mm, 20 * mm, 26 * mm, 24 * mm]
        cab_t = ["#", "ARTÍCULO", "PRESENTACIÓN", "CANTIDAD", "PRECIO UNIT.", "MARCA"]
    else:
        anchos = [8 * mm, util - 8 * mm - 40 * mm - 24 * mm - 34 * mm, 40 * mm, 24 * mm, 34 * mm]
        cab_t = ["#", "ARTÍCULO", "PRESENTACIÓN", "CANTIDAD", "OBSERVACIÓN"]
    n = 0
    for grupo in GRUPOS:
        g = items[items["grupo"] == grupo] if len(items) else items
        if g.empty:
            continue
        filas = [[Paragraph(f"<b>{grupo.upper()}</b>  <font color='{GRIS}'>· {len(g)} "
                            f"{'artículo' if len(g) == 1 else 'artículos'}</font>",
                            ParagraphStyle("g", parent=st_n, textColor=bordo, fontSize=9.5))] + [""] * (len(anchos) - 1),
                 [Paragraph(h, st_h) for h in cab_t]]
        for r in g.to_dict("records"):
            n += 1
            art = esc(r["articulo"]) + (f"<br/><font size='7.5' color='{GRIS}'>{esc(r['nota'])}</font>"
                                         if con_precio and _txt(r["nota"]) else "")
            fila = [Paragraph(str(n), st_c), Paragraph(art, st_n), Paragraph(esc(r["presentacion"]), st_c),
                    Paragraph(f"<b>{_cant(r['cantidad'])}</b> <font size='7.5' color='{GRIS}'>{esc(r['unidad'])}</font>",
                              st_n)]
            fila += ["", ""] if con_precio else [Paragraph(esc(r["nota"]), st_c)]
            filas.append(fila)
        t = Table(filas, colWidths=anchos, repeatRows=2)
        estilo = [("SPAN", (0, 0), (-1, 0)), ("LINEBELOW", (0, 0), (-1, 0), 1.0, bordo),
                  ("BACKGROUND", (0, 1), (-1, 1), fondo), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                  ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                  ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                  ("LINEBELOW", (0, 2), (-1, -1), 0.4, linea)]
        if con_precio:  # casilleros para que el proveedor complete
            estilo += [("BOX", (4, 2), (4, -1), 0.4, linea), ("BOX", (5, 2), (5, -1), 0.4, linea)]
        t.setStyle(TableStyle(estilo))
        cuerpo += [t, Spacer(1, 5 * mm)]

    if _txt(cab.get("observaciones")):
        cuerpo += [KeepTogether([Paragraph("OBSERVACIONES", st_h), Spacer(1, 1.5 * mm),
                                 Paragraph(esc(cab["observaciones"]).replace("\n", "<br/>"), st_n)]),
                   Spacer(1, 5 * mm)]
    pie = _lineas_pie(cab, dat)
    if pie:
        t_pie = Table([[Paragraph(k.upper(), st_h), Paragraph(esc(v), st_n)] for k, v in pie],
                      colWidths=[42 * mm, util - 42 * mm])
        t_pie.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), 1.0, bordo), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                   ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                                   ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
        cuerpo.append(KeepTogether([t_pie]))

    salida = io.BytesIO()
    doc = SimpleDocTemplate(salida, pagesize=A4, leftMargin=margen, rightMargin=margen, topMargin=38 * mm,
                            bottomMargin=18 * mm, title=f"{TITULO_DOC[tipo].capitalize()} {cab['numero']}",
                            author="Vitae")
    doc.build(cuerpo, onFirstPage=encabezado, onLaterPages=encabezado)
    return salida.getvalue()


def _fuentes(tam: int, negrita: bool = False) -> Any:
    from PIL import ImageFont

    try:
        import reportlab

        base = os.path.join(os.path.dirname(reportlab.__file__), "fonts")
        return ImageFont.truetype(os.path.join(base, "VeraBd.ttf" if negrita else "Vera.ttf"), tam)
    except Exception:  # pragma: no cover
        return ImageFont.load_default(size=tam)


def imagen(cab: dict[str, str], items: pd.DataFrame, *, contacto_prov: dict[str, str] | None = None,
           datos_pie: dict[str, str] | None = None, logo: Any = None) -> bytes:
    """El mismo documento como imagen PNG (para mandar por WhatsApp)."""
    from PIL import Image, ImageDraw

    tipo = cab["tipo"]
    con_precio = tipo == COTIZACION
    contacto_prov = contacto_prov or {}
    dat = datos_pie or {}
    W, M = 1240, 70
    f_t, f_n, f_b, f_c, f_h, f_g = (_fuentes(34, True), _fuentes(22), _fuentes(22, True), _fuentes(19),
                                    _fuentes(16, True), _fuentes(23, True))

    def ancho_txt(t: str, f: Any) -> float:
        return f.getlength(t)

    def partir(t: str, f: Any, maximo: float) -> list[str]:
        palabras, lineas, actual = _txt(t).split(), [], ""
        for p in palabras:
            prueba = f"{actual} {p}".strip()
            if ancho_txt(prueba, f) <= maximo or not actual:
                actual = prueba
            else:
                lineas.append(actual)
                actual = p
        return lineas + ([actual] if actual else []) or [""]

    util = W - 2 * M
    if con_precio:
        cols = [("#", 44), ("ARTÍCULO", util - 44 - 230 - 140 - 150 - 140), ("PRESENTACIÓN", 230),
                ("CANTIDAD", 140), ("PRECIO UNIT.", 150), ("MARCA", 140)]
    else:
        cols = [("#", 44), ("ARTÍCULO", util - 44 - 250 - 160 - 230), ("PRESENTACIÓN", 250), ("CANTIDAD", 160),
                ("OBSERVACIÓN", 230)]
    xs = [M]
    for _, a in cols[:-1]:
        xs.append(xs[-1] + a)

    lienzo: list[Any] = [None]

    # se dibuja dos veces: la primera sólo para medir el alto
    def dibujar(d: Any) -> int:
        y = 60
        if _logo(logo):
            lg = Image.open(_logo(logo)).convert("RGBA")
            h = 110
            lg = lg.resize((int(lg.width * h / lg.height), h))
            if d is not None:
                lienzo[0].paste(lg, (M, y - 5), lg)
        if d is not None:
            for txt, f, color, dy in ((TITULO_DOC[tipo], f_t, BORDO, 0), (f"N° {cab['numero']}", f_b, BORDO_OSCURO, 48),
                                      (f"Fecha {_fecha_ar(cab['fecha'])}", f_c, GRIS, 82)):
                d.text((W - M - ancho_txt(txt, f), y + dy), txt, font=f, fill=color)
        y += 125
        if d is not None:
            d.line((M, y, W - M, y), fill=BORDO, width=3)
        y += 28
        # proveedor
        lineas = [(cab["proveedor"], f_b)]
        if _txt(contacto_prov.get("contacto")):
            lineas.append((f"Atención: {contacto_prov['contacto']}", f_n))
        medios = " · ".join(_txt(contacto_prov.get(k)) for k in ("telefono", "mail") if _txt(contacto_prov.get(k)))
        if medios:
            lineas.append((medios, f_c))
        alto_p = 24 + 32 * len(lineas)
        if d is not None:
            d.rectangle((M, y, W - M, y + alto_p), fill=FONDO)
            d.text((M + 18, y + 16), "PROVEEDOR", font=f_h, fill=GRIS)
            for i, (t, f) in enumerate(lineas):
                d.text((M + 200, y + 12 + 32 * i), t, font=f, fill=BORDO_OSCURO)
        y += alto_p + 26
        for linea_i in partir(texto_intro(tipo), f_n, util):
            if d is not None:
                d.text((M, y), linea_i, font=f_n, fill=BORDO_OSCURO)
            y += 31
        y += 16
        n = 0
        for grupo in GRUPOS:
            g = items[items["grupo"] == grupo] if len(items) else items
            if g.empty:
                continue
            if d is not None:
                d.text((M, y), grupo.upper(), font=f_g, fill=BORDO)
                extra = f" · {len(g)} {'artículo' if len(g) == 1 else 'artículos'}"
                d.text((M + ancho_txt(grupo.upper(), f_g) + 4, y + 3), extra, font=f_c, fill=GRIS)
            y += 36
            if d is not None:
                d.line((M, y, W - M, y), fill=BORDO, width=2)
                d.rectangle((M, y + 2, W - M, y + 38), fill=FONDO)
                for (h, _), x in zip(cols, xs):
                    d.text((x + 8, y + 11), h, font=f_h, fill=GRIS)
            y += 40
            for r in g.to_dict("records"):
                n += 1
                art = partir(r["articulo"], f_n, cols[1][1] - 16)
                if con_precio and _txt(r["nota"]):
                    art_nota = partir(r["nota"], f_c, cols[1][1] - 16)
                else:
                    art_nota = []
                pres = partir(r["presentacion"], f_c, cols[2][1] - 16)
                obs = [] if con_precio else partir(r["nota"], f_c, cols[4][1] - 16)
                alto = max(len(art) * 29 + len(art_nota) * 25, len(pres) * 25, len(obs) * 25, 29) + 18
                if d is not None:
                    d.text((xs[0] + 8, y + 11), str(n), font=f_c, fill=GRIS)
                    yy = y + 9
                    for t in art:
                        d.text((xs[1] + 8, yy), t, font=f_n, fill=BORDO_OSCURO)
                        yy += 29
                    for t in art_nota:
                        d.text((xs[1] + 8, yy), t, font=f_c, fill=GRIS)
                        yy += 25
                    for i, t in enumerate(pres):
                        d.text((xs[2] + 8, y + 11 + 25 * i), t, font=f_c, fill=GRIS)
                    cant = _cant(r["cantidad"])
                    d.text((xs[3] + 8, y + 9), cant, font=f_b, fill=BORDO_OSCURO)
                    d.text((xs[3] + 14 + ancho_txt(cant, f_b), y + 12), _txt(r["unidad"]), font=f_c, fill=GRIS)
                    if con_precio:
                        for x, (_, a) in zip(xs[4:], cols[4:]):
                            d.rectangle((x + 6, y + 6, x + a - 6, y + alto - 6), outline=LINEA, width=2)
                    else:
                        for i, t in enumerate(obs):
                            d.text((xs[4] + 8, y + 11 + 25 * i), t, font=f_c, fill=GRIS)
                    d.line((M, y + alto, W - M, y + alto), fill=LINEA, width=1)
                y += alto
            y += 30
        if _txt(cab.get("observaciones")):
            if d is not None:
                d.text((M, y), "OBSERVACIONES", font=f_h, fill=GRIS)
            y += 28
            for parrafo in _txt(cab["observaciones"]).splitlines() or [""]:
                for t in partir(parrafo, f_n, util):
                    if d is not None:
                        d.text((M, y), t, font=f_n, fill=BORDO_OSCURO)
                    y += 30
            y += 20
        pie = _lineas_pie(cab, dat)
        if pie:
            if d is not None:
                d.line((M, y, W - M, y), fill=BORDO, width=2)
            y += 14
            for k, v in pie:
                vs = partir(v, f_n, util - 330)
                if d is not None:
                    d.text((M, y + 4), k.upper(), font=f_h, fill=GRIS)
                    for i, t in enumerate(vs):
                        d.text((M + 330, y + 30 * i), t, font=f_n, fill=BORDO_OSCURO)
                y += 30 * len(vs) + 8
        y += 30
        if d is not None:
            d.line((M, y, W - M, y), fill=LINEA, width=1)
            t = f"{TITULO_DOC[tipo].capitalize()} {cab['numero']} · {cab['proveedor']}"
            d.text((M, y + 12), t, font=f_c, fill=GRIS)
        return y + 60

    alto_total = dibujar(None)
    img = Image.new("RGB", (W, alto_total), "white")
    lienzo[0] = img
    dib = ImageDraw.Draw(img)
    dibujar(dib)
    salida = io.BytesIO()
    img.save(salida, format="PNG", optimize=True)
    return salida.getvalue()


def nombre_archivo(cab: dict[str, str], extension: str) -> str:
    prov = re.sub(r"[^A-Za-z0-9]+", "_", _sin_acentos(cab["proveedor"]).upper()).strip("_")[:30]
    return f"{cab['numero']}_{prov}.{extension}"


def mensaje(cab: dict[str, str]) -> str:
    """Texto corto para acompañar el archivo (WhatsApp o mail)."""
    if cab["tipo"] == COTIZACION:
        return (f"Hola, les enviamos la solicitud de cotización {cab['numero']} de Vitae. "
                "Quedamos a la espera de precios, plazo de entrega y validez. Gracias.")
    return f"Hola, les enviamos la nota de pedido {cab['numero']} de Vitae. Por favor confirmar recepción. Gracias."


def link_whatsapp(telefono: Any, texto: str) -> str:
    from urllib.parse import quote

    num = re.sub(r"\D", "", _txt(telefono))
    if not num:
        return ""
    if not num.startswith("54"):
        num = "54" + num.lstrip("0")
    return f"https://wa.me/{num}?text={quote(texto)}"


def link_mail(mail: Any, cab: dict[str, str]) -> str:
    from urllib.parse import quote

    m = _txt(mail)
    if "@" not in m:
        return ""
    asunto = f"{TITULO_DOC[cab['tipo']].capitalize()} {cab['numero']} · Vitae"
    return f"mailto:{m}?subject={quote(asunto)}&body={quote(mensaje(cab))}"
