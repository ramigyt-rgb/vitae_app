"""Pantalla de la Foja Quirúrgica (la lógica está en ``foja.py``; las partes, en ``foja_hojas.py``).

Secciones: Fojas (lista y cada foja: paciente y equipo + las cuatro partes, cada una con su PDF), Nueva foja (desde
la Agenda o a mano), Equipo (profesionales y su firma) e Historial (administradores).
"""
from __future__ import annotations

from datetime import date, time as dtime, timedelta
from typing import Any, Callable

import pandas as pd

from vitae.modulos import foja as fj
from vitae.modulos import foja_hojas as fh
from vitae.modulos import foja_pdf as fp

K = "fq"
ICONO_PARTE = {fj.SIN_EMPEZAR: "⚪", fj.BORRADOR: "✏️", fj.CONFIRMADA: "✅", fj.NO_CORRESPONDE: "➖"}
ICONO_FOJA = {fj.EN_CURSO: "✏️ En curso", fj.COMPLETA: "✅ Completa", fj.FACTURADA: "💲 Facturada",
              fj.ANULADA: "⛔ Anulada"}
PACIENTE_Y_EQUIPO = "paciente"


def _aviso(st: Any, texto: str) -> None:
    for k in [k for k in st.session_state if str(k).startswith(f"{K}_pdf_")]:
        del st.session_state[k]  # los PDF ya armados quedaron viejos
    st.session_state[f"{K}_aviso"] = texto
    st.rerun()


def _error(st: Any, exc: Exception) -> None:
    if type(exc).__name__ in {"RerunException", "StopException"}:
        raise exc
    st.error(str(exc) if isinstance(exc, fj.ErrorFoja) else f"No se pudo guardar ({type(exc).__name__}). Probá de nuevo.")


def _descarga(datos: bytes, nombre: str, etiqueta: str, mime: str = "application/pdf") -> None:
    """Compartir / descargar sin la descarga de Streamlit (en el iPhone fallaba)."""
    import streamlit.components.v1 as components

    from vitae.core.descarga import html_botones

    components.html(html_botones(datos, nombre, etiqueta, mime=mime, titulo=nombre), height=64)


def _boton_pdf(st: Any, w: Any, clave: str, etiqueta: str, generar: Callable[[], bytes], nombre: str) -> None:
    """El PDF se arma recién cuando se pide (no en cada vuelta de la pantalla)."""
    k = f"{K}_pdf_{clave}"
    if w.button(etiqueta, key=f"{k}_b", icon=":material/picture_as_pdf:", use_container_width=True):
        try:
            st.session_state[k] = generar()
        except Exception as exc:
            _error(st, exc)
    if st.session_state.get(k):
        if w is st:
            _descarga(st.session_state[k], nombre, nombre)
        else:
            with w:
                _descarga(st.session_state[k], nombre, nombre)


# ---------------------------------------------------------------------------
# Formularios a partir de la definición de las partes (grilla de 4 columnas)
# ---------------------------------------------------------------------------
def _ancho(c: dict[str, Any]) -> int:
    return int(c.get("ancho", 4 if c["t"] in ("largo", "multi", "tabla") else 1))


