"""Presupuestos VMR / VM → Lista de precios (la lógica está en ``lista_precios.py``)."""
from __future__ import annotations

import uuid
from typing import Any

import pandas as pd

from vitae.modulos import lista_precios as lp
from vitae.modulos import presupuestos as pr

VISTAS_ADMIN = ["Valores", "Comparar", "Evolución", "Códigos", "Obras sociales", "Importar", "Control"]
VISTAS_SIMPLES = ["Valores", "Códigos", "Obras sociales"]  # quien arma presupuestos sin ser administrador (paoa)


def _leer(ctx: dict[str, Any], tabla: str) -> pd.DataFrame | None:
    try:
        x = ctx["leer"](tabla)
        return x if isinstance(x, pd.DataFrame) else None
    except Exception:
        return None


def cargar(ctx: dict[str, Any], con_nomenclador: bool = False) -> lp.Lista:
    t = lp.tablas(ctx["empresa"])
    return lp.Lista(ctx["empresa"], _leer(ctx, t["precios"]), _leer(ctx, t["obras"]), _leer(ctx, t["recetas"]),
                    _leer(ctx, t["valores"]), _leer(ctx, lp.TABLA_NOMENCLADOR) if con_nomenclador else None)


def _guardar(st: Any, ctx: dict[str, Any], pestanas: list[tuple[str, pd.DataFrame | None]], aviso: str) -> None:
    try:
        for tabla, df in pestanas:
            if df is not None:
                ctx["guardar"](tabla, df)
    except Exception as exc:
        if type(exc).__name__ in {"RerunException", "StopException"}:
            raise
        st.error(f"No se pudo guardar ({type(exc).__name__}): {exc}")
        return
    lp.olvidar()
    st.session_state[f"{ctx['K']}_aviso"] = aviso
    st.session_state[f"{ctx['K']}_lpv"] = st.session_state.get(f"{ctx['K']}_lpv", 0) + 1
    st.rerun()


def _dinero(st: Any, cols: list[str], editable: bool = False) -> dict[str, Any]:
    cc = st.column_config
    return {c: cc.NumberColumn(c, min_value=0.0 if editable else None, format="localized") for c in cols}


def _cot(st: Any, ctx: dict[str, Any]) -> float:
    """Dólar blue Salta (venta) de ahora, y una línea con el valor."""
    from vitae.modulos import cotizacion as cz

    try:
        c = cz.actual(ctx["leer"], ctx["guardar"])
    except Exception:
        c = {"venta": None}
    v = float(c.get("venta") or 0.0)
    if v:
        st.markdown(f"Dólar blue Salta (venta): **{pr.pesos(v)}**" + (f" · {c['el']:%d/%m %H:%M}" if c.get("el") else ""))
    else:
        st.error("No hay cotización del dólar: los valores en $ de Particular y No convenidas no se pueden calcular.")
    return v


def _config_monedas(st: Any, os_cols: list[str], editable: bool) -> dict[str, Any]:
    cc = st.column_config
    conf = {"Particular": cc.NumberColumn("Particular US$", min_value=0.0, format="localized", disabled=not editable,
                                          help="Valor de referencia en dólares, sin IVA (el IVA va aparte)."),
            "Particular $": cc.NumberColumn("Particular $ hoy", format="localized", disabled=True),
            "No convenidas": cc.NumberColumn("No convenidas US$", min_value=0.0, format="localized",
                                             disabled=not editable, help="En dólares, sin IVA."),
            "No convenidas $": cc.NumberColumn("No convenidas $ hoy", format="localized", disabled=True,
                                               help="US$ × dólar blue × 1,21 (IVA incluido)."),
            "Lleva IVA": cc.CheckboxColumn("IVA particular", default=True, disabled=not editable)}
    for c in os_cols:
        conf[c] = cc.NumberColumn(f"{c} $", format="localized", disabled=True)
    return conf


