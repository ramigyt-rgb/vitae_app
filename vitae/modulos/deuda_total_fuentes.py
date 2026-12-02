"""Deuda total armada con los datos de la app: cada concepto sale del módulo que lo lleva.

- Deudas impositivas VMR / VM → F 931, IVA, anticipo de ganancias, ganancias, actividades económicas (DGR),
  sindicatos (ATSA-FATSA), municipalidad y otros impuestos (lo impago; lo que está en plan de pagos va por Planes).
- Planes de pagos y préstamos → planes de pago ARCA / DGR y préstamos bancarios (lo que falta pagar).
- Proveedores VMR / VM (cuenta corriente) → proveedores en pesos y en dólares (saldo a pagar).
- Honorarios médicos → honorarios pendientes por empresa.
- Pagos pendientes y Gastos comunes → sólo para conceptos del corte anterior que no lleva otro módulo
  (gastos comunes del edificio, ACLISASA, honorarios de balances…).

Lo que figuraba en el corte anterior y no está en ningún módulo queda con el importe anterior y una advertencia
de faltante. Lo que un módulo lleva y ya no tiene saldo, queda como cancelado.
"""
from __future__ import annotations

import difflib
from datetime import date, datetime
from typing import Any, Callable

import pandas as pd

from vitae.modulos import deuda_total as dtm

TABLAS_FUENTE = {
    "deudas_impositivas_vmr": "Deudas Impositivas VMR", "deudas_impositivas_vm": "Deudas Impositivas VM",
    "planes_pagos_prestamos": "Planes de pagos y préstamos", "cuenta_corriente_vmr": "Proveedores VMR",
    "cuenta_corriente_vm": "Proveedores VM", "honorarios_medicos": "Honorarios Médicos VMR",
    "pagos_pendientes_vitae": "Pagos pendientes Vitae", "gastos_comunes": "Gastos comunes",
}
CORTE_ANTERIOR = "Corte anterior"
MANUAL = "Manual"
COLS = ["Empresa", "Grupo", "Concepto", "Moneda", "Importe", "Nota", "Origen"]
_SECCION = {"F931": ("ARCA", "F 931"), "IVA": ("ARCA", "IVA"), "Anticipos de Ganancias": ("ARCA", "ANTICIPO DE GANANCIAS"),
            "Ganancias": ("ARCA", "GANANCIAS"), "Rentas": ("DGR", "ACTIVIDADES ECONOMICAS")}


def clave(concepto: Any, grupo: str = "") -> str:
    """El mismo concepto aunque esté escrito distinto («F931» = «F 931 VMR»; «Credito Macro» = «Préstamos Macro»)."""
    t = f" {dtm._norm(concepto)} "
    if "931" in t:
        return "f931"
    if "anticip" in t:
        return "anticipo"
    if "plan" in t and (" dgr " in t or "renta" in t or grupo == "DGR"):
        return "plan_dgr"
    if "plan" in t and "pago" in t:
        return "planes"
    if "prestamo" in t or "credito" in t or " banco " in t or " macro " in t:
        return "prestamos"
    if " iva " in t:
        return "iva"
    if "ganancia" in t:
        return "ganancias"
    if "actividad" in t or " dgr " in t or "ingresos brutos" in t or "rentas" in t:
        return "dgr"
    if "atsa" in t or "sindic" in t:
        return "sindicato"
    if "tish" in t or "municip" in t:
        return "municipal"
    if "proveedor" in t:
        return "proveedores"
    if "honorario" in t and "medic" in t:
        return "honorarios_medicos"
    return " ".join(w for w in t.split() if w not in {"vmr", "vm", "usd", "de", "del", "la", "el", "los", "las"})


def _vacio(df: Any) -> bool:
    return not isinstance(df, pd.DataFrame) or df.empty


def _linea(empresa: str, grupo: str, concepto: str, importe: float, fuente: str, nota: str = "",
           moneda: str = "ARS") -> dict[str, Any]:
    return {"Empresa": empresa, "Grupo": grupo, "Concepto": concepto, "Moneda": moneda,
            "Importe": round(float(importe), 2), "Nota": nota, "Origen": fuente}


