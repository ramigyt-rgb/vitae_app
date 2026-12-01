"""Pantalla de Presupuestos VMR / Presupuestos VM (la lógica está en ``presupuestos.py``)."""
from __future__ import annotations

from datetime import date
from typing import Any, Callable

import pandas as pd

from vitae.modulos import presupuestos as pr

_COLOR_ESTADO = {pr.PENDIENTE: "🟡", pr.ACEPTADO: "🟢", pr.RECHAZADO: "🔴", pr.VENCIDO: "⚪", pr.ANULADO: "⚫"}


def render(st: Any, *, empresa: str, leer: Callable[[str], pd.DataFrame], guardar: Callable[[str, pd.DataFrame], Any],
           usuario: str, es_admin: bool, hoy: date | None = None, logo: Any = None) -> None:
    cfg = pr.EMPRESAS[empresa]
    K = f"pres_{empresa.lower()}"
    hoy = hoy or date.today()
    ctx = {"cfg": cfg, "empresa": empresa, "K": K, "leer": leer, "guardar": guardar, "usuario": usuario,
           "es_admin": es_admin, "hoy": hoy, "logo": logo}
    aviso = st.session_state.pop(f"{K}_aviso", None)
    if aviso:
        st.success(aviso)
    raw = _leer(leer, cfg["tabla"])
    d = pr.preparar(raw, hoy)
    secciones = ["Presupuestos", "Nuevo", "Lista de precios"]
    if st.session_state.get(f"{K}_borrador", {}).get("id"):
        secciones[1] = "Editar"
    pendiente = st.session_state.pop(f"{K}_ir", None)
    if pendiente in secciones:
        st.session_state[f"{K}_sec"] = pendiente
    if st.session_state.get(f"{K}_sec") not in secciones:
        st.session_state[f"{K}_sec"] = secciones[0]
    seccion = st.segmented_control("Sección", secciones, key=f"{K}_sec", label_visibility="collapsed") or secciones[0]
    if seccion == "Presupuestos":
        _lista(st, ctx, raw, d)
    elif seccion in ("Nuevo", "Editar"):
        _armar(st, ctx, raw)
    else:
        _precios(st, ctx)


def _leer(leer: Callable[[str], pd.DataFrame], tabla: str) -> pd.DataFrame | None:
    try:
        x = leer(tabla)
        return x if isinstance(x, pd.DataFrame) else None
    except Exception:
        return None


def _guardar(st: Any, ctx: dict[str, Any], tabla: str, df: pd.DataFrame, aviso: str, ir: str | None = None) -> bool:
    try:
        ctx["guardar"](tabla, df)
    except Exception as exc:
        if type(exc).__name__ in {"RerunException", "StopException"}:
            raise
        st.error(f"No se pudo guardar ({type(exc).__name__}): {exc}")
        return False
    st.session_state[f"{ctx['K']}_aviso"] = aviso
    if ir:
        st.session_state[f"{ctx['K']}_ir"] = ir
    st.rerun()
    return True


def _boton_pdf(st: Any, ctx: dict[str, Any], fila: pd.Series | dict[str, Any], clave: str) -> None:
    K = ctx["K"]
    k = f"{K}_pdf_{clave}"
    if st.button("PDF del presupuesto", key=f"{k}_b", icon=":material/picture_as_pdf:", use_container_width=True,
                 type="primary"):
        try:
            st.session_state[k] = pr.pdf(fila, ctx["empresa"], ctx.get("logo"))
        except Exception as exc:
            if type(exc).__name__ in {"RerunException", "StopException"}:
                raise
            st.error(f"No se pudo armar el PDF ({type(exc).__name__}).")
    if st.session_state.get(k):
        import streamlit.components.v1 as components

        from vitae.core.descarga import html_botones

        nombre = pr.nombre_pdf(fila)
        components.html(html_botones(st.session_state[k], nombre, "Presupuesto", mime="application/pdf",
                                     titulo=nombre), height=64)


