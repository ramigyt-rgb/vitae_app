"""Banco Macro VMR / Banco Galicia VM → Análisis (la lógica está en ``banco_macro_analisis.py``)."""
from __future__ import annotations

from typing import Any, Callable

import pandas as pd

from vitae.modulos import banco_macro as bm
from vitae.modulos import banco_macro_analisis as ba

K = "bmacro_an"
VISTAS = ["Flujo", "Rubros", "Costo bancario", "Ingresos", "Pagos", "Liquidez", "Calendario", "Comparar", "Alertas"]
VINO, VERDE, ROJO, OCRE, AZUL, GRIS = "#8C2853", "#2F7D4F", "#A33B4C", "#C9895B", "#3E6FA8", "#8A7F85"
_LAYOUT = {"margin": {"l": 10, "r": 10, "t": 10, "b": 10}, "legend": {"orientation": "h"}, "separators": ",.",
           "yaxis": {"tickformat": ",.0f"}}


def render(st: Any, *, m: pd.DataFrame, leer: Callable[[str], pd.DataFrame | None], hoy: Any,
           cuenta: bm.Cuenta | None = None) -> None:
    cu = cuenta or bm.MACRO
    x_todo = ba.base(m)
    if x_todo.empty:
        st.info("Todavía no hay movimientos para analizar.")
        return
    nombres = ba.nombres(m, _leer(leer, cu.arca), _leer(leer, cu.tabla_cobros))
    meses = ba.meses_de(x_todo)
    opciones = _periodos(meses)
    c1, c2 = st.columns([1, 3.2])
    per = c1.selectbox("Período", list(opciones), key=f"{K}_per", label_visibility="collapsed")
    desde, hasta = opciones.get(per, (None, None))
    vista = c2.segmented_control("Análisis", VISTAS, key=f"{K}_vista", label_visibility="collapsed") or VISTAS[0]
    x = ba.periodo(x_todo, desde, hasta)
    if x.empty:
        st.info("No hay movimientos en ese período.")
        return
    if vista == "Flujo":
        _flujo(st, m, x, desde, hasta)
    elif vista == "Rubros":
        _rubros(st, x)
    elif vista == "Costo bancario":
        _costo(st, x)
    elif vista == "Ingresos":
        _ingresos(st, x, nombres, leer, hoy, cu)
    elif vista == "Pagos":
        _pagos(st, x, nombres)
    elif vista == "Liquidez":
        _liquidez(st, m)
    elif vista == "Calendario":
        _calendario(st, x)
    elif vista == "Comparar":
        _comparar(st, m, meses)
    else:
        _alertas(st, m, nombres, hoy)
    practicas = _practicas(leer, hoy, cu)
    st.download_button("Excel del análisis", data=ba.excel(m, nombres, desde=desde, hasta=hasta, practicas=practicas,
                                                            cobros=_leer(leer, cu.tabla_cobros)),
                       file_name=f"{cu.tabla}_analisis_{(desde or meses[0])}_{(hasta or meses[-1])}.xlsx",
                       key=f"{K}_xls", icon=":material/download:", use_container_width=True)


# ---------------------------------------------------------------------------
# Ayudas
# ---------------------------------------------------------------------------
def _leer(leer: Callable[[str], Any], tabla: str) -> pd.DataFrame | None:
    try:
        v = leer(tabla)
        return v if isinstance(v, pd.DataFrame) else None
    except Exception:
        return None


def _practicas(leer: Callable[[str], Any], hoy: Any, cu: bm.Cuenta | None = None) -> pd.DataFrame | None:
    raw = _leer(leer, (cu or bm.MACRO).practicas)
    if raw is None or raw.empty:
        return None
    try:
        from vitae.modulos import control_facturacion as cf

        return cf.preparar(raw, hoy)[0]
    except Exception:
        return None


