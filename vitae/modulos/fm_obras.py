"""Facturación Médicos · OSPE, OSDE y Swiss Medical: lo facturado a cada una y lo pendiente de cobro.

- **OSPE y OSDE**: le facturan la Dra. Soler y el Dr. Char por separado, desde su CUIT. Las facturas salen de las
  emitidas en ARCA de cada profesional (``fm_arca``; canal por el receptor) y se traen a ``fm_facturas`` sin
  duplicar. El cobro se marca a mano (OSPE tiene su plataforma para verificarlo).
- **Swiss Medical**: sólo con la facturación del Dr. Char; las facturas las emite VMR y las carga Ramiro a mano
  (no se vinculan solas con Facturación VMR). Swiss paga a los 60 días, el primer día hábil del mes
  (``fm.pago_swiss``): llegada esa fecha se da por cobrada; si no pagó, se marca «Reclamar».
- Atrasada: más de ``fm.ATRASO_DIAS`` (61) días sin cobrar. Cobrado distinto de lo facturado = débito
  (``liquidado`` guarda lo cobrado cuando no es el total).
"""
from __future__ import annotations

import io
from datetime import date, datetime
from typing import Any

import pandas as pd

from vitae.core.helpers import nombre_mes_es
from vitae.modulos import facturacion_medicos as fm

CANALES_OS = ["OSPE", "OSDE", fm.SWISS]
_VERDE, _ROSA, _BORDO = "#6E9C3A", "#E7C4D1", "#8C2853"


def _var(a: float, b: float) -> float | None:
    return (a / b - 1) * 100 if b else None


def preparar(fac: pd.DataFrame, canal: str, hoy: date) -> pd.DataFrame:
    """Las facturas del canal (no anuladas) con días, atraso, vencimiento, débito y situación."""
    x = fac[(fac["canal"] == canal) & ~fac["_anulada"]].copy()
    h = pd.Timestamp(hoy)
    x["_vence"] = x["_pago_esperado"] if canal == fm.SWISS else x["_fecha"] + pd.Timedelta(days=fm.ATRASO_DIAS - 1)
    fin = x["_fecha_cobro"].where(x["_cobrada"] & x["_fecha_cobro"].notna(), h)
    x["_dias"] = (fin - x["_fecha"]).dt.days
    x["_dias_cobro"] = x["_dias"].where(x["_cobrada"] & x["_fecha_cobro"].notna())
    x["_reclamar"] = x["estado"].str.lower().str.startswith("reclam")
    x["_atrasada"] = (~x["_cobrada"] & (x["_reclamar"] | ((h - x["_fecha"]).dt.days >= fm.ATRASO_DIAS))).astype(bool)
    deb = (x["_facturado"] - x["_cobrado"]).where(x["_cobrada"], 0.0)
    x["_debito"] = deb.where(deb.abs() >= 1, 0.0).astype(float)
    x["_situacion"] = [
        "Cobrada (fecha de pago de Swiss)" if auto else ("Cobrada (histórico)" if "histórico" in ob else "Cobrada")
        if cob else "Reclamar" if rec else "Atrasada" if atr else "Al día"
        for auto, cob, rec, atr, ob in zip(x["_cobro_auto"], x["_cobrada"], x["_reclamar"], x["_atrasada"],
                                           x["observaciones"])]
    return x