# ---------------------------------------------------------------------------
# Lista
# ---------------------------------------------------------------------------
def _lista(st: Any, ctx: dict[str, Any], raw: pd.DataFrame | None, d: pd.DataFrame) -> None:
    K = ctx["K"]
    from vitae.core.ui import tarjetas_kpi

    r = pr.resumen(d, ctx["hoy"])
    tarjetas_kpi([
        ("Pendientes", str(r["pendientes"]), pr.pesos(r["pendientes_total"]), "#C9A227"),
        ("Aceptados del mes", str(r["aceptados_mes"]), pr.pesos(r["aceptados_mes_total"]), "#2F7D4F"),
        ("Aceptación", f"{r['tasa']:.0f} %" if r["tasa"] is not None else "—", "de los respondidos", "#8C2853"),
        ("Vencidos sin respuesta", str(r["vencidos"]), "", "#8A7F85"),
    ])
    if d.empty:
        st.info("Todavía no hay presupuestos.")
        return
    c1, c2 = st.columns([1.6, 2])
    buscar = c1.text_input("Buscar", key=f"{K}_buscar", placeholder="Paciente, obra social, número o concepto",
                           label_visibility="collapsed")
    estados = ["Todos", pr.PENDIENTE, pr.ACEPTADO, pr.RECHAZADO, pr.VENCIDO, pr.ANULADO]
    est = c2.segmented_control("Estado", estados, default="Todos", key=f"{K}_est", label_visibility="collapsed") or "Todos"
    x = d if est == "Todos" else d[d["_estado"] == est]
    if buscar.strip():
        toks = pr._norm(buscar).split()
        texto = (x["numero"] + " " + x["paciente"] + " " + x["obra_social"] + " " + x["titulo"]).map(pr._norm)
        x = x[[all(t in s for t in toks) for s in texto]]
    x = x.reset_index(drop=True)
    vista = pd.DataFrame({
        "N°": x["numero"], "Fecha": x["_fecha"].dt.strftime("%d/%m/%Y"),
        "Para": [p or o for p, o in zip(x["paciente"], x["obra_social"])],
        "Tipo": [f"{t} · {o}" if t == pr.OBRA_SOCIAL and o and p else t for t, o, p in
                 zip(x["destinatario"], x["obra_social"], x["paciente"])],
        "Concepto": x["titulo"], "Total": x["_total"],
        "Estado": [f"{_COLOR_ESTADO.get(e, '')} {e}" for e in x["_estado"]],
        "Válido hasta": x["_vence"].dt.strftime("%d/%m/%Y")})
    ev = st.dataframe(vista, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row",
                      key=f"{K}_tabla", column_config={"Total": st.column_config.NumberColumn("Total", format="localized")})
    sel = _seleccion(ev)
    ultimo = st.session_state.get(f"{K}_ultimo")
    if not sel and ultimo is not None and (x["id"] == ultimo).any():
        sel = [int(x.index[x["id"] == ultimo][0])]
    if not sel or sel[0] >= len(x):
        return
    _detalle(st, ctx, raw, x.iloc[sel[0]])


def _seleccion(ev: Any) -> list[int]:
    try:
        return list(ev.selection.rows)  # type: ignore[union-attr]
    except Exception:
        try:
            return list(ev["selection"]["rows"])  # type: ignore[index]
        except Exception:
            return []


