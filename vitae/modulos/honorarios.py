"""Honorarios médicos = 20 % de lo facturado en Prácticas VMR, por médico.

Lo pidió Ramiro: la planilla de Honorarios médicos sale entera de Prácticas VMR y con eso se le liquida a cada
médico. Reglas:

- Una fila por práctica de VMR con médico e importe (no anulada; las que van en otra factura o en la
  aspiración no tienen importe propio y no generan honorario). Honorario = ``PORCENTAJE`` (20 %) del importe
  facturado de la práctica, para todos los médicos. Dólares aparte (``moneda``), nunca sumados a pesos.
- Se le debe al médico **cuando VMR cobra** (estado «Completo» de la práctica). Antes: «A liquidar» (no es
  deuda todavía).
- Lo pagado (``pagado``, ``fecha_pago``, ``liquidacion``, ``observaciones``) se conserva de una
  sincronización a otra por ``practica_ref`` (médico + paciente + procedimiento + fecha + obra social); si la
  práctica cambió, por médico + paciente + procedimiento. Lo cargado antes a mano: se reemplaza por lo de
  Prácticas y se respeta lo pagado; lo que tenía pagos y no coincide con ninguna práctica queda como
  histórico («Planilla anterior»), lo demás sale.
- ``estado``: «A liquidar» / «Pendiente» / «Pago parcial» / «Pagado». ``importe`` = honorario (así lo leen el
  Panel y Deuda total, que no cuentan lo «A liquidar»).
"""
from __future__ import annotations

import hashlib
import io
import re
import unicodedata
from datetime import date, datetime
from typing import Any, Callable

import pandas as pd

TABLA = "honorarios_medicos"
TABLA_PRACTICAS = "facturacion_vmr"
EMPRESA = "VMR"
PORCENTAJE = 20.0
ORIGEN = "Prácticas VMR"
ORIGEN_ANTERIOR = "Planilla anterior"
A_LIQUIDAR, PENDIENTE, PARCIAL, PAGADO = "A liquidar", "Pendiente", "Pago parcial", "Pagado"
COLUMNAS = ["id", "practica_ref", "fecha", "empresa", "medico", "paciente", "obra_social", "procedimiento",
            "numero_factura", "facturado", "porcentaje", "importe", "moneda", "estado_practica", "cobro_vmr",
            "estado", "pagado", "fecha_pago", "liquidacion", "observaciones", "origen"]
_PAGO = ("pagado", "fecha_pago", "liquidacion", "observaciones")
_TITULOS = {"DR", "DRA", "DOCTOR", "DOCTORA", "LIC", "LICENCIADA", "LICENCIADO"}


def _txt(v: Any) -> str:
    if v is None or (isinstance(v, float) and v != v):
        return ""
    t = str(v).strip()
    return "" if t.lower() in {"nan", "none", "nat"} else t


def _norm(v: Any) -> str:
    t = unicodedata.normalize("NFKD", _txt(v).upper())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]+", " ", t)).strip()


def medico_clave(v: Any) -> str:
    """«Dr. Adrián Char» / «CHAR ADRIAN» / «dr char» → mismas palabras ordenadas (sin Dr./Dra.)."""
    return " ".join(sorted(p for p in _norm(v).split() if p not in _TITULOS))


def es_del_profesional(medico: Any, profesional: str) -> bool:
    """El médico de la práctica es este profesional (por el apellido, la última palabra del nombre)."""
    partes = [p for p in _norm(profesional).split() if p not in _TITULOS]
    return bool(partes) and partes[-1] in set(_norm(medico).split())


def _num(v: Any) -> float:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v) if v == v else 0.0
    t = re.sub(r"[^0-9,.\-]", "", _txt(v))
    if not t:
        return 0.0
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return 0.0


def _f2(v: float) -> str:
    return f"{v:.2f}"


def normalizar(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip() for c in x.columns})
    for c in COLUMNAS:
        if c not in x.columns:
            x[c] = ""
    x = x[COLUMNAS + [c for c in x.columns if c not in COLUMNAS]].astype(object).where(lambda d: d.notna(), "")
    for c in x.columns:
        x[c] = x[c].map(_txt)
    return x.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Prácticas VMR → honorarios