def render(st: Any, ctx: dict[str, Any]) -> None:
    K = ctx["K"]
    L = cargar(ctx)
    if not ctx.get("edita_lista", ctx["es_admin"]):
        cot = _cot(st, ctx)
        t = L.tabla(ctx["hoy"], cot)
        t = t[t["Activo"]]
        if t.empty:
            st.info("Todavía no hay lista de precios.")
            return
        os_cols = list(lp.obras_activas(L.obras)["nombre"])
        st.dataframe(t, hide_index=True, use_container_width=True,
                     column_order=["Categoría", "Ítem", "Particular", "Particular $", "No convenidas",
                                   "No convenidas $", *os_cols],
                     column_config=_config_monedas(st, os_cols, False))
        return
    vistas = VISTAS_ADMIN if ctx["es_admin"] else VISTAS_SIMPLES
    if st.session_state.get(f"{K}_lpvista") not in vistas + [None]:
        st.session_state[f"{K}_lpvista"] = vistas[0]
    vista = st.segmented_control("Lista", vistas, key=f"{K}_lpvista", label_visibility="collapsed") or vistas[0]
    if vista == "Valores":
        _valores(st, ctx, L)
    elif vista == "Comparar":
        _comparar(st, ctx, L)
    elif vista == "Evolución":
        _evolucion(st, ctx, L)
    elif vista == "Códigos":
        _codigos(st, ctx)
    elif vista == "Obras sociales":
        _obras(st, ctx, L)
    elif vista == "Importar":
        _importar(st, ctx)
    else:
        _control(st, ctx, L)


# ---------------------------------------------------------------------------
# Valores: una columna por obra social
# ---------------------------------------------------------------------------
def _valores(st: Any, ctx: dict[str, Any], L: lp.Lista) -> None:
    K, cfg = ctx["K"], ctx["cfg"]
    v = st.session_state.get(f"{K}_lpv", 0)
    cot = _cot(st, ctx)
    t = L.tabla(ctx["hoy"], cot)
    viejos = int(t["_en_pesos"].sum())
    if viejos:
        st.warning(f"{viejos} prácticas tenían el valor en $: se ven pasadas a US$ al blue de hoy. "
                   "Revisalas y guardá la lista.")
    activas = lp.obras_activas(L.obras)
    os_cols = list(activas["nombre"])
    a_mano = list(activas.loc[activas["regla"].isin([lp.R_MANO, lp.R_AUMENTO]), "nombre"])
    c1, c2 = st.columns([3, 1])
    buscar = c1.text_input("Buscar", key=f"{K}_lp_b", placeholder="Práctica", label_visibility="collapsed")
    desde = c2.date_input("Rige desde", value=ctx["hoy"], format="DD/MM/YYYY", key=f"{K}_lp_desde",
                          help="Para los valores de obras sociales que se cargan a mano.")
    if buscar.strip():
        toks = lp._norm(buscar).split()
        t = t[[all(x in lp._norm(f"{a} {b}") for x in toks) for a, b in zip(t["Categoría"], t["Ítem"])]]
    cc = st.column_config
    conf = {"Categoría": cc.SelectboxColumn("Categoría", options=cfg["categorias"]),
            "Ítem": cc.TextColumn("Ítem", required=True),
            **_config_monedas(st, [], True),
            "Nombres en Prácticas": cc.TextColumn("Nombres en Prácticas"),
            "Activo": cc.CheckboxColumn("Activo", default=True)}
    for r in activas.to_dict("records"):
        conf[r["nombre"]] = cc.NumberColumn(f"{r['nombre']} $", min_value=0.0, format="localized",
                                            help=_regla_txt(r, L), disabled=r["nombre"] not in a_mano)
    orden = ["Categoría", "Ítem", "Particular", "Particular $", "No convenidas", "No convenidas $", *os_cols,
             "Lleva IVA", "Nombres en Prácticas", "Activo"]
    ed = st.data_editor(t, key=f"{K}_lp_ed_{v}", num_rows="dynamic", hide_index=True, use_container_width=True,
                        column_order=orden, column_config=conf, height=min(90 + 35 * (len(t) + 1), 620))
    if st.button("Guardar lista de precios", key=f"{K}_lp_ok_{v}", type="primary", icon=":material/save:"):
        if viejos and not cot:
            st.error("Sin cotización del dólar no se pueden pasar a US$ los valores que estaban en $.")
            return
        ed = ed.copy()
        sin = ed["_id"].map(lp._txt) == ""
        ed.loc[sin, "_id"] = [f"PP-{uuid.uuid4().hex[:8].upper()}" for _ in range(int(sin.sum()))]
        raw = _leer(ctx, lp.tablas(ctx["empresa"])["precios"])
        if buscar.strip():  # lo que no se mostró queda igual
            previo = pr.tabla_precios(raw)
            ocultos = previo[~previo["_id"].isin(t["_id"])]
            ed = pd.concat([ed, ocultos.rename(columns={"Particular (sin IVA)": "Particular"})], ignore_index=True)
        nuevo, err = pr.aplicar_precios(raw, ed, usuario=ctx["usuario"])
        if err:
            st.error(err)
            return
        valores = lp.cambios_a_mano(L, ed, desde)
        tv = lp.tablas(ctx["empresa"])
        _guardar(st, ctx, [(tv["precios"], nuevo),
                           (tv["valores"], lp.anotar_valores(L.valores, valores, usuario=ctx["usuario"])
                            if valores else None)],
                 "Lista de precios guardada." + (f" {len(valores)} valores nuevos desde el {desde:%d/%m/%Y}."
                                                 if valores else ""))
    aum = activas[activas["regla"] == lp.R_AUMENTO]
    for r in aum.to_dict("records"):
        with st.expander(f"Aumento de {r['nombre']}"):
            a1, a2, a3 = st.columns([1, 1, 1.2])
            pct = a1.number_input("Aumento %", min_value=-50.0, max_value=200.0, step=0.5, value=0.0,
                                  key=f"{K}_aum_p_{r['id']}")
            f = a2.date_input("Desde", value=ctx["hoy"].replace(day=1), format="DD/MM/YYYY", key=f"{K}_aum_f_{r['id']}")
            if a3.button("Aplicar aumento", key=f"{K}_aum_ok_{r['id']}", use_container_width=True, disabled=not pct):
                nv = lp.aumento(L, r["id"], pct, f)
                if not nv:
                    st.error(f"{r['nombre']} todavía no tiene valores cargados.")
                else:
                    _guardar(st, ctx, [(lp.tablas(ctx["empresa"])["valores"],
                                        lp.anotar_valores(L.valores, nv, usuario=ctx["usuario"]))],
                             f"{r['nombre']}: +{pct:g} % desde el {f:%d/%m/%Y} en {len(nv)} prácticas.")


