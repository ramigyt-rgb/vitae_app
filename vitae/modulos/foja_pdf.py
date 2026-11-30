"""PDF de la Foja Quirúrgica (A4, membrete Vitae Medical), hoja por hoja como la carpeta en papel.

- ``pdf_hoja``: una hoja (con su firma: digital, en papel o «para firmar» con el código del documento).
- ``pdf_foja``: la foja entera en orden, con los escaneos firmados en papel, para facturación.
- ``pdf_lote``: las hojas que un profesional firma juntas con su firma digital (el código del documento va en cada
  página: la app lo usa para reconocerlo cuando vuelve firmado).

Letra Vera de reportlab (tildes y ñ, igual en Streamlit Cloud). Los casilleros, con ZapfDingbats.
"""
from __future__ import annotations

import io
import os
from typing import Any

from vitae.modulos import foja as fj
from vitae.modulos import foja_hojas as fh

BORDO = "#8C2853"
GRIS = "#6F6670"
LINEA = "#B9B0B5"
SUAVE = "#F4EEF1"
DIRECCION = "20 de Febrero 1394 · Salta Capital"
EMPRESA = "Vitae Medical"

_FUENTES = False


def _fuentes() -> tuple[str, str]:
    global _FUENTES
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if not _FUENTES:
        try:
            import reportlab

            base = os.path.join(os.path.dirname(reportlab.__file__), "fonts")
            pdfmetrics.registerFont(TTFont("Vera", os.path.join(base, "Vera.ttf")))
            pdfmetrics.registerFont(TTFont("VeraBd", os.path.join(base, "VeraBd.ttf")))
            from reportlab.pdfbase.pdfmetrics import registerFontFamily

            registerFontFamily("Vera", normal="Vera", bold="VeraBd", italic="Vera", boldItalic="VeraBd")
            _FUENTES = True
        except Exception:
            return "Helvetica", "Helvetica-Bold"
    return "Vera", "VeraBd"


def limpio(v: Any) -> str:
    """Texto seguro para el PDF (sin caracteres que la letra no tiene, con & < > escapados)."""
    s = fj._txt(v).replace("₂", "2").replace("✓", "Sí").replace("\r", "")
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_CAJAS: dict[bool, str] = {}


def _caja(marcada: bool) -> str:
    """Casillero (vacío o con tilde) como imagen chiquita: la letra Vera no trae ☐ / ☒."""
    if marcada not in _CAJAS:
        import tempfile

        from PIL import Image, ImageDraw

        im = Image.new("RGBA", (48, 48), (255, 255, 255, 0))
        d = ImageDraw.Draw(im)
        d.rectangle([3, 3, 44, 44], outline=(40, 40, 40, 255), width=4, fill=(255, 255, 255, 255))
        if marcada:
            d.line([(11, 25), (20, 35), (37, 12)], fill=(140, 40, 83, 255), width=7)
        ruta = os.path.join(tempfile.gettempdir(), f"vitae_caja_{int(marcada)}.png")
        im.save(ruta)
        _CAJAS[marcada] = ruta
    return f'<img src="{_CAJAS[marcada]}" width="7.5" height="7.5" valign="-1"/>'


def _estilos() -> dict[str, Any]:
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle

    n, b = _fuentes()
    return {
        "et": ParagraphStyle("et", fontName=b, fontSize=6.4, leading=7.6, textColor=colors.HexColor(GRIS)),
        "v": ParagraphStyle("v", fontName=n, fontSize=8.6, leading=10.6),
        "vb": ParagraphStyle("vb", fontName=b, fontSize=8.6, leading=10.6),
        "chico": ParagraphStyle("chico", fontName=n, fontSize=7.4, leading=9),
        "sub": ParagraphStyle("sub", fontName=b, fontSize=8.4, leading=10, textColor=colors.HexColor(BORDO),
                              spaceBefore=5, spaceAfter=2),
        "texto": ParagraphStyle("texto", fontName=n, fontSize=8.8, leading=12, alignment=4),
        "grande_et": ParagraphStyle("ge", fontName=b, fontSize=9, leading=11, alignment=1),
        "grande_v": ParagraphStyle("gv", fontName=n, fontSize=13, leading=16, alignment=1),
        "centro": ParagraphStyle("c", fontName=n, fontSize=7.6, leading=9, alignment=1),
    }


