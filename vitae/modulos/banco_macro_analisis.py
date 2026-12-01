"""Banco Macro VMR: análisis del extracto (sin Streamlit; la pantalla está en ``banco_macro_pantalla.py``).

Todo sale de ``banco_macro.movimientos`` (el extracto manda). Las filas armadas por la app (SALDO INICIAL y
MOVIMIENTOS SIN IMPORTAR) no son ingreso ni gasto; las transferencias entre cuentas propias se muestran aparte y no
cuentan como entradas ni salidas «operativas».
"""
from __future__ import annotations

import io
import re
from typing import Any

import pandas as pd

from vitae.modulos import banco_macro as bm

IMPUESTOS = [bm.R_LEY, bm.R_IIBB, bm.R_IVA]
REPETIBLES = [bm.R_LEY, bm.R_IIBB, bm.R_IVA, bm.R_COMISION, bm.R_INTERES]  # no son «duplicados» aunque se repitan
DIAS_SEMANA = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]


# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------
def _pos(v: float) -> float:
    """Sin «-0,00» en pantalla."""
    return float(v) + 0.0


def base(m: pd.DataFrame) -> pd.DataFrame:
    """Movimientos reales (sin saldo inicial ni huecos) con mes, día y si son operativos."""
    cols = ["fecha", "concepto", "importe", "saldo", "rubro", "referencia", "causal", "cuit", "clave", "mes", "dia",
            "dia_semana", "operativo", "contraparte", "tipo_pago"]
    if m is None or m.empty:
        return pd.DataFrame(columns=cols).astype({"importe": float, "saldo": float, "operativo": bool})
    x = m[~m["inicial"].astype(bool)].copy()
    x["importe"] = x["importe"].astype(float)
    x["saldo"] = x["saldo"].astype(float)
    x["mes"] = x["fecha"].dt.strftime("%Y-%m")
    x["dia"] = x["fecha"].dt.day.astype(int)
    x["dia_semana"] = x["fecha"].dt.dayofweek.astype(int)
    x["operativo"] = (~x["rubro"].isin(bm.NO_OPERATIVOS)).astype(bool)
    x["contraparte"] = [contraparte(c, k, r) for c, k, r in zip(x["concepto"], x["cuit"], x["rubro"])]
    # El PDF del banco corta el concepto («TEF DATANET PR OSDE ORG SERV», sin CUIT): si el nombre cortado es el
    # comienzo del de una obra social con CUIT, es esa.
    os_cuit = {bm.obra_social_de(c).upper(): k for c, k, r in zip(x["concepto"], x["cuit"], x["rubro"])
               if r == bm.R_OS and bm._txt(k)}
    def _unir(cp: str, rub: str) -> str:
        if rub != bm.R_OS or re.fullmatch(r"\d{11}", cp) or len(cp) < 6:
            return cp
        cand = {k for n, k in os_cuit.items() if n.startswith(cp)}
        return cand.pop() if len(cand) == 1 else cp
    x["contraparte"] = [_unir(cp, r) for cp, r in zip(x["contraparte"], x["rubro"])]
    x["tipo_pago"] = x["concepto"].map(bm.destino_transferencia)
    return x.reset_index(drop=True)


def contraparte(concepto: Any, cuit: Any, rubro: str) -> str:
    """Clave de quién paga o cobra: el CUIT si está; si no, el nombre que trae el concepto."""
    c = bm._txt(cuit)
    if c:
        return c
    if rubro == bm.R_OS:
        return bm.obra_social_de(concepto).upper()
    if rubro == bm.R_ARCA:
        return "ARCA / AFIP"
    if rubro == bm.R_CHEQUE:
        return "CHEQUES"
    if re.match(r"^\s*TRANSF:\d", bm._txt(concepto)):
        return "TRANSFERENCIA A OTRO BANCO"
    return re.sub(r"\s+", " ", re.sub(r"\d{6,}", "", bm._txt(concepto))).strip().upper()


def nombres(m: pd.DataFrame, arca: pd.DataFrame | None = None, cobros: pd.DataFrame | None = None) -> dict[str, str]:
    """CUIT → nombre: ARCA (emitidas y recibidas), obras sociales elegidas en Cobros y lo que dice el concepto."""
    out: dict[str, str] = {}
    if isinstance(arca, pd.DataFrame) and len(arca):
        try:
            from vitae.modulos import arca as ar

            a = ar.preparar(arca)
            for doc, nom in zip(a["doc_numero"], a["contraparte"]):
                d = re.sub(r"\D", "", bm._txt(doc))
                if len(d) == 11 and bm._txt(nom):
                    out.setdefault(d, bm._txt(nom).upper())
        except Exception:
            pass
    c = bm.normalizar_cobros(cobros)
    for cuit, os_ in zip(c["cuit"], c["obra_social"]):
        if bm._txt(cuit) and bm._txt(os_):
            out[bm._txt(cuit)] = bm._txt(os_).upper()
    if m is not None and len(m):
        for conc, cuit, rub in zip(m["concepto"], m["cuit"], m["rubro"]):
            k = bm._txt(cuit)
            if k and k not in out and rub == bm.R_OS:
                nom = bm.obra_social_de(conc)
                if nom:
                    out[k] = nom.upper()
    return out


