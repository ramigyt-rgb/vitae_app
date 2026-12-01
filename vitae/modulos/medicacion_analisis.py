"""Análisis del efectivo de medicación (Caja VMR → Efectivo Medicación; sólo administradores).

Pedido de Ramiro (dic-2026): saber cuánto mueve la medicación que se cobra en efectivo, mes a mes y año tras año,
en pesos, en dólares y todo pasado a dólares. **No mueve plata**: sólo lee.

De dónde sale:
- **Caja Administración**: recibos de ingreso en efectivo (no Mercado Pago) que son de medicación:
  marcados con el rubro «Medicación» (los nuevos, y los que Ramiro marca en «Revisar»), o —si nadie los marcó—
  reconocidos por el concepto (MEDICACIÓN / MEDICAMENTO…) o por el nombre de un remedio del catálogo
  («dudosos»: se revisan). Un recibo marcado «General» no es de medicación aunque el concepto lo parezca.
  Incluye el histórico importado (para el análisis, nunca para el saldo).
- **Caja VMR → Efectivo Medicación**: los cobros que entraron directo ahí (sólo el 1/12/2026, antes de volver a
  pasar por Caja Administración). Las rendiciones no se cuentan (ya están en sus recibos).

Dólares: lo cobrado en US$ va aparte; el total en US$ suma lo cobrado en dólares + los pesos al dólar blue del día
(``cotizacion_dolar``) o, si ese día no hay, al promedio del mes (``evolucion_indices``). Nunca se suman pesos con
dólares sin pasar por la cotización.
"""
from __future__ import annotations

import io
import re
import unicodedata
from datetime import date
from typing import Any, Callable

import pandas as pd

CAJA_ADM, CAJA_VMR = "Caja Administración", "Caja VMR"
MARCADO, CONCEPTO, REMEDIO = "Marcado", "Concepto", "Nombre de remedio"
_RE_MED = re.compile(r"\bMEDICA(CION|CIONES|MENTO|MENTOS)\b|\bMEDIC\b|\[MED:")
# palabras del catálogo que no identifican un remedio
_NO_MARCA = {"ACIDO", "SOLUCION", "AMPOLLA", "AMPOLLAS", "JERINGA", "JERINGAS", "AGUJA", "AGUJAS", "CAJA", "FRASCO",
             "COMPRIMIDOS", "OVULOS", "OVODONACION", "SOBRANTES", "CREMA", "GOTAS", "PARCHES", "VITAMINA", "TABLETAS"}
MESES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
COLS_BASE = ["id", "origen", "fecha", "mes", "anio", "recibo", "paciente", "concepto", "moneda", "importe", "pesos",
             "dolares", "blue", "total_usd", "clase", "historico"]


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


def marcas(catalogo: pd.DataFrame | None) -> set[str]:
    """Primera palabra de cada remedio del catálogo (MENOPUR, GONAL, FOSTIMON…), para reconocer recibos viejos."""
    out: set[str] = set()
    if not isinstance(catalogo, pd.DataFrame) or catalogo.empty:
        return out
    col = next((c for c in catalogo.columns if str(c).strip().lower() == "nombre"), None)
    if col is None:
        return out
    for n in catalogo[col]:
        p = re.findall(r"[A-Z]+", _norm(n))
        if p and len(p[0]) >= 5 and p[0] not in _NO_MARCA:
            out.add(p[0])
    return out


def clase(concepto: Any, observaciones: Any, rubro: Any, marcas_: set[str]) -> str:
    """Por qué un recibo cuenta como medicación («» = no cuenta)."""
    from vitae.modulos import caja_administracion as ca

    r = _txt(rubro)
    if r == ca.MEDICACION:
        return MARCADO
    if r == ca.GENERAL:
        return ""
    t = _norm(f"{_txt(concepto)} {_txt(observaciones)}")
    if _RE_MED.search(t):
        return CONCEPTO
    if marcas_ and set(re.findall(r"[A-Z]+", t)) & marcas_:
        return REMEDIO
    return ""


