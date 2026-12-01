"""PDF de la Foja Quirúrgica: institucional (Vitae Medical), A4, compacto y fácil de leer.

- ``pdf_parte``: una parte sola (historia clínica, protocolo quirúrgico, preanestésica o anestésica), una carilla.
- ``pdf_lado``: lo de un profesional (cirujano: historia clínica + protocolo; anestesista: preanestésica +
  anestésica) en **una carilla**.
- ``pdf_foja``: la foja completa = las dos carillas (una hoja doble faz). Si la anestesia no corresponde, una sola.

Para que entre en una carilla se achica la letra de a poco (hasta un mínimo legible). La firma y el sello del
profesional (imagen cargada en «Equipo») van solos cuando su parte está confirmada.
Letra Vera de reportlab (tildes y ñ, igual en Streamlit Cloud).
"""
from __future__ import annotations

import io
import os
from typing import Any

from vitae.modulos import foja as fj
from vitae.modulos import foja_hojas as fh

BORDO = "#8C2853"
VERDE = "#7FAE4E"
GRIS = "#6F6670"
LINEA = "#D9D1D5"
SUAVE = "#F6F0F3"
DIRECCION = "20 de Febrero 1394 · Salta Capital"
EMPRESA = "Vitae Medical"
ESCALAS = (1.0, 0.93, 0.86, 0.8, 0.74, 0.68)

_FUENTES = False
_LOGOS: dict[str, str] = {}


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
            pdfmetrics.registerFontFamily("Vera", normal="Vera", bold="VeraBd", italic="Vera", boldItalic="VeraBd")
            _FUENTES = True
        except Exception:
            return "Helvetica", "Helvetica-Bold"
    return "Vera", "VeraBd"


def limpio(v: Any) -> str:
    """Texto seguro para el PDF (sin caracteres que la letra no tiene, con & < > escapados)."""
    s = fj._txt(v).replace("₂", "2").replace("\r", "")
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _logo_chico(logo: Any) -> str:
    """El logo achicado una vez (si no, cada página lleva la imagen grande)."""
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
            fondo.save(ruta, quality=90)
            _LOGOS[clave] = ruta
        except Exception:
            _LOGOS[clave] = clave
    return _LOGOS[clave]


def _estilos(esc: float) -> dict[str, Any]:
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle

    n, b = _fuentes()
    return {
        "et": ParagraphStyle("et", fontName=b, fontSize=5.9 * esc, leading=7 * esc, textColor=colors.HexColor(GRIS)),
        "v": ParagraphStyle("v", fontName=n, fontSize=8 * esc, leading=9.8 * esc),
        "chico": ParagraphStyle("chico", fontName=n, fontSize=6.8 * esc, leading=8.2 * esc),
        "banda": ParagraphStyle("banda", fontName=b, fontSize=8.6 * esc, leading=10 * esc, textColor=colors.white),
        "banda_d": ParagraphStyle("bd", fontName=n, fontSize=6.6 * esc, leading=10 * esc, textColor=colors.white,
                                  alignment=2),
        "sello": ParagraphStyle("sello", fontName=n, fontSize=6.6 * esc, leading=7.8 * esc, alignment=1),
        "sello_b": ParagraphStyle("sello_b", fontName=b, fontSize=7.2 * esc, leading=8.6 * esc, alignment=1),
    }


# ---------------------------------------------------------------------------
# Valores
# ---------------------------------------------------------------------------
def valor_txt(c: dict[str, Any], v: Any) -> str:
    t = c["t"]
    if t == "fecha":
        return fj.fecha_ar(v)
    if t == "numero":
        return fj._txt(v).replace(".", ",")
    if t == "multi":
        return " · ".join(v or [])
    if t == "consumo":
        return " · ".join(f"{fj._txt(r.get('articulo'))} × {fj._txt(r.get('cantidad')).replace('.', ',')}"
                          for r in (v or []))
    if t == "tabla" and c.get("en_linea"):
        return " · ".join(" ".join(fj._txt(r.get(col["k"])) for col in c["cols"] if fj._txt(r.get(col["k"])))
                          for r in (v or []))
    return fj._txt(v)


