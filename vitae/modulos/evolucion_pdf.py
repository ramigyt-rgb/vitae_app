"""Informe PDF de la Evolución anual: el período elegido contra el mismo período del año anterior.

Portada con el contexto (inflación, dólar), los números clave de VMR, VM y el total, lo que más subió y lo que más
bajó; después cada área con su detalle, los precios contra la inflación, todos los años y qué datos hay cargados.
"""
from __future__ import annotations

import io
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from vitae.modulos import evolucion as ev

BORDO = "#8C2853"
BORDO_OSC = "#5E1A39"
VERDE = "#2F7D4F"
ROJO = "#B14E5E"
GRIS = "#6B5F66"
_REEMPLAZOS = {"−": "-", "→": "->", "●": "-", "…": "...", " ": " "}


def _t(v: Any) -> str:
    """Texto seguro para las fuentes del PDF."""
    s = str(v if v is not None else "")
    for a, b in _REEMPLAZOS.items():
        s = s.replace(a, b)
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _estilos():
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet

    base = getSampleStyleSheet()
    return {
        "titulo": ParagraphStyle("t", parent=base["Title"], fontName="Helvetica-Bold", fontSize=18,
                                 textColor=colors.HexColor(BORDO), alignment=0, spaceAfter=2, leading=22),
        "sub": ParagraphStyle("s", parent=base["Normal"], fontName="Helvetica", fontSize=9.5,
                              textColor=colors.HexColor(GRIS), spaceAfter=8, leading=12),
        "h": ParagraphStyle("h", parent=base["Heading2"], fontName="Helvetica-Bold", fontSize=12.5,
                            textColor=colors.HexColor(BORDO_OSC), spaceBefore=12, spaceAfter=5),
        "h3": ParagraphStyle("h3", parent=base["Heading3"], fontName="Helvetica-Bold", fontSize=9.8,
                             textColor=colors.HexColor(BORDO_OSC), spaceBefore=7, spaceAfter=3),
        "n": ParagraphStyle("n", parent=base["Normal"], fontName="Helvetica", fontSize=8.8, leading=11.5),
        "nota": ParagraphStyle("nota", parent=base["Normal"], fontName="Helvetica-Oblique", fontSize=7.6,
                               textColor=colors.HexColor(GRIS), leading=9.6),
        "celda": ParagraphStyle("c", parent=base["Normal"], fontName="Helvetica", fontSize=7.8, leading=9.4),
    }


def _tabla(filas: list[list[Any]], anchos: list[float], *, totales: list[int] | None = None,
           colores: dict[tuple[int, int], str] | None = None, izq: int = 1):
    from reportlab.lib import colors
    from reportlab.platypus import Table, TableStyle

    t = Table(filas, colWidths=anchos, repeatRows=1)
    estilo = [
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"), ("FONTSIZE", (0, 0), (-1, -1), 7.8),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 2.4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.4), ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("ALIGN", (izq, 0), (-1, -1), "RIGHT"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#E8E3E6")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F4F1F3")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor(BORDO_OSC)),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
    ]
    for r in totales or []:
        estilo += [("FONTNAME", (0, r), (-1, r), "Helvetica-Bold"),
                   ("LINEABOVE", (0, r), (-1, r), 0.6, colors.HexColor("#CFC6CB"))]
    for (r, c), color in (colores or {}).items():
        estilo += [("TEXTCOLOR", (c, r), (c, r), colors.HexColor(color)), ("FONTNAME", (c, r), (c, r), "Helvetica-Bold")]
    t.setStyle(TableStyle(estilo))
    return t


def _color(var: Any, sentido: int) -> str | None:
    j = ev.juicio(var, sentido)
    return VERDE if j == "bien" else ROJO if j == "mal" else None


def _valores(f: dict[str, Any], vista: str) -> tuple[Any, Any, str]:
    if f["moneda"] in ("n", "USD"):
        return f["ant"], f["act"], f["moneda"]
    if vista == "real":
        return f.get("ant_real"), f.get("act_real"), "ARS"
    if vista == "usd":
        return f.get("ant_usd"), f.get("act_usd"), "USD"
    return f["ant"], f["act"], "ARS"


