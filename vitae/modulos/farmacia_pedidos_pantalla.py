"""Pantallas de Farmacia → Cotizaciones y Pedidos (la lógica y los documentos están en ``farmacia_pedidos``)."""
from __future__ import annotations

from datetime import date
from typing import Any, Callable

import pandas as pd

from vitae.modulos import farmacia_pedidos as fp

NUEVO, LISTADO, PROVEEDORES = "Nuevo", "Listado", "Proveedores"
_TITULO = {fp.COTIZACION: ("Nueva cotización", "Cotizaciones enviadas"), fp.PEDIDO: ("Nuevo pedido", "Pedidos hechos")}


def _ahora() -> str:
    try:
        from vitae.core import fecha as _fx

        return _fx.sello()
    except Exception:  # pragma: no cover
        return pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")


def _leer(leer: Callable[[str], Any], tabla: str) -> pd.DataFrame:
    try:
        x = leer(tabla)
        return x if isinstance(x, pd.DataFrame) else pd.DataFrame()
    except Exception:
        return pd.DataFrame()


def _es_control(exc: Exception) -> bool:
    return type(exc).__name__ in {"RerunException", "StopException", "Stop"}


def render(st: Any, *, tipo: str, stock: pd.DataFrame | None, leer: Callable[[str], Any],
           guardar: Callable[[str, pd.DataFrame], Any], usuario: str = "", logo: Any = None,
           error: Callable[[str, Exception], None] | None = None) -> None:
    k = f"fp_{'cot' if tipo == fp.COTIZACION else 'ped'}_"
    nuevo_t, listado_t = _TITULO[tipo]
    vista = st.segmented_control("Vista", [nuevo_t, listado_t, PROVEEDORES], default=nuevo_t, key=f"{k}vista",
                                 label_visibility="collapsed") or nuevo_t

    def _error(msg: str, exc: Exception) -> None:
        if error:
            error(msg, exc)
        else:
            st.error(f"{msg} ({exc})")

    raw = _leer(leer, fp.TABLA)
    contactos = _leer(leer, fp.TABLA_PROVEEDORES)
    dat = fp.datos(_leer(leer, fp.TABLA_DATOS))
    cat = fp.catalogo(stock)
    nombres = fp.proveedores(_leer(leer, fp.TABLA_PROVEEDORES_VM), contactos, None)
    ctx = dict(raw=raw, contactos=contactos, dat=dat, cat=cat, nombres=nombres, leer=leer, guardar=guardar,
               usuario=usuario, logo=logo, error=_error, k=k, tipo=tipo)
    if vista == PROVEEDORES:
        _proveedores(st, **ctx)
    elif vista == listado_t:
        _listado(st, **ctx)
    else:
        _nuevo(st, **ctx)


# ---------------------------------------------------------------------------
# Documento listo: vista previa y descargas
# ---------------------------------------------------------------------------
def _documento(st: Any, raw: pd.DataFrame, numero: str, *, contactos: pd.DataFrame, dat: dict[str, str], logo: Any,
               k: str, vista_previa: bool = True) -> None:
    cab, items = fp.documento(raw, numero)
    cto = fp.contacto(contactos, cab["proveedor"])
    kw = dict(contacto_prov=cto, datos_pie=dat, logo=logo)
    png = fp.imagen(cab, items, **kw)
    with st.container(border=True):
        st.markdown(f"**{cab['numero']}** · {cab['proveedor']} · {cab['estado']}")
        c1, c2, c3, c4 = st.columns(4)
        c1.download_button("PDF", data=fp.pdf(cab, items, **kw), file_name=fp.nombre_archivo(cab, "pdf"),
                           mime="application/pdf", icon=":material/picture_as_pdf:", key=f"{k}pdf_{numero}",
                           use_container_width=True, on_click="ignore")
        c2.download_button("Imagen", data=png, file_name=fp.nombre_archivo(cab, "png"), mime="image/png",
                           icon=":material/image:", key=f"{k}png_{numero}", use_container_width=True, on_click="ignore")
        wa = fp.link_whatsapp(cto.get("telefono"), fp.mensaje(cab))
        ml = fp.link_mail(cto.get("mail"), cab)
        if wa:
            c3.link_button("WhatsApp", wa, icon=":material/chat:", use_container_width=True)
        if ml:
            c4.link_button("Mail", ml, icon=":material/mail:", use_container_width=True)
        if vista_previa:
            with st.expander("Vista previa", icon=":material/visibility:"):
                st.image(png, use_container_width=True)