# ---------------------------------------------------------------------------
def practicas(raw: pd.DataFrame | None) -> pd.DataFrame:
    """Prácticas VMR con médico e importe propio (como las lee el módulo de Prácticas)."""
    from vitae.modulos import facturacion as fx

    if not isinstance(raw, pd.DataFrame) or raw.empty:
        return pd.DataFrame()
    d, cols = fx._prepare_facturacion(raw)
    usd_col = next((c for c in d.columns if _norm(c).replace(" ", "_") in {"VALOR_USD", "IMPORTE_USD"}), None)
    d["_usd"] = d[usd_col].map(_num) if usd_col else 0.0
    d["_fecha_practica"] = d["_fecha_servicio"].combine_first(d["_fecha_dia"]).combine_first(d["_fecha_mes"]) \
        if "_fecha_dia" in d.columns else d["_fecha_servicio"].combine_first(d["_fecha_mes"])
    con_medico = d["_medico"].map(medico_clave).ne("") & ~d["_medico"].str.upper().str.contains("SIN M")
    con_importe = (d["_monto"] > 0) | (d["_usd"] > 0)
    return d[con_medico & con_importe & ~d["_cancelado"]].copy()


def _ref(medico: str, paciente: str, proc: str, fecha: Any, obra: str) -> str:
    f = pd.to_datetime(fecha, errors="coerce")
    base = "|".join([medico_clave(medico), _norm(paciente), _norm(proc), f.strftime("%Y-%m-%d") if pd.notna(f) else "",
                     _norm(obra)])
    return "PV-" + hashlib.sha1(base.encode()).hexdigest()[:12]


def _triple(medico: Any, paciente: Any, proc: Any) -> tuple[str, str, str]:
    return medico_clave(medico), _norm(paciente), _norm(proc)


def _estado(importe: float, pagado: float, cobrado_vmr: bool) -> str:
    if importe > 0 and pagado >= importe - 0.005:
        return PAGADO
    if not cobrado_vmr:
        return A_LIQUIDAR
    return PARCIAL if pagado > 0 else PENDIENTE