def _detalle(st: Any, ctx: dict[str, Any], raw: pd.DataFrame | None, f: pd.Series) -> None:
    K = ctx["K"]
    cuenta = pr.calcular(pr.items_de(f["items"]), f["destinatario"])
    with st.container(border=True):
        quien = " · ".join(v for v in (f["paciente"], f["obra_social"]) if v)
        st.markdown(f"**{f['numero']}** · {quien} · {f['_estado']}" + (f" · {f['titulo']}" if f["titulo"] else ""))
        it = cuenta["items"]
        st.dataframe(pd.DataFrame({"Detalle": it["Detalle"], "Categoría": it["Categoría"], "Cant.": it["Cantidad"],
                                   "Precio": it["Precio"], "Importe": it["Importe"]}),
                     hide_index=True, use_container_width=True,
                     column_config={c: st.column_config.NumberColumn(c, format="localized") for c in ("Precio", "Importe")})
        tot = (f"Subtotal {pr.pesos(cuenta['subtotal'])} · IVA 21 % {pr.pesos(cuenta['iva'])} · "
               if cuenta["discrimina"] else "")
        st.markdown(f"{tot}**Total {pr.pesos(cuenta['total'])}**")
        if f["motivo_estado"]:
            st.caption(f"{f['estado']}: {f['motivo_estado']}")
        _boton_pdf(st, ctx, f, f["id"])
        b = st.columns(4)
        activo = f["estado"] != pr.ANULADO
        if activo and f["estado"] != pr.ACEPTADO and b[0].button("Aceptado", key=f"{K}_ok_{f['id']}",
                                                                 icon=":material/check_circle:", use_container_width=True):
            _estado(st, ctx, raw, f, pr.ACEPTADO)
        if activo and f["estado"] != pr.RECHAZADO and b[1].button("Rechazado", key=f"{K}_no_{f['id']}",
                                                                  icon=":material/cancel:", use_container_width=True):
            _estado(st, ctx, raw, f, pr.RECHAZADO)
        if activo and b[2].button("Editar", key=f"{K}_ed_{f['id']}", icon=":material/edit:", use_container_width=True):
            datos, items = pr.duplicar(raw, f["id"])
            datos["fecha"] = pr.fecha(f["fecha"]).date() if pd.notna(pr.fecha(f["fecha"])) else ctx["hoy"]
            _abrir_borrador(st, ctx, datos, items, id_=f["id"])
        if b[3].button("Duplicar", key=f"{K}_dup_{f['id']}", icon=":material/content_copy:", use_container_width=True):
            datos, items = pr.duplicar(raw, f["id"])
            datos["fecha"] = ctx["hoy"]
            _abrir_borrador(st, ctx, datos, items)
        if activo:
            with st.expander("Anular o volver a pendiente"):
                motivo = st.text_input("Motivo", key=f"{K}_mot_{f['id']}")
                a1, a2 = st.columns(2)
                if a1.button("Anular", key=f"{K}_an_{f['id']}", icon=":material/block:", use_container_width=True):
                    _estado(st, ctx, raw, f, pr.ANULADO, motivo)
                if f["estado"] != pr.PENDIENTE and a2.button("Volver a pendiente", key=f"{K}_pe_{f['id']}",
                                                             use_container_width=True):
                    _estado(st, ctx, raw, f, pr.PENDIENTE, motivo)


def _estado(st: Any, ctx: dict[str, Any], raw: pd.DataFrame | None, f: pd.Series, estado: str, motivo: str = "") -> None:
    x, err = pr.cambiar_estado(raw, f["id"], estado, usuario=ctx["usuario"], motivo=motivo)
    if err:
        st.error(err)
        return
    st.session_state[f"{ctx['K']}_ultimo"] = f["id"]
    _guardar(st, ctx, ctx["cfg"]["tabla"], x, f"Presupuesto {f['numero']}: {estado.lower()}.")


# ---------------------------------------------------------------------------
# Armar (nuevo o editar)
# ---------------------------------------------------------------------------
def _abrir_borrador(st: Any, ctx: dict[str, Any], datos: dict[str, Any], items: pd.DataFrame, id_: str = "") -> None:
    K = ctx["K"]
    _nueva_apertura(st, K)
    st.session_state[f"{K}_borrador"] = {"id": id_, "datos": datos, "items": pr.limpiar_items(items),
                                         "destinatario": datos.get("destinatario", pr.PARTICULAR)}
    st.session_state[f"{K}_ir"] = "Editar" if id_ else "Nuevo"
    st.rerun()


def _nueva_apertura(st: Any, K: str) -> None:
    """Formulario en blanco (o con otro presupuesto): campos nuevos y tabla nueva."""
    st.session_state[f"{K}_ap"] = st.session_state.get(f"{K}_ap", 0) + 1
    st.session_state[f"{K}_bv"] = st.session_state.get(f"{K}_bv", 0) + 1


