"""Pantalla del módulo Evolución anual (los cálculos están en evolucion.py; el informe, en evolucion_pdf.py)."""
from __future__ import annotations

import hashlib
import html
from typing import Any, Callable

import numpy as np
import pandas as pd

from vitae.modulos import evolucion as ev

K = "evo"
VISTAS = {"Pesos de hoy": "real", "Pesos": "pesos", "Dólares": "usd"}
SECCIONES = ["Resumen", "Ingresos", "Egresos", "Resultado", "Deuda", "Plata disponible", "Operación", "Precios",
             "Todos los años", "Datos"]
GRAFICO = {"Ingresos": "fact", "Egresos": "caja_sal", "Resultado": "caja_res", "Operación": "cir_real"}
BORDO, VERDE, ROJO, GRIS, AZUL = "#8C2853", "#2F7D4F", "#B14E5E", "#8A7F85", "#2F6F8F"

TABLAS_FUENTE = [
    "facturacion_vmr", "facturacion_vm", "arca_vmr", "arca_vm", "caja_vmr", "banco_macro_vmr", "caja_vm",
    "banco_galicia_vm", "caja_administracion", "caja_quirofano", "cuenta_corriente_vmr", "cuenta_corriente_vm",
    "honorarios_medicos", "deudas_impositivas_vmr", "deudas_impositivas_vm", "planes_pagos_prestamos", "gastos_comunes",
    "agenda_quirofano", "criopreservacion", "crio_movimientos", "med_movimientos", "farmacia_movimientos",
    "gine_vitae", "mamografia", "valores_alquileres", "inversiones", "inversiones_movimientos", "deuda_total_cortes",
]

_CSS = """<style>
.evo-h{font-weight:700;color:#5E1A39;margin:14px 0 6px 0;font-size:1.02rem}
.evo-t{width:100%;border-collapse:collapse;font-size:.86rem;margin-bottom:10px}
.evo-t th{background:#F4F1F3;color:#5E1A39;text-align:right;padding:6px 8px;font-weight:600;white-space:nowrap}
.evo-t th:first-child,.evo-t th.izq{text-align:left}
.evo-t td{padding:5px 8px;border-bottom:1px solid #EEE8EB;text-align:right;white-space:nowrap}
.evo-t td.izq{text-align:left;white-space:normal}
.evo-t tr.tot td{font-weight:700;border-top:1px solid #D9CFD4}
.evo-t td.bien{color:#2F7D4F;font-weight:600}.evo-t td.mal{color:#B14E5E;font-weight:600}
.evo-t td.sub{color:#8A7F85;font-size:.8rem}
.evo-cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px;margin:6px 0 12px 0}
.evo-c{border:1px solid #EDE6EA;border-radius:12px;padding:10px 12px;background:#fff}
.evo-c .n{font-size:.78rem;color:#6B5F66;font-weight:600}
.evo-c .v{font-size:1.25rem;font-weight:700;color:#2B2226;margin:2px 0}
.evo-c .p{font-size:.86rem;font-weight:700}.evo-c .p.bien{color:#2F7D4F}.evo-c .p.mal{color:#B14E5E}
.evo-c .p.igual{color:#8A7F85}.evo-c .e{font-size:.76rem;color:#8A7F85;margin-top:3px}
.evo-l{margin:0;padding-left:18px}.evo-l li{margin:3px 0;font-size:.9rem}
.evo-cob td.falta{background:#FBE4E8}.evo-cob td.medio{background:#FFF3D6}.evo-cob td.ok{background:#E6F3EA}
</style>"""


# ---------------------------------------------------------------------------
# Datos (se leen una vez por vuelta; el análisis se guarda mientras no cambie nada)
# ---------------------------------------------------------------------------
def _firma(dfs: dict[str, pd.DataFrame], indices: pd.DataFrame, *extra: Any) -> str:
    h = hashlib.sha1()
    for t in sorted(dfs):
        df = dfs[t]
        h.update(t.encode())
        try:
            h.update(pd.util.hash_pandas_object(df.astype(str), index=False).values.tobytes())
        except Exception:
            h.update(str(len(df)).encode())
    try:
        h.update(pd.util.hash_pandas_object(indices.astype(str), index=False).values.tobytes())
    except Exception:
        pass
    h.update(repr(extra).encode())
    return h.hexdigest()