def nombre_de(clave: str, nombres_: dict[str, str]) -> str:
    return nombres_.get(clave, clave if not re.fullmatch(r"\d{11}", clave or "") else "")


def periodo(x: pd.DataFrame, desde: str | None = None, hasta: str | None = None) -> pd.DataFrame:
    """Filtra por mes (AAAA-MM, inclusive)."""
    if x.empty:
        return x
    y = x
    if desde:
        y = y[y["mes"] >= desde]
    if hasta:
        y = y[y["mes"] <= hasta]
    return y


def meses_de(x: pd.DataFrame) -> list[str]:
    return sorted(set(x["mes"])) if len(x) else []


# ---------------------------------------------------------------------------
# Saldos
# ---------------------------------------------------------------------------
def saldo_diario(m: pd.DataFrame) -> pd.DataFrame:
    """Un renglón por día calendario (también los días sin movimientos): saldo al cierre y mínimo del día."""
    if m is None or m.empty:
        return pd.DataFrame(columns=["fecha", "saldo", "minimo"])
    g = m.groupby("fecha", sort=True)["saldo"]
    d = pd.DataFrame({"saldo": g.last().astype(float), "minimo": g.min().astype(float)})
    dias = pd.date_range(d.index.min(), d.index.max(), freq="D")
    d = d.reindex(dias)
    d["saldo"] = d["saldo"].ffill()
    d["minimo"] = d["minimo"].fillna(d["saldo"])
    return d.rename_axis("fecha").reset_index()


# ---------------------------------------------------------------------------
# Flujo mensual
# ---------------------------------------------------------------------------
def flujo_mensual(m: pd.DataFrame) -> pd.DataFrame:
    """Mes a mes: entradas y salidas operativas, neto, cuentas propias, costo bancario, impuestos ARCA, saldos."""
    x = base(m)
    cols = ["Mes", "Entradas", "Salidas", "Neto", "Entre cuentas propias", "Costo bancario", "ARCA", "Saldo inicial",
            "Saldo final", "Saldo promedio", "Saldo mínimo", "Días en descubierto", "Movimientos"]
    if x.empty:
        return pd.DataFrame(columns=cols)
    sd = saldo_diario(m)
    sd["mes"] = sd["fecha"].dt.strftime("%Y-%m")
    filas = []
    for mes, y in x.groupby("mes", sort=True):
        op = y[y["operativo"]]
        dias = sd[sd["mes"] == mes]
        primero = y.iloc[0]
        filas.append({
            "Mes": mes,
            "Entradas": float(op.loc[op["importe"] > 0, "importe"].sum()),
            "Salidas": _pos(-op.loc[op["importe"] < 0, "importe"].sum()),
            "Neto": float(op["importe"].sum()),
            "Entre cuentas propias": float(y.loc[~y["operativo"], "importe"].sum()),
            "Costo bancario": _pos(-y.loc[y["rubro"].isin(bm.COSTO_BANCARIO), "importe"].sum()),
            "ARCA": _pos(-y.loc[y["rubro"] == bm.R_ARCA, "importe"].sum()),
            "Saldo inicial": round(float(primero["saldo"] - primero["importe"]), 2),
            "Saldo final": float(y.iloc[-1]["saldo"]),
            "Saldo promedio": float(dias["saldo"].mean()) if len(dias) else 0.0,
            "Saldo mínimo": float(dias["minimo"].min()) if len(dias) else 0.0,
            "Días en descubierto": int((dias["minimo"] < 0).sum()),
            "Movimientos": int(len(y)),
        })
    return pd.DataFrame(filas, columns=cols)


def acumulado(f: pd.DataFrame) -> dict[str, float]:
    """Totales y promedios de un flujo mensual (meses completos o no)."""
    if f.empty:
        return {"entradas": 0.0, "salidas": 0.0, "neto": 0.0, "costo": 0.0, "arca": 0.0, "meses": 0,
                "entradas_mes": 0.0, "salidas_mes": 0.0, "costo_mes": 0.0}
    n = len(f)
    return {"entradas": float(f["Entradas"].sum()), "salidas": float(f["Salidas"].sum()), "neto": float(f["Neto"].sum()),
            "costo": float(f["Costo bancario"].sum()), "arca": float(f["ARCA"].sum()), "meses": n,
            "entradas_mes": float(f["Entradas"].mean()), "salidas_mes": float(f["Salidas"].mean()),
            "costo_mes": float(f["Costo bancario"].mean())}


