"""Facturación Médicos «pro»: facturas de ARCA de cada profesional, archivos adjuntos, cobranzas, documentos
faltantes, totales anuales y liquidación en PDF. La lógica base está en ``facturacion_medicos.py``.

- **ARCA** (``fm_arca``): emitidas y recibidas de cada profesional desde el Excel de Mis Comprobantes de su CUIT
  (el lector es el de ``arca.py``). El CUIT del archivo dice de quién es; un archivo de otro CUIT no entra.
  Las emitidas se pasan a «Facturas» (canal por el receptor: OSDE, OSPE o facturación propia) sin duplicar.
- **Adjuntos** (``fm_adjuntos`` + ``fm_adjuntos_datos``): PDF de la factura, escaneos de la documentación y
  comprobantes, guardados dentro de la planilla (``vitae/core/archivos.py``). CMS no lleva factura: su
  liquidación (profesional + obra social + mes) lleva el escaneo.
"""
from __future__ import annotations

import io
import re
from datetime import date, datetime
from typing import Any

import pandas as pd

from vitae.core import archivos as ar
from vitae.core.helpers import nombre_mes_es
from vitae.modulos import arca
from vitae.modulos import facturacion_medicos as fm

FACTURA, ESCANEO, COMPROBANTE, OTRO = "Factura (PDF)", "Escaneo", "Comprobante de cobro", "Otro"
TIPOS_DOC = [FACTURA, ESCANEO, COMPROBANTE, OTRO]
REF_FACTURA, REF_CMS, REF_ARCA = "factura", "cms", "arca"
ACTIVO, BORRADO = "Activo", "Borrado"
TRAMOS = [(0, 30, "0 a 30 días"), (31, 60, "31 a 60 días"), (61, 90, "61 a 90 días"), (91, 10_000, "Más de 90 días")]


def _txt(v: Any) -> str:
    return fm._txt(v)


def _digitos(v: Any) -> str:
    return re.sub(r"\D", "", _txt(v))