def _regla_txt(r: dict[str, Any], L: lp.Lista) -> str:
    base = L.obra(r["base"])
    if r["regla"] == lp.R_IGUAL and base:
        return f"Igual a {base['nombre']}"
    if r["regla"] == lp.R_PORC and base:
        return f"{base['nombre']} + {lp._txt(r['porcentaje'])} %"
    return r["regla"]


# ---------------------------------------------------------------------------
# Comparar y evolución
# ---------------------------------------------------------------------------
def _comparar(st: Any, ctx: dict[str, Any], L: lp.Lista) -> None:
    K = ctx["K"]
    activas = lp.obras_activas(L.obras)
    if activas.empty or L.precios.empty:
        st.info("Todavía no hay valores para comparar.")
        return
    ids = list(activas["id"])
    nombres = dict(zip(activas["id"], activas["nombre"]))
    c1, c2 = st.columns(2)
    base = c1.selectbox("Contra", ids, index=ids.index("IPS") if "IPS" in ids else 0, format_func=nombres.get,
                        key=f"{K}_cmp_base")
    f = c2.date_input("A la fecha", value=ctx["hoy"], format="DD/MM/YYYY", key=f"{K}_cmp_f")
    t = L.comparar(base, f)
    pct = [c for c in t.columns if c.endswith(" %")]
    st.dataframe(t, hide_index=True, use_container_width=True,
                 column_config={**_dinero(st, list(nombres.values())),
                                **{c: st.column_config.NumberColumn(c, format="%.1f %%") for c in pct}})


def _evolucion(st: Any, ctx: dict[str, Any], L: lp.Lista) -> None:
    K = ctx["K"]
    a = L.aumentos()
    if a.empty:
        st.info("Todavía no hay dos vigencias para comparar.")
    else:
        st.dataframe(a.sort_values("Desde", ascending=False), hide_index=True, use_container_width=True,
                     column_config={"Desde": st.column_config.DateColumn("Desde", format="DD/MM/YYYY"),
                                    "Aumento %": st.column_config.NumberColumn("Aumento %", format="%.1f %%")})
    if L.precios.empty:
        return
    pids = list(L.precios["id"])
    pid = st.selectbox("Práctica", pids, format_func=L.nombre_practica, key=f"{K}_ev_p")
    filas = []
    for o in lp.obras_activas(L.obras).to_dict("records"):
        filas += [{"Obra social": o["nombre"], "Desde": pd.Timestamp(d), "Valor": v} for d, v in L.historia(pid, o["id"])]
    if not filas:
        st.info("Esa práctica todavía no tiene valores de obras sociales.")
        return
    h = pd.DataFrame(filas)
    try:
        import plotly.graph_objects as go

        fig = go.Figure([go.Scatter(x=g["Desde"], y=g["Valor"], name=n, mode="lines+markers", line={"shape": "hv"})
                         for n, g in h.groupby("Obra social")])
        fig.update_layout(height=320, margin={"l": 10, "r": 10, "t": 10, "b": 10}, legend={"orientation": "h"},
                          yaxis={"tickformat": ",.0f"}, separators=",.")
        st.plotly_chart(fig, use_container_width=True)
    except Exception:
        pass
    st.dataframe(h.pivot_table(index="Desde", columns="Obra social", values="Valor", aggfunc="last")
                 .sort_index(ascending=False).reset_index(), hide_index=True, use_container_width=True,
                 column_config={"Desde": st.column_config.DateColumn("Desde", format="DD/MM/YYYY")})