def _leer_todo(leer: Callable[[str], pd.DataFrame]) -> dict[str, pd.DataFrame]:
    dfs: dict[str, pd.DataFrame] = {}
    for t in TABLAS_FUENTE:
        try:
            dfs[t] = leer(t)
        except Exception:
            dfs[t] = pd.DataFrame()
    return dfs


# ---------------------------------------------------------------------------
# Formatos
# ---------------------------------------------------------------------------
def _valores(f: dict[str, Any], vista: str) -> tuple[Any, Any, str]:
    """(anterior, actual, moneda en que se muestran) según la vista elegida."""
    if f["moneda"] in ("n", "USD"):
        return f["ant"], f["act"], f["moneda"]
    if vista == "real":
        return f.get("ant_real"), f.get("act_real"), "ARS"
    if vista == "usd":
        return f.get("ant_usd"), f.get("act_usd"), "USD"
    return f["ant"], f["act"], "ARS"


def _celda_var(v: Any, sentido: int) -> str:
    j = ev.juicio(v, sentido)
    return f'<td class="{j if j in ("bien", "mal") else ""}">{ev.pct(v)}</td>'


def _encabezado_periodos(a: ev.Analisis, saldo: bool) -> tuple[str, str]:
    if saldo:
        return (f"Al {pd.Period(a.per.inicio_saldo, freq='M').end_time:%d/%m/%Y}",
                f"Al {pd.Period(a.per.fin, freq='M').end_time:%d/%m/%Y}")
    return a.per.anterior.texto, a.per.texto


def _empresas_de(x: pd.DataFrame) -> list[str]:
    emp = [e for e in (ev.VMR, ev.VM, ev.VITAE) if e in set(x["empresa"])]
    return emp + ([ev.TOTAL] if len(emp) > 1 else [])


def tabla_area(a: ev.Analisis, area: str, vista: str) -> str:
    c = a.comparacion
    x = c[(c["area"] == area) & (c["dim"] == "")]
    if x.empty:
        return ""
    saldo = area in ("Deuda", "Plata disponible")
    t_ant, t_act = _encabezado_periodos(a, saldo)
    filas = []
    for ind_, cfg in ev.INDICADORES.items():
        if cfg.area != area:
            continue
        xi = x[x["ind"] == ind_]
        for mon in ("ARS", "n", "USD"):
            xm = xi[xi["moneda"] == mon]
            if xm.empty:
                continue
            emps = _empresas_de(xm)
            for k, e in enumerate(emps):
                f = xm[xm["empresa"] == e].iloc[0].to_dict()
                ant, act, m = _valores(f, vista)
                nombre = (cfg.nombre + (" (US$)" if mon == "USD" else "")) if k == 0 else ""
                clase = ' class="tot"' if e == ev.TOTAL else ""
                filas.append(
                    f'<tr{clase}><td class="izq">{html.escape(nombre)}</td><td class="izq sub">{ev.NOMBRE_EMPRESA[e]}</td>'
                    f"<td>{ev.dinero(ant, m)}</td><td>{ev.dinero(act, m)}</td>"
                    + _celda_var(f["var"], cfg.sentido)
                    + (_celda_var(f["var_real"], cfg.sentido) if mon == "ARS" else "<td></td>")
                    + (_celda_var(f["var_usd"], cfg.sentido) if mon == "ARS" else "<td></td>") + "</tr>")
    cab = (f'<tr><th>Indicador</th><th class="izq"></th><th>{html.escape(t_ant)}</th><th>{html.escape(t_act)}</th>'
           f"<th>Var. pesos</th><th>Var. real</th><th>Var. US$</th></tr>")
    return f'<table class="evo-t">{cab}{"".join(filas)}</table>'