# ---------------------------------------------------------------------------
# Adjuntos
# ---------------------------------------------------------------------------
def adjuntos(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = fm.normalizar(raw, fm.TABLA_ADJUNTOS)
    return x[x["estado"] != BORRADO].reset_index(drop=True)


def clave_cms(profesional: str, obra_social: str, periodo: str) -> str:
    return f"{profesional}|{obra_social or 'SIN OBRA SOCIAL'}|{periodo}"


def subir_adjunto(almacen: Any, *, ref_tipo: str, ref_id: str, profesional: str, tipo_doc: str, nombre: str,
                  contenido: bytes, usuario: str = "") -> tuple[pd.DataFrame | None, str]:
    """Guarda el archivo en la planilla y lo anota en el índice. → (índice nuevo, error)."""
    idx = fm.normalizar(almacen.leer(fm.TABLA_ADJUNTOS), fm.TABLA_ADJUNTOS)
    h = ar.huella(contenido) if contenido else ""
    rep = idx[(idx["ref_id"] == ref_id) & (idx["huella"] == h) & (idx["estado"] != BORRADO)]
    if len(rep):
        return None, "Ese archivo ya está adjunto."
    aid = fm.nuevo_id("AD")
    try:
        pos = ar.guardar(almacen.hoja(fm.TABLA_DATOS), aid, contenido)
    except ar.ErrorArchivo as exc:
        return None, str(exc)
    fila = {c: "" for c in fm.COL_ADJUNTOS}
    fila.update({"id": aid, "profesional": profesional, "ref_tipo": ref_tipo, "ref_id": ref_id,
                 "tipo_doc": tipo_doc if tipo_doc in TIPOS_DOC else OTRO, "nombre": ar.nombre_seguro(nombre),
                 "mime": ar.mime_de(nombre), "tamano": str(pos["tamano"]), "desde": str(pos["desde"]),
                 "hasta": str(pos["hasta"]), "partes": str(pos["partes"]), "comprimido": "SI" if pos["comprimido"] else "NO",
                 "huella": pos["huella"], "estado": ACTIVO, "creado_por": usuario,
                 "creado_en": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
    return pd.concat([idx, pd.DataFrame([fila])], ignore_index=True), ""


def leer_adjunto(almacen: Any, fila: pd.Series | dict[str, Any]) -> bytes:
    return ar.leer(almacen.hoja(fm.TABLA_DATOS), fila["id"], int(fila["desde"]), int(fila["hasta"]),
                   _txt(fila["comprimido"]).upper() == "SI")


def borrar_adjunto(almacen: Any, adj_id: str) -> tuple[pd.DataFrame | None, str]:
    idx = fm.normalizar(almacen.leer(fm.TABLA_ADJUNTOS), fm.TABLA_ADJUNTOS)
    sel = idx.index[(idx["id"] == adj_id) & (idx["estado"] != BORRADO)]
    if not len(sel):
        return None, "No encontré el archivo."
    i = sel[0]
    try:
        ar.borrar(almacen.hoja(fm.TABLA_DATOS), int(idx.at[i, "desde"]), int(idx.at[i, "hasta"]))
    except Exception:
        pass  # si no se pudo vaciar, igual se saca del índice
    idx.at[i, "estado"] = BORRADO
    return idx, ""


# ---------------------------------------------------------------------------
# ARCA por profesional
# ---------------------------------------------------------------------------
def normalizar_arca(raw: pd.DataFrame | None) -> pd.DataFrame:
    return fm.normalizar(raw, fm.TABLA_ARCA)


def preparar_arca(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = normalizar_arca(raw)
    quien = dict(zip(x["id"], x["profesional"]))
    d = arca.preparar(x.drop(columns=["profesional"]))
    d.insert(0, "profesional", d["id"].map(quien).fillna(""))
    return d


def profesional_por_cuit(prof: pd.DataFrame, cuit: str) -> str:
    c = _digitos(cuit)
    if not c:
        return ""
    m = prof[prof["cuit"].map(_digitos) == c]
    return m.iloc[0]["nombre"] if len(m) else ""


def importar_arca(raw: pd.DataFrame | None, prof: pd.DataFrame, leido: dict[str, Any], elegido: str, *,
                  usuario: str = "") -> dict[str, Any]:
    """Un archivo de Mis Comprobantes → filas del profesional (por el CUIT del archivo, o el elegido si el
    archivo no trae CUIT). Si el profesional elegido no tenía CUIT, se le anota el del archivo."""
    out: dict[str, Any] = {"arca": None, "prof": None, "nuevas": 0, "iguales": 0, "profesional": "", "error": ""}
    if leido.get("error"):
        out["error"] = leido["error"]
        return out
    cuit = leido.get("cuit", "")
    quien = profesional_por_cuit(prof, cuit)
    if cuit and quien and elegido and quien != elegido:
        out["error"] = f"Ese archivo es del CUIT {arca.cuit_fmt(cuit)}, que es de {quien}, no de {elegido}."
        return out
    quien = quien or elegido
    if not quien:
        out["error"] = "Elegí de qué profesional es el archivo."
        return out
    p2 = prof.copy()
    i = p2.index[p2["nombre"] == quien]
    if cuit and len(i) and not _digitos(p2.at[i[0], "cuit"]):
        p2.at[i[0], "cuit"] = arca.cuit_fmt(cuit)
        out["prof"] = p2
    elif cuit and len(i) and _digitos(p2.at[i[0], "cuit"]) != cuit:
        out["error"] = f"{quien} tiene cargado el CUIT {p2.at[i[0], 'cuit']} y el archivo es del {arca.cuit_fmt(cuit)}."
        return out
    pid = p2.at[i[0], "id"] if len(i) else quien
    nuevas = leido["filas"].copy()
    if nuevas.empty:
        out["error"] = "El archivo no tiene comprobantes."
        return out
    nuevas["id"] = [f"{pid}:{x}" for x in nuevas["id"]]
    nuevas["profesional"] = quien
    actual = normalizar_arca(raw)
    ya = set(actual["id"])
    sello = datetime.now().strftime("%Y-%m-%d %H:%M")
    nuevas["importado_el"] = [actual.set_index("id").at[k, "importado_el"] if k in ya else sello for k in nuevas["id"]]
    nuevas["importado_por"] = [actual.set_index("id").at[k, "importado_por"] if k in ya else usuario for k in nuevas["id"]]
    out["nuevas"] = int((~nuevas["id"].isin(ya)).sum())
    out["iguales"] = int(nuevas["id"].isin(ya).sum())
    resto = actual[~actual["id"].isin(set(nuevas["id"]))]
    out["arca"] = fm.normalizar(pd.concat([resto, nuevas], ignore_index=True), fm.TABLA_ARCA)
    out["profesional"] = quien
    return out


AUTOMATICOS = ("OSPE", "OSDE")  # pasan solos de ARCA a Facturas (Swiss lo carga Ramiro)
_ACENTOS = str.maketrans("ÁÉÍÓÚÜÑ", "AEIOUUN")


def canal_de(receptor: str, doc: Any = "", mapa: dict[str, str] | None = None) -> str:
    """Canal de una factura emitida, por el receptor: lo que Ramiro asignó a ese CUIT (``fm_receptores``) o, si
    no, por el nombre (OSDE = Organización de Servicios Directos Empresarios; OSPE = Obra Social de Petroleros;
    CMS = Círculo Médico, que ya viene de la planilla del CMS y no se pasa)."""
    d = _digitos(doc)
    if mapa and d and mapa.get(d):
        return mapa[d]
    r = _txt(receptor).upper().translate(_ACENTOS)
    palabras = set(re.findall(r"[A-Z0-9]+", r.replace(".", "")))
    if "OSDE" in palabras or "SERVICIOS DIRECTOS EMPRESARIOS" in r:
        return "OSDE"
    if "OSPE" in palabras or "PETROLER" in r:
        return "OSPE"
    if "SWISS" in palabras:
        return fm.SWISS
    if "CIRCULO MEDICO" in r or "CMS" in palabras:
        return fm.CMS
    return "Facturación propia"


def mapa_receptores(raw: pd.DataFrame | None) -> dict[str, str]:
    x = fm.normalizar(raw, fm.TABLA_RECEPTORES)
    return {_digitos(d): c for d, c in zip(x["doc"], x["canal"]) if _digitos(d) and c}


def _clave_num(numero: Any) -> tuple[int, int]:
    return arca.numero_partes(numero)


def emitidas_sin_cargar(a: pd.DataFrame, fac: pd.DataFrame) -> pd.DataFrame:
    """Emitidas de ARCA (en pesos) que todavía no están en Facturas (por arca_id o por número)."""
    em = a[(a["sentido"] == arca.EMITIDA) & (a["moneda"] == "ARS")]
    if em.empty:
        return em
    cargadas_id = set(fac["arca_id"]) - {""}
    nums = {(p, _clave_num(n)) for p, n in zip(fac["profesional"], fac["numero"]) if _txt(n)}
    falta = [(i not in cargadas_id) and ((p, (pv, nro)) not in nums) and ((p, (0, nro)) not in nums)
             for i, p, pv, nro in zip(em["id"], em["profesional"], em["_pv"], em["_nro"])]
    return em[pd.Series(falta, index=em.index)]


def pasar_emitidas(fac_raw: pd.DataFrame | None, a: pd.DataFrame, prof: pd.DataFrame, ids: list[str] | None = None,
                   *, canales: tuple[str, ...] | list[str] | None = None, mapa: dict[str, str] | None = None
                   ) -> tuple[pd.DataFrame, int]:
    """Las emitidas de ARCA que faltan pasan a Facturas (las notas de crédito, en negativo). Las del CMS no (ya
    vienen de su planilla); con ``canales``, sólo esos."""
    x = fm.normalizar(fac_raw, fm.TABLA_FACTURAS)
    fac = fm.preparar_facturas(x, prof)
    falta = emitidas_sin_cargar(a, fac)
    if ids is not None:
        falta = falta[falta["id"].isin(ids)]
    filas = []
    for _, r in falta.iterrows():
        canal = canal_de(r["contraparte"], r["doc_numero"], mapa)
        if canal == fm.CMS or (canales is not None and canal not in canales):
            continue
        fila = {c: "" for c in fm.COL_FACTURAS}
        fe = r["_fecha"].strftime("%Y-%m-%d") if pd.notna(r["_fecha"]) else ""
        fila.update({"id": fm.nuevo_id("FM"), "profesional": r["profesional"], "canal": canal,
                     "periodo": fe[:7], "fecha": fe, "numero": f"{int(r['_pv']):05d}-{int(r['_nro']):08d}",
                     "detalle": r["tipo"], "importe": f"{float(r['_total']):.2f}",
                     "porcentaje": f"{fm.porcentaje_de(prof, r['profesional']):g}", "estado": fm.ESTADOS[0],
                     "arca_id": r["id"], "receptor": r["contraparte"],
                     "creado_en": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
        filas.append(fila)
    if not filas:
        return x, 0
    return pd.concat([x, pd.DataFrame(filas)], ignore_index=True), len(filas)


HISTORICA = "Cobrada (histórico de ARCA)"


def cobradas_historicas(raw: pd.DataFrame | None) -> tuple[pd.DataFrame, int]:
    """Lo que ARCA trae de OSPE / OSDE no dice si se cobró. Una factura que se vinculó cuando ya tenía más de
    ``ATRASO_DIAS`` días (el histórico que se sube de una vez) se toma como cobrada, sin fecha de cobro; lo
    reciente queda pendiente y se marca a mano. Si alguna no la pagaron: «Reclamar»."""
    x = fm.normalizar(raw, fm.TABLA_FACTURAS)
    f = pd.to_datetime(x["fecha"], errors="coerce")
    c = pd.to_datetime(x["creado_en"].str[:10], errors="coerce")
    sel = ((x["arca_id"] != "") & x["canal"].isin(AUTOMATICOS) & x["estado"].str.lower().str.startswith("pendiente")
           & f.notna() & c.notna() & ((c - f).dt.days >= fm.ATRASO_DIAS) & ~x["observaciones"].str.contains("histórico"))
    if sel.any():
        x.loc[sel, "estado"] = "Cobrada"
        x.loc[sel, "fecha_cobro"] = ""
        x.loc[sel, "observaciones"] = [(o + " · " if o else "") + HISTORICA for o in x.loc[sel, "observaciones"]]
    return x, int(sel.sum())


def vincular_automatico(almacen: Any, prof: pd.DataFrame) -> tuple[pd.DataFrame | None, int]:
    """Pasa solas a Facturas las emitidas en ARCA a OSPE y OSDE que todavía no están (de cualquier
    profesional: también las de la Dra. Soler cuando se suban); el histórico queda cobrado
    (``cobradas_historicas``). → (pestaña nueva, facturas nuevas o corregidas)."""
    a = preparar_arca(almacen.leer(fm.TABLA_ARCA))
    if a.empty:
        return None, 0
    nuevo, n = pasar_emitidas(almacen.leer(fm.TABLA_FACTURAS), a, prof, canales=AUTOMATICOS,
                              mapa=mapa_receptores(almacen.leer(fm.TABLA_RECEPTORES)))
    nuevo, h = cobradas_historicas(nuevo)
    return nuevo, n + h


def receptores(a: pd.DataFrame, mapa: dict[str, str]) -> pd.DataFrame:
    """Receptores de las emitidas, con el canal que se les asigna y cómo se decidió."""
    em = a[a["sentido"] == arca.EMITIDA]
    if em.empty:
        return pd.DataFrame()
    g = em.groupby("doc_numero").agg(Receptor=("contraparte", "last"), Facturas=("id", "count"),
                                     Total=("_total", "sum")).reset_index()
    g["Canal"] = [canal_de(r, d, mapa) for r, d in zip(g["Receptor"], g["doc_numero"])]
    g["Asignado"] = [bool(mapa.get(_digitos(d))) for d in g["doc_numero"]]
    return g.sort_values("Total", ascending=False).reset_index(drop=True)


def cargadas_sin_arca(a: pd.DataFrame, fac: pd.DataFrame) -> pd.DataFrame:
    """Facturas cargadas a mano (no CMS) que no aparecen en ARCA, dentro del período que ya se trajo de ARCA."""
    em = a[a["sentido"] == arca.EMITIDA]
    f = fac[(fac["canal"] != fm.CMS) & ~fac["_anulada"] & (fac["arca_id"] == "")]
    if em.empty or f.empty:
        return f.iloc[0:0]
    filas = []
    for p, g in f.groupby("profesional"):
        e = em[em["profesional"] == p]
        if e.empty:
            continue
        desde, hasta = e["_fecha"].min(), e["_fecha"].max()
        claves = {(pv, nro) for pv, nro in zip(e["_pv"], e["_nro"])}
        nros = set(e["_nro"])
        for i, r in g.iterrows():
            if pd.isna(r["_fecha"]) or not (desde <= r["_fecha"] <= hasta):
                continue
            pv, nro = _clave_num(r["numero"])
            if not nro or ((pv, nro) not in claves and not (pv == 0 and nro in nros)):
                filas.append(i)
    return f.loc[filas]


def totales_anuales(fac: pd.DataFrame, a: pd.DataFrame, nombres: list[str]) -> pd.DataFrame:
    """Por profesional y año: facturado (incluye CMS), emitido y recibido en ARCA."""
    filas = []
    anios = sorted({str(y) for y in fac["_fecha"].dt.year.dropna().astype(int)}
                   | {str(y) for y in (a["_fecha"].dt.year.dropna().astype(int) if len(a) else [])}, reverse=True)
    for n in nombres:
        for y in anios:
            f = fac[(fac["profesional"] == n) & (fac["_fecha"].dt.year == int(y))]
            e = a[(a["profesional"] == n) & (a["_fecha"].dt.year == int(y)) & (a["moneda"] == "ARS")] if len(a) else a
            fila = {"Profesional": n, "Año": y, "Facturado (incluye CMS)": float(f["_facturado"].sum()),
                    "CMS": float(f.loc[f["canal"] == fm.CMS, "_facturado"].sum()),
                    "Emitido en ARCA": float(e.loc[e["sentido"] == arca.EMITIDA, "_total"].sum()) if len(e) else 0.0,
                    "Recibido en ARCA": float(e.loc[e["sentido"] == arca.RECIBIDA, "_total"].sum()) if len(e) else 0.0,
                    "Honorarios facturador": float(f["_honorarios"].sum())}
            if any(v for k, v in fila.items() if k not in ("Profesional", "Año")):
                filas.append(fila)
    return pd.DataFrame(filas)


def ultimos_12(fac: pd.DataFrame, a: pd.DataFrame, nombre: str, hoy: date) -> dict[str, float]:
    desde = pd.Timestamp(hoy) - pd.DateOffset(months=12)
    f = fac[(fac["profesional"] == nombre) & (fac["_fecha"] > desde)]
    e = a[(a["profesional"] == nombre) & (a["_fecha"] > desde) & (a["sentido"] == arca.EMITIDA) & (a["moneda"] == "ARS")] \
        if len(a) else a
    return {"facturado": float(f["_facturado"].sum()), "emitido": float(e["_total"].sum()) if len(e) else 0.0}


# ---------------------------------------------------------------------------
# Cobranzas y documentos
# ---------------------------------------------------------------------------
def pendientes(fac: pd.DataFrame, hoy: date) -> pd.DataFrame:
    x = fac[~fac["_anulada"] & ~fac["_cobrada"] & (fac["_facturado"] != 0)].copy()
    x["_dias"] = (pd.Timestamp(hoy) - x["_fecha"]).dt.days
    x["_tramo"] = x["_dias"].map(lambda d: next((t for a_, b_, t in TRAMOS if pd.notna(d) and a_ <= d <= b_), "Sin fecha"))
    x["_pagador"] = [o if c == fm.CMS and o else (r or c) for c, o, r in zip(x["canal"], x["obra_social"], x["receptor"])]
    return x


def antiguedad(p: pd.DataFrame) -> pd.DataFrame:
    if p.empty:
        return pd.DataFrame()
    t = p.pivot_table(index="profesional", columns="_tramo", values="_facturado", aggfunc="sum", fill_value=0.0)
    cols = [t_ for _, _, t_ in TRAMOS if t_ in t.columns] + [c for c in t.columns if c not in {x[2] for x in TRAMOS}]
    t = t[cols]
    t["Total"] = t.sum(axis=1)
    return t.reset_index().rename(columns={"profesional": "Profesional"})


def marcar_cobradas(fac_raw: pd.DataFrame | None, ids: list[str], fecha_cobro: Any) -> tuple[pd.DataFrame, int]:
    x = fm.normalizar(fac_raw, fm.TABLA_FACTURAS)
    sel = x["id"].isin(ids) & ~x["estado"].str.lower().str.startswith("anul")
    x.loc[sel, "estado"] = "Cobrada"
    x.loc[sel, "fecha_cobro"] = fm._fecha_iso(fecha_cobro) or date.today().strftime("%Y-%m-%d")
    return x, int(sel.sum())


def documentos_faltantes(fac: pd.DataFrame, adj: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Facturas sin el PDF de la factura y liquidaciones de CMS sin escaneo."""
    con_factura = set(adj.loc[adj["tipo_doc"] == FACTURA, "ref_id"])
    con_escaneo = set(adj.loc[adj["ref_tipo"] == REF_CMS, "ref_id"])
    f = fac[(fac["canal"] != fm.CMS) & ~fac["_anulada"] & ~fac["id"].isin(con_factura)]
    c = fac[(fac["canal"] == fm.CMS) & ~fac["_anulada"]]
    liq = pd.DataFrame()
    if len(c):
        g = c.assign(_os=c["obra_social"].where(c["obra_social"] != "", "SIN OBRA SOCIAL")).groupby(
            ["profesional", "_os", "_periodo"]).agg(Importe=("_facturado", "sum"), Renglones=("id", "count")).reset_index()
        g["_clave"] = [clave_cms(p, o, m) for p, o, m in zip(g["profesional"], g["_os"], g["_periodo"])]
        liq = g[~g["_clave"].isin(con_escaneo)].rename(columns={"profesional": "Profesional", "_os": "Obra social",
                                                                  "_periodo": "Mes"})
    return {"facturas": f, "cms": liq}


# ---------------------------------------------------------------------------
# Liquidación en PDF
# ---------------------------------------------------------------------------
def liquidacion_pdf(fac: pd.DataFrame, pag: pd.DataFrame, profesional: str, mes: str = "", logo: Any = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    f = fm.filtrar(fac, profesional=profesional, mes=mes)
    p = fm.filtrar(pag, profesional=profesional, mes=mes)
    f = f[~f["_anulada"]].sort_values("_fecha")
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    ancho, alto = A4
    m = 14 * mm
    c.setTitle(f"Liquidación {profesional} {mes or 'total'}")

    def encabezado() -> float:
        if logo is not None:
            try:
                from reportlab.lib.utils import ImageReader

                img = ImageReader(str(logo))
                iw, ih = img.getSize()
                h = 15 * mm
                c.drawImage(img, ancho - m - h * iw / ih, alto - m - h, h * iw / ih, h, mask="auto")
            except Exception:
                pass
        c.setFillColor(colors.HexColor("#8C2853"))
        c.setFont("Helvetica-Bold", 15)
        c.drawString(m, alto - m - 7 * mm, "LIQUIDACIÓN DE HONORARIOS DE FACTURACIÓN")
        c.setFillColor(colors.HexColor("#4A3F45"))
        c.setFont("Helvetica", 10)
        c.drawString(m, alto - m - 13 * mm, f"{profesional} · {nombre_mes_es(mes) if mes else 'todo el período'} · "
                                            f"emitida el {date.today():%d/%m/%Y}")
        return alto - m - 24 * mm

    y = encabezado()
    cols = [m, m + 22 * mm, m + 52 * mm, m + 82 * mm, m + 128 * mm, m + 150 * mm]
    tit = ["Fecha", "Canal", "N° / código", "Detalle / obra social", "Importe", "Honorarios"]
    c.setFont("Helvetica-Bold", 8.5)
    for xx, t in zip(cols, tit):
        c.drawString(xx, y, t)
    y -= 5 * mm
    c.setFont("Helvetica", 8.5)
    for _, r in f.iterrows():
        if y < 30 * mm:
            c.showPage()
            y = encabezado()
            c.setFont("Helvetica", 8.5)
        det = r["obra_social"] if r["canal"] == fm.CMS else (r["receptor"] or r["detalle"])
        num = r["codigo"] if r["canal"] == fm.CMS else r["numero"]
        vals = [r["_fecha"].strftime("%d/%m/%Y") if pd.notna(r["_fecha"]) else "", r["canal"][:16], str(num)[:18],
                str(det)[:24]]
        for xx, v in zip(cols, vals):
            c.drawString(xx, y, v)
        c.drawRightString(cols[4] + 20 * mm, y, fm.pesos(r["_facturado"]))
        c.drawRightString(cols[5] + 30 * mm, y, fm.pesos(r["_honorarios"]) + (f" ({r['_pct']:g}%)" if r["_pct"] else " (0%)"))
        y -= 5 * mm
    hon, pagado = float(f["_honorarios"].sum()), float(p["_importe"].sum())
    y -= 4 * mm
    c.setFont("Helvetica-Bold", 10)
    for t, v in (("Total facturado", float(f["_facturado"].sum())), ("Honorarios del facturador", hon),
                 ("Pagos recibidos", pagado), ("Saldo", hon - pagado)):
        c.drawString(cols[3], y, t)
        c.drawRightString(cols[5] + 30 * mm, y, fm.pesos(v))
        y -= 6 * mm
    c.save()
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
def _usuario(st: Any) -> str:
    try:
        return str((st.session_state.get("vitae_auth_user") or {}).get("usuario", ""))
    except Exception:
        return ""


def _guardar(st: Any, almacen: Any, pestanas: list[tuple[str, pd.DataFrame | None]], ok: str) -> None:
    try:
        for t, df in pestanas:
            if df is not None:
                almacen.guardar(t, df)
    except Exception as exc:
        st.error(f"No se pudo guardar ({type(exc).__name__}).")
        return
    st.session_state["fm_aviso"] = ok
    st.rerun()


def kpis(st: Any, fac: pd.DataFrame, pag: pd.DataFrame, hoy: date, hon_vmr: pd.DataFrame | None = None) -> None:
    anio = fac[fac["_fecha"].dt.year == hoy.year]
    mes = fac[fac["_periodo"] == hoy.strftime("%Y-%m")]
    pend = fac[~fac["_anulada"] & ~fac["_cobrada"]]
    saldo = float(fac["_honorarios"].sum()) - float(pag["_importe"].sum())
    items = [(f"Facturado {hoy.year}", fm.pesos(anio["_facturado"].sum()), f"{len(anio[~anio['_anulada']])} registros"),
             (f"Facturado {nombre_mes_es(hoy.strftime('%Y-%m'))}", fm.pesos(mes["_facturado"].sum()), ""),
             ("Pendiente de cobro", fm.pesos(pend["_facturado"].sum()), f"{len(pend)} sin cobrar"),
             ("Saldo de honorarios", fm.pesos(saldo), "a cobrar a los profesionales")]
    if hon_vmr is not None and len(hon_vmr):
        from vitae.modulos import honorarios as hn

        k = hn.resumen(hon_vmr)
        items.append(("Honorarios VMR pendientes", fm.pesos(k["saldo"]),
                      f"a liquidar {fm.pesos(k['a_liquidar'])}" if k["a_liquidar"] else "VMR ya cobró"))
    try:
        from vitae.core.ui import tarjetas_kpi

        tarjetas_kpi([(a, b, c_, "#8C2853") for a, b, c_ in items])
    except Exception:
        for col, (a, b, c_) in zip(st.columns(len(items)), items):
            col.metric(a, b, c_)


_CSS_FICHA = """<style>
.fm-ficha{background:#fff;border:1px solid var(--vitae-line,#E8E1E4);border-radius:14px;padding:18px 20px;margin:6px 0 14px}
.fm-ficha-top{display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:4px 16px;margin-bottom:12px}
.fm-ficha-nombre{font-size:1.15rem;font-weight:700;color:var(--vitae-navy,#2B2026)}
.fm-ficha-sub{font-size:.82rem;color:var(--vitae-muted,#7A6D73)}
.fm-nums{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin-bottom:14px}
.fm-num{background:#FBF8F9;border-radius:10px;padding:10px 12px}
.fm-num span{display:block;font-size:.76rem;color:var(--vitae-muted,#7A6D73);margin-bottom:2px}
.fm-num b{font-size:1.12rem;font-weight:650;color:var(--vitae-navy,#2B2026);white-space:nowrap;font-variant-numeric:tabular-nums}
.fm-num.saldo{background:#F6E9EF}.fm-num.saldo b{color:#8C2853}
.fm-canal{display:grid;grid-template-columns:150px 1fr 150px 52px;align-items:center;gap:10px;font-size:.86rem;padding:3px 0}
.fm-canal .barra{height:8px;border-radius:6px;background:#F1E8EC;overflow:hidden}
.fm-canal .barra i{display:block;height:100%;background:#8C2853;border-radius:6px}
.fm-canal .monto{text-align:right;font-variant-numeric:tabular-nums;color:var(--vitae-navy,#2B2026)}
.fm-canal .pct{text-align:right;color:var(--vitae-muted,#7A6D73);font-size:.8rem}
.fm-vmr{border-top:1px solid var(--vitae-line,#E8E1E4);margin-top:12px;padding-top:12px}
.fm-vmr .fm-nums{margin-bottom:0}
.fm-vmr-t{font-size:.86rem;font-weight:650;color:var(--vitae-navy,#2B2026);margin-bottom:8px}
@media (max-width:640px){.fm-canal{grid-template-columns:90px 1fr 110px}.fm-canal .pct{display:none}}
</style>"""
_COLORES = ["#8C2853", "#6E9C3A", "#C7798F", "#4A3F45", "#B9A9B1"]


def _e(t: Any) -> str:
    import html

    return html.escape(str(t))


def ficha_html(fila: pd.Series, *, sub: str, vmr: dict[str, float] | None = None) -> str:
    """Tarjeta de un profesional: facturado, honorarios, pagado, saldo y lo facturado por canal (sólo lo que tiene);
    con ``vmr``, también sus honorarios de Prácticas VMR (20 %)."""
    nums = [("Facturado", fila["Facturado"], ""), ("Honorarios del facturador", fila["Honorarios facturador"], ""),
            ("Pagado", fila["Pagado"], ""), ("Saldo a cobrar", fila["Saldo"], " saldo")]
    total = float(fila["Facturado"]) or 0.0
    canales = [(c, float(fila.get(c, 0.0) or 0.0)) for c in fm.CANALES + ["Otros"] if c in fila.index]
    canales = [(c, v) for c, v in canales if v]
    if len(canales) < 2:
        canales = []  # un solo canal: la barra no dice nada
    filas_canal = "".join(
        f'<div class="fm-canal"><span>{_e(c)}</span><div class="barra"><i style="width:{max(0.0, min(100.0, v / total * 100)) if total else 0:.1f}%"></i></div>'
        f'<span class="monto">{_e(fm.pesos(v))}</span><span class="pct">{_e(fm._porcentaje_txt(v / total * 100) if total else "")}</span></div>'
        for c, v in sorted(canales, key=lambda x: -x[1]))
    return (f'<div class="fm-ficha"><div class="fm-ficha-top"><div class="fm-ficha-nombre">{_e(fila["Profesional"])}</div>'
            f'<div class="fm-ficha-sub">{_e(sub)}</div></div><div class="fm-nums">'
            + "".join(f'<div class="fm-num{cl}"><span>{_e(t)}</span><b>{_e(fm.pesos(v))}</b></div>' for t, v, cl in nums)
            + f"</div>{filas_canal}{_bloque_vmr(vmr)}</div>")


def _bloque_vmr(vmr: dict[str, float] | None) -> str:
    if not vmr:
        return ""
    from vitae.modulos import honorarios as hn

    nums = [("Facturado por VMR", vmr["facturado"], ""), ("A cobrarle a VMR", vmr["saldo"], " saldo"),
            ("A liquidar cuando VMR cobre", vmr["a_liquidar"], ""), ("Honorarios VMR pagados", vmr["pagado"], "")]
    return (f'<div class="fm-vmr"><div class="fm-vmr-t">Honorarios médicos VMR · {hn.PORCENTAJE:g} % de sus prácticas</div>'
            '<div class="fm-nums">' + "".join(f'<div class="fm-num{cl}"><span>{_e(t)}</span><b>{_e(fm.pesos(v))}</b></div>'
                                              for t, v, cl in nums) + "</div></div>")


def render_resumen(st: Any, almacen: Any, fac: pd.DataFrame, pag: pd.DataFrame, prof: pd.DataFrame,
                   nombres: list[str], hoy: date, hon_vmr: pd.DataFrame | None = None) -> None:
    a = preparar_arca(almacen.leer(fm.TABLA_ARCA))
    anio, mes = fm._filtro_periodo(st, fac, pag, "fm_res")
    f, p = fm.filtrar(fac, anio=anio, mes=mes), fm.filtrar(pag, anio=anio, mes=mes)
    r = fm.resumen(f, p, nombres)
    r = r[(r["Facturado"] != 0) | (r["Pagado"] != 0) | (r["Honorarios facturador"] != 0)] if len(r) else r
    vmr = None
    if hon_vmr is not None and len(hon_vmr):
        from vitae.modulos import honorarios as hn

        h = hon_vmr
        if anio:
            h = h[h["_mes"].str[:4] == str(anio)]
        if mes:
            h = h[h["_mes"] == mes]
        if len(h):
            k = hn.resumen(h)
            vmr = {"facturado": k["facturado"], "saldo": k["saldo"], "a_liquidar": k["a_liquidar"], "pagado": k["pagado"]}
    if r.empty and vmr and len(nombres) == 1:
        r = pd.DataFrame([{"Profesional": nombres[0], "Facturas": 0, "Facturado": 0.0, "Pendiente de cobro": 0.0,
                           "Honorarios facturador": 0.0, "Pagado": 0.0, "Saldo": 0.0}])
    if r.empty:
        st.info("No hay facturas ni pagos en ese período.")
        return
    if len(r) > 1:
        fm._tarjetas(st, [("Facturado", fm.pesos(r["Facturado"].sum()), f"{int(r['Facturas'].sum())} registros"),
                          ("Honorarios del facturador", fm.pesos(r["Honorarios facturador"].sum()), ""),
                          ("Pagado", fm.pesos(r["Pagado"].sum()), ""),
                          ("Saldo a cobrar", fm.pesos(r["Saldo"].sum()), "")])
    st.markdown(_CSS_FICHA, unsafe_allow_html=True)
    for _, fila in r.iterrows():
        n = fila["Profesional"]
        u = ultimos_12(fac, a, n, hoy)
        desde = fm.desde_de(prof, n)
        partes = [f"{int(fila['Facturas'])} registros", f"últimos 12 meses {fm.pesos(u['facturado'])}"]
        if fila["Pendiente de cobro"]:
            partes.append(f"sin cobrar {fm.pesos(fila['Pendiente de cobro'])}")
        if pd.notna(desde):
            partes.append(f"% desde {desde:%d/%m/%Y}")
        st.markdown(ficha_html(fila, sub=" · ".join(partes), vmr=vmr if len(r) == 1 else None), unsafe_allow_html=True)
    con_datos = list(r["Profesional"])
    try:
        import plotly.graph_objects as go

        g = fac[~fac["_anulada"] & (fac["_periodo"] != "") & fac["profesional"].isin(con_datos)]
        if len(g):
            meses = sorted(g["_periodo"].unique())[-12:]
            fig = go.Figure([go.Bar(name=n, x=[nombre_mes_es(m_) for m_ in meses], marker_color=_COLORES[i % len(_COLORES)],
                                    y=[float(g[(g["profesional"] == n) & (g["_periodo"] == m_)]["_facturado"].sum())
                                       for m_ in meses]) for i, n in enumerate(con_datos)])
            fig.update_layout(barmode="group", height=300, margin=dict(l=10, r=10, t=30, b=10),
                              title=dict(text="Facturado por mes", font=dict(size=14)), showlegend=len(con_datos) > 1,
                              legend=dict(orientation="h", y=1.15), separators=",.", plot_bgcolor="rgba(0,0,0,0)",
                              yaxis=dict(gridcolor="#EFE8EB", tickprefix="$ "))
            st.plotly_chart(fig, use_container_width=True)
    except Exception:
        pass
    t = totales_anuales(fac, a, con_datos)
    if len(t):
        if "CMS" in t.columns and (t["CMS"] - t["Facturado (incluye CMS)"]).abs().max() < 0.01:
            t = t.drop(columns=["CMS"]).rename(columns={"Facturado (incluye CMS)": "Facturado"})
        plata = [c for c in t.columns if c not in ("Profesional", "Año") and float(t[c].abs().sum())]
        t = t[["Profesional", "Año"] + plata]
        if len(con_datos) == 1:
            t = t.drop(columns=["Profesional"])
        st.markdown("##### Por año")
        fm._tabla_pesos(st, t, plata)


def _panel_archivos(st: Any, almacen: Any, *, ref_tipo: str, ref_id: str, profesional: str, tipos: list[str],
                    key: str) -> None:
    adj = adjuntos(almacen.leer(fm.TABLA_ADJUNTOS))
    mios = adj[adj["ref_id"] == ref_id]
    for _, r in mios.iterrows():
        c1, c2, c3 = st.columns([4, 1.2, 1])
        c1.markdown(f"📎 **{r['tipo_doc']}** · {r['nombre']} · {int(float(r['tamano'] or 0)) // 1024} KB")
        try:
            c2.download_button("Abrir", data=leer_adjunto(almacen, r), file_name=r["nombre"], mime=r["mime"] or None,
                               key=f"{key}_dl_{r['id']}", on_click="ignore", use_container_width=True)
        except Exception as exc:
            c2.caption(f"No se pudo leer ({type(exc).__name__})")
        if c3.button("Quitar", key=f"{key}_rm_{r['id']}", use_container_width=True):
            nuevo, err = borrar_adjunto(almacen, r["id"])
            if err:
                st.error(err)
            else:
                _guardar(st, almacen, [(fm.TABLA_ADJUNTOS, nuevo)], "Archivo quitado.")
    c1, c2 = st.columns([1, 2])
    tipo = c1.selectbox("Qué es", tipos, key=f"{key}_tipo")
    subido = c2.file_uploader("Archivo (PDF o imagen)", type=["pdf", "png", "jpg", "jpeg"], key=f"{key}_up")
    if subido is not None and st.button("Adjuntar", type="primary", icon=":material/attach_file:", key=f"{key}_ok"):
        nuevo, err = subir_adjunto(almacen, ref_tipo=ref_tipo, ref_id=ref_id, profesional=profesional, tipo_doc=tipo,
                                   nombre=getattr(subido, "name", "archivo.pdf"), contenido=subido.getvalue(),
                                   usuario=_usuario(st))
        if err:
            st.error(err)
        else:
            _guardar(st, almacen, [(fm.TABLA_ADJUNTOS, nuevo)], f"{tipo} adjuntado.")


def adjuntos_facturas(st: Any, almacen: Any, fac: pd.DataFrame) -> None:
    x = fac[~fac["_anulada"]].sort_values("_fecha", ascending=False)
    if x.empty:
        return
    adj = adjuntos(almacen.leer(fm.TABLA_ADJUNTOS))
    cuenta = adj.groupby("ref_id").size()
    with st.expander("Archivos de una factura (PDF de la factura, escaneos)", icon=":material/attach_file:"):
        etiqueta = {i: f"{f:%d/%m/%Y} · {p} · {c} · {n or 's/n'} · {fm.pesos(v)}" + (f" · 📎{cuenta.get(i, 0)}" if cuenta.get(i, 0) else "")
                    if pd.notna(f) else f"{p} · {c} · {n}" for i, f, p, c, n, v in
                    zip(x["id"], x["_fecha"], x["profesional"], x["canal"], x["numero"], x["_facturado"])}
        fid = st.selectbox("Factura", list(etiqueta), format_func=etiqueta.get, key="fm_adj_fac")
        r = x.set_index("id").loc[fid]
        _panel_archivos(st, almacen, ref_tipo=REF_FACTURA, ref_id=fid, profesional=r["profesional"],
                        tipos=[FACTURA, ESCANEO, COMPROBANTE, OTRO], key=f"fm_adj_{fid}")


def adjuntos_cms(st: Any, almacen: Any, fac: pd.DataFrame) -> None:
    c = fac[(fac["canal"] == fm.CMS) & ~fac["_anulada"] & (fac["_periodo"] != "")]
    if c.empty:
        return
    g = c.assign(_os=c["obra_social"].where(c["obra_social"] != "", "SIN OBRA SOCIAL")).groupby(
        ["profesional", "_os", "_periodo"])["_facturado"].sum().reset_index().sort_values("_periodo", ascending=False)
    adj = adjuntos(almacen.leer(fm.TABLA_ADJUNTOS))
    cuenta = adj.groupby("ref_id").size()
    with st.expander("Escaneo de una liquidación de CMS", icon=":material/document_scanner:"):
        claves = {clave_cms(p, o, m): f"{nombre_mes_es(m)} · {p} · {o} · {fm.pesos(v)}"
                  + (f" · 📎{cuenta.get(clave_cms(p, o, m), 0)}" if cuenta.get(clave_cms(p, o, m), 0) else "")
                  for p, o, m, v in zip(g["profesional"], g["_os"], g["_periodo"], g["_facturado"])}
        k = st.selectbox("Liquidación", list(claves), format_func=claves.get, key="fm_adj_cms")
        _panel_archivos(st, almacen, ref_tipo=REF_CMS, ref_id=k, profesional=k.split("|")[0],
                        tipos=[ESCANEO, COMPROBANTE, OTRO], key=f"fm_adjc_{abs(hash(k)) % 10**8}")


def _render_receptores(st: Any, almacen: Any, a: pd.DataFrame, mapa: dict[str, str]) -> None:
    r = receptores(a, mapa)
    if r.empty:
        return
    with st.expander(f"A quién le facturaron ({len(r)} receptores) · canal de cada uno", icon=":material/alt_route:"):
        opciones = ["OSPE", "OSDE", fm.SWISS, "Facturación propia", fm.CMS]
        v = pd.DataFrame({"doc": r["doc_numero"], "Receptor": r["Receptor"], "CUIT / Doc.": r["doc_numero"].map(arca.cuit_fmt),
                          "Facturas": r["Facturas"], "Total": r["Total"], "Canal": r["Canal"]})
        e = st.data_editor(v, hide_index=True, use_container_width=True, key="fm_arca_receptores",
                           column_order=["Receptor", "CUIT / Doc.", "Facturas", "Total", "Canal"],
                           disabled=["Receptor", "CUIT / Doc.", "Facturas", "Total"],
                           column_config={"Total": st.column_config.NumberColumn("Total", format="localized"),
                                          "Canal": st.column_config.SelectboxColumn("Canal", options=opciones, required=True)})
        if st.button("Guardar canales", key="fm_arca_receptores_ok"):
            x = fm.normalizar(almacen.leer(fm.TABLA_RECEPTORES), fm.TABLA_RECEPTORES)
            pos = {_digitos(d): k for k, d in enumerate(x["doc"])}
            filas = []
            for _, fila in e.iterrows():
                d = _digitos(fila["doc"])
                por_nombre = canal_de(fila["Receptor"])
                if not d:
                    continue
                if d in pos:
                    x.at[pos[d], "canal"] = fila["Canal"]
                    x.at[pos[d], "nombre"] = fila["Receptor"]
                elif fila["Canal"] != por_nombre:
                    filas.append({"id": fm.nuevo_id("RC"), "doc": d, "nombre": fila["Receptor"], "canal": fila["Canal"]})
            x = pd.concat([x, pd.DataFrame(filas)], ignore_index=True) if filas else x
            _guardar(st, almacen, [(fm.TABLA_RECEPTORES, x)], "Canales de los receptores guardados.")


def render_arca(st: Any, almacen: Any, fac: pd.DataFrame, prof: pd.DataFrame, nombres: list[str], hoy: date) -> None:
    a = preparar_arca(almacen.leer(fm.TABLA_ARCA))
    a = a[a["profesional"].isin(nombres)] if len(a) and nombres else a
    vista = st.segmented_control("Ver", ["Emitidas", "Recibidas", "Control", "Importar"], default="Emitidas",
                                 key="fm_arca_vista", label_visibility="collapsed") or "Emitidas"
    if vista == "Importar":
        c1, c2 = st.columns([1, 2])
        elegido = fm.elegir(c1, "Profesional", nombres, key="fm_arca_prof")
        archivos_ = c2.file_uploader("Mis Comprobantes (emitidos o recibidos)", type=["xlsx", "xls", "csv"],
                                     accept_multiple_files=True, key="fm_arca_up")
        if not archivos_:
            return
        raw, p2, total_n, total_i, errores = almacen.leer(fm.TABLA_ARCA), None, 0, 0, []
        for f in archivos_:
            leido = arca.leer_mis_comprobantes(getattr(f, "name", "archivo"), f.getvalue())
            if not leido.get("error") and not leido.get("sentido"):
                leido["error"] = "No dice si son emitidos o recibidos (subí el archivo tal como lo baja ARCA)."
            res = importar_arca(raw, p2 if p2 is not None else prof, leido, elegido, usuario=_usuario(st))
            if res["error"]:
                errores.append(f"«{getattr(f, 'name', '')}»: {res['error']}")
                continue
            raw, total_n, total_i = res["arca"], total_n + res["nuevas"], total_i + res["iguales"]
            if res["prof"] is not None:
                p2 = res["prof"]
            st.caption(f"«{getattr(f, 'name', '')}»: {len(leido['filas'])} {leido['sentido'].lower()}s de {res['profesional']}")
        for e in errores:
            st.error(e)
        if total_n + total_i == 0:
            return
        st.markdown(f"**{total_n} comprobantes nuevos**, {total_i} ya estaban.")
        if st.button("Guardar", type="primary", key="fm_arca_guardar"):
            _guardar(st, almacen, [(fm.TABLA_ARCA, raw), (fm.TABLA_PROFESIONALES, p2)],
                     f"Guardado: {total_n} comprobantes nuevos.")
        return
    if a.empty:
        st.info("Todavía no hay comprobantes de ARCA. Subí el Excel de Mis Comprobantes de cada profesional en «Importar».")
        return
    mapa = mapa_receptores(almacen.leer(fm.TABLA_RECEPTORES))
    if vista == "Control":
        _render_receptores(st, almacen, a, mapa)
        falta = emitidas_sin_cargar(a, fac)
        falta = falta[falta.apply(lambda r: canal_de(r["contraparte"], r["doc_numero"], mapa) != fm.CMS, axis=1)] \
            if len(falta) else falta
        if len(falta):
            st.warning(f"{len(falta)} factura(s) emitida(s) en ARCA que no están en «Facturas».")
            st.dataframe(pd.DataFrame({"Profesional": falta["profesional"], "Fecha": falta["_fecha"].dt.strftime("%d/%m/%Y"),
                                       "Comprobante": falta["_comprobante"], "Receptor": falta["contraparte"],
                                       "Canal": [canal_de(c, d, mapa) for c, d in zip(falta["contraparte"], falta["doc_numero"])],
                                       "Total": falta["_total"]}),
                         hide_index=True, use_container_width=True)
            if st.button(f"Pasar las {len(falta)} a Facturas", type="primary", key="fm_arca_pasar"):
                nuevo, n = pasar_emitidas(almacen.leer(fm.TABLA_FACTURAS), a, prof, mapa=mapa)
                _guardar(st, almacen, [(fm.TABLA_FACTURAS, nuevo)], f"{n} factura(s) de ARCA pasadas a Facturas.")
        else:
            st.success("Todas las emitidas de ARCA están en «Facturas».")
        sin = cargadas_sin_arca(a, fac)
        if len(sin):
            st.warning(f"{len(sin)} factura(s) cargada(s) a mano que no aparecen en ARCA (revisá el número).")
            st.dataframe(pd.DataFrame({"Profesional": sin["profesional"], "Fecha": sin["_fecha"].dt.strftime("%d/%m/%Y"),
                                       "Canal": sin["canal"], "N°": sin["numero"], "Importe": sin["_importe"]}),
                         hide_index=True, use_container_width=True)
        return
    sentido = arca.EMITIDA if vista == "Emitidas" else arca.RECIBIDA
    c1, c2, c3 = st.columns(3)
    quien = fm.elegir(c1, "Profesional", ["Todos"] + nombres, key=f"fm_arca_q_{vista}")
    anios = sorted({str(y) for y in a["_fecha"].dt.year.dropna().astype(int)}, reverse=True)
    anio = c2.selectbox("Año", ["Todos"] + anios, key=f"fm_arca_a_{vista}")
    buscar = c3.text_input("Buscar", key=f"fm_arca_b_{vista}", placeholder="Nombre, CUIT, número…")
    x = a[a["sentido"] == sentido]
    if quien != "Todos":
        x = x[x["profesional"] == quien]
    if anio != "Todos":
        x = x[x["_fecha"].dt.year == int(anio)]
    if buscar.strip():
        b = buscar.strip().upper()
        x = x[[b in f"{c} {d} {n}".upper() for c, d, n in zip(x["contraparte"], x["doc_numero"], x["_comprobante"])]]
    x = x.sort_values("_fecha", ascending=False)
    if x.empty:
        st.info("No hay comprobantes con esos filtros.")
        return
    ars = x[x["moneda"] == "ARS"]
    st.markdown(f"**{len(x)} comprobantes · {fm.pesos(ars['_total'].sum())}**"
                + (f" · IVA {fm.pesos(ars['_iva'].sum())}" if float(ars["_iva"].abs().sum()) else ""))
    por_mes = ars.groupby("_mes")["_total"].sum().sort_index(ascending=False).reset_index()
    with st.expander("Mes a mes"):
        fm._tabla_pesos(st, por_mes.assign(_mes=por_mes["_mes"].map(nombre_mes_es)).rename(
            columns={"_mes": "Mes", "_total": "Total"}), ["Total"])
    otra = "Receptor" if sentido == arca.EMITIDA else "Emisor"
    fm._tabla_pesos(st, pd.DataFrame({
        "Profesional": x["profesional"], "Fecha": x["_fecha"].dt.strftime("%d/%m/%Y"), "Comprobante": x["_comprobante"],
        otra: x["contraparte"], "CUIT / Doc.": x["doc_numero"].map(arca.cuit_fmt),
        **({"Canal": [canal_de(c, d, mapa) for c, d in zip(x["contraparte"], x["doc_numero"])]}
           if sentido == arca.EMITIDA else {}), "Moneda": x["moneda"],
        "Neto": x["_neto_gravado"], "IVA": x["_iva"], "Total": x["_total"]}), ["Neto", "IVA", "Total"])
    with st.expander("Adjuntar el PDF de un comprobante", icon=":material/attach_file:"):
        etiqueta = {i: f"{f:%d/%m/%Y} · {p} · {c} · {fm.pesos(t)}" if pd.notna(f) else c
                    for i, f, p, c, t in zip(x["id"], x["_fecha"], x["profesional"], x["_comprobante"], x["_total"])}
        aid = st.selectbox("Comprobante", list(etiqueta)[:300], format_func=etiqueta.get, key=f"fm_arca_adj_{vista}")
        r = x.set_index("id").loc[aid]
        _panel_archivos(st, almacen, ref_tipo=REF_ARCA, ref_id=aid, profesional=r["profesional"],
                        tipos=[FACTURA, COMPROBANTE, OTRO], key=f"fm_adja_{abs(hash(aid)) % 10**8}")


def render_cobranzas(st: Any, almacen: Any, fac: pd.DataFrame, nombres: list[str], hoy: date) -> None:
    p = pendientes(fac, hoy)
    if p.empty:
        st.success("No hay nada pendiente de cobro.")
        return
    st.markdown("##### Antigüedad de lo pendiente")
    t = antiguedad(p)
    fm._tabla_pesos(st, t, [c for c in t.columns if c != "Profesional"])
    por = p.groupby("_pagador")["_facturado"].agg(["sum", "count"]).sort_values("sum", ascending=False).reset_index()
    with st.expander("Por quién tiene que pagar (obra social o receptor)"):
        fm._tabla_pesos(st, por.rename(columns={"_pagador": "Pagador", "sum": "Pendiente", "count": "Registros"}),
                        ["Pendiente"])
    c1, c2 = st.columns(2)
    quien = fm.elegir(c1, "Profesional", ["Todos"] + nombres, key="fm_cob_q")
    pagador = c2.selectbox("Pagador", ["Todos"] + list(por["_pagador"]), key="fm_cob_p")
    x = p if quien == "Todos" else p[p["profesional"] == quien]
    x = x if pagador == "Todos" else x[x["_pagador"] == pagador]
    x = x.sort_values("_dias", ascending=False)
    vista = pd.DataFrame({"id": x["id"], "Cobrar": False, "Fecha": x["_fecha"].dt.strftime("%d/%m/%Y"),
                          "Días": x["_dias"], "Profesional": x["profesional"], "Canal": x["canal"],
                          "Pagador": x["_pagador"], "N° / código": [n or c for n, c in zip(x["numero"], x["codigo"])],
                          "Importe": x["_facturado"]})
    ed = st.data_editor(vista, hide_index=True, use_container_width=True, key="fm_cob_ed",
                        column_order=[c for c in vista.columns if c != "id"],
                        disabled=[c for c in vista.columns if c != "Cobrar"],
                        column_config={"Importe": st.column_config.NumberColumn("Importe", format="$ %.2f"),
                                       "Cobrar": st.column_config.CheckboxColumn("Cobrada")})
    sel = list(ed.loc[ed["Cobrar"].fillna(False).astype(bool), "id"])
    c3, c4 = st.columns([1, 2])
    fe = c3.date_input("Fecha de cobro", value=hoy, format="DD/MM/YYYY", key="fm_cob_fecha")
    if c4.button(f"Marcar {len(sel)} como cobradas", type="primary", disabled=not sel, key="fm_cob_ok"):
        nuevo, n = marcar_cobradas(almacen.leer(fm.TABLA_FACTURAS), sel, fe)
        _guardar(st, almacen, [(fm.TABLA_FACTURAS, nuevo)], f"{n} marcada(s) como cobradas.")


def render_documentos(st: Any, almacen: Any, fac: pd.DataFrame, nombres: list[str]) -> None:
    adj = adjuntos(almacen.leer(fm.TABLA_ADJUNTOS))
    falt = documentos_faltantes(fac, adj)
    c = st.columns(3)
    c[0].metric("Archivos guardados", len(adj), f"{adj['tamano'].map(lambda v: float(v or 0)).sum() / 1024 / 1024:.1f} MB"
                if len(adj) else None, delta_color="off")
    c[1].metric("Facturas sin PDF", len(falt["facturas"]))
    c[2].metric("Liquidaciones CMS sin escaneo", len(falt["cms"]))
    if len(falt["facturas"]):
        with st.expander(f"Facturas sin el PDF ({len(falt['facturas'])})"):
            f = falt["facturas"].sort_values("_fecha", ascending=False)
            fm._tabla_pesos(st, pd.DataFrame({"Fecha": f["_fecha"].dt.strftime("%d/%m/%Y"), "Profesional": f["profesional"],
                                              "Canal": f["canal"], "N°": f["numero"], "Importe": f["_facturado"]}),
                            ["Importe"])
    if len(falt["cms"]):
        with st.expander(f"Liquidaciones de CMS sin escaneo ({len(falt['cms'])})"):
            g = falt["cms"].sort_values("Mes", ascending=False)
            fm._tabla_pesos(st, g.assign(Mes=g["Mes"].map(nombre_mes_es)).drop(columns=["_clave"]), ["Importe"])
    if len(adj):
        with st.expander("Todos los archivos"):
            st.dataframe(pd.DataFrame({"Profesional": adj["profesional"], "Qué es": adj["tipo_doc"], "Archivo": adj["nombre"],
                                       "KB": adj["tamano"].map(lambda v: int(float(v or 0)) // 1024),
                                       "Subido": adj["creado_en"]}).iloc[::-1], hide_index=True, use_container_width=True)


def liquidacion_pdf_boton(st: Any, fac: pd.DataFrame, pag: pd.DataFrame, nombres: list[str]) -> None:
    if not nombres:
        return
    c1, c2 = st.columns(2)
    quien = fm.elegir(c1, "Liquidación en PDF de", nombres, key="fm_pdf_q")
    meses = sorted({m for m in fac.loc[fac["profesional"] == quien, "_periodo"] if m}, reverse=True)
    mes = c2.selectbox("Mes", ["Todo"] + meses, key="fm_pdf_m", format_func=lambda m: "Todo" if m == "Todo" else nombre_mes_es(m))
    try:
        from vitae.core.config import LOGO_PATH

        logo = LOGO_PATH if LOGO_PATH.exists() else None
    except Exception:
        logo = None
    st.download_button("Descargar liquidación (PDF)", data=liquidacion_pdf(fac, pag, quien, "" if mes == "Todo" else mes, logo),
                       file_name=f"liquidacion_{quien.replace(' ', '_').replace('.', '')}_{mes}.pdf",
                       mime="application/pdf", icon=":material/picture_as_pdf:", key="fm_pdf_dl", on_click="ignore")