def _periodos(meses: list[str]) -> dict[str, tuple[str | None, str | None]]:
    ultimo = meses[-1]
    out: dict[str, tuple[str | None, str | None]] = {}
    for n in (3, 6, 12):
        if len(meses) > n or n == 3:
            out[f"Últimos {n} meses"] = (ba.mes_anterior(ultimo, n - 1), ultimo)
    for anio in sorted({mm[:4] for mm in meses}, reverse=True):
        out[f"Año {anio}"] = (f"{anio}-01", f"{anio}-12")
    for mm in reversed(meses):
        out[_mes_txt(mm)] = (mm, mm)
    out["Todo"] = (None, None)
    return out


def _mes_txt(mes: str) -> str:
    nombres = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre",
               "Noviembre", "Diciembre"]
    return f"{nombres[int(mes[5:]) - 1]} {mes[:4]}"


def _kpis(tarjetas: list[tuple[str, str, str, str]]) -> None:
    from vitae.core.ui import tarjetas_kpi

    tarjetas_kpi(tarjetas)


def _cfg(st: Any, dinero: list[str] = (), pct: list[str] = (), fechas: list[str] = (), dias: list[str] = ()
         ) -> dict[str, Any]:
    cc = st.column_config
    out: dict[str, Any] = {c: cc.NumberColumn(c, format="localized") for c in dinero}
    out.update({c: cc.NumberColumn(c, format="%.1f %%") for c in pct})
    out.update({c: cc.DateColumn(c, format="DD/MM/YYYY") for c in fechas})
    out.update({c: cc.NumberColumn(c, format="%.0f") for c in dias})
    return out


def _tabla(st: Any, df: pd.DataFrame, *, dinero: list[str] = (), pct: list[str] = (), fechas: list[str] = (),
           dias: list[str] = (), alto: int | None = None) -> None:
    meses = [c for c in df.columns if isinstance(c, str) and len(c) == 7 and c[4] == "-"]
    d = df.rename(columns={c: _mes_txt(c)[:3] + " " + c[2:4] for c in meses})
    dinero = list(dinero) + [_mes_txt(c)[:3] + " " + c[2:4] for c in meses]
    st.dataframe(d, hide_index=True, use_container_width=True, height=alto or min(80 + 35 * len(d), 560),
                 column_config=_cfg(st, dinero, pct, fechas, dias))


def _grafico(st: Any, fig: Any, alto: int = 300) -> None:
    fig.update_layout(height=alto, **_LAYOUT)
    st.plotly_chart(fig, use_container_width=True)


def _go() -> Any:
    try:
        import plotly.graph_objects as go

        return go
    except Exception:
        return None


def _p(v: float) -> str:
    return bm.pesos(v)


def _pct(v: float | None) -> str:
    return "" if v is None else f"{v:,.1f} %".replace(",", "X").replace(".", ",").replace("X", ".")


# ---------------------------------------------------------------------------
# Vistas
# ---------------------------------------------------------------------------
def _flujo(st: Any, m: pd.DataFrame, x: pd.DataFrame, desde: str | None, hasta: str | None) -> None:
    f = ba.flujo_mensual(m)
    f = f[f["Mes"].isin(set(x["mes"]))].reset_index(drop=True)
    a = ba.acumulado(f)
    _kpis([("Entradas", _p(a["entradas"]), f"{_p(a['entradas_mes'])} por mes", VERDE),
           ("Salidas", _p(a["salidas"]), f"{_p(a['salidas_mes'])} por mes", ROJO),
           ("Neto", _p(a["neto"]), f"{a['meses']} mes(es)", VINO if a["neto"] >= 0 else ROJO),
           ("Saldo al final", _p(float(f["Saldo final"].iloc[-1])), f"mínimo {_p(float(f['Saldo mínimo'].min()))}",
            AZUL)])
    go = _go()
    if go is not None and len(f):
        etiquetas = [_mes_txt(mm)[:3] + " " + mm[2:4] for mm in f["Mes"]]
        fig = go.Figure([go.Bar(x=etiquetas, y=f["Entradas"], name="Entradas", marker_color=VERDE),
                         go.Bar(x=etiquetas, y=-f["Salidas"], name="Salidas", marker_color=ROJO),
                         go.Scatter(x=etiquetas, y=f["Neto"], name="Neto", mode="lines+markers",
                                    line={"color": VINO, "width": 2.5}),
                         go.Scatter(x=etiquetas, y=f["Saldo final"], name="Saldo final", mode="lines+markers",
                                    line={"color": AZUL, "width": 2, "dash": "dot"})])
        fig.update_layout(barmode="relative")
        _grafico(st, fig)
        sd = ba.saldo_diario(m)
        sd = sd[(sd["fecha"].dt.strftime("%Y-%m") >= (desde or "")) &
                (sd["fecha"].dt.strftime("%Y-%m") <= (hasta or "9999"))]
        if len(sd) > 1:
            fig2 = go.Figure([go.Scatter(x=sd["fecha"], y=sd["saldo"], name="Saldo al cierre", fill="tozeroy",
                                         line={"color": VINO, "width": 2}),
                              go.Scatter(x=sd["fecha"], y=sd["minimo"], name="Mínimo del día",
                                         line={"color": OCRE, "width": 1, "dash": "dot"})])
            fig2.add_hline(y=0, line_color=ROJO, line_width=1)
            _grafico(st, fig2, 260)
    _tabla(st, f.assign(Mes=f["Mes"].map(_mes_txt)),
           dinero=["Entradas", "Salidas", "Neto", "Entre cuentas propias", "Costo bancario", "ARCA", "Saldo inicial",
                   "Saldo final", "Saldo promedio", "Saldo mínimo"], dias=["Días en descubierto", "Movimientos"])