def _plural(n: int, s: str, p: str) -> str:
    return f"{n} {s if n == 1 else p}"


# ---------------------------------------------------------------------------
# Lo que dice cada módulo
# ---------------------------------------------------------------------------
def _impuestos(df: pd.DataFrame, empresa: str, fuente: str, lineas: list, seguidos: dict) -> None:
    from vitae.modulos import deudas_impositivas as di

    d = di.normalizar(df)
    if d.empty:
        return
    secciones = d["seccion"].map(str)
    for s in set(secciones):
        x = d[secciones == s]
        if s == di.SINDICATO:
            grupo, concepto = "Sindicatos", "-".join(sorted({o.upper() for o in x["organismo"] if o})) or "SINDICATO"
            seguidos[(empresa, "ARS", "sindicato")] = fuente
        elif s in _SECCION:
            grupo, concepto = _SECCION[s]
            seguidos[(empresa, "ARS", clave(concepto, grupo))] = fuente
        else:  # otros impuestos: uno por impuesto (TISH → municipalidad)
            for imp, y in x.groupby(x["impuesto"].map(lambda v: v.upper() or "OTROS IMPUESTOS")):
                g = dtm.grupo_de(imp)
                g = g if g in ("Municipalidad", "DGR") else "ARCA"
                seguidos[(empresa, "ARS", clave(imp, g))] = fuente
                act = y[(y["saldo"] > 0.004) & ~y["estado"].isin(["Pagada", "En plan de pagos"])]
                if len(act):
                    lineas.append(_linea(empresa, g, imp, act["saldo"].sum(), fuente,
                                         _plural(len(act), "período", "períodos")))
            continue
        act = x[(x["saldo"] > 0.004) & ~x["estado"].isin(["Pagada", "En plan de pagos"])]
        if len(act):
            per = sorted(p for p in act["periodo"] if p)
            nota = _plural(len(act), "período", "períodos") + (f" · desde {dtm.nombre_corte(per[0][:7])}" if per else "")
            lineas.append(_linea(empresa, grupo, concepto, act["saldo"].sum(), fuente, nota))


def _planes(df: pd.DataFrame, hoy: date, lineas: list, seguidos: dict) -> None:
    from vitae.modulos import planes as pl

    p = pl.planes(pl.normalizar(df), hoy)
    if p.empty:
        return
    fuente = TABLAS_FUENTE["planes_pagos_prestamos"]
    p = p.assign(_emp=[e if e in dtm.EMPRESAS else "VMR" for e in p["empresa"]])
    for (emp, tipo), x in p.groupby(["_emp", "tipo"], sort=False):
        if tipo == "Préstamo":
            for acr, y in x.groupby("acreedor", sort=False):
                seguidos[(emp, "ARS", "prestamos")] = fuente
                act = y[y["pendiente"] > 0.004]
                if len(act):
                    nombre = acr.upper().replace("CREDITO ", "").replace("CRÉDITO ", "").strip()
                    lineas.append(_linea(emp, "Bancos y préstamos", f"PRÉSTAMOS {nombre}".strip(),
                                         act["pendiente"].sum(), fuente,
                                         _plural(int(act["pendientes"].sum()), "cuota", "cuotas")))
            continue
        dgr = x["acreedor"].map(lambda a: " dgr " in f" {dtm._norm(a)} " or "renta" in dtm._norm(a))
        for es_dgr, y in x.groupby(dgr, sort=False):
            grupo, concepto = ("DGR", "PLAN DE PAGO DGR") if es_dgr else ("ARCA", "PLANES DE PAGO")
            seguidos[(emp, "ARS", clave(concepto, grupo))] = fuente
            act = y[y["pendiente"] > 0.004]
            if len(act):
                nota = _plural(len(act), "plan", "planes") + " · " + _plural(int(act["pendientes"].sum()), "cuota", "cuotas")
                if act["atrasadas"].sum():
                    nota += f" ({int(act['atrasadas'].sum())} atrasadas)"
                lineas.append(_linea(emp, grupo, concepto, act["pendiente"].sum(), fuente, nota))


