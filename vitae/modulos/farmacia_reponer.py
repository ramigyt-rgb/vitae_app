"""Farmacia: lo que hay que reponer de cada sector, como imagen (Ramiro, dic-2026).

Entra cada artículo activo con mínimo cargado cuyo stock del sector está por debajo del mínimo; la cantidad es lo que
falta para dejarlo en el mínimo (mínimo − stock). Una imagen por sector (Stock Farmacia / Stock Quirófano), separada en
Medicamentos, Descartables y Suturas (``farmacia_pedidos.grupo_de``).
"""
from __future__ import annotations

import io
from datetime import date
from typing import Any

import pandas as pd

from vitae.modulos import farmacia_pedidos as fp

SECTORES = {"farmacia": "Stock Farmacia", "quirofano": "Stock Quirófano"}
COLS = ["grupo", "articulo", "presentacion", "unidad", "stock", "minimo", "reponer"]


def a_reponer(stock: pd.DataFrame | None, sector: str) -> pd.DataFrame:
    """Lo que falta para dejar en el mínimo cada artículo del sector, ordenado por grupo y artículo."""
    if not isinstance(stock, pd.DataFrame) or stock.empty:
        return pd.DataFrame(columns=COLS)
    s = stock.copy()
    s.columns = [str(c).strip().lower() for c in s.columns]

    def col(n: str) -> pd.Series:
        return s[n] if n in s.columns else pd.Series("", index=s.index)

    activo = col("activo").map(lambda v: v is True or fp._txt(v) == "" or fp._si(v))
    out = pd.DataFrame({
        "grupo": [fp.grupo_de(c, a) for c, a in zip(col("categoria"), col("articulo"))],
        "articulo": col("articulo").map(fp._txt), "presentacion": col("presentacion").map(fp._txt),
        "unidad": col("unidad").map(fp._txt), "stock": col(f"stock_{sector}").map(fp._num),
        "minimo": col(f"stock_minimo_{sector}").map(fp._num),
    })
    out = out[activo & (out["articulo"] != "") & (out["minimo"] > 0)].copy()
    out["reponer"] = (out["minimo"] - out["stock"].clip(lower=0)).round(2)
    out = out[out["reponer"] > 0.004]
    out["_g"] = out["grupo"].map(fp.GRUPOS.index)
    out["_a"] = out["articulo"].map(fp._sin_acentos)
    return out.sort_values(["_g", "_a"]).reset_index(drop=True)[COLS]


def nombre_archivo(sector: str, hoy: date | None = None) -> str:
    hoy = hoy or date.today()
    return f"A_REPONER_{SECTORES[sector].upper().replace(' ', '_').replace('Ó', 'O')}_{hoy:%Y%m%d}.png"


