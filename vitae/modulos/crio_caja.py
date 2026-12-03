"""Pagos de Criopreservación que llegan a Caja VMR como **solicitud** (Ramiro las acepta o las descarta).

- Efectivo: no pasa por acá (entra en Caja Administración con su recibo y llega a Caja VMR con la rendición).
- Mercado Pago, Transferencia u Otro con importe: aparecen en Caja VMR → «Solicitudes de Criopreservación».
  Destino sugerido: Mercado Pago → Caja VMR · Mercado Pago; Transferencia → «Banco Macro VMR (extracto)», que no
  escribe nada (Banco Macro VMR se carga sólo con su extracto; Ramiro, dic-2026); Otro → Caja VMR · Mercado Pago.
  Se puede cambiar al aceptar.
- Aceptar escribe el ingreso en la caja con ``[CRIO:<id del pago>]`` en observaciones (nunca dos veces) y anota el
  destino en el pago (``caja_destino``). Descartar sólo lo anota (``Descartada``): el pago sigue valiendo en crio.
- Sólo pagos cargados desde ``SOLICITUDES_DESDE`` (los anteriores ya se habían pasado a mano a las cajas).
"""
from __future__ import annotations

from typing import Any

import pandas as pd

from vitae.modulos import caja as cj
from vitae.modulos import criopreservacion as cr

SOLICITUDES_DESDE = "2026-11-30"
FORMAS_SOLICITUD = ("Mercado Pago", "Transferencia", "Otro")
DESCARTADA = "Descartada"
# nombre para mostrar → (pestaña, caja interna, medio)
DESTINOS: dict[str, tuple[str, str, str]] = {
    "Caja VMR · Mercado Pago": ("caja_vmr", cj.MERCADO_PAGO, "Mercado Pago"),
    "Caja VMR · Efectivo": ("caja_vmr", cj.EFECTIVO, "Efectivo"),
    "Banco Macro VMR (extracto)": ("", "", "Transferencia"),  # no se escribe: figura con el extracto del banco
}
SUGERIDO = {"Mercado Pago": "Caja VMR · Mercado Pago", "Transferencia": "Banco Macro VMR (extracto)",
            "Otro": "Caja VMR · Mercado Pago"}
TABLAS_DESTINO = sorted({v[0] for v in DESTINOS.values() if v[0]})


def ref(mov_id: str) -> str:
    return f"[CRIO:{mov_id}]"


def _en_caja(cajas: dict[str, pd.DataFrame | None]) -> set[str]:
    """Pagos de crio que ya están en alguna caja de destino (por la marca en observaciones)."""
    import re

    out: set[str] = set()
    for df in cajas.values():
        if isinstance(df, pd.DataFrame) and not df.empty:
            for c in df.columns:
                if "observ" in str(c).lower():
                    for v in df[c].astype(str):
                        out.update(re.findall(r"\[CRIO:([A-Za-z0-9\-]+)\]", v))
    return out


def solicitudes(raw_crio: pd.DataFrame | None, raw_mov: pd.DataFrame | None,
                cajas: dict[str, pd.DataFrame | None] | None = None) -> pd.DataFrame:
    m = cr.normalizar_mov(raw_mov)
    if "caja_destino" not in m.columns:
        m["caja_destino"] = ""
    imp = m["importe"].map(cr.numero)
    p = m[(m["tipo"] == cr.PAGO) & (m["estado"] != cr.ANULADO) & m["forma"].isin(FORMAS_SOLICITUD) & (imp > 0)
          & (m["anterior"] != "Sí")  # pago anterior (ya cobrado): no se pide en Caja VMR
          & (m["caja_destino"].map(cr._txt) == "") & (m["creado_el"].str[:10] >= SOLICITUDES_DESDE)
          & (m["usuario"] != cr.AUTOMATICO)]
    ya = _en_caja(cajas or {})
    p = p[~p["id"].isin(ya)]
    if p.empty:
        return pd.DataFrame(columns=["mov_id", "fecha", "paciente", "tipo_crio", "importe", "moneda", "cotizacion",
                                     "forma", "desde", "hasta", "sugerido", "usuario", "detalle"])
    crio = cr.normalizar(raw_crio).set_index("id") if raw_crio is not None else pd.DataFrame()
    filas = []
    for r in p.to_dict("records"):
        c = crio.loc[r["registro_id"]] if len(crio) and r["registro_id"] in crio.index else {}
        filas.append({"mov_id": r["id"], "fecha": r["fecha"], "paciente": cr._txt(c.get("paciente", "")) if len(c) else "",
                      "tipo_crio": cr._txt(c.get("tipo", "")) if len(c) else "", "importe": cr.numero(r["importe"]),
                      "moneda": r["moneda"] or "ARS", "cotizacion": cr.numero(r["cotizacion"]), "forma": r["forma"],
                      "desde": r["desde"], "hasta": r["hasta"], "sugerido": SUGERIDO.get(r["forma"], "Caja VMR · Mercado Pago"),
                      "usuario": r["usuario"], "detalle": r["detalle"]})
    return pd.DataFrame(filas).sort_values("fecha").reset_index(drop=True)


def _marcar(raw_mov: pd.DataFrame | None, mov_id: str, valor: str) -> pd.DataFrame:
    m = cr.normalizar_mov(raw_mov)
    if "caja_destino" not in m.columns:
        m["caja_destino"] = ""
    m.loc[m["id"] == mov_id, "caja_destino"] = valor
    return m


