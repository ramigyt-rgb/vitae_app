"""Pantalla de un banco con extracto: Banco Macro VMR y Banco Galicia VM (la lógica está en ``banco_macro.py`` y,
lo propio del Galicia, en ``banco_galicia.py``). ``cuenta`` dice qué banco es (pestañas, prácticas, ARCA…)."""
from __future__ import annotations

import json
from datetime import date
from typing import Any, Callable

import pandas as pd

from vitae.modulos import banco_macro as bm

K = "bmacro"
SECCIONES = ["Resumen", "Análisis", "Movimientos", "Pases con las cajas", "Conciliación", "Cobros de obras sociales",
             "Importar"]
PAGOS = "Pagos a proveedores"


def secciones(cu: bm.Cuenta) -> list[str]:
    s = list(SECCIONES)
    if cu.caja == "caja_vm":
        s[s.index("Pases con las cajas")] = "Pases con la caja"
    for extra in cu.secciones_extra:
        s.insert(s.index("Importar"), extra)
    if cu.planilla:
        s.insert(0, "Planilla")
    return s
_COLOR = {"Sin asociar": "🟡", bm.ASOCIADO: "🟢", bm.REVISADO: "⚪"}


def render(st: Any, *, leer: Callable[[str], pd.DataFrame], guardar: Callable[[str, pd.DataFrame], Any], usuario: str,
           hoy: date | None = None, cuenta: bm.Cuenta | None = None) -> None:
    cu = cuenta or bm.MACRO
    K = cu.k
    SECCIONES = secciones(cu)
    hoy = hoy or date.today()
    ctx = {"leer": leer, "guardar": guardar, "usuario": usuario, "hoy": hoy, "cu": cu}
    aviso = st.session_state.pop(f"{K}_aviso", None)
    if aviso:
        st.success(aviso)
    raw = _leer(leer, cu.tabla)
    limpio, repetidos = bm.sin_repetidos(raw)
    limpio, reordenado = bm.rearmar(limpio)
    if repetidos or reordenado:  # repetidos del extracto u orden del banco que no encadenaba: se arregla y se guarda
        try:
            guardar(cu.tabla, limpio)
            raw = limpio
            if repetidos:
                st.success(f"Saqué {repetidos} movimientos del extracto que estaban repetidos.")
        except Exception as exc:
            if type(exc).__name__ in {"RerunException", "StopException"}:
                raise
            st.error(f"No se pudo ordenar el extracto ({type(exc).__name__}): {exc}")
    m = bm.movimientos(raw)
    p = bm.previstos(raw)
    enlaces = bm.conciliar(m, p)
    ir = st.session_state.pop(f"{K}_ir", None)
    if ir in SECCIONES:
        st.session_state[f"{K}_sec"] = ir
    if st.session_state.get(f"{K}_sec") not in SECCIONES:
        st.session_state[f"{K}_sec"] = SECCIONES[0] if len(m) else "Importar"
    seccion = st.segmented_control("Sección", SECCIONES, key=f"{K}_sec", label_visibility="collapsed") or SECCIONES[0]
    if seccion == "Importar":
        _importar(st, ctx, raw)
        return
    if seccion == "Planilla":
        _planilla(st, ctx, raw)
        return
    if m.empty:
        st.info("Todavía no se importó ningún extracto del banco.")
        return
    if seccion == "Resumen":
        _resumen(st, ctx, m, p, enlaces)
    elif seccion == "Análisis":
        from vitae.modulos import banco_macro_analisis_pantalla as bap

        bap.render(st, m=m, leer=leer, hoy=hoy, cuenta=cu)
    elif seccion == "Movimientos":
        _movimientos(st, ctx, m, p, enlaces)
    elif seccion.startswith("Pases con la"):
        from vitae.modulos import vmr_conjunto as vc

        vc.render_pases(st, leer=leer, guardar=guardar, usuario=usuario, cfg=vc.conjunto(cu.caja))
    elif seccion == PAGOS:
        from vitae.modulos import banco_galicia_pantalla as bgp

        bgp.render_pagos(st, ctx, m, raw)
    elif seccion == "Conciliación":
        _conciliacion(st, ctx, raw, m, p, enlaces)
    else:
        _cobros(st, ctx, m)


def _leer(leer: Callable[[str], pd.DataFrame], tabla: str) -> pd.DataFrame | None:
    try:
        x = leer(tabla)
        return x if isinstance(x, pd.DataFrame) else None
    except Exception:
        return None


