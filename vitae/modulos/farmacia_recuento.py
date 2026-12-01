"""Farmacia → Recuento: contar el stock en el momento y dejar el stock real igual a lo contado.

- Tres listas: **Descartables**, **Medicamentos** y **Suturas** (las 15 categorías se agrupan: ver ``lista_de``).
- Se elige el stock (Quirófano o Farmacia) y se anota lo contado de cada artículo activo de esa lista.
- **Lo que no se anota se toma como 0** (lo pidió Ramiro); antes de guardar se ve cuántos quedan en 0.
- Al guardar, el stock de ese sector queda igual a lo contado y cada diferencia queda en
  ``farmacia_movimientos`` como «Recuento» (stock anterior, nuevo, quién y cuándo). Lote y vencimiento no se tocan.
- Sólo lo hace el usuario ``rchar``.
- **Para pedir**: lo que quedó por debajo del mínimo del sector (pedir = lo que falta para el mínimo) o en 0 sin
  mínimo cargado; se ve al guardar y va en el acta.
- **Acta en PDF**: al guardar, el acta completa (cada artículo: sistema, contado, diferencia; quién, cuándo y
  firmas). Las actas de recuentos anteriores se rearman desde el historial (sólo los artículos que cambiaron).
"""
from __future__ import annotations

import io
import unicodedata
import uuid
from datetime import datetime
from typing import Any, Callable

import pandas as pd

USUARIOS = {"rchar"}
LISTAS = ["Descartables", "Medicamentos", "Suturas"]
SECTORES = {"Quirófano": "quirofano", "Farmacia": "farmacia"}
TIPO = "Recuento"
K = "farm_rec"

_MEDICAMENTOS = {"medicamentos", "anestesia", "antibioticos", "analgesicos y antiinflamatorios", "soluciones y sueros"}