def tabla_dim(a: ev.Analisis, ind_: str, dim: str, vista: str, n: int = 15, moneda: str | None = None) -> str:
    c = a.comparacion
    x = c[(c["ind"] == ind_) & (c["dim"] == dim) & (c["empresa"] == ev.TOTAL)]
    if moneda:
        x = x[x["moneda"] == moneda]
    if x.empty:
        return ""
    cfg = ev.INDICADORES[ind_]
    mon = x["moneda"].iloc[0]
    x = x[x["moneda"] == mon]
    clave_v = {"real": "act_real", "usd": "act_usd"}.get(vista, "act") if mon == "ARS" else "act"
    x = x.assign(_o=x[clave_v].fillna(x["act"])).sort_values("_o", ascending=False)
    tot_act = float(x["_o"].sum()) or 1.0
    t_ant, t_act = _encabezado_periodos(a, cfg.saldo)
    filas = []
    for k, f in enumerate(x.to_dict("records")):
        if k >= n:
            break
        ant, act, m = _valores(f, vista)
        part = (f["_o"] / tot_act * 100) if tot_act else np.nan
        filas.append(f'<tr><td class="izq">{html.escape(str(f["clave"])[:60])}</td>'
                     f"<td>{ev.dinero(ant, m)}</td><td>{ev.dinero(act, m)}</td><td class='sub'>{ev.pct(part, False)}</td>"
                     + _celda_var(f["var"], cfg.sentido)
                     + (_celda_var(f["var_real"], cfg.sentido) if mon == "ARS" else "<td></td>") + "</tr>")
    resto = len(x) - n
    if resto > 0:
        r = x.iloc[n:]
        ra, rb, m = _valores({"moneda": mon, "ant": r["ant"].sum(), "act": r["act"].sum(),
                              "ant_real": r["ant_real"].sum(min_count=1), "act_real": r["act_real"].sum(min_count=1),
                              "ant_usd": r["ant_usd"].sum(min_count=1), "act_usd": r["act_usd"].sum(min_count=1)}, vista)
        filas.append(f'<tr><td class="izq sub">Otros ({resto})</td><td>{ev.dinero(ra, m)}</td><td>{ev.dinero(rb, m)}</td>'
                     f"<td class='sub'>{ev.pct(r['_o'].sum() / tot_act * 100, False)}</td><td></td><td></td></tr>")
    cab = (f'<tr><th>{html.escape(dim)}</th><th>{html.escape(t_ant)}</th><th>{html.escape(t_act)}</th><th>Peso</th>'
           f"<th>Var. pesos</th><th>Var. real</th></tr>")
    return f'<table class="evo-t">{cab}{"".join(filas)}</table>'


def tarjetas(a: ev.Analisis, vista: str) -> str:
    out = []
    for ind_ in ev.CLAVE:
        f = ev.fila(a.comparacion, ind_, ev.TOTAL, None)
        if f is None:
            continue
        cfg = ev.INDICADORES[ind_]
        ant, act, m = _valores(f, vista)
        v = f["var_real"] if f["moneda"] == "ARS" and vista != "pesos" else f["var"]
        if f["moneda"] == "ARS" and vista == "usd":
            v = f["var_usd"]
        j = ev.juicio(v, cfg.sentido)
        partes = []
        for e in (ev.VMR, ev.VM):
            fe = ev.fila(a.comparacion, ind_, e, f["moneda"])
            if fe is not None:
                ve = fe["var_real"] if f["moneda"] == "ARS" and vista != "pesos" else fe["var"]
                if f["moneda"] == "ARS" and vista == "usd":
                    ve = fe["var_usd"]
                partes.append(f"{e} {ev.pct(ve)}")
        out.append(f'<div class="evo-c"><div class="n">{html.escape(cfg.nombre)}</div>'
                   f'<div class="v">{ev.corto(act, m)}</div>'
                   f'<div class="p {j}">{ev.pct(v)}</div>'
                   f'<div class="e">{html.escape(a.per.anterior.texto)}: {ev.corto(ant, m)}'
                   + (f" · {' · '.join(partes)}" if partes else "") + "</div></div>")
    return f'<div class="evo-cards">{"".join(out)}</div>'


def lista_html(filas: list[dict[str, Any]]) -> str:
    if not filas:
        return '<div class="evo-l">—</div>'
    items = []
    for f in filas:
        cfg = ev.INDICADORES.get(f["ind"])
        j = ev.juicio(f["var_real"], cfg.sentido if cfg else 0)
        color = VERDE if j == "bien" else ROJO if j == "mal" else GRIS
        items.append(f'<li><span style="color:{color};font-weight:700">●</span> {html.escape(ev.frase(f))}</li>')
    return f'<ul class="evo-l">{"".join(items)}</ul>'


