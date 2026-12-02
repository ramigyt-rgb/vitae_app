"""Caja VMR + Banco Macro VMR, juntos (sólo administradores).

Pedido de Ramiro (dic-2026): el Banco Macro VMR vive dentro de Caja VMR (pestaña «Banco Macro»; el módulo aparte sale
del menú) y Caja VMR muestra el total de todo VMR: cajas internas + banco, en pesos y dólares aparte.

- **El banco sigue manejándose sólo con su extracto** (Excel/PDF): sus débitos y créditos quedan en el banco.
- **Pases entre cuentas**: los movimientos del extracto que pueden ser plata que va o viene de una caja (créditos
  «entre cuentas propias» —4333/4334/4604—, depósitos, extracciones, Mercado Pago) se proponen en «Pases con las
  cajas»; Ramiro elige la caja (o «otra cuenta» / «no es un pase») y confirma. Al confirmar se anota en la caja el
  movimiento contrario como **transferencia** (``[BANCO:<clave>]`` en observaciones), o se vincula uno que ya estaba
  cargado. Así el total no cuenta dos veces la misma plata. Las decisiones quedan en ``caja_vmr_pases``.
- **Total VMR**: saldo inicial, entradas, salidas y saldo = cajas + banco; los pases confirmados no son entradas ni
  salidas (igual que las transferencias entre cajas).
- **Análisis VMR**: ingresos por origen y egresos por destino mes a mes (cajas + banco, sin los pases), flujo neto y
  liquidez a fin de mes.
"""
from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable

import pandas as pd

BANCO = "Banco Macro"
TABLA_BANCO = "banco_macro_vmr"
TABLA_CAJA = "caja_vmr"
TABLA_PASES = "caja_vmr_pases"
COLS_PASES = ["banco_clave", "fecha", "importe", "concepto", "decision", "caja", "usuario", "el"]
OTRA_CUENTA, NO_ES_PASE = "Otra cuenta (no es de Caja VMR)", "No es un pase"
MARCA = "[BANCO:"
_PALABRAS = ("DEPOSITO", "DEP EFECT", "EXTRACC", "RETIRO", "CAJERO", "ATM", "MERCADO PAGO", "MERCADOPAGO",
             "MERCADO LIBRE", "MERCADOLIBRE")
DIAS_VINCULO = 5

@dataclass(frozen=True)
class Conjunto:
    """Una caja con su banco (Caja VMR + Banco Macro VMR; Caja VM + Banco Galicia VM)."""
    banco: str
    tabla_banco: str
    tabla_caja: str
    tabla_pases: str
    nombre_caja: str
    empresa: str

    @property
    def otra_cuenta(self) -> str:
        return f"Otra cuenta (no es de {self.nombre_caja})"


VMR = Conjunto(banco=BANCO, tabla_banco=TABLA_BANCO, tabla_caja=TABLA_CAJA, tabla_pases=TABLA_PASES,
               nombre_caja="Caja VMR", empresa="VMR")
VM = Conjunto(banco="Banco Galicia", tabla_banco="banco_galicia_vm", tabla_caja="caja_vm", tabla_pases="caja_vm_pases",
              nombre_caja="Caja VM", empresa="VM")
CONJUNTOS = {c.tabla_caja: c for c in (VMR, VM)}


def conjunto(tabla_caja: str) -> Conjunto:
    return CONJUNTOS.get(str(tabla_caja or "").lower(), VMR)


ORIGENES = ["Obras sociales", "Círculo Médico", "Transferencias recibidas", "Efectivo", "Efectivo medicación", "Mercado Pago",
            "Medicación (Mercado Pago)", "Fondo de emergencia", "Desde otras cuentas", "Vitae Medicina Reproductiva",
            "Otros ingresos"]
DESTINOS = ["Proveedores", "Sueldos", "Impuestos (ARCA)", "Impuestos (DGR)", "Servicios", "Gastos bancarios", "Transferencias enviadas", "Cheques", "Préstamos",
            "Tarjeta de crédito", "Embargos", "Devoluciones del fondo", "A otras cuentas", "Otros egresos"]


def _txt(v: Any) -> str:
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    return str(v).strip()


