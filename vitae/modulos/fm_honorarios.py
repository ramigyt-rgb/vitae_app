"""Facturación Médicos · Honorarios VMR del profesional: lo que VMR facturó de sus prácticas y su 20 %
(``honorarios.py``). Se lee de Prácticas VMR y Honorarios médicos (planilla principal); acá no se escribe nada:
los pagos se registran en Honorarios médicos → Liquidar."""
from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

from vitae.core.helpers import nombre_mes_es
from vitae.modulos import facturacion_medicos as fm
from vitae.modulos import honorarios as hn

SECCION = "Honorarios VMR"


def datos(almacen: Any, profesional: str) -> pd.DataFrame:
    """Los honorarios del profesional, armados al momento desde Prácticas VMR (con lo pagado guardado)."""
    leer = getattr(almacen, "_leer", None)
    if leer is None:
        return hn.preparar(None).iloc[0:0]
    tabla, _ = hn.sincronizar(leer(hn.TABLA_PRACTICAS), leer(hn.TABLA), hn._leer_med(leer))
    return hn.del_profesional(hn.preparar(tabla), profesional)


def tarjetas(st: Any, x: pd.DataFrame, hoy: date) -> None:
    k = hn.resumen(x)
    ars = x[x["_moneda"] == "ARS"]
    u12 = ars[ars["_fecha"] > pd.Timestamp(hoy) - pd.DateOffset(months=12)]
    fm._tarjetas(st, [("Facturado por VMR (12 meses)", fm.pesos(u12["_facturado"].sum()), f"{len(u12)} prácticas"),
                      ("Honorarios a cobrarle a VMR", fm.pesos(k["saldo"]), "VMR ya cobró", "#8C2853"),
                      ("A liquidar cuando VMR cobre", fm.pesos(k["a_liquidar"]), "", "#C7798F"),
                      ("Honorarios pagados", fm.pesos(k["pagado"]), "", "#6E9C3A")])


def render(st: Any, almacen: Any, profesional: str, hoy: date) -> None:
    x = datos(almacen, profesional)
    if x.empty:
        st.info(f"No hay prácticas de VMR de {profesional}.")
        return
    tarjetas(st, x, hoy)
    ars = x[x["_moneda"] == "ARS"]
    if len(ars):
        g = ars.groupby("_mes").agg(Prácticas=("id", "count"), Facturado=("_facturado", "sum"),
                                    Honorarios=("_importe", "sum"), Pagado=("_pagado", "sum"), Saldo=("_saldo", "sum"),
                                    **{"A liquidar": ("_importe", lambda s: float(s[ars.loc[s.index, "_a_liquidar"]].sum()))}
                                    ).sort_index(ascending=False).reset_index()
        try:
            import plotly.graph_objects as go

            m = g.iloc[::-1].tail(18)
            meses = [nombre_mes_es(v) if v else "" for v in m["_mes"]]
            fig = go.Figure([go.Bar(x=meses, y=m["Pagado"], name="Pagado", marker_color="#6E9C3A"),
                             go.Bar(x=meses, y=m["Saldo"], name="A cobrarle a VMR", marker_color="#8C2853"),
                             go.Bar(x=meses, y=m["A liquidar"], name="A liquidar cuando VMR cobre", marker_color="#E7C4D1")])
            fig.update_layout(barmode="stack", height=300, margin=dict(l=10, r=10, t=30, b=10), separators=",.",
                              title=dict(text=f"Honorarios ({hn.PORCENTAJE:g} %) por mes de la práctica", font=dict(size=14)),
                              legend=dict(orientation="h", y=1.18), plot_bgcolor="rgba(0,0,0,0)",
                              yaxis=dict(gridcolor="#EFE8EB", tickprefix="$ "))
            st.plotly_chart(fig, use_container_width=True)
        except Exception:
            pass
    t1, t2, t3 = st.tabs(["Prácticas", "Por mes", "Por procedimiento"])
    with t1:
        fm._tabla_pesos(st, hn.detalle(x).drop(columns=["Médico"]), ["Facturado", "Honorario", "Pagado"])
    with t2:
        if len(ars):
            fm._tabla_pesos(st, g.assign(_mes=g["_mes"].map(lambda v: nombre_mes_es(v) if v else "")).rename(
                columns={"_mes": "Mes"}), ["Facturado", "Honorarios", "Pagado", "Saldo", "A liquidar"])
    with t3:
        if len(ars):
            p = ars.groupby("procedimiento").agg(Prácticas=("id", "count"), Facturado=("_facturado", "sum"),
                                                 Honorarios=("_importe", "sum")).sort_values("Facturado", ascending=False)
            fm._tabla_pesos(st, p.reset_index().rename(columns={"procedimiento": "Procedimiento"}),
                            ["Facturado", "Honorarios"])
    st.download_button("Liquidación de honorarios VMR (Excel)", data=hn.excel_liquidacion(x, profesional),
                       file_name=f"honorarios_vmr_{profesional.replace(' ', '_').replace('.', '')}_{hoy:%Y%m%d}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       icon=":material/download:", key="fm_hon_xls", on_click="ignore")