def imagen(items: pd.DataFrame, sector: str, *, hoy: date | None = None, logo: Any = None) -> bytes:
    """PNG con lo que hay que reponer del sector, por grupo: artículo, presentación, stock, mínimo y a reponer."""
    from PIL import Image, ImageDraw

    hoy = hoy or date.today()
    W, M = 1240, 70
    f_t, f_n, f_b, f_c, f_h, f_g = (fp._fuentes(34, True), fp._fuentes(22), fp._fuentes(22, True), fp._fuentes(19),
                                    fp._fuentes(16, True), fp._fuentes(23, True))

    def partir(t: str, f: Any, maximo: float) -> list[str]:
        palabras, lineas, actual = fp._txt(t).split(), [], ""
        for p in palabras:
            prueba = f"{actual} {p}".strip()
            if f.getlength(prueba) <= maximo or not actual:
                actual = prueba
            else:
                lineas.append(actual)
                actual = p
        return lineas + ([actual] if actual else []) or [""]

    util = W - 2 * M
    cols = [("#", 44), ("ARTÍCULO", util - 44 - 230 - 120 - 120 - 190), ("PRESENTACIÓN", 230), ("STOCK", 120),
            ("MÍNIMO", 120), ("A REPONER", 190)]
    xs = [M]
    for _, a in cols[:-1]:
        xs.append(xs[-1] + a)
    lienzo: list[Any] = [None]

    def dibujar(d: Any) -> int:
        y = 60
        if fp._logo(logo):
            lg = Image.open(fp._logo(logo)).convert("RGBA")
            h = 110
            lg = lg.resize((int(lg.width * h / lg.height), h))
            if d is not None:
                lienzo[0].paste(lg, (M, y - 5), lg)
        if d is not None:
            total = f"{len(items)} {'artículo' if len(items) == 1 else 'artículos'}"
            for txt, f, color, dy in (("A REPONER", f_t, fp.BORDO, 0), (SECTORES[sector], f_b, fp.BORDO_OSCURO, 48),
                                      (f"{hoy:%d/%m/%Y} · {total}", f_c, fp.GRIS, 82)):
                d.text((W - M - f.getlength(txt), y + dy), txt, font=f, fill=color)
        y += 125
        if d is not None:
            d.line((M, y, W - M, y), fill=fp.BORDO, width=3)
        y += 30
        if items.empty:
            if d is not None:
                d.text((M, y), "Nada para reponer: todo está en el mínimo o por encima.", font=f_n, fill=fp.BORDO_OSCURO)
            return y + 60
        n = 0
        for grupo in fp.GRUPOS:
            g = items[items["grupo"] == grupo]
            if g.empty:
                continue
            if d is not None:
                d.text((M, y), grupo.upper(), font=f_g, fill=fp.BORDO)
                extra = f" · {len(g)} {'artículo' if len(g) == 1 else 'artículos'}"
                d.text((M + f_g.getlength(grupo.upper()) + 4, y + 3), extra, font=f_c, fill=fp.GRIS)
            y += 36
            if d is not None:
                d.line((M, y, W - M, y), fill=fp.BORDO, width=2)
                d.rectangle((M, y + 2, W - M, y + 38), fill=fp.FONDO)
                for (h, _), x in zip(cols, xs):
                    d.text((x + 8, y + 11), h, font=f_h, fill=fp.GRIS)
            y += 40
            for r in g.to_dict("records"):
                n += 1
                art = partir(r["articulo"], f_n, cols[1][1] - 16)
                pres = partir(r["presentacion"], f_c, cols[2][1] - 16)
                alto = max(len(art) * 29, len(pres) * 25, 29) + 18
                if d is not None:
                    d.text((xs[0] + 8, y + 11), str(n), font=f_c, fill=fp.GRIS)
                    for i, t in enumerate(art):
                        d.text((xs[1] + 8, y + 9 + 29 * i), t, font=f_n, fill=fp.BORDO_OSCURO)
                    for i, t in enumerate(pres):
                        d.text((xs[2] + 8, y + 11 + 25 * i), t, font=f_c, fill=fp.GRIS)
                    d.text((xs[3] + 8, y + 11), fp._cant(r["stock"]), font=f_c, fill=fp.GRIS)
                    d.text((xs[4] + 8, y + 11), fp._cant(r["minimo"]), font=f_c, fill=fp.GRIS)
                    cant = fp._cant(r["reponer"])
                    d.text((xs[5] + 8, y + 9), cant, font=f_b, fill=fp.BORDO)
                    d.text((xs[5] + 14 + f_b.getlength(cant), y + 12), fp._txt(r["unidad"]), font=f_c, fill=fp.GRIS)
                    d.line((M, y + alto, W - M, y + alto), fill=fp.LINEA, width=1)
                y += alto
            y += 30
        return y + 20

    alto = dibujar(None)
    lienzo[0] = Image.new("RGB", (W, alto), "white")
    dibujar(ImageDraw.Draw(lienzo[0]))
    salida = io.BytesIO()
    lienzo[0].save(salida, format="PNG", optimize=True)
    return salida.getvalue()


def boton(st: Any, stock: pd.DataFrame | None, sector: str, *, logo: Any = None, key: str = "") -> None:
    """Descargar / compartir y ver la imagen de lo que hay que reponer del sector, con la imagen dentro de la página
    (la descarga de Streamlit en Farmacia no llegaba: «el sitio no se encontraba disponible»), como el Parte
    quirúrgico y la Foja."""
    import base64

    import streamlit.components.v1 as components

    from vitae.core.descarga import html_botones

    items = a_reponer(stock, sector)
    png = imagen(items, sector, logo=logo)
    nombre = SECTORES[sector].replace("Stock ", "")
    components.html(html_botones(png, nombre_archivo(sector), f"Imagen: a reponer · {nombre}", mime="image/png",
                                 titulo=f"A reponer · {SECTORES[sector]}"), height=64)
    with st.expander(f"Ver imagen: a reponer · {nombre}", icon=":material/image:"):
        st.markdown(f'<img src="data:image/png;base64,{base64.b64encode(png).decode()}" '
                    f'style="width:100%;max-width:900px;border-radius:10px;border:1px solid #E8E1E4">',
                    unsafe_allow_html=True)