def tabla_precios(a: ev.Analisis, n: int = 25) -> str:
    p = a.precios_obra
    if p.empty:
        return ""
    filas = []
    for f in p.head(n).to_dict("records"):
        vr = f["var_real"]
        txt = "" if vr is None or pd.isna(vr) else ("Le ganó a la inflación" if vr > 1 else
                                                     "Perdió contra la inflación" if vr < -1 else "Igual que la inflación")
        clase = "" if not txt else ("bien" if vr > 1 else "mal" if vr < -1 else "")
        filas.append(f'<tr><td class="izq">{html.escape(str(f["obra_social"]))}</td><td class="izq sub">{f["empresa"]}</td>'
                     f"<td>{f['practicas']}</td><td>{ev.pct(f['var'])}</td><td class='{clase}'>{ev.pct(vr)}</td>"
                     f"<td class='izq {clase}'>{txt}</td></tr>")
    cab = ("<tr><th>Obra social</th><th class='izq'></th><th>Prácticas</th><th>Aumento del precio</th>"
           "<th>Contra la inflación</th><th class='izq'></th></tr>")
    return f'<table class="evo-t">{cab}{"".join(filas)}</table>'


def tabla_cobertura(a: ev.Analisis, hoy: pd.Timestamp) -> str:
    cob = a.cobertura
    if cob is None or cob.empty:
        return ""
    cab = "<tr><th>Área</th>" + "".join(f"<th>{y}</th>" for y in cob.columns) + "</tr>"
    filas = []
    for area, r in cob.iterrows():
        celdas = []
        for y in cob.columns:
            tope = ev.meses_del_anio(int(y), hoy)
            v = int(r[y])
            clase = "ok" if v >= tope else ("falta" if v == 0 else "medio")
            celdas.append(f'<td class="{clase}">{v}/{tope}</td>')
        filas.append(f'<tr><td class="izq">{html.escape(str(area))}</td>{"".join(celdas)}</tr>')
    return f'<table class="evo-t evo-cob">{cab}{"".join(filas)}</table>'


def tabla_anios(a: ev.Analisis, vista: str, inds: list[str], hoy: pd.Timestamp) -> str:
    t = a.todos
    if t is None or t.empty:
        return ""
    anios = a.anios
    col = {"real": "real", "usd": "usd"}.get(vista, "valor")
    cab = "<tr><th>Indicador</th><th class='izq'></th>" + "".join(
        f"<th>{y}{'*' if y == hoy.year else ''}</th>" for y in anios) + "</tr>"
    filas = []
    for ind_ in inds:
        cfg = ev.INDICADORES[ind_]
        x = t[t["ind"] == ind_]
        for mon in ("ARS", "n", "USD"):
            xm = x[x["moneda"] == mon]
            if xm.empty:
                continue
            for k, e in enumerate(_empresas_de(xm)):
                xe = xm[xm["empresa"] == e].set_index("anio")
                celdas = []
                prev = None
                for y in anios:
                    if y not in xe.index:
                        celdas.append("<td class='sub'>—</td>")
                        prev = None
                        continue
                    r = xe.loc[y]
                    v = r["valor"] if mon != "ARS" else r[col]
                    m = mon if mon != "ARS" else ("USD" if vista == "usd" else "ARS")
                    var = ev._var(v, prev) if prev is not None else None
                    extra = f"<br><span class='sub'>{ev.pct(var)}</span>" if var is not None else ""
                    celdas.append(f"<td>{ev.corto(v, m)}{extra}</td>")
                    prev = v
                nombre = (cfg.nombre + (" (US$)" if mon == "USD" else "")) if k == 0 else ""
                clase = ' class="tot"' if e == ev.TOTAL else ""
                filas.append(f'<tr{clase}><td class="izq">{html.escape(nombre)}</td>'
                             f'<td class="izq sub">{ev.NOMBRE_EMPRESA[e]}</td>{"".join(celdas)}</tr>')
    return f'<table class="evo-t">{cab}{"".join(filas)}</table>'