def _norm(v: Any) -> str:
    t = unicodedata.normalize("NFKD", _txt(v)).encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", t)


def _mes(f: Any) -> str:
    ts = pd.to_datetime(f, errors="coerce")
    return f"{ts:%Y-%m}" if pd.notna(ts) else ""


# ---------------------------------------------------------------------------
# Banco: resumen del mes y saldos
# ---------------------------------------------------------------------------
def vinculadas(raw_caja: pd.DataFrame | None) -> set[str]:
    """Claves del extracto ya anotadas en alguna caja como pase."""
    out: set[str] = set()
    if not isinstance(raw_caja, pd.DataFrame) or raw_caja.empty:
        return out
    for c in raw_caja.columns:
        for v in raw_caja[c].astype(str):
            if MARCA in v:
                out.update(re.findall(r"\[BANCO:([^\]]+)\]", v))
    return out


def saldo_al(m: pd.DataFrame, hasta: pd.Timestamp) -> float:
    """Saldo del banco al final del día ``hasta`` (el de la última línea del extracto hasta esa fecha)."""
    if m.empty:
        return 0.0
    x = m[m["fecha"] <= hasta]
    if x.empty:
        p = m.iloc[0]
        return round(float(p["saldo"]) - float(p["importe"]), 2)
    return round(float(x.iloc[-1]["saldo"]), 2)


def resumen_banco(m: pd.DataFrame, mes: str, pases: set[str] | None = None) -> dict[str, float]:
    """Mes del banco: saldo inicial y final del extracto, entradas y salidas sin los pases ya anotados en una caja."""
    pases = pases or set()
    if m.empty:
        return {"inicial": 0.0, "entradas": 0.0, "salidas": 0.0, "saldo": 0.0, "movimientos": 0,
                "pases_entrada": 0.0, "pases_salida": 0.0, "hay": False}
    ini = pd.Period(mes, freq="M").start_time
    fin = pd.Period(mes, freq="M").end_time
    x = m[(m["fecha"] >= ini) & (m["fecha"] <= fin) & ~m["inicial"]]
    es_pase = x["clave"].isin(pases)
    op = x[~es_pase]
    pa = x[es_pase]
    return {"inicial": saldo_al(m, ini - pd.Timedelta(seconds=1)), "saldo": saldo_al(m, fin),
            "entradas": round(float(op.loc[op["importe"] > 0, "importe"].sum()), 2),
            "salidas": round(float(-op.loc[op["importe"] < 0, "importe"].sum()), 2),
            "pases_entrada": round(float(pa.loc[pa["importe"] > 0, "importe"].sum()), 2),
            "pases_salida": round(float(-pa.loc[pa["importe"] < 0, "importe"].sum()), 2),
            "movimientos": int(len(x)), "hay": True}


def total_vmr(d: pd.DataFrame, m: pd.DataFrame, mes: str, cajas: list[str], pases: set[str]) -> dict[str, Any]:
    """Total de VMR en pesos: cajas internas + banco (los pases y transferencias no son entradas ni salidas)."""
    from vitae.modulos import caja as cj

    c = cj.resumen_total(d, mes, "ARS", cajas)
    b = resumen_banco(m, mes, pases)
    return {"inicial": round(c["inicial"] + b["inicial"], 2), "entradas": round(c["entradas"] + b["entradas"], 2),
            "salidas": round(c["salidas"] + b["salidas"], 2), "saldo": round(c["saldo"] + b["saldo"], 2),
            "movimientos": c["movimientos"] + b["movimientos"], "cajas": c, "banco": b}


