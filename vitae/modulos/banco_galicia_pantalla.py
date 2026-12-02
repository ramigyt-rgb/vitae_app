"""Banco Galicia VM → «Pagos a proveedores»: cada transferencia a un proveedor del extracto se vincula con sus facturas
de Proveedores VM (la lógica está en ``banco_galicia.py``)."""
from __future__ import annotations

import hashlib
import json
from typing import Any

import pandas as pd

from vitae.modulos import banco_galicia as bg
from vitae.modulos import banco_macro as bm

_COLOR = {"Sin registrar": "🟡", bg.REGISTRADO: "🟢", bg.REVISADO: "⚪"}


def _leer(leer: Any, tabla: str) -> pd.DataFrame | None:
    try:
        x = leer(tabla)
        return x if isinstance(x, pd.DataFrame) else None
    except Exception:
        return None


def render_pagos(st: Any, ctx: dict[str, Any], m: pd.DataFrame, raw_banco: pd.DataFrame | None) -> None:
    from vitae.modulos import banco_macro_pantalla as bmp
    from vitae.modulos import cuenta_corriente as cc
    from vitae.modulos import cuenta_corriente_pagos as ccp

    leer, cu = ctx["leer"], ctx["cu"]
    K = cu.k
    pagos_banco = _leer(leer, bg.TABLA_PAGOS)
    cc_raw = _leer(leer, bg.TABLA_PROVEEDORES)
    pagos_cc = _leer(leer, ccp.tabla_pagos(bg.TABLA_PROVEEDORES))
    cc_d = cc.normalizar(cc_raw)
    p = bg.pagos_proveedores(m, pagos_banco, raw_banco)
    if p.empty:
        st.info("No hay pagos a proveedores en el extracto.")
        return
    sin = p[p["estado"] == "Sin registrar"]
    bmp._kpis([("Sin registrar", str(len(sin)), bm.pesos(float(sin["importe"].sum())), "#C9A227"),
               ("Registrados en Proveedores VM", str(int((p["estado"] == bg.REGISTRADO).sum())),
                bm.pesos(float(p.loc[p["estado"] == bg.REGISTRADO, "importe"].sum())), "#2F7D4F"),
               ("Revisados", str(int((p["estado"] == bg.REVISADO).sum())), "", "#8A7F85")])
    p = pd.concat([p[p["estado"] == "Sin registrar"].sort_values("fecha"),
                   p[p["estado"] != "Sin registrar"].sort_values("fecha", ascending=False)]).reset_index(drop=True)
    st.dataframe(pd.DataFrame({"Fecha": p["fecha"].dt.strftime("%d/%m/%Y"), "A quién": p["quien"], "CUIT": p["cuit"],
                               "Importe": p["importe"], "Estado": [f"{_COLOR.get(e, '')} {e}" for e in p["estado"]],
                               "Proveedor": p["proveedor"]}),
                 hide_index=True, use_container_width=True, column_config=bmp._dinero(st, "Importe"),
                 height=min(80 + 35 * len(p), 420))
    etiquetas = {k: f"{f:%d/%m} · {q} · {bm.pesos(v)} · {e}" for k, f, q, v, e in
                 zip(p["clave"], p["fecha"], p["quien"], p["importe"], p["estado"])}
    clave = st.selectbox("Pago", list(etiquetas), format_func=etiquetas.get, key=f"{K}_pp_sel")
    pago = p[p["clave"] == clave].iloc[0]
    mov = m[m["clave"] == clave].iloc[0].to_dict()
    k = f"{K}_pp_{hashlib.md5(clave.encode()).hexdigest()[:10]}"
    with st.container(border=True):
        st.markdown(f"**{pago['quien'] or 'Proveedor'}** · CUIT {pago['cuit'] or '—'} · {pago['fecha']:%d/%m/%Y} · "
                    f"**{bm.pesos(pago['importe'])}**")
        if pago["estado"] == "Sin registrar":
            _registrar(st, ctx, k, mov, pago, cc_raw, cc_d, pagos_cc, raw_banco, pagos_banco)
        else:
            _registrado(st, ctx, k, pago, cc_raw, pagos_cc, raw_banco, pagos_banco)