# ---------------------------------------------------------------------------
# Gráficos
# ---------------------------------------------------------------------------
def _grafico_mensual(st: Any, a: ev.Analisis, ind_: str, vista: str) -> None:
    try:
        import plotly.graph_objects as go
    except Exception:  # pragma: no cover
        return
    mon = "n" if ev.INDICADORES[ind_].tipo == "n" else "ARS"
    m = ev.mensual(a.hechos, ind_, a.per, a.ind, moneda=mon)
    if m.empty or (m["act"].abs().sum() + m["ant"].abs().sum()) == 0:
        return
    real = mon == "ARS" and vista == "real" and m["act_real"].notna().all() and m["ant_real"].notna().all()
    ya, yb = (m["act_real"], m["ant_real"]) if real else (m["act"], m["ant"])
    fig = go.Figure()
    fig.add_bar(x=m["mes"], y=yb, name=str(a.per.anio - 1), marker_color="#D9C3CE")
    fig.add_bar(x=m["mes"], y=ya, name=str(a.per.anio), marker_color=BORDO)
    fig.update_layout(barmode="group", height=280, margin=dict(l=8, r=8, t=30, b=8),
                      title=dict(text=ev.INDICADORES[ind_].nombre + (" · pesos de hoy" if real else ""),
                                 font=dict(size=13)),
                      legend=dict(orientation="h", y=1.12, x=1, xanchor="right"), plot_bgcolor="white",
                      separators=",.")
    fig.update_yaxes(gridcolor="#EEE8EB")
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False}, key=f"{K}_g_{ind_}")


def _grafico_anios(st: Any, a: ev.Analisis, ind_: str, vista: str) -> None:
    try:
        import plotly.graph_objects as go
    except Exception:  # pragma: no cover
        return
    t = a.todos
    x = t[(t["ind"] == ind_)]
    mon = "n" if ev.INDICADORES[ind_].tipo == "n" else "ARS"
    x = x[x["moneda"] == mon]
    if x.empty:
        return
    col = "valor" if mon != "ARS" else {"real": "real", "usd": "usd"}.get(vista, "valor")
    fig = go.Figure()
    colores = {ev.VMR: BORDO, ev.VM: AZUL, ev.VITAE: GRIS, ev.TOTAL: "#2B2226"}
    for e in _empresas_de(x):
        xe = x[x["empresa"] == e].sort_values("anio")
        fig.add_scatter(x=xe["anio"].astype(str), y=xe[col], name=ev.NOMBRE_EMPRESA[e], mode="lines+markers",
                        line=dict(color=colores[e], width=3 if e == ev.TOTAL else 2))
    fig.update_layout(height=300, margin=dict(l=8, r=8, t=30, b=8), plot_bgcolor="white", separators=",.",
                      title=dict(text=ev.INDICADORES[ind_].nombre, font=dict(size=13)),
                      legend=dict(orientation="h", y=1.12, x=1, xanchor="right"))
    fig.update_yaxes(gridcolor="#EEE8EB")
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False}, key=f"{K}_ga_{ind_}")


# ---------------------------------------------------------------------------
# Secciones
# ---------------------------------------------------------------------------
def _dims_de_area(a: ev.Analisis, area: str) -> list[tuple[str, str]]:
    c = a.comparacion
    x = c[(c["area"] == area) & (c["dim"] != "")][["ind", "dim"]].drop_duplicates()
    return sorted(((i, d) for i, d in x.itertuples(index=False)), key=lambda t: ev.orden_dim(t[0], t[1]))


def _area(st: Any, a: ev.Analisis, area: str, vista: str) -> None:
    tabla = tabla_area(a, area, vista)
    if not tabla:
        st.info("Sin datos de esta área en el período.")
        return
    st.markdown(tabla, unsafe_allow_html=True)
    if area in GRAFICO:
        _grafico_mensual(st, a, GRAFICO[area], vista)
    for ind_, dim in _dims_de_area(a, area):
        for mon in ("ARS", "n", "USD"):
            t = tabla_dim(a, ind_, dim, vista, moneda=mon)
            if not t:
                continue
            sufijo = " (US$)" if mon == "USD" else ""
            with st.expander(f"{ev.INDICADORES[ind_].nombre}{sufijo} · por {dim.lower()}"):
                st.markdown(t, unsafe_allow_html=True)