# ---------------------------------------------------------------------------
# Nuevo
# ---------------------------------------------------------------------------
def _nuevo(st: Any, *, raw, contactos, dat, cat, nombres, guardar, usuario, logo, error, k, tipo, **_) -> None:
    hechos = st.session_state.get(f"{k}hechos") or []
    if hechos:
        st.success("Listo: " + ", ".join(hechos), icon=":material/check_circle:")
        for n in hechos:
            if n in set(fp.normalizar(raw)["numero"]):
                _documento(st, raw, n, contactos=contactos, dat=dat, logo=logo, k=k, vista_previa=len(hechos) == 1)
        if st.button("Hacer otro", icon=":material/add:", key=f"{k}otro"):
            st.session_state[f"{k}hechos"] = []
            st.rerun()
        return
    ver = int(st.session_state.get(f"{k}ver", 0))
    c1, c2, c3 = st.columns([2, 1, 1])
    if tipo == fp.COTIZACION:
        provs = c1.multiselect("Proveedores", nombres, key=f"{k}provs_{ver}", accept_new_options=True,
                               placeholder="Elegí uno o varios")
        entrega = None
    else:
        p = c1.selectbox("Proveedor", nombres, index=None, key=f"{k}prov_{ver}", accept_new_options=True,
                         placeholder="Elegí el proveedor")
        provs = [p] if p else []
        entrega = c3.date_input("Entregar antes del", value=None, format="DD/MM/YYYY", key=f"{k}entrega_{ver}")
    fecha_ = c2.date_input("Fecha", value=date.today(), format="DD/MM/YYYY", key=f"{k}fecha_{ver}")
    provs = [fp.nombre_proveedor(p) for p in provs if fp.nombre_proveedor(p)]
    for p in provs:
        cto = fp.contacto(contactos, p)
        datos_c = " · ".join(x for x in (cto.get("contacto"), cto.get("telefono"), cto.get("mail")) if x)
        if datos_c:
            st.caption(f"{p}: {datos_c}")

    t1, t2 = st.columns(2)
    faltantes = t1.toggle("Completar con lo que falta para el mínimo", key=f"{k}faltan_{ver}")
    de_prov = cat[cat["proveedor"].isin(provs)] if provs else cat.iloc[0:0]
    solo = t2.toggle("Sólo artículos de este proveedor", key=f"{k}solo_{ver}", disabled=de_prov.empty) and not de_prov.empty
    base = de_prov if solo else cat
    clave_ed = f"{ver}_{int(faltantes)}_{int(solo)}_{'-'.join(provs) if solo else ''}"

    elegidos: list[dict[str, Any]] = []
    for grupo in fp.GRUPOS:
        g = base[base["grupo"] == grupo]
        st.markdown(f"**{grupo}**")
        if g.empty:
            st.caption("Sin artículos en el catálogo.")
            continue
        tabla = pd.DataFrame({"Artículo": g["articulo"].values, "Presentación": g["presentacion"].values,
                              "Stock": g["stock"].values, "Mínimo": g["minimo"].values,
                              "Cantidad": (g["falta"].where(g["falta"] > 0) if faltantes
                                           else pd.Series([None] * len(g), dtype=float)).values,
                              "Nota": [""] * len(g)})
        ed = st.data_editor(
            tabla, key=f"{k}ed_{grupo}_{clave_ed}", hide_index=True, use_container_width=True,
            height=min(38 + 35 * len(tabla), 420),
            disabled=["Artículo", "Presentación", "Stock", "Mínimo"],
            column_config={"Stock": st.column_config.NumberColumn("Stock", format="%g", width="small"),
                           "Mínimo": st.column_config.NumberColumn("Mínimo", format="%g", width="small"),
                           "Cantidad": st.column_config.NumberColumn("Cantidad", min_value=0.0, step=1.0, format="%g"),
                           "Nota": st.column_config.TextColumn("Nota")})
        for (_, r), e in zip(g.iterrows(), ed.to_dict("records")):
            elegidos.append({"grupo": grupo, "id_articulo": r["id_articulo"], "articulo": r["articulo"],
                             "presentacion": r["presentacion"], "unidad": r["unidad"], "cantidad": e.get("Cantidad"),
                             "nota": e.get("Nota")})
    st.markdown("**Otros artículos**")
    otros = st.data_editor(
        pd.DataFrame({"Grupo": pd.Series(dtype=object), "Artículo": pd.Series(dtype=object),
                      "Presentación": pd.Series(dtype=object), "Cantidad": pd.Series(dtype=float),
                      "Unidad": pd.Series(dtype=object), "Nota": pd.Series(dtype=object)}),
        key=f"{k}otros_{ver}", hide_index=True, num_rows="dynamic", use_container_width=True,
        column_config={"Grupo": st.column_config.SelectboxColumn("Grupo", options=fp.GRUPOS, default=fp.DESCARTABLES,
                                                                 required=True),
                       "Cantidad": st.column_config.NumberColumn("Cantidad", min_value=0.0, step=1.0, format="%g")})
    for e in otros.to_dict("records"):
        elegidos.append({"grupo": e.get("Grupo"), "articulo": e.get("Artículo"), "presentacion": e.get("Presentación"),
                         "cantidad": e.get("Cantidad"), "unidad": e.get("Unidad"), "nota": e.get("Nota")})
    obs = st.text_area("Observaciones", key=f"{k}obs_{ver}", height=80)

    items = fp.renglones(elegidos)
    cuenta = {g: int((items["grupo"] == g).sum()) if len(items) else 0 for g in fp.GRUPOS}
    st.markdown(" · ".join(f"{g}: **{n}**" for g, n in cuenta.items()) + f" · Total: **{len(items)}**")
    listo = bool(provs) and len(items) > 0
    etiqueta = (("Generar cotizaciones" if len(provs) > 1 else "Generar cotización") if tipo == fp.COTIZACION
                else "Generar pedido")
    if st.button(etiqueta, type="primary", disabled=not listo, icon=":material/description:", key=f"{k}ok_{ver}"):
        nuevo, numeros = raw, []
        try:
            for p in provs:
                nuevo, num = fp.alta(nuevo, tipo=tipo, proveedor=p, items=items, fecha=fecha_, usuario=usuario,
                                     ahora=_ahora(), observaciones=obs, entrega=entrega or "")
                numeros.append(num)
            guardar(fp.TABLA, nuevo)
        except Exception as exc:
            if _es_control(exc):
                raise
            error("No se pudo guardar.", exc)
            return
        st.session_state[f"{k}hechos"] = numeros
        st.session_state[f"{k}ver"] = ver + 1
        st.rerun()