# ---------------------------------------------------------------------------
# Valores para mostrar
# ---------------------------------------------------------------------------
def valor_txt(c: dict[str, Any], v: Any) -> str:
    t = c["t"]
    if t == "fecha":
        return fj.fecha_ar(v)
    if t == "numero":
        return fj._txt(v).replace(".", ",")
    if t == "multi":
        return ", ".join(v or [])
    return fj._txt(v)


def _multi_html(c: dict[str, Any], v: Any) -> str:
    elegidas = set(v or [])
    return " &nbsp; ".join(f"{_caja(o in elegidas)}&nbsp;{limpio(o).replace(' ', '&nbsp;')}" for o in c.get("op") or [])


def _si_no_html(v: Any) -> str:
    return f"{_caja(v == 'Sí')} Sí &nbsp;&nbsp;{_caja(v == 'No')} No"


# ---------------------------------------------------------------------------
# Piezas
# ---------------------------------------------------------------------------
_LOGOS: dict[str, str] = {}


def _logo_chico(logo: Any) -> str:
    """El logo achicado una vez (si no, cada hoja del PDF lleva la imagen grande)."""
    if not logo:
        return ""
    clave = str(logo)
    if clave not in _LOGOS:
        try:
            import tempfile

            from PIL import Image

            im = Image.open(clave).convert("RGBA")
            im.thumbnail((260, 140))
            fondo = Image.new("RGB", im.size, (255, 255, 255))
            fondo.paste(im, mask=im.split()[3])
            ruta = os.path.join(tempfile.gettempdir(), "vitae_logo_foja.jpg")
            fondo.save(ruta, quality=88)
            _LOGOS[clave] = ruta
        except Exception:
            _LOGOS[clave] = clave
    return _LOGOS[clave]


def _encabezado_pie(titulo: str, f: dict[str, Any], *, logo: Any, codigo: str, borrador: bool, apaisada: bool):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape

    n, b = _fuentes()
    ancho, alto = landscape(A4) if apaisada else A4
    logo = _logo_chico(logo)

    def dibujar(canv: Any, doc: Any) -> None:
        canv.saveState()
        y_top = alto - 1.2 * 28.35
        if logo:
            try:
                canv.drawImage(str(logo), 1.5 * 28.35, y_top - 32, width=62, height=32, mask="auto",
                               preserveAspectRatio=True, anchor="sw")
            except Exception:
                pass
        canv.setFont(b, 9.5)
        canv.setFillColor(colors.HexColor(GRIS))
        canv.drawString(1.5 * 28.35 + 66, y_top - 30, "Medical")
        bw = 215
        bx = ancho - 1.5 * 28.35 - bw
        canv.setStrokeColor(colors.HexColor("#222222"))
        canv.setLineWidth(0.9)
        canv.rect(bx, y_top - 30, bw, 28, stroke=1, fill=0)
        canv.setFillColor(colors.HexColor("#111111"))
        from reportlab.pdfbase.pdfmetrics import stringWidth

        tam = 10.5
        while tam > 6 and stringWidth(titulo.upper(), b, tam) > bw - 12:
            tam -= 0.5
        canv.setFont(b, tam)
        canv.drawCentredString(bx + bw / 2, y_top - 19, titulo.upper())
        canv.setFont(n, 7)
        canv.setFillColor(colors.HexColor(GRIS))
        canv.drawRightString(ancho - 1.5 * 28.35, y_top - 40, f"Foja quirúrgica N° {fj._txt(f.get('numero'))}")
        # pie
        canv.setStrokeColor(colors.HexColor(LINEA))
        canv.setLineWidth(0.5)
        canv.line(1.5 * 28.35, 1.25 * 28.35, ancho - 1.5 * 28.35, 1.25 * 28.35)
        canv.setFont(n, 6.8)
        canv.drawString(1.5 * 28.35, 0.85 * 28.35, f"{EMPRESA} · {DIRECCION}")
        derecha = f"Pág. {doc.page}"
        if codigo:
            derecha = f"Documento {codigo} · " + derecha
        canv.drawRightString(ancho - 1.5 * 28.35, 0.85 * 28.35, derecha)
        if borrador:
            canv.setFont(b, 46)
            canv.setFillColor(colors.Color(0.55, 0.16, 0.33, alpha=0.10))
            canv.translate(ancho / 2, alto / 2)
            canv.rotate(35)
            canv.drawCentredString(0, 0, "BORRADOR")
        canv.restoreState()

    return dibujar