def _proveedores(df: pd.DataFrame, empresa: str, fuente: str, lineas: list, seguidos: dict) -> None:
    from vitae.modulos import cuenta_corriente as ccm

    d = ccm.a_pagar(ccm.normalizar(df))
    for mon in ("ARS", "USD"):
        x = d[d["moneda"].eq(mon)]
        if x.empty:
            continue
        seguidos[(empresa, mon, "proveedores")] = fuente
        act = x[x["saldo"] > 0.004]
        if len(act):
            lineas.append(_linea(empresa, "Proveedores", "PROVEEDORES" + (" USD" if mon == "USD" else ""),
                                 act["saldo"].sum(), fuente,
                                 _plural(len(act), "factura", "facturas") + " · "
                                 + _plural(act["proveedor"].nunique(), "proveedor", "proveedores"), mon))


def _honorarios(df: pd.DataFrame, preparar: Callable | None, lineas: list, seguidos: dict) -> None:
    if preparar is None:
        return
    data, _ = preparar(df)
    if data is None or data.empty:
        return
    fuente = TABLAS_FUENTE["honorarios_medicos"]
    emp = data["_empresa"].map(lambda e: dtm._norm(e).upper())
    for e in dtm.EMPRESAS:
        x = data[emp == e]
        if x.empty:
            continue
        seguidos[(e, "ARS", "honorarios_medicos")] = fuente
        act = x[x["_saldo"] > 0.004]
        if len(act):
            lineas.append(_linea(e, "Honorarios", "HONORARIOS MÉDICOS", act["_saldo"].sum(), fuente,
                                 _plural(int(act["_medico"].nunique()), "médico", "médicos")))


def de_los_modulos(dfs: dict[str, pd.DataFrame], hoy: date, hon_preparar: Callable | None = None
                   ) -> tuple[pd.DataFrame, dict[tuple[str, str, str], str], list[str]]:
    """(líneas, conceptos que lleva cada módulo, módulos que no se pudieron leer)."""
    lineas: list[dict[str, Any]] = []
    seguidos: dict[tuple[str, str, str], str] = {}
    errores: list[str] = []

    def correr(tabla: str, fn: Callable[[], None]) -> None:
        if _vacio(dfs.get(tabla)):
            return
        try:
            fn()
        except Exception as exc:  # un módulo con datos raros no frena el corte
            errores.append(f"{TABLAS_FUENTE.get(tabla, tabla)} ({type(exc).__name__})")

    for emp in dtm.EMPRESAS:
        t = f"deudas_impositivas_{emp.lower()}"
        correr(t, lambda t=t, emp=emp: _impuestos(dfs[t], emp, TABLAS_FUENTE[t], lineas, seguidos))
        t = f"cuenta_corriente_{emp.lower()}"
        correr(t, lambda t=t, emp=emp: _proveedores(dfs[t], emp, TABLAS_FUENTE[t], lineas, seguidos))
    correr("planes_pagos_prestamos", lambda: _planes(dfs["planes_pagos_prestamos"], hoy, lineas, seguidos))
    correr("honorarios_medicos", lambda: _honorarios(dfs["honorarios_medicos"], hon_preparar, lineas, seguidos))
    return pd.DataFrame(lineas, columns=COLS), seguidos, errores


def _auxiliares(dfs: dict[str, pd.DataFrame], corte: str) -> list[dict[str, Any]]:
    """Renglones con saldo de Pagos pendientes (última planilla hasta el corte) y Gastos comunes impagos."""
    out: list[dict[str, Any]] = []
    try:
        from vitae.modulos import pagos_pendientes as pp

        d = pp.normalizar(dfs.get("pagos_pendientes_vitae"))
        meses = [m for m in pp.meses_disponibles(d) if m != "Sin mes" and m <= corte]
        if meses:
            x = pp.del_mes(d, meses[0])
            for _, f in x[x["saldo"] > 0.004].iterrows():
                emp = f["cubre"] if f["cubre"] in dtm.EMPRESAS else (str(f.get("empresa", "")).upper())
                out.append({"empresa": emp, "texto": f"{f['categoria']} {f['concepto']}", "importe": float(f["saldo"]),
                            "fuente": f"Pagos pendientes ({dtm.nombre_corte(meses[0])})"})
    except Exception:
        pass
    try:
        g = dfs.get("gastos_comunes")
        if not _vacio(g):
            from vitae.modulos import panel as pn

            fin = pd.Period(corte, freq="M").end_time.normalize()
            f = pn._fecha(g, "fecha")
            imp = pn._num(g, "importe")
            pagado = pn._txt(g, "pagado").map(dtm._norm).isin({"si", "true", "1", "pagado", "x", "yes", "verdadero"})
            impago = (~pagado) & (f.isna() | (f <= fin))
            for emp, col in (("VMR", "porcentaje_vmr"), ("VM", "porcentaje_vm")):
                pct = pn._num(g, col)
                monto = float((imp * pct / 100)[impago].sum())
                if monto > 0.004:
                    out.append({"empresa": emp, "texto": "gastos comunes edificio", "importe": monto,
                                "fuente": TABLAS_FUENTE["gastos_comunes"]})
    except Exception:
        pass
    return out