def _empresas(x: pd.DataFrame) -> list[str]:
    emp = [e for e in (ev.VMR, ev.VM, ev.VITAE) if e in set(x["empresa"])]
    return emp + ([ev.TOTAL] if len(emp) > 1 else [])


def _cabeceras(a: ev.Analisis, saldo: bool) -> tuple[str, str]:
    if saldo:
        return (f"Al {pd.Period(a.per.inicio_saldo, freq='M').end_time:%d/%m/%Y}",
                f"Al {pd.Period(a.per.fin, freq='M').end_time:%d/%m/%Y}")
    return a.per.anterior.texto, a.per.texto


def _area(a: ev.Analisis, area: str, vista: str, E: dict[str, Any], ancho: float) -> list[Any]:
    from reportlab.platypus import KeepTogether, Paragraph

    c = a.comparacion
    x = c[(c["area"] == area) & (c["dim"] == "")]
    if x.empty:
        return []
    saldo = area in ("Deuda", "Plata disponible")
    t_ant, t_act = _cabeceras(a, saldo)
    filas = [["Indicador", "", t_ant, t_act, "Var. pesos", "Var. real", "Var. US$"]]
    totales, colores, notas = [], {}, []
    for ind_, cfg in ev.INDICADORES.items():
        if cfg.area != area:
            continue
        xi = x[x["ind"] == ind_]
        if xi.empty:
            continue
        if cfg.nota:
            notas.append(f"{cfg.nombre}: {cfg.nota}")
        for mon in ("ARS", "n", "USD"):
            xm = xi[xi["moneda"] == mon]
            for k, e in enumerate(_empresas(xm)):
                f = xm[xm["empresa"] == e].iloc[0].to_dict()
                ant, act, m = _valores(f, vista)
                nombre = (cfg.nombre + (" (US$)" if mon == "USD" else "")) if k == 0 else ""
                r = len(filas)
                filas.append([Paragraph(_t(nombre), E["celda"]), ev.NOMBRE_EMPRESA[e].replace("Total Vitae", "Total"),
                              ev.dinero(ant, m), ev.dinero(act, m), _t(ev.pct(f["var"])),
                              _t(ev.pct(f["var_real"])) if mon == "ARS" else "",
                              _t(ev.pct(f["var_usd"])) if mon == "ARS" else ""])
                for col, v in ((4, f["var"]), (5, f["var_real"] if mon == "ARS" else None),
                               (6, f["var_usd"] if mon == "ARS" else None)):
                    col_ = _color(v, cfg.sentido)
                    if col_ and v is not None:
                        colores[(r, col)] = col_
                if e == ev.TOTAL:
                    totales.append(r)
    an = [ancho * p for p in (0.27, 0.1, 0.15, 0.15, 0.11, 0.11, 0.11)]
    out = [KeepTogether([Paragraph(_t(area), E["h"]), _tabla(filas, an, totales=totales, colores=colores, izq=2)])]
    # Aperturas más importantes (top 8)
    dims = c[(c["area"] == area) & (c["dim"] != "") & (c["empresa"] == ev.TOTAL)][["ind", "dim"]].drop_duplicates()
    for ind_, dim in sorted(dims.itertuples(index=False), key=lambda t: ev.orden_dim(t[0], t[1])):
        if dim in ("Caja",) and area not in ("Plata disponible",):
            continue
        out += _dim(a, ind_, dim, vista, E, ancho)
    if notas:
        out += [Paragraph(_t(n), E["nota"]) for n in notas]
    return out