def indicadores(x: pd.DataFrame, hoy: date) -> dict[str, Any]:
    h = pd.Timestamp(hoy)
    u12 = x[(x["_fecha"] > h - pd.DateOffset(months=12)) & (x["_fecha"] <= h)]
    p12 = x[(x["_fecha"] > h - pd.DateOffset(months=24)) & (x["_fecha"] <= h - pd.DateOffset(months=12))]
    anio = x[x["_fecha"].dt.year == hoy.year]
    pend, atr = x[~x["_cobrada"]], x[x["_atrasada"]]
    cob = x[x["_cobrada"] & x["_dias_cobro"].notna()]
    cob12 = cob[cob["_fecha_cobro"] > h - pd.DateOffset(months=12)]
    prox = pend[pend["_vence"].notna() & (pend["_vence"] >= h)].sort_values("_vence")
    proximo = None
    if len(prox):
        f0 = prox["_vence"].iloc[0]
        proximo = (f0, float(prox.loc[prox["_vence"] == f0, "_facturado"].sum()))
    return {"u12": float(u12["_facturado"].sum()), "var12": _var(float(u12["_facturado"].sum()), float(p12["_facturado"].sum())),
            "anio": float(anio["_facturado"].sum()), "facturas_anio": int(len(anio)),
            "cobrado12": float(cob12["_cobrado"].sum()),
            "pendiente": float(pend["_facturado"].sum()), "pendientes": int(len(pend)),
            "atrasado": float(atr["_facturado"].sum()), "atrasadas": int(len(atr)),
            "dias": float(cob["_dias_cobro"].mean()) if len(cob) else None,
            "en_termino": float((cob["_dias_cobro"] < fm.ATRASO_DIAS).mean() * 100) if len(cob) else None,
            "debitos": float(x["_debito"].clip(lower=0).sum()), "proximo": proximo}


def por_mes(x: pd.DataFrame) -> pd.DataFrame:
    """Por mes de la factura: facturado, cobrado, pendiente, atrasado y días promedio de cobro."""
    if x.empty:
        return pd.DataFrame()
    g = x.assign(_pend=x["_facturado"].where(~x["_cobrada"], 0.0), _atr=x["_facturado"].where(x["_atrasada"], 0.0))
    t = g.groupby("_periodo").agg(Facturas=("id", "count"), Facturado=("_facturado", "sum"), Cobrado=("_cobrado", "sum"),
                                  Pendiente=("_pend", "sum"), Atrasado=("_atr", "sum"),
                                  Días=("_dias_cobro", "mean"), Débitos=("_debito", "sum")).sort_index(ascending=False)
    t["Días"] = t["Días"].round(0)
    return t.reset_index().rename(columns={"_periodo": "Mes", "Días": "Días promedio de cobro"})


def por_profesional(x: pd.DataFrame, hoy: date) -> pd.DataFrame:
    if x.empty:
        return pd.DataFrame()
    filas = []
    for n, g in x.groupby("profesional"):
        k = indicadores(g, hoy)
        filas.append({"Profesional": n, "Facturas": len(g), "Facturado": float(g["_facturado"].sum()),
                      "Últimos 12 meses": k["u12"], "Cobrado": float(g["_cobrado"].sum()), "Pendiente": k["pendiente"],
                      "Atrasado": k["atrasado"], "Días promedio de cobro": round(k["dias"]) if k["dias"] is not None else None,
                      "Débitos": k["debitos"]})
    return pd.DataFrame(filas).sort_values("Facturado", ascending=False)


def calendario(x: pd.DataFrame, hoy: date) -> pd.DataFrame:
    """Swiss: lo que falta cobrar, por fecha de pago."""
    p = x[~x["_cobrada"] & x["_vence"].notna()]
    if p.empty:
        return pd.DataFrame()
    g = p.groupby("_vence").agg(Facturas=("id", "count"), Importe=("_facturado", "sum")).sort_index().reset_index()
    g["Fecha de pago"] = g["_vence"].dt.strftime("%d/%m/%Y")
    g["Faltan (días)"] = (g["_vence"] - pd.Timestamp(hoy)).dt.days
    return g[["Fecha de pago", "Faltan (días)", "Facturas", "Importe"]]


def faltan_de_arca(almacen: Any, fac: pd.DataFrame, canal: str) -> pd.DataFrame:
    """Emitidas en ARCA a OSPE / OSDE que todavía no están en Facturas."""
    from vitae.modulos import facturacion_medicos_pro as pro

    a = pro.preparar_arca(almacen.leer(fm.TABLA_ARCA))
    if a.empty:
        return a
    falta = pro.emitidas_sin_cargar(a, fac)
    mapa = pro.mapa_receptores(almacen.leer(fm.TABLA_RECEPTORES))
    return falta[[pro.canal_de(c, d, mapa) == canal for c, d in zip(falta["contraparte"], falta["doc_numero"])]]