# ---------------------------------------------------------------------------
# Piezas
# ---------------------------------------------------------------------------
def _pagina(f: dict[str, Any], *, logo: Any, pie: str, borrador: bool):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4

    n, b = _fuentes()
    ancho, alto = A4
    logo = _logo_chico(logo)
    m = 34

    def dibujar(canv: Any, doc: Any) -> None:
        canv.saveState()
        y = alto - 30
        if logo:
            try:
                canv.drawImage(logo, m, y - 26, width=50, height=26, mask="auto", preserveAspectRatio=True,
                               anchor="sw")
            except Exception:
                pass
        canv.setFillColor(colors.HexColor(GRIS))
        canv.setFont(b, 8.5)
        canv.drawString(m + 53, y - 24, "Medical")
        canv.setFillColor(colors.HexColor(BORDO))
        canv.setFont(b, 13)
        canv.drawRightString(ancho - m, y - 12, "FOJA QUIRÚRGICA")
        canv.setFillColor(colors.HexColor("#333333"))
        canv.setFont(n, 7.5)
        linea = f"N° {fj._txt(f.get('numero'))}  ·  {fj.fecha_ar(f.get('fecha'))}"
        if f.get("hora"):
            linea += f"  ·  {f['hora']} h"
        if f.get("sala"):
            linea += f"  ·  {f['sala']}"
        canv.drawRightString(ancho - m, y - 24, linea)
        canv.setStrokeColor(colors.HexColor(BORDO))
        canv.setLineWidth(1.4)
        canv.line(m, y - 31, ancho - m, y - 31)
        canv.setStrokeColor(colors.HexColor(VERDE))
        canv.setLineWidth(0.6)
        canv.line(m, y - 33.5, ancho - m, y - 33.5)
        canv.setStrokeColor(colors.HexColor(LINEA))
        canv.setLineWidth(0.5)
        canv.line(m, 30, ancho - m, 30)
        canv.setFont(n, 6.5)
        canv.setFillColor(colors.HexColor(GRIS))
        canv.drawString(m, 20, f"{EMPRESA} · {DIRECCION}")
        canv.drawRightString(ancho - m, 20, pie)
        if borrador:
            canv.setFont(b, 50)
            canv.setFillColor(colors.Color(0.55, 0.16, 0.33, alpha=0.07))
            canv.translate(ancho / 2, alto / 2)
            canv.rotate(35)
            canv.drawCentredString(0, 0, "BORRADOR")
        canv.restoreState()

    return dibujar


def _grilla(celdas: list[tuple[str, str, int]], ancho: float, e: dict[str, Any], esc: float, fondo: str = "") -> Any:
    """Campos en cajas de 4 columnas: [(etiqueta, html, columnas que ocupa)]. La última caja de cada fila se
    estira hasta el borde."""
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, Table, TableStyle

    cols = 4
    filas: list[list[Any]] = []
    spans: list[tuple] = []
    fila: list[Any] = []
    usadas, ultima, span_ultima = 0, 0, None

    def cerrar() -> None:
        nonlocal fila, usadas, span_ultima
        if not fila:
            return
        if usadas < cols:  # la última caja se estira hasta el borde
            sp = ("SPAN", (ultima, len(filas)), (cols - 1, len(filas)))
            if span_ultima is not None:
                spans[span_ultima] = sp
            else:
                spans.append(sp)
            fila += [""] * (cols - usadas)
        filas.append(fila)
        fila, usadas, span_ultima = [], 0, None

    for et, html, a in celdas:
        a = max(1, min(cols, a))
        if usadas + a > cols:
            cerrar()
        ultima, span_ultima = usadas, None
        if a > 1:
            spans.append(("SPAN", (usadas, len(filas)), (usadas + a - 1, len(filas))))
            span_ultima = len(spans) - 1
        fila.append([Paragraph(limpio(et).upper(), e["et"]), Paragraph(html or "&nbsp;", e["v"])])
        fila += [""] * (a - 1)
        usadas += a
    cerrar()
    if not filas:
        return None
    t = Table(filas, colWidths=[ancho / cols] * cols)
    pad = 2.2 * esc
    estilo = [("GRID", (0, 0), (-1, -1), 0.45, colors.HexColor(LINEA)), ("VALIGN", (0, 0), (-1, -1), "TOP"),
              ("TOPPADDING", (0, 0), (-1, -1), pad * .6), ("BOTTOMPADDING", (0, 0), (-1, -1), pad),
              ("LEFTPADDING", (0, 0), (-1, -1), 3.5 * esc), ("RIGHTPADDING", (0, 0), (-1, -1), 3.5 * esc)]
    if fondo:
        estilo.append(("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(fondo)))
    t.setStyle(TableStyle(estilo + spans))
    return t


def _paciente(f: dict[str, Any], ancho: float, e: dict[str, Any], esc: float) -> Any:
    p = fj.paciente_datos(f)
    os_txt = " · ".join(x for x in (fj._txt(p.get("obra_social")), fj._txt(p.get("plan"))) if x)
    ed = fj.edad(p.get("fecha_nac"), f.get("fecha"))
    return _grilla([
        ("Paciente", f"<b>{limpio(p.get('apellido_nombre'))}</b>", 2),
        ("DNI", limpio(p.get("dni")), 1),
        ("Edad · sexo", limpio(" · ".join(x for x in ((ed + " años") if ed else "", fj._txt(p.get("sexo"))) if x)), 1),
        ("Obra social · plan", limpio(os_txt), 1),
        ("N° afiliado", limpio(p.get("afiliado")), 1),
        ("N° HC", limpio(fj._txt(p.get("hc")) or fj._txt(p.get("dni"))), 1),
        ("Procedimiento", limpio(f.get("procedimiento")), 1),
    ], ancho, e, esc, fondo=SUAVE)


def _banda(titulo: str, derecha: str, ancho: float, e: dict[str, Any], esc: float) -> Any:
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, Table, TableStyle

    t = Table([[Paragraph(limpio(titulo).upper(), e["banda"]), Paragraph(limpio(derecha), e["banda_d"])]],
              colWidths=[ancho * .6, ancho * .4])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(BORDO)),
                           ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                           ("TOPPADDING", (0, 0), (-1, -1), 2.5 * esc), ("BOTTOMPADDING", (0, 0), (-1, -1), 3 * esc),
                           ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5)]))
    return t


