"""Inversiones: inversores en la empresa, su capital, los intereses mes a mes y las proyecciones.

Como la planilla «INVERSIÓN»: cada inversor tiene su CAPITAL (uno o varios aportes) y sus INTERESES
mensuales (verde = pagado); TOTAL = capital + intereses. Al final del plazo se devuelve el capital.

- Pestañas: ``inversiones`` (inversores y prospectos) e ``inversiones_movimientos`` (aportes de capital,
  cuotas de interés y devolución de capital, cada una pagada o no).
- El vencimiento de cada cuota es el mes de inicio + N (o la fecha cargada a mano).
- Moneda por inversor (dólares o pesos): nunca se suman entre sí.
- Simulador para un inversor nuevo (capital, tasa mensual, plazo) y su impacto en los compromisos.
"""
from __future__ import annotations

import html
import io
import re
import unicodedata
import uuid
from datetime import date, datetime
from typing import Any, Callable

import pandas as pd

TABLA = "inversiones"
TABLA_MOV = "inversiones_movimientos"
ACTIVO, PROSPECTO, SIN_RESPUESTA, DESCARTADO, FINALIZADO = "Activo", "Prospecto", "Sin respuesta", "Descartado", "Finalizado"
ESTADOS = [ACTIVO, PROSPECTO, SIN_RESPUESTA, DESCARTADO, FINALIZADO]
APORTE, INTERES, DEVOLUCION = "Aporte de capital", "Interés", "Devolución de capital"
MONEDAS = ["USD", "ARS"]
COL_INV = ["id", "nombre", "estado", "moneda", "tasa_mensual", "plazo_meses", "fecha_inicio", "contacto",
           "monto_potencial", "observaciones", "creado_el", "modificado_el"]
COL_MOV = ["id", "inversor_id", "tipo", "numero", "fecha", "importe", "pagado", "fecha_pago", "observaciones"]
PLAZO_DEFECTO = 12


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
    t = str(v).strip()
    return "" if t.lower() in {"nan", "none", "nat"} else t