def traer_de_arca(almacen: Any, prof: pd.DataFrame, canal: str, hoy: date) -> tuple[pd.DataFrame, int]:
    from vitae.modulos import facturacion_medicos_pro as pro

    raw = almacen.leer(fm.TABLA_FACTURAS)
    fac = fm.preparar_facturas(raw, prof, hoy)
    falta = faltan_de_arca(almacen, fac, canal)
    return pro.pasar_emitidas(raw, pro.preparar_arca(almacen.leer(fm.TABLA_ARCA)), prof, ids=list(falta["id"]),
                              mapa=pro.mapa_receptores(almacen.leer(fm.TABLA_RECEPTORES)))


def marcar(raw: pd.DataFrame | None, cambios: pd.DataFrame, hoy: date) -> tuple[pd.DataFrame, int]:
    """Aplica estado, fecha de cobro y cobrado editados (``id``, ``estado``, ``fecha_cobro``, ``cobrado``,
    ``importe``). Cobrada sin fecha: hoy. Cobrado igual al importe: no se guarda aparte."""
    x = fm.normalizar(raw, fm.TABLA_FACTURAS)
    pos = {i: k for k, i in enumerate(x["id"])}
    n = 0
    for _, r in cambios.iterrows():
        k = pos.get(r["id"])
        if k is None:
            continue
        est = fm._txt(r["estado"]) or fm.ESTADOS[0]
        fe = fm._fecha_iso(r.get("fecha_cobro"))
        cob = r.get("cobrado")
        cob = None if cob is None or (isinstance(cob, float) and cob != cob) or fm._txt(cob) == "" else float(fm.money(cob))
        imp = float(fm.money(r.get("importe")))
        if est.lower().startswith("cobrad"):
            nuevo = {"estado": "Cobrada", "fecha_cobro": fe or hoy.strftime("%Y-%m-%d"),
                     "liquidado": f"{cob:.2f}" if cob is not None and abs(cob - imp) >= 0.01 else ""}
        else:
            nuevo = {"estado": est, "fecha_cobro": "", "liquidado": ""}
        if any(x.at[k, c] != v for c, v in nuevo.items()):
            for c, v in nuevo.items():
                x.at[k, c] = v
            n += 1
    return x, n


def excel(x: pd.DataFrame, hoy: date) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        pd.DataFrame({"Fecha": x["_fecha"].dt.strftime("%d/%m/%Y"), "Profesional": x["profesional"], "N°": x["numero"],
                      "Mes": x["_periodo"], "Importe": x["_facturado"], "Situación": x["_situacion"],
                      "Fecha de cobro": x["_fecha_cobro"].dt.strftime("%d/%m/%Y"), "Cobrado": x["_cobrado"],
                      "Días": x["_dias"], "Débito": x["_debito"]}).to_excel(w, sheet_name="Facturas", index=False)
        for nombre, df in [("Por mes", por_mes(x)), ("Por profesional", por_profesional(x, hoy)),
                           ("Calendario", calendario(x, hoy))]:
            if len(df):
                df.to_excel(w, sheet_name=nombre, index=False)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
def _guardar(st: Any, almacen: Any, df: pd.DataFrame, aviso: str) -> None:
    try:
        almacen.guardar(fm.TABLA_FACTURAS, df)
    except Exception as exc:
        st.error(f"No se pudo guardar ({type(exc).__name__}).")
        return
    st.session_state["fm_aviso"] = aviso
    st.rerun()