def _grafico_signos(signos: list[dict[str, Any]], ancho: float, esc: float) -> Any:
    """TAS (v), TAD (^) y FC (o) por hora, escala 0-200 como la ficha en papel."""
    from reportlab.graphics.shapes import Circle, Drawing, Line, Polygon, PolyLine, String
    from reportlab.lib import colors

    n, _ = _fuentes()
    pts = []
    for r in signos:
        h = fj.a_hora(r.get("hora"))
        if h:
            pts.append((int(h[:2]) * 60 + int(h[3:]), r))
    alto, izq, abajo = 92 * esc, 22, 11
    d = Drawing(ancho, alto + abajo + 6)
    w = ancho - izq - 4
    for v in range(0, 201, 40):
        y = abajo + v / 200 * alto
        d.add(Line(izq, y, izq + w, y, strokeColor=colors.HexColor("#E6DFE2"), strokeWidth=0.4))
        d.add(String(izq - 3, y - 2, str(v), fontName=n, fontSize=5, textAnchor="end", fillColor=colors.HexColor(GRIS)))
    if not pts:
        return d
    pts.sort(key=lambda x: x[0])
    t0, t1 = pts[0][0], max(pts[-1][0], pts[0][0] + 30)
    paso = 5 if t1 - t0 <= 60 else (10 if t1 - t0 <= 150 else 30)
    t = t0 - t0 % paso
    while t <= t1:
        x = izq + (t - t0) / (t1 - t0) * w
        if x >= izq:
            d.add(Line(x, abajo, x, abajo + alto, strokeColor=colors.HexColor("#F0EBED"), strokeWidth=0.3))
            if (t // paso) % 2 == 0:
                d.add(String(x, abajo - 8, f"{t // 60 % 24:02d}:{t % 60:02d}", fontName=n, fontSize=5,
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
                d.add(Polygon([x - 2.6, y + 2.6, x + 2.6, y + 2.6, x, y - 1.8], fillColor=colors.HexColor(color),
                              strokeColor=None))
            elif k == "tad":
                d.add(Polygon([x - 2.6, y - 2.6, x + 2.6, y - 2.6, x, y + 1.8], fillColor=colors.HexColor(color),
                              strokeColor=None))
            else:
                d.add(Circle(x, y, 1.6, fillColor=colors.HexColor(color), strokeColor=None))
    d.add(String(izq + w, abajo + alto + 1, "v TAS   ^ TAD   o FC", fontName=n, fontSize=5.5, textAnchor="end",
                 fillColor=colors.HexColor(GRIS)))
    return d


def _tabla_signos(c: dict[str, Any], filas: list[dict[str, Any]], ancho: float, e: dict[str, Any], esc: float) -> list:
    """Signos vitales al revés (las horas en columnas), como la ficha anestésica: ocupa poco alto."""
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, Table, TableStyle

    filas = [r for r in filas if fj._txt(r.get("hora"))]
    if not filas:
        return []
    params = [col for col in c["cols"] if col["k"] != "hora" and any(fj._txt(r.get(col["k"])) for r in filas)]
    out = []
    por_tabla = 16
    for i in range(0, len(filas), por_tabla):
        tramo = filas[i:i + por_tabla]
        datos = [[Paragraph("HORA", e["et"])] + [Paragraph(f"<b>{limpio(r['hora'])}</b>", e["chico"]) for r in tramo]]
        for col in params:
            datos.append([Paragraph(limpio(col["l"]).upper(), e["et"])] +
                         [Paragraph(limpio(valor_txt(col, r.get(col["k"]))), e["chico"]) for r in tramo])
        primera = 44 * esc
        t = Table(datos, colWidths=[primera] + [(ancho - primera) / por_tabla] * len(tramo), hAlign="LEFT")
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor(LINEA)),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(SUAVE)),
                               ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
                               ("LEFTPADDING", (0, 0), (-1, -1), 2), ("RIGHTPADDING", (0, 0), (-1, -1), 2)]))
        out.append(t)
    return out