def _celda(et: str, html: str, e: dict[str, Any]) -> list[Any]:
    from reportlab.platypus import Paragraph

    return [Paragraph(limpio(et).upper(), e["et"]), Paragraph(html or "&nbsp;", e["v"])]


def _grilla(celdas: list[tuple[str, str, int]], ancho: float, e: dict[str, Any], cols: int = 3) -> Any:
    """Campos en cajas: [(etiqueta, html, columnas que ocupa)]."""
    from reportlab.lib import colors
    from reportlab.platypus import Table, TableStyle

    filas, spans, fila, usadas = [], [], [], 0
    for et, html, a in celdas:
        a = max(1, min(cols, a))
        if usadas + a > cols:
            fila += [""] * (cols - usadas)
            filas.append(fila)
            fila, usadas = [], 0
        if a > 1:
            spans.append(("SPAN", (usadas, len(filas)), (usadas + a - 1, len(filas))))
        fila.append(_celda(et, html, e))
        fila += [""] * (a - 1)
        usadas += a
    if fila:
        fila += [""] * (cols - usadas)
        filas.append(fila)
    if not filas:
        return None
    t = Table(filas, colWidths=[ancho / cols] * cols)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor(LINEA)),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                           ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)] + spans))
    return t


def _paciente(f: dict[str, Any], ancho: float, e: dict[str, Any]) -> Any:
    from reportlab.lib import colors

    p = fj.paciente_datos(f)
    os_txt = " · ".join(x for x in (p.get("obra_social"), p.get("plan")) if fj._txt(x))
    hc = fj._txt(p.get("hc")) or fj._txt(p.get("dni"))
    t = _grilla([
        ("Apellido y nombre", f"<b>{limpio(p.get('apellido_nombre'))}</b>", 2),
        ("DNI", limpio(p.get("dni")), 1),
        ("Edad", limpio(fj.edad(p.get("fecha_nac"), f.get("fecha"))), 1),
        ("Obra social · plan", limpio(os_txt), 1),
        ("N° afiliado", limpio(p.get("afiliado")), 1),
        ("N° HC", limpio(hc), 1),
        ("Fecha de cirugía", limpio(fj.fecha_ar(f.get("fecha")) + (" · " + f["hora"] if f.get("hora") else "")), 1),
        ("Sexo", limpio(p.get("sexo")), 1),
    ], ancho, e, cols=4)
    t.setStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(SUAVE))])
    return t


def _tabla(c: dict[str, Any], filas: list[dict[str, Any]], ancho: float, e: dict[str, Any], minimo: int = 3) -> Any:
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, Table, TableStyle

    cols = c["cols"]
    pesos = [3.2 if col.get("ancho") == "large" else (1.6 if col["t"] in ("texto", "opcion") else 1.0) for col in cols]
    total = sum(pesos)
    anchos = [ancho * p / total for p in pesos]
    datos = [[Paragraph(limpio(col["l"]).upper(), e["et"]) for col in cols]]
    for r in filas:
        datos.append([Paragraph(limpio(valor_txt(col, r.get(col["k"]))), e["chico"]) for col in cols])
    for _ in range(max(0, minimo - len(filas))):
        datos.append([Paragraph("&nbsp;", e["chico"]) for _ in cols])
    t = Table(datos, colWidths=anchos, repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor(LINEA)),
                           ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(SUAVE)),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    return t