def cotizaciones(cot_raw: pd.DataFrame | None, ind_raw: pd.DataFrame | None) -> tuple[dict[str, float], dict[str, float]]:
    """(blue por día AAAA-MM-DD, blue promedio por mes AAAA-MM)."""
    from vitae.modulos import cotizacion as cz
    from vitae.modulos import evolucion as ev

    dia: dict[str, float] = {}
    try:
        c = cz.normalizar(cot_raw)
        for f, v in zip(c["fecha"], c["venta"]):
            ts = pd.to_datetime(f, errors="coerce", dayfirst=not re.match(r"^\d{4}-", _txt(f)))
            if pd.notna(ts) and cz.numero(v) > 0:
                dia[ts.strftime("%Y-%m-%d")] = cz.numero(v)
    except Exception:
        pass
    mes: dict[str, float] = {}
    try:
        i = ev.normalizar_indices(ind_raw)
        for m, v in zip(i["mes"], i["dolar_blue"]):
            n = ev.numero(v)
            if m and n > 0:
                mes[m] = n
    except Exception:
        pass
    return dia, mes


def base(caja_adm: pd.DataFrame | None, caja_vmr: pd.DataFrame | None = None, catalogo: pd.DataFrame | None = None,
         cot_raw: pd.DataFrame | None = None, ind_raw: pd.DataFrame | None = None) -> pd.DataFrame:
    """Un renglón por cobro en efectivo de medicación, con su valor en pesos, dólares y total en US$."""
    from vitae.modulos import caja as cj
    from vitae.modulos import caja_administracion as ca

    filas: list[dict[str, Any]] = []
    mk = marcas(catalogo)
    d = ca.preparar(caja_adm)
    ing = d[(d["tipo"] == ca.INGRESO) & d["_activo"] & ~d["_mp"] & d["_fecha"].notna()]
    for _, r in ing.iterrows():
        cl = clase(r["concepto"], r["observaciones"], r["rubro"], mk)
        if not cl:
            continue
        filas.append({"id": r["id"], "origen": CAJA_ADM, "fecha": r["_fecha"], "recibo": ca.nro(r["numero_recibo"]),
                      "paciente": _txt(r["paciente"]).upper(), "concepto": _txt(r["concepto"]), "moneda": r["moneda"],
                      "importe": float(r["_importe"]), "clase": cl, "historico": bool(r["_historico"])})
    v = cj.preparar(caja_vmr, dolar_por_texto=True) if isinstance(caja_vmr, pd.DataFrame) and len(caja_vmr) else None
    if v is not None and not v.empty:
        dir_ = v[(v["_frasco"] == cj.EFECTIVO_MEDICACION) & (v["_entrada"] > 0) & v["_fecha"].notna()
                 & v["_concepto"].map(lambda c: _norm(c).startswith("COBRO MEDICAMENTOS"))]
        for i, r in dir_.iterrows():
            filas.append({"id": f"VMR-{i}", "origen": CAJA_VMR, "fecha": r["_fecha"], "recibo": f"VMR {i + 2}",
                          "paciente": _txt(r["_quien"]).upper(), "concepto": _txt(r["_concepto"]),
                          "moneda": r["_moneda"], "importe": float(r["_entrada"]), "clase": MARCADO,
                          "historico": False})
    if not filas:
        return pd.DataFrame(columns=COLS_BASE)
    b = pd.DataFrame(filas)
    b["fecha"] = pd.to_datetime(b["fecha"]).dt.normalize()
    b["mes"] = b["fecha"].dt.strftime("%Y-%m")
    b["anio"] = b["fecha"].dt.year.astype(int)
    dia, mes = cotizaciones(cot_raw, ind_raw)
    b["blue"] = [dia.get(f"{f:%Y-%m-%d}") or mes.get(m) or 0.0 for f, m in zip(b["fecha"], b["mes"])]
    usd = b["moneda"] == "USD"
    b["pesos"] = b["importe"].where(~usd, 0.0).astype(float)
    b["dolares"] = b["importe"].where(usd, 0.0).astype(float)
    b["total_usd"] = [round(dl + (p / bl if bl else 0.0), 2) for p, dl, bl in zip(b["pesos"], b["dolares"], b["blue"])]
    b["sin_cot"] = (b["pesos"] > 0) & (b["blue"] <= 0)
    return b.sort_values(["fecha", "origen", "recibo"]).reset_index(drop=True)


def _agrupar(b: pd.DataFrame, por: str) -> pd.DataFrame:
    if b.empty:
        return pd.DataFrame(columns=[por, "Cobros", "Pacientes", "Pesos", "Dólares", "Total US$", "Ticket US$",
                                     "Pesos sin cotización"])
    g = b.groupby(por)
    out = pd.DataFrame({"Cobros": g.size(), "Pacientes": g["paciente"].nunique(), "Pesos": g["pesos"].sum(),
                        "Dólares": g["dolares"].sum(), "Total US$": g["total_usd"].sum(),
                        "Pesos sin cotización": g.apply(lambda x: x.loc[x["sin_cot"], "pesos"].sum())})
    out["Ticket US$"] = (out["Total US$"] / out["Cobros"]).round(2)
    return out.reset_index()