def _cargar_swiss(st: Any, almacen: Any, prof: pd.DataFrame, nombres: list[str], hoy: date, vacio: bool) -> None:
    if fm.SWISS_PROFESIONAL not in nombres:
        st.warning(f"Para cargar Swiss Medical tiene que estar {fm.SWISS_PROFESIONAL} en Profesionales.")
        return
    with st.expander("Cargar factura de Swiss Medical", expanded=vacio, icon=":material/add:"):
        with st.form("fm_swiss_nueva", clear_on_submit=True):
            a, b, c = st.columns(3)
            fecha = a.date_input("Fecha de la factura", value=hoy, format="DD/MM/YYYY", key="fm_sw_fecha")
            numero = b.text_input("N° de factura", key="fm_sw_numero", placeholder="00003-00001234")
            importe = c.number_input("Importe", min_value=0.0, step=1000.0, format="%.2f", key="fm_sw_importe")
            d, e = st.columns([1, 2])
            periodo = d.selectbox("Mes de la prestación", fm._meses_para_elegir(hoy), index=1, key="fm_sw_periodo",
                                  format_func=nombre_mes_es)
            obs = e.text_input("Observaciones", key="fm_sw_obs")
            ok = st.form_submit_button("Guardar", type="primary", use_container_width=True)
        if ok:
            nuevo, err = fm.agregar_factura(almacen.leer(fm.TABLA_FACTURAS), profesional=fm.SWISS_PROFESIONAL,
                                            canal=fm.SWISS, fecha=fecha, importe=importe, periodo=periodo, numero=numero,
                                            observaciones=obs, porcentaje=fm.porcentaje_de(prof, fm.SWISS_PROFESIONAL))
            if err:
                st.error(err)
            else:
                _guardar(st, almacen, nuevo, f"Factura de Swiss Medical guardada (se cobra el "
                                             f"{fm.pago_swiss(fecha):%d/%m/%Y}).")