def _rubros(st: Any, x: pd.DataFrame) -> None:
    sentido = st.segmented_control("Sentido", ["Salidas", "Entradas"], key=f"{K}_rub_s",
                                   label_visibility="collapsed") or "Salidas"
    t = ba.rubros_por_mes(x, sentido.lower())
    if t.empty:
        st.info("No hay movimientos.")
        return
    go = _go()
    if go is not None:
        c1, c2 = st.columns([1, 1.6])
        with c1:
            fig = go.Figure([go.Pie(labels=t["Rubro"], values=t["Total"], hole=0.55, textinfo="percent",
                                    sort=False)])
            fig.update_layout(showlegend=False)
            _grafico(st, fig, 280)
        with c2:
            meses = [c for c in t.columns if isinstance(c, str) and len(c) == 7 and c[4] == "-"]
            fig = go.Figure([go.Bar(x=[_mes_txt(mm)[:3] + " " + mm[2:4] for mm in meses], y=[r[mm] for mm in meses],
                                    name=r["Rubro"]) for r in t.to_dict("records")])
            fig.update_layout(barmode="stack")
            _grafico(st, fig, 280)
    _tabla(st, t, dinero=["Total"], pct=["%"])


def _costo(st: Any, x: pd.DataFrame) -> None:
    c = ba.costo_bancario(x)
    if c.empty:
        return
    total = float(c["Total"].sum())
    n = len(c)
    op = x[x["operativo"]]
    sal = float(-op.loc[op["importe"] < 0, "importe"].sum())
    ley = float(c[bm.R_LEY].sum())
    _kpis([("Costo bancario", _p(total), f"{_p(total / n)} por mes", OCRE),
           ("Sobre las salidas", _pct(total / sal * 100 if sal else 0.0), "de lo que salió", OCRE),
           ("Al año, a este ritmo", _p(total / n * 12), "proyección", ROJO),
           ("Impuesto al cheque", _p(ley), f"{_pct(ley / total * 100 if total else 0.0)} del costo", GRIS)])
    go = _go()
    if go is not None:
        etiquetas = [_mes_txt(mm)[:3] + " " + mm[2:4] for mm in c["Mes"]]
        fig = go.Figure([go.Bar(x=etiquetas, y=c[r], name=r) for r in bm.COSTO_BANCARIO if c[r].abs().sum() > 0])
        fig.update_layout(barmode="stack")
        _grafico(st, fig, 280)
    _tabla(st, c.assign(Mes=c["Mes"].map(_mes_txt)), dinero=[*bm.COSTO_BANCARIO, "Total"],
           pct=["% de las salidas", "Ley 25.413 s/débitos %", "Ley 25.413 s/créditos %", "SIRCREB s/créditos %"])
    d = ba.detalle_comisiones(x)
    if len(d):
        st.markdown("**Comisiones, mantenimiento e intereses**")
        _tabla(st, d, dinero=["Total"], dias=["Veces"])
    sub = ba.comisiones_que_subieron(x)
    if len(sub):
        st.warning("Cargos del banco que aumentaron: " + "; ".join(
            f"{r['Concepto'].title()} {_mes_txt(r['Mes'])[:3]} {_p(r['Antes'])} → {_p(r['Ahora'])} "
            f"(+{_pct(r['Aumento %'])})" for r in sub.head(5).to_dict("records")))