def _armar(st: Any, ctx: dict[str, Any], raw: pd.DataFrame | None) -> None:
    K, cfg, hoy = ctx["K"], ctx["cfg"], ctx["hoy"]
    b = st.session_state.get(f"{K}_borrador") or {"id": "", "datos": {}, "items": pr.items_vacios(),
                                                   "destinatario": pr.PARTICULAR}
    v = st.session_state.get(f"{K}_bv", 0)  # cambia al agregar renglones: tabla nueva con lo agregado
    ap = st.session_state.get(f"{K}_ap", 0)  # cambia al abrir otro presupuesto: campos nuevos
    dat = b["datos"]
    if b["id"]:
        num = pr.normalizar(raw).set_index("id")["numero"].get(b["id"], "")
        st.markdown(f"**Editando {num}**")
    dest = st.segmented_control("Para", pr.DESTINATARIOS, default=dat.get("destinatario", pr.PARTICULAR),
                                key=f"{K}_dest_{ap}", label_visibility="collapsed") or pr.PARTICULAR
    c1, c2, c3 = st.columns([1.6, 1, 1.4])
    paciente = c1.text_input("Paciente", value=dat.get("paciente", ""), key=f"{K}_pac_{ap}", placeholder="APELLIDO NOMBRE")
    dni = c2.text_input("DNI", value=dat.get("dni", ""), key=f"{K}_dni_{ap}")
    obra = c3.text_input("Obra social", value=dat.get("obra_social", ""), key=f"{K}_os_{ap}")
    c4, c5, c6 = st.columns([2, 1, 1])
    titulo = c4.text_input("Concepto", value=dat.get("titulo", ""), key=f"{K}_tit_{ap}",
                           placeholder="FIV con ICSI…" if ctx["empresa"] == "VMR" else "Histeroscopía quirúrgica…")
    fecha_ = c5.date_input("Fecha", value=dat.get("fecha") or hoy, format="DD/MM/YYYY", key=f"{K}_fec_{ap}")
    vig = c6.number_input("Válido (días)", min_value=1, max_value=365, step=1,
                          value=int(dat.get("vigencia_dias") or pr.VIGENCIA_DIAS), key=f"{K}_vig_{ap}")
    datos = {"destinatario": dest, "paciente": paciente, "dni": dni, "obra_social": obra, "titulo": titulo,
             "fecha": fecha_, "vigencia_dias": vig, "observaciones": dat.get("observaciones", "")}

    precios = pr.normalizar_precios(_leer(ctx["leer"], cfg["precios"]))
    precios = precios[precios["activo"].map(pr._si)]
    a1, a2 = st.columns([3, 1])
    etiquetas = {r["id"]: f"{r['categoria'] or 'Otro'} · {r['item']} · {pr.pesos(pr.precio_de(r, dest)[0])}"
                 for r in precios.to_dict("records")}
    elegidos = a1.multiselect("Agregar de la lista de precios", list(etiquetas), format_func=etiquetas.get,
                              key=f"{K}_lp_{v}", placeholder="Agregar de la lista de precios", label_visibility="collapsed")
    agregar = pr.items_vacios()
    if a2.button("Agregar", key=f"{K}_lp_ok_{v}", icon=":material/add:", use_container_width=True, disabled=not elegidos):
        agregar = pr.renglones_de_lista(precios, elegidos, dest)
    if cfg["medicamentos"]:
        from vitae.modulos import medicamentos as md

        cat = md.normalizar_catalogo(_leer(ctx["leer"], md.TABLA_CATALOGO))
        cat = cat[(cat["activo"].str.upper() != "NO") & (cat["precio_venta"].map(md.numero) > 0)]
        et_m = {r["id"]: f"{r['nombre']} · {pr.pesos(md.numero(r['precio_venta']))}" for r in cat.to_dict("records")}
        m1, m2 = st.columns([3, 1])
        meds = m1.multiselect("Agregar medicamentos", sorted(et_m, key=lambda i: et_m[i]), format_func=et_m.get,
                              key=f"{K}_md_{v}", placeholder="Agregar medicamentos (precio de venta)",
                              label_visibility="collapsed")
        if m2.button("Agregar", key=f"{K}_md_ok_{v}", icon=":material/vaccines:", use_container_width=True,
                     disabled=not meds):
            agregar = pd.concat([agregar, pr.renglones_medicamentos(cat, meds)], ignore_index=True)

    cc = st.column_config
    columnas = {"Categoría": cc.SelectboxColumn("Categoría", options=cfg["categorias"]),
                "Detalle": cc.TextColumn("Detalle", required=True),
                "Cantidad": cc.NumberColumn("Cant.", min_value=0.0, step=1.0, format="%g"),
                "Precio": cc.NumberColumn("Precio" + (" (sin IVA)" if dest == pr.PARTICULAR else ""), min_value=0.0,
                                          step=1000.0, format="localized"),
                "IVA": cc.CheckboxColumn("Lleva IVA")}
    base = b["items"]
    ed = st.data_editor(base, key=f"{K}_it_{v}", num_rows="dynamic", hide_index=True, use_container_width=True,
                        column_config=columnas,
                        column_order=["Categoría", "Detalle", "Cantidad", "Precio"] + (["IVA"] if dest == pr.PARTICULAR else []))
    actual = pr.limpiar_items(ed)
    if len(agregar) or dest != b["destinatario"]:
        nuevo = pr.con_destinatario(actual, b["destinatario"], dest, precios)
        nuevo = pd.concat([nuevo, agregar], ignore_index=True) if len(agregar) else nuevo
        st.session_state[f"{K}_borrador"] = {"id": b["id"], "datos": dat, "items": pr.limpiar_items(nuevo),
                                             "destinatario": dest}
        st.session_state[f"{K}_bv"] = v + 1
        st.rerun()
    obs = st.text_area("Observaciones", value=dat.get("observaciones", ""), key=f"{K}_obs_{ap}", height=80)
    datos["observaciones"] = obs
    cuenta = pr.calcular(actual, dest)
    if cuenta["discrimina"]:
        st.markdown(f"Subtotal {pr.pesos(cuenta['subtotal'])} · IVA 21 % {pr.pesos(cuenta['iva'])} · "
                    f"**Total {pr.pesos(cuenta['total'])}**")
    else:
        st.markdown(f"**Total {pr.pesos(cuenta['total'])}**")
    g1, g2 = st.columns([3, 1])
    if g1.button("Guardar presupuesto", key=f"{K}_guardar_{v}", type="primary", icon=":material/save:",
                 use_container_width=True):
        if b["id"]:
            x, err = pr.editar(raw, b["id"], datos, actual, usuario=ctx["usuario"])
            id_ = b["id"]
        else:
            x, id_, err = pr.alta(raw, ctx["empresa"], datos, actual, usuario=ctx["usuario"])
        if err:
            st.error(err)
            return
        num = x.set_index("id").at[id_, "numero"]
        st.session_state.pop(f"{K}_borrador", None)
        _nueva_apertura(st, K)
        st.session_state[f"{K}_ultimo"] = id_
        _guardar(st, ctx, cfg["tabla"], x, f"Presupuesto {num} guardado.", ir="Presupuestos")
    if g2.button("Descartar", key=f"{K}_desc_{v}", use_container_width=True):
        st.session_state.pop(f"{K}_borrador", None)
        _nueva_apertura(st, K)
        st.session_state[f"{K}_ir"] = "Presupuestos"
        st.rerun()