# ---------------------------------------------------------------------------
# Rubros
# ---------------------------------------------------------------------------
def rubros_por_mes(x: pd.DataFrame, sentido: str = "salidas") -> pd.DataFrame:
    """Rubro × mes (salidas o entradas operativas), con total y % del total."""
    y = x[x["operativo"]] if len(x) else x
    y = y[y["importe"] < 0] if sentido == "salidas" else y[y["importe"] > 0]
    if y.empty:
        return pd.DataFrame(columns=["Rubro", "Total", "%"])
    t = y.assign(v=y["importe"].abs()).pivot_table(index="rubro", columns="mes", values="v", aggfunc="sum", fill_value=0.0)
    t["Total"] = t.sum(axis=1)
    t["%"] = t["Total"] / t["Total"].sum() * 100
    t = t.sort_values("Total", ascending=False).reset_index().rename(columns={"rubro": "Rubro"})
    t.columns.name = None
    meses = [c for c in t.columns if re.fullmatch(r"\d{4}-\d{2}", str(c))]
    return t[["Rubro", *meses, "Total", "%"]]


# ---------------------------------------------------------------------------
# Costo bancario
# ---------------------------------------------------------------------------
def costo_bancario(x: pd.DataFrame) -> pd.DataFrame:
    """Mes a mes: cada componente del costo bancario y las alícuotas efectivas sobre lo que se movió."""
    cols = ["Mes", *bm.COSTO_BANCARIO, "Total", "% de las salidas", "Ley 25.413 s/débitos %", "Ley 25.413 s/créditos %",
            "SIRCREB s/créditos %"]
    if x.empty:
        return pd.DataFrame(columns=cols)
    filas = []
    for mes, y in x.groupby("mes", sort=True):
        f: dict[str, Any] = {"Mes": mes}
        for r in bm.COSTO_BANCARIO:
            f[r] = _pos(-y.loc[y["rubro"] == r, "importe"].sum())
        f["Total"] = sum(f[r] for r in bm.COSTO_BANCARIO)
        op = y[y["operativo"]]
        sal = float(-op.loc[op["importe"] < 0, "importe"].sum())
        f["% de las salidas"] = f["Total"] / sal * 100 if sal else 0.0
        # base gravada: débitos y créditos que no son el propio impuesto
        deb = float(-y.loc[(y["importe"] < 0) & ~y["rubro"].isin(IMPUESTOS), "importe"].sum())
        cre = float(y.loc[y["importe"] > 0, "importe"].sum())
        s_deb = float(-y.loc[y["causal"] == "1684", "importe"].sum())
        s_cre = float(-y.loc[y["causal"] == "1685", "importe"].sum())
        f["Ley 25.413 s/débitos %"] = _pos(s_deb / deb * 100) if deb else 0.0
        f["Ley 25.413 s/créditos %"] = _pos(s_cre / cre * 100) if cre else 0.0
        f["SIRCREB s/créditos %"] = f[bm.R_IIBB] / cre * 100 if cre else 0.0
        filas.append(f)
    return pd.DataFrame(filas, columns=cols)


def detalle_comisiones(x: pd.DataFrame) -> pd.DataFrame:
    """Comisiones y mantenimiento por concepto y mes (para ver qué cobra el banco y si subió)."""
    y = x[x["rubro"].isin([bm.R_COMISION, bm.R_INTERES])] if len(x) else x
    if y.empty:
        return pd.DataFrame(columns=["Concepto", "Total", "Veces"])
    t = y.assign(v=-y["importe"]).pivot_table(index="concepto", columns="mes", values="v", aggfunc="sum", fill_value=0.0)
    t["Total"] = t.sum(axis=1)
    t["Veces"] = y.groupby("concepto").size()
    t = t.sort_values("Total", ascending=False).reset_index().rename(columns={"concepto": "Concepto"})
    t.columns.name = None
    return t


# ---------------------------------------------------------------------------
# Contrapartes: quién paga y a quién se le paga
# ---------------------------------------------------------------------------
def contrapartes(x: pd.DataFrame, nombres_: dict[str, str], *, sentido: str = "salidas",
                 rubros: list[str] | None = None) -> pd.DataFrame:
    """Ranking por pagador (entradas) o destinatario (salidas) operativos, sin impuestos ni costo bancario."""
    cols = ["Nombre", "CUIT", "Tipo", "Movimientos", "Total", "%", "Promedio", "Mayor", "Primero", "Último", "Meses"]
    y = x[x["operativo"] & ~x["rubro"].isin(bm.COSTO_BANCARIO)] if len(x) else x
    y = y[y["importe"] < 0] if sentido == "salidas" else y[y["importe"] > 0]
    if rubros:
        y = y[y["rubro"].isin(rubros)]
    if y.empty:
        return pd.DataFrame(columns=cols)
    tot = float(y["importe"].abs().sum())
    filas = []
    for k, g in y.groupby("contraparte", sort=False):
        v = g["importe"].abs()
        tipos = [t for t in g["tipo_pago"] if t] or [g["rubro"].iloc[0]]
        es_cuit = bool(re.fullmatch(r"\d{11}", k))
        filas.append({"Nombre": nombre_de(k, nombres_) or (k if not es_cuit else ""),
                      "CUIT": k if es_cuit else "", "Tipo": pd.Series(tipos).value_counts().index[0],
                      "Movimientos": int(len(g)), "Total": float(v.sum()), "%": float(v.sum()) / tot * 100,
                      "Promedio": float(v.mean()), "Mayor": float(v.max()), "Primero": g["fecha"].min(),
                      "Último": g["fecha"].max(), "Meses": int(g["mes"].nunique())})
    return pd.DataFrame(filas, columns=cols).sort_values("Total", ascending=False).reset_index(drop=True)