def _dim(a: ev.Analisis, ind_: str, dim: str, vista: str, E: dict[str, Any], ancho: float, n: int = 8) -> list[Any]:
    from reportlab.platypus import KeepTogether, Paragraph

    c = a.comparacion
    x = c[(c["ind"] == ind_) & (c["dim"] == dim) & (c["empresa"] == ev.TOTAL) & (c["moneda"] == "ARS")]
    if len(x) < 2:
        return []
    cfg = ev.INDICADORES[ind_]
    col = {"real": "act_real", "usd": "act_usd"}.get(vista, "act")
    x = x.assign(_o=x[col].fillna(x["act"])).sort_values("_o", ascending=False)
    tot = float(x["_o"].sum()) or 1.0
    t_ant, t_act = _cabeceras(a, cfg.saldo)
    filas = [[dim, t_ant, t_act, "Peso", "Var. pesos", "Var. real"]]
    colores = {}
    for f in x.head(n).to_dict("records"):
        ant, act, m = _valores(f, vista)
        r = len(filas)
        filas.append([Paragraph(_t(str(f["clave"])[:55]), E["celda"]), ev.dinero(ant, m), ev.dinero(act, m),
                      _t(ev.pct(f["_o"] / tot * 100, False)), _t(ev.pct(f["var"])), _t(ev.pct(f["var_real"]))])
        for cc, v in ((4, f["var"]), (5, f["var_real"])):
            col_ = _color(v, cfg.sentido)
            if col_ and v is not None:
                colores[(r, cc)] = col_
    an = [ancho * p for p in (0.34, 0.15, 0.15, 0.1, 0.13, 0.13)]
    return [KeepTogether([Paragraph(_t(f"{cfg.nombre} por {dim.lower()}"), E["h3"]),
                          _tabla(filas, an, colores=colores)])]


def _encabezado(a: ev.Analisis, vista: str, E: dict[str, Any], logo: Any, ancho: float) -> list[Any]:
    from reportlab.lib import colors
    from reportlab.lib.units import cm
    from reportlab.platypus import Image, Paragraph, Table, TableStyle

    titulo = Paragraph(_t(f"Evolución {a.per.texto} contra {a.per.anterior.texto}"), E["titulo"])
    vista_txt = {"real": f"pesos de {ev.nombre_mes(a.ref)} (ajustado por IPC del INDEC)",
                 "pesos": "pesos de cada mes (sin ajustar)", "usd": f"dólares ({a.ind.dolar}, promedio de cada mes)"}[vista]
    sub = Paragraph(_t(f"Vitae Medicina Reproductiva (VMR) y Vitae Medical (VM) · importes en {vista_txt} · "
                       f"generado el {datetime.now():%d/%m/%Y}"), E["sub"])
    if logo:
        try:
            img = Image(str(logo), width=1.5 * cm, height=1.5 * cm, kind="proportional")
            t = Table([[img, [titulo, sub]]], colWidths=[1.9 * cm, ancho - 1.9 * cm])
            t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                   ("LINEBELOW", (0, 0), (-1, -1), 1.2, colors.HexColor(BORDO))]))
            return [t]
        except Exception:
            pass
    return [titulo, sub]


def _contexto(a: ev.Analisis, E: dict[str, Any], ancho: float) -> list[Any]:
    filas = [["Inflación (promedio contra promedio)", "Inflación punta a punta", f"Dólar {a.ind.dolar} promedio",
              "Variación del dólar"],
             [_t(ev.pct(a.inflacion_anual, False)) if a.inflacion_anual is not None else "sin dato",
              _t(ev.pct(a.inflacion_punta, False)) if a.inflacion_punta is not None else "sin dato",
              (f"{ev.dinero(a.dolar_ant)} -> {ev.dinero(a.dolar_act)}" if a.dolar_act and a.dolar_ant else "sin dato"),
              _t(ev.pct(ev._var(a.dolar_act, a.dolar_ant))) if a.dolar_act and a.dolar_ant else "sin dato"]]
    from reportlab.platypus import TableStyle

    t = _tabla(filas, [ancho / 4] * 4, izq=0)
    t.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER")]))
    return [t]