def _norm(v: Any) -> str:
    t = unicodedata.normalize("NFKD", str(v if v is not None else "").strip().lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def _num(v: Any) -> float:
    try:
        x = float(str(v).replace(",", ".")) if str(v).strip() not in ("", "nan", "None") else 0.0
        return 0.0 if x != x else x
    except ValueError:
        return 0.0


def _activo(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    return _norm(v) not in {"false", "0", "no", "falso"}


def puede(usuario: str) -> bool:
    return str(usuario or "").strip().lower() in USUARIOS


def lista_de(categoria: Any) -> str:
    """Medicamentos = medicamentos, anestesia, antibióticos, analgésicos y sueros; Suturas = suturas;
    Descartables = todo lo demás (descartables, curaciones, protección, insumos, limpieza, otros)."""
    c = _norm(categoria)
    if c in _MEDICAMENTOS or c.startswith(("medicament", "anestes", "antibiot", "analges", "solucion", "suero")):
        return "Medicamentos"
    if c.startswith("sutura"):
        return "Suturas"
    return "Descartables"


def planilla(stock: pd.DataFrame, sector: str, lista: str) -> pd.DataFrame:
    """Los artículos activos de la lista con lo que dice el sistema (``sector``: quirofano / farmacia)."""
    cols = ["id_articulo", "Artículo", "Unidad", "Sistema", "Mínimo"]
    if stock is None or stock.empty:
        return pd.DataFrame(columns=cols)
    x = stock[stock["activo"].map(_activo) & stock["categoria"].map(lista_de).eq(lista)]
    x = x[x["articulo"].astype(str).str.strip() != ""]
    out = pd.DataFrame({"id_articulo": x["id_articulo"].astype(str).values,
                        "Artículo": x["articulo"].astype(str).values,
                        "Unidad": x.get("unidad", pd.Series("", index=x.index)).astype(str).values,
                        "Sistema": x[f"stock_{sector}"].map(_num).values,
                        "Mínimo": (x[f"stock_minimo_{sector}"].map(_num).values if f"stock_minimo_{sector}" in x.columns
                                   else 0.0)})
    return out.sort_values("Artículo", key=lambda s: s.map(_norm), kind="stable").reset_index(drop=True)


def cambios(base: pd.DataFrame, contado: dict[str, Any]) -> pd.DataFrame:
    """Diferencias: lo no anotado (vacío) se toma como 0."""
    filas = []
    for _, r in base.iterrows():
        v = contado.get(r["id_articulo"])
        anotado = v is not None and not (isinstance(v, float) and v != v) and str(v).strip() != ""
        nuevo = max(_num(v), 0.0) if anotado else 0.0
        if abs(nuevo - r["Sistema"]) > 1e-9:
            filas.append({"id_articulo": r["id_articulo"], "Artículo": r["Artículo"], "Sistema": r["Sistema"],
                          "Contado": nuevo, "Diferencia": nuevo - r["Sistema"], "anotado": anotado})
    return pd.DataFrame(filas, columns=["id_articulo", "Artículo", "Sistema", "Contado", "Diferencia", "anotado"])


def aplicar(stock: pd.DataFrame, movs: pd.DataFrame, sector: str, lista: str, base: pd.DataFrame,
            contado: dict[str, Any], usuario: str, ahora: datetime | None = None
            ) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Deja el stock igual a lo contado. → (stock, movimientos, cambios)."""
    if not puede(usuario):
        raise PermissionError("El recuento lo hace sólo rchar.")
    ahora = ahora or datetime.now()
    dif = cambios(base, contado)
    st_ = stock.copy()
    col = f"stock_{sector}"
    nombre_sector = "Quirófano" if sector == "quirofano" else "Farmacia"
    filas = []
    pos = {str(i): k for k, i in zip(st_.index, st_["id_articulo"].astype(str))}
    for _, r in dif.iterrows():
        k = pos.get(r["id_articulo"])
        if k is None:
            continue
        st_[col] = st_[col].astype(object)
        st_.at[k, col] = float(r["Contado"])
        if "ultima_actualizacion" in st_.columns:
            st_["ultima_actualizacion"] = st_["ultima_actualizacion"].astype(object)
            st_.at[k, "ultima_actualizacion"] = ahora.strftime("%Y-%m-%d %H:%M:%S")
        filas.append({
            "id_movimiento": f"MOV-{uuid.uuid4().hex[:10].upper()}", "fecha": ahora.strftime("%Y-%m-%d"),
            "hora": ahora.strftime("%H:%M:%S"), "sector": nombre_sector, "tipo": TIPO,
            "id_articulo": r["id_articulo"], "articulo": r["Artículo"], "cantidad": float(r["Diferencia"]),
            "stock_anterior": float(r["Sistema"]), "stock_nuevo": float(r["Contado"]), "responsable": usuario,
            "motivo": f"Recuento de {lista.lower()} · {nombre_sector}",
            "observaciones": "" if r["anotado"] else "Sin anotar en el recuento: queda en 0",
        })
    mv = movs.copy() if isinstance(movs, pd.DataFrame) else pd.DataFrame()
    if filas:
        nuevas = pd.DataFrame(filas)
        for c in mv.columns:
            if c not in nuevas.columns:
                nuevas[c] = 0.0 if c in ("stock_destino_anterior", "stock_destino_nuevo") else ""
        mv = pd.concat([mv, nuevas[list(mv.columns) + [c for c in nuevas.columns if c not in mv.columns]]],
                       ignore_index=True)
    return st_, mv, dif


def datos_acta(sector: str, lista: str, base: pd.DataFrame, contado: dict[str, Any], usuario: str,
               ahora: datetime) -> dict[str, Any]:
    """Lo que va en el acta del recuento recién guardado: todos los artículos de la lista."""
    filas = []
    for _, r in base.iterrows():
        v = contado.get(r["id_articulo"])
        anotado = v is not None and not (isinstance(v, float) and v != v) and str(v).strip() != ""
        nuevo = max(_num(v), 0.0) if anotado else 0.0
        filas.append({"Artículo": r["Artículo"], "Unidad": r.get("Unidad", ""), "Sistema": float(r["Sistema"]),
                      "Contado": nuevo, "Diferencia": nuevo - float(r["Sistema"]), "anotado": anotado,
                      "Mínimo": _num(r.get("Mínimo", 0))})
    return {"sector": "Quirófano" if sector == "quirofano" else "Farmacia", "lista": lista, "fecha": ahora,
            "usuario": usuario, "filas": filas, "completo": True}


def para_pedir(filas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Lo que habría que pedir según lo contado: lo que quedó por debajo del mínimo (pedir = lo que falta para
    llegar al mínimo) y lo que quedó en 0 sin mínimo cargado (cantidad a definir)."""
    out = []
    for f in filas:
        minimo, hay = _num(f.get("Mínimo", 0)), _num(f.get("Contado", 0))
        if minimo > 0 and hay < minimo:
            out.append({"Artículo": f["Artículo"], "Unidad": f.get("Unidad", ""), "Hay": hay, "Mínimo": minimo,
                        "Pedir": minimo - hay})
        elif minimo <= 0 and hay <= 0:
            out.append({"Artículo": f["Artículo"], "Unidad": f.get("Unidad", ""), "Hay": hay, "Mínimo": 0.0,
                        "Pedir": None})
    return sorted(out, key=lambda f: (f["Pedir"] is None, _norm(f["Artículo"])))


def actas_anteriores(movs: pd.DataFrame) -> list[dict[str, Any]]:
    """Recuentos guardados, del más nuevo al más viejo (desde el historial: sólo lo que cambió)."""
    if movs is None or movs.empty or "tipo" not in movs.columns:
        return []
    x = movs[movs["tipo"].astype(str) == TIPO]
    if x.empty:
        return []
    out = []
    for (f, h, sec, mot), g in x.groupby(["fecha", "hora", "sector", "motivo"], sort=False):
        lista = next((l for l in LISTAS if l.lower() in str(mot).lower()), "")
        try:
            cuando = datetime.strptime(f"{str(f)[:10]} {str(h)[:8]}", "%Y-%m-%d %H:%M:%S")
        except ValueError:
            cuando = pd.to_datetime(f"{f} {h}", errors="coerce")
            cuando = cuando.to_pydatetime() if pd.notna(cuando) else datetime.now()
        filas = [{"Artículo": r["articulo"], "Unidad": "", "Sistema": _num(r["stock_anterior"]),
                  "Contado": _num(r["stock_nuevo"]), "Diferencia": _num(r["stock_nuevo"]) - _num(r["stock_anterior"]),
                  "anotado": not str(r.get("observaciones", "")).startswith("Sin anotar")} for _, r in g.iterrows()]
        out.append({"sector": str(sec), "lista": lista, "fecha": cuando,
                    "usuario": str(g["responsable"].iloc[0]) if "responsable" in g.columns else "",
                    "filas": sorted(filas, key=lambda f_: _norm(f_["Artículo"])), "completo": False})
    return sorted(out, key=lambda a_: a_["fecha"], reverse=True)


def _t(v: Any) -> str:
    s = str(v if v is not None else "")
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("−", "-")


def acta_pdf(acta: dict[str, Any], logo: Any = None) -> bytes:
    """Acta del recuento: encabezado, resumen, cada artículo (sistema, contado, diferencia) y firmas."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    bordo, gris, verde, rojo = "#8C2853", "#6B5F66", "#2F7D4F", "#B14E5E"
    base = getSampleStyleSheet()
    E = {"t": ParagraphStyle("t", parent=base["Title"], fontName="Helvetica-Bold", fontSize=17, alignment=0,
                             textColor=colors.HexColor(bordo), leading=21, spaceAfter=2),
         "s": ParagraphStyle("s", parent=base["Normal"], fontName="Helvetica", fontSize=9.5, leading=12,
                             textColor=colors.HexColor(gris)),
         "n": ParagraphStyle("n", parent=base["Normal"], fontName="Helvetica", fontSize=8.4, leading=10),
         "nota": ParagraphStyle("nota", parent=base["Normal"], fontName="Helvetica-Oblique", fontSize=7.8,
                                leading=9.6, textColor=colors.HexColor(gris))}
    ancho = A4[0] - 3 * cm
    filas = acta.get("filas", [])
    cuando: datetime = acta["fecha"]
    titulo = Paragraph("Acta de recuento de stock", E["t"])
    sub = Paragraph(_t(f"Stock {acta['sector']} · {acta['lista'] or 'Recuento'} · {cuando:%d/%m/%Y %H:%M} · "
                       f"realizó {acta.get('usuario') or '—'}"), E["s"])
    c: list[Any] = []
    cab = [titulo, sub]
    if logo:
        try:
            img = Image(str(logo), width=1.5 * cm, height=1.5 * cm, kind="proportional")
            t = Table([[img, cab]], colWidths=[1.9 * cm, ancho - 1.9 * cm])
            t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                   ("LINEBELOW", (0, 0), (-1, -1), 1.2, colors.HexColor(bordo))]))
            c.append(t)
        except Exception:
            c += cab
    else:
        c += cab
    faltan = sum(-f["Diferencia"] for f in filas if f["Diferencia"] < 0)
    sobran = sum(f["Diferencia"] for f in filas if f["Diferencia"] > 0)
    con_dif = sum(1 for f in filas if abs(f["Diferencia"]) > 1e-9)
    sin_anotar = sum(1 for f in filas if not f["anotado"])
    res = [["Artículos", "Con diferencia", "Unidades de menos", "Unidades de más", "Sin anotar (quedan en 0)"],
           [str(len(filas)), str(con_dif), _cant(faltan), _cant(sobran), str(sin_anotar)]]
    tr = Table(res, colWidths=[ancho / 5] * 5)
    tr.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), "Helvetica"), ("FONTSIZE", (0, 0), (-1, 0), 7.8),
                            ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"), ("FONTSIZE", (0, 1), (-1, 1), 12),
                            ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor(gris)), ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#E2DADE")),
                            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    c += [Spacer(1, 10), tr, Spacer(1, 10)]
    datos = [["Artículo", "Unidad", "Sistema", "Contado", "Diferencia"]]
    estilo = [("FONTNAME", (0, 0), (-1, -1), "Helvetica"), ("FONTSIZE", (0, 0), (-1, -1), 8.4),
              ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F4F1F3")),
              ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#5E1A39")), ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
              ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#E8E3E6")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
              ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5)]
    for k, f in enumerate(filas, start=1):
        d = f["Diferencia"]
        datos.append([Paragraph(_t(f["Artículo"]) + ("" if f["anotado"] else " <font color='#B14E5E'>(sin anotar)</font>"),
                                E["n"]), _t(f.get("Unidad", "")), _cant(f["Sistema"]), _cant(f["Contado"]),
                      ("+" if d > 0 else "") + _cant(d) if abs(d) > 1e-9 else "—"])
        if abs(d) > 1e-9:
            estilo += [("TEXTCOLOR", (4, k), (4, k), colors.HexColor(verde if d > 0 else rojo)),
                       ("FONTNAME", (4, k), (4, k), "Helvetica-Bold")]
    t = Table(datos, colWidths=[ancho * p for p in (0.46, 0.14, 0.13, 0.13, 0.14)], repeatRows=1)
    t.setStyle(TableStyle(estilo))
    c.append(t)
    if not acta.get("completo"):
        c.append(Paragraph("Acta armada desde el historial: figuran sólo los artículos que cambiaron.", E["nota"]))
    pedir = para_pedir(filas) if acta.get("completo") else []
    if pedir:
        h = ParagraphStyle("h", parent=base["Heading2"], fontName="Helvetica-Bold", fontSize=12,
                           textColor=colors.HexColor("#5E1A39"), spaceBefore=12, spaceAfter=4)
        dp = [["Artículo", "Unidad", "Hay", "Mínimo", "Pedir"]]
        for f in pedir:
            dp.append([Paragraph(_t(f["Artículo"]), E["n"]), _t(f["Unidad"]), _cant(f["Hay"]),
                       _cant(f["Mínimo"]) if f["Mínimo"] else "—",
                       _cant(f["Pedir"]) if f["Pedir"] is not None else "a definir"])
        tp = Table(dp, colWidths=[ancho * p for p in (0.46, 0.14, 0.13, 0.13, 0.14)], repeatRows=1)
        tp.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), "Helvetica"), ("FONTSIZE", (0, 0), (-1, -1), 8.4),
                                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F4F1F3")),
                                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#5E1A39")),
                                ("FONTNAME", (4, 1), (4, -1), "Helvetica-Bold"), ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
                                ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#E8E3E6")),
                                ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5)]))
        c += [Paragraph(f"Para pedir ({len(pedir)})", h), tp,
              Paragraph("Pedir = lo que falta para llegar al mínimo. «a definir»: quedó en 0 y no tiene mínimo cargado.",
                        E["nota"])]
    firmas = Table([["", "", ""], ["Realizó", "", "Controló"]], colWidths=[ancho * 0.4, ancho * 0.2, ancho * 0.4],
                   rowHeights=[1.6 * cm, None])
    firmas.setStyle(TableStyle([("LINEABOVE", (0, 1), (0, 1), 0.6, colors.black),
                                ("LINEABOVE", (2, 1), (2, 1), 0.6, colors.black), ("ALIGN", (0, 1), (-1, 1), "CENTER"),
                                ("FONTNAME", (0, 1), (-1, 1), "Helvetica"), ("FONTSIZE", (0, 1), (-1, 1), 8.5)]))
    c += [Spacer(1, 18), KeepTogether([firmas])]
    buf = io.BytesIO()

    def pie(canvas, doc):  # noqa: ANN001
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColorRGB(0.42, 0.37, 0.40)
        canvas.drawString(1.5 * cm, 1.0 * cm, f"Vitae · Farmacia · Acta de recuento {cuando:%d/%m/%Y %H:%M}")
        canvas.drawRightString(A4[0] - 1.5 * cm, 1.0 * cm, f"Página {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.5 * cm, rightMargin=1.5 * cm, topMargin=1.3 * cm,
                            bottomMargin=1.6 * cm, title="Acta de recuento de stock", author="Vitae")
    doc.build(c, onFirstPage=pie, onLaterPages=pie)
    return buf.getvalue()


def nombre_acta(acta: dict[str, Any]) -> str:
    lista = (acta.get("lista") or "recuento").lower()
    sector = "quirofano" if acta.get("sector") == "Quirófano" else "farmacia"
    return f"acta_recuento_{lista}_{sector}_{acta['fecha']:%Y%m%d_%H%M}.pdf"


def _boton_acta(st: Any, acta: dict[str, Any], clave: str, etiqueta: str = "Acta en PDF") -> None:
    k = f"{K}_pdf_{clave}"
    if st.button(etiqueta, key=f"{k}_b", icon=":material/picture_as_pdf:", use_container_width=True):
        try:
            from vitae.core.config import LOGO_PATH
            logo = LOGO_PATH if LOGO_PATH.exists() else None
        except Exception:
            logo = None
        try:
            st.session_state[k] = acta_pdf(acta, logo)
        except Exception as exc:
            if type(exc).__name__ in {"RerunException", "StopException"}:
                raise
            st.error(f"No se pudo armar el PDF ({type(exc).__name__}).")
    if st.session_state.get(k):
        import streamlit.components.v1 as components

        from vitae.core.descarga import html_botones

        nombre = nombre_acta(acta)
        components.html(html_botones(st.session_state[k], nombre, "Acta", mime="application/pdf", titulo=nombre),
                        height=64)


def _cant(v: float) -> str:
    return f"{int(v):,}".replace(",", ".") if float(v).is_integer() else f"{v:,.2f}".replace(",", "X").replace(
        ".", ",").replace("X", ".")


def render(st: Any, *, stock: pd.DataFrame, movs: pd.DataFrame, usuario: str,
           guardar: Callable[[pd.DataFrame, pd.DataFrame, str], Any]) -> None:
    if not puede(usuario):
        st.info("El recuento lo hace sólo rchar.")
        return
    aviso = st.session_state.pop(f"{K}_aviso", None)
    if aviso:
        st.success(aviso)
    ultima = st.session_state.get(f"{K}_acta")
    if ultima:
        _boton_acta(st, ultima, "ultima", f"Acta del recuento de {ultima['lista'].lower()} · {ultima['sector']} "
                                          f"({ultima['fecha']:%d/%m %H:%M})")
        pedir = para_pedir(ultima["filas"])
        if pedir:
            with st.expander(f"Para pedir · {ultima['lista'].lower()} {ultima['sector']} ({len(pedir)})", expanded=True):
                st.dataframe(pd.DataFrame({
                    "Artículo": [f["Artículo"] for f in pedir], "Unidad": [f["Unidad"] for f in pedir],
                    "Hay": [_cant(f["Hay"]) for f in pedir],
                    "Mínimo": [_cant(f["Mínimo"]) if f["Mínimo"] else "—" for f in pedir],
                    "Pedir": [_cant(f["Pedir"]) if f["Pedir"] is not None else "a definir" for f in pedir]}),
                    hide_index=True, use_container_width=True)
    c1, c2 = st.columns([1, 1.6])
    sector_txt = c1.segmented_control("Stock", list(SECTORES), key=f"{K}_sector", default="Quirófano") or "Quirófano"
    lista = c2.segmented_control("Lista", LISTAS, key=f"{K}_lista", default="Descartables") or "Descartables"
    sector = SECTORES[sector_txt]
    base = planilla(stock, sector, lista)
    if base.empty:
        st.info(f"No hay artículos activos de {lista.lower()}.")
        return
    precargar = st.toggle("Empezar con lo que dice el sistema", key=f"{K}_pre")
    version = st.session_state.get(f"{K}_v", 0)
    tabla = base[["Artículo", "Unidad", "Sistema"]].copy()
    tabla["Contado"] = base["Sistema"].astype(float) if precargar else pd.Series([None] * len(base), dtype="float")
    ed = st.data_editor(
        tabla, key=f"{K}_ed_{sector}_{lista}_{int(precargar)}_{version}", hide_index=True, use_container_width=True,
        disabled=["Artículo", "Unidad", "Sistema"], height=min(42 + 35 * len(tabla), 620),
        column_config={"Sistema": st.column_config.NumberColumn("Sistema", format="%g"),
                       "Contado": st.column_config.NumberColumn("Contado", min_value=0, step=1, format="%g")})
    contado = dict(zip(base["id_articulo"], ed["Contado"].tolist()))
    dif = cambios(base, contado)
    anotados = sum(1 for v in ed["Contado"] if v is not None and v == v)
    a_cero = dif[~dif["anotado"]] if len(dif) else dif
    st.markdown(f"**{anotados} de {len(base)} anotados** · {len(dif)} cambian"
                + (f" · **{len(a_cero)} sin anotar quedan en 0**" if len(a_cero) else ""))
    if len(dif):
        with st.expander(f"Ver los {len(dif)} cambios", expanded=len(dif) <= 12):
            st.dataframe(pd.DataFrame({
                "Artículo": dif["Artículo"], "Sistema": dif["Sistema"].map(_cant), "Contado": dif["Contado"].map(_cant),
                "Diferencia": [("+" if d > 0 else "") + _cant(d) for d in dif["Diferencia"]],
                "": ["sin anotar" if not a else "" for a in dif["anotado"]]}), hide_index=True, use_container_width=True)
    if st.button(f"Guardar recuento de {lista.lower()} · {sector_txt}", key=f"{K}_g", type="primary",
                 icon=":material/inventory:", use_container_width=True, disabled=not len(dif)):
        try:
            nuevo_stock, nuevos_movs, d = aplicar(stock, movs, sector, lista, base, contado, usuario)
        except PermissionError as exc:
            st.error(str(exc))
            return
        if guardar(nuevo_stock, nuevos_movs, f"Recuento guardado: {len(d)} artículos actualizados."):
            st.session_state[f"{K}_v"] = version + 1
            st.session_state[f"{K}_acta"] = datos_acta(sector, lista, base, contado, usuario, datetime.now())
            st.session_state.pop(f"{K}_pdf_ultima", None)
            st.session_state[f"{K}_aviso"] = f"Recuento de {lista.lower()} ({sector_txt}) guardado: {len(d)} cambios."
            st.rerun()
    _anteriores(st, movs)


def _anteriores(st: Any, movs: pd.DataFrame) -> None:
    actas = actas_anteriores(movs)
    if not actas:
        return
    with st.expander("Actas de recuentos anteriores"):
        etiquetas = [f"{a['fecha']:%d/%m/%Y %H:%M} · {a['lista'] or 'Recuento'} · {a['sector']} · {len(a['filas'])} cambios"
                     for a in actas]
        i = st.selectbox("Recuento", range(len(actas)), key=f"{K}_ant", format_func=lambda j: etiquetas[j])
        _boton_acta(st, actas[int(i)], f"ant_{int(i)}")