def _bloque_firma(h: dict[str, Any], f: dict[str, Any], fila: dict[str, Any] | None, resp: dict[str, Any] | None,
                  firma: dict[str, Any] | None, codigo: str, ancho: float, e: dict[str, Any]) -> list[Any]:
    from reportlab.lib import colors
    from reportlab.platypus import KeepTogether, Paragraph, Spacer, Table, TableStyle

    out: list[Any] = [Spacer(1, 10)]
    if h["firma"] == "papel":
        lineas = ([("Firma del paciente o tutor", "Aclaración", "DNI"), ("Firma del testigo", "Aclaración", "DNI")]
                  if h["k"] == "consentimiento" else
                  [("Firma del beneficiario, familiar o responsable", "Aclaración", "")])
        datos = []
        for a, b_, c_ in lineas:
            datos.append([Paragraph(limpio(a), e["centro"]), Paragraph(limpio(b_), e["centro"]),
                          Paragraph(limpio(c_), e["centro"])])
        filas = []
        for i, d in enumerate(datos):
            filas += [["", "", ""], d]
        t = Table(filas, colWidths=[ancho * .42, ancho * .38, ancho * .2],
                  rowHeights=[30 if i % 2 == 0 else 12 for i in range(len(filas))])
        estilo = []
        for i in range(0, len(filas), 2):
            for j in range(3):
                if fj._txt(datos[i // 2][j].text):
                    estilo.append(("LINEABOVE", (j, i + 1), (j, i + 1), 0.6, colors.black))
        estilo += [("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8)]
        t.setStyle(TableStyle(estilo))
        out.append(KeepTogether([t]))
        return out
    if h["firma"] != "digital":
        return []
    sello = fj.sello(resp)
    izq: list[Any] = []
    if firma:
        izq.append(Paragraph("<b>Firmado digitalmente</b>", e["v"]))
        izq.append(Paragraph(limpio(f"{firma.get('firmante')} · CUIL {firma.get('cuil_firmante')}"), e["chico"]))
        izq.append(Paragraph(limpio(f"{firma.get('emisor')} · {firma.get('firmado_el')}"), e["chico"]))
        izq.append(Paragraph(limpio(f"Documento firmado: {firma.get('id')} (archivo original en el sistema)"),
                             e["chico"]))
    elif codigo:
        izq.append(Paragraph("<b>Para firma digital</b>", e["v"]))
        izq.append(Paragraph(limpio(f"Documento {codigo}. Firmar con firma digital certificada (Ley 25.506)."),
                             e["chico"]))
    elif fila and fj.estado_hoja(fila, h["k"]) == fj.CONFIRMADA:
        izq.append(Paragraph("<b>Confirmada · firma digital pendiente</b>", e["v"]))
    else:
        izq.append(Paragraph("<b>Sin confirmar</b>", e["v"]))
    if fila and fj._txt(fila.get("confirmado_el")):
        izq.append(Paragraph(limpio(f"Confirmada por {fila.get('confirmado_por')} el "
                                    f"{fj.fecha_ar(fila.get('confirmado_el'))} {fila['confirmado_el'][11:16]}"),
                             e["chico"]))
    der = [Paragraph("&nbsp;", e["v"])] * 2 + [Paragraph("<b>" + limpio(sello[0]) + "</b>", e["centro"])
                                              if sello else Paragraph("&nbsp;", e["centro"])]
    der += [Paragraph(limpio(x), e["centro"]) for x in sello[1:]]
    der.append(Paragraph(limpio(f"Firma y sello · {h.get('firma_texto', '')}"), e["et"]))
    t = Table([[izq, der]], colWidths=[ancho * .55, ancho * .45])
    t.setStyle(TableStyle([("BOX", (1, 0), (1, 0), 0.6, colors.HexColor(LINEA)),
                           ("BOX", (0, 0), (0, 0), 0.6, colors.HexColor(LINEA)),
                           ("BACKGROUND", (0, 0), (0, 0), colors.HexColor("#F3F8F1" if firma else "#FFFFFF")),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    out.append(KeepTogether([t]))
    return out


# ---------------------------------------------------------------------------
# Cuerpos especiales
# ---------------------------------------------------------------------------
def _cuerpo_caratula(f: dict[str, Any], profs: Any, ancho: float, e: dict[str, Any]) -> list[Any]:
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

    p = fj.paciente_datos(f)
    cir = fj.nombre_prof(fj.prof_por_id(None, f.get("cirujano", ""), profs)) or f.get("medico_agenda", "")
    os_txt = " / ".join(fj._txt(x) for x in (p.get("obra_social"), p.get("plan"), p.get("coseguro")) if fj._txt(x))

    def caja(et: str, v: str, w: float) -> Any:
        t = Table([[Paragraph(limpio(et), e["grande_et"])], [Paragraph(limpio(v) or "&nbsp;", e["grande_v"])]],
                  colWidths=[w], rowHeights=[16, 34])
        t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.9, colors.black),
                               ("LINEBELOW", (0, 0), (-1, 0), 0.9, colors.black),
                               ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
        return t

    w = ancho * .78
    fila = Table([[caja("N° HC / DNI", fj._txt(p.get("hc")) or fj._txt(p.get("dni")), w * .38), "",
                   caja("N° Foja quirúrgica", f.get("numero", ""), w * .38)]],
                 colWidths=[w * .38, w * .24, w * .38])
    out = [Spacer(1, 70)]
    for x in (caja("Paciente", p.get("apellido_nombre", ""), w), Spacer(1, 26),
              caja("Obra social / plan / coseguro", os_txt, w), Spacer(1, 26), fila, Spacer(1, 26),
              caja("Médico tratante", cir, w), Spacer(1, 26),
              caja("Procedimiento", f.get("procedimiento", ""), w), Spacer(1, 26),
              caja("Fecha de cirugía", fj.fecha_ar(f.get("fecha")) + (f" · {f['hora']} h" if f.get("hora") else ""),
                   w)):
        if isinstance(x, Table):
            x.hAlign = "CENTER"
        out.append(x)
    return out


def _cuerpo_consentimiento(f: dict[str, Any], d: dict[str, Any], ancho: float, e: dict[str, Any]) -> list[Any]:
    from reportlab.platypus import ListFlowable, ListItem, Paragraph, Spacer

    p = fj.paciente_datos(f)
    out = [Paragraph(limpio(f"Salta, {fj.fecha_ar(d.get('fecha'))}" + (f" · {d['hora']} h" if d.get("hora") else "")),
                     e["v"]), Spacer(1, 6)]
    items = []
    for i, par in enumerate(fh.CONSENTIMIENTO_TEXTO):
        txt = limpio(par).replace("{medico}", "<b>" + limpio(d.get("medico") or "........................") + "</b>")
        txt = txt.replace("{procedimientos}", "<b>" + limpio(d.get("procedimientos") or "....................") + "</b>")
        items.append(ListItem(Paragraph(txt, e["texto"]), leftIndent=14, value=i + 1))
    out.append(ListFlowable(items, bulletType="1", bulletFontName=_fuentes()[1], bulletFontSize=8.5, leftIndent=14,
                            spaceBefore=2))
    out.append(Spacer(1, 8))
    out.append(_grilla([("Paciente o tutor · aclaración", limpio(d.get("firmante_nombre") or p.get("apellido_nombre")), 2),
                        ("DNI", limpio(d.get("firmante_dni") or p.get("dni")), 1),
                        ("Testigo · aclaración", limpio(d.get("testigo_nombre")), 2),
                        ("DNI", limpio(d.get("testigo_dni")), 1)], ancho, e))
    return out


def _grafico_signos(signos: list[dict[str, Any]], ancho: float, e: dict[str, Any]) -> Any:
    """Gráfico de TAS (∨), TAD (∧) y FC (•) por hora, escala 0-200 como la ficha en papel."""
    from reportlab.graphics.shapes import Circle, Drawing, Line, Polygon, PolyLine, String
    from reportlab.lib import colors

    n, _ = _fuentes()
    pts = []
    for r in signos:
        h = fj.a_hora(r.get("hora"))
        if not h:
            continue
        m = int(h[:2]) * 60 + int(h[3:])
        pts.append((m, r))
    alto, izq, abajo = 150, 28, 16
    d = Drawing(ancho, alto + abajo + 6)
    w = ancho - izq - 6
    for v in range(0, 201, 20):
        y = abajo + v / 200 * alto
        d.add(Line(izq, y, izq + w, y, strokeColor=colors.HexColor("#E2DCDF"), strokeWidth=0.4))
        d.add(String(izq - 4, y - 2.5, str(v), fontName=n, fontSize=5.5, textAnchor="end",
                     fillColor=colors.HexColor(GRIS)))
    if not pts:
        d.add(String(izq + w / 2, abajo + alto / 2, "Sin signos vitales cargados", fontName=n, fontSize=8,
                     textAnchor="middle", fillColor=colors.HexColor(GRIS)))
        return d
    pts.sort(key=lambda x: x[0])
    t0, t1 = pts[0][0], max(pts[-1][0], pts[0][0] + 30)
    paso = 5 if t1 - t0 <= 60 else (10 if t1 - t0 <= 180 else 30)
    t = t0 - t0 % paso
    while t <= t1:
        x = izq + (t - t0) / (t1 - t0) * w
        d.add(Line(x, abajo, x, abajo + alto, strokeColor=colors.HexColor("#EEE8EB"), strokeWidth=0.3))
        if t % (paso * 2) == 0 or paso >= 30:
            d.add(String(x, abajo - 9, f"{t // 60 % 24:02d}:{t % 60:02d}", fontName=n, fontSize=5.5,
                         textAnchor="middle", fillColor=colors.HexColor(GRIS)))
        t += paso

    def xy(m: int, v: Any) -> tuple[float, float] | None:
        try:
            val = float(v)
        except (TypeError, ValueError):
            return None
        return izq + (m - t0) / (t1 - t0) * w, abajo + max(0, min(200, val)) / 200 * alto

    for k, color in (("tas", "#B22045"), ("tad", "#B22045"), ("fc", "#1F5FA8")):
        serie = [p for p in (xy(m, r.get(k)) for m, r in pts) if p]
        if len(serie) > 1:
            d.add(PolyLine([c for p in serie for c in p], strokeColor=colors.HexColor(color), strokeWidth=0.6,
                           strokeDashArray=[2, 1.5] if k == "fc" else None))
        for x, y in serie:
            if k == "tas":
                d.add(Polygon([x - 3, y + 3, x + 3, y + 3, x, y - 2], fillColor=colors.HexColor(color),
                              strokeColor=None))
            elif k == "tad":
                d.add(Polygon([x - 3, y - 3, x + 3, y - 3, x, y + 2], fillColor=colors.HexColor(color),
                              strokeColor=None))
            else:
                d.add(Circle(x, y, 1.8, fillColor=colors.HexColor(color), strokeColor=None))
    d.add(String(izq + w, abajo + alto + 1, "▼ TAS  ▲ TAD  ● FC".replace("▼", "v").replace("▲", "^").replace("●", "o"),
                 fontName=n, fontSize=6, textAnchor="end", fillColor=colors.HexColor(GRIS)))
    return d


def _cuerpo_checklist(d: dict[str, Any], ancho: float, e: dict[str, Any]) -> list[Any]:
    """Un cuadro por momento (inducción, pausa, salida): ítem y Sí / No / N/C."""
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

    marcas = d.get("verificacion") or {}
    out: list[Any] = []
    for mk, mt, grupos in fh.CHECKLIST:
        filas = [[Paragraph(f"<b>{limpio(mt).upper()}</b>", e["vb"])] + [Paragraph(o, e["et"]) for o in fh.CHECK_OPCIONES]]
        estilo = [("SPAN", (0, 0), (0, 0)), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(SUAVE))]
        i = 0
        for g, items in grupos:
            estilo += [("SPAN", (0, len(filas)), (-1, len(filas))),
                       ("BACKGROUND", (0, len(filas)), (-1, len(filas)), colors.HexColor("#FBF8F9"))]
            filas.append([Paragraph(limpio(g).upper(), e["et"]), "", "", ""])
            for it in items:
                i += 1
                v = marcas.get(f"{mk}-{i:02d}", "")
                filas.append([Paragraph(limpio(it), e["chico"])] + [Paragraph(_caja(v == o), e["centro"])
                                                                    for o in fh.CHECK_OPCIONES])
        t = Table(filas, colWidths=[ancho - 3 * 34] + [34] * 3, repeatRows=1)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor(LINEA)),
                               ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (1, 0), (-1, -1), "CENTER"),
                               ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)] + estilo))
        out += [t, Spacer(1, 5)]
    out.append(Paragraph(limpio("Adaptación del listado de verificación quirúrgica – OMS (2009)"), e["et"]))
    return out