# ---------------------------------------------------------------------------
# Listado
# ---------------------------------------------------------------------------
def _listado(st: Any, *, raw, contactos, dat, nombres, guardar, usuario, logo, error, k, tipo, **_) -> None:
    docs = fp.documentos(raw, tipo)
    if docs.empty:
        st.info("Todavía no hay " + ("cotizaciones." if tipo == fp.COTIZACION else "pedidos."))
        return
    c1, c2 = st.columns([1, 1.4])
    estados = c1.pills("Estado", fp.ESTADOS[tipo], selection_mode="multi", key=f"{k}f_estado")
    buscar = c2.text_input("Buscar", key=f"{k}f_buscar", placeholder="Número o proveedor")
    if estados:
        docs = docs[docs["estado"].isin([estados] if isinstance(estados, str) else list(estados))]
    if buscar:
        b = buscar.strip().upper()
        docs = docs[docs["numero"].str.upper().str.contains(b, regex=False)
                    | docs["proveedor"].str.contains(b, regex=False)]
    vista = pd.DataFrame({"Número": docs["numero"], "Fecha": docs["fecha"].map(fp._fecha_ar),
                          "Proveedor": docs["proveedor"], "Estado": docs["estado"],
                          "Medicamentos": docs["medicamentos"], "Descartables": docs["descartables"],
                          "Suturas": docs["suturas"], "Origen": docs["origen"]})
    sel = st.dataframe(vista, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row",
                       key=f"{k}tabla", height=min(38 + 35 * len(vista), 420))
    filas = getattr(getattr(sel, "selection", None), "rows", None) or []
    if not filas:
        return
    numero = vista.iloc[filas[0]]["Número"]
    _documento(st, raw, numero, contactos=contactos, dat=dat, logo=logo, k=k)
    cab, items = fp.documento(raw, numero)
    a1, a2 = st.columns([1.4, 1])
    estado = a1.segmented_control("Estado", fp.ESTADOS[tipo], default=cab["estado"], key=f"{k}estado_{numero}")
    if estado and estado != cab["estado"] and a2.button("Guardar estado", key=f"{k}estado_ok_{numero}",
                                                        icon=":material/save:"):
        try:
            guardar(fp.TABLA, fp.cambiar_estado(raw, numero, estado, usuario=usuario, ahora=_ahora()))
        except Exception as exc:
            if _es_control(exc):
                raise
            error("No se pudo guardar.", exc)
            return
        st.toast(f"{numero}: {estado}.", icon=":material/check_circle:")
        st.rerun()
    if tipo == fp.COTIZACION and cab["estado"] in {"Enviada", "Respondida"}:
        with st.expander("Pasar a pedido", icon=":material/local_shipping:"):
            b1, b2 = st.columns([2, 1])
            opciones = sorted(set(nombres) | {cab["proveedor"]})
            prov = b1.selectbox("Proveedor", opciones, index=opciones.index(cab["proveedor"]), key=f"{k}pp_prov_{numero}")
            fecha_p = b2.date_input("Fecha", value=date.today(), format="DD/MM/YYYY", key=f"{k}pp_fecha_{numero}")
            ed = st.data_editor(pd.DataFrame({"Grupo": items["grupo"], "Artículo": items["articulo"],
                                              "Presentación": items["presentacion"], "Cantidad": items["cantidad"],
                                              "Unidad": items["unidad"], "Nota": items["nota"]}),
                                key=f"{k}pp_ed_{numero}", hide_index=True, use_container_width=True,
                                disabled=["Grupo", "Artículo", "Presentación", "Unidad"],
                                column_config={"Cantidad": st.column_config.NumberColumn("Cantidad", min_value=0.0,
                                                                                         step=1.0, format="%g")})
            ajustados = fp.renglones([{"grupo": e["Grupo"], "id_articulo": i, "articulo": e["Artículo"],
                                       "presentacion": e["Presentación"], "cantidad": e["Cantidad"],
                                       "unidad": e["Unidad"], "nota": e["Nota"]}
                                      for e, i in zip(ed.to_dict("records"), items["id_articulo"])])
            if st.button("Generar pedido", type="primary", icon=":material/local_shipping:", key=f"{k}pp_ok_{numero}",
                         disabled=ajustados.empty):
                try:
                    nuevo, num = fp.pasar_a_pedido(raw, numero, fecha=fecha_p, usuario=usuario, ahora=_ahora(),
                                                   proveedor=prov, items=ajustados)
                    guardar(fp.TABLA, nuevo)
                except Exception as exc:
                    if _es_control(exc):
                        raise
                    error("No se pudo guardar.", exc)
                    return
                st.session_state["fp_ped_hechos"] = [num]
                st.toast(f"Pedido {num} generado: está en Pedidos.", icon=":material/check_circle:")
                st.rerun()