def concentracion(t: pd.DataFrame) -> dict[str, float]:
    """Cuánto pesan el primero, los 3 y los 5 primeros (y el índice HHI, 0–10.000)."""
    if t.empty:
        return {"top1": 0.0, "top3": 0.0, "top5": 0.0, "hhi": 0.0}
    p = t["%"].astype(float)
    return {"top1": float(p.iloc[:1].sum()), "top3": float(p.iloc[:3].sum()), "top5": float(p.iloc[:5].sum()),
            "hhi": float((p ** 2).sum())}


def por_tipo_de_pago(x: pd.DataFrame) -> pd.DataFrame:
    """Transferencias enviadas por motivo (Factura / Honorarios / Varios / …) mes a mes."""
    y = x[(x["rubro"] == bm.R_TR_OUT)] if len(x) else x
    if y.empty:
        return pd.DataFrame(columns=["Motivo", "Total"])
    y = y.assign(Motivo=y["tipo_pago"].replace("", "Sin motivo"), v=-y["importe"])
    t = y.pivot_table(index="Motivo", columns="mes", values="v", aggfunc="sum", fill_value=0.0)
    t["Total"] = t.sum(axis=1)
    t = t.sort_values("Total", ascending=False).reset_index()
    t.columns.name = None
    return t


# ---------------------------------------------------------------------------
# Obras sociales
# ---------------------------------------------------------------------------
def obras_sociales(x: pd.DataFrame, nombres_: dict[str, str], hoy: pd.Timestamp | None = None) -> pd.DataFrame:
    """Cobros de obras sociales: total, mes a mes, cada cuánto pagan y hace cuánto no pagan."""
    y = x[x["rubro"] == bm.R_OS] if len(x) else x
    cols = ["Obra social", "CUIT", "Cobros", "Total", "%", "Promedio", "Cada cuántos días", "Último cobro",
            "Días sin cobrar", "Atrasada"]
    if y.empty:
        return pd.DataFrame(columns=cols)
    hoy = pd.Timestamp(hoy).normalize() if hoy is not None else x["fecha"].max()
    tot = float(y["importe"].sum())
    filas = []
    for k, g in y.groupby("contraparte", sort=False):
        fechas = sorted(set(g["fecha"]))
        inter = pd.Series(fechas).diff().dt.days.dropna()
        cada = float(inter.median()) if len(inter) else None
        sin = int((hoy - fechas[-1]).days)
        es_cuit = bool(re.fullmatch(r"\d{11}", k))
        filas.append({"Obra social": nombre_de(k, nombres_) or k, "CUIT": k if es_cuit else "", "Cobros": int(len(g)),
                      "Total": float(g["importe"].sum()), "%": float(g["importe"].sum()) / tot * 100,
                      "Promedio": float(g["importe"].mean()), "Cada cuántos días": cada, "Último cobro": fechas[-1],
                      "Días sin cobrar": sin,
                      "Atrasada": bool(cada and len(fechas) >= 3 and sin > max(cada * 1.5, cada + 10))})
    return pd.DataFrame(filas, columns=cols).sort_values("Total", ascending=False).reset_index(drop=True)


def obras_sociales_por_mes(x: pd.DataFrame, nombres_: dict[str, str]) -> pd.DataFrame:
    y = x[x["rubro"] == bm.R_OS] if len(x) else x
    if y.empty:
        return pd.DataFrame(columns=["Obra social", "Total"])
    y = y.assign(os_=[nombre_de(k, nombres_) or k for k in y["contraparte"]])
    t = y.pivot_table(index="os_", columns="mes", values="importe", aggfunc="sum", fill_value=0.0)
    t["Total"] = t.sum(axis=1)
    t = t.sort_values("Total", ascending=False).reset_index().rename(columns={"os_": "Obra social"})
    t.columns.name = None
    return t