def tarjeta_banco_html(b: dict[str, Any], pendientes: int, total: float, cfg: Conjunto = VMR) -> str:
    """La tarjeta del banco para la distribución del Total VMR (mismo estilo que las cajas)."""
    from vitae.modulos import caja as cj

    pct = (b["saldo"] / total * 100) if abs(total) > 0.004 else 0.0
    lineas = [f'<div><span>Entradas</span><b class="e">{cj.pesos(b["entradas"])}</b></div>',
              f'<div><span>Salidas</span><b class="s">{cj.pesos(b["salidas"])}</b></div>']
    neto = b["pases_entrada"] - b["pases_salida"]
    if b["pases_entrada"] or b["pases_salida"]:
        lineas.append(f'<div><span>Pases con cajas</span><b>{"+" if neto >= 0 else "−"}{cj.pesos(abs(neto))}</b></div>')
    if pendientes:
        lineas.append(f'<div class="sep"><span>Pases para confirmar</span><b class="s">{pendientes}</b></div>')
    return (f'<div class="cj-caja" style="border-top-color:{COLOR}"><div class="n"><i style="background:{COLOR}"></i>'
            f'{cfg.banco}<em>{pct:.0f}%</em></div><div class="v">{cj.pesos(b["saldo"])}</div>'
            f'<div class="d">{"".join(lineas)}</div></div>')


COLOR = "#2F5D8C"


def con_banco_html(html_cajas: str, b: dict[str, Any], tot_cajas: float, pendientes: int, titulo: str,
                   cfg: Conjunto = VMR) -> str:
    """Agrega el banco a la distribución de Caja VMR: el título pasa a ser el total de VMR (cajas + banco)."""
    from vitae.modulos import caja as cj

    total = tot_cajas + b["saldo"]
    h = html_cajas
    # título: el total con el banco
    h = re.sub(r'(<div class="cj-dist-cab"><b>)[^·<]+· [^·<]+', lambda m_: f'{m_.group(1)}{titulo} · {cj.pesos(total)}', h,
               count=1)
    # barra: el banco al final (las cajas ya vienen calculadas sobre el total con el banco: ``otro_saldo``)
    ocupado = sum(float(w) for w in re.findall(r'<i style="width:([\d.]+)%', h))
    ancho = max(100.0 - ocupado, 0.0) if b["saldo"] > 0 else 0.0
    h = h.replace('</div><div class="cj-cajas">',
                  f'<i style="width:{ancho:.2f}%;background:{COLOR}" title="{cfg.banco}"></i></div><div class="cj-cajas">', 1)
    # tarjeta del banco al final
    return h[: h.rfind("</div></div>")] + tarjeta_banco_html(b, pendientes, total, cfg) + "</div></div>"