def _ingresos(st: Any, x: pd.DataFrame, nombres: dict[str, str], leer: Callable[[str], Any], hoy: Any,
              cu: bm.Cuenta | None = None) -> None:
    cu = cu or bm.MACRO
    os_ = ba.obras_sociales(x, nombres, pd.Timestamp(hoy))
    pag = ba.contrapartes(x, nombres, sentido="entradas")
    con = ba.concentracion(pag)
    op = x[x["operativo"]]
    ent = float(op.loc[op["importe"] > 0, "importe"].sum())
    tot_os = float(os_["Total"].sum()) if len(os_) else 0.0
    _kpis([("Cobros de obras sociales", _p(tot_os), f"{_pct(tot_os / ent * 100 if ent else 0.0)} de las entradas",
            AZUL),
           ("Principal pagador", _pct(con["top1"]), (pag["Nombre"].iloc[0] or pag["CUIT"].iloc[0])[:28] if len(pag)
            else "", VINO),
           ("Los 3 primeros", _pct(con["top3"]), "de las entradas", VINO),
           ("Obras sociales atrasadas", str(int(os_["Atrasada"].sum())) if len(os_) else "0",
            "pagan menos seguido que lo habitual", ROJO if len(os_) and os_["Atrasada"].any() else VERDE)])
    if len(os_):
        go = _go()
        t = ba.obras_sociales_por_mes(x, nombres)
        meses = [c for c in t.columns if isinstance(c, str) and len(c) == 7 and c[4] == "-"]
        if go is not None and len(meses) > 0:
            fig = go.Figure([go.Bar(x=[_mes_txt(mm)[:3] + " " + mm[2:4] for mm in meses], y=[r[mm] for mm in meses],
                                    name=r["Obra social"][:30]) for r in t.head(10).to_dict("records")])
            fig.update_layout(barmode="stack")
            _grafico(st, fig, 280)
        vista = os_.assign(Atrasada=os_["Atrasada"].map(lambda v: "🔴" if v else ""))
        _tabla(st, vista, dinero=["Total", "Promedio"], pct=["%"], fechas=["Último cobro"],
               dias=["Cobros", "Cada cuántos días", "Días sin cobrar"])
        _tabla(st, t, dinero=["Total"])
    dc = ba.dias_de_cobro(_leer(leer, cu.tabla_cobros), _practicas(leer, hoy, cu))
    if len(dc):
        st.markdown("**Días desde la factura hasta el cobro** (cobros asociados a facturas)")
        _tabla(st, dc, dinero=["Cobrado", "Débitos"], dias=["Cobros", "Días promedio", "Días mínimo", "Días máximo"])
    otros = pag[pag["Tipo"] != bm.R_OS] if len(pag) else pag
    if len(otros):
        st.markdown("**Otros ingresos por pagador**")
        _tabla(st, otros.head(30), dinero=["Total", "Promedio", "Mayor"], pct=["%"], fechas=["Primero", "Último"],
               dias=["Movimientos", "Meses"])