def dias_de_cobro(cobros: pd.DataFrame | None, practicas: pd.DataFrame | None) -> pd.DataFrame:
    """Con los cobros asociados a facturas: días entre la fecha de la factura y el cobro en el banco, por obra social,
    y lo que pagaron de menos (débitos). ``practicas`` = Prácticas VMR ya preparada (``control_facturacion.preparar``)."""
    import json

    cols = ["Obra social", "Cobros", "Días promedio", "Días mínimo", "Días máximo", "Cobrado", "Débitos"]
    c = bm.normalizar_cobros(cobros)
    c = c[c["estado"] == bm.ASOCIADO]
    if c.empty or not isinstance(practicas, pd.DataFrame) or practicas.empty \
            or not {"_numero_factura", "_fecha_factura"} <= set(practicas.columns):
        return pd.DataFrame(columns=cols)
    por_nro: dict[str, pd.Timestamp] = {}
    for nro, f in zip(practicas["_numero_factura"].map(bm._txt), pd.to_datetime(practicas["_fecha_factura"],
                                                                                   errors="coerce")):
        if nro and pd.notna(f):
            por_nro[nro] = min(f, por_nro.get(nro, f))
    filas = []
    for r in c.to_dict("records"):
        fb = bm._fecha(r["fecha"])
        try:
            det = json.loads(r["facturas"] or "[]")
        except (TypeError, ValueError):
            det = []
        fs = [por_nro.get(bm._txt(e.get("numero"))) for e in det if isinstance(e, dict)]
        fs = [f for f in fs if f is not None]
        if pd.isna(fb) or not fs:
            continue
        debito = sum(max(float(e.get("saldo") or 0) - float(e.get("cobrado") or 0), 0.0) for e in det
                     if isinstance(e, dict))
        filas.append({"os": r["obra_social"], "dias": float((fb - min(fs)).days), "cobrado": bm.numero(r["importe"]),
                      "debito": debito})
    if not filas:
        return pd.DataFrame(columns=cols)
    d = pd.DataFrame(filas)
    g = d.groupby("os")
    return pd.DataFrame({"Obra social": list(g.groups), "Cobros": g.size().values,
                         "Días promedio": g["dias"].mean().round(0).values, "Días mínimo": g["dias"].min().values,
                         "Días máximo": g["dias"].max().values, "Cobrado": g["cobrado"].sum().values,
                         "Débitos": g["debito"].sum().values}, columns=cols
                        ).sort_values("Días promedio", ascending=False).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Liquidez
# ---------------------------------------------------------------------------
def liquidez(m: pd.DataFrame, dias: int = 90) -> dict[str, Any]:
    """Saldo de hoy contra lo que sale: días de cobertura, peor semana, descubierto e intereses."""
    x = base(m)
    out = {"saldo": 0.0, "al": None, "salida_diaria": 0.0, "entrada_diaria": 0.0, "dias_cobertura": None,
           "peor_semana": 0.0, "peor_semana_desde": None, "minimo": 0.0, "minimo_fecha": None, "dias_descubierto": 0,
           "pct_descubierto": 0.0, "intereses": 0.0, "dias": 0}
    if x.empty:
        return out
    sd = saldo_diario(m)
    fin = sd["fecha"].max()
    ini = max(sd["fecha"].min(), fin - pd.Timedelta(days=dias - 1))
    ventana = sd[sd["fecha"] >= ini]
    n = int(len(ventana))
    y = x[(x["fecha"] >= ini) & x["operativo"]]
    sal = float(-y.loc[y["importe"] < 0, "importe"].sum())
    ent = float(y.loc[y["importe"] > 0, "importe"].sum())
    out.update({"saldo": float(sd["saldo"].iloc[-1]), "al": fin, "dias": n,
                "salida_diaria": sal / n if n else 0.0, "entrada_diaria": ent / n if n else 0.0})
    out["dias_cobertura"] = out["saldo"] / out["salida_diaria"] if out["salida_diaria"] > 0 else None
    # peor semana: la mayor caída neta operativa en 7 días corridos
    neto = x[x["operativo"]].groupby("fecha")["importe"].sum()
    neto = neto.reindex(pd.date_range(sd["fecha"].min(), fin, freq="D"), fill_value=0.0)
    sem = neto.rolling(7, min_periods=1).sum()
    if len(sem):
        out["peor_semana"] = float(-min(sem.min(), 0.0))
        out["peor_semana_desde"] = sem.idxmin() - pd.Timedelta(days=6)
    out["minimo"] = float(ventana["minimo"].min())
    out["minimo_fecha"] = ventana.loc[ventana["minimo"].idxmin(), "fecha"]
    out["dias_descubierto"] = int((ventana["minimo"] < 0).sum())
    out["pct_descubierto"] = out["dias_descubierto"] / n * 100 if n else 0.0
    out["intereses"] = float(-x.loc[(x["fecha"] >= ini) & (x["rubro"] == bm.R_INTERES), "importe"].sum())
    return out