# ---------------------------------------------------------------------------
# Pases entre el banco y las cajas
# ---------------------------------------------------------------------------
def normalizar_pases(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    for c in COLS_PASES:
        if c not in x.columns:
            x[c] = ""
    return x[COLS_PASES].astype(object).where(lambda v: v.notna(), "").map(_txt).reset_index(drop=True)


def es_candidato(r: dict[str, Any] | pd.Series) -> bool:
    from vitae.modulos import banco_macro as bm

    if r.get("rubro") == bm.R_PROPIA:
        return True
    t = _norm(r.get("concepto"))
    return any(p in t for p in _PALABRAS)


def candidatos(m: pd.DataFrame, raw_caja: pd.DataFrame | None, raw_pases: pd.DataFrame | None) -> pd.DataFrame:
    """Movimientos del extracto que pueden ser pases con una caja y todavía no se resolvieron."""
    if m.empty:
        return m.iloc[0:0]
    hechos = vinculadas(raw_caja) | set(normalizar_pases(raw_pases)["banco_clave"])
    x = m[~m["inicial"] & m["clave"].ne("") & ~m["clave"].isin(hechos)]
    x = x[[es_candidato(r) for r in x.to_dict("records")]]
    return x.sort_values("fecha", ascending=False)


def sugerir_caja(mov: dict[str, Any]) -> str:
    """Caja más probable para un pase (se puede cambiar)."""
    from vitae.modulos import caja as cj

    t = _norm(mov.get("concepto"))
    if "MERCADO" in t:
        return cj.MERCADO_PAGO
    return cj.EFECTIVO


def ya_cargados(d: pd.DataFrame, mov: dict[str, Any], caja: str, raw_caja: pd.DataFrame | None = None) -> pd.DataFrame:
    """Movimientos de la caja que pueden ser este mismo pase (mismo importe, al revés, ±5 días, sin vincular)."""
    if d.empty:
        return d
    importe = abs(float(mov["importe"]))
    f = pd.to_datetime(mov["fecha"])
    col = "_salida" if float(mov["importe"]) > 0 else "_entrada"  # entró al banco → salió de la caja
    x = d[(d["_cuenta"] == caja) & ~d["_inicial"] & ~d["_es_frasco"] & ((d[col] - importe).abs() < 0.01)
          & (d["_moneda"] == "ARS") & d["_fecha"].notna()
          & ((d["_fecha"] - f).abs() <= pd.Timedelta(days=DIAS_VINCULO))]
    if len(x):
        x = x[~x["_obs"].astype(str).str.contains(re.escape(MARCA), regex=True)]
    return x


def confirmar_pase(raw_caja: pd.DataFrame | None, raw_pases: pd.DataFrame | None, mov: dict[str, Any], caja: str, *,
                   usuario: str, vincular: int | None = None, ahora: str = "", cfg: Conjunto = VMR
                   ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Anota (o vincula) en la caja el pase del banco. ``mov``: una fila de ``banco_macro.movimientos``.
    Si entró plata al banco, salió de la caja; si salió del banco, entró en la caja. Va como transferencia."""
    from vitae.modulos import caja as cj

    raw = raw_caja.copy() if isinstance(raw_caja, pd.DataFrame) else pd.DataFrame()
    clave = _txt(mov["clave"])
    if clave in vinculadas(raw):
        raise ValueError("Ese movimiento del banco ya está anotado en una caja.")
    importe = abs(float(mov["importe"]))
    marca = f"[BANCO:{clave}]"
    entro_al_banco = float(mov["importe"]) > 0
    if vincular is not None:
        out, cols = cj.asegurar_columnas(raw, ())
        obs = _txt(out.at[vincular, cols["observaciones"]])
        out.at[vincular, cols["observaciones"]] = f"{obs} {marca}".strip()
        out.at[vincular, cols["categoria"]] = cj.TRANSFERENCIA  # ya no es entrada ni salida del total
    else:
        b = cfg.banco.upper()
        concepto = f"PASE A {b}" if entro_al_banco else f"PASE DESDE {b}"
        if caja == cj.EFECTIVO:
            concepto = f"DEPÓSITO EN {b}" if entro_al_banco else f"EXTRACCIÓN {b}"
        out = cj.fila_nueva(raw, fecha=mov["fecha"], concepto=concepto,
                            salida=importe if entro_al_banco else 0.0, entrada=0.0 if entro_al_banco else importe,
                            medio="Transferencia" if caja != cj.EFECTIVO else "Efectivo",
                            observaciones=f"{marca} {_txt(mov['concepto'])}".strip(), caja=caja,
                            categoria=cj.TRANSFERENCIA)
    p = normalizar_pases(raw_pases)
    p = pd.concat([p, pd.DataFrame([{"banco_clave": clave, "fecha": f"{pd.to_datetime(mov['fecha']):%Y-%m-%d}",
                                     "importe": f"{float(mov['importe']):.2f}", "concepto": _txt(mov["concepto"]),
                                     "decision": "Vinculado" if vincular is not None else "Anotado", "caja": caja,
                                     "usuario": usuario, "el": ahora or pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")}])],
                  ignore_index=True)
    return out, p


def descartar_pase(raw_pases: pd.DataFrame | None, mov: dict[str, Any], decision: str, *, usuario: str,
                   ahora: str = "") -> pd.DataFrame:
    """«Otra cuenta» o «No es un pase»: queda en el banco y no se vuelve a proponer."""
    p = normalizar_pases(raw_pases)
    return pd.concat([p, pd.DataFrame([{"banco_clave": _txt(mov["clave"]),
                                        "fecha": f"{pd.to_datetime(mov['fecha']):%Y-%m-%d}",
                                        "importe": f"{float(mov['importe']):.2f}", "concepto": _txt(mov["concepto"]),
                                        "decision": decision, "caja": "", "usuario": usuario,
                                        "el": ahora or pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")}])],
                     ignore_index=True)


def deshacer_pase(raw_caja: pd.DataFrame | None, raw_pases: pd.DataFrame | None, clave: str
                  ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Vuelve a proponer el movimiento: saca lo anotado en la caja (o la marca si se había vinculado)."""
    from vitae.modulos import caja as cj

    raw = raw_caja.copy() if isinstance(raw_caja, pd.DataFrame) else pd.DataFrame()
    p = normalizar_pases(raw_pases)
    dec = p[p["banco_clave"] == clave]
    marca = f"[BANCO:{clave}]"
    if len(raw):
        out, cols = cj.asegurar_columnas(raw, ())
        co = cols["observaciones"]
        con = out[co].astype(str).str.contains(re.escape(marca), regex=True)
        if len(dec) and dec.iloc[-1]["decision"] == "Vinculado":
            for i in out.index[con]:
                out.at[i, co] = _txt(out.at[i, co]).replace(marca, "").strip()
                out.at[i, cols["categoria"]] = ""  # vuelve a ser entrada / salida
        else:
            out = out[~con].reset_index(drop=True)
        raw = out
    return raw, p[p["banco_clave"] != clave].reset_index(drop=True)


# ---------------------------------------------------------------------------
# Análisis en conjunto
# ---------------------------------------------------------------------------
def _origen_banco(rubro: str) -> str:
    from vitae.modulos import banco_macro as bm

    return {bm.R_OS: "Obras sociales", bm.R_TR_IN: "Transferencias recibidas", bm.R_CMS: "Círculo Médico",
            bm.R_PROPIA: "Desde otras cuentas", bm.R_VMR: "Vitae Medicina Reproductiva"}.get(rubro, "Otros ingresos")


def _destino_banco(rubro: str) -> str:
    from vitae.modulos import banco_macro as bm

    if rubro in bm.COSTO_BANCARIO:
        return "Gastos bancarios"
    return {bm.R_ARCA: "Impuestos (ARCA)", bm.R_TR_OUT: "Transferencias enviadas", bm.R_CHEQUE: "Cheques",
            bm.R_PRESTAMO: "Préstamos", bm.R_TARJETA: "Tarjeta de crédito", bm.R_EMBARGO: "Embargos",
            bm.R_PROPIA: "A otras cuentas", bm.R_PROVEEDOR: "Proveedores", bm.R_SUELDOS: "Sueldos",
            bm.R_DGR: "Impuestos (DGR)", bm.R_SERVICIOS: "Servicios",
            bm.R_VMR: "Vitae Medicina Reproductiva"}.get(rubro, "Otros egresos")


def _origen_caja(cuenta: str, frasco: str) -> str:
    from vitae.modulos import caja as cj

    if cuenta == cj.EFECTIVO:
        return "Efectivo medicación" if frasco == cj.EFECTIVO_MEDICACION else "Efectivo"
    return {cj.MERCADO_PAGO: "Mercado Pago", cj.MEDICACION: "Medicación (Mercado Pago)",
            cj.EMERGENCIA: "Fondo de emergencia"}.get(cuenta, "Otros ingresos")


def _destino_caja(concepto: str, obs: str, cuenta: str) -> str:
    from vitae.modulos import caja as cj

    t = _norm(f"{concepto} {obs}")
    if "[CC:" in t:
        return "Proveedores"
    if cuenta == cj.EMERGENCIA or t.startswith("DEVOLUCION A"):
        return "Devoluciones del fondo"
    if re.search(r"\b(AFIP|ARCA|F ?931|IVA|GANANCIAS|DGR|RENTAS|TISH)\b", t):
        return "Impuestos (ARCA)"
    return "Otros egresos"


def flujo(d: pd.DataFrame, m: pd.DataFrame, pases: set[str], cfg: Conjunto = VMR) -> pd.DataFrame:
    """Un renglón por movimiento real de VMR (cajas + banco), en pesos, sin saldos iniciales, transferencias entre
    cajas, frascos ni pases: fecha, mes, origen (cajas internas o banco), tipo (ingreso/egreso), categoría, importe."""
    filas: list[dict[str, Any]] = []
    if not d.empty:
        x = d[~d["_inicial"] & ~d["_es_frasco"] & ~d["_transferencia"] & (d["_moneda"] == "ARS") & d["_fecha"].notna()]
        for r in x.to_dict("records"):
            frasco = _txt(r.get("_frasco"))
            if r["_entrada"] > 0.004:
                filas.append({"fecha": r["_fecha"], "cuenta": r["_cuenta"], "tipo": "Ingreso",
                              "categoria": _origen_caja(r["_cuenta"], frasco), "importe": float(r["_entrada"]),
                              "concepto": r["_concepto"]})
            if r["_salida"] > 0.004:
                filas.append({"fecha": r["_fecha"], "cuenta": r["_cuenta"], "tipo": "Egreso",
                              "categoria": _destino_caja(r["_concepto"], r.get("_obs", ""), r["_cuenta"]),
                              "importe": float(r["_salida"]), "concepto": r["_concepto"]})
    if not m.empty:
        x = m[~m["inicial"] & ~m["clave"].isin(pases)]
        for r in x.to_dict("records"):
            imp = float(r["importe"])
            if abs(imp) < 0.005:
                continue
            filas.append({"fecha": r["fecha"], "cuenta": cfg.banco, "tipo": "Ingreso" if imp > 0 else "Egreso",
                          "categoria": _origen_banco(r["rubro"]) if imp > 0 else _destino_banco(r["rubro"]),
                          "importe": abs(imp), "concepto": r["concepto"]})
    if not filas:
        return pd.DataFrame(columns=["fecha", "mes", "cuenta", "tipo", "categoria", "importe", "concepto"])
    f = pd.DataFrame(filas)
    f["fecha"] = pd.to_datetime(f["fecha"])
    f["mes"] = f["fecha"].dt.strftime("%Y-%m")
    return f.sort_values("fecha").reset_index(drop=True)


def por_categoria(f: pd.DataFrame, tipo: str) -> pd.DataFrame:
    """Meses (filas) × categorías (columnas) + Total."""
    orden = ORIGENES if tipo == "Ingreso" else DESTINOS
    x = f[f["tipo"] == tipo]
    if x.empty:
        return pd.DataFrame()
    p = x.pivot_table(index="mes", columns="categoria", values="importe", aggfunc="sum").fillna(0.0)
    p = p[[c for c in orden if c in p.columns] + [c for c in p.columns if c not in orden]]
    p["Total"] = p.sum(axis=1)
    return p.sort_index()


def mensual(f: pd.DataFrame, d: pd.DataFrame, m: pd.DataFrame, cajas: list[str], pases: set[str]) -> pd.DataFrame:
    """Mes a mes: ingresos, egresos, neto y saldo a fin de mes (cajas, banco y total)."""
    from vitae.modulos import caja as cj

    meses_ = sorted(set(f["mes"]) | ({_mes(x) for x in m["fecha"]} if not m.empty else set()) - {""})
    filas = []
    for mes in meses_:
        ing = float(f.loc[(f["mes"] == mes) & (f["tipo"] == "Ingreso"), "importe"].sum())
        egr = float(f.loc[(f["mes"] == mes) & (f["tipo"] == "Egreso"), "importe"].sum())
        sc = cj.resumen_total(d, mes, "ARS", cajas)["saldo"] if not d.empty else 0.0
        sb = resumen_banco(m, mes, pases)["saldo"] if not m.empty else 0.0
        filas.append({"Mes": mes, "Ingresos": ing, "Egresos": egr, "Neto": ing - egr, "Saldo cajas": sc,
                      "Saldo banco": sb, "Saldo total": sc + sb})
    return pd.DataFrame(filas)


def excel(f: pd.DataFrame, men: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        men.to_excel(w, sheet_name="Mes a mes", index=False)
        por_categoria(f, "Ingreso").to_excel(w, sheet_name="Ingresos por origen")
        por_categoria(f, "Egreso").to_excel(w, sheet_name="Egresos por destino")
        (f.assign(fecha=f["fecha"].dt.strftime("%d/%m/%Y"))
         .rename(columns={"fecha": "Fecha", "mes": "Mes", "cuenta": "Cuenta", "tipo": "Tipo", "categoria": "Categoría",
                          "importe": "Importe", "concepto": "Concepto"})
         .to_excel(w, sheet_name="Movimientos", index=False))
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Pantallas
# ---------------------------------------------------------------------------
def leer_banco(leer: Callable[[str], Any], cfg: Conjunto = VMR) -> pd.DataFrame:
    from vitae.modulos import banco_macro as bm

    try:
        raw = leer(cfg.tabla_banco)
    except Exception:
        raw = None
    return bm.movimientos(raw if isinstance(raw, pd.DataFrame) else None)


def _leer(leer: Callable[[str], Any], t: str) -> pd.DataFrame | None:
    try:
        x = leer(t)
        return x if isinstance(x, pd.DataFrame) else None
    except Exception:
        return None


def render_pases(st: Any, *, leer: Callable[[str], Any], guardar: Callable[[str, pd.DataFrame], Any], usuario: str,
                 k: str = "", cfg: Conjunto = VMR) -> None:
    """Movimientos del banco que pueden ser pases con una caja: elegir la caja y confirmar."""
    from vitae.modulos import caja as cj

    k = k or ("vmrp" if cfg is VMR else f"{cfg.tabla_caja}_p")
    TABLA_CAJA, TABLA_PASES, OTRA_CUENTA = cfg.tabla_caja, cfg.tabla_pases, cfg.otra_cuenta  # noqa: N806
    m = leer_banco(leer, cfg)
    raw_caja, raw_pases = _leer(leer, TABLA_CAJA), _leer(leer, TABLA_PASES)
    cand = candidatos(m, raw_caja, raw_pases)
    d = cj.preparar(raw_caja, dolar_por_texto=TABLA_CAJA == "caja_vmr") if isinstance(raw_caja, pd.DataFrame) \
        else pd.DataFrame()
    cajas = cj.cajas_internas(TABLA_CAJA)
    aviso = st.session_state.pop(f"{k}_aviso", None)
    if aviso:
        st.success(aviso)
    if cand.empty:
        st.info("No hay pases del banco para confirmar.")
    for j, mov in enumerate(cand.head(40).to_dict("records")):
        entro = float(mov["importe"]) > 0
        with st.container(border=True):
            st.markdown(f"**{pd.to_datetime(mov['fecha']):%d/%m/%Y}** · {mov['concepto']} · "
                        f"{'entró' if entro else 'salió'} **{cj.pesos(abs(float(mov['importe'])))}**")
            opciones = cajas + [OTRA_CUENTA, NO_ES_PASE]
            sug = sugerir_caja(mov)
            c1, c2 = st.columns([1.4, 1])
            destino = c1.selectbox("Vino de" if entro else "Fue a", opciones, index=opciones.index(sug),
                                   key=f"{k}_dest_{mov['clave']}")
            vincular = None
            if destino in cajas:
                ya = ya_cargados(d, mov, destino)
                if len(ya):
                    ops = ["Anotarlo nuevo"] + [f"Ya está cargado: {r['_fecha']:%d/%m} · {r['_concepto']}"
                                                for _, r in ya.iterrows()]
                    elegido = c2.selectbox("En la caja", ops, index=1, key=f"{k}_vinc_{mov['clave']}")
                    if elegido != ops[0]:
                        vincular = int(ya.index[ops.index(elegido) - 1])
            if st.button("Confirmar", key=f"{k}_ok_{mov['clave']}", type="primary", icon=":material/check:"):
                try:
                    if destino in cajas:
                        nc, np_ = confirmar_pase(raw_caja, raw_pases, mov, destino, usuario=usuario, vincular=vincular,
                                                 cfg=cfg)
                        guardar(TABLA_CAJA, nc)
                        guardar(TABLA_PASES, np_)
                        msg = (f"Vinculado con {destino}." if vincular is not None
                               else f"Anotado en {destino}: {'salida' if entro else 'entrada'} de "
                                    f"{cj.pesos(abs(float(mov['importe'])))}.")
                    else:
                        guardar(TABLA_PASES, descartar_pase(raw_pases, mov, destino, usuario=usuario))
                        msg = "Listo: queda sólo en el banco."
                except ValueError as exc:
                    st.error(str(exc))
                    continue
                st.session_state[f"{k}_aviso"] = msg
                st.rerun()
    p = normalizar_pases(raw_pases)
    if len(p):
        with st.expander(f"Pases resueltos ({len(p)})", icon=":material/history:"):
            v = p.iloc[::-1].head(60)
            elegido = st.selectbox("Pase", list(v["banco_clave"]), key=f"{k}_desh_sel", format_func=lambda c: (
                lambda r: f"{r['fecha']} · {r['concepto']} · {cj.pesos(float(r['importe'] or 0))} → "
                          f"{r['caja'] or r['decision']}")(v.set_index("banco_clave").loc[c]))
            if st.button("Deshacer", key=f"{k}_desh_ok", icon=":material/undo:"):
                nc, np_ = deshacer_pase(raw_caja, raw_pases, elegido)
                guardar(TABLA_CAJA, nc)
                guardar(TABLA_PASES, np_)
                st.session_state[f"{k}_aviso"] = "Pase deshecho: vuelve a proponerse."
                st.rerun()


def render_analisis(st: Any, *, leer: Callable[[str], Any], d: pd.DataFrame, cajas: list[str], k: str,
                    raw_caja: pd.DataFrame | None, hoy: date | None = None, cfg: Conjunto = VMR) -> None:
    """Análisis de todo VMR (o VM) junto: ingresos por origen, egresos por destino, flujo y liquidez."""
    from vitae.core.helpers import nombre_mes_es

    hoy = hoy or date.today()
    m = leer_banco(leer, cfg)
    pases = vinculadas(raw_caja)
    f = flujo(d, m, pases, cfg)
    if f.empty:
        st.info("Todavía no hay movimientos.")
        return
    meses_ = sorted(set(f["mes"]))
    hasta_def = meses_[-1]
    desde_def = meses_[max(0, len(meses_) - 12)]
    c1, c2 = st.columns(2)
    desde = c1.selectbox("Desde", meses_, index=meses_.index(desde_def), format_func=nombre_mes_es, key=f"{k}an_desde")
    hasta = c2.selectbox("Hasta", meses_, index=meses_.index(hasta_def), format_func=nombre_mes_es, key=f"{k}an_hasta")
    if desde > hasta:
        desde, hasta = hasta, desde
    fx = f[(f["mes"] >= desde) & (f["mes"] <= hasta)]
    men = mensual(fx, d, m[(m["fecha"].dt.strftime("%Y-%m") >= desde) & (m["fecha"].dt.strftime("%Y-%m") <= hasta)]
                  if not m.empty else m, cajas, pases)
    vista = st.segmented_control("Ver", ["Mes a mes", "Ingresos por origen", "Egresos por destino"],
                                 default="Mes a mes", key=f"{k}an_vista", label_visibility="collapsed") or "Mes a mes"
    cc = st.column_config
    if vista == "Mes a mes":
        if len(men):
            graf = men.set_index(pd.DatetimeIndex([pd.Period(x, freq="M").to_timestamp() for x in men["Mes"]], name="Mes"))
            st.bar_chart(graf[["Ingresos", "Egresos"]], height=260, color=["#2F7D4F", "#A33B4C"], stack=False)
            v = men.iloc[::-1].copy()
            v["Mes"] = v["Mes"].map(nombre_mes_es)
            st.dataframe(v, hide_index=True, use_container_width=True,
                         column_config={c: cc.NumberColumn(c, format="localized") for c in v.columns if c != "Mes"})
    else:
        tipo = "Ingreso" if vista.startswith("Ingresos") else "Egreso"
        t = por_categoria(fx, tipo)
        if t.empty:
            st.info("No hay movimientos en ese período.")
        else:
            tot = t.drop(columns="Total").sum().sort_values(ascending=False)
            st.bar_chart(tot, height=240, horizontal=True, color="#2F7D4F" if tipo == "Ingreso" else "#A33B4C")
            v = t.iloc[::-1].copy()
            v.index = [nombre_mes_es(x) for x in v.index]
            v.loc["Total del período"] = t.sum()
            st.dataframe(v, use_container_width=True,
                         column_config={c: cc.NumberColumn(c, format="localized") for c in v.columns})
    st.download_button("Descargar Excel", data=excel(fx, men), file_name=f"{cfg.empresa.lower()}_conjunto_{desde}_{hasta}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       icon=":material/download:", key=f"{k}an_xls", on_click="ignore")