# ---------------------------------------------------------------------------
# Códigos (recetas)
# ---------------------------------------------------------------------------
def _codigos(st: Any, ctx: dict[str, Any]) -> None:
    K = ctx["K"]
    L = cargar(ctx, con_nomenclador=True)
    t = lp.tablas(ctx["empresa"])
    if lp.SUGERIDAS.get(ctx["empresa"]) and st.button("Cargar prácticas de fertilidad sugeridas",
                                                       key=f"{K}_sug", icon=":material/playlist_add:"):
        precios, recetas, n = lp.cargar_sugeridas(ctx["empresa"], _leer(ctx, t["precios"]), _leer(ctx, t["obras"]),
                                                  _leer(ctx, t["recetas"]), usuario=ctx["usuario"])
        L2 = lp.Lista(ctx["empresa"], precios, L.obras, recetas, L.valores, L.nom)
        nv = L2.recalcular(lp.IPS)[0] + L2.recalcular(lp.OSDE)[0]
        _guardar(st, ctx, [(t["precios"], precios), (t["recetas"], recetas),
                           (t["valores"], lp.anotar_valores(L.valores, nv, usuario=ctx["usuario"]) if nv else None)],
                 f"{n} prácticas agregadas con sus códigos de IPS y OSDE.")
    archivo = L.obras[L.obras["regla"].isin(list(lp.FUENTE_DE_REGLA))]
    if L.precios.empty:
        st.info("Primero cargá las prácticas en Valores.")
    elif archivo.empty:
        st.info("Ninguna obra social se actualiza por archivo.")
    else:
        pids = list(L.precios["id"])
        pid = st.selectbox("Práctica", pids, format_func=L.nombre_practica, key=f"{K}_rc_p")
        for o in archivo.to_dict("records"):
            fuente = lp.FUENTE_DE_REGLA[o["regla"]]
            idx = lp.indice(L.nom, fuente)
            r = L.recetas[(L.recetas["practica_id"] == pid) & (L.recetas["obra_id"] == o["id"])]
            base = pd.DataFrame({"Código": r["codigo"].astype(str), "Cantidad": r["cantidad"].map(lp.numero).astype(float)})
            st.markdown(f"**{o['nombre']}**")
            v = st.session_state.get(f"{K}_lpv", 0)
            ed = st.data_editor(base, key=f"{K}_rc_{pid}_{o['id']}_{v}", num_rows="dynamic", hide_index=True,
                                use_container_width=True,
                                column_config={"Código": st.column_config.TextColumn("Código", required=True),
                                               "Cantidad": st.column_config.NumberColumn("Cantidad", min_value=0.0,
                                                                                         step=1.0, format="%g")})
            det = [{"Código": lp.codigo(c), "Descripción": idx.get(lp.codigo(c), {}).get("descripcion", "No está en el archivo"),
                    "Valor": lp.valor_codigo(idx[lp.codigo(c)], L.componente) * (lp.numero(q) or 1)
                    if lp.codigo(c) in idx else None, "Vigencia": idx.get(lp.codigo(c), {}).get("vigencia", "")}
                   for c, q in zip(ed["Código"], ed["Cantidad"]) if lp.codigo(c)]
            if det:
                d = pd.DataFrame(det)
                st.dataframe(d, hide_index=True, use_container_width=True, column_config=_dinero(st, ["Valor"]))
                st.markdown(f"Total {o['nombre']}: **{pr.pesos(float(d['Valor'].fillna(0).sum()))}**")
            if st.button(f"Guardar códigos de {o['nombre']}", key=f"{K}_rc_ok_{pid}_{o['id']}_{v}"):
                recetas = lp.guardar_recetas(L.recetas, pid, o["id"], ed)
                L2 = lp.Lista(ctx["empresa"], L.precios, L.obras, recetas, L.valores, L.nom)
                nv = L2.recalcular(fuente, solo={pid})[0]
                _guardar(st, ctx, [(t["recetas"], recetas),
                                   (t["valores"], lp.anotar_valores(L.valores, nv, usuario=ctx["usuario"]) if nv else None)],
                         f"Códigos de {o['nombre']} guardados.")
    st.markdown("**Buscar en el nomenclador**")
    b1, b2 = st.columns([3, 1])
    txt = b1.text_input("Buscar", key=f"{K}_rc_b", placeholder="Descripción o código", label_visibility="collapsed")
    fuente = b2.selectbox("Archivo", [lp.IPS, lp.OSDE], key=f"{K}_rc_f", label_visibility="collapsed")
    if txt.strip():
        res = lp.buscar(L.nom, txt, fuente)
        if res.empty:
            st.info("Sin resultados.")
        else:
            st.dataframe(pd.DataFrame({"Código": res["codigo"], "Descripción": res["descripcion"],
                                       "Total": res["total"].map(lp.numero), "Gastos": res["gastos"].map(lp.numero),
                                       "Vigencia": res["vigencia"]}),
                         hide_index=True, use_container_width=True, column_config=_dinero(st, ["Total", "Gastos"]))