def _guardar(st: Any, ctx: dict[str, Any], pestanas: list[tuple[str, pd.DataFrame | None]], aviso: str,
             ir: str | None = None) -> None:
    K = ctx["cu"].k
    try:
        for t, df in pestanas:
            if df is not None:
                ctx["guardar"](t, df)
    except Exception as exc:
        if type(exc).__name__ in {"RerunException", "StopException"}:
            raise
        st.error(f"No se pudo guardar ({type(exc).__name__}): {exc}")
        return
    st.session_state[f"{K}_aviso"] = aviso
    if ir:
        st.session_state[f"{K}_ir"] = ir
    st.rerun()


def _kpis(tarjetas: list[tuple[str, str, str, str]]) -> None:
    from vitae.core.ui import tarjetas_kpi

    tarjetas_kpi(tarjetas)


def _dinero(st: Any, *cols: str) -> dict[str, Any]:
    return {c: st.column_config.NumberColumn(c, format="localized") for c in cols}


def _mes_txt(mes: str) -> str:
    nombres = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
               "noviembre", "diciembre"]
    return f"{nombres[int(mes[5:]) - 1].capitalize()} {mes[:4]}"


# ---------------------------------------------------------------------------
# Planilla (como la de la caja, con «Quién» y la observación de cada movimiento)
# ---------------------------------------------------------------------------
def _planilla(st: Any, ctx: dict[str, Any], raw: pd.DataFrame | None) -> None:
    from vitae.modulos import caja as cj

    cu = ctx["cu"]
    K = cu.k
    d = cj.preparar(raw) if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    if d.empty:
        st.info("Todavía no hay movimientos.")
        return
    meses = [x for x in cj.meses(d) if x != cj.SIN_FECHA]
    if not meses:
        st.info("Todavía no hay movimientos con fecha.")
        return
    c1, c2 = st.columns([1, 1.6])
    mes = c1.selectbox("Mes", meses, key=f"{K}_pl_mes", format_func=_mes_txt, label_visibility="collapsed")
    buscar = c2.text_input("Buscar", key=f"{K}_pl_b", placeholder="Concepto, quién u observación",
                           label_visibility="collapsed")
    r = cj.resumen_mes(d, mes, "ARS")
    _kpis([("Saldo inicial", bm.pesos(r["inicial"]), f"1/{int(mes[5:])}/{mes[:4]}", "#8A7F85"),
           ("Entradas", bm.pesos(r["entradas"]), _mes_txt(mes), "#2F7D4F"),
           ("Salidas", bm.pesos(r["salidas"]), f"{r['movimientos']} movimientos", "#A33B4C"),
           ("Saldo", bm.pesos(r["saldo"]), "", "#8C2853")])

    con_rubro = len(cj.rubros_de(cu.tabla)) > 1  # Galicia VM: General / Alquileres / Caja gastos comunes, como Caja VM

    def anotar(fila: Any, texto: str, quien: str | None = None, rubro: str | None = None) -> None:
        try:
            nuevo = cj.poner_observacion(raw, fila, texto, quien, rubro)
        except ValueError as exc:
            st.error(str(exc))
            return
        _guardar(st, ctx, [(cu.tabla, nuevo)], "Guardado.")

    cj.mostrar_planilla(d, mes, "ARS", tabla=cu.tabla, k=f"{K}_", clave="pl", buscar=buscar,
                        titulo=f"{cu.banco} · pesos", col_quien="Quién", anotar=anotar, con_quien=True,
                        con_rubro=con_rubro)
    if con_rubro:
        st.markdown(cj.rubros_html(d, mes), unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Resumen
# ---------------------------------------------------------------------------
def _resumen(st: Any, ctx: dict[str, Any], m: pd.DataFrame, p: pd.DataFrame, enlaces: dict[int, str]) -> None:
    K, cu = ctx["cu"].k, ctx["cu"]
    saldo, al = bm.saldo_banco_m(m)
    meses = bm.meses(m)
    mes = st.selectbox("Mes", meses, key=f"{K}_mes", format_func=_mes_txt, label_visibility="collapsed")
    r = bm.resumen(m, mes)
    pend = bm.pendientes(m, p, enlaces)
    huecos = m[m["hueco"]] if "hueco" in m.columns else m.iloc[0:0]
    if len(huecos):
        st.warning("Faltan importar movimientos del banco: "
                   + ", ".join(f"antes del {r['fecha']:%d/%m/%Y} ({bm.pesos(r['importe'])})" for r in huecos.to_dict("records")))
    _kpis([
        ("Saldo en el banco", bm.pesos(saldo), f"al {al:%d/%m/%Y}", "#8C2853" if saldo >= 0 else "#A33B4C"),
        ("Entradas", bm.pesos(r["entradas"]), "sin cuentas propias", "#2F7D4F"),
        ("Salidas", bm.pesos(r["salidas"]), f"{r['movimientos']} movimientos", "#A33B4C"),
        ("Costo bancario", bm.pesos(r["costo"]),
         f"{r['costo'] / r['salidas'] * 100:.1f} % de las salidas" if r["salidas"] else "", "#C9895B"),
    ])
    _kpis([
        ("Días en descubierto", str(r["dias_descubierto"]), f"saldo mínimo {bm.pesos(r['minimo'])}",
         "#A33B4C" if r["dias_descubierto"] else "#2F7D4F"),
        ("Entre cuentas propias", bm.pesos(r["propias_netas"]), "neto del mes", "#8A7F85"),
        ("Pendientes de ver en el banco", str(len(pend)), bm.pesos(float(pend["importe"].abs().sum())) if len(pend) else "",
         "#C9A227" if len(pend) else "#2F7D4F"),
        ("Cobros de obras sociales", bm.pesos(float(m.loc[m["rubro"].isin(cu.rubros_cobro) & (m["importe"] > 0)
                                                          & (m["fecha"].dt.to_period("M").astype(str) == mes),
                                                          "importe"].sum())),
         _mes_txt(mes), "#3E6FA8"),
    ])
    dias = bm.saldos_diarios(m[m["fecha"].dt.to_period("M").astype(str) == mes])
    if len(dias) > 1:
        try:
            import plotly.graph_objects as go

            fig = go.Figure([go.Scatter(x=dias["fecha"], y=dias["saldo"], mode="lines+markers", name="Saldo al cierre",
                                        line={"color": "#8C2853", "width": 2.5}),
                             go.Scatter(x=dias["fecha"], y=dias["minimo"], mode="lines", name="Mínimo del día",
                                        line={"color": "#C9895B", "width": 1.5, "dash": "dot"})])
            fig.add_hline(y=0, line_color="#A33B4C", line_width=1)
            fig.update_layout(height=280, margin={"l": 10, "r": 10, "t": 10, "b": 10}, legend={"orientation": "h"},
                              yaxis={"tickformat": ",.0f"}, separators=",.")
            st.plotly_chart(fig, use_container_width=True)
        except Exception:
            pass
    c1, c2 = st.columns([1.6, 1])
    with c1:
        t = bm.por_rubro(m, mes)
        st.dataframe(t, hide_index=True, use_container_width=True, column_config=_dinero(st, "Entradas", "Salidas", "Neto"))
    with c2:
        det = r["costo_detalle"]
        if det:
            st.dataframe(pd.DataFrame({"Costo bancario": list(det), "Importe": list(det.values())}),
                         hide_index=True, use_container_width=True, column_config=_dinero(st, "Importe"))


# ---------------------------------------------------------------------------
# Movimientos
# ---------------------------------------------------------------------------
def _movimientos(st: Any, ctx: dict[str, Any], m: pd.DataFrame, p: pd.DataFrame, enlaces: dict[int, str]) -> None:
    K = ctx["cu"].k
    c1, c2, c3 = st.columns([1, 1.4, 1.6])
    meses = ["Todos"] + bm.meses(m)
    mes = c1.selectbox("Mes", meses, key=f"{K}_mv_mes", format_func=lambda x: x if x == "Todos" else _mes_txt(x),
                       label_visibility="collapsed")
    rubros = sorted(set(m["rubro"]) - {""})
    sel = c2.multiselect("Rubro", rubros, key=f"{K}_mv_rub", placeholder="Rubro", label_visibility="collapsed")
    buscar = c3.text_input("Buscar", key=f"{K}_mv_b", placeholder="Concepto, CUIT o referencia",
                           label_visibility="collapsed")
    x = m[~m["inicial"]]
    if mes != "Todos":
        x = x[x["fecha"].dt.to_period("M").astype(str) == mes]
    if sel:
        x = x[x["rubro"].isin(sel)]
    if buscar.strip():
        toks = bm._norm(buscar).split()
        texto = (x["concepto"] + " " + x["cuit"] + " " + x["referencia"]).map(bm._norm)
        x = x[[all(t in s for t in toks) for s in texto]]
    app = {}
    if len(p):
        por_i = p.set_index("_i")["concepto"]
        app = {c: por_i.get(i, "") for i, c in enlaces.items()}
    vista = pd.DataFrame({"Fecha": x["fecha"].dt.strftime("%d/%m/%Y"), "Concepto": x["concepto"], "Rubro": x["rubro"],
                          "Entrada": x["importe"].where(x["importe"] > 0), "Salida": (-x["importe"]).where(x["importe"] < 0),
                          "Saldo": x["saldo"], "En la app": x["clave"].map(lambda c: app.get(c, ""))}).iloc[::-1]
    st.markdown(f"**{len(x)} movimientos** · entradas {bm.pesos(float(x.loc[x['importe'] > 0, 'importe'].sum()))} · "
                f"salidas {bm.pesos(float(-x.loc[x['importe'] < 0, 'importe'].sum()))}")
    st.dataframe(vista, hide_index=True, use_container_width=True, height=min(80 + 35 * len(vista), 640),
                 column_config=_dinero(st, "Entrada", "Salida", "Saldo"))
    st.download_button("Excel de movimientos", data=bm.excel(m, bm.pendientes(m, p, enlaces)),
                       file_name=f"{ctx['cu'].tabla}_{ctx['hoy']:%Y-%m-%d}.xlsx", icon=":material/download:",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key=f"{K}_xls",
                       on_click="ignore")


# ---------------------------------------------------------------------------
# Conciliación
# ---------------------------------------------------------------------------
def _conciliacion(st: Any, ctx: dict[str, Any], raw: pd.DataFrame | None, m: pd.DataFrame, p: pd.DataFrame,
                  enlaces: dict[int, str]) -> None:
    K = ctx["cu"].k
    pend = bm.pendientes(m, p, enlaces)
    _kpis([("Conciliados", str(len(enlaces)), "anotado en la app y visto en el banco", "#2F7D4F"),
           ("Pendientes de ver en el banco", str(len(pend)),
            bm.pesos(float(pend["importe"].abs().sum())) if len(pend) else "", "#C9A227")])
    if len(pend):
        st.markdown("**Pendientes de ver en el banco**")
        st.dataframe(pd.DataFrame({"Fecha": pend["fecha"].dt.strftime("%d/%m/%Y"), "Concepto": pend["concepto"],
                                   "Importe": pend["importe"], "Detalle": pend["observaciones"]}),
                     hide_index=True, use_container_width=True, column_config=_dinero(st, "Importe"))
        etiquetas = {int(r["_i"]): f"{r['fecha']:%d/%m} · {r['concepto'][:60]} · {bm.pesos(r['importe'])}"
                     for r in pend.to_dict("records") if pd.notna(r["fecha"])}
        if etiquetas:
            with st.expander("Conciliar a mano", icon=":material/link:"):
                i = st.selectbox("Anotado en la app", list(etiquetas), format_func=etiquetas.get, key=f"{K}_cm_p")
                r = pend[pend["_i"] == i].iloc[0]
                usados = set(enlaces.values())
                cand = m[~m["inicial"] & ~m["clave"].isin(usados) & ((m["importe"] > 0) == (r["importe"] > 0))].copy()
                cand["_dif"] = (cand["importe"] - r["importe"]).abs()
                cand["_dias"] = (cand["fecha"] - r["fecha"]).dt.days.abs()
                cand = cand[cand["_dias"] <= 45].sort_values(["_dif", "_dias"]).head(30)
                if cand.empty:
                    st.info("No hay movimientos del banco para conciliar con ese.")
                else:
                    et_b = {c: f"{f:%d/%m} · {t[:60]} · {bm.pesos(v)}" for c, f, t, v in
                            zip(cand["clave"], cand["fecha"], cand["concepto"], cand["importe"])}
                    b = st.selectbox("Movimiento del banco", list(et_b), format_func=et_b.get, key=f"{K}_cm_b")
                    if st.button("Conciliar", type="primary", key=f"{K}_cm_ok", icon=":material/link:"):
                        _guardar(st, ctx, [(ctx["cu"].tabla, bm.marcar_conciliado(raw, int(i), b))], "Conciliado.")
    else:
        st.success("Todo lo anotado en la app está en el banco.")
    if enlaces and len(p):
        with st.expander(f"Conciliados ({len(enlaces)})"):
            mb = m.set_index("clave")
            pi = p.set_index("_i")
            filas = [{"Fecha app": f"{pi.at[i, 'fecha']:%d/%m/%Y}" if pd.notna(pi.at[i, "fecha"]) else "",
                      "En la app": pi.at[i, "concepto"], "Fecha banco": f"{mb.at[c, 'fecha']:%d/%m/%Y}",
                      "En el banco": mb.at[c, "concepto"], "Importe": mb.at[c, "importe"]}
                     for i, c in enlaces.items() if i in pi.index and c in mb.index]
            st.dataframe(pd.DataFrame(filas), hide_index=True, use_container_width=True,
                         column_config=_dinero(st, "Importe"))


# ---------------------------------------------------------------------------
# Cobros de obras sociales
# ---------------------------------------------------------------------------
def _cobros(st: Any, ctx: dict[str, Any], m: pd.DataFrame) -> None:
    from vitae.modulos import control_facturacion as cf

    leer, cu = ctx["leer"], ctx["cu"]
    K = cu.k
    cobros_raw = _leer(leer, cu.tabla_cobros)
    practicas_raw = _leer(leer, cu.practicas)
    d, _ = cf.preparar(practicas_raw, ctx["hoy"]) if isinstance(practicas_raw, pd.DataFrame) else (pd.DataFrame(), {})
    c = bm.cobros_os(m, cobros_raw, cu.rubros_cobro)
    if c.empty:
        st.info("No hay cobros de obras sociales en el extracto.")
        return
    sin = c[c["estado"] == "Sin asociar"]
    _kpis([("Sin asociar", str(len(sin)), bm.pesos(float(sin["importe"].sum())), "#C9A227"),
           ("Asociados a facturas", str(int((c["estado"] == bm.ASOCIADO).sum())),
            bm.pesos(float(c.loc[c["estado"] == bm.ASOCIADO, "importe"].sum())), "#2F7D4F"),
           ("Revisados sin facturas", str(int((c["estado"] == bm.REVISADO).sum())), "", "#8A7F85")])
    c = c.sort_values(["estado", "fecha"], ascending=[False, True]).reset_index(drop=True)
    c = pd.concat([c[c["estado"] == "Sin asociar"], c[c["estado"] != "Sin asociar"]]).reset_index(drop=True)
    st.dataframe(pd.DataFrame({"Fecha": c["fecha"].dt.strftime("%d/%m/%Y"), "Pagó": c["pagador"], "CUIT": c["cuit"],
                               "Importe": c["importe"], "Estado": [f"{_COLOR.get(e, '')} {e}" for e in c["estado"]],
                               "Obra social": c["obra_social"]}),
                 hide_index=True, use_container_width=True, column_config=_dinero(st, "Importe"))
    etiquetas = {k: f"{f:%d/%m} · {pg} · {bm.pesos(v)} · {e}" for k, f, pg, v, e in
                 zip(c["clave"], c["fecha"], c["pagador"], c["importe"], c["estado"])}
    clave = st.selectbox("Cobro", list(etiquetas), format_func=etiquetas.get, key=f"{K}_co_sel")
    cobro = c[c["clave"] == clave].iloc[0]
    mov = m[m["clave"] == clave].iloc[0].to_dict()
    with st.container(border=True):
        if cobro["estado"] == "Sin asociar":
            _asociar(st, ctx, d, practicas_raw, cobros_raw, mov, cobro)
        else:
            _asociado(st, ctx, practicas_raw, cobros_raw, cobro)
    with st.expander("Control por obra social"):
        st.dataframe(bm.control_por_obra_social(d, c), hide_index=True, use_container_width=True,
                     column_config=_dinero(st, "Facturado pendiente", "Cobrado en el banco (asociado)"))


def _asociar(st: Any, ctx: dict[str, Any], d: pd.DataFrame, practicas_raw: pd.DataFrame | None,
             cobros_raw: pd.DataFrame | None, mov: dict[str, Any], cobro: pd.Series) -> None:
    import hashlib

    cu = ctx["cu"]
    pr = f"Prácticas {cu.empresa}"
    k = f"{cu.k}_as_{hashlib.md5(cobro['clave'].encode()).hexdigest()[:10]}"
    st.markdown(f"**{cobro['pagador']}** · CUIT {cobro['cuit'] or '—'} · {cobro['fecha']:%d/%m/%Y} · "
                f"**{bm.pesos(cobro['importe'])}**")
    oss = bm.obras_sociales_practicas(d)
    sug = bm.sugerir_obra_social(cobro["pagador"], cobro["cuit"], d, cobros_raw, _leer(ctx["leer"], cu.arca))
    if not oss:
        st.info(f"No hay facturas en {pr}.")
        return
    os_ = st.selectbox(f"Obra social en {pr}", oss, index=oss.index(sug) if sug in oss else 0, key=f"{k}_os")
    f = bm.facturas_pendientes(d, os_, cobro["fecha"])
    if f.empty:
        st.info(f"{os_} no tiene facturas con saldo en {pr}.")
    else:
        elegidas = set(bm.sugerir_facturas(f, float(cobro["importe"])))
        base = pd.DataFrame({"Incluir": f["numero"].isin(elegidas), "Factura": f["numero"],
                             "Fecha": f["fecha"].dt.strftime("%d/%m/%Y"), "Pacientes": f["pacientes"],
                             "Saldo": f["pendiente"], "Cobrado": f["pendiente"]})
        ed = st.data_editor(base, key=f"{k}_ed_{os_}", hide_index=True, use_container_width=True,
                            disabled=["Factura", "Fecha", "Pacientes", "Saldo"],
                            column_config={"Incluir": st.column_config.CheckboxColumn("Incluir"),
                                           **_dinero(st, "Saldo"),
                                           "Cobrado": st.column_config.NumberColumn("Cobrado", min_value=0.0,
                                                                                    format="localized")})
        sel = ed[ed["Incluir"].fillna(False).astype(bool)]
        total = float(sel["Cobrado"].fillna(0).sum())
        dif = float(cobro["importe"]) - total
        debitos = float((sel["Saldo"] - sel["Cobrado"].fillna(0)).clip(lower=0).sum())
        st.markdown(f"Facturas: **{len(sel)}** · asociado {bm.pesos(total)} · "
                    + (f"**falta asignar {bm.pesos(dif)}**" if abs(dif) > 1 else "cuadra con el banco")
                    + (f" · débitos a reclamar {bm.pesos(debitos)}" if debitos > 0.5 else ""))
        if st.button("Asociar y marcar cobradas", type="primary", key=f"{k}_ok", icon=":material/task_alt:",
                     disabled=len(sel) == 0 or abs(dif) > 1, use_container_width=True):
            el = [{"numero": n, "cobrado": float(v or 0)} for n, v in zip(sel["Factura"], sel["Cobrado"])]
            nueva, cb, err = bm.asociar_cobro(practicas_raw, cobros_raw, mov, os_, el, usuario=ctx["usuario"],
                                              hoy=ctx["hoy"])
            if err:
                st.error(err)
                return
            _guardar(st, ctx, [(cu.practicas, nueva), (cu.tabla_cobros, cb)],
                     f"Cobro de {os_}: {len(el)} factura(s) marcadas cobradas en {pr}.")
    with st.expander(f"No es de facturas de {pr}"):
        motivo = st.text_input("Qué es", key=f"{k}_mot")
        if st.button("Marcar revisado", key=f"{k}_rev"):
            cb, err = bm.revisar_sin_facturas(cobros_raw, mov, os_, motivo, usuario=ctx["usuario"])
            if err:
                st.error(err)
                return
            _guardar(st, ctx, [(cu.tabla_cobros, cb)], "Cobro revisado.")


def _asociado(st: Any, ctx: dict[str, Any], practicas_raw: pd.DataFrame | None, cobros_raw: pd.DataFrame | None,
              cobro: pd.Series) -> None:
    cu = ctx["cu"]
    K = cu.k
    st.markdown(f"**{cobro['pagador']}** · {cobro['fecha']:%d/%m/%Y} · **{bm.pesos(cobro['importe'])}** · "
                f"{cobro['estado']} · {cobro['obra_social']}")
    try:
        det = json.loads(cobro["facturas"] or "[]")
    except ValueError:
        det = []
    if det and "numero" in det[0]:
        t = pd.DataFrame(det).rename(columns={"numero": "Factura", "saldo": "Saldo", "cobrado": "Cobrado"})
        t["Débito"] = (t["Saldo"] - t["Cobrado"]).round(2)
        st.dataframe(t, hide_index=True, use_container_width=True, column_config=_dinero(st, "Saldo", "Cobrado", "Débito"))
    elif det:
        st.markdown(f"_{det[0].get('nota', '')}_")
    if st.button("Deshacer", key=f"{K}_des_{cobro['cobro_id']}", icon=":material/undo:"):
        nueva, cb, err = bm.deshacer_cobro(practicas_raw, cobros_raw, cobro["cobro_id"], usuario=ctx["usuario"],
                                           hoy=ctx["hoy"])
        if err:
            st.error(err)
            return
        pest = [(cu.tabla_cobros, cb)]
        if cobro["estado"] == bm.ASOCIADO:
            pest.insert(0, (cu.practicas, nueva))
        _guardar(st, ctx, pest, "Asociación deshecha: las facturas volvieron a como estaban.")


# ---------------------------------------------------------------------------
# Importar
# ---------------------------------------------------------------------------
def _importar(st: Any, ctx: dict[str, Any], raw: pd.DataFrame | None) -> None:
    cu = ctx["cu"]
    K = cu.k
    archivo = st.file_uploader(cu.archivo, type=list(cu.tipos), key=f"{K}_up_{st.session_state.get(f'{K}_upv', 0)}")
    if archivo is None:
        return
    leido = cu.lector(archivo.name, archivo.getvalue())
    if leido["error"]:
        st.error(leido["error"])
        return
    if leido["moneda"] and "peso" not in bm._norm(leido["moneda"]):
        st.error(f"El extracto es en {leido['moneda']}: este módulo es la cuenta en pesos.")
        return
    try:
        from vitae.modulos import arca as ar

        cuit_emp = ar.cuit_de(_leer(ctx["leer"], cu.arca))
    except Exception:
        cuit_emp = ""
    if cuit_emp and leido["cuit_empresa"] and leido["cuit_empresa"] != cuit_emp:
        st.error(f"El extracto es de {leido['empresa']} ({leido['cuit_empresa']}), no de {cu.empresa}.")
        return
    plan = bm.plan_importacion(raw, leido)
    st.markdown(f"**{leido['empresa'] or 'Cuenta'}** · cuenta {leido['cuenta']} · {leido['moneda'].lower()} · del "
                f"{plan['desde']:%d/%m/%Y} al {plan['hasta']:%d/%m/%Y} · saldo {bm.pesos(plan['saldo_final'])}")
    if leido.get("anteriores"):
        st.caption(f"{leido['anteriores']} movimientos del archivo son anteriores al {cu.desde:%d/%m/%Y}: no se importan "
                   "(hasta esa fecha queda lo cargado a mano).")
    _kpis([("Movimientos en el archivo", str(len(leido["movimientos"])), "", "#8A7F85"),
           ("Nuevos", str(len(plan["nuevos"])), "", "#2F7D4F"),
           ("Ya estaban", str(plan["repetidos"]), "", "#8A7F85")])
    if plan["aviso_cuenta"]:
        st.warning(plan["aviso_cuenta"])
    if plan["cortes"]:
        st.warning(f"Los saldos del archivo no encadenan en {len(plan['cortes'])} lugar(es): faltan movimientos.")
    if plan["empalme"] is not None:
        st.warning(f"Entre lo ya importado y este archivo faltan movimientos por {bm.pesos(plan['empalme'])}: "
                   "quedan como «Movimientos sin importar» hasta que importes ese período.")
    if plan["nuevos"].empty:
        st.info("No hay movimientos nuevos.")
        return
    n = plan["nuevos"]
    st.dataframe(pd.DataFrame({"Fecha": n["fecha"].dt.strftime("%d/%m/%Y"), "Concepto": n["concepto"],
                               "Rubro": n["rubro"], "Importe": n["importe"], "Saldo": n["saldo"]}).iloc[::-1],
                 hide_index=True, use_container_width=True, column_config=_dinero(st, "Importe", "Saldo"))
    if st.button(f"Importar {len(n)} movimientos", type="primary", key=f"{K}_imp", icon=":material/upload:",
                 use_container_width=True):
        nuevo, cant = (cu.importador or bm.importar)(raw, leido, usuario=ctx["usuario"])
        st.session_state[f"{K}_upv"] = st.session_state.get(f"{K}_upv", 0) + 1
        _guardar(st, ctx, [(cu.tabla, nuevo)], f"Extracto importado: {len(n)} movimientos nuevos.", ir="Resumen")