# ---------------------------------------------------------------------------
# Lista de precios
# ---------------------------------------------------------------------------
def _precios(st: Any, ctx: dict[str, Any]) -> None:
    K, cfg = ctx["K"], ctx["cfg"]
    raw = _leer(ctx["leer"], cfg["precios"])
    t = pr.tabla_precios(raw)
    cc = st.column_config
    dinero = {c: cc.NumberColumn(c, min_value=0.0, step=1000.0, format="localized")
              for c in ("Particular (sin IVA)", "Obra social (IVA incluido)")}
    if not ctx["es_admin"]:
        vista = t[t["Activo"]].drop(columns=["_id", "Activo"])
        if vista.empty:
            st.info("Todavía no hay lista de precios.")
            return
        st.dataframe(vista, hide_index=True, use_container_width=True, column_config=dinero)
        return
    v = st.session_state.get(f"{K}_pv", 0)
    ed = st.data_editor(t, key=f"{K}_precios_{v}", num_rows="dynamic", hide_index=True, use_container_width=True,
                        column_order=["Categoría", "Ítem", "Particular (sin IVA)", "Obra social (IVA incluido)",
                                      "Lleva IVA", "Activo"],
                        column_config={"Categoría": cc.SelectboxColumn("Categoría", options=cfg["categorias"]),
                                       "Ítem": cc.TextColumn("Ítem", required=True), **dinero,
                                       "Lleva IVA": cc.CheckboxColumn("Lleva IVA", default=True),
                                       "Activo": cc.CheckboxColumn("Activo", default=True)})
    if st.button("Guardar lista de precios", key=f"{K}_precios_ok_{v}", type="primary", icon=":material/save:"):
        nuevo, err = pr.aplicar_precios(raw, ed, usuario=ctx["usuario"])
        if err:
            st.error(err)
            return
        st.session_state[f"{K}_pv"] = v + 1
        _guardar(st, ctx, cfg["precios"], nuevo, "Lista de precios guardada.")