# ---------------------------------------------------------------------------
# Calendario
# ---------------------------------------------------------------------------
def por_dia_del_mes(x: pd.DataFrame) -> pd.DataFrame:
    """Promedio por mes de lo que entra y sale cada día del mes (1 a 31): cuándo se concentran los pagos."""
    y = x[x["operativo"]] if len(x) else x
    if y.empty:
        return pd.DataFrame(columns=["Día", "Entradas", "Salidas", "Neto"])
    n = max(y["mes"].nunique(), 1)
    e = y[y["importe"] > 0].groupby("dia")["importe"].sum() / n
    s = -y[y["importe"] < 0].groupby("dia")["importe"].sum() / n
    t = pd.DataFrame({"Entradas": e, "Salidas": s}).reindex(range(1, 32), fill_value=0.0).fillna(0.0)
    t["Neto"] = t["Entradas"] - t["Salidas"]
    return t.rename_axis("Día").reset_index()


def por_semana_del_mes(x: pd.DataFrame) -> pd.DataFrame:
    d = por_dia_del_mes(x)
    if d.empty:
        return pd.DataFrame(columns=["Semana", "Entradas", "Salidas", "Neto"])
    d["Semana"] = pd.cut(d["Día"], [0, 7, 15, 22, 31], labels=["Del 1 al 7", "Del 8 al 15", "Del 16 al 22",
                                                                "Del 23 al fin"])
    t = d.groupby("Semana", observed=False)[["Entradas", "Salidas", "Neto"]].sum().reset_index()
    t["Semana"] = t["Semana"].astype(str)
    return t


def por_dia_de_semana(x: pd.DataFrame) -> pd.DataFrame:
    y = x[x["operativo"]] if len(x) else x
    if y.empty:
        return pd.DataFrame(columns=["Día", "Entradas", "Salidas", "Movimientos"])
    g = y.groupby("dia_semana")
    t = pd.DataFrame({"Entradas": g["importe"].apply(lambda s: s[s > 0].sum()),
                      "Salidas": g["importe"].apply(lambda s: -s[s < 0].sum()), "Movimientos": g.size()})
    t = t.reindex(range(7), fill_value=0)
    t.insert(0, "Día", DIAS_SEMANA)
    return t.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Comparar meses
# ---------------------------------------------------------------------------
INDICADORES = [("Entradas", "+"), ("Salidas", "-"), ("Neto", "+"), ("Cobros de obras sociales", "+"),
               ("Transferencias recibidas", "+"), ("Pagos a proveedores (FAC)", "-"), ("Honorarios (HON)", "-"),
               ("Varios (VAR)", "-"), ("ARCA / AFIP", "-"), ("Costo bancario", "-"), ("Préstamos", "-"),
               ("Cheques", "-"), ("Tarjeta de crédito", "-"), ("Saldo final", "+"), ("Días en descubierto", "-")]


def indicadores_mes(x: pd.DataFrame, m: pd.DataFrame, mes: str) -> dict[str, float]:
    y = x[x["mes"] == mes] if len(x) else x
    op = y[y["operativo"]] if len(y) else y
    f = flujo_mensual(m)
    fm = f[f["Mes"] == mes]

    def sal(cond: pd.Series) -> float:
        return _pos(-y.loc[cond & (y["importe"] < 0), "importe"].sum()) if len(y) else 0.0

    if y.empty:
        return {k: 0.0 for k, _ in INDICADORES}
    tr = y["rubro"] == bm.R_TR_OUT
    return {
        "Entradas": float(op.loc[op["importe"] > 0, "importe"].sum()),
        "Salidas": float(-op.loc[op["importe"] < 0, "importe"].sum()),
        "Neto": float(op["importe"].sum()),
        "Cobros de obras sociales": float(y.loc[y["rubro"] == bm.R_OS, "importe"].sum()),
        "Transferencias recibidas": float(y.loc[y["rubro"] == bm.R_TR_IN, "importe"].sum()),
        "Pagos a proveedores (FAC)": sal(tr & (y["tipo_pago"] == "Factura")),
        "Honorarios (HON)": sal(tr & (y["tipo_pago"] == "Honorarios")),
        "Varios (VAR)": sal(tr & (y["tipo_pago"] == "Varios")),
        "ARCA / AFIP": sal(y["rubro"] == bm.R_ARCA),
        "Costo bancario": sal(y["rubro"].isin(bm.COSTO_BANCARIO)),
        "Préstamos": sal(y["rubro"] == bm.R_PRESTAMO),
        "Cheques": sal(y["rubro"] == bm.R_CHEQUE),
        "Tarjeta de crédito": sal(y["rubro"] == bm.R_TARJETA),
        "Saldo final": float(fm["Saldo final"].iloc[0]) if len(fm) else 0.0,
        "Días en descubierto": float(fm["Días en descubierto"].iloc[0]) if len(fm) else 0.0,
    }


def mes_anterior(mes: str, n: int = 1) -> str:
    return str(pd.Period(mes, freq="M") - n)