def _pagos(st: Any, x: pd.DataFrame, nombres: dict[str, str]) -> None:
    d = ba.contrapartes(x, nombres, sentido="salidas")
    if d.empty:
        st.info("No hay pagos.")
        return
    con = ba.concentracion(d)
    tp = ba.por_tipo_de_pago(x)
    fac = float(tp.loc[tp["Motivo"] == "Factura", "Total"].sum()) if len(tp) else 0.0
    hon = float(tp.loc[tp["Motivo"] == "Honorarios", "Total"].sum()) if len(tp) else 0.0
    _kpis([("Destinatarios", str(len(d)), f"{int(d['Movimientos'].sum())} pagos", VINO),
           ("Los 5 primeros", _pct(con["top5"]), "de las salidas", VINO),
           ("Proveedores (FAC)", _p(fac), "transferencias", ROJO),
           ("Honorarios (HON)", _p(hon), "transferencias", OCRE)])
    go = _go()
    if go is not None and len(tp):
        meses = [c for c in tp.columns if isinstance(c, str) and len(c) == 7 and c[4] == "-"]
        fig = go.Figure([go.Bar(x=[_mes_txt(mm)[:3] + " " + mm[2:4] for mm in meses], y=[r[mm] for mm in meses],
                                name=r["Motivo"]) for r in tp.to_dict("records")])
        fig.update_layout(barmode="stack")
        _grafico(st, fig, 260)
    buscar = st.text_input("Buscar", key=f"{K}_pag_b", placeholder="Nombre o CUIT", label_visibility="collapsed")
    if buscar.strip():
        toks = bm._norm(buscar).split()
        d = d[[all(t in bm._norm(f"{a} {b}") for t in toks) for a, b in zip(d["Nombre"], d["CUIT"])]]
    _tabla(st, d.head(60), dinero=["Total", "Promedio", "Mayor"], pct=["%"], fechas=["Primero", "Último"],
           dias=["Movimientos", "Meses"])
    if len(tp):
        _tabla(st, tp, dinero=["Total"])


def _liquidez(st: Any, m: pd.DataFrame) -> None:
    lq = ba.liquidez(m)
    cob = lq["dias_cobertura"]
    _kpis([("Saldo en el banco", _p(lq["saldo"]), f"al {lq['al']:%d/%m/%Y}" if lq["al"] is not None else "",
            VINO if lq["saldo"] >= 0 else ROJO),
           ("Sale por día", _p(lq["salida_diaria"]), f"promedio de {lq['dias']} días", ROJO),
           ("Días cubiertos", "—" if cob is None else f"{cob:,.0f}".replace(",", "."), "el saldo alcanza para",
            VERDE if cob and cob >= 30 else OCRE if cob and cob >= 10 else ROJO),
           ("Peor semana", _p(-lq["peor_semana"]),
            f"desde el {lq['peor_semana_desde']:%d/%m/%Y}" if lq["peor_semana_desde"] is not None else "", ROJO)])
    _kpis([("Días en descubierto", str(lq["dias_descubierto"]), f"{_pct(lq['pct_descubierto'])} de los días",
            ROJO if lq["dias_descubierto"] else VERDE),
           ("Peor saldo", _p(lq["minimo"]), f"el {lq['minimo_fecha']:%d/%m/%Y}" if lq["minimo_fecha"] is not None else "",
            ROJO if lq["minimo"] < 0 else VERDE),
           ("Intereses por descubierto", _p(lq["intereses"]), f"últimos {lq['dias']} días", OCRE),
           ("Entra por día", _p(lq["entrada_diaria"]), f"promedio de {lq['dias']} días", VERDE)])
    go = _go()
    sd = ba.saldo_diario(m)
    if go is not None and len(sd) > 1:
        sd["media"] = sd["saldo"].rolling(30, min_periods=1).mean()
        fig = go.Figure([go.Scatter(x=sd["fecha"], y=sd["saldo"], name="Saldo al cierre", line={"color": VINO}),
                         go.Scatter(x=sd["fecha"], y=sd["minimo"], name="Mínimo del día",
                                    line={"color": OCRE, "width": 1, "dash": "dot"}),
                         go.Scatter(x=sd["fecha"], y=sd["media"], name="Promedio 30 días",
                                    line={"color": AZUL, "width": 1.5})])
        fig.add_hline(y=0, line_color=ROJO, line_width=1)
        _grafico(st, fig, 320)