def mensual(b: pd.DataFrame) -> pd.DataFrame:
    """Mes a mes, con todos los meses entre el primero y el último (los que no tuvieron cobros en 0)."""
    m = _agrupar(b, "mes")
    if m.empty:
        return m
    todos = pd.period_range(m["mes"].min(), m["mes"].max(), freq="M").astype(str)
    m = m.set_index("mes").reindex(todos).fillna(0).rename_axis("mes").reset_index()
    for c in ("Cobros", "Pacientes"):
        m[c] = m[c].astype(int)
    return m


def anual(b: pd.DataFrame, hoy: date | None = None) -> pd.DataFrame:
    """Año a año: total, promedio por mes y la variación contra el año anterior; el año en curso se compara con los
    mismos meses del anterior («Mismo período»)."""
    hoy = hoy or date.today()
    a = _agrupar(b, "anio")
    if a.empty:
        return a
    a = a.sort_values("anio").reset_index(drop=True)
    meses_con = b.groupby("anio")["mes"].nunique()
    a["Meses"] = a["anio"].map(meses_con).astype(int)
    a["Promedio mensual US$"] = (a["Total US$"] / a["Meses"].where(a["Meses"] > 0)).round(2)
    a["Var. % US$"] = (a["Total US$"].pct_change() * 100).round(1)
    a["Var. % pesos"] = (a["Pesos"].pct_change() * 100).round(1)
    # año en curso contra los mismos meses del año anterior
    if hoy.year in set(a["anio"]) and (hoy.year - 1) in set(a["anio"]):
        hasta = hoy.month
        act = b[(b["anio"] == hoy.year) & (b["fecha"].dt.month <= hasta)]["total_usd"].sum()
        ant = b[(b["anio"] == hoy.year - 1) & (b["fecha"].dt.month <= hasta)]["total_usd"].sum()
        a.loc[a["anio"] == hoy.year, "Var. % US$"] = round((act / ant - 1) * 100, 1) if ant else None
        a.loc[a["anio"] == hoy.year, "Mismo período"] = f"ene–{MESES[hasta - 1].lower()} {hoy.year - 1}: US$ {ant:,.0f}"
    return a.rename(columns={"anio": "Año"})


def matriz(b: pd.DataFrame, valor: str = "total_usd") -> pd.DataFrame:
    """Meses (filas) × años (columnas): para ver cada mes contra el mismo mes de otros años."""
    if b.empty:
        return pd.DataFrame()
    x = b.assign(m=b["fecha"].dt.month)
    p = x.pivot_table(index="m", columns="anio", values=valor, aggfunc="sum").reindex(range(1, 13))
    p.index = MESES
    p.columns = [str(c) for c in p.columns]
    p.loc["Total"] = p.sum(numeric_only=True)
    return p


def resumen(b: pd.DataFrame, hoy: date | None = None) -> dict[str, Any]:
    hoy = hoy or date.today()
    if b.empty:
        return {"vacio": True}
    m = mensual(b)
    actual = f"{hoy:%Y-%m}"
    cerr = m[m["mes"] < actual]
    ult12 = cerr.tail(12)
    anio = b[b["anio"] == hoy.year]
    ant = b[(b["anio"] == hoy.year - 1) & (b["fecha"].dt.month <= hoy.month)]
    mejor = m.loc[m["Total US$"].idxmax()] if len(m) else None
    return {"vacio": False, "desde": b["fecha"].min(), "hasta": b["fecha"].max(), "cobros": int(len(b)),
            "pacientes": int(b["paciente"].nunique()), "total_usd": float(b["total_usd"].sum()),
            "ult12_usd": float(ult12["Total US$"].sum()), "prom12_usd": float(ult12["Total US$"].mean()) if len(ult12) else 0.0,
            "ult12_pesos": float(ult12["Pesos"].sum()), "ult12_dolares": float(ult12["Dólares"].sum()),
            "anio_usd": float(anio["total_usd"].sum()), "anio_ant_usd": float(ant["total_usd"].sum()),
            "mejor_mes": mejor["mes"] if mejor is not None else "", "mejor_usd": float(mejor["Total US$"]) if mejor is not None else 0.0,
            "repiten": int((b.groupby("paciente").size() > 1).sum()),
            "sin_cot": int(b["sin_cot"].sum()), "dudosos": int((b["clase"] == REMEDIO).sum())}