def comparar(m: pd.DataFrame, mes: str) -> pd.DataFrame:
    """El mes contra el anterior, contra el mismo mes del año pasado y contra el promedio de los 3 anteriores."""
    x = base(m)
    hay = set(x["mes"]) if len(x) else set()
    a = indicadores_mes(x, m, mes)
    ant = mes_anterior(mes)
    anio = mes_anterior(mes, 12)
    tres = [mes_anterior(mes, i) for i in (1, 2, 3) if mes_anterior(mes, i) in hay]
    b = indicadores_mes(x, m, ant) if ant in hay else None
    c = indicadores_mes(x, m, anio) if anio in hay else None
    p = {k: sum(indicadores_mes(x, m, t)[k] for t in tres) / len(tres) for k, _ in INDICADORES} if tres else None

    def var(v: float, w: float | None) -> float | None:
        return None if w is None or not w else (v - w) / abs(w) * 100

    filas = []
    for k, sentido in INDICADORES:
        filas.append({"Indicador": k, "Este mes": a[k], "Mes anterior": b[k] if b else None,
                      "Var. % mes": var(a[k], b[k] if b else None), "Promedio 3 meses": p[k] if p else None,
                      "Var. % promedio": var(a[k], p[k] if p else None), "Mismo mes año anterior": c[k] if c else None,
                      "Var. % año": var(a[k], c[k] if c else None), "_mejor_si": sentido})
    return pd.DataFrame(filas)


# ---------------------------------------------------------------------------
# Alertas
# ---------------------------------------------------------------------------
def inusuales(x: pd.DataFrame, nombres_: dict[str, str], *, factor: float = 4.0, minimo: int = 5) -> pd.DataFrame:
    """Salidas mucho más grandes que lo habitual de su rubro (mediana + factor × desvío absoluto mediano); sin
    impuestos, que crecen con lo que se mueve."""
    cols = ["Fecha", "Concepto", "Rubro", "Importe", "Habitual", "Veces lo habitual", "clave"]
    y = x[x["operativo"] & (x["importe"] < 0) & ~x["rubro"].isin(IMPUESTOS + [bm.R_COMISION])] if len(x) else x
    filas = []
    for (rub, signo), g in y.groupby([y["rubro"], y["importe"] > 0]) if len(y) else []:
        if len(g) < minimo:
            continue
        v = g["importe"].abs()
        med = float(v.median())
        mad = float((v - med).abs().median()) or med * 0.25
        tope = med + factor * mad
        for r in g[v > tope].to_dict("records"):
            filas.append({"Fecha": r["fecha"], "Concepto": r["concepto"], "Rubro": rub, "Importe": float(r["importe"]),
                          "Habitual": med, "Veces lo habitual": abs(float(r["importe"])) / med if med else None,
                          "clave": r["clave"]})
    return pd.DataFrame(filas, columns=cols).sort_values("Fecha", ascending=False).reset_index(drop=True)


def posibles_duplicados(x: pd.DataFrame, nombres_: dict[str, str], dias: int = 3) -> pd.DataFrame:
    """Salidas del mismo importe a la misma contraparte en pocos días (no impuestos ni comisiones)."""
    cols = ["Fecha", "Otra fecha", "Contraparte", "Concepto", "Importe", "clave", "otra_clave"]
    y = x[x["operativo"] & (x["importe"] < 0) & ~x["rubro"].isin(REPETIBLES)] if len(x) else x
    filas = []
    for (k, imp), g in y.groupby(["contraparte", "importe"]) if len(y) else []:
        if len(g) < 2:
            continue
        g = g.sort_values("fecha")
        rs = g.to_dict("records")
        for a, b in zip(rs, rs[1:]):
            if (b["fecha"] - a["fecha"]).days <= dias and a["referencia"] != b["referencia"]:
                filas.append({"Fecha": b["fecha"], "Otra fecha": a["fecha"], "Contraparte": nombre_de(k, nombres_) or k,
                              "Concepto": b["concepto"], "Importe": float(imp), "clave": b["clave"],
                              "otra_clave": a["clave"]})
    return pd.DataFrame(filas, columns=cols).sort_values("Fecha", ascending=False).reset_index(drop=True)


def destinatarios_nuevos(x: pd.DataFrame, nombres_: dict[str, str], desde: pd.Timestamp) -> pd.DataFrame:
    """Transferencias enviadas a CUIT que nunca había recibido plata antes (desde la fecha dada)."""
    cols = ["Fecha", "Destinatario", "CUIT", "Concepto", "Importe"]
    y = x[(x["rubro"] == bm.R_TR_OUT) & (x["cuit"] != "")] if len(x) else x
    if y.empty:
        return pd.DataFrame(columns=cols)
    primera = y.groupby("cuit")["fecha"].transform("min")
    hay_antes = x["fecha"].min() < pd.Timestamp(desde)
    z = y[(primera >= pd.Timestamp(desde)) & (y["fecha"] == primera)] if hay_antes else y.iloc[0:0]
    return pd.DataFrame({"Fecha": z["fecha"], "Destinatario": [nombre_de(c, nombres_) for c in z["cuit"]],
                         "CUIT": z["cuit"], "Concepto": z["concepto"], "Importe": z["importe"]},
                        columns=cols).sort_values("Fecha", ascending=False).reset_index(drop=True)