def _resumen(st: Any, a: ev.Analisis, vista: str) -> None:
    st.markdown(tarjetas(a, vista), unsafe_allow_html=True)
    c1, c2 = st.columns(2)
    with c1:
        st.markdown('<div class="evo-h">Lo que más subió</div>' + lista_html(a.sube), unsafe_allow_html=True)
    with c2:
        st.markdown('<div class="evo-h">Lo que más bajó</div>' + lista_html(a.baja), unsafe_allow_html=True)
    pierden = a.precios_obra[a.precios_obra["var_real"].notna() & (a.precios_obra["var_real"] < -1)] \
        if not a.precios_obra.empty else pd.DataFrame()
    if len(pierden):
        nombres = ", ".join(f"{r['obra_social']} ({ev.pct(r['var_real'])})" for _, r in pierden.head(6).iterrows())
        st.markdown(f'<div class="evo-h">Obras sociales que pagan menos que la inflación</div>'
                    f'<div style="font-size:.9rem">{html.escape(nombres)}</div>', unsafe_allow_html=True)


def _datos(st: Any, a: ev.Analisis, hoy: pd.Timestamp, indices_raw: pd.DataFrame, es_admin: bool,
           guardar_indices: Callable[[pd.DataFrame], Any] | None) -> None:
    st.markdown('<div class="evo-h">Meses con datos por área</div>' + tabla_cobertura(a, hoy), unsafe_allow_html=True)
    if a.errores:
        st.warning("No se pudieron leer: " + "; ".join(f"{k}" for k in a.errores))
    st.markdown('<div class="evo-h">Inflación y dólar</div>', unsafe_allow_html=True)
    ind = a.ind
    c1, c2, c3 = st.columns([1, 1, 1.2])
    c1.metric("Último IPC", ev.nombre_mes(ind.ultimo_ipc, True) if ind.ultimo_ipc else "—")
    ult_dol = max(ind.dolares) if ind.dolares else ""
    c2.metric("Último dólar", ev.nombre_mes(ult_dol, True) if ult_dol else "—")
    if guardar_indices is not None and c3.button("Actualizar inflación y dólar", key=f"{K}_act",
                                                 icon=":material/sync:", use_container_width=True):
        with st.spinner("Buscando los datos del INDEC y del dólar…"):
            nuevos, avisos = ev.descargar_indices()
        if nuevos:
            tabla, n = ev.unir_indices(indices_raw, nuevos)
            try:
                guardar_indices(tabla)
                st.session_state[f"{K}_aviso"] = f"Índices actualizados ({n} datos nuevos)."
                st.rerun()
            except Exception as exc:
                if type(exc).__name__ in {"RerunException", "StopException"}:
                    raise
                st.error(f"No se pudo guardar ({type(exc).__name__}).")
        else:
            st.error("No se pudieron bajar los datos. " + " ".join(avisos))
    if es_admin and guardar_indices is not None:
        with st.expander("Corregir a mano"):
            t = ev.normalizar_indices(indices_raw)
            vista = pd.DataFrame({"Mes": t["mes"], "Inflación %": t["inflacion"], "Dólar oficial": t["dolar_oficial"],
                                  "Dólar blue": t["dolar_blue"], "Origen": t["origen"]}).iloc[::-1].reset_index(drop=True)
            ed = st.data_editor(vista, key=f"{K}_ed", num_rows="dynamic", use_container_width=True, hide_index=True,
                                disabled=["Origen"], height=320)
            if st.button("Guardar", key=f"{K}_ed_g", icon=":material/save:"):
                tabla, n = ev.aplicar_edicion_indices(indices_raw, ed)
                if n:
                    guardar_indices(tabla)
                    st.session_state[f"{K}_aviso"] = f"Guardado ({n} meses corregidos)."
                    st.rerun()
                else:
                    st.info("No hay cambios.")