def _parecido(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


# ---------------------------------------------------------------------------
# El corte
# ---------------------------------------------------------------------------
def anterior(d: pd.DataFrame, corte: str) -> str:
    previos = [c for c in dtm.cortes(d) if c < corte]
    return previos[-1] if previos else ""


def armar_corte(d: pd.DataFrame, dfs: dict[str, pd.DataFrame], corte: str, *, hoy: date | None = None,
                hon_preparar: Callable | None = None) -> tuple[pd.DataFrame, list[dict[str, str]]]:
    """Filas del corte (para el editor) y avisos [{nivel: error|warning|info, texto}].

    Los conceptos del corte anterior conservan su nombre, grupo y orden (para que la evolución compare lo mismo);
    lo que aparece nuevo en los módulos se agrega al final de cada empresa.
    """
    hoy = hoy or date.today()
    lineas, seguidos, errores = de_los_modulos(dfs, hoy, hon_preparar)
    avisos: list[dict[str, str]] = [{"nivel": "error", "texto": f"No pude leer {e}: revisá ese módulo."} for e in errores]
    for t in ("deudas_impositivas_vmr", "deudas_impositivas_vm", "planes_pagos_prestamos", "cuenta_corriente_vmr",
              "cuenta_corriente_vm"):
        if _vacio(dfs.get(t)):
            avisos.append({"nivel": "warning", "texto": f"{TABLAS_FUENTE[t]} no tiene datos cargados."})

    lineas = lineas.assign(_k=[(e, m, clave(c, g)) for e, m, c, g in
                               zip(lineas["Empresa"], lineas["Moneda"], lineas["Concepto"], lineas["Grupo"])])
    usadas: set[int] = set()
    filas: list[dict[str, Any]] = []
    faltan: list[str] = []
    cancelados: list[str] = []
    previo = anterior(d, corte)
    aux = _auxiliares(dfs, corte)
    aux_usados: set[int] = set()
    if previo:
        prev = dtm.deuda(d)
        prev = prev[prev["corte"] == previo].sort_values("_orden", kind="mergesort")
        for _, r in prev.iterrows():
            k = (r["empresa"], r["moneda"], clave(r["concepto"], r["grupo"]))
            idx = [i for i, kk in zip(lineas.index, lineas["_k"]) if kk == k and i not in usadas]
            nombre = f"{r['empresa']} · {r['concepto']}"
            if idx:
                usadas.update(idx)
                sel = lineas.loc[idx]
                if len(idx) == 1:  # mismo concepto: se mantiene el nombre de la planilla
                    filas.append(_linea(r["empresa"], r["grupo"], r["concepto"], sel["Importe"].sum(),
                                        sel["Origen"].iloc[0], sel["Nota"].iloc[0], r["moneda"]))
                else:
                    filas.extend(sel[COLS].to_dict("records"))
                continue
            if k in seguidos:
                cancelados.append(f"{nombre} ({seguidos[k]})")
                continue
            # Concepto que no lleva ningún módulo principal: Pagos pendientes / Gastos comunes
            ck = clave(r["concepto"], r["grupo"])
            enc = [i for i, a in enumerate(aux) if i not in aux_usados and a["empresa"] == r["empresa"]
                   and r["moneda"] == "ARS" and _parecido(ck, clave(a["texto"]))]
            if enc:
                aux_usados.update(enc)
                filas.append(_linea(r["empresa"], r["grupo"], r["concepto"], sum(aux[i]["importe"] for i in enc),
                                    aux[enc[0]]["fuente"], r["nota"], r["moneda"]))
                continue
            if r["_importe"] > 0.004:
                faltan.append(f"{nombre}: {dtm.dinero(r['_importe'], r['moneda'], 0)}")
                filas.append(_linea(r["empresa"], r["grupo"], r["concepto"], r["_importe"], CORTE_ANTERIOR,
                                    f"Falta en los módulos · importe de {dtm.nombre_corte(previo)}", r["moneda"]))
    nuevas = lineas.drop(index=list(usadas))
    filas.extend(nuevas[COLS].to_dict("records"))
    out = pd.DataFrame(filas, columns=COLS)
    if not out.empty:
        orden_emp = {e: i for i, e in enumerate(dtm.EMPRESAS)}
        out = out.assign(_e=out["Empresa"].map(orden_emp).fillna(9)).sort_values("_e", kind="mergesort") \
            .drop(columns="_e").reset_index(drop=True)
    if faltan:
        avisos.insert(0, {"nivel": "warning", "texto": "Falta información: no está en ningún módulo y quedó con el "
                          f"importe del corte anterior ({dtm.nombre_corte(previo)}) → " + " · ".join(faltan)})
    if cancelados:
        avisos.append({"nivel": "info", "texto": "Sin saldo en su módulo (cancelado): " + " · ".join(cancelados)})
    if not len(lineas) and not previo:
        avisos.insert(0, {"nivel": "warning", "texto": "Los módulos no tienen deudas cargadas: no hay de dónde armar el corte."})
    return out, avisos


def faltantes(d: pd.DataFrame, corte: str) -> pd.DataFrame:
    """Filas de un corte guardado que quedaron con el importe del corte anterior."""
    if d.empty or "origen" not in d.columns:
        return d.iloc[0:0]
    x = dtm.deuda(d)
    return x[(x["corte"] == corte) & (x["origen"] == CORTE_ANTERIOR)]


# ---------------------------------------------------------------------------
# Corte automático de fin de mes
# ---------------------------------------------------------------------------
def corte_automatico(raw: pd.DataFrame | None, armar: Callable[[str], tuple[pd.DataFrame, list[dict[str, str]]]],
                     ahora: datetime) -> tuple[pd.DataFrame | None, str]:
    """El último día del mes (hora argentina) arma el corte del mes con los módulos y lo va actualizando
    mientras nadie lo edite. Si el mes terminó sin corte, lo arma la primera vez que se abre la app.

    Devuelve (tabla nueva para guardar o None, mensaje)."""
    from vitae.core import fecha as fx

    d = dtm.preparar(raw)
    hoy = ahora.date()
    actual = f"{hoy.year:04d}-{hoy.month:02d}"
    previo = str(pd.Period(actual, freq="M") - 1)
    existentes = set(dtm.cortes(d))
    objetivo, fecha_c = "", None
    if existentes and max(existentes) < previo:  # el mes pasado terminó sin corte (y no hay uno más nuevo)
        objetivo, fecha_c = previo, fx.fin_de_mes(pd.Period(previo, freq="M").start_time.date())
    elif fx.es_fin_de_mes(hoy):
        filas = d[d["corte"] == actual]
        if filas.empty:
            objetivo, fecha_c = actual, hoy
        elif (filas["modo"] == "auto").all():
            ult = pd.to_datetime(filas["creado_el"], errors="coerce").max()
            if pd.isna(ult) or ahora - ult.to_pydatetime() >= pd.Timedelta(hours=1):
                objetivo, fecha_c = actual, hoy
    if not objetivo:
        return None, ""
    filas, _avisos = armar(objetivo)
    if filas.empty:
        return None, ""
    nuevo = dtm.guardar_corte(raw, objetivo, filas, fecha_corte=fecha_c, modo="auto", ahora=ahora)
    return nuevo, f"Corte automático de {dtm.nombre_corte_largo(objetivo)} ({ahora:%d/%m %H:%M})."