# ---------------------------------------------------------------------------
# Proveedores (contacto) y datos del pie
# ---------------------------------------------------------------------------
def _proveedores(st: Any, *, contactos, dat, nombres, guardar, usuario, error, k, **_) -> None:
    c = fp.normalizar_proveedores(contactos).set_index("proveedor")
    filas = [{"Proveedor": n, "Contacto": c.at[n, "contacto"] if n in c.index else "",
              "Teléfono": c.at[n, "telefono"] if n in c.index else "", "Mail": c.at[n, "mail"] if n in c.index else "",
              "Nota": c.at[n, "nota"] if n in c.index else ""} for n in nombres]
    base = pd.DataFrame(filas, columns=["Proveedor", "Contacto", "Teléfono", "Mail", "Nota"]).astype(object)
    ver = int(st.session_state.get(f"{k}prov_ver", 0))
    ed = st.data_editor(base, key=f"{k}contactos_{ver}", hide_index=True, num_rows="dynamic", use_container_width=True,
                        column_config={"Proveedor": st.column_config.TextColumn("Proveedor", required=True),
                                       "Teléfono": st.column_config.TextColumn("Teléfono (WhatsApp)")})
    if st.button("Guardar proveedores", type="primary", icon=":material/save:", key=f"{k}contactos_ok_{ver}"):
        nuevo, err = fp.aplicar_contactos(contactos, ed, usuario=usuario, ahora=_ahora())
        if err:
            st.error(err)
            return
        try:
            guardar(fp.TABLA_PROVEEDORES, nuevo)
        except Exception as exc:
            if _es_control(exc):
                raise
            error("No se pudieron guardar los proveedores.", exc)
            return
        st.session_state[f"{k}prov_ver"] = ver + 1
        st.toast("Proveedores guardados.", icon=":material/check_circle:")
        st.rerun()

    with st.expander("Datos al pie de los documentos", icon=":material/badge:"):
        valores = {}
        cols = st.columns(2)
        for i, (clave, etiqueta) in enumerate(fp.DATOS.items()):
            valores[clave] = cols[i % 2].text_input(etiqueta, value=dat.get(clave, ""), key=f"{k}dato_{clave}_{ver}")
        if st.button("Guardar datos", icon=":material/save:", key=f"{k}datos_ok_{ver}"):
            try:
                guardar(fp.TABLA_DATOS, fp.tabla_datos(valores))
            except Exception as exc:
                if _es_control(exc):
                    raise
                error("No se pudieron guardar los datos.", exc)
                return
            st.session_state[f"{k}prov_ver"] = ver + 1
            st.toast("Datos guardados.", icon=":material/check_circle:")
            st.rerun()