def excel(b: pd.DataFrame, hoy: date | None = None) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        mensual(b).rename(columns={"mes": "Mes"}).to_excel(w, sheet_name="Mes a mes", index=False)
        anual(b, hoy).to_excel(w, sheet_name="Año a año", index=False)
        matriz(b).to_excel(w, sheet_name="Meses x años (US$)")
        (b.assign(fecha=b["fecha"].dt.strftime("%d/%m/%Y"))
         [["fecha", "origen", "recibo", "paciente", "concepto", "moneda", "importe", "blue", "total_usd", "clase"]]
         .rename(columns={"fecha": "Fecha", "origen": "Origen", "recibo": "Recibo", "paciente": "Paciente",
                          "concepto": "Concepto", "moneda": "Moneda", "importe": "Importe", "blue": "Dólar blue",
                          "total_usd": "Total US$", "clase": "Por qué cuenta"})
         .to_excel(w, sheet_name="Cobros", index=False))
    return buf.getvalue()


def candidatos(caja_adm: pd.DataFrame | None, catalogo: pd.DataFrame | None = None) -> pd.DataFrame:
    """Recibos en efectivo para revisar: si cuentan como medicación y por qué."""
    from vitae.modulos import caja_administracion as ca

    d = ca.preparar(caja_adm)
    ing = d[(d["tipo"] == ca.INGRESO) & d["_activo"] & ~d["_mp"]].copy()
    mk = marcas(catalogo)
    ing["clase"] = [clase(c, o, r, mk) for c, o, r in zip(ing["concepto"], ing["observaciones"], ing["rubro"])]
    ing["auto"] = [clase(c, o, "", mk) for c, o in zip(ing["concepto"], ing["observaciones"])]
    return ing


# ---------------------------------------------------------------------------
# Pantalla (dentro de Caja VMR, caja interna Efectivo)
# ---------------------------------------------------------------------------
def _usd(v: float) -> str:
    from vitae.modulos import caja as cj

    return cj.dinero(v, "USD")