def _norm(v: Any) -> str:
    t = unicodedata.normalize("NFKD", _txt(v).lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def numero(v: Any) -> float:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return 0.0 if pd.isna(v) else float(v)
    t = re.sub(r"[^\d,.\-]", "", _txt(v))
    if not t:
        return 0.0
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(",", ".") if len(t.split(",")[-1]) != 3 else t.replace(",", "")
    elif t.count(".") > 1 or (t.count(".") == 1 and len(t.split(".")[-1]) == 3):
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return 0.0


def fecha(v: Any) -> pd.Timestamp:
    if isinstance(v, (date, datetime, pd.Timestamp)):
        return pd.Timestamp(v).normalize() if pd.notna(v) else pd.NaT
    t = _txt(v)
    m = re.match(r"^(\d{4})-(\d{1,2})(?:-(\d{1,2}))?", t)
    if m:
        try:
            return pd.Timestamp(int(m[1]), int(m[2]), int(m[3] or 1))
        except ValueError:
            return pd.NaT
    m = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", t)
    if m:
        try:
            return pd.Timestamp(int(m[3]) + (2000 if len(m[3]) == 2 else 0), int(m[2]), int(m[1]))
        except ValueError:
            return pd.NaT
    return pd.NaT


def _iso(v: Any) -> str:
    f = fecha(v)
    return "" if pd.isna(f) else f.strftime("%Y-%m-%d")


def _si(v: Any) -> bool:
    return _norm(v) in {"true", "1", "si", "s", "x", "pagado", "pagada"}


def dinero(v: float, moneda: str = "USD", dec: int = 2) -> str:
    x = float(v or 0)
    s = f"{abs(x):,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if x < 0 else "") + ("US$ " if moneda == "USD" else "$ ") + s


def _ahora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _nid(p: str) -> str:
    return f"{p}-{uuid.uuid4().hex[:10].upper()}"


def _tabla(raw: pd.DataFrame | None, cols: list[str], clave: str) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    if len(x.columns) == 1 and _norm(x.columns[0]) == "sin datos":
        x = pd.DataFrame()
    for c in cols:
        if c not in x.columns:
            x[c] = ""
    x = x[cols + [c for c in x.columns if c not in cols]].astype(object)
    x = x.where(pd.notnull(x), "")
    for c in x.columns:
        x[c] = x[c].map(_txt)
    return x[x[clave] != ""].reset_index(drop=True)


def normalizar_inversores(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = _tabla(raw, COL_INV, "nombre")
    sin = x["id"] == ""
    if sin.any():
        import hashlib

        x.loc[sin, "id"] = [f"INV-{hashlib.md5(n.upper().encode()).hexdigest()[:8].upper()}" for n in x.loc[sin, "nombre"]]
    x.loc[x["estado"] == "", "estado"] = ACTIVO
    x.loc[~x["moneda"].isin(MONEDAS), "moneda"] = "USD"
    return x


def normalizar_movimientos(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = _tabla(raw, COL_MOV, "inversor_id")
    sin = x["id"] == ""
    if sin.any():
        x.loc[sin, "id"] = [_nid("MV") for _ in range(int(sin.sum()))]
    return x


# ---------------------------------------------------------------------------
# Cálculos
# ---------------------------------------------------------------------------
def preparar(raw_inv: pd.DataFrame | None, raw_mov: pd.DataFrame | None) -> tuple[pd.DataFrame, pd.DataFrame]:
    inv = normalizar_inversores(raw_inv)
    mov = normalizar_movimientos(raw_mov)
    inv["_tasa"] = inv["tasa_mensual"].map(numero).astype(float)
    inv["_plazo"] = inv["plazo_meses"].map(lambda v: int(numero(v)) if numero(v) > 0 else PLAZO_DEFECTO).astype(int)
    inv["_inicio"] = pd.to_datetime(inv["fecha_inicio"].map(fecha), errors="coerce")
    inv["_potencial"] = inv["monto_potencial"].map(numero).astype(float)
    inicio = dict(zip(inv["id"], inv["_inicio"]))
    moneda = dict(zip(inv["id"], inv["moneda"]))
    mov["_importe"] = mov["importe"].map(numero).astype(float)
    mov["_numero"] = mov["numero"].map(lambda v: int(numero(v))).astype(int)
    mov["_pagado"] = mov["pagado"].map(_si).astype(bool)
    mov["_moneda"] = mov["inversor_id"].map(moneda).fillna("USD")

    def venc(r: pd.Series) -> pd.Timestamp:
        f = fecha(r["fecha"])
        if pd.notna(f):
            return f
        i = inicio.get(r["inversor_id"], pd.NaT)
        if pd.isna(i):
            return pd.NaT
        return (i + pd.DateOffset(months=int(r["_numero"]))).normalize() if r["tipo"] != APORTE else i

    mov["_venc"] = pd.to_datetime(pd.Series([venc(r) for _, r in mov.iterrows()], index=mov.index, dtype=object),
                                  errors="coerce")
    return inv, mov


def estado_inversor(inv_row: pd.Series, mov: pd.DataFrame, hoy: date | None = None) -> dict[str, Any]:
    h = pd.Timestamp(hoy or date.today())
    m = mov[mov["inversor_id"] == inv_row["id"]]
    ap = m[m["tipo"] == APORTE]
    it = m[m["tipo"] == INTERES].sort_values("_numero")
    dv = m[m["tipo"] == DEVOLUCION]
    capital = float(ap["_importe"].sum())
    pend_it = it[~it["_pagado"]]
    # Se trabaja por mes (como la planilla): atrasada = su mes ya terminó y no está pagada.
    atras = pend_it[pend_it["_venc"].notna() & (pend_it["_venc"].dt.to_period("M") < h.to_period("M"))]
    prox = pend_it.sort_values(["_venc", "_numero"], na_position="last").head(1)
    devuelto = float(dv.loc[dv["_pagado"], "_importe"].sum())
    return {
        "capital": capital, "intereses": float(it["_importe"].sum()),
        "intereses_pagados": float(it.loc[it["_pagado"], "_importe"].sum()),
        "intereses_pendientes": float(pend_it["_importe"].sum()),
        "cuotas": int(len(it)), "cuotas_pagadas": int(it["_pagado"].sum()),
        "interes_mensual": float(it["_importe"].iloc[-1]) if len(it) else capital * float(inv_row.get("_tasa", 0) or 0) / 100,
        "capital_devuelto": devuelto, "capital_pendiente": max(capital - devuelto, 0.0),
        "total": capital + float(it["_importe"].sum()),
        "deuda": max(capital - devuelto, 0.0) + float(pend_it["_importe"].sum()),
        "atrasado": float(atras["_importe"].sum()), "cuotas_atrasadas": int(len(atras)),
        "proximo": (prox.iloc[0]["_venc"], float(prox.iloc[0]["_importe"]), int(prox.iloc[0]["_numero"]))
        if len(prox) else None,
        "fin": dv["_venc"].max() if len(dv) else pd.NaT,
        "tasa_efectiva": (float(it["_importe"].iloc[-1]) / capital * 100) if len(it) and capital else 0.0,
    }


def resumen(inv: pd.DataFrame, mov: pd.DataFrame, hoy: date | None = None) -> dict[str, Any]:
    """Totales por moneda de los inversores activos."""
    h = pd.Timestamp(hoy or date.today())
    out: dict[str, Any] = {"hay": bool(len(inv)), "por_moneda": {}, "activos": 0,
                           "prospectos": int(inv["estado"].isin([PROSPECTO, SIN_RESPUESTA]).sum()),
                           "potencial": {}}
    for mon in MONEDAS:
        r = {"capital": 0.0, "interes_mensual": 0.0, "intereses_pagados": 0.0, "intereses_pendientes": 0.0,
             "deuda": 0.0, "atrasado": 0.0, "mes_actual": 0.0, "inversores": 0, "proximo": None}
        for _, i in inv[(inv["estado"] == ACTIVO) & (inv["moneda"] == mon)].iterrows():
            e = estado_inversor(i, mov, h.date())
            r["inversores"] += 1
            for k in ("capital", "intereses_pagados", "intereses_pendientes", "deuda", "atrasado"):
                r[k] += e[k]
            if e["cuotas_pagadas"] < e["cuotas"]:
                r["interes_mensual"] += e["interes_mensual"]
            if e["proximo"] and (r["proximo"] is None or (pd.notna(e["proximo"][0]) and
                                                         (pd.isna(r["proximo"][0]) or e["proximo"][0] < r["proximo"][0]))):
                r["proximo"] = (e["proximo"][0], e["proximo"][1], i["nombre"])
        mm = mov[(mov["_moneda"] == mon) & ~mov["_pagado"] & (mov["tipo"] != APORTE)
                 & mov["inversor_id"].isin(inv.loc[inv["estado"] == ACTIVO, "id"])]
        r["mes_actual"] = float(mm.loc[mm["_venc"].dt.to_period("M") == h.to_period("M"), "_importe"].sum()) if len(mm) else 0.0
        if r["inversores"]:
            out["por_moneda"][mon] = r
            out["activos"] += r["inversores"]
        pot = inv[inv["estado"].isin([PROSPECTO, SIN_RESPUESTA]) & (inv["moneda"] == mon)]["_potencial"].sum()
        if pot:
            out["potencial"][mon] = float(pot)
    return out


def proyeccion(inv: pd.DataFrame, mov: pd.DataFrame, meses: int = 12, hoy: date | None = None,
               moneda: str = "USD") -> pd.DataFrame:
    """Lo que hay que pagar mes a mes (intereses y devolución de capital) de los activos, con lo atrasado al inicio."""
    h = pd.Timestamp(hoy or date.today())
    act = inv.loc[(inv["estado"] == ACTIVO) & (inv["moneda"] == moneda), "id"]
    m = mov[mov["inversor_id"].isin(act) & (mov["tipo"] != APORTE) & ~mov["_pagado"]]
    actual = h.to_period("M")
    filas, acum = [], 0.0
    atr = m[m["_venc"].notna() & (m["_venc"].dt.to_period("M") < actual)]
    if len(atr):
        acum += float(atr["_importe"].sum())
        filas.append({"Mes": "Atrasado", "_mes": "", "Intereses": float(atr.loc[atr["tipo"] == INTERES, "_importe"].sum()),
                      "Capital a devolver": float(atr.loc[atr["tipo"] == DEVOLUCION, "_importe"].sum()),
                      "Total": float(atr["_importe"].sum()), "Acumulado": acum})
    for k in range(meses):
        p = actual + k
        mm = m[m["_venc"].notna() & (m["_venc"].dt.to_period("M") == p)]
        i_ = float(mm.loc[mm["tipo"] == INTERES, "_importe"].sum())
        c_ = float(mm.loc[mm["tipo"] == DEVOLUCION, "_importe"].sum())
        acum += i_ + c_
        filas.append({"Mes": str(p), "_mes": str(p), "Intereses": i_, "Capital a devolver": c_, "Total": i_ + c_,
                      "Acumulado": acum})
    return pd.DataFrame(filas)


def simular(capital: float, tasa_mensual: float, plazo: int, inicio: Any = None) -> dict[str, Any]:
    """Escenario de un inversor nuevo: cuota de interés, total, tasas y cronograma."""
    inicio_t = fecha(inicio) if inicio else pd.Timestamp(date.today()).replace(day=1)
    cuota = round(float(capital) * float(tasa_mensual) / 100, 2)
    filas = [{"N°": k, "Vence": (inicio_t + pd.DateOffset(months=k)).strftime("%m/%Y"), "Interés": cuota,
              "Capital": float(capital) if k == plazo else 0.0,
              "Total del mes": cuota + (float(capital) if k == plazo else 0.0)} for k in range(1, int(plazo) + 1)]
    intereses = cuota * int(plazo)
    return {"cuota": cuota, "intereses": intereses, "total": float(capital) + intereses,
            "tna": float(tasa_mensual) * 12, "tea": ((1 + float(tasa_mensual) / 100) ** 12 - 1) * 100,
            "costo_total": intereses / float(capital) * 100 if capital else 0.0, "cronograma": pd.DataFrame(filas)}


# ---------------------------------------------------------------------------
# Cambios (devuelven las pestañas a guardar)
# ---------------------------------------------------------------------------
def _cuotas(inversor_id: str, capital: float, tasa: float, plazo: int, pagadas: int = 0,
            importes: list[float] | None = None) -> list[dict[str, str]]:
    filas = []
    for k in range(1, int(plazo) + 1):
        imp = importes[k - 1] if importes and k - 1 < len(importes) else round(capital * tasa / 100, 2)
        filas.append({"id": _nid("MV"), "inversor_id": inversor_id, "tipo": INTERES, "numero": str(k), "fecha": "",
                      "importe": f"{imp:.2f}", "pagado": "true" if k <= pagadas else "", "fecha_pago": "",
                      "observaciones": ""})
    filas.append({"id": _nid("MV"), "inversor_id": inversor_id, "tipo": DEVOLUCION, "numero": str(int(plazo)),
                  "fecha": "", "importe": f"{capital:.2f}", "pagado": "", "fecha_pago": "", "observaciones": ""})
    return filas


def alta_inversor(raw_inv: pd.DataFrame | None, raw_mov: pd.DataFrame | None, *, nombre: str, estado: str = ACTIVO,
                  moneda: str = "USD", capital: float = 0.0, tasa_mensual: float = 1.0, plazo: int = PLAZO_DEFECTO,
                  inicio: Any = None, contacto: str = "", monto_potencial: float = 0.0, observaciones: str = "",
                  aportes: list[tuple[Any, float]] | None = None, pagadas: int = 0,
                  importes: list[float] | None = None) -> tuple[Any, Any, str]:
    inv = normalizar_inversores(raw_inv)
    mov = normalizar_movimientos(raw_mov)
    if not _txt(nombre):
        return None, None, "Falta el nombre."
    if (inv["nombre"].map(_norm) == _norm(nombre)).any():
        return None, None, f"{nombre} ya está cargado."
    aportes = aportes or ([(inicio, capital)] if capital > 0 else [])
    total = sum(float(a) for _, a in aportes)
    if estado == ACTIVO and total <= 0:
        return None, None, "Un inversor activo necesita el capital."
    if estado == ACTIVO and pd.isna(fecha(inicio)):
        return None, None, "Falta el mes de inicio (desde ahí vencen los intereses)."
    iid = _nid("INV")
    fila = {c: "" for c in inv.columns}
    fila.update({"id": iid, "nombre": _txt(nombre).upper(), "estado": estado, "moneda": moneda,
                 "tasa_mensual": f"{float(tasa_mensual):g}", "plazo_meses": str(int(plazo)),
                 "fecha_inicio": _iso(inicio) if _txt(inicio) or isinstance(inicio, (date, pd.Timestamp)) else "",
                 "contacto": _txt(contacto), "monto_potencial": f"{float(monto_potencial):.2f}" if monto_potencial else "",
                 "observaciones": _txt(observaciones), "creado_el": _ahora()})
    inv = pd.concat([inv, pd.DataFrame([fila], columns=inv.columns)], ignore_index=True)
    nuevas = []
    if estado == ACTIVO:
        for f_, a in aportes:
            nuevas.append({"id": _nid("MV"), "inversor_id": iid, "tipo": APORTE, "numero": "0",
                           "fecha": _iso(f_) if _txt(f_) or isinstance(f_, (date, pd.Timestamp)) else "",
                           "importe": f"{float(a):.2f}", "pagado": "true", "fecha_pago": "", "observaciones": ""})
        nuevas += _cuotas(iid, total, float(tasa_mensual), int(plazo), pagadas, importes)
    mov = pd.concat([mov, pd.DataFrame(nuevas, columns=mov.columns)], ignore_index=True) if nuevas else mov
    return inv, mov, ""


def editar_inversor(raw_inv: pd.DataFrame | None, iid: str, cambios: dict[str, Any]) -> tuple[Any, str]:
    inv = normalizar_inversores(raw_inv)
    m = inv.index[inv["id"] == iid]
    if not len(m):
        return None, "No encontré el inversor."
    i = m[0]
    for c, v in cambios.items():
        if c not in COL_INV or c in ("id", "creado_el"):
            continue
        if c == "fecha_inicio":
            v = _iso(v) if v not in (None, "") else ""
        elif c in ("monto_potencial",):
            v = f"{numero(v):.2f}" if numero(v) else ""
        elif c == "nombre":
            v = _txt(v).upper()
        else:
            v = _txt(v)
        inv.at[i, c] = v
    inv.at[i, "modificado_el"] = _ahora()
    return inv, ""


def activar(raw_inv: pd.DataFrame | None, raw_mov: pd.DataFrame | None, iid: str, *, capital: float, tasa_mensual: float,
            plazo: int, inicio: Any, moneda: str = "USD") -> tuple[Any, Any, str]:
    """Un prospecto que invierte: pasa a Activo con su capital y su cronograma."""
    inv = normalizar_inversores(raw_inv)
    mov = normalizar_movimientos(raw_mov)
    m = inv.index[inv["id"] == iid]
    if not len(m):
        return None, None, "No encontré el inversor."
    if capital <= 0 or pd.isna(fecha(inicio)):
        return None, None, "Poné el capital y el mes de inicio."
    i = m[0]
    inv.loc[i, ["estado", "moneda", "tasa_mensual", "plazo_meses", "fecha_inicio", "modificado_el"]] = [
        ACTIVO, moneda, f"{float(tasa_mensual):g}", str(int(plazo)), _iso(inicio), _ahora()]
    nuevas = [{"id": _nid("MV"), "inversor_id": iid, "tipo": APORTE, "numero": "0", "fecha": _iso(inicio),
               "importe": f"{float(capital):.2f}", "pagado": "true", "fecha_pago": "", "observaciones": ""}]
    nuevas += _cuotas(iid, float(capital), float(tasa_mensual), int(plazo))
    mov = pd.concat([mov[mov["inversor_id"] != iid], pd.DataFrame(nuevas, columns=mov.columns)], ignore_index=True)
    return inv, mov, ""


def agregar_aporte(raw_inv: pd.DataFrame | None, raw_mov: pd.DataFrame | None, iid: str, importe: float,
                   fecha_: Any = None) -> tuple[Any, str]:
    """Suma capital: las cuotas de interés que faltan pagar y la devolución se recalculan."""
    inv, mov = preparar(raw_inv, raw_mov)
    fila = inv[inv["id"] == iid]
    if fila.empty or importe <= 0:
        return None, "Falta el importe."
    tasa = float(fila.iloc[0]["_tasa"])
    nuevo = {"id": _nid("MV"), "inversor_id": iid, "tipo": APORTE, "numero": "0", "fecha": _iso(fecha_) if fecha_ else "",
             "importe": f"{float(importe):.2f}", "pagado": "true", "fecha_pago": "", "observaciones": ""}
    base = normalizar_movimientos(raw_mov)
    base = pd.concat([base, pd.DataFrame([nuevo], columns=base.columns)], ignore_index=True)
    capital = float(base.loc[(base["inversor_id"] == iid) & (base["tipo"] == APORTE), "importe"].map(numero).sum())
    pend = (base["inversor_id"] == iid) & (base["tipo"] == INTERES) & ~base["pagado"].map(_si)
    base.loc[pend, "importe"] = f"{capital * tasa / 100:.2f}"
    dev = (base["inversor_id"] == iid) & (base["tipo"] == DEVOLUCION) & ~base["pagado"].map(_si)
    base.loc[dev, "importe"] = f"{capital:.2f}"
    return base, ""


def marcar_pago(raw_mov: pd.DataFrame | None, mid: str, *, pagado: bool = True, fecha_pago: Any = None,
                importe: float | None = None) -> tuple[Any, str]:
    mov = normalizar_movimientos(raw_mov)
    m = mov.index[mov["id"] == mid]
    if not len(m):
        return None, "No encontré la cuota."
    i = m[0]
    mov.at[i, "pagado"] = "true" if pagado else ""
    mov.at[i, "fecha_pago"] = _iso(fecha_pago or date.today()) if pagado else ""
    if importe is not None and importe > 0:
        mov.at[i, "importe"] = f"{float(importe):.2f}"
    return mov, ""


def borrar_inversor(raw_inv: pd.DataFrame | None, raw_mov: pd.DataFrame | None, iid: str) -> tuple[Any, Any]:
    inv = normalizar_inversores(raw_inv)
    mov = normalizar_movimientos(raw_mov)
    return inv[inv["id"] != iid].reset_index(drop=True), mov[mov["inversor_id"] != iid].reset_index(drop=True)


# ---------------------------------------------------------------------------
# Importar la planilla «INVERSIÓN» (bloques: NOMBRE | CAPITAL | INTERESES … TOTAL; verde = pagado)
# ---------------------------------------------------------------------------
def _verde(celda: Any) -> bool:
    try:
        f = celda.fill
        if f is None or f.fill_type in (None, "none"):
            return False
        rgb = str(f.fgColor.rgb or "")[-6:]
        r, g, b = int(rgb[0:2], 16), int(rgb[2:4], 16), int(rgb[4:6], 16)
        return g > r + 15 and g > b + 15
    except Exception:
        return False


def leer_planilla(contenido: bytes) -> list[dict[str, Any]]:
    """Inversores de la hoja INVERSIÓN: capital, intereses (pagados = verdes) y los que sólo tienen nombre
    (prospectos, con la nota que tengan al lado)."""
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(contenido), data_only=True)
    ws = next((w for w in wb.worksheets if "invers" in _norm(w.title)), wb.worksheets[0])
    filas = list(ws.iter_rows())
    out: list[dict[str, Any]] = []
    i = 0
    while i < len(filas):
        f = filas[i]
        a = _txt(f[0].value) if f else ""
        resto = [_norm(c.value) for c in f[1:4]]
        if a and "capital" in resto and "intereses" in resto:
            ci, ii = 1 + resto.index("capital"), 1 + resto.index("intereses")
            capitales, intereses = [], []
            j = i + 1
            while j < len(filas):
                g = filas[j]
                if _norm(g[0].value).startswith("total"):
                    break
                if _txt(g[0].value) and not _norm(g[0].value).startswith("total"):
                    break
                cap = numero(g[ci].value) if len(g) > ci else 0.0
                it = numero(g[ii].value) if len(g) > ii else 0.0
                if cap > 0:
                    capitales.append(cap)
                if it > 0:
                    intereses.append((it, _verde(g[ii])))
                j += 1
            out.append({"nombre": a.upper(), "estado": ACTIVO, "capitales": capitales,
                        "intereses": [x for x, _ in intereses], "pagados": sum(1 for _, v in intereses if v),
                        "nota": ""})
            i = j + 1
            continue
        con_numeros = any(numero(c.value) > 0 for c in f[1:4])
        if a and not _norm(a).startswith(("total", "inversiones", "inversion")) and not con_numeros:
            nota = " ".join(_txt(c.value) for c in f[1:4] if _txt(c.value))
            out.append({"nombre": a.upper(), "estado": SIN_RESPUESTA if "sin respuesta" in _norm(nota) else PROSPECTO,
                        "capitales": [], "intereses": [], "pagados": 0, "nota": nota})
        i += 1
    return out


def importar(raw_inv: pd.DataFrame | None, raw_mov: pd.DataFrame | None, bloques: list[dict[str, Any]], *,
             moneda: str = "USD", hoy: date | None = None) -> tuple[pd.DataFrame, pd.DataFrame, int, list[str]]:
    """Carga los inversores que no estén (por nombre). Inicio: los intereses pagados son los primeros meses y el
    siguiente vence este mes (se puede corregir después)."""
    inv, mov = normalizar_inversores(raw_inv), normalizar_movimientos(raw_mov)
    h = pd.Timestamp(hoy or date.today()).replace(day=1)
    n, omitidos = 0, []
    for b in bloques:
        if (inv["nombre"].map(_norm) == _norm(b["nombre"])).any():
            omitidos.append(b["nombre"])
            continue
        capital = sum(b["capitales"])
        if b["estado"] == ACTIVO and capital > 0:
            plazo = len(b["intereses"]) or PLAZO_DEFECTO
            tasa = round(b["intereses"][-1] / capital * 100, 4) if b["intereses"] else 1.0
            inicio = h - pd.DateOffset(months=b["pagados"] + 1)
            inv, mov, err = alta_inversor(inv, mov, nombre=b["nombre"], moneda=moneda, capital=capital, tasa_mensual=tasa,
                                          plazo=plazo, inicio=inicio, aportes=[(inicio, c) for c in b["capitales"]],
                                          pagadas=b["pagados"], importes=b["intereses"])
        else:
            inv, mov, err = alta_inversor(inv, mov, nombre=b["nombre"], estado=b["estado"], moneda=moneda,
                                          observaciones=b.get("nota", ""))
        if not err:
            n += 1
    return inv, mov, n, omitidos


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
_CSS = """<style>
.iv-k{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:.6rem;margin:.1rem 0 .9rem}
.iv-k div{border:1px solid #E8E3E6;border-radius:12px;padding:.6rem .85rem;background:#fff}
.iv-k span{display:block;font-size:.7rem;text-transform:uppercase;letter-spacing:.04em;color:#8A7F85;font-weight:600}
.iv-k b{font-size:1.3rem;color:#1F1A1D;font-variant-numeric:tabular-nums}
.iv-k small{display:block;color:#8A7F85;font-size:.74rem}
.iv-k .r b{color:#B14E5E}
.iv-cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:.7rem;margin-bottom:.9rem}
.iv-c{border:1px solid #E8E3E6;border-radius:14px;padding:.8rem .95rem;background:#fff}
.iv-c h4{margin:0 0 .15rem;font-size:1rem;color:#3A1426}
.iv-c .s{font-size:.78rem;color:#8A7F85;margin-bottom:.5rem}
.iv-c .l{display:flex;justify-content:space-between;font-size:.86rem;padding:.12rem 0;color:#3A3236}
.iv-c .l b{font-variant-numeric:tabular-nums}
.iv-c .t{border-top:1px solid #EFE8EC;margin-top:.3rem;padding-top:.35rem;font-weight:700}
.iv-bar{height:8px;border-radius:999px;background:#F1ECEF;overflow:hidden;margin:.45rem 0 .2rem}
.iv-bar i{display:block;height:100%;background:#2F7D4F}
.iv-mal{color:#B14E5E !important}
.iv-pl{border:1px solid #E8E3E6;border-radius:12px;overflow:hidden;margin-bottom:.6rem;background:#fff}
.iv-pl .h,.iv-pl .r{display:grid;grid-template-columns:70px 110px minmax(0,1fr) 140px 120px;gap:.5rem;padding:.38rem .8rem;
 align-items:center;font-size:.86rem}
.iv-pl .h{background:#F7EFF3;font-size:.7rem;font-weight:700;text-transform:uppercase;letter-spacing:.04em;color:#5E1A39}
.iv-pl .r{border-top:1px solid #F1ECEF}
.iv-pl .n{text-align:right;font-variant-numeric:tabular-nums}
.iv-pl .ok{background:#D9EAD3}
.iv-pl .tot{background:#F3EEF1;font-weight:700}
.iv-tag{display:inline-block;font-size:.68rem;font-weight:700;padding:.06rem .45rem;border-radius:999px}
.iv-tag.p{background:#D9EAD3;color:#2F6B2F}.iv-tag.a{background:#FCE3E6;color:#B14E5E}.iv-tag.f{background:#F1ECEF;color:#6E6268}
@media (max-width:640px){.iv-pl .h{display:none}.iv-pl .r{grid-template-columns:50px minmax(0,1fr) 110px}
 .iv-pl .r .v,.iv-pl .r .e{display:none}}
</style>"""


def _e(t: Any) -> str:
    return html.escape(_txt(t))


def _kpis(st: Any, items: list[tuple[str, str, str, str]]) -> None:
    st.markdown('<div class="iv-k">' + "".join(f'<div class="{c}"><span>{_e(a)}</span><b>{_e(b)}</b><small>{_e(s)}</small></div>'
                                                for a, b, s, c in items) + "</div>", unsafe_allow_html=True)


def _mes(t: Any) -> str:
    try:
        from vitae.core.helpers import nombre_mes_es

        return nombre_mes_es(str(pd.Timestamp(t).to_period("M")) if not isinstance(t, str) else t)
    except Exception:
        return _txt(t)


def render(st: Any, *, leer: Callable[[str], pd.DataFrame], guardar: Callable[[str, pd.DataFrame], Any],
           hoy: date | None = None) -> None:
    hoy = hoy or date.today()
    st.markdown(_CSS, unsafe_allow_html=True)
    aviso = st.session_state.pop("iv_aviso", None)
    if aviso:
        st.success(aviso)
    inv, mov = preparar(leer(TABLA), leer(TABLA_MOV))
    ctx = {"leer": leer, "guardar": guardar, "hoy": hoy}
    seccion = st.segmented_control("Sección", ["Resumen", "Inversores", "Proyección", "Simulador", "Prospectos", "Importar"],
                                   default="Resumen", key="iv_seccion", label_visibility="collapsed") or "Resumen"
    {"Resumen": _render_resumen, "Inversores": _render_inversores, "Proyección": _render_proyeccion,
     "Simulador": _render_simulador, "Prospectos": _render_prospectos, "Importar": _render_importar}[seccion](st, inv, mov, ctx)


def _guardar(st: Any, ctx: dict[str, Any], pestanas: list[tuple[str, pd.DataFrame]], ok: str) -> None:
    try:
        for t, df in pestanas:
            ctx["guardar"](t, df)
    except Exception as exc:
        st.error(str(exc) if isinstance(exc, PermissionError) else f"No se pudo guardar ({type(exc).__name__}).")
        return
    st.session_state["iv_aviso"] = ok
    st.rerun()


def _crudo(ctx: dict[str, Any]) -> tuple[pd.DataFrame, pd.DataFrame]:
    return ctx["leer"](TABLA), ctx["leer"](TABLA_MOV)


def _render_resumen(st: Any, inv: pd.DataFrame, mov: pd.DataFrame, ctx: dict[str, Any]) -> None:
    hoy = ctx["hoy"]
    r = resumen(inv, mov, hoy)
    if not r["por_moneda"]:
        st.info("Todavía no hay inversores activos. Cargalos en «Inversores» o traé la planilla en «Importar».")
    for mon, x in r["por_moneda"].items():
        px = x["proximo"]
        _kpis(st, [
            (f"Capital invertido ({mon})", dinero(x["capital"], mon, 0), f"{x['inversores']} inversores activos", ""),
            ("Intereses por mes", dinero(x["interes_mensual"], mon, 0),
             f"Tasa promedio {x['interes_mensual'] / x['capital'] * 100:.2f}% mensual" if x["capital"] else "", ""),
            ("A pagar este mes", dinero(x["mes_actual"], mon, 0), _mes(pd.Timestamp(hoy)), ""),
            ("Intereses pagados", dinero(x["intereses_pagados"], mon, 0),
             f"Faltan {dinero(x['intereses_pendientes'], mon, 0)}", ""),
            ("Deuda con inversores", dinero(x["deuda"], mon, 0), "capital a devolver + intereses que faltan", ""),
            ("Atrasado", dinero(x["atrasado"], mon, 0),
             f"Próximo: {px[2]} · {dinero(px[1], mon, 0)} · {px[0]:%d/%m/%Y}" if px and pd.notna(px[0]) else "al día",
             "r" if x["atrasado"] > 0.004 else ""),
        ])
    act = inv[inv["estado"] == ACTIVO]
    if len(act):
        cards = []
        for _, i in act.iterrows():
            e = estado_inversor(i, mov, hoy)
            mon = i["moneda"]
            pct = 100 * e["cuotas_pagadas"] / e["cuotas"] if e["cuotas"] else 0
            fin = f" · devolución de capital {e['fin']:%m/%Y}" if pd.notna(e["fin"]) else ""
            cards.append(
                f'<div class="iv-c"><h4>{_e(i["nombre"])}</h4>'
                f'<div class="s">{e["tasa_efectiva"]:.2f}% mensual · {e["cuotas"]} meses'
                f'{" · desde " + i["_inicio"].strftime("%m/%Y") if pd.notna(i["_inicio"]) else ""}{fin}</div>'
                f'<div class="l"><span>Capital</span><b>{dinero(e["capital"], mon)}</b></div>'
                f'<div class="l"><span>Intereses ({dinero(e["interes_mensual"], mon)} por mes)</span><b>{dinero(e["intereses"], mon)}</b></div>'
                f'<div class="l t"><span>TOTAL</span><b>{dinero(e["total"], mon)}</b></div>'
                f'<div class="iv-bar"><i style="width:{pct:.0f}%"></i></div>'
                f'<div class="l"><span>Pagados {e["cuotas_pagadas"]} de {e["cuotas"]} intereses</span>'
                f'<b>{dinero(e["intereses_pagados"], mon)}</b></div>'
                f'<div class="l"><span>Falta pagar</span><b class="{"iv-mal" if e["atrasado"] else ""}">{dinero(e["deuda"], mon)}</b></div>'
                + (f'<div class="l iv-mal"><span>Atrasado ({e["cuotas_atrasadas"]})</span><b>{dinero(e["atrasado"], mon)}</b></div>'
                   if e["atrasado"] else "") + "</div>")
        st.markdown('<div class="iv-cards">' + "".join(cards) + "</div>", unsafe_allow_html=True)
    if r["prospectos"]:
        pot = " · ".join(dinero(v, m, 0) for m, v in r["potencial"].items())
        st.caption(f"{r['prospectos']} prospectos en conversación" + (f" · potencial {pot}" if pot else "") + ".")
    if len(act):
        st.download_button("Descargar estado de inversiones (Excel)", data=excel(inv, mov, hoy),
                           file_name=f"inversiones_{hoy:%Y%m%d}.xlsx", icon=":material/download:", key="iv_xls",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _render_inversores(st: Any, inv: pd.DataFrame, mov: pd.DataFrame, ctx: dict[str, Any]) -> None:
    hoy = ctx["hoy"]
    with st.expander("Nuevo inversor", icon=":material/person_add:", expanded=inv[inv["estado"] == ACTIVO].empty):
        with st.form("iv_nuevo", clear_on_submit=True):
            c1, c2 = st.columns([1.6, 1])
            nombre = c1.text_input("Nombre", key="iv_n_nombre")
            moneda = c2.selectbox("Moneda", MONEDAS, key="iv_n_moneda", format_func=lambda m: "Dólares" if m == "USD" else "Pesos")
            c3, c4, c5, c6 = st.columns(4)
            capital = c3.number_input("Capital", min_value=0.0, step=1000.0, format="%.2f", key="iv_n_cap")
            tasa = c4.number_input("Interés mensual (%)", min_value=0.0, value=1.0, step=0.1, format="%.2f", key="iv_n_tasa")
            plazo = c5.number_input("Plazo (meses)", min_value=1, value=PLAZO_DEFECTO, step=1, key="iv_n_plazo")
            inicio = c6.date_input("Inicio", value=pd.Timestamp(hoy).replace(day=1).date(), format="DD/MM/YYYY",
                                   key="iv_n_inicio", help="El primer interés vence un mes después.")
            contacto = st.text_input("Contacto (opcional)", key="iv_n_contacto")
            ok = st.form_submit_button("Agregar inversor", type="primary", use_container_width=True)
        if ok:
            i2, m2, err = alta_inversor(*_crudo(ctx), nombre=nombre, moneda=moneda, capital=capital, tasa_mensual=tasa,
                                        plazo=int(plazo), inicio=inicio, contacto=contacto)
            if err:
                st.error(err)
            else:
                _guardar(st, ctx, [(TABLA, i2), (TABLA_MOV, m2)], f"{nombre.upper()} agregado con su cronograma.")
    act = inv[inv["estado"].isin([ACTIVO, FINALIZADO])]
    if act.empty:
        return
    nombres = dict(zip(act["id"], act["nombre"]))
    iid = st.selectbox("Inversor", list(nombres), format_func=lambda k: nombres[k], key="iv_sel")
    i = act.set_index("id").loc[iid]
    i["id"] = iid
    mon = i["moneda"]
    e = estado_inversor(i, mov, hoy)
    m = mov[mov["inversor_id"] == iid].sort_values(["_numero", "tipo"], key=lambda s: s if s.name == "_numero" else
                                                   s.map({APORTE: 0, INTERES: 1, DEVOLUCION: 2}))
    filas = ['<div class="iv-pl"><div class="h"><div>N°</div><div>Vence</div><div>Concepto</div><div class="n">Importe</div>'
             '<div>Estado</div></div>']
    for _, x in m.iterrows():
        v = f"{x['_venc']:%m/%Y}" if pd.notna(x["_venc"]) else "—"
        if x["tipo"] == APORTE:
            filas.append(f'<div class="r"><div></div><div class="v">{x["_venc"]:%d/%m/%Y}</div><div>CAPITAL</div>'
                         f'<div class="n">{dinero(x["_importe"], mon)}</div><div></div></div>'
                         if pd.notna(x["_venc"]) else f'<div class="r"><div></div><div class="v">—</div><div>CAPITAL</div>'
                         f'<div class="n">{dinero(x["_importe"], mon)}</div><div></div></div>')
            continue
        atr = not x["_pagado"] and pd.notna(x["_venc"]) and x["_venc"].to_period("M") < pd.Timestamp(hoy).to_period("M")
        tag = ('<span class="iv-tag p">pagado</span>' if x["_pagado"] else
               '<span class="iv-tag a">atrasado</span>' if atr else '<span class="iv-tag f">a pagar</span>')
        nombre_c = "INTERESES" if x["tipo"] == INTERES else "DEVOLUCIÓN DE CAPITAL"
        filas.append(f'<div class="r{" ok" if x["_pagado"] else ""}"><div>{x["_numero"]}</div><div class="v">{v}</div>'
                     f'<div>{nombre_c}</div><div class="n">{dinero(x["_importe"], mon)}</div><div class="e">{tag}</div></div>')
    filas.append(f'<div class="r tot"><div></div><div></div><div>TOTAL (capital {dinero(e["capital"], mon)} + intereses '
                 f'{dinero(e["intereses"], mon)})</div><div class="n">{dinero(e["total"], mon)}</div><div></div></div></div>')
    st.markdown("".join(filas), unsafe_allow_html=True)
    pend = m[(m["tipo"] != APORTE) & ~m["_pagado"]].sort_values(["_venc", "_numero"], na_position="last")
    c1, c2 = st.columns(2)
    with c1.popover("Registrar pago", icon=":material/payments:", use_container_width=True):
        if pend.empty:
            st.caption("No queda nada por pagar.")
        else:
            op = {r_["id"]: f"{'Interés' if r_['tipo'] == INTERES else 'Capital'} N° {r_['_numero']} · "
                            f"{dinero(r_['_importe'], mon)}" + (f" · {r_['_venc']:%m/%Y}" if pd.notna(r_["_venc"]) else "")
                  for _, r_ in pend.iterrows()}
            cual = st.selectbox("Cuota", list(op), format_func=lambda k: op[k], key=f"iv_pg_{iid}")
            fp = st.date_input("Fecha de pago", value=hoy, format="DD/MM/YYYY", key=f"iv_pgf_{iid}")
            imp = st.number_input("Importe pagado", min_value=0.0, value=float(pend.set_index("id").loc[cual, "_importe"]),
                                  step=10.0, format="%.2f", key=f"iv_pgi_{iid}_{cual}")
            if st.button("Confirmar pago", type="primary", key=f"iv_pgok_{iid}"):
                m2, err = marcar_pago(ctx["leer"](TABLA_MOV), cual, fecha_pago=fp, importe=imp)
                _guardar(st, ctx, [(TABLA_MOV, m2)], "Pago registrado.") if not err else st.error(err)
        pag = m[(m["tipo"] != APORTE) & m["_pagado"]].sort_values("_numero")
        if len(pag):
            op2 = {r_["id"]: f"N° {r_['_numero']} · {dinero(r_['_importe'], mon)}" for _, r_ in pag.iterrows()}
            cual2 = st.selectbox("Deshacer un pago", ["—"] + list(op2), format_func=lambda k: op2.get(k, "—"),
                                 key=f"iv_des_{iid}")
            if cual2 != "—" and st.button("Marcar como no pagada", key=f"iv_desok_{iid}"):
                m2, err = marcar_pago(ctx["leer"](TABLA_MOV), cual2, pagado=False)
                _guardar(st, ctx, [(TABLA_MOV, m2)], "Pago deshecho.") if not err else st.error(err)
    with c2.popover("Editar inversor", icon=":material/edit:", use_container_width=True):
        k = f"iv_ed_{iid}"
        nom = st.text_input("Nombre", value=i["nombre"], key=f"{k}_n")
        ini = st.date_input("Inicio", value=i["_inicio"].date() if pd.notna(i["_inicio"]) else None,
                            format="DD/MM/YYYY", key=f"{k}_i", help="Mueve los vencimientos de los intereses.")
        est = st.selectbox("Estado", ESTADOS, index=ESTADOS.index(i["estado"]), key=f"{k}_e")
        cont = st.text_input("Contacto", value=i["contacto"], key=f"{k}_c")
        obs = st.text_area("Observaciones", value=i["observaciones"], key=f"{k}_o", height=70)
        if st.button("Guardar", type="primary", key=f"{k}_g"):
            i2, err = editar_inversor(ctx["leer"](TABLA), iid, {"nombre": nom, "fecha_inicio": ini, "estado": est,
                                                                "contacto": cont, "observaciones": obs})
            _guardar(st, ctx, [(TABLA, i2)], "Inversor actualizado.") if not err else st.error(err)
        st.divider()
        ap = st.number_input("Sumar capital", min_value=0.0, step=1000.0, format="%.2f", key=f"{k}_ap")
        if st.button("Agregar aporte", key=f"{k}_apok", help="Recalcula los intereses que faltan y la devolución"):
            m2, err = agregar_aporte(ctx["leer"](TABLA), ctx["leer"](TABLA_MOV), iid, ap, hoy)
            _guardar(st, ctx, [(TABLA_MOV, m2)], "Aporte agregado.") if not err else st.error(err)
        st.divider()
        if st.button("Borrar inversor", icon=":material/delete:", key=f"{k}_del"):
            i2, m2 = borrar_inversor(ctx["leer"](TABLA), ctx["leer"](TABLA_MOV), iid)
            _guardar(st, ctx, [(TABLA, i2), (TABLA_MOV, m2)], "Inversor borrado.")


def _render_proyeccion(st: Any, inv: pd.DataFrame, mov: pd.DataFrame, ctx: dict[str, Any]) -> None:
    hoy = ctx["hoy"]
    meses = st.segmented_control("Horizonte", [6, 12, 24], default=12, key="iv_hor",
                                 format_func=lambda n: f"{n} meses") or 12
    hay = False
    for mon in MONEDAS:
        p = proyeccion(inv, mov, int(meses), hoy, mon)
        if p.empty or p["Total"].sum() <= 0:
            continue
        hay = True
        tot = float(p["Total"].sum())
        _kpis(st, [(f"Compromisos en {meses} meses ({mon})", dinero(tot, mon, 0), "intereses + capital a devolver", ""),
                   ("Intereses", dinero(p["Intereses"].sum(), mon, 0), "", ""),
                   ("Capital a devolver", dinero(p["Capital a devolver"].sum(), mon, 0), "", ""),
                   ("Mes más pesado", dinero(p["Total"].max(), mon, 0),
                    _mes(p.loc[p["Total"].idxmax(), "_mes"]) if p.loc[p["Total"].idxmax(), "_mes"] else "atrasado", "")])
        graf = p[p["_mes"] != ""]
        st.bar_chart(pd.DataFrame(graf[["Intereses", "Capital a devolver"]].values, columns=["Intereses", "Capital a devolver"],
                                  index=pd.DatetimeIndex([pd.Period(x, freq="M").to_timestamp() for x in graf["_mes"]],
                                                         name="Mes")), height=260, stack=True)
        vista = p.drop(columns=["_mes"]).copy()
        vista["Mes"] = [_mes(x) if x != "Atrasado" else x for x in vista["Mes"]]
        fmt = "US$ %.2f" if mon == "USD" else "$ %.2f"
        st.dataframe(vista, hide_index=True, use_container_width=True,
                     column_config={c: st.column_config.NumberColumn(c, format=fmt)
                                    for c in ("Intereses", "Capital a devolver", "Total", "Acumulado")})
    if not hay:
        st.info("No hay pagos a inversores por delante.")


def _render_simulador(st: Any, inv: pd.DataFrame, mov: pd.DataFrame, ctx: dict[str, Any]) -> None:
    hoy = ctx["hoy"]
    c1, c2, c3, c4 = st.columns(4)
    mon = c1.selectbox("Moneda", MONEDAS, key="iv_s_mon", format_func=lambda m: "Dólares" if m == "USD" else "Pesos")
    cap = c2.number_input("Capital", min_value=0.0, value=10000.0, step=1000.0, format="%.2f", key="iv_s_cap")
    tasa = c3.number_input("Interés mensual (%)", min_value=0.0, value=1.0, step=0.1, format="%.2f", key="iv_s_tasa")
    plazo = c4.number_input("Plazo (meses)", min_value=1, value=12, step=1, key="iv_s_plazo")
    s = simular(cap, tasa, int(plazo), pd.Timestamp(hoy).replace(day=1))
    r = resumen(inv, mov, hoy)["por_moneda"].get(mon, {})
    _kpis(st, [("Interés por mes", dinero(s["cuota"], mon), f"{tasa:.2f}% mensual", ""),
               ("Intereses en el plazo", dinero(s["intereses"], mon), f"{s['costo_total']:.1f}% del capital", ""),
               ("Total a devolver", dinero(s["total"], mon), f"capital al mes {int(plazo)}", ""),
               ("Tasa anual", f"{s['tna']:.1f}% TNA", f"{s['tea']:.1f}% efectiva anual", ""),
               ("Intereses por mes con este inversor", dinero(r.get("interes_mensual", 0.0) + s["cuota"], mon),
                f"hoy {dinero(r.get('interes_mensual', 0.0), mon)}", "")])
    fmt = "US$ %.2f" if mon == "USD" else "$ %.2f"
    st.dataframe(s["cronograma"], hide_index=True, use_container_width=True,
                 column_config={c: st.column_config.NumberColumn(c, format=fmt) for c in ("Interés", "Capital", "Total del mes")})


def _render_prospectos(st: Any, inv: pd.DataFrame, mov: pd.DataFrame, ctx: dict[str, Any]) -> None:
    hoy = ctx["hoy"]
    with st.form("iv_prosp", clear_on_submit=True):
        c1, c2, c3 = st.columns([1.5, 1, 1])
        nombre = c1.text_input("Nombre", key="iv_p_nombre")
        est = c2.selectbox("Estado", [PROSPECTO, SIN_RESPUESTA], key="iv_p_est")
        pot = c3.number_input("Monto posible", min_value=0.0, step=1000.0, format="%.2f", key="iv_p_pot")
        c4, c5 = st.columns([1, 2])
        mon = c4.selectbox("Moneda", MONEDAS, key="iv_p_mon", format_func=lambda m: "Dólares" if m == "USD" else "Pesos")
        obs = c5.text_input("Nota", key="iv_p_obs")
        ok = st.form_submit_button("Agregar prospecto", use_container_width=True)
    if ok:
        i2, m2, err = alta_inversor(*_crudo(ctx), nombre=nombre, estado=est, moneda=mon, monto_potencial=pot,
                                    observaciones=obs)
        _guardar(st, ctx, [(TABLA, i2)], f"{nombre.upper()} agregado.") if not err else st.error(err)
    p = inv[inv["estado"].isin([PROSPECTO, SIN_RESPUESTA, DESCARTADO])]
    if p.empty:
        st.info("No hay prospectos cargados.")
        return
    for _, x in p.sort_values(["estado", "nombre"]).iterrows():
        with st.container(border=True):
            a, b = st.columns([3, 1.2], vertical_alignment="center")
            a.markdown(f"**{x['nombre']}** · {x['estado']}"
                       + (f" · posible {dinero(x['_potencial'], x['moneda'], 0)}" if x["_potencial"] else "")
                       + (f"  \n{x['observaciones']}" if x["observaciones"] else ""))
            with b.popover("Actualizar", use_container_width=True):
                k = f"iv_pr_{x['id']}"
                est2 = st.selectbox("Estado", [PROSPECTO, SIN_RESPUESTA, DESCARTADO],
                                    index=[PROSPECTO, SIN_RESPUESTA, DESCARTADO].index(x["estado"]), key=f"{k}_e")
                obs2 = st.text_input("Nota", value=x["observaciones"], key=f"{k}_o")
                if st.button("Guardar", key=f"{k}_g"):
                    i2, err = editar_inversor(ctx["leer"](TABLA), x["id"], {"estado": est2, "observaciones": obs2})
                    _guardar(st, ctx, [(TABLA, i2)], "Prospecto actualizado.") if not err else st.error(err)
                st.divider()
                st.caption("Si invirtió:")
                cap = st.number_input("Capital", min_value=0.0, value=float(x["_potencial"]), step=1000.0, key=f"{k}_c")
                tasa = st.number_input("Interés mensual (%)", min_value=0.0, value=1.0, step=0.1, key=f"{k}_t")
                plazo = st.number_input("Plazo (meses)", min_value=1, value=12, step=1, key=f"{k}_p")
                ini = st.date_input("Inicio", value=pd.Timestamp(hoy).replace(day=1).date(), format="DD/MM/YYYY",
                                    key=f"{k}_i")
                if st.button("Pasar a inversor", type="primary", key=f"{k}_a"):
                    i2, m2, err = activar(*_crudo(ctx), x["id"], capital=cap, tasa_mensual=tasa, plazo=int(plazo),
                                          inicio=ini, moneda=x["moneda"])
                    _guardar(st, ctx, [(TABLA, i2), (TABLA_MOV, m2)], f"{x['nombre']} ya es inversor.") if not err \
                        else st.error(err)


def _render_importar(st: Any, inv: pd.DataFrame, mov: pd.DataFrame, ctx: dict[str, Any]) -> None:
    arch = st.file_uploader("Excel con la hoja «INVERSIÓN» (descargado de Sheets)", type=["xlsx"], key="iv_arch")
    if arch is None:
        return
    try:
        bloques = leer_planilla(arch.getvalue())
    except Exception as exc:
        st.error(f"No pude leer el archivo ({type(exc).__name__}).")
        return
    if not bloques:
        st.warning("No encontré inversores (busco un nombre con CAPITAL e INTERESES al lado).")
        return
    mon = st.selectbox("Los importes están en", MONEDAS, key="iv_imp_mon",
                       format_func=lambda m: "Dólares" if m == "USD" else "Pesos")
    for b in bloques:
        if b["estado"] == ACTIVO:
            st.markdown(f"**{b['nombre']}** · capital {dinero(sum(b['capitales']), mon)} · {len(b['intereses'])} intereses "
                        f"({b['pagados']} pagados)")
        else:
            st.markdown(f"**{b['nombre']}** · {b['estado']}" + (f" · {b['nota']}" if b["nota"] else ""))
    if st.button(f"Importar {len(bloques)}", type="primary", key="iv_imp_ok", icon=":material/upload:"):
        i2, m2, n, omit = importar(*_crudo(ctx), bloques, moneda=mon, hoy=ctx["hoy"])
        _guardar(st, ctx, [(TABLA, i2), (TABLA_MOV, m2)],
                 f"Importados {n}." + (f" Ya estaban: {', '.join(omit)}." if omit else "")
                 + " Revisá el mes de inicio de cada inversor en «Inversores».")


def excel(inv: pd.DataFrame, mov: pd.DataFrame, hoy: date | None = None) -> bytes:
    filas = []
    for _, i in inv[inv["estado"] == ACTIVO].iterrows():
        e = estado_inversor(i, mov, hoy)
        filas.append({"Inversor": i["nombre"], "Moneda": i["moneda"], "Capital": e["capital"],
                      "Interés mensual": e["interes_mensual"], "% mensual": round(e["tasa_efectiva"], 2),
                      "Intereses totales": e["intereses"], "Pagados": e["intereses_pagados"],
                      "Cuotas pagadas": f"{e['cuotas_pagadas']}/{e['cuotas']}", "Falta pagar": e["deuda"],
                      "Atrasado": e["atrasado"]})
    crono = mov[mov["inversor_id"].isin(inv["id"])].merge(inv[["id", "nombre", "moneda"]], left_on="inversor_id",
                                                           right_on="id", suffixes=("", "_i"))
    crono = pd.DataFrame({"Inversor": crono["nombre"], "Concepto": crono["tipo"], "N°": crono["_numero"],
                          "Vence": crono["_venc"].dt.strftime("%d/%m/%Y"), "Moneda": crono["moneda"],
                          "Importe": crono["_importe"], "Pagado": crono["_pagado"].map({True: "Sí", False: "No"}),
                          "Fecha de pago": crono["fecha_pago"]})
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        pd.DataFrame(filas).to_excel(w, sheet_name="Inversores", index=False)
        crono.to_excel(w, sheet_name="Cronograma", index=False)
        for mon in MONEDAS:
            p = proyeccion(inv, mov, 24, hoy, mon)
            if len(p) and p["Total"].sum() > 0:
                p.drop(columns=["_mes"]).to_excel(w, sheet_name=f"Proyección {mon}", index=False)
    return buf.getvalue()
