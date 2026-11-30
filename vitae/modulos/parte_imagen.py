"""Parte quirúrgico en imagen (PNG) para mandar al grupo de quirófano por WhatsApp.

Una tarjeta por paciente, en orden de hora: hora, paciente (nombre completo), procedimiento, médico responsable,
obra social y tres datos de equipo: anestesia (General / Local / Sedación / – sin anestesista), instrumentador y
circular (Sí / No; «–» si falta el dato). Ancho pensado para el celular (1080 px).

Se dibuja con Pillow (viene con Streamlit) y la letra Vera que trae reportlab (con tildes y ñ), así funciona igual
en Streamlit Cloud sin instalar fuentes.
"""
from __future__ import annotations

import io
import os
from datetime import datetime
from typing import Any

import pandas as pd

ANESTESIAS = ["General", "Local", "Sedación", "–"]
SI_NO = ["Sí", "No"]
ESTADOS_PARTE = {"Programado", "Confirmado", "Reprogramado"}  # lo que va al parte (Ramiro: confirmados y programados)
DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]

ANCHO = 1080
BORDO, BORDO_SUAVE, TINTA, GRIS, LINEA, FONDO = "#8C2853", "#F6E9EF", "#2B2026", "#7A6D73", "#E8E1E4", "#FBF8F9"
VERDE, VERDE_SUAVE, ROJO_SUAVE, GRIS_SUAVE = "#3F7A2A", "#E6F1DF", "#F7E3E3", "#EEEAEC"


def _txt(v: Any) -> str:
    if v is None or (isinstance(v, float) and v != v):
        return ""
    t = str(v).strip()
    return "" if t.lower() in {"nan", "none", "nat"} else t


def anestesia(v: Any) -> str:
    t = _txt(v).lower()
    if t.startswith("gen"):
        return "General"
    if t.startswith("loc"):
        return "Local"
    if t.startswith("sed"):
        return "Sedación"
    if t in {"-", "–", "—", "sin", "sin anestesia", "sin anestesista", "no", "ninguna"}:
        return "–"  # elegido: sin anestesista
    return ""  # falta el dato


def si_no(v: Any) -> str:
    t = _txt(v).lower()
    if t in {"si", "sí", "s", "true", "1", "x", "yes"}:
        return "Sí"
    if t in {"no", "n", "false", "0"}:
        return "No"
    return "–"


def _fuente(negrita: bool = False, tam: int = 30):
    from PIL import ImageFont

    rutas = []
    try:
        import reportlab

        base = os.path.join(os.path.dirname(reportlab.__file__), "fonts")
        rutas.append(os.path.join(base, "VeraBd.ttf" if negrita else "Vera.ttf"))
    except Exception:
        pass
    rutas += ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if negrita else
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    for r in rutas:
        if os.path.exists(r):
            return ImageFont.truetype(r, tam)
    return ImageFont.load_default()


def _cortar(draw: Any, texto: str, fuente: Any, ancho: int, max_lineas: int = 2) -> list[str]:
    palabras, lineas, actual = texto.split(), [], ""
    for p in palabras:
        prueba = f"{actual} {p}".strip()
        if draw.textlength(prueba, font=fuente) <= ancho:
            actual = prueba
        else:
            if actual:
                lineas.append(actual)
            actual = p
    if actual:
        lineas.append(actual)
    if len(lineas) > max_lineas:
        lineas = lineas[:max_lineas]
        ult = lineas[-1]
        while ult and draw.textlength(ult + "…", font=fuente) > ancho:
            ult = ult[:-1]
        lineas[-1] = ult.rstrip() + "…"
    return lineas or [""]


def filas_parte(df: pd.DataFrame) -> list[dict[str, str]]:
    """De la agenda del día (columnas: _hora_inicio, _hora_fin, paciente, procedimiento, medico, obra_social,
    tipo_anestesia, anestesista, instrumentador, circular, sala, estado) a las filas del parte, por hora."""
    if df is None or df.empty:
        return []
    x = df[df["estado"].isin(ESTADOS_PARTE)].copy()
    x["_orden"] = x["_hora_inicio"].map(lambda h: h or "99:99")
    x = x.sort_values(["_orden", "paciente"])
    filas = []
    for _, r in x.iterrows():
        tipo = anestesia(r.get("tipo_anestesia"))
        filas.append({"hora": _txt(r.get("_hora_inicio")) or "--:--", "fin": _txt(r.get("_hora_fin")),
                      "paciente": _txt(r.get("paciente")) or "Sin nombre", "procedimiento": _txt(r.get("procedimiento")),
                      "medico": _txt(r.get("medico")), "obra_social": _txt(r.get("obra_social")),
                      "anestesia": tipo, "anestesista": _txt(r.get("anestesista")) if tipo not in ("–", "") else "",
                      "instrumentador": si_no(r.get("instrumentador")), "circular": si_no(r.get("circular")),
                      "sala": _txt(r.get("sala"))})
    return filas