# ---------------------------------------------------------------------------
# Hoja
# ---------------------------------------------------------------------------
def _cuerpo_generico(h: dict[str, Any], d: dict[str, Any], ancho: float, e: dict[str, Any]) -> list[Any]:
    from reportlab.platypus import Paragraph, Spacer

    out: list[Any] = []
    pendientes: list[tuple[str, str, int]] = []

    def vaciar() -> None:
        if pendientes:
            g = _grilla(list(pendientes), ancho, e)
            if g is not None:
                out.append(g)
            pendientes.clear()

    for c in h["campos"]:
        t, v = c["t"], d.get(c["k"])
        if t == "titulo":
            vaciar()
            out.append(Paragraph(limpio(c["l"]).upper(), e["sub"]))
        elif t == "tabla":
            vaciar()
            out.append(Paragraph(limpio(c["l"]).upper(), e["sub"]))
            if c.get("grafico"):
                out.append(_grafico_signos(v or [], ancho, e))
            out.append(_tabla(c, v or [], ancho, e, minimo=4 if h["k"] in ("enfermeria", "indicaciones") else 2))
            out.append(Spacer(1, 3))
        elif t == "checks":
            vaciar()
            out += _cuerpo_checklist(d, ancho, e)
        elif t == "multi":
            pendientes.append((c["l"], _multi_html(c, v), c.get("ancho", 3)))
        elif t == "si_no":
            pendientes.append((c["l"], _si_no_html(v), c.get("ancho", 1)))
        elif t == "largo":
            texto = limpio(v).replace("\n", "<br/>")
            minimo = int(c.get("filas", 1))
            relleno = "<br/>" * max(0, minimo - 1 - texto.count("<br/>")) if not texto and minimo > 1 else ""
            pendientes.append((c["l"], (texto or "&nbsp;") + relleno, c.get("ancho", 3)))
        else:
            pendientes.append((c["l"], limpio(valor_txt(c, v)), c.get("ancho", 1)))
    vaciar()
    return out