def render(st: Any, *, leer: Callable[[str], Any], guardar_tabla: Callable[[str, pd.DataFrame], Any] | None,
           usuario: str, k: str, hoy: date | None = None) -> None:
    from vitae.core.ui import tarjetas_kpi
    from vitae.modulos import caja as cj
    from vitae.modulos import caja_administracion as ca

    hoy = hoy or date.today()

    def _leer(t: str) -> pd.DataFrame | None:
        try:
            x = leer(t)
            return x if isinstance(x, pd.DataFrame) else None
        except Exception:
            return None

    from vitae.modulos import medicamentos as md

    raw_ca, cat = _leer(ca.TABLA), _leer(md.TABLA_CATALOGO)
    b = base(raw_ca, _leer("caja_vmr"), cat, _leer("cotizacion_dolar"), _leer("evolucion_indices"))
    vistas = ["Resumen", "Mes a mes", "Año a año", "Cobros", "Revisar"]
    vista = st.segmented_control("Medicación", vistas, default="Resumen", key=f"{k}med_vista",
                                 label_visibility="collapsed") or "Resumen"
    if vista == "Revisar":
        _revisar(st, raw_ca, cat, leer=_leer, guardar_tabla=guardar_tabla, usuario=usuario, k=k)
        return
    if b.empty:
        st.info("Todavía no hay cobros en efectivo de medicación.")
        return
    r = resumen(b, hoy)
    var = (f"{(r['anio_usd'] / r['anio_ant_usd'] - 1) * 100:+.0f} % vs mismo período {hoy.year - 1}"
           if r["anio_ant_usd"] else f"{hoy.year}")
    tarjetas_kpi([
        ("Últimos 12 meses", _usd(r["ult12_usd"]), f"{cj.pesos(r['ult12_pesos'])} + {_usd(r['ult12_dolares'])}",
         "#8C2853"),
        ("Promedio por mes", _usd(r["prom12_usd"]), "últimos 12 meses cerrados", "#C58A32"),
        (f"En {hoy.year}", _usd(r["anio_usd"]), var, "#2F7D4F"),
        ("Cobros", f"{r['cobros']:,}".replace(",", "."), f"{r['pacientes']} pacientes · {r['repiten']} repiten",
         "#2F6F8F"),
    ])
    avisos = []
    if r["sin_cot"]:
        avisos.append(f"{r['sin_cot']} cobros en pesos sin dólar blue de su mes (no suman al total en US$)")
    if r["dudosos"]:
        avisos.append(f"{r['dudosos']} recibos reconocidos sólo por el nombre de un remedio: revisalos en «Revisar»")
    if avisos:
        st.caption(" · ".join(avisos))
    m = mensual(b)
    if vista == "Resumen":
        eje = pd.DatetimeIndex([pd.Period(x, freq="M").to_timestamp() for x in m["mes"]], name="Mes")
        st.bar_chart(pd.DataFrame({"Total US$": m["Total US$"].values}, index=eje).tail(36), height=260,
                     color="#8C2853")
        a = anual(b, hoy)
        st.dataframe(a[["Año", "Cobros", "Pacientes", "Pesos", "Dólares", "Total US$", "Promedio mensual US$",
                        "Var. % US$"]], hide_index=True, use_container_width=True, column_config=_cfg(st))
    elif vista == "Mes a mes":
        from vitae.core.helpers import nombre_mes_es

        v = m.iloc[::-1].copy()
        v.insert(0, "Mes", v["mes"].map(nombre_mes_es))
        st.dataframe(v.drop(columns=["mes"]), hide_index=True, use_container_width=True, column_config=_cfg(st))
    elif vista == "Año a año":
        a = anual(b, hoy)
        cols = [c for c in ["Año", "Meses", "Cobros", "Pacientes", "Pesos", "Var. % pesos", "Dólares", "Total US$",
                            "Var. % US$", "Promedio mensual US$", "Ticket US$", "Mismo período"] if c in a.columns]
        st.dataframe(a[cols], hide_index=True, use_container_width=True, column_config=_cfg(st))
        mx = matriz(b)
        st.markdown("##### Cada mes contra el mismo mes de otros años · US$")
        tope = float(mx.loc[MESES].max(numeric_only=True).max() or 0) if len(mx) else 0.0

        def _tono(x: Any) -> str:  # sin matplotlib: bordó más intenso cuanto más se cobró
            if pd.isna(x) or not tope:
                return ""
            return f"background-color: rgba(140, 40, 83, {0.08 + 0.55 * float(x) / tope:.2f})"

        st.dataframe(mx.style.format(lambda x: "" if pd.isna(x) else f"{x:,.0f}".replace(",", "."))
                     .map(_tono, subset=pd.IndexSlice[MESES, :]),
                     use_container_width=True)
    else:
        c1, c2 = st.columns([1.4, 1])
        buscar = c1.text_input("Buscar", key=f"{k}med_buscar", placeholder="Paciente, concepto o recibo")
        anios = ["Todos"] + [str(x) for x in sorted(b["anio"].unique(), reverse=True)]
        anio = c2.selectbox("Año", anios, key=f"{k}med_anio")
        x = b if anio == "Todos" else b[b["anio"] == int(anio)]
        if buscar.strip():
            toks = _norm(buscar).split()
            x = x[[all(t in _norm(f"{p} {c} {r}") for t in toks) for p, c, r in
                   zip(x["paciente"], x["concepto"], x["recibo"])]]
        v = x.iloc[::-1].assign(Fecha=lambda y: y["fecha"].dt.strftime("%d/%m/%Y"))
        st.dataframe(v[["Fecha", "recibo", "paciente", "concepto", "moneda", "importe", "blue", "total_usd", "clase",
                        "origen"]].rename(columns={"recibo": "Recibo", "paciente": "Paciente", "concepto": "Concepto",
                                                   "moneda": "Moneda", "importe": "Importe", "blue": "Dólar blue",
                                                   "total_usd": "Total US$", "clase": "Por qué",
                                                   "origen": "Origen"}),
                     hide_index=True, use_container_width=True, column_config=_cfg(st))
    st.download_button("Descargar Excel", data=excel(b, hoy), file_name=f"medicacion_efectivo_{hoy:%Y%m%d}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       icon=":material/download:", key=f"{k}med_xls", on_click="ignore")


def _cfg(st: Any) -> dict[str, Any]:
    cc = st.column_config
    p = {c: cc.NumberColumn(c, format="localized") for c in ("Pesos", "Pesos sin cotización", "Importe", "Dólar blue")}
    u = {c: cc.NumberColumn(c, format="localized") for c in ("Dólares", "Total US$", "Ticket US$",
                                                             "Promedio mensual US$")}
    v = {c: cc.NumberColumn(c, format="%.1f %%") for c in ("Var. % US$", "Var. % pesos")}
    return {**p, **u, **v, "Año": cc.NumberColumn("Año", format="%d")}


def _revisar(st: Any, raw_ca: pd.DataFrame | None, cat: pd.DataFrame | None, *, leer: Callable[[str], Any],
             guardar_tabla: Callable[[str, pd.DataFrame], Any] | None, usuario: str, k: str) -> None:
    """Tildar qué recibos en efectivo son de medicación (queda guardado en Caja Administración)."""
    from vitae.modulos import caja_administracion as ca

    c = candidatos(raw_ca, cat)
    if c.empty:
        st.info("No hay recibos en efectivo en Caja Administración.")
        return
    f1, f2 = st.columns([1, 1.4])
    ver = f1.segmented_control("Ver", ["Dudosos", "Medicación", "Todos"], default="Dudosos", key=f"{k}med_rev_ver",
                               label_visibility="collapsed") or "Dudosos"
    buscar = f2.text_input("Buscar", key=f"{k}med_rev_b", placeholder="Paciente, concepto o recibo",
                           label_visibility="collapsed")
    if ver == "Dudosos":
        x = c[(c["clase"] == REMEDIO) | ((c["rubro"] == ca.GENERAL) & (c["auto"] != ""))]
    elif ver == "Medicación":
        x = c[c["clase"] != ""]
    else:
        x = c
    if buscar.strip():
        toks = _norm(buscar).split()
        x = x[[all(t in _norm(f"{p} {co} {ca.nro(n)}") for t in toks) for p, co, n in
               zip(x["paciente"], x["concepto"], x["numero_recibo"])]]
    x = x.sort_values("_fecha", ascending=False).head(400)
    if x.empty:
        st.info("No hay recibos para revisar." if ver == "Dudosos" else "No hay recibos con ese filtro.")
        return
    t = pd.DataFrame({"_id": x["id"].values, "Medicación": (x["clase"] != "").values,
                      "Fecha": x["_fecha"].dt.strftime("%d/%m/%Y").values, "Recibo": x["numero_recibo"].map(ca.nro).values,
                      "Paciente": x["paciente"].values, "Concepto": x["concepto"].values,
                      "Importe": [ca.dinero(i, m) for i, m in zip(x["_importe"], x["moneda"])],
                      "Por qué": [cl or ("marcado general" if r == ca.GENERAL else "") for cl, r in
                                  zip(x["clase"], x["rubro"])]})
    v = st.session_state.get(f"{k}med_rev_v", 0)
    ed = st.data_editor(t, key=f"{k}med_rev_ed_{ver}_{v}", hide_index=True, use_container_width=True,
                        column_order=["Medicación", "Fecha", "Recibo", "Paciente", "Concepto", "Importe", "Por qué"],
                        disabled=["Fecha", "Recibo", "Paciente", "Concepto", "Importe", "Por qué"],
                        column_config={"Medicación": st.column_config.CheckboxColumn("Medicación")})
    antes = dict(zip(t["_id"], t["Medicación"]))
    cambios = {i: (ca.MEDICACION if bool(m) else ca.GENERAL) for i, m in zip(ed["_id"], ed["Medicación"])
               if bool(m) != bool(antes.get(i))}
    if st.button(f"Guardar ({len(cambios)} cambios)", type="primary", key=f"{k}med_rev_ok_{v}",
                 disabled=not cambios or guardar_tabla is None, icon=":material/save:"):
        nuevo, hist, n = ca.marcar_rubros(raw_ca, leer(ca.TABLA_HISTORIAL), cambios, usuario=usuario)
        try:
            guardar_tabla(ca.TABLA, nuevo)
            guardar_tabla(ca.TABLA_HISTORIAL, hist)
        except Exception as exc:
            if type(exc).__name__ in {"RerunException", "StopException"}:
                raise
            st.error(f"No se pudo guardar ({type(exc).__name__}): {exc}")
            return
        st.session_state[f"{k}med_rev_v"] = v + 1
        st.toast(f"{n} recibos actualizados.", icon=":material/check_circle:")
        st.rerun()