def _filas_de_campos(campos: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    filas, fila, usado = [], [], 0
    for c in campos:
        if c["t"] in ("titulo", "tabla"):
            if fila:
                filas.append(fila)
            filas.append([c])
            fila, usado = [], 0
            continue
        a = _ancho(c)
        if usado + a > 4:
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
        if col["t"] == "numero":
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
        elif col["t"] == "opcion":
            cfg[col["k"]] = st.column_config.SelectboxColumn(lab, options=col["op"])
        elif col["t"] == "hora":
            cfg[col["k"]] = st.column_config.TextColumn(lab, help="HH:MM", max_chars=5, width="small")
        else:
            cfg[col["k"]] = st.column_config.TextColumn(lab)
    return cfg


def _widget(w: Any, c: dict[str, Any], v: Any, key: str, deshabilitado: bool) -> Any:
    t, lab = c["t"], c["l"]
    if t == "texto":
        return w.text_input(lab, value=fj._txt(v), key=key, disabled=deshabilitado, help=c.get("ayuda"))
    if t == "largo":
        return w.text_area(lab, value=fj._txt(v), key=key, disabled=deshabilitado,
                           height=max(68, 24 * int(c.get("filas", 2)) + 20))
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
            valores[c0["k"]] = st.data_editor(_df_tabla(c0, datos.get(c0["k"]) or []), key=f"{key}_{c0['k']}",
                                              num_rows="dynamic", hide_index=True, use_container_width=True,
                                              column_config=_config_tabla(st, c0), disabled=deshabilitado)
            continue
        anchos = [_ancho(c) for c in fila]
        resto = 4 - sum(anchos)
        cols = st.columns(anchos + ([resto] if resto > 0 else []))
        for w, c in zip(cols, fila):
            valores[c["k"]] = _widget(w, c, datos.get(c["k"]), f"{key}_{c['k']}", deshabilitado)
    return valores


def lectura(st: Any, campos: list[dict[str, Any]], datos: dict[str, Any]) -> None:
    """La parte confirmada, para leer."""
    lineas = []
    for c in campos:
        v = datos.get(c["k"])
        if c["t"] == "tabla" and not c.get("en_linea"):
            if lineas:
                st.markdown("\n".join(lineas))
                lineas = []
            if v:
                st.markdown(f"**{c['l']}**")
                df = _df_tabla(c, v).rename(columns={col["k"]: col["l"] for col in c["cols"]})
                st.dataframe(df, hide_index=True, use_container_width=True)
        elif v not in (None, "", []):
            texto = fp.valor_txt(c, v).replace("\n", "  \n")
            lineas.append(f"**{c['l']}:** {texto}  ")
    if lineas:
        st.markdown("\n".join(lineas))


# ---------------------------------------------------------------------------
# Lista
# ---------------------------------------------------------------------------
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
    v = v[v["_estado"].isin(estados)] if estados else v[v["_estado"] != fj.ANULADA]
    if buscar:
        q = fj.norm(buscar)
        v = v[(v["paciente"].map(fj.norm) + " " + v["numero"] + " " + v["procedimiento"].map(fj.norm)).str.contains(
            q, regex=False)]
    nombre = dict(zip(profs["id"], profs["nombre"]))
    vista = pd.DataFrame({
        "N°": v["numero"], "Fecha": v["fecha"].map(fj.fecha_ar), "Hora": v["hora"], "Paciente": v["paciente"],
        "Procedimiento": v["procedimiento"],
        "Cirujano": [nombre.get(a) or b for a, b in zip(v["cirujano"], v["medico_agenda"])],
        "Anestesista": [nombre.get(a) or b for a, b in zip(v["anestesista"], v["anestesista_agenda"])],
        "Estado": v["_estado"].map(lambda e: ICONO_FOJA.get(e, e)),
        "Partes": [f"{h}/{t}" for h, t in zip(v["_hechas"], v["_total"])],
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
def _paciente_y_equipo(st: Any, alm: Any, ctx: fj.Contexto, f: dict[str, Any]) -> None:
    edita = ctx.edita_paciente(f)
    pac = fj.paciente_datos(f)
    anterior = fj.foja_anterior_mismo_paciente(alm, f) if edita else None
    if anterior and len(pac) <= 5 and st.button(
            f"Traer los datos del paciente de la foja N° {anterior['numero']} ({fj.fecha_ar(anterior['fecha'])})",
            key=f"{K}_traer_{f['id']}", icon=":material/history:"):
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
        c1, c2, c3, c4 = st.columns(4)
        fecha_v = c1.date_input("Fecha", value=fj.a_fecha(f.get("fecha")), format="DD/MM/YYYY", disabled=not edita,
                                key=f"{K}_eq_fecha_{f['id']}")
        h = fj.a_hora(f.get("hora"))
        hora_v = c2.time_input("Hora", value=dtime(int(h[:2]), int(h[3:])) if h else None, step=300,
                               disabled=not edita, key=f"{K}_eq_hora_{f['id']}")
        sala_v = c3.text_input("Quirófano", value=f.get("sala", ""), disabled=not edita, key=f"{K}_eq_sala_{f['id']}")
        tipo_v = c4.selectbox("Anestesia", fh.ANESTESIAS, index=fh.ANESTESIAS.index(f["tipo_anestesia"])
                              if f.get("tipo_anestesia") in fh.ANESTESIAS else None, disabled=not edita,
                              key=f"{K}_eq_tipo_{f['id']}", placeholder="Elegir")
        proc_v = st.text_input("Procedimiento", value=f.get("procedimiento", ""), disabled=not edita,
                               key=f"{K}_eq_proc_{f['id']}")
        equipo = {}
        cols = st.columns(len(fh.EQUIPO))
        for w, (k, lab, rol) in zip(cols, fh.EQUIPO):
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
            equipo[k] = w.selectbox(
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
        st.warning("Cargá primero el equipo (cirujanos y anestesistas) en «Equipo».")


def _parte(st: Any, alm: Any, ctx: fj.Contexto, f: dict[str, Any], k: str, fila: dict[str, Any] | None,
           logo: Any) -> None:
    p = fh.parte(k)
    est = fj.estado_hoja(fila)
    edita = ctx.edita_hoja(f, k)
    linea = [f"{ICONO_PARTE.get(est, '')} **{est}**", f"La completa el {p['rol'].lower()}"]
    if fila and fila.get("actualizado_el"):
        linea.append(f"{fila.get('actualizado_por')} · {fj.fecha_ar(fila['actualizado_el'])} "
                     f"{fila['actualizado_el'][11:16]}")
    st.markdown(" · ".join(linea))
    datos = fj.datos_hoja(alm, f, k, fila)

    if est == fj.NO_CORRESPONDE:
        st.info(f"No corresponde: {fila.get('motivo', '')}")
        if (edita or ctx.administra) and st.button("Volver a habilitar", key=f"{K}_hab_{f['id']}_{k}"):
            try:
                fj.no_corresponde(alm, ctx, f["id"], k, "", deshacer=True)
                _aviso(st, "Parte habilitada.")
            except Exception as exc:
                _error(st, exc)
        return
    if est == fj.CONFIRMADA:
        with st.container(border=True):
            lectura(st, p["campos"], datos)
        if ctx.es_admin or edita:
            with st.popover("Reabrir para corregir", icon=":material/lock_open:"):
                motivo = st.text_input("Motivo", key=f"{K}_reab_m_{f['id']}_{k}")
                if st.button("Reabrir", key=f"{K}_reab_{f['id']}_{k}", type="primary"):
                    try:
                        fj.reabrir(alm, ctx, f["id"], k, motivo)
                        _aviso(st, "Parte reabierta.")
                    except Exception as exc:
                        _error(st, exc)
    elif edita:
        kver = f"{K}_ver_{f['id']}_{k}"
        if kver not in st.session_state:
            st.session_state[kver] = (fila or {}).get("actualizado_el", "")
        with st.form(f"{K}_form_{f['id']}_{k}", border=True):
            vals = formulario(st, p["campos"], datos, f"{K}_h_{f['id']}_{k}")
            b1, b2 = st.columns(2)
            guardar = b1.form_submit_button("Guardar borrador", icon=":material/save:", use_container_width=True)
            confirmar = b2.form_submit_button("Confirmar", type="primary", icon=":material/task_alt:",
                                              use_container_width=True, help="Queda cerrada y con tu firma.")
        if guardar or confirmar:
            try:
                fj.guardar_hoja(alm, ctx, f["id"], k, vals, confirmar=bool(confirmar),
                                version=st.session_state.get(kver) if fila else None)
                st.session_state.pop(kver, None)
                _aviso(st, f"{p['titulo']}: confirmada." if confirmar else "Borrador guardado.")
            except Exception as exc:
                _error(st, exc)
        with st.popover("No corresponde", icon=":material/block:"):
            motivo = st.text_input("Motivo", key=f"{K}_nc_m_{f['id']}_{k}",
                                   placeholder="Ej.: anestesia local sin anestesista")
            if st.button("Marcar que no corresponde", key=f"{K}_nc_{f['id']}_{k}"):
                try:
                    fj.no_corresponde(alm, ctx, f["id"], k, motivo)
                    _aviso(st, "Marcada: no corresponde.")
                except Exception as exc:
                    _error(st, exc)
    else:
        st.caption(f"La completa el {p['rol'].lower()} de esta cirugía.")
        if fila:
            with st.container(border=True):
                lectura(st, p["campos"], datos)

    _boton_pdf(st, st, f"{f['id']}_{k}", f"PDF · {p['titulo']}", lambda: fp.pdf_parte(alm, f, k, logo=logo),
               f"{p['titulo']} {f['numero']}.pdf")


def _foja(st: Any, alm: Any, ctx: fj.Contexto, foja_id: str, logo: Any) -> None:
    f = fj.foja(alm, foja_id)
    if not f or not ctx.ve_foja(f):
        st.session_state.pop(f"{K}_foja", None)
        return
    st.session_state[f"{K}_foja"] = foja_id
    hojas = fj.hojas_de(alm, foja_id)
    est = fj.estado_foja(f, hojas)
    hechas, total = fj.avance(hojas)
    st.divider()
    st.markdown(f"### N° {f['numero']} · {f['paciente']}")
    st.markdown(f"{fj.fecha_ar(f['fecha'])} {f.get('hora', '')} · {f.get('procedimiento', '')} · "
                f"**{ICONO_FOJA.get(est, est)}** · {hechas}/{total} partes confirmadas")
    if est == fj.ANULADA:
        st.error(f"Anulada: {f['anulada_motivo']}")
    if est == fj.FACTURADA:
        st.info(f"Facturada el {fj.fecha_ar(f['facturada_el'])}" + (f" · {f['factura_nota']}" if f.get("factura_nota") else ""))

    c1, c2, c3 = st.columns(3)
    _boton_pdf(st, c1, f"foja_{foja_id}", "Foja completa (doble faz)", lambda: fp.pdf_foja(alm, f, logo=logo),
               f"Foja quirurgica {f['numero']}.pdf")
    _boton_pdf(st, c2, f"lado1_{foja_id}", "Carilla del cirujano", lambda: fp.pdf_lado(alm, f, 1, logo=logo),
               f"Foja {f['numero']} cirujano.pdf")
    _boton_pdf(st, c3, f"lado2_{foja_id}", "Carilla del anestesista", lambda: fp.pdf_lado(alm, f, 2, logo=logo),
               f"Foja {f['numero']} anestesista.pdf")

    opciones = [PACIENTE_Y_EQUIPO] + fh.ORDEN
    etiquetas = {PACIENTE_Y_EQUIPO: "👤 Paciente y equipo"}
    for k in fh.ORDEN:
        etiquetas[k] = f"{ICONO_PARTE.get(fj.estado_hoja(hojas.get(k)), '')} {fh.parte(k)['titulo']}"
    kh = f"{K}_hoja_{foja_id}"
    if kh not in st.session_state:
        propia = next((k for k in fh.ORDEN if ctx.edita_hoja(f, k) and not ctx.es_admin
                       and fj.estado_hoja(hojas.get(k)) in (fj.SIN_EMPEZAR, fj.BORRADOR)), None)
        st.session_state[kh] = propia or PACIENTE_Y_EQUIPO
    sel = st.pills("Parte", opciones, key=kh, format_func=lambda k: etiquetas[k], label_visibility="collapsed") \
        or PACIENTE_Y_EQUIPO
    if sel == PACIENTE_Y_EQUIPO:
        _paciente_y_equipo(st, alm, ctx, f)
    else:
        _parte(st, alm, ctx, f, sel, hojas.get(sel), logo)

    if ctx.administra and est != fj.ANULADA:
        st.divider()
        c1, c2, c3 = st.columns(3)
        with c1.popover("Facturación", icon=":material/request_quote:", use_container_width=True):
            if est == fj.FACTURADA:
                if st.button("Deshacer «facturada»", key=f"{K}_desfac_{foja_id}"):
                    try:
                        fj.marcar_facturada(alm, ctx, foja_id, "", deshacer=True)
                        _aviso(st, "Listo.")
                    except Exception as exc:
                        _error(st, exc)
            else:
                if est != fj.COMPLETA:
                    st.warning("Falta confirmar alguna parte.")
                nota = st.text_input("N° de factura / nota", key=f"{K}_fac_n_{foja_id}")
                if st.button("Marcar facturada", key=f"{K}_fac_{foja_id}", type="primary"):
                    try:
                        fj.marcar_facturada(alm, ctx, foja_id, nota)
                        _aviso(st, "Foja marcada como facturada.")
                    except Exception as exc:
                        _error(st, exc)
        with c2.popover("Historial", icon=":material/history:", use_container_width=True):
            hist = alm.leer(fj.T_HIST)
            hist = hist[hist["foja_id"] == foja_id].sort_values("fecha", ascending=False)
            if hist.empty:
                st.caption("Sin movimientos.")
            else:
                st.dataframe(pd.DataFrame({
                    "Fecha": hist["fecha"], "Usuario": hist["usuario"],
                    "Parte": hist["hoja"].map(lambda x: fh.POR_CLAVE[x]["titulo"] if x in fh.POR_CLAVE
                                              else ("Paciente" if x else "")),
                    "Acción": hist["accion"], "Detalle": hist["detalle"]}), hide_index=True, use_container_width=True)
        if ctx.es_admin:
            with c3.popover("Anular foja", icon=":material/delete:", use_container_width=True):
                motivo = st.text_input("Motivo", key=f"{K}_anu_m_{foja_id}")
                if st.button("Anular", key=f"{K}_anu_{foja_id}", type="primary"):
                    try:
                        fj.anular_foja(alm, ctx, foja_id, motivo)
                        _aviso(st, "Foja anulada.")
                    except Exception as exc:
                        _error(st, exc)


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
# Equipo (con la firma de cada uno) e historial
# ---------------------------------------------------------------------------
def _equipo(st: Any, alm: Any, ctx: fj.Contexto) -> None:
    df = fj.profesionales(alm)
    vista = df[["id", "nombre", "rol", "especialidad", "matricula", "usuario", "activo"]].copy()
    vista["activo"] = ~vista["activo"].str.lower().isin(["no", "false", "0"])
    vista.insert(6, "firma", df["firma_id"].map(lambda x: "✅" if fj._txt(x) else "—"))
    ed = st.data_editor(vista, key=f"{K}_equipo", num_rows="dynamic", hide_index=True, use_container_width=True,
                        disabled=["firma"],
                        column_config={
                            "id": None,
                            "nombre": st.column_config.TextColumn("Nombre (como va en el sello)", required=True),
                            "rol": st.column_config.SelectboxColumn("Rol", options=fh.ROLES, required=True),
                            "especialidad": st.column_config.TextColumn("Especialidad"),
                            "matricula": st.column_config.TextColumn("Matrícula", help="Ej.: MP 1234"),
                            "usuario": st.column_config.TextColumn("Usuario de la app"),
                            "firma": st.column_config.TextColumn("Firma", width="small"),
                            "activo": st.column_config.CheckboxColumn("Activo"),
                        })
    if st.button("Guardar equipo", type="primary", key=f"{K}_equipo_g", icon=":material/save:"):
        try:
            n = fj.guardar_equipo_tabla(alm, ed.drop(columns=["firma"], errors="ignore"), ctx.usuario)
            _aviso(st, f"Equipo guardado ({n}).")
        except Exception as exc:
            _error(st, exc)

    activos = df[~df["activo"].str.lower().isin(["no", "false", "0"])]
    if activos.empty:
        return
    st.markdown("##### Firma y sello")
    with st.container(border=True):
        c1, c2 = st.columns([1, 1])
        pid = c1.selectbox("Profesional", list(activos["id"]), key=f"{K}_firma_prof",
                           format_func=lambda x: dict(zip(activos["id"], activos["nombre"])).get(x, x))
        prof = fj.prof_por_id(alm, pid, df)
        actual = fj.imagen_firma(alm, prof)
        if actual:
            c1.image(actual, caption="Firma cargada", width=220)
        arch = c2.file_uploader("Foto o escaneo de la firma y el sello (sobre papel blanco)",
                                type=["png", "jpg", "jpeg"], key=f"{K}_firma_arch")
        if arch is not None:
            try:
                vista_previa = fj.limpiar_firma(arch.getvalue())
                c2.image(vista_previa, caption="Así va a salir en la foja", width=220)
            except fj.ErrorFoja as exc:
                c2.error(str(exc))
                vista_previa = None
            if vista_previa and c2.button("Guardar firma", type="primary", key=f"{K}_firma_g", icon=":material/draw:"):
                try:
                    fj.guardar_firma(alm, ctx, pid, arch.name, arch.getvalue())
                    _aviso(st, f"Firma de {fj.nombre_prof(prof)} guardada.")
                except Exception as exc:
                    _error(st, exc)
        if actual and c1.button("Quitar firma", key=f"{K}_firma_q"):
            try:
                fj.quitar_firma(alm, ctx, pid)
                _aviso(st, "Firma quitada.")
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
        "Parte": h["hoja"].map(lambda k: fh.POR_CLAVE[k]["titulo"] if k in fh.POR_CLAVE else ("Paciente" if k else "")),
        "Acción": h["accion"], "Detalle": h["detalle"]}), hide_index=True, use_container_width=True)


# ---------------------------------------------------------------------------
def render(st: Any, *, alm: Any, usuario: str, es_admin: bool, leer_agenda: Callable[[], pd.DataFrame],
           logo: Any = None) -> None:
    ctx = fj.contexto(alm, usuario, es_admin)
    aviso = st.session_state.pop(f"{K}_aviso", None)
    if aviso:
        st.success(aviso)
    secciones = ["Fojas", "Nueva foja"] + (["Equipo", "Historial"] if ctx.es_admin else [])
    ir_a = st.session_state.pop(f"{K}_ir_a", None)
    if ir_a in secciones:
        st.session_state[f"{K}_seccion"] = ir_a
        st.session_state.pop(f"{K}_tabla", None)
    if st.session_state.get(f"{K}_seccion") not in secciones:
        st.session_state[f"{K}_seccion"] = "Fojas"
    seccion = st.segmented_control("Sección", secciones, key=f"{K}_seccion", label_visibility="collapsed") or "Fojas"
    if seccion == "Fojas":
        foja_id = _lista(st, alm, ctx)
        if foja_id:
            _foja(st, alm, ctx, foja_id, logo)
    elif seccion == "Nueva foja":
        _nueva(st, alm, ctx, leer_agenda)
    elif seccion == "Equipo":
        _equipo(st, alm, ctx)
    elif seccion == "Historial":
        _historial(st, alm)