def flowables_hoja(f: dict[str, Any], h: dict[str, Any], d: dict[str, Any], profs: Any, ancho: float) -> list[Any]:
    from reportlab.platypus import Spacer

    e = _estilos()
    if h["k"] == "caratula":
        return _cuerpo_caratula(f, profs, ancho, e)
    out: list[Any] = [_paciente(f, ancho, e), Spacer(1, 6)]
    if h["k"] == "consentimiento":
        return out + _cuerpo_consentimiento(f, d, ancho, e)
    return out + _cuerpo_generico(h, d, ancho, e)


def pdf_hoja(f: dict[str, Any], hoja_k: str, d: dict[str, Any], *, profs: Any, fila: dict[str, Any] | None = None,
             firma: dict[str, Any] | None = None, codigo: str = "", logo: Any = None) -> bytes:
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.platypus import SimpleDocTemplate

    h = fh.hoja(hoja_k)
    apaisada = bool(h.get("apaisada"))
    tam = landscape(A4) if apaisada else A4
    margen = 1.5 * 28.35
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=tam, leftMargin=margen, rightMargin=margen, topMargin=2.9 * 28.35,
                            bottomMargin=1.6 * 28.35, title=f"{h['titulo']} · Foja {f.get('numero', '')}",
                            author=EMPRESA, subject=codigo or "")
    ancho = tam[0] - 2 * margen
    est = fj.estado_hoja(fila, hoja_k)
    borrador = hoja_k != "caratula" and est in (fj.SIN_EMPEZAR, fj.BORRADOR)
    resp = fj.prof_por_id(None, (fila or {}).get("responsable", ""), profs) if fila else None
    historia = flowables_hoja(f, h, d, profs, ancho)
    historia += _bloque_firma(h, f, fila, resp, firma, codigo, ancho, _estilos())
    pie = _encabezado_pie(h["titulo"], f, logo=logo, codigo=codigo, borrador=borrador, apaisada=apaisada)
    doc.build(historia, onFirstPage=pie, onLaterPages=pie)
    return buf.getvalue()


