"""Pantalla de la Foja Quirúrgica (la lógica está en ``foja.py``; las hojas, en ``foja_hojas.py``).

Secciones: Fojas (lista y cada foja con sus hojas), Nueva foja (desde la Agenda o a mano), Mis firmas (armar el PDF,
firmarlo con firma digital y subirlo), Equipo y Historial (administradores).
"""
from __future__ import annotations

from datetime import date, time as dtime, timedelta
from typing import Any, Callable

import pandas as pd

from vitae.modulos import foja as fj
from vitae.modulos import foja_hojas as fh
from vitae.modulos import foja_pdf as fp

K = "fq"
FIRMAR_URL = "https://firmar.gob.ar/firmador/"
ICONO_HOJA = {fj.SIN_EMPEZAR: "⚪", fj.BORRADOR: "✏️", fj.CONFIRMADA: "🟡", fj.FIRMADA: "✅", fj.NO_CORRESPONDE: "➖"}
ICONO_FOJA = {fj.EN_CURSO: "✏️ En curso", fj.COMPLETA: "🟡 Completa (falta firmar)", fj.FIRMADA_FOJA: "✅ Firmada",
              fj.FACTURADA: "💲 Facturada", fj.ANULADA: "⛔ Anulada"}
PACIENTE_Y_EQUIPO = "paciente"


def _aviso(st: Any, texto: str) -> None:
    for k in [k for k in st.session_state if str(k).startswith(f"{K}_pdf_") and not str(k).startswith(f"{K}_pdf_lote_")]:
        del st.session_state[k]  # los PDF ya armados quedaron viejos
    st.session_state[f"{K}_aviso"] = texto
    st.rerun()


def _error(st: Any, exc: Exception) -> None:
    if type(exc).__name__ in {"RerunException", "StopException"}:
        raise exc
    st.error(str(exc) if isinstance(exc, fj.ErrorFoja) else f"No se pudo guardar ({type(exc).__name__}). Probá de nuevo.")


def _descarga(st: Any, datos: bytes, nombre: str, etiqueta: str, mime: str = "application/pdf") -> None:
    """Compartir / descargar sin la descarga de Streamlit (en el iPhone fallaba)."""
    import streamlit.components.v1 as components

    from vitae.core.descarga import html_botones

    components.html(html_botones(datos, nombre, etiqueta, mime=mime, titulo=nombre), height=64)


def _boton_pdf(st: Any, clave: str, etiqueta: str, generar: Callable[[], bytes], nombre: str) -> None:
    """El PDF se arma recién cuando se pide (no en cada vuelta de la pantalla)."""
    k = f"{K}_pdf_{clave}"
    if st.button(etiqueta, key=f"{k}_b", icon=":material/picture_as_pdf:", use_container_width=True):
        try:
            st.session_state[k] = generar()
        except Exception as exc:
            _error(st, exc)
    if st.session_state.get(k):
        _descarga(st, st.session_state[k], nombre, nombre)