def titulo_dia(dia: Any) -> str:
    d = pd.Timestamp(dia)
    return f"{DIAS[d.weekday()]} {d.day} de {MESES[d.month - 1]} de {d.year}"


def imagen(dia: Any, filas: list[dict[str, str]], *, logo: Any = None, varias_salas: bool = False) -> bytes:
    """El parte del día en PNG."""
    from PIL import Image, ImageDraw

    f_tit, f_fecha, f_sub = _fuente(True, 46), _fuente(True, 34), _fuente(False, 26)
    f_hora, f_pac, f_proc = _fuente(True, 40), _fuente(True, 33), _fuente(False, 29)
    f_dato, f_chip, f_chip_b, f_pie = _fuente(False, 26), _fuente(False, 23), _fuente(True, 23), _fuente(False, 21)
    m, pad = 44, 28
    x_txt = m + pad + 170  # columna del texto (a la derecha de la hora)
    ancho_txt = ANCHO - x_txt - m - pad

    medir = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    bloques = []
    for f in filas:
        pac = _cortar(medir, f["paciente"].upper(), f_pac, ancho_txt, 2)
        proc = _cortar(medir, f["procedimiento"] or "Procedimiento sin definir", f_proc, ancho_txt, 2)
        datos = [("Médico", f["medico"] or "–")]
        if f["obra_social"]:
            datos.append(("Obra social", f["obra_social"]))
        if varias_salas and f["sala"]:
            datos.append(("Quirófano", f["sala"]))
        alto = pad + len(pac) * 40 + 6 + len(proc) * 36 + 10 + len(datos) * 36 + 16 + 50 + pad
        bloques.append((f, pac, proc, datos, max(alto, 200)))
    alto_cab = 210
    alto_total = alto_cab + sum(b[4] + 20 for b in bloques) + (140 if not filas else 0) + 90
    img = Image.new("RGB", (ANCHO, alto_total), "white")
    d = ImageDraw.Draw(img)

    # Encabezado: fondo blanco con el logo tal cual (sin recuadro) y una franja bordó abajo
    if logo is not None:
        try:
            lg = Image.open(str(logo)).convert("RGBA")
            h = 104
            lg = lg.resize((int(lg.width * h / lg.height), h))
            img.paste(lg, (ANCHO - m - lg.width, 34), lg)
        except Exception:
            pass
    d.text((m, 30), "PARTE QUIRÚRGICO", font=f_tit, fill=BORDO)
    d.text((m, 88), titulo_dia(dia), font=f_fecha, fill=TINTA)
    n = len(filas)
    d.text((m, 134), f"{n} paciente{'s' if n != 1 else ''}", font=f_sub, fill=GRIS)
    d.rectangle([0, alto_cab - 42, ANCHO, alto_cab - 34], fill=BORDO)

    y = alto_cab
    if not filas:
        d.text((m, y + 30), "No hay pacientes programados ni confirmados.", font=f_proc, fill=GRIS)
        y += 140
    for f, pac, proc, datos, alto in bloques:
        d.rounded_rectangle([m, y, ANCHO - m, y + alto], radius=22, fill="white", outline=LINEA, width=3)
        d.rounded_rectangle([m + 3, y + 22, m + 11, y + alto - 22], radius=4, fill=BORDO)
        # hora
        d.text((m + pad + 6, y + pad - 2), f["hora"], font=f_hora, fill=BORDO)
        if f["fin"]:
            d.text((m + pad + 8, y + pad + 46), f"a {f['fin']}", font=f_dato, fill=GRIS)
        yy = y + pad
        for linea in pac:
            d.text((x_txt, yy), linea, font=f_pac, fill=TINTA)
            yy += 40
        yy += 6
        for linea in proc:
            d.text((x_txt, yy), linea, font=f_proc, fill=TINTA)
            yy += 36
        yy += 10
        for etq, val in datos:
            d.text((x_txt, yy), f"{etq}: ", font=f_dato, fill=GRIS)
            w = d.textlength(f"{etq}: ", font=f_dato)
            val = _cortar(d, val, f_dato, int(ancho_txt - w), 1)[0]
            d.text((x_txt + w, yy), val, font=f_dato, fill=TINTA)
            yy += 36
        yy += 16
        # chips de equipo (debajo, a todo el ancho de la tarjeta)
        xx = m + pad + 6
        anest = (f["anestesia"] or "") + (f" · {f['anestesista']}" if f["anestesista"] else "")
        for etq, val, falta in (("Anestesia", anest or "–", not f["anestesia"]),
                                ("Instrum.", f["instrumentador"], f["instrumentador"] == "–"),
                                ("Circular", f["circular"], f["circular"] == "–")):
            if falta:
                fondo, color = ROJO_SUAVE, "#9A3B3B"  # falta completar el dato
            elif val == "Sí":
                fondo, color = VERDE_SUAVE, VERDE
            elif val in ("No", "–"):
                fondo, color = GRIS_SUAVE, GRIS
            else:
                fondo, color = BORDO_SUAVE, BORDO
            t1, t2 = f"{etq} ", val
            ancho_chip = d.textlength(t1, font=f_chip) + d.textlength(t2, font=f_chip_b) + 28
            if xx + ancho_chip > ANCHO - m - pad:
                val = _cortar(d, t2, f_chip_b, int(ANCHO - m - pad - xx - d.textlength(t1, font=f_chip) - 28), 1)[0]
                t2 = val
                ancho_chip = d.textlength(t1, font=f_chip) + d.textlength(t2, font=f_chip_b) + 28
            d.rounded_rectangle([xx, yy, xx + ancho_chip, yy + 42], radius=21, fill=fondo)
            d.text((xx + 14, yy + 8), t1, font=f_chip, fill=color)
            d.text((xx + 14 + d.textlength(t1, font=f_chip), yy + 8), t2, font=f_chip_b, fill=color)
            xx += ancho_chip + 10
        y += alto + 20
    d.text((m, alto_total - 60), f"Vitae · parte generado el {datetime.now():%d/%m/%Y %H:%M}", font=f_pie, fill=GRIS)
    img = img.crop((0, 0, ANCHO, alto_total))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def html_compartir(png: bytes, nombre: str, etiqueta: str, *, titulo: str = "Parte quirúrgico") -> str:
    """Botones «Enviar por WhatsApp» (menú de compartir del celular) y «Descargar» con la imagen adentro.

    La imagen viaja dentro de la página (base64) y no por la descarga de Streamlit: en el iPhone esa descarga pedía
    el archivo después y el servidor contestaba «Internal server error» (llegaba un .png.txt de 22 bytes).
    El botón de compartir sólo aparece si el navegador puede compartir archivos (iPhone, Android); si no, queda
    «Descargar».
    """
    import base64
    import html as _h
    import json

    datos = base64.b64encode(png).decode("ascii")
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
*{{box-sizing:border-box}}body{{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}}
.fila{{display:flex;gap:8px}}
button{{flex:1;display:flex;align-items:center;justify-content:center;gap:8px;min-height:46px;border-radius:10px;
font-size:15px;font-weight:600;cursor:pointer;padding:8px 12px;line-height:1.2}}
#compartir{{background:{BORDO};color:#fff;border:1px solid {BORDO};display:none}}
#descargar{{background:#fff;color:{BORDO};border:1px solid {BORDO}}}
.solo #descargar{{background:{BORDO};color:#fff}}
</style></head><body class="solo"><div class="fila">
<button id="compartir" type="button">&#128228; {_h.escape(etiqueta)}</button>
<button id="descargar" type="button">&#11015; {_h.escape(etiqueta)}</button></div>
<script>
const NOMBRE = {json.dumps(nombre)};
const TITULO = {json.dumps(titulo)};
const B64 = "{datos}";
function hacerBlob() {{
  const bin = atob(B64); const u = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
  return new Blob([u], {{type: "image/png"}});
}}
function descargar() {{
  const url = URL.createObjectURL(hacerBlob());
  const a = document.createElement("a"); a.href = url; a.download = NOMBRE;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}}
let archivo = null;
try {{ archivo = new File([hacerBlob()], NOMBRE, {{type: "image/png"}}); }} catch (e) {{}}
const bc = document.getElementById("compartir");
const bd = document.getElementById("descargar");
try {{
  if (archivo && navigator.canShare && navigator.canShare({{files: [archivo]}})) {{
    bc.style.display = "flex"; document.body.classList.remove("solo"); bd.textContent = "\\u2B07";
    bd.style.flex = "0 0 56px";
  }}
}} catch (e) {{}}
bc.addEventListener("click", async () => {{
  try {{ await navigator.share({{files: [archivo], title: TITULO}}); }}
  catch (e) {{ if (!e || e.name !== "AbortError") descargar(); }}
}});
bd.addEventListener("click", descargar);
</script></body></html>"""
