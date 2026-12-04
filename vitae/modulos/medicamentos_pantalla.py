"""Pantalla de Medicamentos Fertilidad (la lógica está en ``medicamentos.py``).

Administradores ven todo. paoa (y cualquiera que no sea administrador) ve todo menos costos, % y márgenes.
"""
from __future__ import annotations

import io
from datetime import date, timedelta
from typing import Any, Callable

import pandas as pd

from vitae.core import auditoria
from vitae.modulos import medicamentos as md

K = "medf"
_ICONO = {"Vencido": "🔴 Vencido", "Por vencer": "🟠 Por vencer", "Bajo mínimo": "🟡 Bajo mínimo",
          "Sin stock": "⚪ Sin stock", "OK": "🟢 OK"}


def _kpis(st: Any, items: list[tuple[str, str, str]]) -> None:
    try:
        from vitae.core.ui import tarjetas_kpi

        tarjetas_kpi([(a, b, c, "#8C2853") for a, b, c in items])
    except Exception:  # pragma: no cover
        for col, (a, b, c) in zip(st.columns(len(items)), items):
            col.metric(a, b, c)


def _f(v: Any) -> str:
    v = pd.to_datetime(v, errors="coerce")
    return v.strftime("%d/%m/%Y") if pd.notna(v) else ""


def _num_cfg(st: Any, cols: list[str]) -> dict[str, Any]:
    return {c: st.column_config.NumberColumn(c, format="localized") for c in cols}


def _negrita_precio(t: pd.DataFrame, col: str = "Precio de venta") -> Any:
    """El precio de venta en negrita (y con formato de pesos)."""
    try:
        return t.style.set_properties(subset=[col], **{"font-weight": "bold"}).format(
            {col: lambda v: "" if v is None or pd.isna(v) else md.pesos(float(v), 0)})
    except Exception:
        return t


def _excel(hojas: dict[str, pd.DataFrame]) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for n, df in hojas.items():
            df.to_excel(w, sheet_name=n[:31], index=False)
    return buf.getvalue()


HISTORIAL = "med_auditoria"
NOMBRES_HISTORIAL = {md.TABLA: "Movimientos", md.TABLA_CATALOGO: "Catálogo", md.TABLA_SOBRANTES: "Sobrantes"}


def _clave_sob(r: dict[str, Any]) -> str:
    return "|".join(str(r.get(c, "") or "").strip() for c in ("med_id", "lote", "vencimiento"))


def cambios(ctx: dict[str, Any], pestanas: dict[str, pd.DataFrame]) -> list[dict[str, str]]:
    """Filas de historial (quién, cuándo, antes y después) de las pestañas del módulo que se van a guardar."""
    reglas = {md.TABLA: ("id", lambda r: f"{r.get('tipo', '')} · {r.get('medicamento', '')} · lote {r.get('lote', '')}"),
              md.TABLA_CATALOGO: ("id", "nombre"),
              md.TABLA_SOBRANTES: (_clave_sob, lambda r: f"{r.get('med_id', '')} · lote {r.get('lote', '')}")}
    filas: list[dict[str, str]] = []
    for t, df in pestanas.items():
        if t not in reglas:
            continue
        clave, registro = reglas[t]
        try:
            filas += auditoria.diferencias(ctx["leer"](t), df, pestana=t, usuario=ctx.get("usuario", ""),
                                           clave=clave, registro=registro)
        except Exception as exc:  # el historial nunca frena el guardado
            print(f"[med_auditoria] {t}: {type(exc).__name__}")
    return filas


def _guardar(st: Any, ctx: dict[str, Any], pestanas: dict[str, pd.DataFrame], aviso: str) -> bool:
    """Las pestañas del módulo con los permisos del usuario; lo que toca otros módulos (caja, banco, cuenta
    corriente) lo hace la app."""
    from vitae.core import permisos

    propias = {md.TABLA, md.TABLA_CATALOGO, md.TABLA_PRECIOS, md.TABLA_SOBRANTES}
    historial = cambios(ctx, pestanas)
    try:
        for t, df in pestanas.items():
            if t in propias:
                continue
            with permisos.sistema():
                ctx["guardar"](t, df)
        for t, df in pestanas.items():
            if t in propias:
                ctx["guardar"](t, df)
    except Exception as exc:
        st.error(f"No se pudo guardar: {exc}" if isinstance(exc, PermissionError)
                 else f"No se pudo guardar ({type(exc).__name__}). Probá de nuevo.")
        return False
    ctx.get("anotar", auditoria.anotar)(HISTORIAL, historial)
    st.session_state[f"{K}_aviso"] = aviso
    st.rerun()
    return True


def _opciones(cat: pd.DataFrame) -> dict[str, str]:
    c = cat[cat["activo"].str.upper() != "NO"].sort_values("nombre")
    return dict(zip(c["nombre"], c["id"]))