def comisiones_que_subieron(x: pd.DataFrame) -> pd.DataFrame:
    """Cargos fijos del banco (mismo concepto todos los meses) que este mes cobraron más que el anterior."""
    cols = ["Concepto", "Mes", "Antes", "Ahora", "Aumento %"]
    y = x[x["rubro"] == bm.R_COMISION] if len(x) else x
    if y.empty:
        return pd.DataFrame(columns=cols)
    t = y.assign(v=-y["importe"]).groupby(["concepto", "mes"])["v"].sum().reset_index().sort_values(["concepto", "mes"])
    filas = []
    for conc, g in t.groupby("concepto"):
        rs = g.to_dict("records")
        for a, b in zip(rs, rs[1:]):
            if b["mes"] == mes_anterior(a["mes"], -1) and a["v"] > 0 and b["v"] > a["v"] * 1.02:
                filas.append({"Concepto": conc, "Mes": b["mes"], "Antes": a["v"], "Ahora": b["v"],
                              "Aumento %": (b["v"] - a["v"]) / a["v"] * 100})
    return pd.DataFrame(filas, columns=cols).sort_values("Mes", ascending=False).reset_index(drop=True)


def alertas(m: pd.DataFrame, nombres_: dict[str, str], hoy: pd.Timestamp | None = None) -> dict[str, Any]:
    x = base(m)
    hoy = pd.Timestamp(hoy).normalize() if hoy is not None else (x["fecha"].max() if len(x) else pd.Timestamp.today())
    desde = hoy - pd.Timedelta(days=60)
    ins = inusuales(x, nombres_)
    dup = posibles_duplicados(x, nombres_)
    os_ = obras_sociales(x, nombres_, hoy)
    huecos = m[m["hueco"]] if len(m) and "hueco" in m.columns else m.iloc[0:0]
    liq = liquidez(m)
    return {"inusuales": ins[ins["Fecha"] >= desde] if len(ins) else ins,
            "duplicados": dup[dup["Fecha"] >= desde] if len(dup) else dup,
            "nuevos": destinatarios_nuevos(x, nombres_, desde),
            "comisiones": comisiones_que_subieron(x),
            "os_atrasadas": os_[os_["Atrasada"]] if len(os_) else os_,
            "huecos": huecos, "intereses": liq["intereses"], "dias_descubierto": liq["dias_descubierto"]}


def cantidad_alertas(a: dict[str, Any]) -> int:
    return sum(len(a[k]) for k in ("inusuales", "duplicados", "nuevos", "comisiones", "os_atrasadas", "huecos")) + \
        (1 if a["intereses"] > 0 else 0)


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------
def excel(m: pd.DataFrame, nombres_: dict[str, str], *, desde: str | None = None, hasta: str | None = None,
          practicas: pd.DataFrame | None = None, cobros: pd.DataFrame | None = None) -> bytes:
    x = periodo(base(m), desde, hasta)
    f = flujo_mensual(m)
    if desde:
        f = f[f["Mes"] >= desde]
    if hasta:
        f = f[f["Mes"] <= hasta]
    hojas = {
        "Flujo mensual": f,
        "Salidas por rubro": rubros_por_mes(x, "salidas"),
        "Entradas por rubro": rubros_por_mes(x, "entradas"),
        "Costo bancario": periodo(costo_bancario(base(m)).rename(columns={"Mes": "mes"}), desde, hasta)
        .rename(columns={"mes": "Mes"}),
        "Comisiones": detalle_comisiones(x),
        "Obras sociales": obras_sociales(x, nombres_),
        "Obras sociales x mes": obras_sociales_por_mes(x, nombres_),
        "Días de cobro": dias_de_cobro(cobros, practicas),
        "Pagadores": contrapartes(x, nombres_, sentido="entradas"),
        "Destinatarios": contrapartes(x, nombres_, sentido="salidas"),
        "Transferencias x motivo": por_tipo_de_pago(x),
        "Día del mes": por_dia_del_mes(x),
        "Movimientos": x[["fecha", "concepto", "rubro", "importe", "saldo", "referencia", "causal", "cuit"]],
    }
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for nombre, df in hojas.items():
            d = df.copy()
            for c in d.columns:
                if pd.api.types.is_datetime64_any_dtype(d[c]):
                    d[c] = d[c].dt.date
            d.to_excel(w, sheet_name=nombre[:31], index=False)
    return buf.getvalue()