def _calendario(st: Any, x: pd.DataFrame) -> None:
    d = ba.por_dia_del_mes(x)
    go = _go()
    if go is not None and len(d):
        fig = go.Figure([go.Bar(x=d["Día"], y=d["Entradas"], name="Entradas", marker_color=VERDE),
                         go.Bar(x=d["Día"], y=-d["Salidas"], name="Salidas", marker_color=ROJO)])
        fig.update_layout(barmode="relative", xaxis={"dtick": 1})
        _grafico(st, fig, 300)
    c1, c2 = st.columns(2)
    with c1:
        _tabla(st, ba.por_semana_del_mes(x), dinero=["Entradas", "Salidas", "Neto"])
    with c2:
        _tabla(st, ba.por_dia_de_semana(x), dinero=["Entradas", "Salidas"], dias=["Movimientos"])


def _comparar(st: Any, m: pd.DataFrame, meses: list[str]) -> None:
    mes = st.selectbox("Mes", list(reversed(meses)), key=f"{K}_cmp_mes", format_func=_mes_txt,
                       label_visibility="collapsed")
    t = ba.comparar(m, mes)

    def marca(v: float | None, sentido: str) -> str:
        if v is None or pd.isna(v) or abs(v) < 0.5:
            return ""
        bueno = (v > 0) == (sentido == "+")
        return "🟢" if bueno else "🔴"

    t[""] = [marca(v, s) for v, s in zip(t["Var. % mes"], t["_mejor_si"])]
    t = t.drop(columns="_mejor_si")
    t = t[["", *[c for c in t.columns if c != ""]]]
    _tabla(st, t, dinero=["Este mes", "Mes anterior", "Promedio 3 meses", "Mismo mes año anterior"],
           pct=["Var. % mes", "Var. % promedio", "Var. % año"], alto=600)


def _alertas(st: Any, m: pd.DataFrame, nombres: dict[str, str], hoy: Any) -> None:
    a = ba.alertas(m, nombres, pd.Timestamp(hoy))
    n = ba.cantidad_alertas(a)
    _kpis([("Alertas", str(n), "últimos 60 días", ROJO if n else VERDE),
           ("Salidas fuera de lo común", str(len(a["inusuales"])), "", OCRE if len(a["inusuales"]) else VERDE),
           ("Posibles pagos repetidos", str(len(a["duplicados"])), "", ROJO if len(a["duplicados"]) else VERDE),
           ("Destinatarios nuevos", str(len(a["nuevos"])), "", OCRE if len(a["nuevos"]) else VERDE)])
    if not n:
        st.success("Sin alertas.")
        return
    if len(a["huecos"]):
        st.warning("Faltan importar movimientos del banco: " + ", ".join(
            f"antes del {r['fecha']:%d/%m/%Y} ({_p(r['importe'])})" for r in a["huecos"].to_dict("records")))
    if a["intereses"] > 0:
        st.warning(f"Intereses por descubierto: {_p(a['intereses'])} ({a['dias_descubierto']} días en descubierto).")
    for clave, titulo, dinero, extra in (
            ("duplicados", "Posibles pagos repetidos", ["Importe"], {"fechas": ["Fecha", "Otra fecha"]}),
            ("inusuales", "Salidas fuera de lo común", ["Importe", "Habitual"], {"fechas": ["Fecha"]}),
            ("nuevos", "Destinatarios nuevos", ["Importe"], {"fechas": ["Fecha"]}),
            ("os_atrasadas", "Obras sociales que no pagan hace más de lo habitual", ["Total", "Promedio"],
             {"fechas": ["Último cobro"], "dias": ["Cobros", "Cada cuántos días", "Días sin cobrar"]}),
            ("comisiones", "Cargos del banco que aumentaron", ["Antes", "Ahora"], {"pct": ["Aumento %"]})):
        t = a[clave]
        if len(t):
            st.markdown(f"**{titulo}**")
            t = t.drop(columns=[c for c in ("clave", "otra_clave", "Atrasada", "%") if c in t.columns])
            if "Veces lo habitual" in t.columns:
                t = t.assign(**{"Veces lo habitual": t["Veces lo habitual"].round(1)})
            _tabla(st, t, dinero=dinero, **extra)