# ---------------------------------------------------------------------------
# Secciones
# ---------------------------------------------------------------------------
def _stock(st: Any, ctx: dict[str, Any], d: pd.DataFrame, cat: pd.DataFrame, s: pd.DataFrame) -> None:
    hoy = ctx["hoy"]
    c1, c2 = st.columns([2, 1.4])
    with c1:
        g = st.segmented_control("Grupo", ["Todos", *md.GRUPOS], default="Todos", key=f"{K}_st_grupo",
                                 label_visibility="collapsed") or "Todos"
    buscar = c2.text_input("Buscar", key=f"{K}_st_buscar", placeholder="Medicamento o lote…", label_visibility="collapsed")
    x = s if g == "Todos" else s[s["Grupo"] == g]
    if buscar.strip():
        b = md._sin_acentos(buscar).lower()
        x = x[[b in md._sin_acentos(f"{m} {l}").lower() for m, l in zip(x["Medicamento"], x["Lotes"])]]
    if x.empty:
        st.info("No hay stock cargado. Cargá un ingreso o traé tu planilla en «Importar».")
    venta = dict(zip(cat["id"], cat["precio_venta"].map(md.numero)))
    for grupo in md.GRUPOS:
        y = x[x["Grupo"] == grupo]
        if y.empty:
            continue
        uc = ctx["controles"].get(grupo)
        st.markdown(f"**{grupo}** · {y['Vigentes'].sum():g} unidades vigentes"
                    + (f" · último control {uc:%d/%m/%Y}" if uc is not None and pd.notna(uc) else ""))
        tabla = pd.DataFrame({
            "Medicamento": y["Medicamento"], "Precio de venta": y["med_id"].map(lambda i: venta.get(i) or None),
            "Cantidad": y["Cantidad"], "Vence": y["Vence"].map(md._venc_txt),
            "Lotes": y["Lotes"], "Mínimo": y["Mínimo"].map(lambda v: f"{v:g}" if v else ""),
            "Estado": y["Estado"].map(lambda e: _ICONO.get(e, e)), "Observación": y["Observación"]})
        st.dataframe(_negrita_precio(tabla), hide_index=True, use_container_width=True)
    b1, b2 = st.columns(2)
    b1.download_button("PDF de stock para los médicos", data=md.pdf_stock(s, hoy=hoy, logo=ctx.get("logo")),
                       file_name=f"stock_medicamentos_{hoy:%Y-%m-%d}.pdf", mime="application/pdf",
                       icon=":material/picture_as_pdf:", key=f"{K}_pdf_stock", on_click="ignore", type="primary")
    lt = md.lotes(d)
    b2.download_button("Excel del stock por lote", key=f"{K}_xls_stock", icon=":material/download:", on_click="ignore",
                       data=_excel({"Stock": s.drop(columns=["med_id"]).assign(Vence=s["Vence"].map(md._venc_txt)),
                                    "Lotes": lt.drop(columns=["med_id", "venc_ts"])}),
                       file_name=f"stock_medicamentos_{hoy:%Y-%m-%d}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _entregar(st: Any, ctx: dict[str, Any], d: pd.DataFrame, cat: pd.DataFrame, mov: pd.DataFrame) -> None:
    hoy = ctx["hoy"]
    ultima = st.session_state.get(f"{K}_ultima")
    if ultima:
        sel = mov[(mov["entrega_id"] == ultima)]
        if len(sel):
            r0 = sel.iloc[0]
            a1, a2 = st.columns(2)
            a1.download_button(f"Remito N° {r0['remito'].zfill(5)} (PDF)", data=md.pdf_remito(sel, logo=ctx.get("logo")),
                               file_name=f"remito_{r0['remito'].zfill(5)}.pdf", mime="application/pdf",
                               icon=":material/picture_as_pdf:", key=f"{K}_rem_ult", on_click="ignore", type="primary")
            if r0["ref_cobro"] and r0["ref_cobro"] not in (md.TABLA_BANCO, md.REF_BANCO):
                _boton_recibo(st, ctx, r0["ref_cobro"], a2, f"{K}_rec_ult", r0["entrega_id"])
    modalidad = st.segmented_control("Modalidad", md.MODALIDADES, default=md.PARTICULAR, key=f"{K}_en_mod") or md.PARTICULAR
    c1, c2, c3 = st.columns([1.6, 1.2, 1])
    paciente = c1.text_input("Paciente", key=f"{K}_en_pac", placeholder="APELLIDO, NOMBRE")
    grupo = c2.selectbox("Sale de", md.GRUPOS, index=1 if modalidad == md.USO_INTERNO else 0, key=f"{K}_en_grupo_{modalidad}")
    fecha_ = c3.date_input("Fecha", value=hoy, format="DD/MM/YYYY", key=f"{K}_en_fecha")
    lt = md.lotes(d)
    con_stock = set(lt.loc[(lt["grupo"] == grupo) & ~(lt["venc_ts"] < pd.Timestamp(hoy)), "med_id"])
    ops = {n: i for n, i in _opciones(cat).items() if i in con_stock}
    if not ops:
        st.info(f"No hay medicamentos vigentes en {grupo}.")
        return
    base = pd.DataFrame({"Medicamento": pd.Series([None] * 4, dtype="object"), "Cantidad": pd.Series([None] * 4, dtype="float")})
    lineas = st.data_editor(base, num_rows="dynamic", hide_index=True, use_container_width=True, key=f"{K}_en_lin_{grupo}",
                            column_config={"Medicamento": st.column_config.SelectboxColumn("Medicamento", options=list(ops)),
                                           "Cantidad": st.column_config.NumberColumn("Cantidad", min_value=0, step=1)})
    pedidas = [(ops[m], float(q)) for m, q in zip(lineas["Medicamento"], lineas["Cantidad"])
               if isinstance(m, str) and m in ops and pd.notna(q) and float(q) > 0]
    cn = cat.set_index("id")
    prev, errores, total, plan = [], [], 0.0, []
    for mid, q in pedidas:
        partes, err = md.asignar_lotes(d, mid, grupo, q, hoy)
        if err:
            errores.append(f"{cn.at[mid, 'nombre']}: {err}")
            continue
        precio = md.numero(cn.at[mid, "precio_venta"])
        plan.append({"med_id": mid, "cantidad": q, "lotes": partes})
        for p in partes:
            imp = precio * p["cantidad"] if modalidad in (md.PARTICULAR, md.OSDE) else 0.0
            total += imp if modalidad == md.PARTICULAR else 0.0
            prev.append({"Medicamento": cn.at[mid, "nombre"], "Lote": p["lote"],
                         "Vence": md._venc_txt(pd.to_datetime(p["vencimiento"], errors="coerce")), "Cantidad": p["cantidad"],
                         "Precio": precio if modalidad == md.PARTICULAR else None,
                         "Importe": imp if modalidad == md.PARTICULAR else None})
    for e in errores:
        st.error(e)
    if prev:
        pv = pd.DataFrame(prev)
        if modalidad != md.PARTICULAR:
            pv = pv.drop(columns=["Precio", "Importe"])
        st.dataframe(pv, hide_index=True, use_container_width=True, column_config=_num_cfg(st, ["Precio", "Importe"]))
    forma, devolver, dolares, cot_v = "", None, 0.0, 0.0
    if modalidad == md.PARTICULAR:
        f1, f2 = st.columns([1.2, 1])
        forma = f1.radio("Pagó", md.FORMAS_COBRO, horizontal=True, key=f"{K}_en_forma",
                         format_func={md.EFECTIVO: "Efectivo $", md.EFECTIVO_USD: "Efectivo US$",
                                      md.MERCADO_PAGO: "Mercado Pago", md.BANCO: "Banco"}.get)
        f2.metric("Total", md.pesos(total))
        if forma == md.EFECTIVO_USD:
            from vitae.modulos import cotizacion as cz

            try:
                cot = cz.actual(ctx["leer"], ctx["guardar"])
            except Exception:
                cot = {"venta": None}
            cot_v = float(cot.get("venta") or 0.0)
            u1, u2 = st.columns([1, 1.2])
            sugerido = round(total / cot_v, 2) if cot_v and total else 0.0
            dolares = u1.number_input("Dólares recibidos", min_value=0.0, step=1.0, value=sugerido,
                                      key=f"{K}_en_usd_{round(total, 2)}_{cot_v}", format="%.2f")
            u2.markdown(f"Dólar blue Salta (venta): **{md.pesos(cot_v)}**" if cot_v else "Sin cotización del dólar.")
    elif modalidad == md.PRESTAMO:
        devolver = st.date_input("Devolver antes del", value=fecha_ + timedelta(days=md.DIAS_PRESTAMO), format="DD/MM/YYYY",
                                 key=f"{K}_en_dev")
    obs = st.text_input("Observaciones", key=f"{K}_en_obs")
    if st.button("Registrar entrega", type="primary", icon=":material/outbox:", key=f"{K}_en_ok",
                 disabled=not plan or bool(errores)):
        m2, res, err = md.registrar_entrega(mov, cat, fecha_=fecha_, paciente=paciente, modalidad=modalidad, grupo=grupo,
                                            lineas=plan, usuario=ctx["usuario"], forma_cobro=forma, devolver_antes=devolver,
                                            observaciones=obs, hoy=hoy)
        if err:
            st.error(err)
            return
        pest: dict[str, pd.DataFrame] = {}
        if modalidad == md.PARTICULAR and res["total"] > 0:
            from vitae.modulos import caja_administracion as ca

            m2, extra, _, err = md.registrar_cobro(m2, res["entrega_id"], forma=forma, caja=ctx["leer"](ca.TABLA),
                                                   caja_hist=ctx["leer"](ca.TABLA_HISTORIAL),
                                                   banco=ctx["leer"](md.TABLA_BANCO), usuario=ctx["usuario"],
                                                   caja_vmr=ctx["leer"](md.TABLA_CAJA_VMR), dolares=dolares,
                                                   cotizacion=cot_v)
            if err:
                st.error(err)
                return
            pest.update(extra)
        pest[md.TABLA] = m2
        st.session_state[f"{K}_ultima"] = res["entrega_id"]
        _guardar(st, ctx, pest, f"Entrega registrada · remito N° {res['remito'].zfill(5)}"
                 + (f" · {md.pesos(res['total'])}" if res["total"] else "")
                 + (f" · devolver antes del {_f(res['devolver_antes'])}" if res["devolver_antes"] else ""))
    _historial_entregas(st, ctx, d, mov)


def _boton_recibo(st: Any, ctx: dict[str, Any], caja_id: str, donde: Any, key: str, entrega_id: str = "") -> None:
    if caja_id == md.TABLA_CAJA_VMR:  # cobros en efectivo desde dic-2026: recibo de Caja VMR
        try:
            from vitae.modulos import caja as cj
            from vitae.modulos import recibos as rc

            raw = ctx["leer"](md.TABLA_CAJA_VMR)
            pos = md.cobro_en_caja_vmr(raw, entrega_id)
            if pos is not None:
                datos = rc.datos_recibo(cj.preparar(raw.iloc[[pos]]).iloc[0], tabla=md.TABLA_CAJA_VMR, fila=pos)
                donde.download_button(f"Recibo N° {datos['numero']} (PDF)", data=rc.pdf_recibo(datos, ctx.get("logo")),
                                      file_name=f"recibo_{datos['numero']}.pdf", mime="application/pdf", key=key,
                                      icon=":material/receipt:", on_click="ignore")
        except Exception:
            pass
        return
    try:
        from vitae.modulos import caja_administracion as ca
        from vitae.modulos import recibos as rc

        c = ca.normalizar(ctx["leer"](ca.TABLA))
        f = c[c["id"] == caja_id]
        if len(f):
            datos = ca.datos_recibo(f.iloc[0])
            donde.download_button(f"Recibo N° {datos['numero']} (PDF)", data=rc.pdf_recibo(datos, ctx.get("logo")),
                                  file_name=f"recibo_{datos['numero']}.pdf", mime="application/pdf", key=key,
                                  icon=":material/receipt:", on_click="ignore")
    except Exception:
        pass


def _historial_entregas(st: Any, ctx: dict[str, Any], d: pd.DataFrame, mov: pd.DataFrame) -> None:
    x = d[d["tipo"].isin([md.ENTREGA, md.PRESTAMO]) & ~d["_historico"]]
    if x.empty:
        return
    g = x.groupby("entrega_id").agg(Fecha=("_fecha", "first"), Remito=("remito", "first"), Paciente=("paciente", "first"),
                                    Modalidad=("modalidad", "first"), Unidades=("_cant", lambda s: -s.sum()),
                                    Total=("_importe", "sum"), Cobro=("forma_cobro", "first"), Estado=("estado", "first"))
    g = g.sort_values(["Fecha", "Remito"], ascending=False)
    with st.expander(f"Entregas registradas ({len(g)})"):
        buscar = st.text_input("Buscar paciente", key=f"{K}_hi_buscar")
        v = g if not buscar.strip() else g[g["Paciente"].str.contains(buscar.strip().upper(), na=False, regex=False)]
        st.dataframe(v.reset_index(drop=True).assign(Fecha=v["Fecha"].dt.strftime("%d/%m/%Y").values),
                     hide_index=True, use_container_width=True, column_config=_num_cfg(st, ["Total"]))
        activos = v[v["Estado"] != md.ANULADO]
        if activos.empty:
            return
        eid = st.selectbox("Entrega", list(activos.index), key=f"{K}_hi_sel",
                           format_func=lambda i: f"N° {activos.at[i, 'Remito'].zfill(5)} · {activos.at[i, 'Paciente']} · "
                                                 f"{activos.at[i, 'Fecha']:%d/%m/%Y} · {activos.at[i, 'Modalidad']}")
        sel = mov[mov["entrega_id"] == eid]
        h1, h2 = st.columns(2)
        h1.download_button("Remito (PDF)", data=md.pdf_remito(sel, logo=ctx.get("logo")), key=f"{K}_hi_rem",
                           file_name=f"remito_{sel.iloc[0]['remito'].zfill(5)}.pdf", mime="application/pdf",
                           icon=":material/picture_as_pdf:", on_click="ignore")
        if sel.iloc[0]["ref_cobro"] and sel.iloc[0]["ref_cobro"] not in (md.TABLA_BANCO, md.REF_BANCO):
            _boton_recibo(st, ctx, sel.iloc[0]["ref_cobro"], h2, f"{K}_hi_rec", eid)
        motivo = st.text_input("Motivo para anular", key=f"{K}_hi_mot")
        if st.button("Anular entrega", icon=":material/undo:", key=f"{K}_hi_anular"):
            from vitae.modulos import caja_administracion as ca

            m2, extra, err = md.anular_entrega(mov, eid, motivo, usuario=ctx["usuario"], caja=ctx["leer"](ca.TABLA),
                                               caja_hist=ctx["leer"](ca.TABLA_HISTORIAL), banco=ctx["leer"](md.TABLA_BANCO),
                                               caja_vmr=ctx["leer"](md.TABLA_CAJA_VMR))
            if err:
                st.error(err)
            else:
                _guardar(st, ctx, {**extra, md.TABLA: m2}, "Entrega anulada: la medicación volvió al stock.")


def _prestamos(st: Any, ctx: dict[str, Any], d: pd.DataFrame, cat: pd.DataFrame, mov: pd.DataFrame) -> None:
    pr = md.prestamos(d, ctx["hoy"], cat)
    abiertos = pr[pr["Abierto"]] if len(pr) else pr
    if abiertos.empty:
        st.success("No hay préstamos pendientes de devolución.")
    else:
        atr = abiertos[abiertos["Días de atraso"] > 0]
        if len(atr):
            st.error(f"{len(atr)} préstamo(s) sin devolver con la fecha vencida.", icon=":material/assignment_late:")
        val = float(abiertos["Valor que falta"].sum())
        _kpis(st, [("Valor prestado sin devolver", md.pesos(val, 0), f"{abiertos['Paciente'].nunique()} paciente(s)")])
        cols_val = ["Precio unitario", "Valor que falta"]
        st.dataframe(pd.DataFrame({
            "Paciente": abiertos["Paciente"], "Medicamento": abiertos["Medicamento"], "Prestado": abiertos["Prestado"],
            "Devuelto": abiertos["Devuelto"], "Falta": abiertos["Falta"],
            "Precio unitario": abiertos["Precio"].where(abiertos["Precio"] > 0),
            "Valor que falta": abiertos["Valor que falta"].where(abiertos["Precio"] > 0),
            "Fecha": abiertos["Fecha"].dt.strftime("%d/%m/%Y"),
            "Devolver antes": abiertos["Devolver antes"].dt.strftime("%d/%m/%Y"),
            "Atraso": abiertos["Días de atraso"].map(lambda n: f"🔴 {n} días" if n else "")}),
            hide_index=True, use_container_width=True, column_config=_num_cfg(st, cols_val))
        st.markdown("**Registrar devolución**")
        claves = [f"{r.entrega_id}|{r.med_id}" for r in abiertos.itertuples()]
        idx = {f"{r.entrega_id}|{r.med_id}": r for r in abiertos.itertuples()}
        valor = {f"{e}|{m}": v for e, m, v in zip(abiertos["entrega_id"], abiertos["med_id"], abiertos["Valor que falta"])}
        k = st.selectbox("Préstamo", claves, key=f"{K}_pr_sel",
                         format_func=lambda c: f"{idx[c].Paciente} · {idx[c].Medicamento} · falta {idx[c].Falta:g}"
                         + (f" · {md.pesos(valor[c], 0)}" if valor[c] else ""))
        r = idx[k]
        c1, c2, c3, c4 = st.columns(4)
        q = c1.number_input("Cantidad", min_value=1.0, max_value=float(r.Falta), value=float(r.Falta), step=1.0,
                            key=f"{K}_pr_q_{k}")
        lote = c2.text_input("Lote", key=f"{K}_pr_lote_{k}")
        venc = c3.text_input("Vencimiento", key=f"{K}_pr_venc_{k}", placeholder="mm-aa")
        fe = c4.date_input("Fecha", value=ctx["hoy"], format="DD/MM/YYYY", key=f"{K}_pr_fecha")
        if st.button("Registrar devolución", type="primary", icon=":material/assignment_return:", key=f"{K}_pr_ok"):
            m2, err = md.registrar_devolucion(mov, cat, entrega_id=r.entrega_id, med_id=r.med_id, cantidad=q, lote=lote,
                                              vencimiento_=venc, fecha_=fe, usuario=ctx["usuario"])
            if err:
                st.error(err)
            else:
                _guardar(st, ctx, {md.TABLA: m2}, f"Devolución registrada: {r.Medicamento} x{q:g} volvió al stock.")
    cerrados = pr[~pr["Abierto"]] if len(pr) else pr
    if len(cerrados):
        with st.expander(f"Préstamos devueltos ({len(cerrados)})"):
            st.dataframe(cerrados[["Paciente", "Medicamento", "Prestado", "Devuelto"]].assign(
                **{"Valor prestado": cerrados["Valor prestado"].where(cerrados["Precio"] > 0)},
                Fecha=cerrados["Fecha"].dt.strftime("%d/%m/%Y")), hide_index=True, use_container_width=True,
                column_config=_num_cfg(st, ["Valor prestado"]))


def _ingresos(st: Any, ctx: dict[str, Any], d: pd.DataFrame, cat: pd.DataFrame, mov: pd.DataFrame) -> None:
    from vitae.modulos import cuenta_corriente as cc

    ve = ctx["ve_costos"]
    hoy = ctx["hoy"]
    raw_cc = ctx["leer"](md.TABLA_CC)
    provs = sorted({p for p in cc.normalizar(raw_cc)["proveedor"] if p} | {p for p in cat["proveedor"] if p})
    if ve:
        sv = md.ingresos_sin_valor(d)
        if len(sv):
            st.warning(f"{len(sv)} ingreso(s) sin valor: completalos para que la factura pase a Proveedores VMR.",
                       icon=":material/request_quote:")
            t = pd.DataFrame({"id": sv["id"], "Fecha": sv["_fecha"].dt.strftime("%d/%m/%Y"), "Proveedor": sv["proveedor"],
                              "Factura": sv["factura"], "Medicamento": sv["medicamento"], "Cantidad": sv["_cant"],
                              "Valor": pd.Series([None] * len(sv), dtype="float", index=sv.index)}).set_index("id")
            ed = st.data_editor(t, use_container_width=True, key=f"{K}_sv_ed", disabled=["Fecha", "Proveedor", "Factura",
                                                                                         "Medicamento", "Cantidad"],
                                column_config={"Valor": st.column_config.NumberColumn("Valor (IVA incl.)", format="localized",
                                                                                      min_value=0.0)})
            if st.button("Guardar valores", key=f"{K}_sv_ok", icon=":material/save:"):
                vals = {i: v for i, v in ed["Valor"].items() if pd.notna(v) and v > 0}
                m2, cc2, avisos = md.completar_valores(mov, raw_cc, vals)
                pest = {md.TABLA: m2}
                if cc2 is not None:
                    pest[md.TABLA_CC] = cc2
                _guardar(st, ctx, pest, " ".join(avisos) or "Valores guardados.")
    c1, c2, c3, c4 = st.columns([1, 1.5, 1.2, 1.2])
    fecha_ = c1.date_input("Fecha de recepción", value=hoy, format="DD/MM/YYYY", key=f"{K}_in_fecha")
    prov_sel = c2.selectbox("Proveedor", [*provs, "➕ Otro"], key=f"{K}_in_prov")
    prov = c2.text_input("Proveedor nuevo", key=f"{K}_in_prov_n") if prov_sel == "➕ Otro" else prov_sel
    factura = c3.text_input("N° de factura", key=f"{K}_in_fac", placeholder="A 8-16431")
    grupo = c4.selectbox("Va a", md.GRUPOS, key=f"{K}_in_grupo")
    ops = _opciones(cat)
    n = 5
    base = pd.DataFrame({"Medicamento": pd.Series([None] * n, dtype="object"), "Cantidad": pd.Series([None] * n, dtype="float"),
                         "Lote": pd.Series([""] * n, dtype="object"), "Vencimiento": pd.Series([""] * n, dtype="object")})
    cfg = {"Medicamento": st.column_config.SelectboxColumn("Medicamento", options=list(ops)),
           "Cantidad": st.column_config.NumberColumn("Cantidad", min_value=0, step=1),
           "Vencimiento": st.column_config.TextColumn("Vencimiento", help="mm-aa (fin de ese mes) o dd-mm-aa")}
    if ve:
        base["Valor"] = pd.Series([None] * n, dtype="float")
        cfg["Valor"] = st.column_config.NumberColumn("Valor línea (IVA incl.)", format="localized", min_value=0.0)
    lineas = st.data_editor(base, num_rows="dynamic", hide_index=True, use_container_width=True, key=f"{K}_in_lin",
                            column_config=cfg)
    with st.popover("Medicamento nuevo", icon=":material/add:"):
        nuevo = st.text_input("Nombre", key=f"{K}_in_nuevo", placeholder="GONAL 900 UI")
        if st.button("Agregar al catálogo", key=f"{K}_in_nuevo_ok"):
            if md.buscar_med(cat, nuevo):
                st.warning("Ya está en el catálogo.")
            elif nuevo.strip():
                c2_, _ = md.alta_catalogo(cat, nuevo, proveedor=prov or "")
                _guardar(st, ctx, {md.TABLA_CATALOGO: c2_}, f"{nuevo.strip().upper()} agregado al catálogo.")
    if st.button("Registrar ingreso", type="primary", icon=":material/move_to_inbox:", key=f"{K}_in_ok"):
        ls = [{"med_id": ops.get(r["Medicamento"]), "cantidad": r["Cantidad"], "lote": r["Lote"],
               "vencimiento": r["Vencimiento"], "valor": r.get("Valor") if ve else None}
              for _, r in lineas.iterrows() if isinstance(r["Medicamento"], str) and pd.notna(r["Cantidad"])]
        m2, cc2, aviso, err = md.registrar_ingreso(mov, cat, raw_cc, fecha_=fecha_, proveedor=prov or "", factura=factura,
                                                   grupo=grupo, lineas=ls, usuario=ctx["usuario"])
        if err:
            st.error(err)
        else:
            pest = {md.TABLA: m2}
            if cc2 is not None:
                pest[md.TABLA_CC] = cc2
            _guardar(st, ctx, pest, "Ingreso registrado. " + (aviso if ve or "Sin el valor" not in aviso else ""))
    x = d[(d["tipo"] == md.INGRESO) & d["_activo"]].sort_values("_fecha", ascending=False)
    if len(x):
        with st.expander(f"Ingresos registrados ({len(x)})"):
            t = pd.DataFrame({"Fecha": x["_fecha"].dt.strftime("%d/%m/%Y"), "Proveedor": x["proveedor"], "Factura": x["factura"],
                              "Medicamento": x["medicamento"], "Cantidad": x["_cant"], "Lote": x["lote"],
                              "Vence": x["_venc"].map(md._venc_txt), "Grupo": x["grupo"],
                              "Cuenta corriente": x["ref_cc"].map(lambda r: "✓" if r else ""),
                              "Anterior": x["_historico"].map(lambda h: "planilla" if h else "")})
            if ve:
                t["Valor"] = x["_importe"].values
            st.dataframe(t, hide_index=True, use_container_width=True, column_config=_num_cfg(st, ["Valor"]))


def _pdf_precios(st: Any, ctx: dict[str, Any], cat: pd.DataFrame) -> None:
    hoy = ctx["hoy"]
    st.download_button("Lista de precios de venta (PDF)", data=md.pdf_precios_venta(cat, hoy=hoy, logo=ctx.get("logo")),
                       file_name=f"precios_venta_medicamentos_{hoy:%Y-%m-%d}.pdf", mime="application/pdf",
                       icon=":material/picture_as_pdf:", key=f"{K}_pdf_precios", on_click="ignore")


def _precios(st: Any, ctx: dict[str, Any], d: pd.DataFrame, cat: pd.DataFrame) -> None:
    c = cat[cat["activo"].str.upper() != "NO"].sort_values("nombre").reset_index(drop=True)
    if c.empty:
        st.info("Todavía no hay medicamentos en el catálogo.")
        return
    if not ctx["ve_costos"]:
        t = pd.DataFrame({"Medicamento": c["nombre"], "Precio de venta": c["precio_venta"].map(md.numero),
                          "Precio farmacia": c["precio_farmacia"].map(md.numero), "Kairos": c["precio_kairos"].map(md.numero)})
        t["Ahorro vs farmacia"] = (t["Precio farmacia"] - t["Precio de venta"]).where(t["Precio farmacia"] > 0)
        st.dataframe(t, hide_index=True, use_container_width=True,
                     column_config=_num_cfg(st, ["Precio de venta", "Precio farmacia", "Kairos", "Ahorro vs farmacia"]))
        _pdf_precios(st, ctx, cat)
        return
    cambio = md.costo_cambiado(d, cat)
    if len(cambio):
        st.warning(f"{len(cambio)} medicamento(s) entraron con otro costo que el de la lista: revisá el costo y el precio.",
                   icon=":material/trending_up:")
        st.dataframe(cambio.drop(columns=["med_id"]).assign(Fecha=cambio["Fecha"].dt.strftime("%d/%m/%Y")),
                     hide_index=True, use_container_width=True,
                     column_config=_num_cfg(st, ["Costo en la lista", "Último ingreso", "Variación %"]))
    num = {k: c[k].map(md.numero) for k in md._PRECIOS}
    t = pd.DataFrame({"_id": c["id"].astype(str), "Medicamento": c["nombre"].astype(str),
                      "Precio de venta": num["precio_venta"], "Proveedor": c["proveedor"].astype(str),
                      "Costo 30 días": num["costo_30"], "Costo 60 días": num["costo_60"], "Costo 90 días": num["costo_90"],
                      "%": num["porcentaje"], "Sugerido": [md.precio_sugerido(r) for r in c.to_dict("records")],
                      "Margen %": [md.margen(r) for r in c.to_dict("records")],
                      "Farmacia": num["precio_farmacia"], "Kairos": num["precio_kairos"],
                      "Actualizado": c["fecha_precio"].map(_f).astype(str)})
    v = st.session_state.get(f"{K}_pr_v", 0)
    ed = st.data_editor(t, use_container_width=True, hide_index=True, num_rows="dynamic", key=f"{K}_pr_ed_{v}",
                        height=min(80 + 36 * (len(t) + 1), 640),
                        column_order=[x for x in t.columns if x != "_id"],
                        disabled=["Sugerido", "Margen %", "Actualizado"],
                        column_config={**_num_cfg(st, ["Costo 30 días", "Costo 60 días", "Costo 90 días", "%", "Sugerido",
                                                       "Precio de venta", "Margen %", "Farmacia", "Kairos"]),
                                       "Medicamento": st.column_config.TextColumn("Medicamento", required=True),
                                       "Proveedor": st.column_config.TextColumn("Proveedor")})
    b1, b2 = st.columns(2)
    if b1.button("Guardar precios", type="primary", icon=":material/save:", key=f"{K}_pr_ok_{v}"):
        c2, h2, n, err = md.editar_lista_precios(cat, ctx["leer"](md.TABLA_PRECIOS), d, ed, list(t["_id"]),
                                                 usuario=ctx["usuario"])
        if err:
            st.error(err)
        elif any(n.values()):
            st.session_state[f"{K}_pr_v"] = v + 1
            partes = [f"{n['precios']} precio(s)" if n["precios"] else "", f"{n['nombres']} nombre(s)" if n["nombres"] else "",
                      f"{n['nuevos']} nuevo(s)" if n["nuevos"] else "", f"{n['borrados']} borrado(s)" if n["borrados"] else "",
                      f"{n['desactivados']} desactivado(s) (tenían movimientos)" if n["desactivados"] else ""]
            _guardar(st, ctx, {md.TABLA_CATALOGO: c2, md.TABLA_PRECIOS: h2},
                     "Lista guardada: " + ", ".join(p_ for p_ in partes if p_) + ".")
        else:
            st.info("No hay cambios.")
    t = t.set_index("_id")
    distintos = t[(t["Sugerido"] > 0) & (t["Sugerido"] != t["Precio de venta"])]
    if len(distintos) and b2.button(f"Usar el precio sugerido en {len(distintos)}", icon=":material/auto_fix_high:",
                                    key=f"{K}_pr_sug"):
        c2, h2, n = md.cambiar_precios(cat, ctx["leer"](md.TABLA_PRECIOS),
                                       {i: {"precio_venta": v} for i, v in distintos["Sugerido"].items()}, usuario=ctx["usuario"])
        st.session_state[f"{K}_pr_v"] = v + 1
        _guardar(st, ctx, {md.TABLA_CATALOGO: c2, md.TABLA_PRECIOS: h2}, f"{n} precio(s) de venta actualizados.")
    _pdf_precios(st, ctx, cat)
    h = ctx["leer"](md.TABLA_PRECIOS)
    if isinstance(h, pd.DataFrame) and len(h):
        with st.expander(f"Historial de precios ({len(h)})"):
            st.dataframe(h.iloc[::-1], hide_index=True, use_container_width=True)


def _minimos_grupo(st: Any, ctx: dict[str, Any], cat: pd.DataFrame, grupo: str, y: pd.DataFrame) -> None:
    """Mínimo del grupo y observación de cada medicamento (los que tienen stock o mínimo en el grupo)."""
    c = md.normalizar_catalogo(cat)
    col = md._COL_MIN[grupo]
    sel = c[c["id"].isin(set(y["med_id"])) | (c[col].map(md.numero) > 0)].sort_values("nombre")
    if sel.empty:
        return
    with st.expander(f"Mínimos y observaciones de {grupo}", icon=":material/tune:"):
        v = pd.DataFrame({"id": sel["id"], "Medicamento": sel["nombre"], "Mínimo": sel[col].map(md.numero),
                          "Observación": sel["observacion"]})
        e = st.data_editor(v, hide_index=True, use_container_width=True, key=f"{K}_co_min_{grupo}",
                           column_order=["Medicamento", "Mínimo", "Observación"], disabled=["Medicamento"],
                           column_config={"Mínimo": st.column_config.NumberColumn("Mínimo", min_value=0, step=1, format="%g")})
        if st.button("Guardar mínimos", key=f"{K}_co_min_ok"):
            x = c.copy()
            pos = {i: k for k, i in enumerate(x["id"])}
            for _, r in e.iterrows():
                k = pos.get(r["id"])
                if k is None:
                    continue
                m = r["Mínimo"]
                x.at[k, col] = "" if m is None or (isinstance(m, float) and m != m) or not md.numero(m) else f"{md.numero(m):g}"
                x.at[k, "observacion"] = str(r["Observación"] or "").strip()
            _guardar(st, ctx, {md.TABLA_CATALOGO: x}, f"Mínimos de {grupo} guardados.")


def _control(st: Any, ctx: dict[str, Any], d: pd.DataFrame, cat: pd.DataFrame, mov: pd.DataFrame) -> None:
    grupos = [g for g in md.GRUPOS if g != md.SOBRANTES]  # Sobrantes tiene su propia planilla
    if st.session_state.get(f"{K}_co_grupo") not in grupos:
        st.session_state.pop(f"{K}_co_grupo", None)
    grupo = st.segmented_control("Grupo", grupos, default=md.FIV, key=f"{K}_co_grupo",
                                 label_visibility="collapsed") or md.FIV
    lt = md.lotes(d)
    y = lt[lt["grupo"] == grupo].reset_index(drop=True)
    nombres = sorted({str(n) for n in md.normalizar_catalogo(cat)["nombre"] if str(n).strip()} | set(y["medicamento"]))
    orig = pd.DataFrame({"_k": [f"L{i}" for i in range(len(y))], "med_id": y["med_id"], "Medicamento": y["medicamento"],
                         "Lote": y["lote"], "vencimiento": y["vencimiento"], "Vence": y["venc_ts"].map(md._venc_txt),
                         "Sistema": y["cantidad"], "Contado": y["cantidad"]})
    orig = md.columnas_texto(orig, ("_k", "med_id", "Medicamento", "Lote", "vencimiento", "Vence"))
    cc = st.column_config
    ed = st.data_editor(orig, hide_index=True, use_container_width=True, num_rows="dynamic", key=f"{K}_co_ed_{grupo}",
                        column_order=["Medicamento", "Lote", "Vence", "Sistema", "Contado"], disabled=["Sistema"],
                        column_config={"Medicamento": cc.SelectboxColumn("Medicamento", options=nombres, required=True),
                                       "Lote": cc.TextColumn("Lote"),
                                       "Vence": cc.TextColumn("Vence", help="Mes y año, por ejemplo 10/2026"),
                                       "Sistema": cc.NumberColumn("Sistema", format="%g"),
                                       "Contado": cc.NumberColumn("Contado", min_value=0, step=1, format="%g")})
    ajustes, err = md.corregir_stock(orig, ed, cat, grupo=grupo)
    if err:
        st.error(err)
    elif ajustes:
        st.warning(f"{len(ajustes)} cambio(s) en {grupo}:")
        st.dataframe(pd.DataFrame({"Medicamento": [a["medicamento"] for a in ajustes], "Lote": [a["lote"] for a in ajustes],
                                   "Vence": [md._venc_txt(a["vencimiento"]) for a in ajustes],
                                   "Cantidad": [f"{a['cantidad']:+g}" for a in ajustes],
                                   "Qué": [a["motivo"] for a in ajustes]}), hide_index=True, use_container_width=True)
    c1, c2 = st.columns([2, 1])
    motivo = c1.text_input("Motivo", value="Control físico", key=f"{K}_co_mot")
    fe = c2.date_input("Fecha", value=ctx["hoy"], format="DD/MM/YYYY", key=f"{K}_co_fecha")
    if st.button("Guardar control", type="primary", icon=":material/fact_check:", key=f"{K}_co_ok", disabled=bool(err)):
        m2, err2 = md.guardar_correccion(mov, ajustes, grupo=grupo, motivo=motivo, usuario=ctx["usuario"], fecha_=fe)
        if err2:
            st.error(err2)
        else:
            _guardar(st, ctx, {md.TABLA: m2}, f"Control de {grupo} guardado"
                     + (f": {len(ajustes)} cambio(s)." if ajustes else ", sin diferencias."))
    _minimos_grupo(st, ctx, cat, grupo, y)
    _traspaso(st, ctx, lt, mov, grupo)


def _traspaso(st: Any, ctx: dict[str, Any], lt: pd.DataFrame, mov: pd.DataFrame, grupo: str) -> None:
    if len(lt):
        with st.expander("Pasar de un grupo a otro"):
            otros = lt[lt["grupo"] == grupo]
            if otros.empty:
                st.caption(f"No hay stock en {grupo}.")
                return
            claves = list(range(len(otros)))
            i = st.selectbox("Lote", claves, key=f"{K}_tr_sel", format_func=lambda j: (
                f"{otros.iloc[j]['medicamento']} · {otros.iloc[j]['lote']} · {md._venc_txt(otros.iloc[j]['venc_ts'])} "
                f"· {otros.iloc[j]['cantidad']:g}"))
            t1, t2 = st.columns(2)
            hacia = t1.selectbox("A", [g for g in md.GRUPOS if g != grupo], key=f"{K}_tr_hacia")
            q = t2.number_input("Cantidad", min_value=1.0, max_value=float(otros.iloc[i]["cantidad"]), step=1.0,
                                key=f"{K}_tr_q")
            if st.button("Pasar", key=f"{K}_tr_ok", icon=":material/swap_horiz:"):
                r = otros.iloc[i]
                m2, err = md.traspasar(mov, med_id=r["med_id"], medicamento=r["medicamento"], lote=r["lote"],
                                       vencimiento_=r["vencimiento"], desde=grupo, hacia=hacia, cantidad=q,
                                       usuario=ctx["usuario"], fecha_=ctx["hoy"])
                if err:
                    st.error(err)
                else:
                    _guardar(st, ctx, {md.TABLA: m2}, f"{r['medicamento']} x{q:g} pasó a {hacia}.")


def _sobrantes(st: Any, ctx: dict[str, Any], d: pd.DataFrame, cat: pd.DataFrame, mov: pd.DataFrame) -> None:
    """Planilla propia de Sobrantes: lo que se edita acá es el stock (se guarda al final con «Guardar»)."""
    notas = md.normalizar_sobrantes(ctx["leer"](md.TABLA_SOBRANTES))
    orig = md.tabla_sobrantes(d, cat, notas)
    version = st.session_state.get(f"{K}_sb_v", 0)
    cc = st.column_config
    ed = st.data_editor(
        orig, hide_index=True, use_container_width=True, num_rows="dynamic", key=f"{K}_sb_ed_{version}",
        column_order=["Medicamento", "Cantidad", "Lote", "Vence", "Observación"],
        column_config={"Medicamento": cc.TextColumn("Medicamento", required=True),
                       "Cantidad": cc.NumberColumn("Cantidad", min_value=0, step=1, format="%g"),
                       "Lote": cc.TextColumn("Lote"),
                       "Vence": cc.TextColumn("Vence", help="Mes y año, por ejemplo 10/2026"),
                       "Observación": cc.TextColumn("Observación")})
    total = float(pd.to_numeric(ed["Cantidad"], errors="coerce").fillna(0).sum()) if len(ed) else 0.0
    st.caption(f"{len(ed)} renglones · {total:g} unidades")
    if st.button("Guardar", type="primary", icon=":material/save:", key=f"{K}_sb_ok"):
        pest, ajustes, err = md.aplicar_sobrantes(orig, ed, cat, mov, notas, usuario=ctx["usuario"], fecha_=ctx["hoy"])
        if err:
            st.error(err)
        elif not pest:
            st.info("No hay cambios.")
        else:
            st.session_state[f"{K}_sb_v"] = version + 1
            _guardar(st, ctx, pest, "Sobrantes guardados" + (f": {len(ajustes)} ajuste(s) de stock." if ajustes else "."))
    _traspaso(st, ctx, md.lotes(d), mov, md.SOBRANTES)


def _consumo(st: Any, ctx: dict[str, Any], d: pd.DataFrame) -> None:
    meses = sorted({m for m in d.loc[d["tipo"] == md.ENTREGA, "_mes"] if m}, reverse=True)
    actual = ctx["hoy"].strftime("%Y-%m")
    meses = sorted(set(meses) | {actual}, reverse=True)
    c1, c2 = st.columns(2)
    mes = c1.selectbox("Mes", meses, key=f"{K}_cs_mes")
    mod = c2.selectbox("Modalidad", [md.OSDE, md.PARTICULAR, md.USO_INTERNO, "Todas"], key=f"{K}_cs_mod")
    x = md.consumo(d, mes=mes, modalidad="" if mod == "Todas" else mod)
    if x.empty:
        st.info("No hay entregas en ese mes.")
        return
    if not ctx["ve_costos"]:
        x = x.drop(columns=["Costo"])
    tot = x.groupby("Paciente")[[c for c in ("Cantidad", "Costo", "Valor venta") if c in x.columns]].sum().reset_index()
    _kpis(st, [("Pacientes", str(tot["Paciente"].nunique()), ""), ("Unidades", f"{x['Cantidad'].sum():g}", "")]
          + ([("Costo", md.pesos(float(x["Costo"].sum()), 0), "")] if "Costo" in x.columns else [])
          + [("A precio de venta", md.pesos(float(x["Valor venta"].sum()), 0), "")])
    st.markdown("**Por paciente**")
    st.dataframe(tot, hide_index=True, use_container_width=True, column_config=_num_cfg(st, ["Costo", "Valor venta"]))
    st.markdown("**Detalle**")
    st.dataframe(x, hide_index=True, use_container_width=True, column_config=_num_cfg(st, ["Costo", "Valor venta"]))
    st.download_button("Excel del mes", data=_excel({"Por paciente": tot, "Detalle": x}), key=f"{K}_cs_xls",
                       file_name=f"consumo_medicamentos_{mes}.xlsx", icon=":material/download:", on_click="ignore",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _analisis(st: Any, ctx: dict[str, Any], d: pd.DataFrame, cat: pd.DataFrame, s: pd.DataFrame) -> None:
    vm = md.ventas_mes(d)
    if len(vm):
        st.markdown("**Mes a mes**")
        st.dataframe(vm, hide_index=True, use_container_width=True,
                     column_config=_num_cfg(st, [c for c in vm.columns if c not in ("Mes", "Unidades")]))
        try:
            import plotly.graph_objects as go

            g = vm.sort_values("Mes").tail(12)
            fig = go.Figure([go.Bar(name="Ventas particulares", x=g["Mes"], y=g["Ventas particulares"], marker_color="#8C2853"),
                             go.Bar(name="Costo de lo entregado", x=g["Mes"], y=g["Costo de lo entregado"], marker_color="#C58A32")])
            fig.update_layout(barmode="group", height=300, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h", y=1.12))
            st.plotly_chart(fig, use_container_width=True)
        except Exception:
            pass
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Los que más salen**")
        st.dataframe(md.mas_movidos(d), hide_index=True, use_container_width=True)
    with c2:
        st.markdown("**Vencido en stock (a costo)**")
        lt = md.lotes(d)
        ven = lt[lt["venc_ts"] < pd.Timestamp(ctx["hoy"])]
        if ven.empty:
            st.caption("Nada vencido.")
        else:
            v = pd.DataFrame({"Medicamento": ven["medicamento"], "Grupo": ven["grupo"], "Lote": ven["lote"],
                              "Venció": ven["venc_ts"].map(md._venc_txt), "Cantidad": ven["cantidad"],
                              "Costo": [r.cantidad * md.costo_lote(d, cat, r.med_id, r.lote) for r in ven.itertuples()]})
            st.dataframe(v, hide_index=True, use_container_width=True, column_config=_num_cfg(st, ["Costo"]))


def _configuracion(st: Any, ctx: dict[str, Any], cat: pd.DataFrame, mov: pd.DataFrame) -> None:
    c = cat.sort_values("nombre").reset_index(drop=True)
    t = pd.DataFrame({"id": c["id"], "Nombre": c["nombre"], "Proveedor": c["proveedor"],
                      "Mínimo FIV": c["minimo_fiv"].map(md.numero), "Mínimo ovodonación": c["minimo_ovodonacion"].map(md.numero),
                      "Mínimo sobrantes": c["minimo_sobrantes"].map(md.numero), "Observación": c["observacion"],
                      "Activo": c["activo"].str.upper() != "NO"}).set_index("id")
    ed = st.data_editor(t, use_container_width=True, key=f"{K}_cf_ed", height=min(80 + 36 * len(t), 640))
    if st.button("Guardar catálogo", type="primary", icon=":material/save:", key=f"{K}_cf_ok"):
        x = cat.copy()
        for i, r in ed.iterrows():
            j = x.index[x["id"] == i]
            if not len(j):
                continue
            j = j[0]
            x.at[j, "nombre"] = str(r["Nombre"] or x.at[j, "nombre"]).strip().upper()
            x.at[j, "proveedor"] = str(r["Proveedor"] or "").strip().upper()
            for col, k in (("Mínimo FIV", "minimo_fiv"), ("Mínimo ovodonación", "minimo_ovodonacion"),
                           ("Mínimo sobrantes", "minimo_sobrantes")):
                x.at[j, k] = f"{float(r[col]):g}" if pd.notna(r[col]) and float(r[col]) > 0 else ""
            x.at[j, "observacion"] = str(r["Observación"] or "").strip()
            x.at[j, "activo"] = "SI" if bool(r["Activo"]) else "NO"
        _guardar(st, ctx, {md.TABLA_CATALOGO: x}, "Catálogo guardado.")
    st.markdown("**Unir dos nombres del mismo medicamento**")
    nombres = dict(zip(c["id"], c["nombre"]))
    if len(nombres) >= 2:
        u1, u2 = st.columns(2)
        queda = u1.selectbox("Queda", list(nombres), format_func=nombres.get, key=f"{K}_un_q")
        sale = u2.selectbox("Se une (desaparece)", [i for i in nombres if i != queda], format_func=nombres.get, key=f"{K}_un_s")
        if st.button("Unir", key=f"{K}_un_ok", icon=":material/merge:"):
            c2, m2, err = md.unir_medicamentos(cat, mov, queda, sale)
            if err:
                st.error(err)
            else:
                _guardar(st, ctx, {md.TABLA_CATALOGO: c2, md.TABLA: m2}, f"{nombres[sale]} quedó unido a {nombres[queda]}.")


def _importar(st: Any, ctx: dict[str, Any], cat: pd.DataFrame, mov: pd.DataFrame) -> None:
    archivo = st.file_uploader("Planilla de medicamentos (Excel con STOCK GENERAL, ENTREGA DE MEDICAMENTOS y PRECIOS)",
                               type=["xlsx", "xlsm"], key=f"{K}_imp")
    if archivo is None:
        return
    try:
        leido = md.leer_planilla(archivo.getvalue(), getattr(archivo, "name", ""))
        res = md.importar(leido, cat, mov, usuario=ctx["usuario"], hoy=ctx["hoy"])
    except Exception as exc:
        st.error(f"No pude leer la planilla ({type(exc).__name__}).")
        return
    _kpis(st, [("Lotes en stock", str(res["n_stock"]), ""), ("Precios", str(res["n_precios"]), ""),
               ("Ingresos anteriores", str(res["n_ingresos"]), "historial"),
               ("Entregas anteriores", str(res["n_entregas"]), "historial")])
    if (md.normalizar_mov(mov)["origen"] == md.ORIGEN_PLANILLA).any():
        st.warning("Lo que se trajo antes de la planilla se reemplaza; lo cargado en la app queda.")
    for r in res["revisar"]:
        st.caption(f"⚠️ {r}")
    nuevo = md.preparar(res["movimientos"])
    s = md.stock(nuevo, res["catalogo"], ctx["hoy"])
    with st.expander("Ver cómo queda el stock"):
        st.dataframe(s.drop(columns=["med_id"]).assign(Vence=s["Vence"].map(md._venc_txt)), hide_index=True,
                     use_container_width=True)
    if st.button("Importar", type="primary", icon=":material/upload:", key=f"{K}_imp_ok"):
        _guardar(st, ctx, {md.TABLA_CATALOGO: res["catalogo"], md.TABLA: res["movimientos"]},
                 f"Planilla importada: {len(res['catalogo'])} medicamentos y {res['n_stock']} lotes en stock.")


# ---------------------------------------------------------------------------
# Entrada
# ---------------------------------------------------------------------------
def render(st: Any, *, leer: Callable[[str], pd.DataFrame], guardar: Callable[[str, pd.DataFrame], Any], usuario: str,
           es_admin: bool, hoy: date | None = None, logo: Any = None) -> None:
    hoy = hoy or date.today()

    def _leer(t: str) -> pd.DataFrame | None:
        try:
            return leer(t)
        except Exception:
            return None

    ctx = {"leer": _leer, "guardar": guardar, "usuario": str(usuario or "").lower(), "ve_costos": bool(es_admin),
           "hoy": hoy, "logo": logo}
    aviso = st.session_state.pop(f"{K}_aviso", None)
    if aviso:
        st.success(aviso)
    mov = md.normalizar_mov(_leer(md.TABLA))
    cat = md.normalizar_catalogo(_leer(md.TABLA_CATALOGO))
    d = md.preparar(mov)
    s = md.stock(d, cat, hoy)
    ctx["controles"] = md.ultimo_control(d)
    pr = md.prestamos(d, hoy, cat)
    atrasados = int((pr["Días de atraso"] > 0).sum()) if len(pr) else 0
    vig = float(s["Vigentes"].sum()) if len(s) else 0.0
    kp = [("Unidades vigentes", f"{vig:g}", f"{len(s[s['Vigentes'] > 0])} medicamentos por grupo" if len(s) else ""),
          ("Por vencer (90 días)", str(int((s["Estado"] == "Por vencer").sum())) if len(s) else "0", ""),
          ("Bajo mínimo", str(int((s["Estado"] == "Bajo mínimo").sum())) if len(s) else "0", ""),
          ("Vencidos en stock", str(int((s["Estado"] == "Vencido").sum())) if len(s) else "0", "")]
    if len(pr):
        kp.append(("Préstamos abiertos", str(int(pr["Abierto"].sum())), f"{atrasados} atrasados" if atrasados else "al día"))
    if ctx["ve_costos"] and len(s):
        v = md.valorizado(d, cat)
        kp.append(("Stock a costo", md.pesos(v["costo"], 0), f"a venta {md.pesos(v['venta'], 0)}"))
    _kpis(st, kp)
    secciones = ["Stock", "Entregar", "Préstamos", "Ingresos", "Precios", "Control físico", "Sobrantes", "Consumo"]
    if ctx["ve_costos"]:
        secciones += ["Análisis", "Configuración", "Importar"]
    if auditoria.puede_ver(ctx["usuario"]):
        secciones.append("Historial")
    seccion = st.segmented_control("Sección", secciones, default="Stock", key=f"{K}_seccion",
                                   label_visibility="collapsed") or "Stock"
    if seccion == "Stock":
        _stock(st, ctx, d, cat, s)
    elif seccion == "Entregar":
        _entregar(st, ctx, d, cat, mov)
    elif seccion == "Préstamos":
        _prestamos(st, ctx, d, cat, mov)
    elif seccion == "Ingresos":
        _ingresos(st, ctx, d, cat, mov)
    elif seccion == "Precios":
        _precios(st, ctx, d, cat)
    elif seccion == "Control físico":
        _control(st, ctx, d, cat, mov)
    elif seccion == "Sobrantes":
        _sobrantes(st, ctx, d, cat, mov)
    elif seccion == "Consumo":
        _consumo(st, ctx, d)
    elif seccion == "Análisis":
        _analisis(st, ctx, d, cat, s)
    elif seccion == "Configuración":
        _configuracion(st, ctx, cat, mov)
    elif seccion == "Importar":
        _importar(st, ctx, cat, mov)
    elif seccion == "Historial" and auditoria.puede_ver(ctx["usuario"]):
        auditoria.render(st, _leer(HISTORIAL), clave=f"{K}_hist", nombres_pestana=NOMBRES_HISTORIAL)