def _pdf(st: Any, w: Any, a: ev.Analisis, vista: str, logo: Any) -> None:
    from vitae.modulos import evolucion_pdf as epdf

    k = f"{K}_pdf"
    firma = (a.per.anio, a.per.hasta, vista, a.ind.dolar)
    if st.session_state.get(f"{k}_firma") != firma:
        st.session_state.pop(k, None)
    if w.button("Informe PDF", key=f"{k}_b", icon=":material/picture_as_pdf:", use_container_width=True):
        try:
            st.session_state[k] = epdf.pdf(a, vista=vista, logo=logo)
            st.session_state[f"{k}_firma"] = firma
        except Exception as exc:
            if type(exc).__name__ in {"RerunException", "StopException"}:
                raise
            st.error(f"No se pudo armar el PDF ({type(exc).__name__}).")
    if st.session_state.get(k):
        import streamlit.components.v1 as components

        from vitae.core.descarga import html_botones

        nombre = f"evolucion_{a.per.anio}{'' if a.per.hasta == 12 else f'_hasta_{a.per.hasta:02d}'}.pdf"
        components.html(html_botones(st.session_state[k], nombre, "Informe", mime="application/pdf", titulo=nombre),
                        height=64)


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
_ULTIMO_INTENTO: dict[str, str] = {}  # una búsqueda automática por día (para todo el servidor)


def _auto_indices(indices_raw: pd.DataFrame, guardar_auto: Callable[[pd.DataFrame], Any] | None,
                  hoy: pd.Timestamp, descargar: Callable[..., Any] | None = None) -> pd.DataFrame:
    """Si faltan la inflación o el dólar, o el último IPC tiene más de dos meses, los busca solo (una vez por día)."""
    if guardar_auto is None:
        return indices_raw
    ind = ev.Indices(indices_raw)
    viejo = str(pd.Period(hoy, freq="M") - 2)
    if ind.hay_ipc and ind.hay_dolar and ind.ultimo_ipc >= viejo:
        return indices_raw
    dia = hoy.strftime("%Y-%m-%d")
    if _ULTIMO_INTENTO.get("dia") == dia:
        return indices_raw
    _ULTIMO_INTENTO["dia"] = dia
    try:
        nuevos, _ = (descargar or ev.descargar_indices)(timeout=12)
        if not nuevos:
            return indices_raw
        tabla, n = ev.unir_indices(indices_raw, nuevos)
        if n:
            guardar_auto(tabla)
        return tabla
    except Exception as exc:
        if type(exc).__name__ in {"RerunException", "StopException"}:
            raise
        return indices_raw