def _unir(partes: list[bytes]) -> bytes:
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter()
    for p in partes:
        if p:
            w.append(PdfReader(io.BytesIO(p)))
    try:  # el logo y los casilleros se repiten en cada hoja: se guardan una sola vez
        w.compress_identical_objects(remove_identicals=True, remove_orphans=True)
    except Exception:
        pass
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def _imagen_a_pdf(datos: bytes) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    img = ImageReader(io.BytesIO(datos))
    iw, ih = img.getSize()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    m = 20
    esc = min((A4[0] - 2 * m) / iw, (A4[1] - 2 * m) / ih)
    c.drawImage(img, (A4[0] - iw * esc) / 2, (A4[1] - ih * esc) / 2, iw * esc, ih * esc)
    c.showPage()
    c.save()
    return buf.getvalue()


def pdf_foja(alm: Any, f: dict[str, Any], *, logo: Any = None, con_escaneos: bool = True) -> bytes:
    """La foja completa en orden (para imprimir / facturar). Las hojas que no corresponden no van."""
    profs = fj.profesionales(alm)
    hojas = fj.hojas_de(alm, f["id"])
    partes = []
    for k in fh.ORDEN:
        fila = hojas.get(k)
        if fj.estado_hoja(fila, k) == fj.NO_CORRESPONDE:
            continue
        d = fj.datos_hoja(alm, f, k, fila)
        partes.append(pdf_hoja(f, k, d, profs=profs, fila=fila, firma=fj.firma_de_hoja(alm, fila), logo=logo))
        if con_escaneos and fila and fj._txt(fila.get("escaneo_id")):
            try:
                datos, info = fj.leer_archivo(alm, fila["escaneo_id"])
                partes.append(datos if info.get("mime") == "application/pdf" else _imagen_a_pdf(datos))
            except Exception:
                pass
    return _unir(partes)


def pdf_lote(alm: Any, codigo: str, hoja_ids: list[str], *, logo: Any = None) -> bytes:
    """Las hojas a firmar juntas (de una o varias fojas), con el código del documento en cada página."""
    profs = fj.profesionales(alm)
    hj = alm.leer(fj.T_HOJAS)
    partes = []
    for hid in hoja_ids:
        m = hj[hj["id"] == hid]
        if not len(m):
            continue
        fila = m.iloc[0].to_dict()
        f = fj.foja(alm, fila["foja_id"])
        if not f:
            continue
        partes.append(pdf_hoja(f, fila["hoja"], fj.cargar_json(fila["datos"]), profs=profs, fila=fila,
                               codigo=codigo, logo=logo))
    return _unir(partes)