def _clave(a: ev.Analisis, vista: str, E: dict[str, Any], ancho: float) -> list[Any]:
    from reportlab.platypus import Paragraph

    filas = [["Indicador", a.per.anterior.texto, a.per.texto, "Var. pesos", "Var. real", "Var. US$", "VMR real",
              "VM real"]]
    colores = {}
    for ind_ in ev.CLAVE:
        f = ev.fila(a.comparacion, ind_, ev.TOTAL, None)
        if f is None:
            continue
        cfg = ev.INDICADORES[ind_]
        ant, act, m = _valores(f, vista)
        vmr, vm = ev.fila(a.comparacion, ind_, ev.VMR, f["moneda"]), ev.fila(a.comparacion, ind_, ev.VM, f["moneda"])
        r = len(filas)
        ars = f["moneda"] == "ARS"
        filas.append([Paragraph(_t(cfg.nombre), E["celda"]), ev.corto(ant, m), ev.corto(act, m), _t(ev.pct(f["var"])),
                      _t(ev.pct(f["var_real"])) if ars else "", _t(ev.pct(f["var_usd"])) if ars else "",
                      _t(ev.pct(vmr["var_real"])) if vmr else "—", _t(ev.pct(vm["var_real"])) if vm else "—"])
        for cc, v in ((3, f["var"]), (4, f["var_real"] if ars else None), (5, f["var_usd"] if ars else None),
                      (6, vmr["var_real"] if vmr else None), (7, vm["var_real"] if vm else None)):
            col_ = _color(v, cfg.sentido)
            if col_ and v is not None:
                colores[(r, cc)] = col_
    an = [ancho * p for p in (0.25, 0.12, 0.12, 0.1, 0.1, 0.1, 0.105, 0.105)]
    return [_tabla(filas, an, colores=colores)]


def _ranking(a: ev.Analisis, E: dict[str, Any], ancho: float) -> list[Any]:
    from reportlab.platypus import Paragraph, Table, TableStyle

    def lista(filas: list[dict[str, Any]], titulo: str) -> list[Any]:
        out = [Paragraph(_t(titulo), E["h3"])]
        if not filas:
            return out + [Paragraph("—", E["n"])]
        for f in filas:
            cfg = ev.INDICADORES.get(f["ind"])
            col = _color(f["var_real"], cfg.sentido if cfg else 0) or GRIS
            out.append(Paragraph(f'<font color="{col}"><b>-</b></font> {_t(ev.frase(f))}', E["n"]))
        return out

    t = Table([[lista(a.sube, "Lo que más subió"), lista(a.baja, "Lo que más bajó")]], colWidths=[ancho / 2] * 2)
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    return [t]


def _precios(a: ev.Analisis, E: dict[str, Any], ancho: float) -> list[Any]:
    from reportlab.platypus import Paragraph

    p = a.precios_obra
    if p.empty:
        return []
    filas = [["Obra social", "", "Prácticas", "Aumento del precio", "Contra la inflación", ""]]
    colores = {}
    for f in p.head(25).to_dict("records"):
        vr = f["var_real"]
        txt = "" if vr is None or pd.isna(vr) else ("Le ganó" if vr > 1 else "Perdió" if vr < -1 else "Igual")
        r = len(filas)
        filas.append([Paragraph(_t(f["obra_social"]), E["celda"]), f["empresa"], str(f["practicas"]),
                      _t(ev.pct(f["var"])), _t(ev.pct(vr)), txt])
        col_ = _color(vr, 1)
        if col_ and vr is not None and not pd.isna(vr):
            colores[(r, 4)] = col_
            colores[(r, 5)] = col_
    an = [ancho * p_ for p_ in (0.34, 0.08, 0.11, 0.17, 0.17, 0.13)]
    return [Paragraph("Precios contra la inflación", E["h"]),
            Paragraph(_t("Precio promedio de las mismas prácticas (obra social y procedimiento) en los dos períodos. "
                         "«Contra la inflación» es el aumento ya descontada la inflación: negativo = paga menos que antes."),
                      E["nota"]),
            _tabla(filas, an, colores=colores, izq=2)]