def _registrar(st: Any, ctx: dict[str, Any], k: str, mov: dict[str, Any], pago: pd.Series, cc_raw: Any,
               cc_d: pd.DataFrame, pagos_cc: Any, raw_banco: Any, pagos_banco: Any) -> None:
    from vitae.modulos import banco_macro_pantalla as bmp
    from vitae.modulos import cuenta_corriente_pagos as ccp

    proveedores = sorted({p_ for p_ in cc_d["proveedor"] if p_}, key=bm._norm) if len(cc_d) else []
    if not proveedores:
        st.info("No hay proveedores cargados en Proveedores VM.")
    else:
        sug = bg.sugerir_proveedor(pago["quien"], pago["cuit"], proveedores, pagos_banco)
        prov = st.selectbox("Proveedor en Proveedores VM", proveedores,
                            index=proveedores.index(sug) if sug in proveedores else None,
                            placeholder="Elegí el proveedor", key=f"{k}_prov")
        if prov:
            f = bg.facturas_proveedor(cc_d, prov)
            if f.empty:
                st.info(f"{prov} no tiene facturas en pesos con saldo en Proveedores VM.")
            else:
                elegidas = set(bg.sugerir_facturas(f, float(pago["importe"])))
                base = pd.DataFrame({"Incluir": f["id"].isin(elegidas), "Factura": f["comprobante"],
                                     "Fecha": pd.to_datetime(f["fecha"], errors="coerce").dt.strftime("%d/%m/%Y"),
                                     "Saldo": f["saldo"], "Pagado": f["saldo"]})
                ed = st.data_editor(base, key=f"{k}_ed_{bm._norm(prov)}", hide_index=True, use_container_width=True,
                                    disabled=["Factura", "Fecha", "Saldo"],
                                    column_config={"Incluir": st.column_config.CheckboxColumn("Incluir"),
                                                   **bmp._dinero(st, "Saldo"),
                                                   "Pagado": st.column_config.NumberColumn("Pagado", min_value=0.0,
                                                                                           format="localized")})
                sel = ed[ed["Incluir"].fillna(False).astype(bool)]
                ids = list(f.loc[sel.index, "id"])
                total = float(sel["Pagado"].fillna(0).sum())
                dif = float(pago["importe"]) - total
                st.markdown(f"Facturas: **{len(sel)}** · {bm.pesos(total)} · "
                            + (f"**falta asignar {bm.pesos(dif)}**" if abs(dif) > 1 else "cuadra con el banco"))
                if st.button("Registrar el pago en Proveedores VM", type="primary", key=f"{k}_ok",
                             icon=":material/task_alt:", disabled=not ids or abs(dif) > 1, use_container_width=True):
                    elegidas_d = {i: float(v or 0) for i, v in zip(ids, sel["Pagado"])}
                    n_cc, n_pc, n_banco, n_pb, err = bg.registrar_pago(cc_raw, pagos_cc, raw_banco, pagos_banco, mov,
                                                                       prov, elegidas_d, usuario=ctx["usuario"])
                    if err:
                        st.error(err)
                        return
                    bmp._guardar(st, ctx, [(bg.TABLA_PROVEEDORES, n_cc),
                                           (ccp.tabla_pagos(bg.TABLA_PROVEEDORES), n_pc),
                                           (bg.TABLA, n_banco), (bg.TABLA_PAGOS, n_pb)],
                                 f"Pago a {prov}: {len(elegidas_d)} factura(s) pagadas en Proveedores VM.")
    with st.expander("No es de Proveedores VM"):
        nota = st.text_input("Qué es", key=f"{k}_nota")
        if st.button("Marcar revisado", key=f"{k}_rev"):
            pb, err = bg.revisar_pago(pagos_banco, mov, nota, usuario=ctx["usuario"])
            if err:
                st.error(err)
                return
            bmp._guardar(st, ctx, [(bg.TABLA_PAGOS, pb)], "Pago revisado.")


def _registrado(st: Any, ctx: dict[str, Any], k: str, pago: pd.Series, cc_raw: Any, pagos_cc: Any, raw_banco: Any,
                pagos_banco: Any) -> None:
    from vitae.modulos import banco_macro_pantalla as bmp
    from vitae.modulos import cuenta_corriente_pagos as ccp

    st.markdown(f"{pago['estado']}" + (f" · {pago['proveedor']}" if pago["proveedor"] else ""))
    if not pago["pago_id"]:  # registrado desde Proveedores VM: se ve y se deshace allá
        st.caption("Registrado desde Proveedores VM y conciliado con el banco.")
        return
    if pago["estado"] == bg.REGISTRADO:
        try:
            ids = json.loads(pago["detalle"] or "[]")
        except ValueError:
            ids = []
        pc = ccp.normalizar(pagos_cc)
        det = pc[pc["id"].isin(ids)]
        if len(det):
            st.dataframe(pd.DataFrame({"Factura": det["comprobante"], "Pagado": det["importe"].map(bm.numero)}),
                         hide_index=True, use_container_width=True, column_config=bmp._dinero(st, "Pagado"))
    if st.button("Deshacer", key=f"{k}_des", icon=":material/undo:"):
        n_cc, n_pc, n_banco, n_pb, err = bg.deshacer_pago(cc_raw, pagos_cc, raw_banco, pagos_banco, pago["pago_id"],
                                                          usuario=ctx["usuario"])
        if err:
            st.error(err)
            return
        pest = [(bg.TABLA_PAGOS, n_pb)]
        if pago["estado"] == bg.REGISTRADO:
            pest = [(bg.TABLA_PROVEEDORES, n_cc), (ccp.tabla_pagos(bg.TABLA_PROVEEDORES), n_pc), (bg.TABLA, n_banco)] + pest
        bmp._guardar(st, ctx, pest, "Listo: las facturas volvieron a tener saldo.")
