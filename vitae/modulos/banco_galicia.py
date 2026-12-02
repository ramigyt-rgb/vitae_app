"""Banco Galicia VM: el extracto del banco manda desde el 1/12/2026 (Ramiro, dic-2026).

- **Lectura** del Excel que baja el Galicia («Movimientos»: Fecha, Descripción, Origen, Débitos, Créditos, Grupo de
  Conceptos, Concepto, N° de terminal, Observaciones cliente, N° de comprobante, Leyendas adicionales 1 a 4, Tipo de
  movimiento, Saldo; del más viejo al más nuevo). Cada movimiento queda con el mismo formato que el Banco Macro VMR
  (``banco_macro``): fecha, referencia (N° de comprobante), causal (código del concepto), concepto (descripción · quién
  · detalle), importe con signo, saldo y rubro. Se reutiliza todo lo del Macro (importar sin duplicar, saldo inicial,
  huecos, conciliación, cobros de obras sociales, análisis).
- **Desde el 1/12/2026** (``DESDE``): lo anterior del archivo no se importa; lo cargado a mano en el módulo antes de esa
  fecha sigue contando (``fuente = Anterior``); lo cargado a mano desde esa fecha queda como previsto para conciliar.
- **Rubros** por el código del concepto del Galicia (impuestos, comisiones, ARCA, DGR, sueldos, servicios, tarjeta,
  pagos a proveedores, cobros de obras sociales, liquidaciones del Círculo Médico, transferencias recibidas y lo que
  viene de VMR, que es otra empresa).
- **Pagos a proveedores** («Trf Inmed Proveed»): se vinculan con Proveedores VM (``cuenta_corriente_vm``): se propone el
  proveedor (por CUIT si ya se eligió antes, si no por el nombre) y sus facturas; al confirmar se registra el pago por
  banco (``cuenta_corriente_pagos``) y queda conciliado con el movimiento del extracto.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from typing import Any

import pandas as pd

from vitae.modulos import banco_macro as bm

TABLA = "banco_galicia_vm"
TABLA_COBROS = "banco_galicia_cobros"
TABLA_PAGOS = "banco_galicia_pagos"
TABLA_PROVEEDORES = "cuenta_corriente_vm"
DESDE = pd.Timestamp("2026-12-01")
CUIT_VMR = "30712500006"  # Vitae Medicina Reproductiva: lo que entra de VMR no es ingreso de VM
COLS_PAGOS = ["id", "banco_clave", "fecha", "importe", "proveedor", "cuit", "pagos", "estado", "nota", "usuario",
              "creado_el", "anulado_por", "anulado_el"]
REGISTRADO, REVISADO, ANULADO = "Registrado", "Revisado", "Anulado"

_txt, _norm, numero = bm._txt, bm._norm, bm.numero

# Código del concepto del Galicia → rubro
_POR_CODIGO = {
    "907176": bm.R_LEY, "907376": bm.R_LEY,
    "907173": bm.R_IIBB,
    "907171": bm.R_IVA, "907172": bm.R_IVA,
    "907394": bm.R_COMISION,
    "907118": bm.R_INTERES,
    "907255": bm.R_ARCA,
    "907154": bm.R_TARJETA,
    "907139": bm.R_SUELDOS,
    "907104": bm.R_SERVICIOS,
    "907269": bm.R_PROVEEDOR, "907232": bm.R_PROVEEDOR,
    "917193": bm.R_OS,
    "917123": bm.R_CMS,
}


def rubro_de(codigo: Any, descripcion: Any, quien: Any, importe: float, cuit: str = "", cuit_empresa: str = "") -> str:
    c = _txt(codigo).split(" ")[0]
    d, q = _norm(descripcion), _norm(quien)
    if cuit and cuit_empresa and cuit == cuit_empresa:
        return bm.R_PROPIA
    if cuit == CUIT_VMR or q.startswith("vitae medicina"):
        return bm.R_VMR
    if c == "907213" or "deb autom" in d:  # débito automático: según a quién
        if q.startswith("afip") or q.startswith("arca"):
            return bm.R_ARCA
        if "dgr" in q or "rentas" in q:
            return bm.R_DGR
        return bm.R_SERVICIOS
    if c == "917123" and "circulo medico" not in q:  # servicio pago a proveedores de otra empresa: cobro
        return bm.R_OS if importe > 0 else bm.R_OTRO
    if c in _POR_CODIGO:
        return _POR_CODIGO[c]
    if "25413" in d:
        return bm.R_LEY
    if "ing brutos" in d or "sircreb" in d:
        return bm.R_IIBB
    if d.startswith("iva") or "percep iva" in d:
        return bm.R_IVA
    if "comision" in d:
        return bm.R_COMISION
    if "afip" in d:
        return bm.R_ARCA
    if "transf" in d or "trf" in d or "coelsa" in d:
        return bm.R_TR_IN if importe > 0 else bm.R_TR_OUT
    return bm.R_OTRO


def _cuit(*valores: Any) -> str:
    for v in valores:
        t = re.sub(r"\D", "", _txt(v).split(".")[0])
        if len(t) == 11:
            return t
    return ""


def _detalle(codigo: str, l1: str, l2: str, l3: str, l4: str) -> list[str]:
    """Lo que ayuda a reconocer el movimiento, según el tipo (sin CBU, N° de cuenta ni el banco de destino)."""
    def palabra(x: str) -> bool:
        return bool(x) and not re.fullmatch(r"[\d ]{6,}", x) and x.upper() not in ("VARIOS", "PROVEEDORES")

    if codigo in ("907269", "907232"):  # pago a proveedor: a quién y si es por facturas
        return [x for x in (l1, l3) if palabra(x)]
    if codigo == "907255":  # ARCA: el VEP
        return [x for x in (l2,) if x]
    if codigo == "917123":  # Círculo Médico u otro: quién y la liquidación
        return [x for x in (l1, re.sub(r"\s+", " ", l4)) if palabra(x)]
    if codigo == "907213":  # débito automático: a quién y qué
        return [x for x in (l1, l2, l3) if palabra(x)]
    if codigo == "907154":  # tarjeta
        return [x for x in (l2,) if x]
    return [x for x in (l1, l3) if palabra(x) and not x.upper().startswith("BANCO")]


def _filas(nombre: str, contenido: bytes) -> list[list[Any]]:
    return bm._filas(nombre, contenido)


def leer_extracto(nombre: str, contenido: bytes, *, desde: pd.Timestamp | None = DESDE,
                  cuit_empresa: str = "") -> dict[str, Any]:
    """→ mismo formato que ``banco_macro.leer_extracto`` (cuenta, moneda, movimientos en orden cronológico…).
    Sólo los movimientos desde ``desde`` (el 1/12/2026: lo anterior queda como estaba cargado a mano)."""
    out: dict[str, Any] = {"cuenta": "", "tipo": "Cuenta corriente", "moneda": "Pesos", "empresa": "Vitae Medical",
                           "cuit_empresa": cuit_empresa, "descarga": "", "movimientos": pd.DataFrame(), "error": "",
                           "anteriores": 0, "desde_archivo": pd.NaT}
    m_cta = re.search(r"C[CA][_ ]?(\d{6,})", nombre or "", re.I)
    out["cuenta"] = m_cta.group(1) if m_cta else ""
    try:
        filas = _filas(nombre, contenido)
    except Exception as exc:
        out["error"] = f"No pude abrir el archivo ({type(exc).__name__})."
        return out
    enc, cols = None, {}
    for i, f in enumerate(filas):
        textos = [_norm(v) for v in f]
        if "fecha" in textos and "saldo" in textos and ("debitos" in textos or "creditos" in textos):
            enc = i
            for j, t in enumerate(textos):
                for k, nom in (("fecha", "fecha"), ("descripcion", "descripcion"), ("debitos", "debitos"),
                               ("creditos", "creditos"), ("grupo", "grupo de conceptos"), ("concepto", "concepto"),
                               ("comprobante", "numero de comprobante"), ("l1", "leyendas adicionales 1"),
                               ("l2", "leyendas adicionales 2"), ("l3", "leyendas adicionales 3"),
                               ("l4", "leyendas adicionales 4"), ("saldo", "saldo"), ("tipo", "tipo de movimiento"),
                               ("origen", "origen"), ("obs", "observaciones cliente")):
                    if t == nom:
                        cols.setdefault(k, j)
            break
    if enc is None or not {"fecha", "descripcion", "debitos", "creditos", "saldo"} <= set(cols):
        out["error"] = "No encontré la tabla de movimientos del Galicia (Fecha, Descripción, Débitos, Créditos, Saldo)."
        return out
    movs = []
    for f in filas[enc + 1:]:
        def val(k: str) -> Any:
            j = cols.get(k)
            return f[j] if j is not None and j < len(f) else ""
        fe = bm._fecha(val("fecha"))
        if pd.isna(fe):
            continue
        imp = round(numero(val("creditos")) - numero(val("debitos")), 2)
        desc = re.sub(r"\s+", " ", _txt(val("descripcion")))
        l1, l2, l3, l4 = (re.sub(r"\s+", " ", _txt(val(k))) for k in ("l1", "l2", "l3", "l4"))
        codigo = _txt(val("concepto")).split(" - ")[0].strip()
        cuit = _cuit(l2, l4) if codigo not in ("907176", "907376", "907173", "907171", "907172") else ""
        concepto = " · ".join([desc] + _detalle(codigo, l1, l2, l3, l4))
        ref = _txt(val("comprobante")).split(".")[0]
        movs.append({"fecha": fe, "referencia": ref, "causal": codigo, "concepto": concepto, "importe": imp,
                     "saldo": round(numero(val("saldo")), 2), "quien": l1, "cuit": cuit, "leyenda": l3,
                     "rubro": rubro_de(codigo, desc, l1, imp, cuit, cuit_empresa)})
    if not movs:
        out["error"] = "El archivo no tiene movimientos."
        return out
    m = pd.DataFrame(movs)
    if len(m) > 1 and m["fecha"].iloc[0] > m["fecha"].iloc[-1]:  # por si viene del más nuevo al más viejo
        m = m.iloc[::-1].reset_index(drop=True)
    out["desde_archivo"] = m["fecha"].min()
    if desde is not None:
        out["anteriores"] = int((m["fecha"] < desde).sum())
        m = m[m["fecha"] >= desde].reset_index(drop=True)
    if m.empty:
        out["error"] = f"El archivo no tiene movimientos desde el {desde:%d/%m/%Y}."
        return out
    m["hijo"] = False
    m["clave"] = [bm.clave(r) for r in m.to_dict("records")]
    out["movimientos"] = m
    return out


def marcar_anteriores(raw: pd.DataFrame | None, desde: pd.Timestamp = DESDE) -> pd.DataFrame:
    """Lo cargado a mano antes del corte sigue contando (``fuente = Anterior``); lo de después queda como previsto."""
    from vitae.modulos import caja as cj

    out = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    if out.empty:
        return out
    if bm.COL_FUENTE not in out.columns:
        out[bm.COL_FUENTE] = ""
    d = cj.preparar(out[~bm.es_extracto(out)])
    antes = d.index[d["_fecha"].notna() & (d["_fecha"] < desde)]
    sin_fuente = out.loc[antes, bm.COL_FUENTE].map(_txt) == ""
    out.loc[sin_fuente[sin_fuente].index, bm.COL_FUENTE] = bm.ANTERIOR
    return out


def importar(raw: pd.DataFrame | None, leido: dict[str, Any], *, usuario: str, ahora: str = ""
             ) -> tuple[pd.DataFrame, int]:
    """Como el Macro, y además deja contando lo cargado a mano antes del 1/12/2026."""
    out, n = bm.importar(marcar_anteriores(raw), leido, usuario=usuario, ahora=ahora)
    return out, n


# ---------------------------------------------------------------------------
# Pagos a proveedores ↔ Proveedores VM
# ---------------------------------------------------------------------------
def normalizar_pagos(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    if len(x.columns) == 1 and _norm(x.columns[0]) == "sin datos":
        x = pd.DataFrame()
    for c in COLS_PAGOS:
        if c not in x.columns:
            x[c] = ""
    x = x[COLS_PAGOS].astype(object)
    for c in COLS_PAGOS:
        x[c] = x[c].map(_txt)
    return x[x["id"] != ""].reset_index(drop=True)


def _quien(concepto: Any) -> str:
    p = _txt(concepto).split(" · ")
    return p[1] if len(p) > 1 else ""


def pagos_proveedores(m: pd.DataFrame, pagos: pd.DataFrame | None, raw_banco: pd.DataFrame | None = None
                      ) -> pd.DataFrame:
    """Cada pago a proveedor del extracto con su estado: «Sin registrar», «Registrado» (en Proveedores VM, desde acá o
    desde Proveedores VM y conciliado) o «Revisado» (no es de Proveedores VM)."""
    cols = ["clave", "fecha", "importe", "quien", "cuit", "estado", "proveedor", "pago_id", "detalle"]
    x = m[(m["rubro"] == bm.R_PROVEEDOR) & (m["importe"] < 0)] if len(m) else m
    if x.empty:
        return pd.DataFrame(columns=cols)
    p = normalizar_pagos(pagos)
    p = p[p["estado"] != ANULADO]
    por = {r["banco_clave"]: r for r in p.to_dict("records")}
    # pagos registrados en Proveedores VM (anotados en el banco con [CC:…]) y conciliados con el extracto
    desde_cc: dict[str, str] = {}
    if isinstance(raw_banco, pd.DataFrame) and len(raw_banco):
        prev = bm.previstos(raw_banco)
        enl = bm.conciliar(m, prev)
        obs = prev.set_index("_i")["observaciones"] if len(prev) else pd.Series(dtype=str)
        conc = prev.set_index("_i")["concepto"] if len(prev) else pd.Series(dtype=str)
        for i, c in enl.items():
            if "[CC:" in _txt(obs.get(i, "")):
                desde_cc[c] = _txt(conc.get(i, ""))
    filas = []
    for r in x.to_dict("records"):
        a = por.get(r["clave"])
        estado = a["estado"] if a else (REGISTRADO if r["clave"] in desde_cc else "Sin registrar")
        filas.append({"clave": r["clave"], "fecha": r["fecha"], "importe": -float(r["importe"]),
                      "quien": _quien(r["concepto"]), "cuit": r["cuit"], "estado": estado,
                      "proveedor": a["proveedor"] if a else ("" if r["clave"] not in desde_cc else desde_cc[r["clave"]]),
                      "pago_id": a["id"] if a else "", "detalle": a["pagos"] if a else ""})
    return pd.DataFrame(filas, columns=cols)


def sugerir_proveedor(quien: str, cuit: str, proveedores: list[str], pagos: pd.DataFrame | None) -> str:
    """1) El que se eligió antes para ese CUIT; 2) el proveedor de Proveedores VM que más palabras comparte con el
    nombre del banco (sin «SA», «SRL»…)."""
    p = normalizar_pagos(pagos)
    p = p[(p["cuit"] == cuit) & (p["proveedor"] != "") & (p["estado"] == REGISTRADO)] if cuit else p.iloc[0:0]
    if len(p) and p.iloc[-1]["proveedor"] in proveedores:
        return p.iloc[-1]["proveedor"]
    ruido = {"s", "a", "sa", "srl", "sas", "sau", "u", "de", "la", "el", "y", "del"}
    nom = set(_norm(quien).split()) - ruido
    mejor, puntos = "", 0
    for prov in proveedores:
        toks = set(_norm(prov).split()) - ruido
        comun = len(toks & nom)
        if comun > puntos or (comun == puntos and comun and len(prov) < len(mejor)):
            mejor, puntos = prov, comun
    return mejor if puntos else ""


def facturas_proveedor(cc: pd.DataFrame, proveedor: str) -> pd.DataFrame:
    """Facturas «A pagar» en pesos del proveedor con saldo, de la más vieja a la más nueva."""
    cols = ["id", "fecha", "comprobante", "monto", "saldo"]
    if cc is None or cc.empty or not proveedor:
        return pd.DataFrame(columns=cols)
    x = cc[(cc["proveedor"].map(_norm) == _norm(proveedor)) & (cc["saldo"] > 0.004) & (cc["moneda"] == "ARS")
           & (cc["tipo"] != "A cobrar")]
    return x.sort_values("fecha")[cols].reset_index(drop=True)


def sugerir_facturas(f: pd.DataFrame, importe: float, tolerancia: float = 1.0) -> list[str]:
    g = pd.DataFrame({"numero": f["id"], "pendiente": f["saldo"]})
    return bm.sugerir_facturas(g, importe, tolerancia)


def registrar_pago(cc_d: pd.DataFrame, pagos_cc: pd.DataFrame | None, raw_banco: pd.DataFrame | None,
                   pagos_banco: pd.DataFrame | None, mov: dict[str, Any], proveedor: str, elegidas: dict[str, float], *,
                   usuario: str, ahora: str = ""
                   ) -> tuple[pd.DataFrame | None, pd.DataFrame | None, pd.DataFrame | None, pd.DataFrame | None, str]:
    """Registra en Proveedores VM el pago por banco de las facturas elegidas (id → importe) con la fecha del banco y
    lo deja conciliado con el movimiento del extracto. → (cuenta corriente, pagos de la cuenta corriente, banco, pagos
    del banco, error)."""
    from vitae.modulos import cuenta_corriente_pagos as ccp

    total = round(sum(float(v) for v in elegidas.values()), 2)
    pagado = round(-float(mov["importe"]), 2)
    if not elegidas:
        return None, None, None, None, "Elegí al menos una factura."
    if abs(total - pagado) > 1.0:
        return None, None, None, None, (f"Lo elegido ({bm.pesos(total)}) no coincide con lo que salió del banco "
                                        f"({bm.pesos(pagado)}).")
    nuevo_cc, nuevos_pagos, nuevas, n, err = ccp.registrar(
        cc_d, pagos_cc, {TABLA: raw_banco}, elegidas, tabla=TABLA_PROVEEDORES, fecha=mov["fecha"], forma=ccp.BANCO,
        usuario=usuario, ahora=ahora)
    if err or nuevo_cc is None:
        return None, None, None, None, err or "No se registró ningún pago."
    banco = nuevas.get(TABLA, raw_banco)
    ids = list(nuevos_pagos["id"].iloc[-n:]) if n else []
    for pid in ids:  # lo anotado en el banco por cada pago queda conciliado con el movimiento del extracto
        marca = banco.apply(lambda r: any(ccp.ref(pid) in _txt(v) for v in r), axis=1)
        for i in banco.index[marca]:
            banco = bm.marcar_conciliado(banco, int(i), mov["clave"])
    pb = normalizar_pagos(pagos_banco)
    fila = {"id": f"BP-{uuid.uuid4().hex[:10].upper()}", "banco_clave": mov["clave"],
            "fecha": pd.Timestamp(mov["fecha"]).strftime("%Y-%m-%d"), "importe": f"{pagado:.2f}", "proveedor": proveedor,
            "cuit": _txt(mov.get("cuit")), "pagos": json.dumps(ids), "estado": REGISTRADO, "nota": "",
            "usuario": usuario, "creado_el": ahora or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "anulado_por": "", "anulado_el": ""}
    pb = pd.concat([pb, pd.DataFrame([fila])], ignore_index=True)[COLS_PAGOS]
    from vitae.modulos import cuenta_corriente as cc

    return cc.para_guardar(nuevo_cc), nuevos_pagos, banco, pb, ""


def revisar_pago(pagos_banco: pd.DataFrame | None, mov: dict[str, Any], nota: str, *, usuario: str,
                 ahora: str = "") -> tuple[pd.DataFrame | None, str]:
    """El débito no es de Proveedores VM (o ya se registró de otra forma): queda revisado con una nota."""
    if not _txt(nota):
        return None, "Escribí qué es."
    pb = normalizar_pagos(pagos_banco)
    fila = {c: "" for c in COLS_PAGOS}
    fila.update({"id": f"BP-{uuid.uuid4().hex[:10].upper()}", "banco_clave": mov["clave"],
                 "fecha": pd.Timestamp(mov["fecha"]).strftime("%Y-%m-%d"), "importe": f"{-float(mov['importe']):.2f}",
                 "cuit": _txt(mov.get("cuit")), "estado": REVISADO, "nota": _txt(nota), "usuario": usuario,
                 "creado_el": ahora or datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
    return pd.concat([pb, pd.DataFrame([fila])], ignore_index=True)[COLS_PAGOS], ""


def deshacer_pago(cc_d: pd.DataFrame, pagos_cc: pd.DataFrame | None, raw_banco: pd.DataFrame | None,
                  pagos_banco: pd.DataFrame | None, pago_id: str, *, usuario: str, ahora: str = ""
                  ) -> tuple[Any, Any, Any, pd.DataFrame | None, str]:
    """Anula los pagos registrados desde el banco (las facturas vuelven a tener saldo) y la vinculación."""
    from vitae.modulos import cuenta_corriente_pagos as ccp

    pb = normalizar_pagos(pagos_banco)
    idx = pb.index[pb["id"] == pago_id]
    if not len(idx):
        return None, None, None, None, "No encontré el pago."
    i = idx[0]
    if pb.at[i, "estado"] == ANULADO:
        return None, None, None, None, "Ya estaba deshecho."
    cc, pc, banco = cc_d, pagos_cc, raw_banco
    if pb.at[i, "estado"] == REGISTRADO:
        try:
            ids = json.loads(pb.at[i, "pagos"] or "[]")
        except ValueError:
            ids = []
        for pid in ids:
            n_cc, n_pc, nuevas, err = ccp.anular(cc, pc, {TABLA: banco}, pid, usuario=usuario,
                                                 motivo="Deshecho desde Banco Galicia VM", ahora=ahora)
            if err:
                return None, None, None, None, err
            cc, pc = n_cc, n_pc
            banco = nuevas.get(TABLA, banco)
    pb.at[i, "estado"], pb.at[i, "anulado_por"] = ANULADO, usuario
    pb.at[i, "anulado_el"] = ahora or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(cc, pd.DataFrame) and pb.at[i, "pagos"] and "_clave" in cc.columns:
        from vitae.modulos import cuenta_corriente as cc_mod

        cc = cc_mod.para_guardar(cc)
    return cc, pc, banco, pb, ""


GALICIA = bm.Cuenta(nombre="Banco Galicia VM", banco="Banco Galicia", empresa="VM", tabla=TABLA,
                    tabla_cobros=TABLA_COBROS, practicas="facturacion_vm", arca="arca_vm", k="bgalicia",
                    lector=leer_extracto, archivo="Extracto del Banco Galicia (Movimientos, Excel)",
                    tipos=("xlsx", "xls", "csv"), rubros_cobro=(bm.R_OS, bm.R_CMS), proveedores=TABLA_PROVEEDORES,
                    tabla_pagos_banco=TABLA_PAGOS, caja="caja_vm",
                    secciones_extra=("Pagos a proveedores",), importador=importar, desde=DESDE)