# ---------------------------------------------------------------------------
# Obras sociales (columnas y reglas)
# ---------------------------------------------------------------------------
def _obras(st: Any, ctx: dict[str, Any], L: lp.Lista) -> None:
    K = ctx["K"]
    o = L.obras
    nombres = dict(zip(o["id"], o["nombre"]))
    t = pd.DataFrame({"_id": o["id"].astype(str), "Obra social": o["nombre"].astype(str),
                      "Regla": o["regla"].astype(str), "Toma de": o["base"].map(lambda b: nombres.get(b, "")).astype(str),
                      "%": o["porcentaje"].map(lp.numero).astype(float), "Nombres en Prácticas": o["nombres"].astype(str),
                      "Activa": o["activa"].map(lp._si).astype(bool), "Orden": o["orden"].map(lp.numero).astype(float)})
    cc = st.column_config
    v = st.session_state.get(f"{K}_lpv", 0)
    ed = st.data_editor(t, key=f"{K}_obras_{v}", num_rows="dynamic", hide_index=True, use_container_width=True,
                        column_order=["Obra social", "Regla", "Toma de", "%", "Nombres en Prácticas", "Activa", "Orden"],
                        column_config={"Obra social": cc.TextColumn("Obra social", required=True),
                                       "Regla": cc.SelectboxColumn("Regla", options=lp.REGLAS, default=lp.R_MANO,
                                                                   required=True),
                                       "Toma de": cc.SelectboxColumn("Toma de", options=[""] + list(nombres.values())),
                                       "%": cc.NumberColumn("%", format="%g"),
                                       "Activa": cc.CheckboxColumn("Activa", default=True),
                                       "Orden": cc.NumberColumn("Orden", format="%g")})
    if st.button("Guardar obras sociales", key=f"{K}_obras_ok_{v}", type="primary", icon=":material/save:"):
        filas, usados = [], set(o["id"])
        por_nombre = {lp._norm(n): i for i, n in nombres.items()}
        for i, r in enumerate(ed.to_dict("records")):
            nom = lp._txt(r.get("Obra social"))
            if not nom:
                continue
            id_ = lp._txt(r.get("_id")) or lp.nuevo_id_obra(nom, usados)
            usados.add(id_)
            por_nombre.setdefault(lp._norm(nom), id_)
            filas.append({"id": id_, "nombre": nom, "regla": lp._txt(r.get("Regla")) or lp.R_MANO,
                          "base": lp._txt(r.get("Toma de")), "porcentaje": f"{lp.numero(r.get('%')):g}"
                          if lp.numero(r.get("%")) else "", "nombres": lp._txt(r.get("Nombres en Prácticas")),
                          "activa": "SI" if (r.get("Activa") is None or lp._si(r.get("Activa"))) else "NO",
                          "orden": f"{lp.numero(r.get('Orden')) or i + 1:g}"})
        for f in filas:
            f["base"] = por_nombre.get(lp._norm(f["base"]), "") if f["base"] else ""
        nuevo = pd.DataFrame(filas, columns=lp.COLS_OBRAS)
        err = lp.validar_obras(nuevo)
        if err:
            st.error(err)
            return
        _guardar(st, ctx, [(lp.tablas(ctx["empresa"])["obras"], nuevo)], "Obras sociales guardadas.")