def _firma(alm: Any, f: dict[str, Any], p: dict[str, Any], fila: dict[str, Any] | None, profs: Any, ancho: float,
           e: dict[str, Any], esc: float) -> Any:
    """Recuadro de firma y sello a la derecha: la imagen del profesional si la parte está confirmada."""
    from reportlab.lib import colors
    from reportlab.platypus import Image, Paragraph, Table, TableStyle

    confirmada = fj.estado_hoja(fila) == fj.CONFIRMADA
    quien = fj.firmante(alm, f, fila, profs) if confirmada else None
    if quien is None:  # sin confirmar: el sello del asignado, sin firma
        quien = fj.prof_por_id(alm, f.get(fj._CLAVE_ROL.get(p["rol"], ""), ""), profs)
    contenido: list[Any] = []
    img = fj.imagen_firma(alm, quien) if confirmada else None
    alto_img = 34 * esc
    if img:
        try:
            from PIL import Image as PImage

            w0, h0 = PImage.open(io.BytesIO(img)).size
            contenido.append(Image(io.BytesIO(img), width=min(165 * esc, alto_img * w0 / h0), height=alto_img))
        except Exception:
            img = None
    if not img:
        contenido.append(Paragraph("&nbsp;<br/>&nbsp;<br/>&nbsp;", e["v"]))
    sello = fj.sello(quien)
    if sello:
        contenido.append(Paragraph(f"<b>{limpio(sello[0])}</b>", e["sello_b"]))
        if len(sello) > 1:
            contenido.append(Paragraph(limpio(" · ".join(sello[1:])), e["sello"]))
    contenido.append(Paragraph(limpio(f"Firma y sello · {p['firma']}").upper(), e["sello"]))
    w = 175 * esc
    caja = Table([[c] for c in contenido], colWidths=[w])
    caja.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER"), ("TOPPADDING", (0, 0), (-1, -1), 0),
                              ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                              ("LINEABOVE", (0, 1), (-1, 1), 0.6, colors.HexColor("#555555"))]))
    izq: Any = ""
    if confirmada and fila.get("confirmado_el"):
        izq = Paragraph(limpio(f"Confirmada por {fila.get('confirmado_por')} · {fj.fecha_ar(fila['confirmado_el'])} "
                               f"{fila['confirmado_el'][11:16]}"), e["et"])
    t = Table([[izq, caja]], colWidths=[ancho - w, w])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "BOTTOM"), ("TOPPADDING", (0, 0), (-1, -1), 3 * esc),
                           ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return t


