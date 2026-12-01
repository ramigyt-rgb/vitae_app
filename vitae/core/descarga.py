"""Descargar o compartir un archivo desde el navegador sin pasar por la descarga de Streamlit.

Lo usan el parte quirúrgico en imagen (Agenda) y la Foja Quirúrgica (PDF). Se muestra con
``streamlit.components.v1.html(html_botones(...), height=64)``.
"""
from __future__ import annotations

BORDO = "#8C2853"


def html_botones(datos_bin: bytes, nombre: str, etiqueta: str, *, mime: str = "application/octet-stream",
                 titulo: str = "", color: str = BORDO) -> str:
    """Botones «Compartir» (menú de compartir del celular: WhatsApp, Mail, Guardar…) y «Descargar» con el archivo
    adentro de la página (base64).

    No usa la descarga de Streamlit: en el iPhone esa descarga pide el archivo en un segundo paso y el servidor
    contestaba «Internal server error» (llegaba un .txt de 22 bytes). «Compartir» sólo aparece si el navegador
    puede compartir archivos (iPhone, Android); si no, queda «Descargar».
    """
    import base64
    import html as _h
    import json

    datos = base64.b64encode(datos_bin).decode("ascii")
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
*{{box-sizing:border-box}}body{{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}}
.fila{{display:flex;gap:8px}}
button{{flex:1;display:flex;align-items:center;justify-content:center;gap:8px;min-height:46px;border-radius:10px;
font-size:15px;font-weight:600;cursor:pointer;padding:8px 12px;line-height:1.2}}
#compartir{{background:{color};color:#fff;border:1px solid {color};display:none}}
#descargar{{background:#fff;color:{color};border:1px solid {color}}}
.solo #descargar{{background:{color};color:#fff}}
</style></head><body class="solo"><div class="fila">
<button id="compartir" type="button">&#128228; {_h.escape(etiqueta)}</button>
<button id="descargar" type="button">&#11015; {_h.escape(etiqueta)}</button></div>
<script>
const NOMBRE = {json.dumps(nombre)};
const TITULO = {json.dumps(titulo or nombre)};
const MIME = {json.dumps(mime)};
const B64 = "{datos}";
function hacerBlob() {{
  const bin = atob(B64); const u = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
  return new Blob([u], {{type: MIME}});
}}
function descargar() {{
  const url = URL.createObjectURL(hacerBlob());
  const a = document.createElement("a"); a.href = url; a.download = NOMBRE;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}}
let archivo = null;
try {{ archivo = new File([hacerBlob()], NOMBRE, {{type: MIME}}); }} catch (e) {{}}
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