# ---------------------------------------------------------------------------
# Formularios a partir de la definición de las hojas
# ---------------------------------------------------------------------------
def _filas_de_campos(campos: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    filas, fila, usado = [], [], 0
    for c in campos:
        if c["t"] in ("titulo", "tabla", "checks"):
            if fila:
                filas.append(fila)
            filas.append([c])
            fila, usado = [], 0
            continue
        a = int(c.get("ancho", 3 if c["t"] in ("largo", "multi") else 1))
        if usado + a > 3:
            filas.append(fila)
            fila, usado = [], 0
        fila.append(c)
        usado += a
    if fila:
        filas.append(fila)
    return filas


def _df_tabla(c: dict[str, Any], filas: list[dict[str, Any]]) -> pd.DataFrame:
    df = pd.DataFrame(filas or [], columns=[col["k"] for col in c["cols"]])
    for col in c["cols"]:
        if col["t"] == "fecha":
            df[col["k"]] = df[col["k"]].map(fj.a_fecha)
        elif col["t"] == "numero":
            df[col["k"]] = pd.to_numeric(df[col["k"]], errors="coerce")
        else:
            df[col["k"]] = df[col["k"]].map(fj._txt)
    return df


def _config_tabla(st: Any, c: dict[str, Any]) -> dict[str, Any]:
    cfg = {}
    for col in c["cols"]:
        lab = col["l"]
        if col["t"] == "numero":
            cfg[col["k"]] = st.column_config.NumberColumn(lab, format="%g")
        elif col["t"] == "fecha":
            cfg[col["k"]] = st.column_config.DateColumn(lab, format="DD/MM/YYYY")
        elif col["t"] == "opcion":
            cfg[col["k"]] = st.column_config.SelectboxColumn(lab, options=col["op"])
        elif col["t"] == "hora":
            cfg[col["k"]] = st.column_config.TextColumn(lab, help="HH:MM", max_chars=5, width="small")
        else:
            cfg[col["k"]] = st.column_config.TextColumn(lab, width=col.get("ancho", "medium"))
    return cfg


def _widget(st: Any, w: Any, c: dict[str, Any], v: Any, key: str, deshabilitado: bool) -> Any:
    t, lab = c["t"], c["l"]
    if t == "texto":
        return w.text_input(lab, value=fj._txt(v), key=key, disabled=deshabilitado, help=c.get("ayuda"))
    if t == "largo":
        return w.text_area(lab, value=fj._txt(v), key=key, disabled=deshabilitado,
                           height=max(68, 26 * int(c.get("filas", 2)) + 16))
    if t == "fecha":
        return w.date_input(lab, value=fj.a_fecha(v), key=key, format="DD/MM/YYYY", disabled=deshabilitado,
                            min_value=date(1900, 1, 1), max_value=date(2100, 12, 31))
    if t == "hora":
        h = fj.a_hora(v)
        return w.time_input(lab, value=dtime(int(h[:2]), int(h[3:])) if h else None, key=key, step=300,
                            disabled=deshabilitado)
    if t == "numero":
        try:
            x = float(v) if fj._txt(v) else None
        except ValueError:
            x = None
        return w.number_input(lab, value=x, key=key, disabled=deshabilitado, min_value=0.0, step=1.0, format="%g")
    if t == "opcion":
        op = c["op"]
        return w.selectbox(lab, op, index=op.index(v) if v in op else None, key=key, disabled=deshabilitado,
                           placeholder="Elegir")
    if t == "si_no":
        return w.segmented_control(lab, fh.SI_NO, default=v if v in fh.SI_NO else None, key=key,
                                   disabled=deshabilitado)
    if t == "multi":
        return w.pills(lab, c["op"], selection_mode="multi", default=[x for x in (v or []) if x in c["op"]],
                       key=key, disabled=deshabilitado)
    return None


def _checklist(st: Any, v: dict[str, str], key: str, deshabilitado: bool) -> dict[str, str]:
    out = {}
    for mk, mt, grupos in fh.CHECKLIST:
        st.markdown(f"**{mt}**")
        i = 0
        for g, items in grupos:
            st.caption(g)
            for it in items:
                i += 1
                k = f"{mk}-{i:02d}"
                kw = {} if f"{key}_{k}" in st.session_state else {"default": v.get(k)}  # «Marcar todo Sí»
                r = st.segmented_control(it, fh.CHECK_OPCIONES, key=f"{key}_{k}", disabled=deshabilitado, **kw)
                if r:
                    out[k] = r
    return out


def formulario(st: Any, campos: list[dict[str, Any]], datos: dict[str, Any], key: str,
               deshabilitado: bool = False) -> dict[str, Any]:
    """Dibuja los campos (dentro de un st.form) y devuelve lo cargado."""
    valores: dict[str, Any] = {}
    for fila in _filas_de_campos(campos):
        c0 = fila[0]
        if c0["t"] == "titulo":
            st.markdown(f"##### {c0['l']}")
            continue
        if c0["t"] == "tabla":
            st.markdown(f"**{c0['l']}**")
            df = _df_tabla(c0, datos.get(c0["k"]) or [])
            valores[c0["k"]] = st.data_editor(df, key=f"{key}_{c0['k']}", num_rows="dynamic", hide_index=True,
                                              use_container_width=True, column_config=_config_tabla(st, c0),
                                              disabled=deshabilitado)
            continue
        if c0["t"] == "checks":
            valores[c0["k"]] = _checklist(st, datos.get(c0["k"]) or {}, f"{key}_{c0['k']}", deshabilitado)
            continue
        anchos = [int(c.get("ancho", 3 if c["t"] in ("largo", "multi") else 1)) for c in fila]
        resto = 3 - sum(anchos)
        cols = st.columns(anchos + ([resto] if resto > 0 else []))
        for w, c in zip(cols, fila):
            valores[c["k"]] = _widget(st, w, c, datos.get(c["k"]), f"{key}_{c['k']}", deshabilitado)
    return valores


def lectura(st: Any, campos: list[dict[str, Any]], datos: dict[str, Any]) -> None:
    """La hoja confirmada, sólo para leer."""
    lineas = []
    for c in campos:
        v = datos.get(c["k"])
        if c["t"] == "titulo":
            lineas.append(f"\n**{c['l']}**\n")
        elif c["t"] == "tabla":
            if lineas:
                st.markdown("\n".join(lineas))
                lineas = []
            st.markdown(f"**{c['l']}**")
            if v:
                df = _df_tabla(c, v).rename(columns={col["k"]: col["l"] for col in c["cols"]})
                st.dataframe(df, hide_index=True, use_container_width=True)
            else:
                st.caption("—")
        elif c["t"] == "checks":
            marcas = v or {}
            for k, mt, g, it in fh.items_checklist():
                lineas.append(f"- {it}: **{marcas.get(k, '—')}**")
        elif v not in (None, "", []):
            lineas.append(f"- {c['l']}: **{fp.valor_txt(c, v)}**")
    if lineas:
        st.markdown("\n".join(lineas))


# ---------------------------------------------------------------------------
# Lista de fojas
# ---------------------------------------------------------------------------
def _nombre_equipo(profs: pd.DataFrame, pid: str, respaldo: str = "") -> str:
    return fj.nombre_prof(fj.prof_por_id(None, pid, profs)) or respaldo


def _lista(st: Any, alm: Any, ctx: fj.Contexto) -> str | None:
    tab = fj.tablero(alm, ctx)
    if tab.empty:
        st.info("Todavía no hay fojas. Abrí la primera en «Nueva foja».")
        return None
    profs = fj.profesionales(alm)
    c1, c2 = st.columns([2, 1])
    estados = c1.pills("Estado", fj.ESTADOS_FOJA, selection_mode="multi", key=f"{K}_f_estado",
                       format_func=lambda e: ICONO_FOJA.get(e, e), label_visibility="collapsed")
    buscar = c2.text_input("Buscar", key=f"{K}_f_buscar", placeholder="Paciente, N°, procedimiento",
                           label_visibility="collapsed")
    v = tab.copy()
    estados = list(estados) if isinstance(estados, (list, tuple)) else ([estados] if estados else [])
    if estados:
        v = v[v["_estado"].isin(estados)]
    else:
        v = v[v["_estado"] != fj.ANULADA]
    if buscar:
        q = fj.norm(buscar)
        v = v[(v["paciente"].map(fj.norm) + " " + v["numero"] + " " + v["procedimiento"].map(fj.norm)).str.contains(
            q, regex=False)]
    vista = pd.DataFrame({
        "N°": v["numero"], "Fecha": v["fecha"].map(fj.fecha_ar), "Hora": v["hora"], "Paciente": v["paciente"],
        "Procedimiento": v["procedimiento"],
        "Cirujano": [_nombre_equipo(profs, a, b) for a, b in zip(v["cirujano"], v["medico_agenda"])],
        "Estado": v["_estado"].map(lambda e: ICONO_FOJA.get(e, e)),
        "Hojas": [f"{h}/{t} · {fi} firmadas" for h, t, fi in zip(v["_hechas"], v["_total"], v["_firmadas"])],
    })
    sel = st.dataframe(vista, hide_index=True, use_container_width=True, on_select="rerun",
                       selection_mode="single-row", key=f"{K}_tabla")
    filas = list(getattr(getattr(sel, "selection", None), "rows", []) or []) if sel is not None else []
    if filas:
        return v.iloc[filas[0]]["id"]
    return st.session_state.get(f"{K}_foja")


# ---------------------------------------------------------------------------
# Una foja
# ---------------------------------------------------------------------------
def _paciente_y_equipo(st: Any, alm: Any, ctx: fj.Contexto, f: dict[str, Any], logo: Any) -> None:
    edita = ctx.edita_paciente(f)
    pac = fj.paciente_datos(f)
    anterior = fj.foja_anterior_mismo_paciente(alm, f) if edita else None
    if anterior and len(pac) <= 6:
        if st.button(f"Traer los datos del paciente de la foja N° {anterior['numero']} "
                     f"({fj.fecha_ar(anterior['fecha'])})", key=f"{K}_traer_{f['id']}", icon=":material/history:"):
            datos = fj.paciente_datos(anterior)
            datos.update({k: v for k, v in pac.items() if fj._txt(v)})
            try:
                fj.guardar_paciente(alm, ctx, f["id"], datos)
                _aviso(st, "Datos del paciente traídos de la foja anterior.")
            except Exception as exc:
                _error(st, exc)
    with st.form(f"{K}_pac_{f['id']}", border=True):
        st.markdown("##### Paciente")
        vals = formulario(st, fh.PACIENTE, pac, f"{K}_pac_{f['id']}", deshabilitado=not edita)
        if vals.get("fecha_nac"):
            st.caption(f"Edad: {fj.edad(vals['fecha_nac'], f.get('fecha'))} años")
        ok = st.form_submit_button("Guardar paciente", type="primary", disabled=not edita, icon=":material/save:")
    if ok:
        try:
            fj.guardar_paciente(alm, ctx, f["id"], vals)
            _aviso(st, "Datos del paciente guardados.")
        except Exception as exc:
            _error(st, exc)

    profs = fj.profesionales(alm, solo_activos=True)
    with st.form(f"{K}_eq_{f['id']}", border=True):
        st.markdown("##### Cirugía y equipo")
        c1, c2, c3 = st.columns(3)
        fecha_v = c1.date_input("Fecha", value=fj.a_fecha(f.get("fecha")), format="DD/MM/YYYY", disabled=not edita,
                                key=f"{K}_eq_fecha_{f['id']}")
        h = fj.a_hora(f.get("hora"))
        hora_v = c2.time_input("Hora", value=dtime(int(h[:2]), int(h[3:])) if h else None, step=300,
                               disabled=not edita, key=f"{K}_eq_hora_{f['id']}")
        sala_v = c3.text_input("Quirófano", value=f.get("sala", ""), disabled=not edita, key=f"{K}_eq_sala_{f['id']}")
        c1, c2 = st.columns([2, 1])
        proc_v = c1.text_input("Procedimiento", value=f.get("procedimiento", ""), disabled=not edita,
                               key=f"{K}_eq_proc_{f['id']}")
        anest_op = ["General", "Local", "Sedación", "–"]
        tipo_v = c2.selectbox("Anestesia", anest_op, index=anest_op.index(f["tipo_anestesia"])
                              if f.get("tipo_anestesia") in anest_op else None, disabled=not edita,
                              key=f"{K}_eq_tipo_{f['id']}", placeholder="Elegir")
        equipo = {}
        cols = st.columns(3)
        for i, (k, lab, rol) in enumerate(fh.EQUIPO):
            de_rol = profs[profs["rol"] == rol]
            ids = list(de_rol["id"])
            actual = f.get(k, "")
            if actual and actual not in ids:
                ids.append(actual)
            nombres = dict(zip(de_rol["id"], de_rol["nombre"]))
            ayuda = None
            if k == "cirujano" and not actual and f.get("medico_agenda"):
                ayuda = f"En la Agenda: {f['medico_agenda']}"
            if k == "anestesista" and not actual and f.get("anestesista_agenda"):
                ayuda = f"En la Agenda: {f['anestesista_agenda']}"
            equipo[k] = cols[i % 3].selectbox(
                lab, ids, index=ids.index(actual) if actual in ids else None, key=f"{K}_eq_{k}_{f['id']}",
                format_func=lambda x, n=nombres, a=alm: n.get(x) or fj.nombre_prof(fj.prof_por_id(a, x)) or x,
                placeholder="Sin asignar", disabled=not edita, help=ayuda)
        ok = st.form_submit_button("Guardar cirugía y equipo", type="primary", disabled=not edita,
                                   icon=":material/save:")
    if ok:
        try:
            fj.guardar_equipo(alm, ctx, f["id"], {k: v or "" for k, v in equipo.items()},
                              {"fecha": fecha_v, "hora": hora_v, "sala": sala_v, "procedimiento": proc_v,
                               "tipo_anestesia": tipo_v or ""})
            _aviso(st, "Cirugía y equipo guardados.")
        except Exception as exc:
            _error(st, exc)
    if profs.empty:
        st.warning("Cargá primero el equipo (cirujanos, anestesistas, instrumentadoras…) en «Equipo».")


def _hoja(st: Any, alm: Any, ctx: fj.Contexto, f: dict[str, Any], hoja_k: str, fila: dict[str, Any] | None,
          logo: Any) -> None:
    h = fh.hoja(hoja_k)
    est = fj.estado_hoja(fila, hoja_k)
    profs = fj.profesionales(alm)
    edita = ctx.edita_hoja(f, hoja_k)
    linea = [f"{ICONO_HOJA.get(est, '')} **{est}**", f"La completa: {h['rol']}"]
    if fila and fila.get("actualizado_el"):
        linea.append(f"Último cambio: {fila.get('actualizado_por')} · {fj.fecha_ar(fila['actualizado_el'])} "
                     f"{fila['actualizado_el'][11:16]}")
    st.markdown(" · ".join(linea))
    if est == fj.NO_CORRESPONDE:
        st.info(f"No corresponde: {fila.get('motivo', '')}")
        if edita and st.button("Volver a habilitar la hoja", key=f"{K}_hab_{f['id']}_{hoja_k}"):
            try:
                fj.no_corresponde(alm, ctx, f["id"], hoja_k, "", deshacer=True)
                _aviso(st, "Hoja habilitada.")
            except Exception as exc:
                _error(st, exc)
        return
    datos = fj.datos_hoja(alm, f, hoja_k, fila)

    if hoja_k == "caratula":
        st.caption("Se arma sola con los datos del paciente y de la cirugía.")
    elif est in (fj.CONFIRMADA, fj.FIRMADA):
        firma = fj.firma_de_hoja(alm, fila)
        if firma:
            st.success(f"Firmada digitalmente por {firma['firmante']} (CUIL {firma['cuil_firmante']}) · "
                       f"{firma['firmado_el']} · {firma['emisor']}")
        elif est == fj.FIRMADA and fila.get("escaneo_id"):
            st.success("Firmada en papel (escaneo subido).")
        elif h["firma"] == "digital":
            resp = fj.prof_por_id(None, fila.get("responsable", ""), profs)
            st.warning(f"Confirmada · falta la firma digital de {fj.nombre_prof(resp) or 'su responsable'}.")
        elif h["firma"] == "papel":
            st.warning("Confirmada · imprimila, hacela firmar y subí el escaneo.")
        with st.expander("Ver lo cargado", expanded=False):
            lectura(st, h["campos"], datos)
        if h["firma"] == "papel" and est == fj.CONFIRMADA and (edita or ctx.administra):
            arch = st.file_uploader("Escaneo firmado (PDF o foto)", type=["pdf", "jpg", "jpeg", "png"],
                                    key=f"{K}_esc_{f['id']}_{hoja_k}")
            if arch is not None and st.button("Subir escaneo firmado", type="primary", key=f"{K}_esc_b_{f['id']}_{hoja_k}"):
                try:
                    fj.subir_escaneo(alm, ctx, f["id"], hoja_k, arch.name, arch.getvalue())
                    _aviso(st, "Escaneo guardado: la hoja quedó firmada.")
                except Exception as exc:
                    _error(st, exc)
        puede_reabrir = ctx.es_admin or (est == fj.CONFIRMADA and edita)
        if puede_reabrir:
            with st.popover("Reabrir para corregir", icon=":material/lock_open:"):
                if est == fj.FIRMADA:
                    st.warning("Está firmada: al reabrirla se anula la firma (el documento firmado queda guardado).")
                motivo = st.text_input("Motivo", key=f"{K}_reab_m_{f['id']}_{hoja_k}")
                if st.button("Reabrir", key=f"{K}_reab_{f['id']}_{hoja_k}", type="primary"):
                    try:
                        fj.reabrir(alm, ctx, f["id"], hoja_k, motivo)
                        _aviso(st, "Hoja reabierta.")
                    except Exception as exc:
                        _error(st, exc)
    elif edita:
        kver = f"{K}_ver_{f['id']}_{hoja_k}"
        if kver not in st.session_state:
            st.session_state[kver] = (fila or {}).get("actualizado_el", "")
        if hoja_k == "checklist":
            if st.button("Marcar todo «Sí»", key=f"{K}_todo_si_{f['id']}", icon=":material/done_all:"):
                for k, *_ in fh.items_checklist():
                    st.session_state[f"{K}_h_{f['id']}_{hoja_k}_verificacion_{k}"] = "Sí"
                st.rerun()
        with st.form(f"{K}_form_{f['id']}_{hoja_k}", border=True):
            vals = formulario(st, h["campos"], datos, f"{K}_h_{f['id']}_{hoja_k}")
            b1, b2 = st.columns(2)
            guardar = b1.form_submit_button("Guardar borrador", icon=":material/save:", use_container_width=True)
            confirmar = b2.form_submit_button("Confirmar hoja", type="primary", icon=":material/task_alt:",
                                              use_container_width=True,
                                              help="Queda bloqueada y lista para firmar.")
        if guardar or confirmar:
            try:
                fj.guardar_hoja(alm, ctx, f["id"], hoja_k, vals, confirmar=bool(confirmar),
                                version=st.session_state.get(kver) if fila else None)
                st.session_state.pop(kver, None)
                _aviso(st, "Hoja confirmada: quedó lista para firmar." if confirmar else "Borrador guardado.")
            except Exception as exc:
                _error(st, exc)
        if ctx.administra or ctx.rol == h["rol"]:
            with st.popover("No corresponde", icon=":material/block:"):
                motivo = st.text_input("Motivo", key=f"{K}_nc_m_{f['id']}_{hoja_k}")
                if st.button("Marcar que no corresponde", key=f"{K}_nc_{f['id']}_{hoja_k}"):
                    try:
                        fj.no_corresponde(alm, ctx, f["id"], hoja_k, motivo)
                        _aviso(st, "Marcada: no corresponde.")
                    except Exception as exc:
                        _error(st, exc)
    else:
        st.caption(f"La completa {h['rol'].lower()}.")
        if datos and fila:
            with st.expander("Ver lo cargado", expanded=False):
                lectura(st, h["campos"], datos)

    _boton_pdf(st, f"{f['id']}_{hoja_k}", "PDF de esta hoja",
               lambda: fp.pdf_hoja(f, hoja_k, datos, profs=profs, fila=fila, firma=fj.firma_de_hoja(alm, fila),
                                   logo=logo),
               f"Foja_{f['numero']}_{hoja_k}.pdf")


def _foja(st: Any, alm: Any, ctx: fj.Contexto, foja_id: str, logo: Any) -> None:
    f = fj.foja(alm, foja_id)
    if not f or not ctx.ve_foja(f):
        st.session_state.pop(f"{K}_foja", None)
        return
    st.session_state[f"{K}_foja"] = foja_id
    hojas = fj.hojas_de(alm, foja_id)
    est = fj.estado_foja(f, hojas)
    hechas, firmadas, total = fj.avance(hojas)
    st.divider()
    st.markdown(f"### N° {f['numero']} · {f['paciente']}")
    st.markdown(f"{fj.fecha_ar(f['fecha'])} {f.get('hora', '')} · {f.get('procedimiento', '')} · "
                f"**{ICONO_FOJA.get(est, est)}** · {hechas}/{total} hojas listas · {firmadas} firmadas")
    if est == fj.ANULADA:
        st.error(f"Anulada: {f['anulada_motivo']}")
    if est == fj.FACTURADA:
        st.info(f"Facturada el {fj.fecha_ar(f['facturada_el'])}" + (f" · {f['factura_nota']}" if f.get("factura_nota") else ""))

    opciones = [PACIENTE_Y_EQUIPO] + fh.ORDEN
    etiquetas = {PACIENTE_Y_EQUIPO: "👤 Paciente y equipo"}
    for k in fh.ORDEN:
        etiquetas[k] = f"{ICONO_HOJA.get(fj.estado_hoja(hojas.get(k), k), '')} {fh.hoja(k)['titulo']}"
    kh = f"{K}_hoja_{foja_id}"
    if kh not in st.session_state:
        st.session_state[kh] = PACIENTE_Y_EQUIPO if len(fj.paciente_datos(f)) <= 6 else next(
            (k for k in fh.ORDEN if ctx.edita_hoja(f, k) and fj.estado_hoja(hojas.get(k), k) in (fj.SIN_EMPEZAR, fj.BORRADOR)),
            PACIENTE_Y_EQUIPO)
    sel = st.pills("Hoja", opciones, key=kh, format_func=lambda k: etiquetas[k], label_visibility="collapsed") \
        or PACIENTE_Y_EQUIPO
    if sel == PACIENTE_Y_EQUIPO:
        _paciente_y_equipo(st, alm, ctx, f, logo)
    else:
        _hoja(st, alm, ctx, f, sel, hojas.get(sel), logo)

    st.divider()
    c1, c2, c3 = st.columns(3)
    with c1:
        _boton_pdf(st, f"foja_{foja_id}", "Foja completa (imprimir / facturar)", lambda: fp.pdf_foja(alm, f, logo=logo),
                   f"Foja_quirurgica_{f['numero']}.pdf")
    if ctx.administra and est != fj.ANULADA:
        with c2.popover("Facturación", icon=":material/request_quote:", use_container_width=True):
            if est == fj.FACTURADA:
                if st.button("Deshacer «facturada»", key=f"{K}_desfac_{foja_id}"):
                    try:
                        fj.marcar_facturada(alm, ctx, foja_id, "", deshacer=True)
                        _aviso(st, "Listo.")
                    except Exception as exc:
                        _error(st, exc)
            else:
                if est != fj.FIRMADA_FOJA:
                    st.warning("La foja todavía no está completa y firmada.")
                nota = st.text_input("N° de factura / nota", key=f"{K}_fac_n_{foja_id}")
                if st.button("Marcar facturada", key=f"{K}_fac_{foja_id}", type="primary"):
                    try:
                        fj.marcar_facturada(alm, ctx, foja_id, nota)
                        _aviso(st, "Foja marcada como facturada.")
                    except Exception as exc:
                        _error(st, exc)
    if ctx.es_admin and est != fj.ANULADA:
        with c3.popover("Anular foja", icon=":material/delete:", use_container_width=True):
            motivo = st.text_input("Motivo", key=f"{K}_anu_m_{foja_id}")
            if st.button("Anular", key=f"{K}_anu_{foja_id}", type="primary"):
                try:
                    fj.anular_foja(alm, ctx, foja_id, motivo)
                    _aviso(st, "Foja anulada.")
                except Exception as exc:
                    _error(st, exc)
    if ctx.administra:
        with st.expander("Historial de la foja", icon=":material/history:"):
            hist = alm.leer(fj.T_HIST)
            hist = hist[hist["foja_id"] == foja_id].sort_values("fecha", ascending=False)
            if hist.empty:
                st.caption("Sin movimientos.")
            else:
                st.dataframe(hist.assign(hoja=hist["hoja"].map(lambda k: fh.POR_CLAVE[k]["titulo"]
                                                                if k in fh.POR_CLAVE else ("Paciente" if k else "")))
                             [["fecha", "usuario", "hoja", "accion", "detalle"]]
                             .rename(columns=str.capitalize), hide_index=True, use_container_width=True)


# ---------------------------------------------------------------------------
# Nueva foja
# ---------------------------------------------------------------------------
def _nueva(st: Any, alm: Any, ctx: fj.Contexto, leer_agenda: Callable[[], pd.DataFrame]) -> None:
    if not (ctx.administra or ctx.rol == fh.CIRUJANO):
        st.info("Las fojas las abre administración o el cirujano.")
        return
    hoy = fj.hoy()
    try:
        agenda = leer_agenda()
    except Exception:
        agenda = pd.DataFrame()
    turnos = fj.turnos_sin_foja(fj.turnos_agenda(agenda, hoy - timedelta(days=7), hoy + timedelta(days=14)),
                                fj.fojas(alm))
    st.markdown("##### Desde la Agenda Quirófano")
    if turnos.empty:
        st.caption("No hay turnos sin foja entre la semana pasada y las próximas dos semanas.")
    else:
        vista = pd.DataFrame({"Fecha": turnos["fecha"].map(fj.fecha_ar), "Hora": turnos["hora_inicio"],
                              "Paciente": turnos["paciente"], "Procedimiento": turnos["procedimiento"],
                              "Médico": turnos["medico"], "Obra social": turnos["obra_social"]})
        sel = st.dataframe(vista, hide_index=True, use_container_width=True, on_select="rerun",
                           selection_mode="single-row", key=f"{K}_turnos")
        filas = list(getattr(getattr(sel, "selection", None), "rows", []) or []) if sel is not None else []
        if filas:
            t = turnos.iloc[filas[0]].to_dict()
            if st.button(f"Abrir foja de {t['paciente']}", type="primary", key=f"{K}_abrir_turno",
                         icon=":material/note_add:"):
                try:
                    nueva = fj.crear_foja(alm, ctx, t)
                    st.session_state[f"{K}_foja"] = nueva["id"]
                    st.session_state[f"{K}_ir_a"] = "Fojas"
                    _aviso(st, f"Foja N° {nueva['numero']} abierta.")
                except Exception as exc:
                    _error(st, exc)
    st.markdown("##### Sin turno en la Agenda")
    profs = fj.profesionales(alm, solo_activos=True)
    cir = profs[profs["rol"] == fh.CIRUJANO]
    with st.form(f"{K}_nueva_mano", border=True):
        c1, c2, c3 = st.columns([2, 1, 1])
        paciente = c1.text_input("Paciente (apellido y nombre)")
        fecha_v = c2.date_input("Fecha", value=hoy, format="DD/MM/YYYY")
        hora_v = c3.time_input("Hora", value=None, step=300)
        c1, c2 = st.columns([2, 1])
        proc = c1.text_input("Procedimiento")
        medico = c2.selectbox("Cirujano", list(cir["id"]), index=None, placeholder="Elegir",
                              format_func=lambda x: dict(zip(cir["id"], cir["nombre"])).get(x, x))
        ok = st.form_submit_button("Abrir foja", type="primary", icon=":material/note_add:")
    if ok:
        try:
            nueva = fj.crear_foja(alm, ctx, None, paciente=paciente, fecha=fecha_v, hora=fj.a_hora(hora_v),
                                  procedimiento=proc, cirujano=medico or "")
            st.session_state[f"{K}_foja"] = nueva["id"]
            st.session_state[f"{K}_ir_a"] = "Fojas"
            _aviso(st, f"Foja N° {nueva['numero']} abierta.")
        except Exception as exc:
            _error(st, exc)


# ---------------------------------------------------------------------------
# Firmas
# ---------------------------------------------------------------------------
def _firmas(st: Any, alm: Any, ctx: fj.Contexto, logo: Any) -> None:
    profs = fj.profesionales(alm)
    if ctx.es_admin:
        firmantes = profs[profs["rol"] != fh.ADMINISTRACION]
        if firmantes.empty:
            st.info("Cargá el equipo en «Equipo».")
            return
        ids = list(firmantes["id"])
        pid = st.selectbox("Profesional", ids, index=ids.index(ctx.pid) if ctx.pid in ids else 0,
                           format_func=lambda x: dict(zip(firmantes["id"], firmantes["nombre"] + " · " + firmantes["rol"])).get(x, x),
                           key=f"{K}_firm_prof")
    elif ctx.prof:
        pid = ctx.pid
    else:
        st.info("Esta sección es para los profesionales que firman.")
        return
    prof = fj.prof_por_id(alm, pid, profs)
    if prof and not fj.solo_digitos(prof.get("cuil")):
        st.warning(f"Falta el CUIL de {fj.nombre_prof(prof)} en «Equipo»: sin él no se puede controlar que la firma "
                   "sea suya.")

    pend = fj.pendientes_de_firma(alm, pid)
    st.markdown(f"##### Para firmar · {len(pend)}")
    if pend.empty:
        st.caption("No hay hojas confirmadas esperando tu firma.")
    else:
        tabla = pd.DataFrame({"Firmar": True, "N°": pend["numero"], "Fecha": pend["fecha"].map(fj.fecha_ar),
                              "Paciente": pend["paciente"], "Hoja": pend["titulo"]})
        ed = st.data_editor(tabla, hide_index=True, use_container_width=True, key=f"{K}_pend_{pid}",
                            disabled=["N°", "Fecha", "Paciente", "Hoja"],
                            column_config={"Firmar": st.column_config.CheckboxColumn("Firmar", width="small")})
        elegidas = [hid for hid, x in zip(pend["id"], ed["Firmar"]) if bool(x)]
        if st.button(f"Armar PDF para firmar · {len(elegidas)} hoja(s)", type="primary", disabled=not elegidas,
                     key=f"{K}_armar_{pid}", icon=":material/draw:"):
            try:
                lote, pdf = fj.crear_lote(alm, ctx, pid, elegidas,
                                          lambda codigo, hs: fp.pdf_lote(alm, codigo, hs, logo=logo))
                st.session_state[f"{K}_pdf_lote_{lote['id']}"] = pdf
                _aviso(st, f"PDF {lote['id']} armado: bajalo, firmalo y subilo.")
            except Exception as exc:
                _error(st, exc)

    lt = fj.lotes(alm, pid)
    abiertos = lt[lt["estado"] == "Pendiente"]
    for lote in abiertos.to_dict("records"):
        n = len([x for x in lote["hojas"].split(",") if x])
        with st.container(border=True):
            st.markdown(f"**{lote['id']}** · {n} hoja(s) · armado el {fj.fecha_ar(lote['creado_el'])} "
                        f"{lote['creado_el'][11:16]}")
            st.markdown(f"1 · Bajá el PDF  2 · Firmalo en [firmar.gob.ar]({FIRMAR_URL}) (o con tu token)  "
                        "3 · Subí el PDF firmado")
            k = f"{K}_pdf_lote_{lote['id']}"
            if k not in st.session_state:
                if st.button("Preparar el PDF", key=f"{k}_prep", icon=":material/picture_as_pdf:"):
                    try:
                        st.session_state[k], _ = fj.leer_archivo(alm, lote["original_id"])
                        st.rerun()
                    except Exception as exc:
                        _error(st, exc)
            else:
                _descarga(st, st.session_state[k], f"{lote['id']}.pdf", f"{lote['id']}.pdf")
            arch = st.file_uploader("PDF firmado", type=["pdf"], key=f"{K}_subir_{lote['id']}")
            c1, c2 = st.columns([2, 1])
            if arch is not None and c1.button("Subir PDF firmado", type="primary", key=f"{K}_subir_b_{lote['id']}",
                                              icon=":material/verified:"):
                try:
                    r = fj.subir_firmado(alm, ctx, lote["id"], arch.name, arch.getvalue())
                    st.session_state.pop(k, None)
                    _aviso(st, f"Firma digital de {r['firmante']} verificada: {n} hoja(s) firmada(s).")
                except Exception as exc:
                    _error(st, exc)
            if c2.button("Descartar este PDF", key=f"{K}_desc_{lote['id']}"):
                try:
                    fj.anular_lote(alm, ctx, lote["id"])
                    st.session_state.pop(k, None)
                    _aviso(st, "PDF descartado: las hojas volvieron a «Para firmar».")
                except Exception as exc:
                    _error(st, exc)

    firmados = lt[lt["estado"] == "Firmado"]
    if len(firmados):
        st.markdown(f"##### Firmados · {len(firmados)}")
        st.dataframe(pd.DataFrame({
            "Documento": firmados["id"], "Firmado": firmados["firmado_el"], "Firmante": firmados["firmante"],
            "CUIL": firmados["cuil_firmante"], "Emisor": firmados["emisor"],
            "Hojas": firmados["hojas"].map(lambda x: len([y for y in x.split(",") if y])),
            "Control": firmados["verificacion"]}), hide_index=True, use_container_width=True)
        elegido = st.selectbox("Bajar un documento firmado", list(firmados["id"]), index=None,
                               key=f"{K}_bajar_firmado_{pid}", placeholder="Elegir")
        if elegido:
            fila = firmados[firmados["id"] == elegido].iloc[0]
            try:
                datos, _ = fj.leer_archivo(alm, fila["archivo_id"])
                _descarga(st, datos, f"{elegido}_firmado.pdf", f"{elegido} firmado")
            except Exception as exc:
                _error(st, exc)


# ---------------------------------------------------------------------------
# Equipo e historial
# ---------------------------------------------------------------------------
def _equipo(st: Any, alm: Any, ctx: fj.Contexto) -> None:
    df = fj.profesionales(alm)
    vista = df[["id", "nombre", "rol", "especialidad", "matricula", "cuil", "usuario", "activo"]].copy()
    vista["activo"] = ~vista["activo"].str.lower().isin(["no", "false", "0"])
    ed = st.data_editor(vista, key=f"{K}_equipo", num_rows="dynamic", hide_index=True, use_container_width=True,
                        column_config={
                            "id": None,
                            "nombre": st.column_config.TextColumn("Nombre (como va en el sello)", required=True),
                            "rol": st.column_config.SelectboxColumn("Rol", options=fh.ROLES, required=True),
                            "especialidad": st.column_config.TextColumn("Especialidad"),
                            "matricula": st.column_config.TextColumn("Matrícula", help="Ej.: MP 1234"),
                            "cuil": st.column_config.TextColumn("CUIL", help="El de su firma digital (11 números)."),
                            "usuario": st.column_config.TextColumn("Usuario de la app"),
                            "activo": st.column_config.CheckboxColumn("Activo"),
                        })
    if st.button("Guardar equipo", type="primary", key=f"{K}_equipo_g", icon=":material/save:"):
        try:
            n = fj.guardar_equipo_tabla(alm, ed, ctx.usuario)
            _aviso(st, f"Equipo guardado ({n}).")
        except Exception as exc:
            _error(st, exc)


def _historial(st: Any, alm: Any) -> None:
    h = alm.leer(fj.T_HIST)
    if h.empty:
        st.caption("Sin movimientos.")
        return
    fojas = fj.fojas(alm).set_index("id")
    h = h.sort_values("fecha", ascending=False).head(500)
    st.dataframe(pd.DataFrame({
        "Fecha": h["fecha"], "Usuario": h["usuario"], "Foja": h["foja_id"].map(fojas["numero"]).fillna(""),
        "Hoja": h["hoja"].map(lambda k: fh.POR_CLAVE[k]["titulo"] if k in fh.POR_CLAVE else ("Paciente" if k else "")),
        "Acción": h["accion"], "Detalle": h["detalle"]}), hide_index=True, use_container_width=True)


# ---------------------------------------------------------------------------
def render(st: Any, *, alm: Any, usuario: str, es_admin: bool, leer_agenda: Callable[[], pd.DataFrame],
           logo: Any = None) -> None:
    ctx = fj.contexto(alm, usuario, es_admin)
    aviso = st.session_state.pop(f"{K}_aviso", None)
    if aviso:
        st.success(aviso)
    secciones = ["Fojas", "Nueva foja"]
    if ctx.es_admin or ctx.prof:
        secciones.append("Mis firmas" if not ctx.es_admin else "Firmas")
    if ctx.es_admin:
        secciones += ["Equipo", "Historial"]
    ir_a = st.session_state.pop(f"{K}_ir_a", None)
    if ir_a in secciones:
        st.session_state[f"{K}_seccion"] = ir_a
        st.session_state.pop(f"{K}_tabla", None)
    if st.session_state.get(f"{K}_seccion") not in secciones:
        st.session_state[f"{K}_seccion"] = "Fojas"
    seccion = st.segmented_control("Sección", secciones, key=f"{K}_seccion", label_visibility="collapsed") or "Fojas"
    if ctx.prof is None and not ctx.es_admin:
        st.caption("Tu usuario no está en «Equipo»: entrás como administración.")
    if seccion == "Fojas":
        foja_id = _lista(st, alm, ctx)
        if foja_id:
            _foja(st, alm, ctx, foja_id, logo)
    elif seccion == "Nueva foja":
        _nueva(st, alm, ctx, leer_agenda)
    elif seccion in ("Mis firmas", "Firmas"):
        _firmas(st, alm, ctx, logo)
    elif seccion == "Equipo":
        _equipo(st, alm, ctx)
    elif seccion == "Historial":
        _historial(st, alm)