def sincronizar(raw_practicas: pd.DataFrame | None, raw_hon: pd.DataFrame | None) -> tuple[pd.DataFrame, bool]:
    """La planilla de honorarios armada desde Prácticas VMR, respetando lo pagado. → (tabla, cambió)."""
    viejo = normalizar(raw_hon)
    p = practicas(raw_practicas)
    filas = []
    vistos: dict[str, int] = {}
    for _, r in p.iterrows():
        ref = _ref(r["_medico"], r["_paciente"], r["_procedimiento"], r["_fecha_practica"], r["_obra_social"])
        vistos[ref] = vistos.get(ref, 0) + 1
        if vistos[ref] > 1:
            ref = f"{ref}-{vistos[ref]}"
        usd = float(r["_monto"]) <= 0 and float(r["_usd"]) > 0
        fact = float(r["_usd"] if usd else r["_monto"])
        f = r["_fecha_practica"]
        filas.append({"practica_ref": ref, "fecha": f.strftime("%Y-%m-%d") if pd.notna(f) else "", "empresa": EMPRESA,
                      "medico": _txt(r["_medico"]), "paciente": _txt(r["_paciente"]), "obra_social": _txt(r["_obra_social"]),
                      "procedimiento": _txt(r["_procedimiento"]), "numero_factura": _txt(r["_numero_factura"]),
                      "facturado": _f2(fact), "porcentaje": f"{PORCENTAJE:g}", "importe": _f2(round(fact * PORCENTAJE / 100, 2)),
                      "moneda": "USD" if usd else "ARS", "estado_practica": _txt(r["_estado_original"]),
                      "cobro_vmr": "SI" if bool(r["_completo"]) else "NO", "origen": ORIGEN,
                      "_fecha_pago_vmr": r["_fecha_pago"]})
    nuevo = pd.DataFrame(filas)
    # lo pagado: primero por la misma práctica; después por médico + paciente + procedimiento
    por_ref = {r: k for k, r in zip(viejo.index, viejo["practica_ref"]) if r}
    usados: set[int] = set()
    datos_pago: list[dict[str, str] | None] = []
    for _, n in nuevo.iterrows():
        k = por_ref.get(n["practica_ref"])
        datos_pago.append(None if k is None else {c: viejo.at[k, c] for c in _PAGO + ("estado", "id", "importe")})
        if k is not None:
            usados.add(k)
    libres = [k for k in viejo.index if k not in usados and viejo.at[k, "origen"] != ORIGEN_ANTERIOR]
    por_triple: dict[tuple[str, str, str], list[int]] = {}
    for k in libres:
        por_triple.setdefault(_triple(viejo.at[k, "medico"], viejo.at[k, "paciente"], viejo.at[k, "procedimiento"]), []).append(k)
    for i, (_, n) in enumerate(nuevo.iterrows()):
        if datos_pago[i] is not None:
            continue
        cand = [k for k in por_triple.get(_triple(n["medico"], n["paciente"], n["procedimiento"]), []) if k not in usados]
        if cand:
            k = cand[0]
            usados.add(k)
            datos_pago[i] = {c: viejo.at[k, c] for c in _PAGO + ("estado", "id", "importe")}
    salida = []
    for i, (_, n) in enumerate(nuevo.iterrows()):
        fila = {c: n.get(c, "") for c in COLUMNAS}
        dp = datos_pago[i] or {}
        fila["id"] = dp.get("id") or "HM-" + n["practica_ref"][3:]
        for c in _PAGO:
            fila[c] = dp.get(c, "")
        imp = _num(fila["importe"])
        pagado = _num(fila["pagado"])
        # en la planilla anterior «Pagado» sin monto = pagado entero
        if dp and not _txt(dp.get("pagado")) and _norm(dp.get("estado")) in {"PAGADO", "ABONADO", "CANCELADO", "SI"}:
            pagado = imp
            fila["pagado"] = _f2(imp)
        fila["estado"] = _estado(imp, pagado, n["cobro_vmr"] == "SI")
        salida.append(fila)
    # lo anterior con pagos que no coincide con ninguna práctica: queda como histórico
    for k in viejo.index:
        if k in usados:
            continue
        v = viejo.loc[k]
        pago = _num(v["pagado"]) > 0 or _norm(v["estado"]) in {"PAGADO", "ABONADO", "CANCELADO"}
        if v["origen"] == ORIGEN_ANTERIOR or (v["origen"] != ORIGEN and pago):
            fila = {c: v.get(c, "") for c in COLUMNAS}
            fila["origen"] = ORIGEN_ANTERIOR
            fila["id"] = fila["id"] or "HM-A" + hashlib.sha1("|".join(map(str, v.values)).encode()).hexdigest()[:10]
            fila["empresa"] = fila["empresa"] or EMPRESA
            fila["moneda"] = fila["moneda"] or "ARS"
            if not _num(fila["pagado"]) and pago:
                fila["pagado"] = fila["importe"]
            fila["estado"] = PAGADO
            salida.append(fila)
    out = pd.DataFrame(salida, columns=COLUMNAS) if salida else pd.DataFrame(columns=COLUMNAS)
    out = normalizar(out).sort_values(["fecha", "medico"], ascending=[False, True], kind="mergesort").reset_index(drop=True)
    cambio = not _iguales(viejo, out)
    return out, cambio


def _iguales(a: pd.DataFrame, b: pd.DataFrame) -> bool:
    if len(a) != len(b):
        return False
    ka = a[COLUMNAS].sort_values(["id"]).reset_index(drop=True)
    kb = b[COLUMNAS].sort_values(["id"]).reset_index(drop=True)
    return ka.equals(kb)


def sincronizar_planilla(leer: Callable[[str], pd.DataFrame], guardar: Callable[[str, pd.DataFrame], Any]
                         ) -> pd.DataFrame:
    """Arma la planilla desde Prácticas VMR y la guarda sólo si cambió."""
    nuevo, cambio = sincronizar(leer(TABLA_PRACTICAS), leer(TABLA))
    if cambio:
        guardar(TABLA, nuevo)
    return nuevo