def aceptar(sol: dict[str, Any], destino: str, raw_caja: pd.DataFrame | None, raw_mov: pd.DataFrame | None, *,
            usuario: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """→ (caja de destino con el ingreso, movimientos de crio con el destino anotado)."""
    if destino not in DESTINOS:
        raise ValueError("Elegí dónde entra.")
    tabla, interna, medio = DESTINOS[destino]
    if not tabla:  # banco: sólo se anota en el pago
        return raw_caja, _marcar(raw_mov, sol["mov_id"], destino)
    if sol["mov_id"] in _en_caja({tabla: raw_caja}):
        return raw_caja, _marcar(raw_mov, sol["mov_id"], destino)
    unid = cr.unidad(sol["tipo_crio"]) if sol.get("tipo_crio") else "criopreservación"
    periodo = ""
    if sol.get("desde") and sol.get("hasta"):
        periodo = f" · {cr.fmt_fecha(sol['desde'])} al {cr.fmt_fecha(sol['hasta'])}"
    concepto = f"CRIOPRESERVACIÓN {sol['paciente']} · mantenimiento de {unid}{periodo}".strip()
    obs = " · ".join(x for x in (f"Criopreservación {ref(sol['mov_id'])}", cr._txt(sol.get("detalle"))) if x)
    base = raw_caja if isinstance(raw_caja, pd.DataFrame) else pd.DataFrame()
    out = cj.fila_nueva(base, fecha=sol["fecha"], concepto=concepto, entrada=float(sol["importe"]),
                        moneda=sol.get("moneda") or "ARS", medio=medio, observaciones=obs, caja=interna,
                        quien=usuario, categoria="Ingreso")
    if "tipo_movimiento" in out.columns:  # Banco Macro VMR (planilla vieja)
        out.iloc[-1, out.columns.get_loc("tipo_movimiento")] = "Crédito"
    return out, _marcar(raw_mov, sol["mov_id"], destino)


def descartar(raw_mov: pd.DataFrame | None, mov_id: str) -> pd.DataFrame:
    return _marcar(raw_mov, mov_id, DESCARTADA)


def render(st: Any, *, leer: Any, guardar: Any, usuario: str) -> None:
    """El recuadro de solicitudes arriba de Caja VMR (no se muestra si no hay)."""
    try:
        cajas = {t: leer(t) for t in TABLAS_DESTINO}
        sol = solicitudes(leer(cr.TABLA), leer(cr.TABLA_MOV), cajas)
    except Exception:
        return
    aviso = st.session_state.pop("crio_caja_aviso", None)
    if aviso:
        st.success(aviso)
    if sol.empty:
        return
    with st.expander(f"Solicitudes de Criopreservación · {len(sol)}", expanded=True, icon=":material/inbox:"):
        for r in sol.to_dict("records"):
            k = f"crio_sol_{r['mov_id']}"
            monto = cj.dinero(r["importe"], r["moneda"])
            c1, c2, c3, c4 = st.columns([3.2, 2, 1, 1])
            c1.markdown(f"**{r['paciente'] or 'Sin nombre'}** · {monto}  \n"
                        f"{cr.fmt_fecha(r['fecha'])} · {r['forma']} · {r['tipo_crio'] or 'crio'}"
                        + (f" · cubre al {cr.fmt_fecha(r['hasta'])}" if r.get("hasta") else "")
                        + (f" · cargó {r['usuario']}" if r.get("usuario") else ""))
            opciones = list(DESTINOS)
            destino = c2.selectbox("Entra en", opciones, index=opciones.index(r["sugerido"]), key=f"{k}_d",
                                   label_visibility="collapsed")
            if c3.button("Aceptar", key=f"{k}_ok", type="primary", use_container_width=True):
                from vitae.core import permisos

                tabla = DESTINOS[destino][0]
                try:
                    caja_n, mov_n = aceptar(r, destino, leer(tabla) if tabla else None, leer(cr.TABLA_MOV),
                                            usuario=usuario)
                    with permisos.sistema():
                        if tabla:
                            guardar(tabla, caja_n)
                        guardar(cr.TABLA_MOV, mov_n)
                    st.session_state["crio_caja_aviso"] = (
                        f"Ingreso de {r['paciente']} ({monto}) cargado en {destino}." if tabla else
                        f"Pago de {r['paciente']} ({monto}) anotado: figura en Banco Macro VMR con el extracto.")
                    st.rerun()
                except Exception as exc:
                    if type(exc).__name__ in {"RerunException", "StopException"}:
                        raise
                    st.error(f"No se pudo cargar ({type(exc).__name__}): {exc}")
            if c4.button("Descartar", key=f"{k}_no", use_container_width=True,
                         help="No entra en ninguna caja; el pago sigue registrado en Criopreservación."):
                from vitae.core import permisos

                try:
                    with permisos.sistema():
                        guardar(cr.TABLA_MOV, descartar(leer(cr.TABLA_MOV), r["mov_id"]))
                    st.session_state["crio_caja_aviso"] = "Solicitud descartada."
                    st.rerun()
                except Exception as exc:
                    if type(exc).__name__ in {"RerunException", "StopException"}:
                        raise
                    st.error(f"No se pudo guardar ({type(exc).__name__}): {exc}")