def _anios(a: ev.Analisis, vista: str, E: dict[str, Any], ancho: float, hoy: pd.Timestamp) -> list[Any]:
    from reportlab.platypus import Paragraph

    t = a.todos
    if t is None or t.empty or len(a.anios) < 2:
        return []
    anios = a.anios[-6:]
    col = {"real": "real", "usd": "usd"}.get(vista, "valor")
    filas = [["Indicador (total Vitae)"] + [f"{y}{'*' if y == hoy.year else ''}" for y in anios]]
    inds = [i for i in ev.INDICADORES if i in set(t["ind"])]
    for ind_ in inds:
        cfg = ev.INDICADORES[ind_]
        for mon in ("ARS", "n"):
            x = t[(t["ind"] == ind_) & (t["moneda"] == mon) & (t["empresa"] == ev.TOTAL)].set_index("anio")
            if x.empty:
                continue
            fila = [Paragraph(_t(cfg.nombre), E["celda"])]
            for y in anios:
                if y not in x.index:
                    fila.append("—")
                    continue
                v = x.loc[y, "valor"] if mon != "ARS" else x.loc[y, col]
                fila.append(ev.corto(v, mon if mon != "ARS" else ("USD" if vista == "usd" else "ARS")))
            filas.append(fila)
    an = [ancho * 0.3] + [ancho * 0.7 / len(anios)] * len(anios)
    nota = f"* {hoy.year}: hasta el último mes con datos." if hoy.year in anios else ""
    out = [Paragraph("Todos los años", E["h"]), _tabla(filas, an)]
    if nota:
        out.append(Paragraph(_t(nota), E["nota"]))
    return out


def _cobertura(a: ev.Analisis, E: dict[str, Any], ancho: float, hoy: pd.Timestamp) -> list[Any]:
    from reportlab.platypus import Paragraph

    cob = a.cobertura
    if cob is None or cob.empty:
        return []
    anios = list(cob.columns)[-6:]
    filas = [["Área"] + [str(y) for y in anios]]
    colores = {}
    for area, r in cob.iterrows():
        fila = [str(area)]
        for k, y in enumerate(anios):
            tope = ev.meses_del_anio(int(y), hoy)
            v = int(r[y])
            fila.append(f"{v}/{tope}")
            if v < tope:
                colores[(len(filas), k + 1)] = ROJO if v == 0 else "#C58A32"
        filas.append(fila)
    an = [ancho * 0.34] + [ancho * 0.66 / len(anios)] * len(anios)
    return [Paragraph("Datos cargados (meses con datos)", E["h"]),
            Paragraph(_t("Un área con pocos meses cargados en un año no se puede comparar bien con ese año."), E["nota"]),
            _tabla(filas, an, colores=colores)]


def pdf(a: ev.Analisis, *, vista: str = "real", logo: Any = None, hoy: pd.Timestamp | None = None) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import cm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

    hoy = (hoy or pd.Timestamp.today()).normalize()
    if vista != "pesos" and not a.ind.hay_ipc:
        vista = "pesos"
    E = _estilos()
    buf = io.BytesIO()
    ancho = A4[0] - 3.0 * cm
    titulo = f"Evolución {a.per.texto}"

    def pie(canvas, doc):  # noqa: ANN001
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColorRGB(0.42, 0.37, 0.40)
        canvas.drawString(1.5 * cm, 1.0 * cm, f"Vitae · {titulo} · confidencial")
        canvas.drawRightString(A4[0] - 1.5 * cm, 1.0 * cm, f"Página {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.5 * cm, rightMargin=1.5 * cm, topMargin=1.3 * cm,
                            bottomMargin=1.6 * cm, title=titulo, author="Vitae")
    c: list[Any] = []
    c += _encabezado(a, vista, E, logo, ancho)
    c += [Spacer(1, 6), Paragraph("Contexto", E["h"])] + _contexto(a, E, ancho)
    c += [Paragraph("Números clave (total Vitae)", E["h"])] + _clave(a, vista, E, ancho)
    c += [Paragraph(_t("Var. real = variación descontada la inflación: es la que dice si algo creció de verdad. "
                       "En egresos y deudas, subir es malo (rojo)."), E["nota"])]
    c += _ranking(a, E, ancho)
    for area in ev.AREAS:
        bloque = _area(a, area, vista, E, ancho)
        if bloque:
            c += [PageBreak()] if area == "Ingresos" else []
            c += bloque
    c += _precios(a, E, ancho)
    c += _anios(a, vista, E, ancho, hoy)
    c += _cobertura(a, E, ancho, hoy)
    if a.errores:
        c.append(Paragraph(_t("No se pudieron leer: " + ", ".join(a.errores)), E["nota"]))
    doc.build(c, onFirstPage=pie, onLaterPages=pie)
    return buf.getvalue()