def render(st: Any, almacen: Any, canal: str, fac: pd.DataFrame, prof: pd.DataFrame, nombres: list[str],
           hoy: date) -> None:
    todo = preparar(fac, canal, hoy)
    if canal == fm.SWISS:
        _cargar_swiss(st, almacen, prof, nombres, hoy, todo.empty)
    else:
        falta = faltan_de_arca(almacen, fac, canal)
        falta = falta[falta["profesional"].isin(nombres)] if len(falta) and nombres else falta
        if len(falta):
            c1, c2 = st.columns([3, 1])
            c1.warning(f"{len(falta)} factura(s) a {canal} emitidas en ARCA que todavía no están acá "
                       f"({fm.pesos(falta['_total'].sum())}).")
            if c2.button(f"Traer de ARCA", type="primary", key=f"fm_os_traer_{canal}", use_container_width=True):
                nuevo, n = traer_de_arca(almacen, prof, canal, hoy)
                _guardar(st, almacen, nuevo, f"{n} factura(s) de {canal} traídas de ARCA.")
    if todo.empty:
        st.info(f"Todavía no hay facturas de {canal}."
                + ("" if canal == fm.SWISS else " Subí las emitidas de cada profesional en ARCA → Importar."))
        return
    quienes = sorted(set(todo["profesional"]))
    c1, c2 = st.columns(2)
    quien = fm.elegir(c1, "Profesional", (["Todos"] if len(quienes) > 1 else []) + quienes, key=f"fm_os_q_{canal}")
    anios = sorted({str(int(y)) for y in todo["_fecha"].dt.year.dropna()}, reverse=True)
    anio = c2.selectbox("Año", ["Todos"] + anios, key=f"fm_os_a_{canal}")
    x = todo if quien == "Todos" else todo[todo["profesional"] == quien]
    x = x if anio == "Todos" else x[x["_fecha"].dt.year == int(anio)]
    k = indicadores(x, hoy)

    def contra(v: float | None) -> str:
        return f"{fm._porcentaje_txt(v, True)} contra los 12 anteriores" if v is not None and v == v else ""

    fm._tarjetas(st, [("Facturado últimos 12 meses", fm.pesos(k["u12"]), contra(k["var12"])),
                      (f"Facturado {hoy.year}", fm.pesos(k["anio"]), f"{k['facturas_anio']} facturas"),
                      ("Cobrado últimos 12 meses", fm.pesos(k["cobrado12"]), ""),
                      ("Días promedio de cobro", f"{k['dias']:.0f} días" if k["dias"] is not None else "—",
                       f"{fm._porcentaje_txt(k['en_termino'])} cobradas antes de los {fm.ATRASO_DIAS} días"
                       if k["en_termino"] is not None else "")])
    cuarto = (("Próximo cobro", f"{k['proximo'][0]:%d/%m/%Y}", fm.pesos(k["proximo"][1]), _VERDE) if k["proximo"]
              else ("Próximo cobro", "—", "", _VERDE)) if canal == fm.SWISS else \
        ("Débitos", fm.pesos(k["debitos"]), "cobrado de menos", _ROSA)
    fm._tarjetas(st, [("Pendiente de cobro", fm.pesos(k["pendiente"]), f"{k['pendientes']} facturas"),
                      (f"Atrasado (más de {fm.ATRASO_DIAS} días)", fm.pesos(k["atrasado"]), f"{k['atrasadas']} facturas",
                       _BORDO if k["atrasadas"] else _VERDE),
                      ("Cobrado en total", fm.pesos(x["_cobrado"].sum()), ""), cuarto])
    pm = por_mes(x)
    try:
        import plotly.graph_objects as go

        m = pm.iloc[::-1].tail(18)
        meses = [nombre_mes_es(v) for v in m["Mes"]]
        fig = go.Figure([go.Bar(x=meses, y=m["Cobrado"], name="Cobrado", marker_color=_VERDE),
                         go.Bar(x=meses, y=m["Pendiente"] - m["Atrasado"], name="Pendiente al día", marker_color=_ROSA),
                         go.Bar(x=meses, y=m["Atrasado"], name="Atrasado", marker_color=_BORDO)])
        fig.update_layout(barmode="stack", height=320, margin=dict(l=10, r=10, t=30, b=10), separators=",.",
                          title=dict(text="Facturado por mes de la factura", font=dict(size=14)),
                          legend=dict(orientation="h", y=1.15), plot_bgcolor="rgba(0,0,0,0)",
                          yaxis=dict(gridcolor="#EFE8EB", tickprefix="$ "))
        st.plotly_chart(fig, use_container_width=True)
    except Exception:
        pass
    pestañas = ["Pendientes", "Marcar cobros", "Por mes"] + (["Calendario de cobros"] if canal == fm.SWISS else
                                                              ["Por profesional"]) + ["Cobradas"]
    t = dict(zip(pestañas, st.tabs(pestañas)))
    with t["Pendientes"]:
        p = x[~x["_cobrada"]].sort_values("_fecha")
        if p.empty:
            st.success("No hay nada pendiente de cobro.")
        else:
            fm._tabla_pesos(st, pd.DataFrame({
                "Fecha": p["_fecha"].dt.strftime("%d/%m/%Y"), "Profesional": p["profesional"], "N°": p["numero"],
                "Mes": p["_periodo"].map(lambda m_: nombre_mes_es(m_) if m_ else ""), "Importe": p["_facturado"],
                "Días": (pd.Timestamp(hoy) - p["_fecha"]).dt.days,
                ("Se cobra el" if canal == fm.SWISS else "Vence"): p["_vence"].dt.strftime("%d/%m/%Y"),
                "Situación": p["_situacion"]}), ["Importe"])
    with t["Marcar cobros"]:
        e = pd.concat([x[~x["_cobrada"]].sort_values("_fecha"), x[x["_cobrada"]].sort_values("_fecha", ascending=False)])
        vista = pd.DataFrame({"id": e["id"], "Fecha": e["_fecha"].dt.date, "Profesional": e["profesional"],
                              "N°": e["numero"], "Importe": e["_facturado"],
                              "estado": ["Cobrada" if a_ else s_ for a_, s_ in zip(e["_cobro_auto"], e["estado"])],
                              "fecha_cobro": e["_fecha_cobro"].dt.date,
                              "cobrado": e["_cobrado"].where(e["_cobrada"], None)})
        cc = st.column_config
        ed = st.data_editor(vista, hide_index=True, use_container_width=True, key=f"fm_os_ed_{canal}",
                            column_order=[c for c in vista.columns if c != "id"],
                            disabled=["Fecha", "Profesional", "N°", "Importe"],
                            column_config={"Fecha": cc.DateColumn("Fecha", format="DD/MM/YYYY"),
                                           "Importe": cc.NumberColumn("Importe", format="localized"),
                                           "estado": cc.SelectboxColumn("Estado", options=fm.ESTADOS[:3], required=True),
                                           "fecha_cobro": cc.DateColumn("Fecha de cobro", format="DD/MM/YYYY"),
                                           "cobrado": cc.NumberColumn("Cobrado", format="localized", min_value=0.0)})
        if st.button("Guardar cobros", type="primary", key=f"fm_os_guardar_{canal}"):
            antes = vista.set_index("id")
            cambios = ed[[any(_distinto(antes.at[i, c], v) for c, v in (("estado", es), ("fecha_cobro", fe), ("cobrado", co)))
                          for i, es, fe, co in zip(ed["id"], ed["estado"], ed["fecha_cobro"], ed["cobrado"])]]
            if cambios.empty:
                st.info("No cambiaste nada.")
            else:
                nuevo, n = marcar(almacen.leer(fm.TABLA_FACTURAS),
                                  cambios.rename(columns={"Importe": "importe"}), hoy)
                _guardar(st, almacen, nuevo, f"{n} factura(s) de {canal} actualizadas.")
    with t["Por mes"]:
        fm._tabla_pesos(st, pm.assign(Mes=pm["Mes"].map(lambda m_: nombre_mes_es(m_) if m_ else "")),
                        ["Facturado", "Cobrado", "Pendiente", "Atrasado", "Débitos"])
    if canal == fm.SWISS:
        with t["Calendario de cobros"]:
            cal = calendario(x, hoy)
            if cal.empty:
                st.success("No hay cobros por venir.")
            else:
                fm._tabla_pesos(st, cal, ["Importe"])
    else:
        with t["Por profesional"]:
            pp = por_profesional(x, hoy)
            fm._tabla_pesos(st, pp, ["Facturado", "Últimos 12 meses", "Cobrado", "Pendiente", "Atrasado", "Débitos"])
    with t["Cobradas"]:
        c = x[x["_cobrada"]].sort_values("_fecha_cobro", ascending=False)
        if c.empty:
            st.info("Todavía no hay facturas cobradas.")
        else:
            fm._tabla_pesos(st, pd.DataFrame({
                "Fecha": c["_fecha"].dt.strftime("%d/%m/%Y"), "Profesional": c["profesional"], "N°": c["numero"],
                "Importe": c["_facturado"], "Cobrado": c["_cobrado"], "Débito": c["_debito"],
                "Cobro": c["_fecha_cobro"].dt.strftime("%d/%m/%Y"), "Días": c["_dias_cobro"],
                "Situación": c["_situacion"]}), ["Importe", "Cobrado", "Débito"])
    st.download_button(f"Descargar {canal} (Excel)", data=excel(x, hoy),
                       file_name=f"{canal.replace(' ', '_').lower()}_{hoy:%Y%m%d}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       icon=":material/download:", key=f"fm_os_xls_{canal}", on_click="ignore")


def _distinto(a: Any, b: Any) -> bool:
    va = None if a is None or (isinstance(a, float) and a != a) or (hasattr(pd, "isna") and pd.isna(a)) else a
    vb = None if b is None or (isinstance(b, float) and b != b) or pd.isna(b) else b
    if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
        return abs(float(va) - float(vb)) >= 0.01
    return str(va) != str(vb) if (va is not None or vb is not None) else False