# ---------------------------------------------------------------------------
# Importar nomenclador IPS / anexos OSDE
# ---------------------------------------------------------------------------
def _importar(st: Any, ctx: dict[str, Any]) -> None:
    K = ctx["K"]
    archivo = st.file_uploader("Nomenclador de IPS (.xls) o anexo de OSDE (.csv)", type=["xls", "xlsx", "csv"],
                               key=f"{K}_imp_{st.session_state.get(f'{K}_lpv', 0)}")
    nom_raw = _leer(ctx, lp.TABLA_NOMENCLADOR)
    actual = lp.normalizar_nomenclador(nom_raw)
    if len(actual):
        res = actual.groupby("fuente").agg(Códigos=("codigo", "count"), Vigencia=("vigencia", "max"),
                                           Importado=("importado_el", "max")).reset_index()
        st.dataframe(res.rename(columns={"fuente": "Archivo"}), hide_index=True, use_container_width=True)
    if archivo is None:
        return
    leido = lp.leer_archivo(archivo.name, archivo.getvalue())
    if leido["error"]:
        st.error(leido["error"])
        return
    vig = f" · vigencia {pd.Timestamp(leido['vigencia']):%d/%m/%Y}" if leido["vigencia"] else ""
    st.markdown(f"**{leido['fuente']}** · {len(leido['filas'])} códigos{vig}")
    nom_nuevo = lp.unir_nomenclador(nom_raw, leido)
    cambios, guardar_val = [], []
    for emp in pr.EMPRESAS:
        c2 = dict(ctx, empresa=emp)
        L = cargar(c2)
        nv, det = L.recalcular(leido["fuente"], nom_nuevo)
        if len(det):
            cambios.append(det.assign(Empresa=emp))
        if nv:
            guardar_val.append((lp.tablas(emp)["valores"], lp.anotar_valores(L.valores, nv, usuario=ctx["usuario"])))
    if cambios:
        d = pd.concat(cambios, ignore_index=True)
        st.dataframe(d[["Empresa", "Práctica", "Obra social", "Antes", "Ahora", "Aumento %", "Vigencia",
                        "Faltan códigos"]], hide_index=True, use_container_width=True,
                     column_config={**_dinero(st, ["Antes", "Ahora"]),
                                    "Aumento %": st.column_config.NumberColumn("Aumento %", format="%.1f %%")})
    if st.button(f"Importar {leido['fuente']}", key=f"{K}_imp_ok", type="primary", icon=":material/upload:",
                 use_container_width=True):
        _guardar(st, ctx, [(lp.TABLA_NOMENCLADOR, nom_nuevo), *guardar_val],
                 f"{leido['fuente']} importado: {len(leido['filas'])} códigos"
                 + (f"; valores actualizados en {', '.join(t.split('_')[1].upper() for t, _ in guardar_val)}."
                    if guardar_val else "."))


# ---------------------------------------------------------------------------
# Control de Prácticas
# ---------------------------------------------------------------------------
def _control(st: Any, ctx: dict[str, Any], L: lp.Lista) -> None:
    from vitae.modulos import control_facturacion as cf

    raw = _leer(ctx, "facturacion_vmr" if ctx["empresa"] == "VMR" else "facturacion_vm")
    if raw is None or raw.empty:
        st.info("No hay prácticas cargadas.")
        return
    d, _ = cf.preparar(raw, ctx["hoy"])
    c = lp.control(L, d)
    if c.empty:
        st.success("No hay prácticas facturadas por debajo del valor convenido.")
        return
    from vitae.core.ui import tarjetas_kpi

    tarjetas_kpi([("Por debajo del convenido", str(len(c)), "prácticas", "#A33B4C"),
                  ("Diferencia", pr.pesos(float(c["Diferencia"].sum())), "a revisar", "#C9895B")])
    st.dataframe(c, hide_index=True, use_container_width=True,
                 column_config={**_dinero(st, ["Facturado", "Convenido", "Diferencia"]),
                                "Fecha": st.column_config.DateColumn("Fecha", format="DD/MM/YYYY"),
                                "Vigente desde": st.column_config.DateColumn("Vigente desde", format="DD/MM/YYYY")})