# ---------------------------------------------------------------------------
# Cuentas
# ---------------------------------------------------------------------------
def preparar(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = normalizar(raw)
    from vitae.core.helpers import leer_fechas_ar

    x["_fecha"] = leer_fechas_ar(x["fecha"])
    x["_fecha_pago"] = leer_fechas_ar(x["fecha_pago"])
    for c in ("facturado", "importe", "pagado"):
        x[f"_{c}"] = x[c].map(_num).astype(float)
    x["_moneda"] = x["moneda"].where(x["moneda"] != "", "ARS")
    x["_a_liquidar"] = (x["estado"] == A_LIQUIDAR).astype(bool)
    x["_devengado"] = x["_importe"].where(~x["_a_liquidar"], 0.0)
    x["_saldo"] = (x["_devengado"] - x["_pagado"]).clip(lower=0).where(~x["_a_liquidar"], 0.0)
    x["_medico_clave"] = x["medico"].map(medico_clave)
    x["_mes"] = x["_fecha"].dt.strftime("%Y-%m").fillna("")
    return x


def nombre_medico(x: pd.DataFrame) -> dict[str, str]:
    """Clave → el nombre como más se escribe."""
    return {k: g["medico"].value_counts().index[0] for k, g in x.groupby("_medico_clave")}


def por_medico(x: pd.DataFrame) -> pd.DataFrame:
    ars = x[x["_moneda"] == "ARS"]
    if ars.empty:
        return pd.DataFrame()
    nom = nombre_medico(ars)
    g = ars.groupby("_medico_clave").agg(Prácticas=("id", "count"), Facturado=("_facturado", "sum"),
                                         Devengado=("_devengado", "sum"), Pagado=("_pagado", "sum"),
                                         Saldo=("_saldo", "sum"),
                                         **{"A liquidar": ("_importe", lambda s: float(s[ars.loc[s.index, "_a_liquidar"]].sum()))})
    g = g.reset_index()
    g.insert(0, "Médico", g["_medico_clave"].map(nom))
    return g.drop(columns=["_medico_clave"]).sort_values(["Saldo", "Devengado"], ascending=False).reset_index(drop=True)


def resumen(x: pd.DataFrame) -> dict[str, Any]:
    ars = x[x["_moneda"] == "ARS"]
    usd = x[x["_moneda"] == "USD"]
    return {"devengado": float(ars["_devengado"].sum()), "pagado": float(ars["_pagado"].sum()),
            "saldo": float(ars["_saldo"].sum()), "a_liquidar": float(ars.loc[ars["_a_liquidar"], "_importe"].sum()),
            "facturado": float(ars["_facturado"].sum()), "practicas": int(len(x)),
            "medicos_saldo": int(ars.loc[ars["_saldo"] > 0, "_medico_clave"].nunique()),
            "saldo_usd": float(usd["_saldo"].sum()), "a_liquidar_usd": float(usd.loc[usd["_a_liquidar"], "_importe"].sum())}


def del_profesional(x: pd.DataFrame, profesional: str) -> pd.DataFrame:
    return x[x["medico"].map(lambda m: es_del_profesional(m, profesional))]


def pagar(raw: pd.DataFrame | None, ids: list[str], fecha_pago: Any, liquidacion: str = "") -> tuple[pd.DataFrame, int]:
    """Marca pagado el saldo de los honorarios elegidos (sólo los que ya se deben: VMR cobró)."""
    x = normalizar(raw)
    p = preparar(x)
    sel = x["id"].isin(ids) & (p["_saldo"] > 0)
    fe = pd.to_datetime(fecha_pago, errors="coerce")
    for k in x.index[sel]:
        x.at[k, "pagado"] = _f2(_num(x.at[k, "importe"]))
        x.at[k, "fecha_pago"] = fe.strftime("%Y-%m-%d") if pd.notna(fe) else date.today().strftime("%Y-%m-%d")
        x.at[k, "liquidacion"] = _txt(liquidacion)
        x.at[k, "estado"] = PAGADO
    return x, int(sel.sum())


def deshacer_pago(raw: pd.DataFrame | None, ids: list[str]) -> tuple[pd.DataFrame, int]:
    x = normalizar(raw)
    sel = x["id"].isin(ids) & (x["origen"] == ORIGEN)
    for k in x.index[sel]:
        x.at[k, "pagado"], x.at[k, "fecha_pago"], x.at[k, "liquidacion"] = "", "", ""
        x.at[k, "estado"] = _estado(_num(x.at[k, "importe"]), 0.0, x.at[k, "cobro_vmr"] == "SI")
    return x, int(sel.sum())


def excel_liquidacion(x: pd.DataFrame, medico: str) -> bytes:
    buf = io.BytesIO()
    d = x.sort_values("_fecha")
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        pd.DataFrame({"Fecha": d["_fecha"].dt.strftime("%d/%m/%Y"), "Paciente": d["paciente"],
                      "Obra social": d["obra_social"], "Procedimiento": d["procedimiento"], "N° factura": d["numero_factura"],
                      "Moneda": d["_moneda"], "Facturado": d["_facturado"], "%": d["porcentaje"], "Honorario": d["_importe"],
                      "VMR cobró": d["cobro_vmr"], "Estado": d["estado"], "Pagado": d["_pagado"],
                      "Fecha de pago": d["_fecha_pago"].dt.strftime("%d/%m/%Y"), "Liquidación": d["liquidacion"]}
                     ).to_excel(w, sheet_name=re.sub(r"[^A-Za-z0-9 ]", "", medico)[:30] or "Liquidación", index=False)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
def _pesos(v: float) -> str:
    s = f"{abs(float(v or 0)):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"-$ {s}" if float(v or 0) < 0 else f"$ {s}"


def _tarjetas(st: Any, items: list[tuple]) -> None:
    from vitae.modulos import facturacion_medicos as fm

    fm._tarjetas(st, items)


def _tabla(st: Any, df: pd.DataFrame, plata: list[str]) -> None:
    from vitae.modulos import facturacion_medicos as fm

    fm._tabla_pesos(st, df, plata)


def detalle(x: pd.DataFrame) -> pd.DataFrame:
    d = x.sort_values("_fecha", ascending=False)
    return pd.DataFrame({"Fecha": d["_fecha"].dt.strftime("%d/%m/%Y"), "Médico": d["medico"], "Paciente": d["paciente"],
                         "Obra social": d["obra_social"], "Procedimiento": d["procedimiento"], "N° factura": d["numero_factura"],
                         "Facturado": d["_facturado"], "Honorario": d["_importe"], "Moneda": d["_moneda"],
                         "VMR cobró": d["cobro_vmr"].map({"SI": "Sí", "NO": "No"}).fillna(""), "Estado": d["estado"],
                         "Pagado": d["_pagado"], "Fecha de pago": d["_fecha_pago"].dt.strftime("%d/%m/%Y")})


def render(st: Any, *, leer: Callable[[str], pd.DataFrame], guardar: Callable[[str, pd.DataFrame], Any],
           usuario: str = "", hoy: date | None = None) -> None:
    hoy = hoy or date.today()
    aviso = st.session_state.pop("hon_aviso", None)
    if aviso:
        st.success(aviso)
    try:
        raw = sincronizar_planilla(leer, guardar)
    except Exception as exc:
        st.error(f"No pude armar los honorarios desde Prácticas VMR ({type(exc).__name__}).")
        raw = leer(TABLA)
    x = preparar(raw)
    if x.empty:
        st.info("Todavía no hay prácticas de VMR con médico e importe.")
        return
    k = resumen(x)
    _tarjetas(st, [("A pagar a los médicos", _pesos(k["saldo"]), f"{k['medicos_saldo']} médicos · VMR ya cobró"),
                   ("A liquidar cuando VMR cobre", _pesos(k["a_liquidar"]), "todavía no se les debe", "#C7798F"),
                   ("Pagado", _pesos(k["pagado"]), "", "#6E9C3A"),
                   (f"Honorarios ({PORCENTAJE:g} % de lo facturado)", _pesos(k["devengado"] + k["a_liquidar"]),
                    f"sobre {_pesos(k['facturado'])} facturado")])
    if k["saldo_usd"] or k["a_liquidar_usd"]:
        st.caption(f"En dólares: a pagar US$ {k['saldo_usd']:,.2f} · a liquidar US$ {k['a_liquidar_usd']:,.2f}"
                   .replace(",", "X").replace(".", ",").replace("X", "."))
    secciones = ["A pagar por médico", "Liquidar", "A liquidar cuando VMR cobre", "Detalle"]
    sec = st.segmented_control("Sección", secciones, default=secciones[0], key="hon_seccion",
                               label_visibility="collapsed") or secciones[0]
    nom = nombre_medico(x)
    if sec == "A pagar por médico":
        t = por_medico(x)
        if len(t):
            _tabla(st, t, ["Facturado", "Devengado", "Pagado", "Saldo", "A liquidar"])
    elif sec == "Liquidar":
        claves = sorted(nom, key=lambda c: (-float(x.loc[x["_medico_clave"] == c, "_saldo"].sum()), nom[c]))
        c1, c2 = st.columns([2, 1])
        clave = c1.selectbox("Médico", claves, format_func=nom.get, key="hon_liq_medico")
        fe = c2.date_input("Fecha de pago", value=hoy, format="DD/MM/YYYY", key="hon_liq_fecha")
        m = x[x["_medico_clave"] == clave]
        deb = m[m["_saldo"] > 0].sort_values("_fecha")
        if deb.empty:
            st.success(f"No se le debe nada a {nom[clave]}.")
        else:
            v = pd.DataFrame({"id": deb["id"], "Pagar": True, "Fecha": deb["_fecha"].dt.strftime("%d/%m/%Y"),
                              "Paciente": deb["paciente"], "Procedimiento": deb["procedimiento"],
                              "Facturado": deb["_facturado"], "Honorario": deb["_saldo"], "Moneda": deb["_moneda"]})
            ed = st.data_editor(v, hide_index=True, use_container_width=True, key=f"hon_liq_ed_{clave}",
                                column_order=[c for c in v.columns if c != "id"],
                                disabled=[c for c in v.columns if c != "Pagar"],
                                column_config={"Facturado": st.column_config.NumberColumn("Facturado", format="localized"),
                                               "Honorario": st.column_config.NumberColumn("Honorario", format="localized")})
            sel = ed[ed["Pagar"].fillna(False).astype(bool)]
            total = float(sel.loc[sel["Moneda"] == "ARS", "Honorario"].sum())
            liq = st.text_input("Liquidación / comprobante", key="hon_liq_ref", placeholder="Por ejemplo, transferencia del 05/12")
            if st.button(f"Pagar {len(sel)} honorario(s) · {_pesos(total)}", type="primary", disabled=sel.empty,
                         key="hon_liq_ok"):
                nuevo, n = pagar(leer(TABLA), list(sel["id"]), fe, liq)
                guardar(TABLA, nuevo)
                st.session_state["hon_aviso"] = f"{n} honorario(s) de {nom[clave]} pagados."
                st.rerun()
        st.download_button(f"Liquidación de {nom[clave]} (Excel)", data=excel_liquidacion(m, nom[clave]),
                           file_name=f"honorarios_{re.sub(r'[^A-Za-z0-9]+', '_', nom[clave])}_{hoy:%Y%m%d}.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           key="hon_liq_xls", on_click="ignore", icon=":material/download:")
        pagadas = m[(m["_pagado"] > 0) & (m["origen"] == ORIGEN)].sort_values("_fecha_pago", ascending=False)
        if len(pagadas):
            with st.expander(f"Pagados ({len(pagadas)}) · deshacer un pago"):
                elegido = st.selectbox("Pago", list(pagadas["id"]), key="hon_desh_sel", format_func=lambda i: (
                    lambda r: f"{r['_fecha_pago']:%d/%m/%Y} · {r['paciente']} · {r['procedimiento']} · {_pesos(r['_pagado'])}"
                    if pd.notna(r["_fecha_pago"]) else f"{r['paciente']} · {r['procedimiento']}")(pagadas.set_index("id").loc[i]))
                if st.button("Deshacer el pago", key="hon_desh_ok"):
                    nuevo, n = deshacer_pago(leer(TABLA), [elegido])
                    guardar(TABLA, nuevo)
                    st.session_state["hon_aviso"] = "Pago deshecho."
                    st.rerun()
    elif sec == "A liquidar cuando VMR cobre":
        a = x[x["_a_liquidar"]]
        if a.empty:
            st.success("No hay honorarios esperando que VMR cobre.")
        else:
            _tabla(st, detalle(a), ["Facturado", "Honorario", "Pagado"])
    else:
        c1, c2 = st.columns(2)
        quien = c1.selectbox("Médico", ["Todos"] + sorted(nom.values()), key="hon_det_medico")
        estado = c2.selectbox("Estado", ["Todos", PENDIENTE, PARCIAL, A_LIQUIDAR, PAGADO], key="hon_det_estado")
        d = x if quien == "Todos" else x[x["medico"].map(medico_clave) == medico_clave(quien)]
        d = d if estado == "Todos" else d[d["estado"] == estado]
        _tabla(st, detalle(d), ["Facturado", "Honorario", "Pagado"])