def render(st: Any, *, leer: Callable[[str], pd.DataFrame], preparadores: dict[str, Callable],
           leer_indices: Callable[[], pd.DataFrame], guardar_indices: Callable[[pd.DataFrame], Any] | None = None,
           guardar_auto: Callable[[pd.DataFrame], Any] | None = None, es_admin: bool = False, logo: Any = None,
           hoy: pd.Timestamp | None = None) -> None:
    hoy = (hoy or pd.Timestamp.today()).normalize()
    st.markdown(_CSS, unsafe_allow_html=True)
    aviso = st.session_state.pop(f"{K}_aviso", None)
    if aviso:
        st.success(aviso)
    dfs = _leer_todo(leer)
    try:
        indices_raw = leer_indices()
    except Exception:
        indices_raw = pd.DataFrame(columns=ev.COL_INDICES)
    indices_raw = _auto_indices(indices_raw, guardar_auto, hoy)

    # Los hechos (lo pesado) se calculan una vez mientras no cambie ninguna planilla.
    firma = _firma(dfs, pd.DataFrame(), hoy.strftime("%Y-%m"))
    cache = st.session_state.get(f"{K}_cache")
    if not cache or cache.get("firma") != firma:
        h, err = ev.hechos(dfs, preparadores, hoy)
        cache = {"firma": firma, "h": h, "err": err, "analisis": {}}
        st.session_state[f"{K}_cache"] = cache
    h, err = cache["h"], cache["err"]
    anios = sorted(ev.anios_con_datos(h, hoy), reverse=True)

    c1, c2, c3, c4, c5 = st.columns([1, 1.1, 1.6, 1.1, 1.3])
    anio = c1.selectbox("Año", anios, key=f"{K}_anio")
    defecto = ev.periodo_por_defecto(hoy, int(anio))
    tope = 12 if int(anio) < hoy.year else max(1, hoy.month)
    opciones = list(range(1, tope + 1))
    clave_hasta = f"{K}_hasta_{anio}"
    if st.session_state.get(clave_hasta) not in opciones:
        st.session_state[clave_hasta] = min(defecto.hasta, tope)
    hasta = c2.selectbox("Hasta", opciones, key=clave_hasta, format_func=lambda m: ev.MESES[m - 1].capitalize())
    vista_txt = c3.segmented_control("Ver en", list(VISTAS), key=f"{K}_vista", default="Pesos de hoy") or "Pesos de hoy"
    vista = VISTAS[vista_txt]
    dolar = (c4.segmented_control("Dólar", ["Oficial", "Blue"], key=f"{K}_dolar", default="Oficial") or "Oficial").lower()

    clave = (_firma({}, indices_raw), int(anio), int(hasta), dolar)
    a = cache["analisis"].get(clave)
    if a is None:
        a = ev.analizar(dfs, indices_raw, anio=int(anio), hasta=int(hasta), dolar=dolar, preparadores=preparadores,
                        hoy=hoy, h=h, errores=err)
        cache["analisis"] = {clave: a}
    with c5:
        st.markdown("<div style='height:1.75rem'></div>", unsafe_allow_html=True)
        _pdf(st, st, a, vista, logo)

    if not a.ind.hay_ipc or not a.ind.hay_dolar:
        st.warning("Faltan la inflación y el dólar: por ahora se ven sólo pesos. Cargalos en «Datos».")
    infl = [
        ("Inflación", ev.pct(a.inflacion_anual, False) if a.inflacion_anual is not None else "—",
         f"Promedio {a.per.texto} contra {a.per.anterior.texto}", BORDO),
        ("Inflación punta a punta", ev.pct(a.inflacion_punta, False) if a.inflacion_punta is not None else "—",
         f"{ev.nombre_mes(a.per.anterior.fin, True)} → {ev.nombre_mes(min(a.per.fin, a.ind.ultimo_ipc or a.per.fin), True)}",
         ROJO),
        (f"Dólar {dolar} promedio", ev.dinero(a.dolar_act, "ARS", 0) if a.dolar_act else "—",
         (f"{ev.pct(ev._var(a.dolar_act, a.dolar_ant))} contra {ev.dinero(a.dolar_ant, 'ARS', 0)}"
          if a.dolar_act and a.dolar_ant else ""), AZUL),
        ("Pesos de hoy", ev.nombre_mes(a.ref).capitalize(), "Todo llevado a precios de ese mes", VERDE),
    ]
    try:
        from vitae.core.ui import tarjetas_kpi
        tarjetas_kpi(infl)
    except Exception:  # pragma: no cover
        pass

    seccion = st.segmented_control("Sección", SECCIONES, key=f"{K}_sec", default="Resumen",
                                   label_visibility="collapsed") or "Resumen"
    if seccion == "Resumen":
        _resumen(st, a, vista)
    elif seccion in ev.AREAS:
        _area(st, a, seccion, vista)
    elif seccion == "Precios":
        t = tabla_precios(a)
        if not t:
            st.info("Para comparar precios hace falta la misma práctica (obra social y procedimiento) en los dos períodos.")
        else:
            st.markdown(t, unsafe_allow_html=True)
            with st.expander("Por obra social y procedimiento"):
                p = a.precios
                st.dataframe(pd.DataFrame({
                    "Obra social": p["obra_social"], "Procedimiento": p["procedimiento"], "Empresa": p["empresa"],
                    a.per.anterior.texto: [ev.dinero(v) for v in p["precio_ant"]],
                    a.per.texto: [ev.dinero(v) for v in p["precio_act"]],
                    "Aumento": [ev.pct(v) for v in p["var"]], "Contra la inflación": [ev.pct(v) for v in p["var_real"]],
                    "Prácticas": p["n_act"]}), hide_index=True, use_container_width=True)
    elif seccion == "Todos los años":
        inds = [i for i in ev.INDICADORES if i in set(a.todos["ind"])] if not a.todos.empty else []
        st.markdown(tabla_anios(a, vista, inds, hoy), unsafe_allow_html=True)
        if inds:
            elegido = st.selectbox("Gráfico", inds, key=f"{K}_ga", format_func=lambda i: ev.INDICADORES[i].nombre)
            _grafico_anios(st, a, elegido, vista)
    elif seccion == "Datos":
        _datos(st, a, hoy, indices_raw, es_admin, guardar_indices)