def _parte(alm: Any, f: dict[str, Any], k: str, fila: dict[str, Any] | None, profs: Any, ancho: float,
           e: dict[str, Any], esc: float) -> list[Any]:
    from reportlab.platypus import KeepTogether, Paragraph, Spacer

    p = fh.parte(k)
    est = fj.estado_hoja(fila)
    derecha = {fj.CONFIRMADA: "Confirmada", fj.BORRADOR: "Borrador", fj.SIN_EMPEZAR: "Sin completar",
               fj.NO_CORRESPONDE: "No corresponde"}.get(est, est)
    out: list[Any] = [Spacer(1, 6 * esc), _banda(p["titulo"], derecha, ancho, e, esc)]
    if est == fj.NO_CORRESPONDE:
        out.append(Paragraph(limpio(f"No corresponde: {fila.get('motivo', '')}"), e["chico"]))
        return out
    d = fj.datos_hoja(alm, f, k, fila)
    celdas: list[tuple[str, str, int]] = []
    despues: list[Any] = []
    for c in p["campos"]:
        v = d.get(c["k"])
        if c["t"] == "titulo":
            continue
        if c["t"] == "tabla" and c.get("grafico"):
            if v and len(v) >= 3:
                despues.append(Spacer(1, 2 * esc))
                despues.append(_grafico_signos(v, ancho, esc))
                despues += _tabla_signos(c, v, ancho, e, esc)
            elif v:
                despues += _tabla_signos(c, v, ancho, e, esc)
            continue
        html = limpio(valor_txt(c, v)).replace("\n", "<br/>")
        ancho_c = int(c.get("ancho", 4 if c["t"] in ("largo", "multi", "tabla", "consumo") else 1))
        celdas.append((c["l"], html, ancho_c))
    g = _grilla(celdas, ancho, e, esc)
    if g is not None:
        out.append(g)
    out += despues
    out.append(KeepTogether([_firma(alm, f, p, fila, profs, ancho, e, esc)]))
    return out


def _construir(alm: Any, f: dict[str, Any], partes: list[str], *, logo: Any, pie: str, esc: float) -> tuple[bytes, int]:
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate

    profs = fj.profesionales(alm)
    hojas = fj.hojas_de(alm, f["id"])
    e = _estilos(esc)
    m = 34
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=m, rightMargin=m, topMargin=74, bottomMargin=38,
                            title=f"Foja quirúrgica {f.get('numero', '')}", author=EMPRESA)
    ancho = A4[0] - 2 * m
    historia: list[Any] = [_paciente(f, ancho, e, esc)]
    for k in partes:
        historia += _parte(alm, f, k, hojas.get(k), profs, ancho, e, esc)
    borrador = any(fj.estado_hoja(hojas.get(k)) in (fj.SIN_EMPEZAR, fj.BORRADOR) for k in partes)
    pagina = _pagina(f, logo=logo, pie=pie, borrador=borrador)
    doc.build(historia, onFirstPage=pagina, onLaterPages=pagina)
    return buf.getvalue(), doc.page


def _una_carilla(alm: Any, f: dict[str, Any], partes: list[str], *, logo: Any, pie: str) -> bytes:
    pdf = b""
    for esc in ESCALAS:
        pdf, paginas = _construir(alm, f, partes, logo=logo, pie=pie, esc=esc)
        if paginas <= 1:
            break
    return pdf


def pdf_parte(alm: Any, f: dict[str, Any], k: str, *, logo: Any = None) -> bytes:
    return _una_carilla(alm, f, [k], logo=logo, pie=fh.parte(k)["titulo"])


def pdf_lado(alm: Any, f: dict[str, Any], lado: int, *, logo: Any = None) -> bytes:
    quien, partes = fh.LADOS[lado]
    return _una_carilla(alm, f, partes, logo=logo, pie=f"{quien} · " + " + ".join(fh.parte(k)["corto"] for k in partes))


def lados_que_van(alm: Any, f: dict[str, Any]) -> list[int]:
    hojas = fj.hojas_de(alm, f["id"])
    return [lado for lado, (_, partes) in fh.LADOS.items()
            if not all(fj.estado_hoja(hojas.get(k)) == fj.NO_CORRESPONDE for k in partes)]


def pdf_foja(alm: Any, f: dict[str, Any], *, logo: Any = None) -> bytes:
    """Las dos carillas (hoja doble faz). Si la anestesia no corresponde, va sólo la del cirujano."""
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter()
    for lado in lados_que_van(alm, f) or [1]:
        w.append(PdfReader(io.BytesIO(pdf_lado(alm, f, lado, logo=logo))))
    try:
        w.compress_identical_objects(remove_identicals=True, remove_orphans=True)
    except Exception:
        pass
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()
