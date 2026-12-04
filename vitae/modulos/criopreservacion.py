"""Criopreservación (VMR): embriones, óvulos y semen en custodia y su mantenimiento anual.

Reglas (internas, no se muestran en pantalla):
- El mantenimiento vence a los **12 meses de la criopreservación** y después cada 12 meses.
- **IPS cubre el primer año**; las demás obras sociales sólo si se marca («primer año cubierto por la obra
  social»). Un pago por 6 meses cubre medio año (se prorratea el año); un pago a cuenta cubre la parte
  proporcional del año según el valor vigente.
- El valor del mantenimiento es uno solo para embriones, óvulos y semen (``crio_tarifas``, por fecha).
- Lo que se debe se calcula: cada año empezado sin cubrir es un mantenimiento, al valor de hoy.
- Pago en **efectivo** → entra solo en Caja Administración con su recibo (va en la rendición a Ramiro).
  Transferencia, obra social o sin cargo → sólo queda registrado acá (cómo se pagó).
- Cada crio tiene su historia: pagos, coberturas, descongelamientos (uso en TEC), descartes, donaciones,
  traslados, avisos a la paciente y cambios de datos (quién y cuándo). Nada se borra: se anula.
- Son datos de salud con nombre y DNI: ni Luz ni el Panel general ven nombres (el Panel, sólo cantidades).

Pestañas: ``criopreservacion`` (una fila por crio), ``crio_movimientos``, ``crio_tarifas``.
"""
from __future__ import annotations

import hashlib
import io
import math
import re
import unicodedata
import uuid
from datetime import date, datetime
from typing import Any, Callable
from urllib.parse import quote

import pandas as pd

TABLA = "criopreservacion"
TABLA_MOV = "crio_movimientos"
TABLA_TARIFAS = "crio_tarifas"
TABLA_MENSAJES = "crio_mensajes"
TABLA_PROTOCOLO = "crio_protocolo"
EMPRESA = "Vitae Medicina Reproductiva"

TIPOS_CRIO = ["Embriones", "Óvulos", "Semen"]
UNIDAD = {"Embriones": ("embrión", "embriones"), "Óvulos": ("óvulo", "óvulos"), "Semen": ("muestra", "muestras")}
PRIMER_ANIO = ["Obra social", "Pagado", "Sin cargo", "Debe", "Sin dato"]
VIGENTE, BAJA_PEND, FINALIZADA = "Vigente", "Baja pendiente", "Finalizada"
ESTADOS = [VIGENTE, BAJA_PEND, FINALIZADA]
AL_DIA, POR_VENCER, VENCIDA, SIN_DATOS = "Al día", "Por vencer", "Vencida", "Sin datos"
DIAS_AVISO = 60

PAGO, COBERTURA, AJUSTE = "Pago", "Cobertura obra social", "Ajuste de vencimiento"
DESCONGELAMIENTO, DESCARTE, DONACION, TRASLADO = "Descongelamiento", "Descarte", "Donación", "Traslado"
CONTACTO, NOTA = "Aviso a la paciente", "Nota"
CONTROL, DOCUMENTO, PROTOCOLO = "Control de tanque", "Documento", "Protocolo"
ESTA, NO_ESTA = "Está", "No está"
USOS = [DESCONGELAMIENTO, DESCARTE, DONACION, TRASLADO]
FORMAS = ["Efectivo", "Mercado Pago", "Transferencia", "Obra social", "Sin cargo", "Otro"]
MEDIOS = ["WhatsApp", "Mail", "Llamada", "En persona", "Otro"]
MONEDAS = ["ARS", "USD"]
ACTIVO, ANULADO = "Activo", "Anulado"

COLUMNAS = ["id", "tipo", "fecha_crio", "paciente", "pareja", "dni", "medico", "cantidad", "pgta", "obra_social",
            "telefono", "mail", "primer_anio", "cubierto_hasta", "estado", "motivo_estado", "observaciones",
            "planilla", "revisar", "hoja", "creado_por", "creado_el", "modificado_por", "modificado_el",
            "tanque", "canister", "goblet", "pajuelas", "dia", "calidad", "pgt_resultado", "ref"]
COL_MOV = ["id", "registro_id", "fecha", "tipo", "forma", "meses", "importe", "moneda", "cotizacion", "desde", "hasta",
           "cantidad", "medio", "detalle", "caja_id", "numero_recibo", "estado", "usuario", "creado_el",
           "anulado_por", "anulado_el", "motivo_anulacion", "resultado", "proximo", "ref", "caja_destino",
           "anterior"]  # anterior = «Sí»: pago ya cobrado antes, se carga sólo para dejar la crio al día
COL_TARIFAS = ["desde", "valor_anual", "usuario", "creado_el"]
COL_MENSAJES = ["etapa", "texto", "usuario", "creado_el"]
COL_PROTOCOLO = ["orden", "paso", "dias", "detalle", "usuario", "creado_el"]
DATOS_PAGO = "Datos de pago"  # se guarda en crio_mensajes como una etapa más
AUTOMATICO = "automático"  # usuario de lo que carga la app sola (Prácticas VMR, Agenda)
PROTOCOLO_SUGERIDO = [("Último aviso", 180, "Aviso formal de que el mantenimiento está impago."),
                      ("Carta documento", 365, "Intimación por escrito según lo que indique el abogado."),
                      ("Decisión de dirección", 730, "Qué hacer según el consentimiento firmado.")]
RESULTADOS_USO = ["Transferido", "No sobrevivió", "Embarazo positivo", "Negativo", "Otro"]

# Comunicación con las pacientes: en qué etapa está cada una (según los días que faltan para el vencimiento),
# qué mensaje le toca y qué respondió.
AVISO, RECORDATORIO, VENCIDO, DEUDA = "Aviso", "Recordatorio", "Vencido", "Deuda"
ETAPAS = [AVISO, RECORDATORIO, VENCIDO, DEUDA]
DESC_ETAPA = {AVISO: "Vence en 16 a 60 días", RECORDATORIO: "Vence en 15 días o menos",
              VENCIDO: "Venció hace menos de 3 meses", DEUDA: "Vencido hace más de 3 meses"}
ENVIADO, RESPONDIO, VA_A_PAGAR, DICE_PAGO = "Enviado", "Respondió", "Va a pagar", "Dice que ya pagó"
NO_CONTESTA, BAJA_RES, EQUIVOCADO = "No contesta", "Quiere dar de baja", "Dato equivocado"
RESULTADOS = [ENVIADO, RESPONDIO, VA_A_PAGAR, DICE_PAGO, NO_CONTESTA, BAJA_RES, EQUIVOCADO]
MENSAJES_BASE = {
    AVISO: ("Hola {nombre}, ¿cómo estás? Te escribimos de {clinica}. Te recordamos que el mantenimiento anual de "
            "{que} vence el {fecha}. El valor actual es de {valor_anual} por año (o {valor_6_meses} por 6 meses). "
            "Podés abonarlo en recepción o por transferencia.{datos_pago} ¡Muchas gracias!"),
    RECORDATORIO: ("Hola {nombre}, te escribimos de {clinica}. El mantenimiento anual de {que} vence el {fecha}. "
                   "Para mantenerlo al día podés abonar {valor_anual} por año o {valor_6_meses} por 6 meses, en "
                   "recepción o por transferencia.{datos_pago} Si ya lo abonaste, avisanos así lo registramos. ¡Gracias!"),
    VENCIDO: ("Hola {nombre}, te escribimos de {clinica}. El mantenimiento anual de {que} venció el {fecha}. "
              "Para regularizarlo, el valor actual es de {valor_anual} por año (o {valor_6_meses} por 6 meses).{datos_pago} "
              "Si tenés alguna duda o querés conversar sobre {que}, respondé este mensaje y te ayudamos."),
    DEUDA: ("Hola {nombre}, te escribimos de {clinica}. Tenemos pendiente el mantenimiento de {que} desde el "
            "{fecha} ({anios}, {deuda} al valor actual). Es importante que te comuniques con nosotros para "
            "regularizarlo o para indicarnos qué querés hacer con {que}.{datos_pago} Quedamos atentos."),
}
CAMPOS_MENSAJE = {"{nombre}": "nombre de la paciente", "{que}": "«tus embriones criopreservados» / óvulos / semen",
                  "{fecha}": "fecha de vencimiento", "{valor_anual}": "valor del año", "{valor_6_meses}": "valor de 6 meses",
                  "{deuda}": "lo que debe", "{anios}": "años que debe", "{clinica}": "Vitae Medicina Reproductiva",
                  "{datos_pago}": "«Datos para transferir: …» (si están cargados)"}
EDITABLES = {"tipo": "Tipo", "fecha_crio": "Fecha de crio", "paciente": "Paciente", "pareja": "Pareja", "dni": "DNI",
             "medico": "Médico", "cantidad": "Cantidad", "pgta": "PGTA", "obra_social": "Obra social",
             "telefono": "Teléfono", "mail": "Mail", "primer_anio": "Primer año", "observaciones": "Observaciones",
             "tanque": "Tanque", "canister": "Canister", "goblet": "Goblet", "pajuelas": "Pajuelas / varillas",
             "dia": "Día de desarrollo", "calidad": "Calidad", "pgt_resultado": "Resultado PGT"}
OS_CUBRE_PRIMER_ANIO = {"ips"}  # IPS cubre el primer año sin que haga falta marcarlo


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def _txt(v: Any) -> str:
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    t = re.sub(r"\s+", " ", str(v)).strip()
    return "" if t.lower() in {"nan", "none", "nat"} else t


def _norm(v: Any) -> str:
    t = unicodedata.normalize("NFKD", _txt(v).lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def numero(v: Any) -> float:
    from vitae.modulos.caja_administracion import numero as _n

    return _n(v)


_FECHA_RE = re.compile(r"(\d{1,2})\s*[/.\-]\s*(\d{1,3})\s*[/.\-]\s*(\d{2,4})")


def fecha(v: Any) -> pd.Timestamp:
    """La primera fecha que aparece (fecha de Excel, «VTO 5/1/26», «11/06/2019 12-6-19», «12.12.18»…)."""
    if isinstance(v, (date, datetime, pd.Timestamp)):
        return pd.Timestamp(v).normalize() if pd.notna(v) else pd.NaT
    if isinstance(v, (int, float)) and not isinstance(v, bool) and not pd.isna(v) and 20000 < float(v) < 80000:
        return (pd.Timestamp("1899-12-30") + pd.Timedelta(days=float(v))).normalize()
    t = _txt(v)
    if not t:
        return pd.NaT
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
    if m:
        try:
            return pd.Timestamp(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            return pd.NaT
    m = _FECHA_RE.search(t)
    if not m:
        return pd.NaT
    anio = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
    try:
        return pd.Timestamp(anio, int(m[2]), int(m[1]))
    except ValueError:
        return pd.NaT


def _num(s: pd.Series) -> pd.Series:
    return pd.Series([numero(v) for v in s], index=s.index, dtype=float)


def _fechas(s: pd.Series) -> pd.Series:
    return pd.to_datetime(pd.Series([fecha(v) for v in s], index=s.index, dtype=object))


def _iso(v: Any) -> str:
    f = fecha(v)
    return "" if pd.isna(f) else f.strftime("%Y-%m-%d")


def _ahora() -> str:
    from vitae.core import fecha as fx

    return fx.sello()


def _hoy() -> date:
    from vitae.core import fecha as fx

    return fx.hoy()


def dinero(v: float, moneda: str = "ARS", dec: int = 0) -> str:
    x = float(v or 0)
    s = f"{abs(x):,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if x < 0 else "") + ("US$ " if moneda == "USD" else "$ ") + s


def fmt_fecha(v: Any) -> str:
    f = fecha(v)
    return "" if pd.isna(f) else f.strftime("%d/%m/%Y")


def _mas_meses(f: pd.Timestamp, meses: float) -> pd.Timestamp:
    """Suma meses (enteros con el calendario; con decimales, la parte proporcional en días)."""
    enteros = int(math.floor(meses))
    out = f + pd.DateOffset(months=enteros) if enteros else f
    resto = meses - enteros
    return (out + pd.Timedelta(days=round(resto * 365 / 12))).normalize()


def unidad(tipo: str, n: float | int | None = 2) -> str:
    s, p = UNIDAD.get(tipo, ("unidad", "unidades"))
    return s if n == 1 else p


def _vacio(df: Any) -> bool:
    return not isinstance(df, pd.DataFrame) or df.empty or (len(df.columns) == 1 and _norm(df.columns[0]) == "sin datos")


def _base(raw: pd.DataFrame | None, cols: list[str]) -> pd.DataFrame:
    x = raw.copy() if not _vacio(raw) else pd.DataFrame(columns=cols)
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    for c in cols:
        if c not in x.columns:
            x[c] = ""
    x = x[cols + [c for c in x.columns if c not in cols]].astype(object)
    x = x.where(pd.notnull(x), "")
    for c in x.columns:
        x[c] = x[c].map(_txt)
    return x.reset_index(drop=True)


def normalizar(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = _base(raw, COLUMNAS)
    x = x[(x["id"] != "") | (x["paciente"] != "")].reset_index(drop=True)
    sin = x["id"] == ""
    if sin.any():
        x.loc[sin, "id"] = [f"CR-{uuid.uuid4().hex[:10].upper()}" for _ in range(int(sin.sum()))]
    x.loc[~x["tipo"].isin(TIPOS_CRIO), "tipo"] = "Embriones"
    x.loc[~x["estado"].isin(ESTADOS), "estado"] = VIGENTE
    return x


def normalizar_mov(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = _base(raw, COL_MOV)
    x = x[x["registro_id"] != ""].reset_index(drop=True)
    sin = x["id"] == ""
    if sin.any():
        x.loc[sin, "id"] = [f"CM-{uuid.uuid4().hex[:10].upper()}" for _ in range(int(sin.sum()))]
    x.loc[x["estado"] == "", "estado"] = ACTIVO
    x.loc[x["moneda"] == "", "moneda"] = "ARS"
    return x


def normalizar_tarifas(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = _base(raw, COL_TARIFAS)
    return x[_num(x["valor_anual"]) > 0].reset_index(drop=True)


def tarifa_vigente(tar: pd.DataFrame | None, cuando: Any = None) -> float:
    """Valor anual del mantenimiento a esa fecha (el último cargado con «desde» hasta ese día)."""
    t = normalizar_tarifas(tar)
    if t.empty:
        return 0.0
    cuando = fecha(cuando) if cuando is not None else pd.Timestamp(_hoy())
    t = t.assign(_d=_fechas(t["desde"]), _v=_num(t["valor_anual"]), _o=range(len(t)))
    validas = t[t["_d"].isna() | (t["_d"] <= cuando)].sort_values(["_d", "_o"], na_position="first")
    return float((validas if len(validas) else t.sort_values("_o")).iloc[-1]["_v"])


def nueva_tarifa(raw: pd.DataFrame | None, valor: Any, desde: Any, usuario: str) -> tuple[pd.DataFrame | None, str]:
    if numero(valor) <= 0:
        return None, "Poné el valor anual."
    if pd.isna(fecha(desde)):
        return None, "Poné desde cuándo vale."
    x = normalizar_tarifas(raw)
    fila = {"desde": _iso(desde), "valor_anual": f"{numero(valor):.2f}", "usuario": usuario, "creado_el": _ahora()}
    return pd.concat([x, pd.DataFrame([fila])], ignore_index=True)[COL_TARIFAS], ""


# ---------------------------------------------------------------------------
# Estado de cada crio
# ---------------------------------------------------------------------------
def _primer_anio_cubierto(os_: str, primer: str) -> bool:
    return primer in ("Obra social", "Pagado", "Sin cargo") or (
        primer in ("", "Sin dato") and any(w in _norm(os_).split() for w in OS_CUBRE_PRIMER_ANIO))


def hasta_inicial(fecha_crio: Any, os_: str, primer: str) -> pd.Timestamp:
    """Hasta cuándo está cubierta una crio nueva: un año si el primer año lo cubre la obra social (IPS siempre),
    se pagó o es sin cargo; si no, desde el día de la crio ya se debe."""
    f = fecha(fecha_crio)
    if pd.isna(f):
        return pd.NaT
    return _mas_meses(f, 12) if _primer_anio_cubierto(os_, primer) else f


def cadena(base: Any, movs: pd.DataFrame | None) -> tuple[pd.Timestamp, dict[str, tuple[pd.Timestamp, pd.Timestamp]]]:
    """Hasta cuándo está cubierta y qué período cubre cada pago. Desde la base (la crio o lo importado), en el
    orden en que se cargaron: cada pago / cobertura suma sus meses a continuación y cada ajuste fija la fecha.
    Lo anulado no cuenta (si se anula un pago, los siguientes se corren)."""
    cur = fecha(base)
    periodos: dict[str, tuple[pd.Timestamp, pd.Timestamp]] = {}
    if movs is None or movs.empty:
        return cur, periodos
    m = movs[(movs["estado"] != ANULADO) & movs["tipo"].isin([PAGO, COBERTURA, AJUSTE])]
    for _, r in m.iterrows():
        if r["tipo"] == AJUSTE:
            h = fecha(r["hasta"])
            if pd.notna(h):
                cur = h
            continue
        meses = numero(r["meses"])
        desde = cur if pd.notna(cur) else fecha(r["desde"])
        if pd.isna(desde):
            desde = fecha(r["fecha"])
        if pd.isna(desde):
            continue
        hasta = _mas_meses(desde, meses) if meses > 0 else fecha(r["hasta"])
        if pd.isna(hasta):
            continue
        periodos[r["id"]] = (desde, hasta)
        cur = hasta
    return cur, periodos


def cubierto_hasta(base: Any, movs: pd.DataFrame | None) -> pd.Timestamp:
    return cadena(base, movs)[0]


def preparar(raw: pd.DataFrame | None, raw_mov: pd.DataFrame | None = None, hoy: date | None = None,
             tarifa: float = 0.0) -> pd.DataFrame:
    """Una fila por crio con lo calculado: hasta cuándo está cubierta, situación, años y monto que debe,
    cuántas quedan, último pago y último aviso."""
    hoy_ts = pd.Timestamp(hoy or _hoy())
    x = normalizar(raw)
    mv = normalizar_mov(raw_mov)
    mv = mv.assign(_o=range(len(mv))).sort_values(["creado_el", "_o"], kind="mergesort")
    grupos = {k: g for k, g in mv.groupby("registro_id")} if len(mv) else {}
    hasta, usados, ult_pago, ult_aviso, n_pagos = [], [], [], [], []
    ult_res, ult_medio, prox, corregido = [], [], [], []
    ctrl_f, ctrl_r, docs = [], [], []
    for _, r in x.iterrows():
        g = grupos.get(r["id"], pd.DataFrame(columns=mv.columns))
        act = g[g["estado"] != ANULADO] if len(g) else g
        base = r["cubierto_hasta"] or ("" if r["hoja"] else hasta_inicial(r["fecha_crio"], r["obra_social"],
                                                                           r["primer_anio"]))
        hasta.append(cubierto_hasta(base, g))  # importada sin datos de pago: queda «Sin datos»
        usados.append(float(_num(act.loc[act["tipo"].isin(USOS), "cantidad"]).sum()) if len(act) else 0.0)
        pagos = act[act["tipo"].isin([PAGO, COBERTURA])] if len(act) else act
        ult_pago.append(max((fecha(f) for f in pagos["fecha"]), default=pd.NaT) if len(pagos) else pd.NaT)
        n_pagos.append(int(len(pagos)))
        ct = act[act["tipo"] == CONTROL] if len(act) else act
        if len(ct):
            ct = ct.assign(_f=_fechas(ct["fecha"]), _k=range(len(ct))).sort_values(["_f", "_k"], kind="mergesort")
            ctrl_f.append(ct.iloc[-1]["_f"])
            ctrl_r.append(ct.iloc[-1]["resultado"])
        else:
            ctrl_f.append(pd.NaT)
            ctrl_r.append("")
        docs.append(int((act["tipo"] == DOCUMENTO).sum()) if len(act) else 0)
        av = act[act["tipo"] == CONTACTO] if len(act) else act
        if len(av):
            av = av.assign(_f=_fechas(av["fecha"]), _k=range(len(av))).sort_values(["_f", "_k"], kind="mergesort")
            u = av.iloc[-1]
            ult_aviso.append(u["_f"])
            ult_res.append(u["resultado"] or ENVIADO)
            ult_medio.append(u["medio"])
            prox.append(fecha(u["proximo"]))
            cambios = act[(act["tipo"] == NOTA) & act["detalle"].str.contains("Teléfono|Mail", regex=True)]
            corregido.append(bool(len(cambios)) and int(cambios["_o"].max()) > int(u["_o"]))  # cargado después
        else:
            ult_aviso.append(pd.NaT)
            ult_res.append("")
            ult_medio.append("")
            prox.append(pd.NaT)
            corregido.append(False)
    x["_fecha_crio"] = pd.to_datetime(pd.Series([fecha(v) for v in x["fecha_crio"]], index=x.index, dtype=object))
    x["_anio"] = pd.Series([int(f.year) if pd.notna(f) else 0 for f in x["_fecha_crio"]], index=x.index, dtype=int)
    x["_hasta"] = pd.to_datetime(pd.Series(hasta, index=x.index, dtype=object))
    cant = x["cantidad"].map(lambda v: numero(v) if _txt(v) and re.search(r"\d", _txt(v)) else float("nan"))
    x["_cantidad"] = cant.astype(float)
    x["_usados"] = pd.Series(usados, index=x.index, dtype=float)
    x["_quedan"] = (x["_cantidad"] - x["_usados"]).astype(float)
    x["_ult_pago"] = pd.to_datetime(pd.Series(ult_pago, index=x.index, dtype=object))
    x["_ult_aviso"] = pd.to_datetime(pd.Series(ult_aviso, index=x.index, dtype=object))
    x["_pagos"] = pd.Series(n_pagos, index=x.index, dtype=int)
    terminado = (x["estado"] == FINALIZADA) | (x["_cantidad"].notna() & (x["_quedan"] <= 0) & (x["_usados"] > 0))
    x["_estado"] = pd.Series([FINALIZADA if t else e for t, e in zip(terminado, x["estado"])], index=x.index, dtype=object)
    dias = pd.Series([(h - hoy_ts).days if pd.notna(h) else float("nan") for h in x["_hasta"]], index=x.index,
                     dtype=float)
    x["_dias"] = dias
    sit = []
    for e, dd in zip(x["_estado"], dias):
        if e == FINALIZADA:
            sit.append(FINALIZADA)
        elif e == BAJA_PEND:
            sit.append(BAJA_PEND)
        elif math.isnan(dd):
            sit.append(SIN_DATOS)
        elif dd < 0:
            sit.append(VENCIDA)
        elif dd <= DIAS_AVISO:
            sit.append(POR_VENCER)
        else:
            sit.append(AL_DIA)
    x["_situacion"] = pd.Series(sit, index=x.index, dtype=object)
    anios = [int(math.ceil(-dd / 365)) if s in (VENCIDA,) and not math.isnan(dd) else 0 for s, dd in zip(sit, dias)]
    x["_anios_debe"] = pd.Series([max(a, 1) if s == VENCIDA else 0 for a, s in zip(anios, sit)], index=x.index,
                                 dtype=int)
    x["_deuda"] = (x["_anios_debe"] * float(tarifa or 0)).astype(float)
    x["_revisar"] = (x["revisar"] != "").astype(bool)
    x["_ult_resultado"] = pd.Series(ult_res, index=x.index, dtype=object)
    x["_ult_medio"] = pd.Series(ult_medio, index=x.index, dtype=object)
    x["_proximo"] = pd.to_datetime(pd.Series(prox, index=x.index, dtype=object))
    x["_etapa"] = pd.Series([etapa_de(dd) if s in (POR_VENCER, VENCIDA, AL_DIA) else ""
                             for s, dd in zip(sit, dias)], index=x.index, dtype=object)
    x["_wa"] = x["telefono"].map(lambda t: bool(telefono_wa(t))).astype(bool)
    x["_mail_ok"] = x["mail"].map(lambda m: "@" in _txt(m)).astype(bool)
    equivocado = (x["_ult_resultado"] == EQUIVOCADO) & ~pd.Series(corregido, index=x.index, dtype=bool)
    x["_corregir"] = ((x["_etapa"] != "") & (equivocado | (~x["_wa"] & ~x["_mail_ok"]))).astype(bool)
    toca, motivo = [], []
    for e, h, ua, pr, res, cg in zip(x["_etapa"], x["_hasta"], x["_ult_aviso"], x["_proximo"], x["_ult_resultado"],
                                     x["_corregir"]):
        t, m = _toca_avisar(e, h, ua, pr, res, cg, hoy_ts)
        toca.append(t)
        motivo.append(m)
    x["_avisar_hoy"] = pd.Series(toca, index=x.index, dtype=bool)
    x["_motivo_aviso"] = pd.Series(motivo, index=x.index, dtype=object)
    x["_ult_control"] = pd.to_datetime(pd.Series(ctrl_f, index=x.index, dtype=object))
    x["_control"] = pd.Series(ctrl_r, index=x.index, dtype=object)
    x["_no_encontrado"] = ((x["_control"] == NO_ESTA) & (x["_estado"] != FINALIZADA)).astype(bool)
    x["_documentos"] = pd.Series(docs, index=x.index, dtype=int)
    x["_pkey"] = pd.Series([clave_paciente(p, dn) for p, dn in zip(x["paciente"], x["dni"])], index=x.index,
                           dtype=object)
    x["_orden"] = range(len(x))
    return x


def clave_paciente(paciente: Any, dni: Any = "") -> str:
    """La misma paciente aunque tenga varias crios: por el nombre, sin importar el orden ni la coma (el DNI
    muchas veces falta en las crios viejas). Los nombres escritos distinto se unifican desde «Duplicados»."""
    toks = sorted(w for w in _norm(_txt(paciente).split("/")[0]).split() if len(w) > 1)
    return "N" + " ".join(toks)


def por_paciente(d: pd.DataFrame) -> pd.DataFrame:
    """Una fila por paciente con todas sus crios: cuántas, cuántas unidades quedan, la peor situación y lo que
    debe en total. ``_id`` = la crio a abrir (la más urgente)."""
    if d.empty:
        return pd.DataFrame(columns=["_pkey", "_id", "Paciente", "Crios", "Tipos", "En custodia", "Situación", "Debe",
                                     "_deuda", "Último aviso", "_sit_rank"])
    rango = {VENCIDA: 0, POR_VENCER: 1, SIN_DATOS: 2, BAJA_PEND: 3, AL_DIA: 4, FINALIZADA: 5}
    filas = []
    for k, g in d.groupby("_pkey", sort=False):
        g = g.assign(_r=g["_situacion"].map(rango).fillna(9)).sort_values(["_r", "_dias"], na_position="last")
        p = g.iloc[0]
        vivas = g[g["_situacion"] != FINALIZADA]
        filas.append({"_pkey": k, "_id": p["id"], "Paciente": p["paciente"] + (f" / {p['pareja']}" if p["pareja"] else ""),
                      "Crios": int(len(g)), "Tipos": ", ".join(sorted(set(g["tipo"]))),
                      "En custodia": int(vivas["_quedan"].fillna(vivas["_cantidad"]).fillna(0).sum()),
                      "Situación": p["_situacion"], "_deuda": float(g["_deuda"].sum()),
                      "Debe": dinero(float(g["_deuda"].sum())) if g["_deuda"].sum() else "",
                      "Último aviso": (g["_ult_aviso"].max().strftime("%d/%m/%Y") if g["_ult_aviso"].notna().any() else ""),
                      "_sit_rank": int(p["_r"])})
    return pd.DataFrame(filas)


def posibles_duplicados(d: pd.DataFrame, mov: pd.DataFrame | None = None) -> list[tuple[str, str, str]]:
    """Pares de crios que parecen la misma cargada dos veces (misma paciente, mismo tipo, a 3 días o menos) o la
    misma paciente con el nombre escrito distinto. (id, id, motivo). Los marcados «no es duplicado» no vuelven."""
    m = normalizar_mov(mov)
    descartados = {r for r in m.loc[(m["estado"] != ANULADO) & m["ref"].str.startswith("NODUP:"), "ref"]}
    vivas = d[d["_situacion"] != FINALIZADA] if len(d) else d
    out: list[tuple[str, str, str]] = []
    filas = list(vivas[["id", "paciente", "pareja", "tipo", "_fecha_crio", "_pkey", "dni"]]
                 .rename(columns={"_fecha_crio": "fc", "_pkey": "pkey"}).itertuples(index=False))
    # Sólo se comparan las que comparten alguna palabra del nombre (si no, serían 40 mil comparaciones)
    por_token: dict[str, list[int]] = {}
    toks = [_tokens(f.paciente.split("/")[0]) for f in filas]
    for i, t in enumerate(toks):
        for w in t:
            por_token.setdefault(w, []).append(i)
    pares: set[tuple[int, int]] = set()
    for ids in por_token.values():
        if len(ids) > 40:  # palabras muy comunes (MARIA): no alcanzan solas
            continue
        for j, i in enumerate(ids):
            for k in ids[j + 1:]:
                pares.add((min(i, k), max(i, k)))
    for i, k in sorted(pares):
        a, b = filas[i], filas[k]
        ref = "NODUP:" + "|".join(sorted([a.id, b.id]))
        if ref in descartados:
            continue
        mismo = a.pkey == b.pkey
        cerca = pd.notna(a.fc) and pd.notna(b.fc) and abs((a.fc - b.fc).days) <= 3
        if mismo:
            if a.tipo == b.tipo and cerca:
                out.append((a.id, b.id, "Misma paciente y tipo a 3 días o menos: ¿es la misma crio cargada dos veces?"))
            continue
        da, db = re.sub(r"\D", "", a.dni), re.sub(r"\D", "", b.dni)
        if da and db and da != db:
            continue
        if parecido(a.paciente.split("/")[0], b.paciente.split("/")[0]) >= 0.99:
            if a.tipo == b.tipo and cerca:
                out.append((a.id, b.id, "Misma paciente y tipo a 3 días o menos: ¿es la misma crio cargada dos veces?"))
            else:
                out.append((a.id, b.id, "Parece la misma paciente con el nombre escrito distinto"))
    return out


def resolver_duplicado(raw: pd.DataFrame | None, mov: pd.DataFrame | None, id_a: str, id_b: str, decision: str, *,
                       usuario: str) -> tuple[pd.DataFrame | None, pd.DataFrame | None, str]:
    """decision: «duplicada» (la segunda queda Finalizada como duplicada), «mismo nombre» (la segunda toma el nombre y
    el DNI de la primera) o «distintas» (no se vuelve a preguntar)."""
    x = normalizar(raw)
    ia, ib = x.index[x["id"] == id_a], x.index[x["id"] == id_b]
    if not len(ia) or not len(ib):
        return None, None, "No encontré las crios."
    a, b = ia[0], ib[0]
    ref = "NODUP:" + "|".join(sorted([id_a, id_b]))
    if decision == "duplicada":
        x.at[b, "estado"], x.at[b, "motivo_estado"] = FINALIZADA, f"Duplicada de la crio del {fmt_fecha(x.at[a, 'fecha_crio'])}"
        x.at[b, "modificado_por"], x.at[b, "modificado_el"] = usuario, _ahora()
        notas = [_mov(id_b, NOTA, usuario, detalle="Marcada como duplicada", ref=ref)]
    elif decision == "mismo nombre":
        antes = x.at[b, "paciente"]
        x.at[b, "paciente"] = x.at[a, "paciente"]
        if x.at[a, "dni"] and not x.at[b, "dni"]:
            x.at[b, "dni"] = x.at[a, "dni"]
        x.at[b, "modificado_por"], x.at[b, "modificado_el"] = usuario, _ahora()
        notas = [_mov(id_b, NOTA, usuario, detalle=f"Cambio de datos · Paciente: «{antes}» → «{x.at[a, 'paciente']}»",
                      ref=ref)]
    elif decision == "distintas":
        notas = [_mov(id_a, NOTA, usuario, detalle="No es duplicado (revisado)", ref=ref)]
    else:
        return None, None, "Elegí qué hacer."
    return x, _con(mov, notas), ""


def etapa_de(dias: float) -> str:
    """Qué aviso le toca según los días que faltan (negativo = vencida)."""
    if dias is None or (isinstance(dias, float) and math.isnan(dias)):
        return ""
    if dias > DIAS_AVISO:
        return ""
    if dias > 15:
        return AVISO
    if dias >= 0:
        return RECORDATORIO
    return VENCIDO if dias >= -90 else DEUDA


def _inicio_etapa(etapa: str, hasta: pd.Timestamp) -> pd.Timestamp:
    return {AVISO: hasta - pd.Timedelta(days=DIAS_AVISO), RECORDATORIO: hasta - pd.Timedelta(days=15),
            VENCIDO: hasta + pd.Timedelta(days=1), DEUDA: hasta + pd.Timedelta(days=91)}[etapa]


def _toca_avisar(etapa: str, hasta: pd.Timestamp, ult: pd.Timestamp, proximo: pd.Timestamp, resultado: str,
                 corregir: bool, hoy: pd.Timestamp) -> tuple[bool, str]:
    """Si hoy hay que escribirle y por qué. Una vez por etapa (aviso, recordatorio, al vencer) y, vencida, cada
    30 días; si al registrar el aviso se puso «próximo aviso», manda esa fecha."""
    if not etapa or corregir or resultado == BAJA_RES:
        return False, ""
    if pd.notna(proximo) and pd.notna(ult) and proximo > ult:
        return (True, "seguimiento programado") if proximo <= hoy else (False, "")
    if pd.isna(ult):
        return True, "nunca se le avisó"
    if resultado == EQUIVOCADO:  # ya se corrigió el teléfono o el mail
        return True, "se corrigió el contacto"
    if pd.notna(hasta) and ult < _inicio_etapa(etapa, hasta):
        return True, {AVISO: "se acerca el vencimiento", RECORDATORIO: "vence en menos de 15 días",
                      VENCIDO: "ya venció", DEUDA: "sigue sin pagar"}[etapa]
    if etapa in (VENCIDO, DEUDA) and ult <= hoy - pd.Timedelta(days=30):
        return True, "pasaron 30 días del último aviso"
    return False, ""


def proximo_sugerido(etapa: str, resultado: str, hasta: Any, hoy: date | None = None) -> pd.Timestamp | None:
    """Cuándo volver a escribirle según lo que pasó (se puede cambiar al registrar)."""
    hoy_ts = pd.Timestamp(hoy or _hoy())
    h = fecha(hasta)
    if resultado in (BAJA_RES, EQUIVOCADO):
        return None
    if resultado in (NO_CONTESTA, DICE_PAGO):
        return hoy_ts + pd.Timedelta(days=3)
    if resultado in (RESPONDIO, VA_A_PAGAR):
        return hoy_ts + pd.Timedelta(days=7)
    if etapa == AVISO and pd.notna(h):
        return max(h - pd.Timedelta(days=15), hoy_ts + pd.Timedelta(days=1))
    if etapa == RECORDATORIO and pd.notna(h):
        return max(h + pd.Timedelta(days=1), hoy_ts + pd.Timedelta(days=1))
    return hoy_ts + pd.Timedelta(days=30)


PAGO_EN_CAJA, CUBRE_OS, SIN_MOVIMIENTO, PENDIENTE = (
    "Pagó en caja (falta pasarlo)", "Lo cubriría la obra social", "Sin movimiento hace años", "Pendiente")
TIPOS_DEUDA = [PENDIENTE, CUBRE_OS, SIN_MOVIMIENTO, PAGO_EN_CAJA]
DESC_DEUDA = {PENDIENTE: "Pagaba y dejó de pagar: deuda probable, hay que cobrarla.",
              CUBRE_OS: "Su obra social cubrió más de un año: confirmar con Facturación si se le facturó.",
              SIN_MOVIMIENTO: "Debe 3 años o más y nunca pagó un mantenimiento: confirmar con embriología si "
                              "sigue guardado (puede estar usado o descartado).",
              PAGO_EN_CAJA: "Hay un recibo de crio en Caja Administración: pasarlo en «Cobros en caja»."}
_PARTICULAR = re.compile(r"\b(part|particular|s c|sin cargo)\b")


def _anios_mencionados(texto: str) -> set[int]:
    out = set()
    for m in re.finditer(r"(?<![\d/])(20\d{2}|\d{2})(?![\d/])", _txt(texto)):
        v = int(m[1])
        v = v if v > 2000 else 2000 + v
        if 2015 <= v <= 2035:
            out.add(v)
    return out


def clasificar_deuda(d: pd.DataFrame, cobros: pd.DataFrame | None = None) -> pd.Series:
    """¿Es real lo que figura vencido? Para cada crio vencida: pendiente probable, lo cubriría la obra social,
    sin movimiento hace años (confirmar que siga guardada) o pagó en caja y falta pasarlo."""
    con_caja = set(cobros["registro_id"]) if isinstance(cobros, pd.DataFrame) and len(cobros) else set()
    out = []
    for _, r in d.iterrows():
        if r["_situacion"] != VENCIDA:
            out.append("")
            continue
        if r["id"] in con_caja:
            out.append(PAGO_EN_CAJA)
            continue
        # Sólo lo que la planilla dice de pagos y coberturas (no la columna de deuda, que también lista años)
        partes = " ".join(p.split(":", 1)[1] for p in _txt(r["planilla"]).split(" · ")
                          if p.startswith(("Crio inicial:", "Último pago:")))
        n = re.sub(r"\b(debe|dbe|no) (pgo|pago|pag\w*|registra pagos?)\b", " ", _norm(partes))
        pago = r["_pagos"] > 0 or bool(re.search(r"\b(pgo|pago|pag|abono|cancel\w*|transf|trasnf|canc)\b", n)) \
            or bool(re.search(r"\d{4}-\d{2}-\d{2}", _txt(partes)))
        os_ = _norm(r["obra_social"])
        anio = int(r["_anio"]) if r["_anio"] else 0
        cubre_texto = re.search(r"\b(cubr\w*|fact\w*|obr\w* soc\w*)", n)
        # «CUBRE IPS 2019-2020» es sólo el primer año; dos años o más cubiertos = aparece un año ≥ crio + 2
        anios_os = {a for a in _anios_mencionados(partes) if anio and a >= anio + 2}
        if os_ and not _PARTICULAR.search(os_) and cubre_texto and (anios_os or "fact" in n):
            out.append(CUBRE_OS)
        elif r["_anios_debe"] >= 3 and not pago:
            out.append(SIN_MOVIMIENTO)
        else:
            out.append(PENDIENTE)
    return pd.Series(out, index=d.index, dtype=object)


def resumen_deuda(d: pd.DataFrame) -> pd.DataFrame:
    """Cuántas y cuánto por cada tipo (necesita la columna _deuda_tipo)."""
    v = d[d["_deuda_tipo"] != ""] if len(d) and "_deuda_tipo" in d.columns else d.iloc[0:0]
    filas = [{"Tipo": t, "Crios": int((v["_deuda_tipo"] == t).sum()),
              "Monto": float(v.loc[v["_deuda_tipo"] == t, "_deuda"].sum()), "Qué hacer": DESC_DEUDA[t]} for t in TIPOS_DEUDA]
    return pd.DataFrame(filas)


def para_avisar(d: pd.DataFrame) -> pd.DataFrame:
    """Las que hay que avisar hoy, en orden: recordatorios (lo más urgente), recién vencidas, avisos, deudas."""
    x = d[d["_avisar_hoy"]] if len(d) else d
    if x.empty:
        return x
    rango = {RECORDATORIO: 0, VENCIDO: 1, AVISO: 2, DEUDA: 3}
    clave = [(rango.get(e, 9), (dd if e in (RECORDATORIO, AVISO) else -dd)) for e, dd in zip(x["_etapa"], x["_dias"])]
    x = x.assign(_k1=[c[0] for c in clave], _k2=[c[1] for c in clave]).sort_values(["_k1", "_k2"]).drop(
        columns=["_k1", "_k2"])
    if "_pkey" in x.columns:  # un aviso por paciente (el de la crio más urgente)
        x = x.drop_duplicates("_pkey", keep="first")
    return x


def crios_de(d: pd.DataFrame, f: pd.Series | dict[str, Any], solo_vivas: bool = True) -> pd.DataFrame:
    """Todas las crios de la misma paciente (la de ``f`` primero)."""
    x = d[d["_pkey"] == f.get("_pkey")] if "_pkey" in d.columns else d[d["id"] == f.get("id")]
    if solo_vivas:
        x = x[x["_situacion"] != FINALIZADA]
    return pd.concat([x[x["id"] == f.get("id")], x[x["id"] != f.get("id")].sort_values("_fecha_crio")])


def resumen(d: pd.DataFrame, mov: pd.DataFrame | None, hoy: date | None = None) -> dict[str, Any]:
    hoy_ts = pd.Timestamp(hoy or _hoy())
    vivos = d[d["_situacion"] != FINALIZADA] if len(d) else d
    out: dict[str, Any] = {"hay": bool(len(d)), "crios": int(len(vivos)), "por_tipo": {}}
    for t in TIPOS_CRIO:
        x = vivos[vivos["tipo"] == t] if len(vivos) else vivos
        if len(x):
            out["por_tipo"][t] = {"crios": int(len(x)), "unidades": int(x["_quedan"].fillna(x["_cantidad"]).fillna(0).sum())}
    for k, s in (("al_dia", AL_DIA), ("por_vencer", POR_VENCER), ("vencidas", VENCIDA), ("sin_datos", SIN_DATOS),
                 ("baja_pendiente", BAJA_PEND)):
        out[k] = int((d["_situacion"] == s).sum()) if len(d) else 0
    out["vencen_30"] = int(((d["_situacion"] == POR_VENCER) & (d["_dias"] <= 30)).sum()) if len(d) else 0
    out["deuda"] = float(d["_deuda"].sum()) if len(d) else 0.0
    out["anios_debe"] = int(d["_anios_debe"].sum()) if len(d) else 0
    out["revisar"] = int(d["_revisar"].sum()) if len(d) else 0
    m = normalizar_mov(mov)
    p = m[(m["estado"] != ANULADO) & (m["tipo"] == PAGO)]
    p = p.assign(_f=_fechas(p["fecha"]), _i=_num(p["importe"]))
    mes = hoy_ts.to_period("M")
    pm = p[pd.Series([pd.notna(f) and f.to_period("M") == mes for f in p["_f"]], index=p.index, dtype=bool)]
    out["cobrado_mes"] = {mo: float(pm.loc[pm["moneda"] == mo, "_i"].sum()) for mo in MONEDAS if (pm["moneda"] == mo).any()}
    out["pagos_mes"] = int(len(pm))
    return out


# ---------------------------------------------------------------------------
# Avisos (WhatsApp / mail)
# ---------------------------------------------------------------------------
def telefono_wa(tel: Any) -> str:
    """Número para WhatsApp (Argentina: 549 + característica + número)."""
    t = _txt(tel).split("/")[0].split(" - ")[0]
    dig = re.sub(r"\D", "", t)
    if not dig:
        return ""
    if dig.startswith("549") and len(dig) >= 12:
        return dig[:13]
    if dig.startswith("54") and len(dig) >= 12:
        return "549" + dig[2:12]
    if dig.startswith("0"):
        dig = dig[1:]
    if len(dig) == 12 and dig[3:5] == "15":  # característica + 15 + número
        dig = dig[:3] + dig[5:]
    if len(dig) == 10:
        return "549" + dig
    if len(dig) >= 11 and not dig.startswith("54"):  # extranjero con código de país
        return dig
    return ""


def _nombre_corto(paciente: str) -> str:
    p = _txt(paciente).split("/")[0]
    if "," in p:
        return p.split(",", 1)[1].strip().split(" ")[0].title() or p.split(",")[0].title()
    partes = p.split()
    return (partes[-1] if len(partes) > 1 else p).title()


def plantillas(raw: pd.DataFrame | None) -> dict[str, str]:
    """El mensaje de cada etapa (el último guardado o el de base) y los datos para pagar."""
    out = dict(MENSAJES_BASE)
    out[DATOS_PAGO] = ""
    x = _base(raw, COL_MENSAJES)
    for _, r in x.iterrows():
        if r["etapa"] in out and (r["texto"] or r["etapa"] == DATOS_PAGO):
            out[r["etapa"]] = r["texto"]
    return out


def guardar_plantillas(raw: pd.DataFrame | None, textos: dict[str, str], usuario: str) -> tuple[pd.DataFrame | None, int]:
    actuales = plantillas(raw)
    x = _base(raw, COL_MENSAJES)
    nuevas = [{"etapa": e, "texto": t.strip(), "usuario": usuario, "creado_el": _ahora()}
              for e, t in textos.items() if (e in ETAPAS and t.strip() or e == DATOS_PAGO)
              and t.strip() != actuales.get(e, "")]
    if not nuevas:
        return None, 0
    return pd.concat([x[COL_MENSAJES], pd.DataFrame(nuevas)], ignore_index=True), len(nuevas)


def _que(tipo: str) -> str:
    return {"Embriones": "tus embriones criopreservados", "Óvulos": "tus óvulos criopreservados",
            "Semen": "la muestra de semen criopreservada"}.get(_txt(tipo), "lo criopreservado")


def armar_mensaje(f: pd.Series | dict[str, Any], plantilla: str, tarifa: float, hoy: date | None = None,
                  datos_pago: str = "") -> str:
    hasta = f.get("_hasta")
    anios = int(f.get("_anios_debe") or 0)
    valores = {"{nombre}": _nombre_corto(f.get("paciente", "")), "{clinica}": EMPRESA, "{que}": _que(f.get("tipo")),
               "{fecha}": f"{hasta:%d/%m/%Y}" if pd.notna(hasta) else "la fecha acordada",
               "{valor_anual}": dinero(tarifa) if tarifa else "el valor vigente",
               "{valor_6_meses}": dinero(tarifa / 2) if tarifa else "la mitad",
               "{deuda}": dinero(anios * tarifa) if tarifa and anios else "el saldo",
               "{anios}": f"{anios} año{'s' if anios != 1 else ''}" if anios else "el período vencido",
               "{datos_pago}": f" Datos para transferir: {_txt(datos_pago).rstrip('.')}." if _txt(datos_pago) else ""}
    texto = plantilla
    for k, v in valores.items():
        texto = texto.replace(k, v)
    return texto


def mensaje_aviso(f: pd.Series | dict[str, Any], tarifa: float, hoy: date | None = None,
                  textos: dict[str, str] | None = None) -> str:
    """El mensaje que le toca según su etapa (antes de vencer, recordatorio, vencido o deuda)."""
    hoy_ts = pd.Timestamp(hoy or _hoy())
    etapa = _txt(f.get("_etapa"))
    if not etapa:
        h = f.get("_hasta")
        etapa = etapa_de((h - hoy_ts).days) if pd.notna(h) else VENCIDO
        etapa = etapa or AVISO
    t = textos or MENSAJES_BASE
    return armar_mensaje(f, t[etapa], tarifa, hoy, t.get(DATOS_PAGO, ""))


def link_whatsapp(tel: Any, texto: str) -> str:
    n = telefono_wa(tel)
    return f"https://wa.me/{n}?text={quote(texto)}" if n else ""


def link_mail(mail: Any, texto: str) -> str:
    m = _txt(mail)
    if "@" not in m:
        return ""
    asunto = f"Mantenimiento de criopreservación · {EMPRESA}"
    return f"mailto:{m.split()[0]}?subject={quote(asunto)}&body={quote(texto)}"


# ---------------------------------------------------------------------------
# Altas y cambios (devuelven las pestañas a guardar)
# ---------------------------------------------------------------------------
def _mov(registro_id: str, tipo: str, usuario: str, **kw: Any) -> dict[str, str]:
    fila = {c: "" for c in COL_MOV}
    fila.update({"id": f"CM-{uuid.uuid4().hex[:10].upper()}", "registro_id": registro_id, "tipo": tipo,
                 "fecha": _iso(kw.pop("fecha", None) or _hoy()), "estado": ACTIVO, "usuario": usuario,
                 "creado_el": _ahora(), "moneda": "ARS"})
    for k, v in kw.items():
        fila[k] = _txt(v) if not isinstance(v, float) else (f"{v:.2f}" if v else "")
    return fila


def _con(mov: pd.DataFrame | None, filas: list[dict[str, str]]) -> pd.DataFrame:
    m = normalizar_mov(mov)
    return pd.concat([m, pd.DataFrame(filas, columns=m.columns)], ignore_index=True)


def alta(raw: pd.DataFrame | None, *, usuario: str, tipo: str, fecha_crio: Any, paciente: str, cantidad: Any,
         obra_social: str = "", primer_anio: str = "Sin dato", pareja: str = "", dni: str = "", medico: str = "",
         pgta: str = "", telefono: str = "", mail: str = "", observaciones: str = "", **extra: Any
         ) -> tuple[pd.DataFrame | None, str, str]:
    """(pestaña, id nuevo, error)."""
    if tipo not in TIPOS_CRIO:
        return None, "", "Elegí qué se criopreservó."
    if pd.isna(fecha(fecha_crio)):
        return None, "", "Falta la fecha de la crio."
    if not _txt(paciente):
        return None, "", "Falta el nombre de la paciente."
    if numero(cantidad) <= 0:
        return None, "", "Poné la cantidad."
    x = normalizar(raw)
    fila = {c: "" for c in x.columns}
    fila.update({"id": f"CR-{uuid.uuid4().hex[:10].upper()}", "tipo": tipo, "fecha_crio": _iso(fecha_crio),
                 "paciente": _txt(paciente).upper(), "pareja": _txt(pareja).upper(), "dni": _txt(dni),
                 "medico": _txt(medico).upper(), "cantidad": str(int(numero(cantidad))), "pgta": _txt(pgta),
                 "obra_social": _txt(obra_social).upper(), "telefono": _txt(telefono), "mail": _txt(mail),
                 "primer_anio": primer_anio if primer_anio in PRIMER_ANIO else "Sin dato", "estado": VIGENTE,
                 "observaciones": _txt(observaciones), "creado_por": usuario, "creado_el": _ahora()})
    for c in ("tanque", "canister", "goblet", "pajuelas", "dia", "calidad", "pgt_resultado"):
        if c in extra:
            fila[c] = _txt(extra[c])
    h = hasta_inicial(fila["fecha_crio"], fila["obra_social"], fila["primer_anio"])
    fila["cubierto_hasta"] = "" if pd.isna(h) else h.strftime("%Y-%m-%d")
    return pd.concat([x, pd.DataFrame([fila], columns=x.columns)], ignore_index=True), fila["id"], ""


def editar(raw: pd.DataFrame | None, mov: pd.DataFrame | None, id_: str, cambios: dict[str, Any], *, usuario: str
           ) -> tuple[pd.DataFrame | None, pd.DataFrame | None, str]:
    """Cambia datos de la crio y deja el cambio en su historia (antes → después)."""
    x = normalizar(raw)
    idx = x.index[x["id"] == id_]
    if not len(idx):
        return None, None, "No encontré la crio."
    i = idx[0]
    notas = []
    for c, v in cambios.items():
        if c not in EDITABLES:
            continue
        nuevo = _iso(v) if c == "fecha_crio" else _txt(v)
        if c in ("paciente", "pareja", "medico", "obra_social"):
            nuevo = nuevo.upper()
        if c == "cantidad" and nuevo:
            nuevo = str(int(numero(nuevo)))
        if nuevo != x.at[i, c]:
            notas.append(f"{EDITABLES[c]}: «{x.at[i, c] or '—'}» → «{nuevo or '—'}»")
            x.at[i, c] = nuevo
    if not notas:
        return None, None, "No hay cambios."
    if "fecha_crio" in cambios or "primer_anio" in cambios or "obra_social" in cambios:
        sin_pagos = normalizar_mov(mov)
        sin_pagos = sin_pagos[(sin_pagos["registro_id"] == id_) & (sin_pagos["estado"] != ANULADO)
                              & sin_pagos["tipo"].isin([PAGO, COBERTURA, AJUSTE])]
        auto = x.at[i, "hoja"] in ("Facturación VMR", "Prácticas VMR")
        if sin_pagos.empty and (x.at[i, "hoja"] == "" or (auto and x.at[i, "primer_anio"] != "Sin dato")):
            h = hasta_inicial(x.at[i, "fecha_crio"], x.at[i, "obra_social"], x.at[i, "primer_anio"])
            x.at[i, "cubierto_hasta"] = "" if pd.isna(h) else h.strftime("%Y-%m-%d")
    if x.at[i, "hoja"] in ("Facturación VMR", "Prácticas VMR") and x.at[i, "cantidad"] and x.at[i, "primer_anio"] != "Sin dato":
        x.at[i, "revisar"] = ""  # ya se completó lo que faltaba
    x.at[i, "modificado_por"], x.at[i, "modificado_el"] = usuario, _ahora()
    return x, _con(mov, [_mov(id_, NOTA, usuario, detalle="Cambio de datos · " + " · ".join(notas))]), ""


def sugerencia_pago(tarifa: float, meses: float) -> float:
    return round(float(tarifa or 0) * float(meses or 0) / 12, 2)


def meses_por_importe(importe_ars: float, tarifa: float) -> float:
    """Pago a cuenta: la parte del año que cubre según el valor vigente (con un decimal)."""
    if tarifa <= 0 or importe_ars <= 0:
        return 0.0
    return round(importe_ars / tarifa * 12, 1)


def registrar_pago(raw: pd.DataFrame | None, mov: pd.DataFrame | None, caja: pd.DataFrame | None,
                   caja_hist: pd.DataFrame | None, id_: str, *, usuario: str, fecha_: Any, forma: str, meses: float,
                   importe: Any = 0, moneda: str = "ARS", cotizacion: Any = 0, detalle: str = "",
                   hoy: date | None = None, anterior: bool = False) -> dict[str, Any]:
    """Pago o cobertura de obra social del mantenimiento. Cubre ``meses`` desde donde estaba cubierta (si estaba
    vencida, desde el vencimiento: primero se cubre lo que se debe). En efectivo, además, entra en Caja
    Administración con su recibo. ``anterior`` (Ramiro, dic-2026): un pago que ya se cobró antes y no se había
    cargado: sólo deja la crio al día, sin recibo en Caja Administración ni solicitud en Caja VMR, y el importe es
    opcional. Devuelve {mov, caja, caja_hist, id, recibo, error}."""
    from vitae.modulos import caja_administracion as ca

    out: dict[str, Any] = {"mov": None, "caja": None, "caja_hist": None, "id": "", "recibo": "", "error": ""}
    d = preparar(raw, mov, hoy)
    fila = d[d["id"] == id_]
    if fila.empty:
        out["error"] = "No encontré la crio."
        return out
    f = fila.iloc[0]
    if forma not in FORMAS:
        out["error"] = "Elegí cómo se pagó."
        return out
    if numero(meses) <= 0 and not anterior:  # un pago anterior «a cuenta» puede no cubrir meses todavía
        out["error"] = "Poné cuántos meses cubre."
        return out
    imp = abs(numero(importe))
    if forma in ("Efectivo", "Mercado Pago", "Transferencia") and imp <= 0 and not anterior:
        out["error"] = "Poné el importe."
        return out
    if moneda == "USD" and imp > 0 and numero(cotizacion) <= 0 and not anterior:
        out["error"] = "En dólares, poné la cotización del día."
        return out
    if pd.isna(fecha(fecha_)):
        out["error"] = "Falta la fecha del pago."
        return out
    desde = f["_hasta"] if pd.notna(f["_hasta"]) else f["_fecha_crio"]
    if pd.isna(desde):
        desde = fecha(fecha_)
    cubre = numero(meses) > 0
    hasta = _mas_meses(desde, float(numero(meses))) if cubre else desde
    tipo = COBERTURA if forma == "Obra social" else PAGO
    fila_mov = _mov(id_, tipo, usuario, fecha=fecha_, forma=forma, meses=f"{numero(meses):g}",
                    importe=f"{imp:.2f}" if imp else "", moneda=moneda,
                    cotizacion=f"{numero(cotizacion):.2f}" if moneda == "USD" and numero(cotizacion) > 0 else "",
                    desde=desde.strftime("%Y-%m-%d") if cubre else "", hasta=hasta.strftime("%Y-%m-%d") if cubre else "",
                    detalle=detalle,
                    anterior="Sí" if anterior else "")
    repetido = pago_repetido(mov, caja, id_, fecha_=fecha_, forma=forma, importe=imp, moneda=moneda)
    if repetido:
        out["error"] = repetido
        return out
    if anterior:  # ya cobrado: no pasa por ninguna caja
        out["mov"] = _con(mov, [fila_mov])
        out["id"] = fila_mov["id"]
        return out
    existente = ingreso_sin_vincular(caja, mov, f["paciente"], fecha_=fecha_, importe=imp, moneda=moneda) \
        if forma == "Efectivo" else ""
    if existente:  # ya está en Caja Administración (cargado a mano o de un intento que no terminó): se vincula
        fila_caja = ca.normalizar(caja).set_index("id").loc[existente]
        fila_mov["caja_id"], fila_mov["numero_recibo"] = existente, fila_caja["numero_recibo"]
        out.update({"recibo": fila_caja["numero_recibo"], "vinculado": True})
    elif forma == "Efectivo":
        unid = unidad(f["tipo"])
        concepto = (f"Mantenimiento criopreservación de {unid} · {desde:%d/%m/%Y} al {hasta:%d/%m/%Y}")
        c2, h2, caja_id, err = ca.alta(caja, caja_hist, usuario=usuario, tipo=ca.INGRESO, fecha_=fecha_, importe=imp,
                                       moneda=moneda, cotizacion=cotizacion, paciente=f["paciente"], dni=f["dni"],
                                       concepto=concepto, observaciones=f"[CRIO:{fila_mov['id']}] {detalle}".strip())
        if err:
            out["error"] = err
            return out
        nro = ca.normalizar(c2).set_index("id").loc[caja_id, "numero_recibo"]
        fila_mov["caja_id"], fila_mov["numero_recibo"] = caja_id, nro
        out.update({"caja": c2, "caja_hist": h2, "recibo": nro})
    out["mov"] = _con(mov, [fila_mov])
    out["id"] = fila_mov["id"]
    return out


def pago_repetido(mov: pd.DataFrame | None, caja: pd.DataFrame | None, id_: str, *, fecha_: Any, forma: str,
                  importe: float, moneda: str) -> str:
    """Error si ese mismo pago (crio, fecha, forma, importe y moneda) ya se registró hace menos de 30 minutos: un
    doble toque en «Registrar» o un reintento no puede cargar el pago dos veces."""
    m = normalizar_mov(mov)
    if m.empty:
        return ""
    iso = _iso(fecha_)
    igual = m[(m["registro_id"] == id_) & (m["tipo"].isin([PAGO, COBERTURA])) & (m["estado"] != ANULADO)
              & (m["fecha"] == iso) & (m["forma"] == forma) & (m["moneda"].replace("", "ARS") == (moneda or "ARS"))
              & ((m["importe"].map(numero) - float(importe)).abs() < 0.01)]
    if igual.empty:
        return ""
    ahora = pd.Timestamp(_ahora()[:19])
    creado = pd.to_datetime(igual["creado_el"].str[:19], errors="coerce")
    recientes = igual[(ahora - creado) < pd.Timedelta(minutes=30)]
    if recientes.empty:
        return ""
    r = recientes.iloc[-1]
    from vitae.modulos import caja_administracion as ca

    rec = f" (recibo N° {ca.nro(r['numero_recibo'])})" if _txt(r.get("numero_recibo")) else ""
    return f"Ese pago ya quedó registrado a las {_txt(r['creado_el'])[11:16]}{rec}: no se carga dos veces."


def ingreso_sin_vincular(caja: pd.DataFrame | None, mov: pd.DataFrame | None, paciente: Any, *, fecha_: Any,
                         importe: float, moneda: str) -> str:
    """Id de un ingreso de Caja Administración del mismo día, la misma paciente y el mismo importe que todavía no
    es de ningún pago de crio (cargado a mano en la caja, o de un intento anterior que guardó la caja pero no el
    pago). Así el pago se vincula a ese ingreso en vez de cargar otro."""
    from vitae.modulos import caja_administracion as ca

    c = ca.preparar(caja)
    if c.empty:
        return ""
    m = normalizar_mov(mov)
    usados = set(m.loc[m["estado"] != ANULADO, "caja_id"]) - {""}
    f = fecha(fecha_)
    cand = c[(c["tipo"] == ca.INGRESO) & c["_activo"] & ~c["id"].isin(usados) & (c["_fecha"] == f)
             & (c["moneda"] == (moneda or "ARS")) & ((c["_importe"] - abs(float(importe))).abs() < 0.01)]
    cand = cand[[parecido(p, paciente) >= 0.85 for p in cand["paciente"]]] if len(cand) else cand
    return str(cand.iloc[-1]["id"]) if len(cand) else ""


def registrar_uso(mov: pd.DataFrame | None, d: pd.DataFrame, id_: str, *, usuario: str, tipo: str, fecha_: Any,
                  cantidad: Any, detalle: str = "", resultado: str = "", ref: str = "") -> tuple[pd.DataFrame | None, str]:
    if tipo not in USOS:
        return None, "Elegí qué pasó."
    f = d[d["id"] == id_]
    if f.empty:
        return None, "No encontré la crio."
    n = numero(cantidad)
    if n <= 0:
        return None, "Poné la cantidad."
    q = f.iloc[0]["_quedan"]
    if pd.notna(q) and n > q + 0.001:
        return None, f"Quedan {int(q)}: no se pueden usar {int(n)}."
    return _con(mov, [_mov(id_, tipo, usuario, fecha=fecha_, cantidad=str(int(n)), detalle=detalle,
                           resultado=resultado, ref=ref)]), ""


def registrar_aviso(mov: pd.DataFrame | None, ids: list[str], *, usuario: str, medio: str, detalle: str = "",
                    fecha_: Any = None, resultado: str = ENVIADO, proximo: Any = None) -> pd.DataFrame:
    """Aviso a una o varias pacientes: por dónde, qué pasó y cuándo volver a escribirle."""
    prox = _iso(proximo) if proximo is not None else ""
    return _con(mov, [_mov(i, CONTACTO, usuario, fecha=fecha_ or _hoy(), medio=medio, detalle=detalle,
                           resultado=resultado if resultado in RESULTADOS else ENVIADO, proximo=prox) for i in ids])


def agregar_nota(mov: pd.DataFrame | None, id_: str, *, usuario: str, texto: str, fecha_: Any = None
                 ) -> tuple[pd.DataFrame | None, str]:
    """Algo para dejar en la historia de la paciente (una charla, un pedido, lo que dijo embriología…)."""
    if not _txt(texto):
        return None, "Escribí la nota."
    return _con(mov, [_mov(id_, NOTA, usuario, fecha=fecha_ or _hoy(), detalle=_txt(texto))]), ""


def corregir_mov(mov: pd.DataFrame | None, mov_id: str, *, usuario: str, fecha_: Any = None, detalle: Any = None
                 ) -> tuple[pd.DataFrame | None, str]:
    """Corrige la fecha o el detalle de un registro de la historia; queda anotado quién y cuándo lo cambió.
    Los importes y los períodos no se tocan (para eso se anula y se vuelve a cargar)."""
    m = normalizar_mov(mov)
    idx = m.index[m["id"] == mov_id]
    if not len(idx):
        return None, "No encontré el registro."
    i = idx[0]
    if m.at[i, "estado"] == ANULADO:
        return None, "Está anulado."
    cambios = []
    if fecha_ is not None and _iso(fecha_) and _iso(fecha_) != m.at[i, "fecha"]:
        cambios.append(f"fecha {fmt_fecha(m.at[i, 'fecha'])} → {fmt_fecha(fecha_)}")
        m.at[i, "fecha"] = _iso(fecha_)
    if detalle is not None:
        limpio = re.sub(r"\s*\[corregido[^\]]*\]$", "", m.at[i, "detalle"])
        if _txt(detalle) != limpio:
            cambios.append("detalle")
            m.at[i, "detalle"] = _txt(detalle)
    if not cambios:
        return None, "No hay cambios."
    m.at[i, "detalle"] = f"{m.at[i, 'detalle']} [corregido por {usuario} el {_ahora()[:16]}: {', '.join(cambios)}]".strip()
    return m, ""


def registrar_control(mov: pd.DataFrame | None, resultados: dict[str, str], *, usuario: str, tanque: str = "",
                      nota: str = "", fecha_: Any = None) -> pd.DataFrame:
    """Control de tanque con embriología: para cada crio, si está o no está donde dice la ficha."""
    det = " · ".join(t for t in (f"Tanque {tanque}" if tanque else "", nota) if t)
    return _con(mov, [_mov(i, CONTROL, usuario, fecha=fecha_ or _hoy(), resultado=r if r in (ESTA, NO_ESTA) else ESTA,
                           detalle=det) for i, r in resultados.items()])


def agregar_documento(mov: pd.DataFrame | None, id_: str, *, usuario: str, nombre: str, link: str
                      ) -> tuple[pd.DataFrame | None, str]:
    if not _txt(nombre):
        return None, "Poné el nombre del documento."
    if not _txt(link).startswith("http"):
        return None, "Falta el link del documento."
    return _con(mov, [_mov(id_, DOCUMENTO, usuario, detalle=_txt(nombre), ref=_txt(link))]), ""


def pasos_protocolo(raw: pd.DataFrame | None) -> pd.DataFrame:
    """Los pasos del protocolo de mora (vacío = sin protocolo): paso, a cuántos días de vencida, detalle."""
    x = _base(raw, COL_PROTOCOLO)
    x = x[x["paso"] != ""].copy()
    x["_dias"] = _num(x["dias"]).astype(int) if len(x) else pd.Series(dtype=int)
    return x.sort_values("_dias").reset_index(drop=True)


def guardar_protocolo(pasos: pd.DataFrame, usuario: str) -> pd.DataFrame:
    filas = []
    for k, r in enumerate(pasos.to_dict("records")):
        paso = _txt(r.get("Paso") or r.get("paso"))
        if not paso:
            continue
        filas.append({"orden": str(k + 1), "paso": paso, "dias": str(int(numero(r.get("Días") or r.get("dias")))),
                      "detalle": _txt(r.get("Detalle") or r.get("detalle")), "usuario": usuario, "creado_el": _ahora()})
    return pd.DataFrame(filas, columns=COL_PROTOCOLO)


def protocolo_pendiente(d: pd.DataFrame, mov: pd.DataFrame | None, pasos: pd.DataFrame) -> pd.Series:
    """El paso del protocolo que le toca a cada crio vencida (el primero cuyo plazo ya pasó y no se hizo)."""
    if d.empty or pasos is None or pasos.empty:
        return pd.Series([""] * len(d), index=d.index, dtype=object)
    m = normalizar_mov(mov)
    hechos = m[(m["tipo"] == PROTOCOLO) & (m["estado"] != ANULADO)]
    hechos_por = {k: set(g["resultado"]) for k, g in hechos.groupby("registro_id")} if len(hechos) else {}
    out = []
    for _, r in d.iterrows():
        if r["_situacion"] != VENCIDA or pd.isna(r["_dias"]):
            out.append("")
            continue
        vencida = -int(r["_dias"])
        hechos_r = hechos_por.get(r["id"], set())
        pend = next((p for p, di in zip(pasos["paso"], pasos["_dias"]) if vencida >= di and p not in hechos_r), "")
        out.append(pend)
    return pd.Series(out, index=d.index, dtype=object)


def registrar_protocolo(mov: pd.DataFrame | None, id_: str, paso: str, *, usuario: str, detalle: str = "",
                       fecha_: Any = None) -> pd.DataFrame:
    return _con(mov, [_mov(id_, PROTOCOLO, usuario, fecha=fecha_ or _hoy(), resultado=paso, detalle=detalle)])


def proximo_vencimiento(fecha_crio: Any, hoy: date | None = None) -> pd.Timestamp:
    """El primer aniversario de la crio después de hoy (cómo queda una crio «al día»)."""
    fc, h = fecha(fecha_crio), pd.Timestamp(hoy or _hoy()).normalize()
    if pd.isna(fc):
        return _mas_meses(h, 12)
    v = fc
    while v <= h:
        v = _mas_meses(v, 12)
    return v


def ajustar_vencimiento(mov: pd.DataFrame | None, id_: str, *, usuario: str, hasta: Any, motivo: str
                        ) -> tuple[pd.DataFrame | None, str]:
    if pd.isna(fecha(hasta)):
        return None, "Poné la fecha."
    if not _txt(motivo):
        return None, "Escribí el motivo."
    return _con(mov, [_mov(id_, AJUSTE, usuario, hasta=_iso(hasta), detalle=motivo)]), ""


def cambiar_estado(raw: pd.DataFrame | None, mov: pd.DataFrame | None, id_: str, estado: str, motivo: str, *,
                   usuario: str) -> tuple[pd.DataFrame | None, pd.DataFrame | None, str]:
    if estado not in ESTADOS:
        return None, None, "Elegí el estado."
    if estado != VIGENTE and not _txt(motivo):
        return None, None, "Escribí el motivo."
    x = normalizar(raw)
    idx = x.index[x["id"] == id_]
    if not len(idx):
        return None, None, "No encontré la crio."
    i = idx[0]
    antes = x.at[i, "estado"]
    x.at[i, "estado"], x.at[i, "motivo_estado"] = estado, ("" if estado == VIGENTE else _txt(motivo))
    x.at[i, "modificado_por"], x.at[i, "modificado_el"] = usuario, _ahora()
    nota = f"Estado: {antes} → {estado}" + (f" · {motivo}" if _txt(motivo) else "")
    return x, _con(mov, [_mov(id_, NOTA, usuario, detalle=nota)]), ""


def anular_mov(mov: pd.DataFrame | None, caja: pd.DataFrame | None, caja_hist: pd.DataFrame | None, mov_id: str,
               motivo: str, *, usuario: str) -> dict[str, Any]:
    """Anula un movimiento; si era un cobro en efectivo, también anula el ingreso en Caja Administración."""
    from vitae.modulos import caja_administracion as ca

    out: dict[str, Any] = {"mov": None, "caja": None, "caja_hist": None, "error": ""}
    if not _txt(motivo):
        out["error"] = "Escribí el motivo."
        return out
    m = normalizar_mov(mov)
    idx = m.index[m["id"] == mov_id]
    if not len(idx):
        out["error"] = "No encontré el movimiento."
        return out
    i = idx[0]
    if m.at[i, "estado"] == ANULADO:
        out["error"] = "Ya estaba anulado."
        return out
    if m.at[i, "caja_id"]:
        c2, h2, err = ca.anular(caja, caja_hist, m.at[i, "caja_id"], f"Anulado en Criopreservación: {motivo}",
                                usuario=usuario)
        if err:
            out["error"] = f"No pude anular el recibo en Caja Administración: {err}"
            return out
        out.update({"caja": c2, "caja_hist": h2})
    m.at[i, "estado"], m.at[i, "anulado_por"], m.at[i, "anulado_el"] = ANULADO, usuario, _ahora()
    m.at[i, "motivo_anulacion"] = _txt(motivo)
    out["mov"] = m
    return out


def puede_anular(m: pd.Series | dict[str, Any], usuario: str, es_admin: bool) -> bool:
    """Los administradores anulan cualquier carga; los demás, las que cargaron ellos."""
    return bool(es_admin) or (_txt(m.get("usuario")).lower() == _txt(usuario).lower() and _txt(usuario) != "")


def eliminar_crio(raw: pd.DataFrame | None, mov: pd.DataFrame | None, caja: pd.DataFrame | None,
                  caja_hist: pd.DataFrame | None, id_: str, motivo: str, *, usuario: str) -> dict[str, Any]:
    """Crio cargada por error: sale de la planilla; su historia queda anulada (con el motivo) y los cobros en
    efectivo se anulan en Caja Administración. Queda una marca para que la carga automática no la vuelva a crear."""
    from vitae.modulos import caja_administracion as ca

    out: dict[str, Any] = {"raw": None, "mov": None, "caja": None, "caja_hist": None, "error": ""}
    if not _txt(motivo):
        out["error"] = "Escribí el motivo (por ejemplo, «cargada dos veces»)."
        return out
    x = normalizar(raw)
    idx = x.index[x["id"] == id_]
    if not len(idx):
        out["error"] = "No encontré la crio."
        return out
    f = x.loc[idx[0]]
    m = normalizar_mov(mov)
    activos = m.index[(m["registro_id"] == id_) & (m["estado"] != ANULADO)]
    c2, h2 = caja, caja_hist
    for i in activos:
        if m.at[i, "caja_id"]:
            c2, h2, err = ca.anular(c2, h2, m.at[i, "caja_id"], f"Crio eliminada en Criopreservación: {motivo}",
                                    usuario=usuario)
            if err:
                out["error"] = f"No pude anular el recibo en Caja Administración: {err}"
                return out
            out["caja"], out["caja_hist"] = c2, h2
        m.at[i, "estado"], m.at[i, "anulado_por"], m.at[i, "anulado_el"] = ANULADO, usuario, _ahora()
        m.at[i, "motivo_anulacion"] = f"Crio eliminada: {_txt(motivo)}"
    resumen = f"{f['tipo']} de {f['paciente']} ({fmt_fecha(f['fecha_crio'])}, {f['cantidad'] or '?'})"
    marca = _mov(id_, NOTA, usuario, detalle=f"Crio eliminada por error de carga · {resumen} · {_txt(motivo)}")
    marca.update({"estado": ANULADO, "anulado_por": usuario, "anulado_el": _ahora(), "motivo_anulacion": _txt(motivo),
                  "ref": f["ref"]})
    out["mov"] = _con(m, [marca])
    out["raw"] = x.drop(index=idx[0]).reset_index(drop=True)
    return out


# ---------------------------------------------------------------------------
# Cobros de crio que están en Caja Administración (cargados ahí o importados del Excel de recibos)
# ---------------------------------------------------------------------------
_CLAVE_CRIO = re.compile(r"\b(crio|criopreserv|mantenimiento|mant|anualidad)")


def _tokens(t: Any) -> set[str]:
    return {w for w in _norm(t).split() if len(w) > 2 and not w.isdigit() and w not in {"del", "los", "las", "de"}}


def parecido(a: Any, b: Any) -> float:
    """0 a 1: qué tan parecidos son dos nombres (orden y una letra no importan: «ALMEMDRA MARIA» ≈ «ALMENDRA, MARIA ROSA»)."""
    import difflib

    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    comunes = 0
    for x in ta:
        if x in tb or any(difflib.SequenceMatcher(None, x, y).ratio() >= 0.84 for y in tb):
            comunes += 1
    return comunes / min(len(ta), len(tb)) if comunes >= min(2, len(ta), len(tb)) else 0.0


def _tipo_de_concepto(c: str) -> str:
    n = _norm(c)
    if "ovocit" in n or "ovul" in n:
        return "Óvulos"
    if "semen" in n:
        return "Semen"
    if "embri" in n:
        return "Embriones"
    return ""


def _meses_de_concepto(c: str, importe_ars: float, tarifa: float) -> float:
    n = _norm(c)
    if re.search(r"\b(seis|6) meses", n):
        return 6.0
    if re.search(r"\b(a cuenta|deja a cuenta)", n) and tarifa > 0 and importe_ars > 0:
        return max(1.0, min(24.0, round(importe_ars / tarifa * 12)))
    return 12.0


def _ultima_fecha_planilla(texto: str) -> pd.Timestamp:
    """El último pago que anotó la planilla (en «Crio inicial» y «Último pago»; no el vencimiento)."""
    partes = [p for p in _txt(texto).split(" · ") if p.startswith(("Crio inicial:", "Último pago:"))]
    partes = [re.split(r"(?i)\b(hasta|vto|vence)\b", p)[0] for p in partes]
    fs = []
    for m in _FECHA_RE.finditer(" ".join(partes)):
        f = fecha(m.group(0))
        if pd.notna(f):
            fs.append(f)
    return max(fs) if fs else pd.NaT


def cobros_en_caja(d: pd.DataFrame, mov: pd.DataFrame | None, caja: pd.DataFrame | None, tarifa: float = 0.0
                   ) -> pd.DataFrame:
    """Ingresos de Caja Administración que son mantenimientos de crio y todavía no están en ninguna crio, con la
    crio que les corresponde (por el nombre de la paciente y el tipo). Lo que la planilla ya tenía (pagos con
    fecha anterior a la última fecha anotada en la planilla) no se propone."""
    from vitae.modulos import caja_administracion as ca

    cols = ["caja_id", "recibo", "fecha", "paciente_caja", "concepto", "importe", "moneda", "cotizacion",
            "registro_id", "paciente", "tipo", "parecido", "meses", "otras"]
    c = ca.preparar(caja)
    if c.empty or d.empty:
        return pd.DataFrame(columns=cols)
    m = normalizar_mov(mov)
    usados = set(m.loc[m["estado"] != ANULADO, "caja_id"]) - {""}
    c = c[(c["tipo"] == ca.INGRESO) & c["_activo"] & ~c["id"].isin(usados)
          & c["concepto"].map(lambda t: bool(_CLAVE_CRIO.search(_norm(t))))
          & ~c["observaciones"].str.contains("[CRIO:", regex=False)]
    vivos = d[d["_situacion"] != FINALIZADA]
    filas = []
    for _, r in c.sort_values("_fecha").iterrows():
        t_hint = _tipo_de_concepto(r["concepto"])
        cand = vivos if not t_hint else vivos[vivos["tipo"] == t_hint]
        puntajes = [(parecido(r["paciente"], p + " " + pa), i) for i, p, pa in
                    zip(cand.index, cand["paciente"], cand["pareja"])]
        puntajes = [(sc, i) for sc, i in puntajes if sc >= 0.75]
        if not puntajes:
            continue
        puntajes.sort(key=lambda z: (-z[0], -(cand.at[z[1], "_fecha_crio"].value if pd.notna(cand.at[z[1], "_fecha_crio"]) else 0)))
        sc, i = puntajes[0]
        reg = cand.loc[i]
        ult = _ultima_fecha_planilla(reg["planilla"])
        if pd.notna(ult) and pd.notna(r["_fecha"]) and r["_fecha"] <= ult + pd.Timedelta(days=15):
            continue  # ya estaba en la planilla
        en_pesos = r["_importe"] * (r["_cotizacion"] if r["moneda"] == "USD" and r["_cotizacion"] > 0 else 1)
        filas.append({"caja_id": r["id"], "recibo": r["numero_recibo"], "fecha": r["_fecha"], "paciente_caja": r["paciente"],
                      "concepto": r["concepto"], "importe": float(r["_importe"]), "moneda": r["moneda"],
                      "cotizacion": float(r["_cotizacion"]), "registro_id": reg["id"], "paciente": reg["paciente"],
                      "tipo": reg["tipo"], "parecido": round(sc, 2),
                      "meses": _meses_de_concepto(r["concepto"], en_pesos if r["moneda"] != "USD" else 0, tarifa),
                      "otras": int(len(puntajes) - 1)})
    return pd.DataFrame(filas, columns=cols)


def vincular_cobros(raw: pd.DataFrame | None, mov: pd.DataFrame | None, cobros: pd.DataFrame, *, usuario: str,
                    hoy: date | None = None) -> tuple[pd.DataFrame, int]:
    """Pasa los cobros de caja elegidos a la historia de cada crio (en orden de fecha: cada uno cubre desde donde
    quedó cubierta). No toca Caja Administración: el ingreso ya está ahí."""
    d = preparar(raw, mov, hoy)
    cur = dict(zip(d["id"], d["_hasta"]))
    crio = dict(zip(d["id"], d["_fecha_crio"]))
    filas = []
    for _, r in cobros.sort_values("fecha").iterrows():
        desde = cur.get(r["registro_id"])
        if desde is None or pd.isna(desde):
            desde = crio.get(r["registro_id"], pd.NaT)
        if pd.isna(desde):
            desde = fecha(r["fecha"])
        hasta = _mas_meses(desde, float(r["meses"] or 12))
        cur[r["registro_id"]] = hasta
        filas.append(_mov(r["registro_id"], PAGO, usuario, fecha=r["fecha"], forma="Efectivo",
                          meses=f"{float(r['meses']):g}", importe=f"{float(r['importe']):.2f}", moneda=r["moneda"],
                          cotizacion=f"{float(r['cotizacion']):.2f}" if float(r["cotizacion"] or 0) > 0 else "",
                          desde=desde.strftime("%Y-%m-%d"), hasta=hasta.strftime("%Y-%m-%d"), caja_id=r["caja_id"],
                          numero_recibo=r["recibo"], detalle=f"De Caja Administración: {r['concepto']}"))
    return _con(mov, filas), len(filas)


# ---------------------------------------------------------------------------
# Análisis
# ---------------------------------------------------------------------------
def por_anio(d: pd.DataFrame) -> pd.DataFrame:
    if d.empty:
        return pd.DataFrame(columns=["Año", "Crios", "Unidades", "Vigentes", "Al día", "Vencidas"])
    x = d[d["_anio"] > 0]
    g = x.groupby("_anio")
    return pd.DataFrame({
        "Año": [int(a) for a in g.size().index], "Crios": g.size().values,
        "Unidades": g["_cantidad"].sum().astype(int).values,
        "Vigentes": g["_situacion"].apply(lambda s: int((s != FINALIZADA).sum())).values,
        "Al día": g["_situacion"].apply(lambda s: int(s.isin([AL_DIA, POR_VENCER]).sum())).values,
        "Vencidas": g["_situacion"].apply(lambda s: int((s == VENCIDA).sum())).values})


def cobrado_por_mes(mov: pd.DataFrame | None) -> pd.DataFrame:
    m = normalizar_mov(mov)
    p = m[(m["estado"] != ANULADO) & (m["tipo"] == PAGO)]
    if p.empty:
        return pd.DataFrame(columns=["Mes", "_mes", "Pagos", "Pesos", "Dólares"])
    p = p.assign(_f=_fechas(p["fecha"]), _i=_num(p["importe"]))
    p = p[p["_f"].notna()]
    p = p.assign(_mes=[f.strftime("%Y-%m") for f in p["_f"]])
    filas = []
    for mes, g in p.groupby("_mes"):
        filas.append({"Mes": mes, "_mes": mes, "Pagos": int(len(g)), "Pesos": float(g.loc[g["moneda"] != "USD", "_i"].sum()),
                      "Dólares": float(g.loc[g["moneda"] == "USD", "_i"].sum())})
    return pd.DataFrame(filas).sort_values("_mes").reset_index(drop=True)


def vencimientos_por_mes(d: pd.DataFrame, hoy: date | None = None, meses: int = 12) -> pd.DataFrame:
    """Mantenimientos que vencen en los próximos meses (renovaciones a cobrar)."""
    hoy_ts = pd.Timestamp(hoy or _hoy())
    v = d[d["_situacion"].isin([AL_DIA, POR_VENCER]) & d["_hasta"].notna()] if len(d) else d
    rango = pd.period_range(hoy_ts.to_period("M"), periods=meses, freq="M")
    cuenta = {p: 0 for p in rango}
    for h in (v["_hasta"] if len(v) else []):
        p = h.to_period("M")
        if p in cuenta:
            cuenta[p] += 1
    return pd.DataFrame({"Mes": [p.to_timestamp() for p in rango], "Vencen": list(cuenta.values())})


def por_obra_social(d: pd.DataFrame) -> pd.DataFrame:
    v = d[d["_situacion"] != FINALIZADA] if len(d) else d
    if v.empty:
        return pd.DataFrame(columns=["Obra social", "Crios", "Vencidas", "Debe"])
    os_ = v["obra_social"].map(lambda t: _txt(t).upper() or "SIN DATO")
    g = v.assign(_os=os_).groupby("_os")
    return (pd.DataFrame({"Obra social": g.size().index, "Crios": g.size().values,
                          "Vencidas": g["_situacion"].apply(lambda s: int((s == VENCIDA).sum())).values,
                          "Debe": g["_deuda"].sum().values})
            .sort_values("Crios", ascending=False).reset_index(drop=True))


def antiguedad_deuda(d: pd.DataFrame) -> pd.DataFrame:
    v = d[d["_situacion"] == VENCIDA] if len(d) else d
    tramos = [("1 año", 1, 1), ("2 años", 2, 2), ("3 a 4 años", 3, 4), ("5 años o más", 5, 999)]
    return pd.DataFrame([{"Debe": n, "Crios": int(((v["_anios_debe"] >= a) & (v["_anios_debe"] <= b)).sum()) if len(v) else 0,
                          "Monto": float(v.loc[(v["_anios_debe"] >= a) & (v["_anios_debe"] <= b), "_deuda"].sum()) if len(v) else 0.0}
                         for n, a, b in tramos])


def recuperado_por_mes(d: pd.DataFrame, mov: pd.DataFrame | None) -> pd.DataFrame:
    """Lo que se cobró de mantenimientos que ya estaban vencidos (deuda recuperada), por mes."""
    m = normalizar_mov(mov)
    p = m[(m["estado"] != ANULADO) & (m["tipo"] == PAGO)]
    if p.empty:
        return pd.DataFrame(columns=["Mes", "_mes", "Pagos", "Pesos", "Dólares"])
    p = p.assign(_f=_fechas(p["fecha"]), _d=_fechas(p["desde"]), _i=_num(p["importe"]))
    p = p[p["_f"].notna() & p["_d"].notna() & (p["_d"] < p["_f"] - pd.Timedelta(days=15))]
    if p.empty:
        return pd.DataFrame(columns=["Mes", "_mes", "Pagos", "Pesos", "Dólares"])
    p = p.assign(_mes=[f.strftime("%Y-%m") for f in p["_f"]])
    return pd.DataFrame([{"Mes": k, "_mes": k, "Pagos": int(len(g)), "Pesos": float(g.loc[g["moneda"] != "USD", "_i"].sum()),
                          "Dólares": float(g.loc[g["moneda"] == "USD", "_i"].sum())} for k, g in p.groupby("_mes")])


def renovacion(d: pd.DataFrame, mov: pd.DataFrame | None, hoy: date | None = None) -> dict[str, Any]:
    """De los mantenimientos que vencieron en los últimos 12 meses (y hace más de 60 días), cuántos se renovaron
    dentro de los 60 días."""
    hoy_ts = pd.Timestamp(hoy or _hoy())
    m = normalizar_mov(mov)
    m = m.assign(_o=range(len(m))).sort_values(["creado_el", "_o"], kind="mergesort")
    vencieron = renovaron = 0
    grupos = {k: g for k, g in m.groupby("registro_id")} if len(m) else {}
    for _, r in d[d["_situacion"] != FINALIZADA].iterrows():
        g = grupos.get(r["id"], m.iloc[0:0])
        base = r["cubierto_hasta"] or ("" if r["hoja"] else hasta_inicial(r["fecha_crio"], r["obra_social"], r["primer_anio"]))
        _, periodos = cadena(base, g)
        fechas_pago = {i: fecha(f) for i, f in zip(g["id"], g["fecha"])}
        cortes = [fecha(base)] + [h for _, h in periodos.values()]
        for v in cortes:
            if pd.isna(v) or not (hoy_ts - pd.Timedelta(days=365) <= v <= hoy_ts - pd.Timedelta(days=60)):
                continue
            vencieron += 1
            if any(de == v and pd.notna(fechas_pago.get(i)) and fechas_pago[i] <= v + pd.Timedelta(days=60)
                   for i, (de, _) in periodos.items()):
                renovaron += 1
    return {"vencieron": vencieron, "renovaron": renovaron,
            "pct": (renovaron / vencieron * 100) if vencieron else None}


def avance_hoy(d: pd.DataFrame, mov: pd.DataFrame | None, hoy: date | None = None) -> dict[str, int]:
    """Avisos de hoy: cuántos se registraron y cuántos quedan."""
    hoy_iso = pd.Timestamp(hoy or _hoy()).strftime("%Y-%m-%d")
    m = normalizar_mov(mov)
    hechos = m[(m["tipo"] == CONTACTO) & (m["estado"] != ANULADO) & (m["fecha"] == hoy_iso) & (m["usuario"] != AUTOMATICO)]
    return {"hechos": int(hechos["registro_id"].nunique()), "quedan": int(d["_avisar_hoy"].sum()) if len(d) else 0}


def tabla_planilla(d: pd.DataFrame) -> pd.DataFrame:
    """Como la planilla: fecha crio, paciente, médico, DNI, cantidad, PGTA, obra social, cubierto hasta, situación…"""
    if d.empty:
        return pd.DataFrame()
    return pd.DataFrame({
        "Fecha crio": d["_fecha_crio"].dt.strftime("%d/%m/%Y").fillna(""),
        "Paciente": d["paciente"] + d["pareja"].map(lambda p: f" / {p}" if p else ""),
        "Tipo": d["tipo"], "Médico": d["medico"], "DNI": d["dni"],
        "Cant.": [("" if pd.isna(c) else (f"{int(q)} de {int(c)}" if u else str(int(c))))
                  for c, q, u in zip(d["_cantidad"], d["_quedan"], d["_usados"])],
        "PGTA": d["pgta"], "Obra social": d["obra_social"],
        "Cubierto hasta": d["_hasta"].dt.strftime("%d/%m/%Y").fillna(""),
        "Situación": d["_situacion"],
        "Debe": [f"{a} año{'s' if a > 1 else ''}" if a else "" for a in d["_anios_debe"]],
        "Teléfono": d["telefono"], "Mail": d["mail"],
        "Ubicación": [" · ".join(v for v in (t, c, g, pj) if v) for t, c, g, pj in
                      zip(d["tanque"], d["canister"], d["goblet"], d["pajuelas"])],
        "Último aviso": d["_ult_aviso"].dt.strftime("%d/%m/%Y").fillna(""),
        "Observaciones": d["observaciones"]})


def excel(d: pd.DataFrame, mov: pd.DataFrame | None) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for t in TIPOS_CRIO:
            x = d[d["tipo"] == t] if len(d) else d
            if len(x):
                tabla_planilla(x.sort_values("_fecha_crio")).to_excel(w, index=False, sheet_name=t)
        m = normalizar_mov(mov)
        if len(m):
            pac = dict(zip(d["id"], d["paciente"])) if len(d) else {}
            m.assign(paciente=m["registro_id"].map(pac)).drop(columns=["id", "caja_id"]).to_excel(
                w, index=False, sheet_name="Movimientos")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Importar la planilla (CRIO 20xx: una hoja por año)
# ---------------------------------------------------------------------------
_ENC = {
    "fecha": ("fecha",), "paciente": ("paciente",), "medico": ("medico",), "dni": ("dni",),
    "cantidad": ("emb cong", "cantidad", "embriones", "ovulos", "muestras"), "pgta": ("pgta",),
    "inicial": ("crio inicial", "pagos"), "ultimo": ("ultimo pago",), "anios": ("anos cubiertos",),
    "vto": ("vencimiento", "vto"), "deuda": ("deudas", "deuda", "estado"), "os": ("obra social",),
    "tel": ("telefono", "telf", "tel"), "mail": ("mail",), "obs": ("observaciones", "obs"),
}


def _columnas(enc: list[Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for j, v in enumerate(enc):
        n = _norm(v)
        if not n:
            continue
        for k, alias in _ENC.items():
            if k not in out and any(n == a or n.startswith(a) for a in alias):
                out[k] = j
                break
    return out


def _es_fecha_celda(v: Any) -> bool:
    return isinstance(v, (date, datetime, pd.Timestamp)) or bool(_FECHA_RE.search(_txt(v)))


def _limpiar_nombre(t: str) -> str:
    t = _FECHA_RE.sub(" ", _txt(t))
    t = " ".join(w for w in t.split() if not re.search(r"\d", w))
    return t.strip(" ,-").upper()


def _primer_anio_de(texto: str, os_: str) -> str:
    n = _norm(texto)
    if not n:
        return "Obra social" if any(w in _norm(os_).split() for w in OS_CUBRE_PRIMER_ANIO) else "Sin dato"
    if re.search(r"\b(debe|no pago|no pgo|no registra|deuda|dbe)\b", n):
        return "Debe"
    if re.search(r"\b(sin cargo|s c)\b", n):
        return "Sin cargo"
    if re.search(r"\bcubr|\bobr|\bobs\b|\bob soc|\bfact", n):
        return "Obra social"
    if re.search(r"\b(pgo|pago|pag|abono|transf|trasnf|cancel)", n) or re.search(r"\b(ano|anio) \d{2}", n):
        return "Pagado"
    return "Sin dato"


def _anios_de(texto: str) -> int:
    m = re.search(r"(\d+)\s*\(?\s*a", _norm(texto))
    return int(m[1]) if m and 0 < int(m[1]) < 30 else 0


def _estado_de(*textos: str) -> tuple[str, str]:
    n = " ".join(_norm(t) for t in textos)
    for clave, motivo in (("descart", "Descartará"), ("donar", "Donará"), ("dona ", "Donará"), ("cesar", "Cesará")):
        if clave in n + " ":
            return BAJA_PEND, motivo
    return VIGENTE, ""


def _id_estable(fecha_iso: str, nombre: str, n: int) -> str:
    h = hashlib.md5(f"{fecha_iso}|{_norm(nombre)}|{n}".encode()).hexdigest()[:10].upper()
    return f"CR-{h}"


def leer_planilla(contenido: bytes, nombre: str = "") -> pd.DataFrame:
    """Lee todas las hojas (una por año). Devuelve una fila por crio con lo que se pudo entender y, en
    «revisar», lo que conviene mirar a mano."""
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(contenido), data_only=True, read_only=True)
    filas: list[dict[str, Any]] = []
    vistos: dict[str, int] = {}
    for ws in wb.worksheets:
        try:
            ws.reset_dimensions()
        except AttributeError:
            pass
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        enc_i = next((k for k, r in enumerate(rows[:8]) if any(_norm(v) == "paciente" for v in r)), None)
        if enc_i is None:
            continue
        cols = _columnas(rows[enc_i])
        if "paciente" not in cols:
            continue
        # La columna de observaciones a veces no tiene título: la que sigue a MAIL
        if "obs" not in cols and "mail" in cols:
            cols["obs"] = cols["mail"] + 1
        anio_hoja = int(ws.title) if re.fullmatch(r"\d{4}", _txt(ws.title)) else 0

        def cel(r: list[Any], k: str) -> Any:
            j = cols.get(k)
            return r[j] if j is not None and j < len(r) else None

        for k_fila, r in enumerate(rows[enc_i + 1:], start=enc_i + 2):
            if not any(_txt(v) for v in r):
                continue
            f_raw, p_raw = cel(r, "fecha"), cel(r, "paciente")
            if not _es_fecha_celda(f_raw) and _es_fecha_celda(p_raw):  # columnas cruzadas (hoja 2017)
                f_raw, p_raw = p_raw, f_raw
            nombre_pac = _txt(p_raw)
            if not re.search(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{2}", nombre_pac) or _norm(nombre_pac).startswith("total"):
                continue
            revisar: list[str] = []
            fc = fecha(f_raw)
            if pd.notna(fc) and anio_hoja and abs(fc.year - anio_hoja) > 1:
                revisar.append(f"la fecha decía {fc:%d/%m/%Y} (hoja {anio_hoja})")
                try:
                    fc = fc.replace(year=anio_hoja)
                except ValueError:
                    fc = pd.Timestamp(anio_hoja, fc.month, 28)
            if pd.isna(fc):
                revisar.append("sin fecha de crio")
            partes = re.split(r"\s*/\s*", nombre_pac, maxsplit=1)
            paciente = _limpiar_nombre(partes[0])
            pareja = _limpiar_nombre(partes[1]) if len(partes) > 1 else ""
            cant_raw = cel(r, "cantidad")
            cant = numero(cant_raw) if re.search(r"\d", _txt(cant_raw)) else 0
            if cant <= 0:
                revisar.append("sin cantidad")
            os_ = _txt(cel(r, "os")).upper()
            inicial, ultimo = _txt(cel(r, "inicial")), _txt(cel(r, "ultimo"))
            anios_txt, vto_txt, deuda_txt = _txt(cel(r, "anios")), _txt(cel(r, "vto")), _txt(cel(r, "deuda"))
            # Filas corridas una columna: el vencimiento quedó en otra celda
            celdas = [inicial, ultimo, anios_txt, vto_txt, deuda_txt]
            if not re.search(r"vto|\d", _norm(vto_txt)):
                otro = next((c for c in celdas if "vto" in _norm(c)), "")
                if otro:
                    vto_txt = otro
            anios = _anios_de(anios_txt) or next((_anios_de(c) for c in (inicial, ultimo, vto_txt)
                                                  if "ano" in _norm(c) and "debe" not in _norm(c) and _anios_de(c)), 0)
            primer = _primer_anio_de(inicial, os_)
            if primer == "Sin dato" and re.search(r"\b(debe|dbe) crio|crio inicial", _norm(f"{deuda_txt} {ultimo}")):
                primer = "Debe"
            vto = fecha(vto_txt) if re.search(r"\d", vto_txt) else pd.NaT
            por_anios = _mas_meses(fc, 12 * anios) if anios and pd.notna(fc) else pd.NaT
            hasta = pd.NaT
            if primer == "Debe" and not anios and pd.notna(fc):
                hasta = fc  # no pagó la crio inicial: debe desde el día de la crio
            elif pd.notna(vto) and pd.notna(fc) and vto >= fc + pd.Timedelta(days=300):
                hasta = vto
                if pd.notna(por_anios) and abs((vto - por_anios).days) > 45:
                    revisar.append(f"el vencimiento ({vto:%d/%m/%Y}) no coincide con {anios} año(s) cubierto(s)")
            elif pd.notna(por_anios):
                hasta = por_anios
                if pd.notna(vto):
                    revisar.append(f"el vencimiento decía {vto:%d/%m/%Y}; se tomó {anios} año(s) desde la crio")
            elif pd.notna(fc):
                if primer == "Sin dato" and not any(w in _norm(os_).split() for w in OS_CUBRE_PRIMER_ANIO):
                    revisar.append("sin datos de pago")  # queda «Sin datos» hasta que se revise
                else:
                    hasta = hasta_inicial(fc, os_, primer)
                    if not vto_txt:
                        revisar.append("sin vencimiento en la planilla")
            mail = _txt(cel(r, "mail"))
            obs_extra = []
            if mail and "@" not in mail:
                obs_extra.append(mail)
                mail = ""
            obs = _txt(cel(r, "obs"))
            ult_col = max(cols.values())
            extra_cols: list[str] = []
            for v in r[ult_col + 1:ult_col + 4]:  # notas sueltas al lado (no columnas copiadas de punta a punta)
                t = _txt(v) if not isinstance(v, (datetime, date)) else ""
                if t and t not in extra_cols and _norm(t) != _norm(nombre_pac) and t != obs:
                    extra_cols.append(t)
            estado, motivo = _estado_de(inicial, ultimo, deuda_txt, obs, anios_txt)
            planilla = " · ".join(t for t in [
                f"Crio inicial: {inicial}" if inicial else "", f"Último pago: {ultimo}" if ultimo else "",
                f"Años cubiertos: {anios_txt}" if anios_txt else "", f"Vencimiento: {vto_txt}" if vto_txt else "",
                f"Deuda/estado: {deuda_txt}" if deuda_txt else ""] if t)
            fiso = fc.strftime("%Y-%m-%d") if pd.notna(fc) else ""
            clave = f"{fiso}|{_norm(paciente)}"
            vistos[clave] = vistos.get(clave, 0) + 1
            filas.append({
                "id": _id_estable(fiso, paciente, vistos[clave]), "hoja": _txt(ws.title), "fila": k_fila,
                "tipo": "Embriones", "fecha_crio": fiso, "paciente": paciente, "pareja": pareja,
                "dni": re.sub(r"\.0$", "", _txt(cel(r, "dni"))), "medico": _txt(cel(r, "medico")).upper().strip(" ,"),
                "cantidad": str(int(cant)) if cant > 0 else "", "pgta": _txt(cel(r, "pgta")),
                "obra_social": os_, "telefono": _txt(cel(r, "tel")), "mail": mail, "primer_anio": primer,
                "cubierto_hasta": hasta.strftime("%Y-%m-%d") if pd.notna(hasta) else "",
                "estado": estado, "motivo_estado": motivo,
                "observaciones": " · ".join(t for t in obs_extra + [obs] + extra_cols if t)[:500],
                "planilla": planilla, "revisar": "; ".join(revisar)})
    wb.close()
    return pd.DataFrame(filas)


def importar(raw: pd.DataFrame | None, mov: pd.DataFrame | None, leidas: pd.DataFrame, *, usuario: str,
             actualizar: bool = False) -> tuple[pd.DataFrame, pd.DataFrame, int, int]:
    """Suma las crios de la planilla. Las que ya estaban (misma fecha y paciente) se dejan como están, salvo
    ``actualizar`` (pisa los datos de la planilla; los pagos y avisos cargados en la app se conservan).
    Las observaciones con avisos («mande mail 8/8/25») quedan también como avisos en su historia."""
    x = normalizar(raw)
    m = normalizar_mov(mov)
    ya = set(x["id"])
    nuevas, actualizadas, avisos = [], 0, []
    ahora = _ahora()
    for _, r in leidas.iterrows():
        datos = {c: _txt(r.get(c)) for c in COLUMNAS if c in leidas.columns}
        if r["id"] in ya:
            if actualizar:
                i = x.index[x["id"] == r["id"]][0]
                for c in ("tipo", "fecha_crio", "paciente", "pareja", "dni", "medico", "cantidad", "pgta", "obra_social",
                          "telefono", "mail", "primer_anio", "cubierto_hasta", "planilla", "revisar", "hoja"):
                    x.at[i, c] = datos.get(c, "")
                x.at[i, "modificado_por"], x.at[i, "modificado_el"] = usuario, ahora
                actualizadas += 1
            continue
        fila = {c: "" for c in x.columns}
        fila.update(datos)
        fila.update({"creado_por": usuario, "creado_el": ahora})
        nuevas.append(fila)
        for parte in re.split(r"\s*-\s*(?=\D)|;", datos.get("observaciones", "")):
            if re.search(r"\b(mail|mande|envie|llam|whats|mensaje|pedido|avis)", _norm(parte)):
                f_av = fecha(parte)
                if pd.notna(f_av):
                    medio = "Mail" if "mail" in _norm(parte) else "Llamada" if "llam" in _norm(parte) else "Otro"
                    avisos.append(_mov(r["id"], CONTACTO, usuario, fecha=f_av, medio=medio,
                                       detalle=f"De la planilla: {parte.strip()}"))
    x = pd.concat([x, pd.DataFrame(nuevas, columns=x.columns)], ignore_index=True)
    if avisos:
        m = pd.concat([m, pd.DataFrame(avisos, columns=m.columns)], ignore_index=True)
    return x, m, len(nuevas), actualizadas


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
_CSS = """<style>
.cr-k{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:.6rem;margin:.2rem 0 .9rem}
.cr-k div{border:1px solid #ECE4E8;border-radius:12px;padding:.65rem .8rem;background:#fff}
.cr-k b{display:block;font-size:.74rem;color:#7a6d73;font-weight:600;text-transform:uppercase;letter-spacing:.03em}
.cr-k span{display:block;font-size:1.35rem;font-weight:700;color:#2A0F1C;margin-top:.1rem}
.cr-k i{display:block;font-style:normal;font-size:.78rem;color:#7a6d73;margin-top:.1rem}
.cr-k .mal span{color:#B14E5E}.cr-k .ok span{color:#2F7D4F}.cr-k .amb span{color:#C58A32}
.cr-f{border:1px solid #ECE4E8;border-radius:14px;padding:1rem 1.1rem;background:#fff;margin:.3rem 0 .8rem}
.cr-f h3{margin:0 0 .2rem;font-size:1.25rem;color:#2A0F1C}
.cr-f .sub{color:#7a6d73;font-size:.86rem}
.cr-f .g{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:.4rem .9rem;margin-top:.7rem}
.cr-f .g b{display:block;font-size:.72rem;color:#7a6d73;text-transform:uppercase;font-weight:600}
.cr-f .g span{font-size:.95rem;color:#2A0F1C}
.cr-b{display:inline-block;border-radius:999px;padding:.1rem .6rem;font-size:.78rem;font-weight:700;margin-left:.4rem}
.cr-b.ok{background:#E5F2EA;color:#2F7D4F}.cr-b.amb{background:#FBF0DD;color:#9A6A1E}
.cr-b.mal{background:#F8E3E6;color:#B14E5E}.cr-b.gr{background:#EEEBED;color:#6E666B}
.cr-t{margin:.2rem 0 0;padding:0;list-style:none}
.cr-t li{border-left:3px solid #E5D7DE;padding:.25rem 0 .45rem .8rem;margin-left:.3rem;font-size:.9rem}
.cr-t li b{color:#2A0F1C}.cr-t li i{color:#7a6d73;font-style:normal;font-size:.8rem}
.cr-t li.an{opacity:.5;text-decoration:line-through}
.cr-b.az{background:#E3EEF4;color:#2F6F8F}
.cr-td b{display:block;font-size:.78rem;color:#7a6d73;font-weight:600;text-transform:uppercase;letter-spacing:.03em}
.cr-td span{display:block;font-size:1.9rem;font-weight:800;line-height:1.1;margin:.15rem 0}
.cr-td span.mal{color:#B14E5E}.cr-td span.ok{color:#2F7D4F}
.cr-td i{display:block;font-style:normal;font-size:.8rem;color:#7a6d73;min-height:2.2em}
</style>"""

_CLASE = {AL_DIA: "ok", POR_VENCER: "amb", VENCIDA: "mal", SIN_DATOS: "gr", BAJA_PEND: "amb", FINALIZADA: "gr"}


def _e(t: Any) -> str:
    import html

    return html.escape(_txt(t))


def _kpis(st: Any, items: list[tuple[str, str, str, str]]) -> None:
    st.markdown('<div class="cr-k">' + "".join(
        f'<div class="{c}"><b>{_e(k)}</b><span>{_e(v)}</span><i>{_e(s)}</i></div>' for k, v, s, c in items) + "</div>",
        unsafe_allow_html=True)


def render(st: Any, *, leer: Callable[[str], pd.DataFrame], guardar: Callable[[str, pd.DataFrame], Any],
           usuario: str, es_admin: bool = False, hoy: date | None = None, logo: Any = None) -> None:
    hoy = hoy or _hoy()
    usuario = _txt(usuario).lower()
    st.markdown(_CSS, unsafe_allow_html=True)
    aviso = st.session_state.pop("cr_aviso", None)
    if aviso:
        st.success(aviso)
    ir = st.session_state.pop("cr_ir", None)  # navegación pedida en la vuelta anterior (los widgets ya dibujados no se tocan)
    if ir:
        sec_ir, id_ir = ir
        st.session_state["cr_sec"] = sec_ir
        if id_ir:
            st.session_state["cr_ficha"] = id_ir
            st.session_state["cr_reabrir"] = id_ir
            st.session_state.pop("cr_pa_tabla", None)
    tar = leer(TABLA_TARIFAS)
    tarifa = tarifa_vigente(tar, hoy)
    raw, raw_mov = leer(TABLA), leer(TABLA_MOV)
    raw, raw_mov = _al_dia_solo(st, leer, guardar, raw, raw_mov, hoy)
    d = preparar(raw, raw_mov, hoy, tarifa)
    from vitae.modulos import caja_administracion as ca

    try:
        cobros = cobros_en_caja(d, raw_mov, leer(ca.TABLA), tarifa)
    except Exception:
        cobros = pd.DataFrame()
    try:
        textos = plantillas(leer(TABLA_MENSAJES))
    except Exception:
        textos = dict(MENSAJES_BASE)
    d["_deuda_tipo"] = clasificar_deuda(d, cobros) if len(d) else pd.Series(dtype=object)
    try:
        pasos = pasos_protocolo(leer(TABLA_PROTOCOLO))
    except Exception:
        pasos = pasos_protocolo(None)
    d["_protocolo"] = protocolo_pendiente(d, raw_mov, pasos)
    duplicados = posibles_duplicados(d, raw_mov) if len(d) else []
    ctx = {"leer": leer, "guardar": guardar, "usuario": usuario, "es_admin": es_admin, "hoy": hoy, "logo": logo,
           "tarifa": tarifa, "raw_mov": raw_mov, "cobros": cobros, "textos": textos, "pasos": pasos,
           "duplicados": duplicados, "d": d}
    cola = para_avisar(d)
    urgentes = int((cola["_etapa"] != DEUDA).sum()) if len(cola) else 0
    secciones = ["Hoy", f"Avisos ({urgentes})" if urgentes else "Avisos", "Pacientes", "Tanques", "Nueva crio"]
    if len(cobros):
        secciones.append(f"Cobros en caja ({len(cobros)})")
    secciones.append("Análisis")
    if es_admin:
        secciones += ["Configuración", "Importar"]
    pedida = st.session_state.get("cr_sec")
    if pedida and pedida not in secciones:  # «Avisos» → «Avisos (12)»
        st.session_state["cr_sec"] = next((x for x in secciones if x.split(" (")[0] == pedida.split(" (")[0]), "Hoy")
    sec = st.segmented_control("Sección", secciones, default="Hoy", key="cr_sec", label_visibility="collapsed") or "Hoy"
    base = sec.split(" (")[0]
    if not tarifa and base in ("Hoy", "Avisos"):
        st.warning("Falta el valor del mantenimiento anual: sin él los mensajes no dicen cuánto se paga."
                   + (" Cargalo en «Configuración»." if es_admin else " Pedíselo a Ramiro."))
    if d.empty and base not in ("Nueva crio", "Configuración", "Importar"):
        st.info("Todavía no hay criopreservaciones." + (" Traé la planilla en «Importar»." if es_admin else ""))
        return
    {"Hoy": _hoy_pantalla, "Avisos": _avisos, "Pacientes": _pacientes, "Tanques": _tanques, "Nueva crio": _nueva,
     "Cobros en caja": _cobros,
     "Análisis": _analisis, "Configuración": _configuracion, "Importar": _importar}[base](st, d, ctx)


def _al_dia_solo(st: Any, leer: Callable[[str], pd.DataFrame], guardar: Callable[[str, pd.DataFrame], Any],
                 raw: pd.DataFrame, raw_mov: pd.DataFrame, hoy: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Lo de Prácticas VMR y la Agenda se carga solo (una vez cada 30 minutos por sesión)."""
    from vitae.core import fecha as fx

    ahora = fx.ahora()
    ult = st.session_state.get("cr_auto_el")
    if ult is not None and (ahora - ult).total_seconds() < 1800:
        return raw, raw_mov
    st.session_state["cr_auto_el"] = ahora
    try:
        from vitae.core import permisos
        from vitae.modulos import criopreservacion_auto as auto

        nx, nm, hechos = auto.sincronizar(raw, raw_mov, leer("facturacion_vmr"), leer("agenda_quirofano"), hoy)
        if nx is None and nm is None:
            return raw, raw_mov
        with permisos.sistema():  # lo hace la app, no la usuaria
            if nx is not None:
                guardar(TABLA, nx)
            if nm is not None:
                guardar(TABLA_MOV, nm)
        st.session_state["cr_auto_hechos"] = hechos
        return (nx if nx is not None else raw), (nm if nm is not None else raw_mov)
    except Exception as exc:  # nunca frena el módulo
        print(f"[criopreservacion] carga automática: {type(exc).__name__}: {exc}")
        return raw, raw_mov


def _ir(st: Any, sec: str, id_: str = "") -> None:
    st.session_state["cr_ir"] = (sec, id_)
    st.rerun()


def _hoy_pantalla(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    r = resumen(d, ctx["raw_mov"], ctx["hoy"])
    custodia = " · ".join(f"{v['unidades']} {unidad(t, v['unidades'])}" for t, v in r["por_tipo"].items()) or "—"
    cob = " · ".join(dinero(v, mo) for mo, v in r["cobrado_mes"].items()) or dinero(0)
    n_pac = int(d.loc[d["_situacion"] != FINALIZADA, "_pkey"].nunique()) if len(d) else 0
    _kpis(st, [
        ("En custodia", f"{n_pac} pacientes", f"{r['crios']} crios · {custodia}", ""),
        ("Al día", str(r["al_dia"]), "mantenimiento pago", "ok"),
        ("Vencen en 60 días", str(r["por_vencer"]), f"{r['vencen_30']} en los próximos 30", "amb" if r["por_vencer"] else ""),
        ("Vencidas", str(r["vencidas"]), (f"deben {dinero(r['deuda'])}" if ctx["tarifa"] else ""),
         "mal" if r["vencidas"] else ""),
        ("Cobrado este mes", cob, f"{r['pagos_mes']} pagos", ""),
    ])
    cola = para_avisar(d)
    corregir = d[d["_corregir"]]
    revisar = d[d["_revisar"] & (d["_situacion"] != FINALIZADA)]
    bajas = d[d["_situacion"] == BAJA_PEND]
    urg = cola[cola["_etapa"] != DEUDA] if len(cola) else cola
    viejas = int((cola["_etapa"] == DEUDA).sum()) if len(cola) else 0
    av = avance_hoy(d, ctx["raw_mov"], ctx["hoy"])
    st.markdown("##### Para hacer hoy")
    tareas = [
        ("Avisos para enviar", len(urg), " · ".join(f"{int((urg['_etapa'] == e).sum())} {e.lower()}"
                                                    for e in (RECORDATORIO, VENCIDO, AVISO) if (urg["_etapa"] == e).any())
         + (f" · y {viejas} deudas viejas" if viejas else "") + (f" · hoy ya {av['hechos']} hechos" if av["hechos"] else ""),
         "Empezar", "Avisos", ":material/campaign:", ""),
        ("Cobros en caja para pasar", len(ctx["cobros"]), "recibos de crio de Caja Administración", "Ver",
         "Cobros en caja", ":material/link:", ""),
        ("Protocolo de mora", int((d["_protocolo"] != "").sum()), "pasos que ya tocan", "Ver", "Pacientes",
         ":material/gavel:", "Protocolo pendiente"),
        ("Contacto a corregir", len(corregir), "sin teléfono ni mail, o dato equivocado", "Ver", "Pacientes",
         ":material/contact_phone:", "Contacto a corregir"),
        ("Posibles duplicados", len(ctx["duplicados"]), "misma crio dos veces o nombre escrito distinto", "Revisar",
         "Pacientes", ":material/content_copy:", "Duplicados"),
        ("No encontradas en el tanque", int(d["_no_encontrado"].sum()), "según el último control", "Ver", "Pacientes",
         ":material/report:", "No encontradas en el tanque"),
        ("Sin ubicación", int(((d["tanque"] == "") & (d["_situacion"] != FINALIZADA)).sum()), "falta tanque / canister",
         "Ver", "Tanques", ":material/location_off:", ""),
        ("Para revisar", len(revisar), "datos de la planilla o cargadas solas", "Ver", "Pacientes", ":material/rule:",
         "A revisar"),
    ]
    tareas = [t for t in tareas if t[1] or t[0] in ("Avisos para enviar", "Cobros en caja para pasar")]
    for i in range(0, len(tareas), 4):
        fila = tareas[i:i + 4]
        cols = st.columns(4)
        for col, (titulo, n, sub, boton, destino, icono, filtro) in zip(cols, fila):
            with col.container(border=True):
                st.markdown(f'<div class="cr-td"><b>{_e(titulo)}</b><span class="{"mal" if n else "ok"}">{n}</span>'
                            f"<i>{_e(sub) if n else 'nada pendiente'}</i></div>", unsafe_allow_html=True)
                if n and st.button(boton, key=f"cr_hoy_{titulo}", icon=icono, use_container_width=True):
                    if filtro:
                        st.session_state["cr_pa_sit"] = filtro
                    _ir(st, destino)
    hechos = st.session_state.pop("cr_auto_hechos", None)
    m = normalizar_mov(ctx["raw_mov"])
    auto = m[(m["usuario"] == AUTOMATICO) & (m["estado"] != ANULADO)]
    auto = auto[_fechas(auto["creado_el"]) >= pd.Timestamp(ctx["hoy"]) - pd.Timedelta(days=14)] if len(auto) else auto
    nuevas = d[(d["creado_por"] == AUTOMATICO) & (_fechas(d["creado_el"]) >= pd.Timestamp(ctx["hoy"]) - pd.Timedelta(days=14))]
    if hechos or len(auto) or len(nuevas):
        with st.expander(f"Cargado solo desde Prácticas VMR y la Agenda ({len(auto) + len(nuevas)} en 14 días)",
                         expanded=bool(hechos)):
            pac = dict(zip(d["id"], d["paciente"]))
            filas = [{"Fecha": fmt_fecha(r["fecha"]), "Paciente": pac.get(r["registro_id"], ""), "Qué": r["tipo"],
                      "Detalle": r["detalle"]} for _, r in auto.iterrows()]
            filas += [{"Fecha": fmt_fecha(r["fecha_crio"]), "Paciente": r["paciente"], "Qué": "Crio nueva",
                       "Detalle": r["revisar"]} for _, r in nuevas.iterrows()]
            st.dataframe(pd.DataFrame(filas), hide_index=True, use_container_width=True)
    if r["vencidas"] and ctx["tarifa"]:
        _bloque_deuda(st, d, "cr_hoy_deuda")
    prox = d[(d["_situacion"] == POR_VENCER) & (d["_dias"] <= 30)].sort_values("_dias")
    if len(prox):
        st.markdown("##### Vencen en los próximos 30 días")
        _tabla_breve(st, prox, "cr_hoy_prox")
    if len(bajas):
        st.markdown("##### Bajas pendientes")
        _tabla_breve(st, bajas, "cr_hoy_bajas", motivo=True)


def _bloque_deuda(st: Any, d: pd.DataFrame, key: str) -> None:
    rd = resumen_deuda(d)
    total = rd["Monto"].sum()
    real = float(rd.loc[rd["Tipo"] == PENDIENTE, "Monto"].sum())
    st.markdown(f"##### Lo vencido: {dinero(total)} · deuda probable {dinero(real)}")
    ev = st.dataframe(rd, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row",
                      key=key, column_config={"Monto": st.column_config.NumberColumn("Monto", format="$ %.0f")})
    sel = _seleccion(ev)
    if sel and sel[0] < len(rd) and st.button(f"Ver «{rd.iloc[sel[0]]['Tipo']}»", key=f"{key}_ver",
                                             icon=":material/list:"):
        st.session_state["cr_pa_sit"] = f"Vencida · {rd.iloc[sel[0]]['Tipo']}"
        _ir(st, "Pacientes")


def _tabla_breve(st: Any, x: pd.DataFrame, key: str, motivo: bool = False) -> None:
    vista = pd.DataFrame({"Paciente": x["paciente"].values, "Tipo": x["tipo"].values,
                          "Vence": x["_hasta"].dt.strftime("%d/%m/%Y").fillna("").values,
                          "Días": [("" if pd.isna(v) else int(v)) for v in x["_dias"]],
                          "Último aviso": x["_ult_aviso"].dt.strftime("%d/%m/%Y").fillna("").values,
                          "Respuesta": x["_ult_resultado"].values})
    if motivo:
        vista["Motivo"] = x["motivo_estado"].values
    ev = st.dataframe(vista, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row",
                      key=key)
    sel = _seleccion(ev)
    if sel and sel[0] < len(x) and st.button(f"Abrir ficha de {x.iloc[sel[0]]['paciente']}", key=f"{key}_abrir",
                                             icon=":material/folder_open:"):
        _ir(st, "Pacientes", x.iloc[sel[0]]["id"])


def _avisos(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    cola_total = para_avisar(d)
    c1, c2 = st.columns([3, 2])
    urg = cola_total[cola_total["_etapa"] != DEUDA] if len(cola_total) else cola_total
    opciones = [f"Urgentes ({len(urg)})"] + [f"{e} ({int((cola_total['_etapa'] == e).sum())})" for e in ETAPAS
                                              if (cola_total["_etapa"] == e).any()]
    filtro = c1.pills("Etapa", opciones, default=opciones[0], key="cr_av_etapa", label_visibility="collapsed",
                      help="Urgentes: recordatorios, recién vencidas y avisos. Deuda: vencidas hace más de 3 meses.") \
        or opciones[0]
    modo = c2.segmented_control("Modo", ["Una por una", "Lista"], default="Una por una", key="cr_av_modo",
                                label_visibility="collapsed") or "Una por una"
    nombre = filtro.split(" (")[0]
    cola = urg if nombre == "Urgentes" else cola_total[cola_total["_etapa"] == nombre]
    av = avance_hoy(d, ctx["raw_mov"], ctx["hoy"])
    if av["hechos"]:
        st.caption(f"Hoy: {av['hechos']} paciente(s) avisada(s) · quedan {len(urg)} urgentes")
    if cola.empty:
        viejas = int((cola_total["_etapa"] == DEUDA).sum()) if len(cola_total) else 0
        st.success("No hay avisos urgentes para hoy." + (f" Quedan {viejas} deudas viejas en «Deuda»." if viejas else
                                                          " Las próximas aparecen solas cuando les toque."))
        prox = d[d["_proximo"].notna() & (d["_proximo"] > pd.Timestamp(ctx["hoy"]))].sort_values("_proximo").head(10)
        if len(prox):
            st.markdown("##### Próximos seguimientos")
            st.dataframe(pd.DataFrame({"Paciente": prox["paciente"], "Volver a escribir": prox["_proximo"].dt.strftime("%d/%m/%Y"),
                                       "Respuesta": prox["_ult_resultado"]}), hide_index=True, use_container_width=True)
        return
    if modo == "Lista":
        _avisos_lista(st, cola, ctx)
        return
    i = int(st.session_state.get("cr_av_i", 0))
    i = min(max(i, 0), len(cola) - 1)
    st.session_state["cr_av_i"] = i
    f = cola.iloc[i]
    c3, c4, c5 = st.columns([1, 4, 1])
    if c3.button("Anterior", key="cr_av_ant", icon=":material/chevron_left:", disabled=i == 0, use_container_width=True):
        st.session_state["cr_av_i"] = i - 1
        st.rerun()
    c4.progress((i + 1) / len(cola), text=f"Paciente {i + 1} de {len(cola)} · {_e(f['_motivo_aviso'])}")
    if c5.button("Saltar", key="cr_av_sig", icon=":material/chevron_right:", disabled=i >= len(cola) - 1,
                 use_container_width=True):
        st.session_state["cr_av_i"] = i + 1
        st.rerun()
    _tarjeta_aviso(st, f, ctx, key=f"cr_av_{f['id']}", en_cola=True)


def _avisos_lista(st: Any, cola: pd.DataFrame, ctx: dict[str, Any]) -> None:
    msj = [mensaje_aviso(f, ctx["tarifa"], ctx["hoy"], ctx["textos"]) for _, f in cola.iterrows()]  # con datos de pago
    vista = pd.DataFrame({
        "Paciente": cola["paciente"].values, "Etapa": cola["_etapa"].values,
        "Vence": cola["_hasta"].dt.strftime("%d/%m/%Y").fillna("").values,
        "Días": [("" if pd.isna(v) else int(v)) for v in cola["_dias"]],
        "Último aviso": cola["_ult_aviso"].dt.strftime("%d/%m/%Y").fillna("—").values,
        "WhatsApp": [link_whatsapp(t, m) or None for t, m in zip(cola["telefono"], msj)],
        "Mail": [link_mail(ml, m) or None for ml, m in zip(cola["mail"], msj)],
        "Por qué": cola["_motivo_aviso"].values})
    cc = st.column_config
    ev = st.dataframe(vista, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="multi-row",
                      key="cr_av_lista", column_config={"WhatsApp": cc.LinkColumn("WhatsApp", display_text="Enviar"),
                                                         "Mail": cc.LinkColumn("Mail", display_text="Escribir")})
    sel = [i for i in _seleccion(ev) if i < len(cola)]
    if not sel:
        st.caption("Tocá «Enviar» para abrir WhatsApp con el mensaje armado; después marcá las enviadas.")
        return
    ids = [cola.iloc[i]["id"] for i in sel]
    c1, c2 = st.columns([2, 3])
    medio = c1.selectbox("Medio", MEDIOS, key="cr_av_l_medio", label_visibility="collapsed")
    if c2.button(f"Marcar {len(ids)} como enviados", key="cr_av_l_ok", type="primary", icon=":material/done_all:",
                 use_container_width=True):
        prox = {i: proximo_sugerido(e, ENVIADO, h, ctx["hoy"]) for i, e, h in
                zip(cola["id"], cola["_etapa"], cola["_hasta"])}
        nuevo = ctx["raw_mov"]
        for id_ in ids:
            f_ = cola.set_index("id").loc[id_]
            todas = [id_] + [i for i in crios_de(ctx["d"], {**f_.to_dict(), "id": id_})["id"] if i != id_]
            nuevo = registrar_aviso(nuevo, todas, usuario=ctx["usuario"], medio=medio, resultado=ENVIADO,
                                    proximo=prox.get(id_), detalle=f"Aviso: {f_['_etapa'].lower()}")
        _guardar(st, ctx, [(TABLA_MOV, nuevo)], f"{len(ids)} aviso(s) registrados.")


def _cabecera(st: Any, f: pd.Series, extra: str = "") -> None:
    sit = f["_situacion"]
    dias = f["_dias"]
    cuando = ("" if pd.isna(dias) else (f"venció hace {int(-dias)} días" if dias < 0 else
                                        "vence hoy" if dias == 0 else f"vence en {int(dias)} días"))
    cant = "" if pd.isna(f["_cantidad"]) else (
        f"{int(f['_quedan'])} de {int(f['_cantidad'])} {unidad(f['tipo'], f['_cantidad'])}" if f["_usados"]
        else f"{int(f['_cantidad'])} {unidad(f['tipo'], f['_cantidad'])}")
    ult = (f"{f['_ult_aviso']:%d/%m/%Y} por {f['_ult_medio'] or 'aviso'} · {f['_ult_resultado']}"
           if pd.notna(f["_ult_aviso"]) else "nunca")
    datos = [("Criopreservado", f"{fmt_fecha(f['fecha_crio']) or '—'} · {cant or '?'}"),
             ("Cubierto hasta", fmt_fecha(f["_hasta"]) or "—"),
             ("Debe", (f"{f['_anios_debe']} año(s) · {dinero(f['_deuda'])}" if f["_anios_debe"] else "nada")),
             ("Obra social", f["obra_social"] or "—"), ("Teléfono", f["telefono"] or "—"), ("Mail", f["mail"] or "—"),
             ("Último aviso", ult)]
    if pd.notna(f["_proximo"]) and pd.notna(f["_ult_aviso"]) and f["_proximo"] > f["_ult_aviso"]:
        datos.append(("Volver a escribir", fmt_fecha(f["_proximo"])))
    ubic = " · ".join(f"{k} {v}" for k, v in (("Tanque", f.get("tanque", "")), ("Canister", f.get("canister", "")),
                                               ("Goblet", f.get("goblet", ""))) if v)
    if ubic or f.get("pajuelas"):
        datos.append(("Ubicación", ubic + (f" · {f['pajuelas']}" if f.get("pajuelas") else "")))
    emb = " · ".join(v for v in (f.get("dia", ""), f.get("calidad", ""), f.get("pgt_resultado", "")) if v)
    if emb:
        datos.append(("Embriología", emb))
    if pd.notna(f.get("_ult_control", pd.NaT)):
        datos.append(("Último control", f"{f['_ult_control']:%d/%m/%Y} · {f['_control']}"))
    st.markdown(
        f'<div class="cr-f"><h3>{_e(f["paciente"])}{(" / " + _e(f["pareja"])) if f["pareja"] else ""}'
        f'<span class="cr-b {_CLASE.get(sit, "gr")}">{_e(sit)}</span>'
        + (f'<span class="cr-b az">{_e(f["_etapa"])}</span>' if f["_etapa"] and sit != AL_DIA else "")
        + f'</h3><div class="sub">{_e(f["tipo"])} · {_e(cuando)}{(" · " + _e(f["motivo_estado"])) if f["motivo_estado"] else ""}'
        f'{(" · " + _e(extra)) if extra else ""}</div>'
        '<div class="g">' + "".join(f"<div><b>{_e(k)}</b><span>{_e(v)}</span></div>" for k, v in datos) + "</div>"
        + (f'<div class="sub" style="margin-top:.6rem">{_e(f["observaciones"])}</div>' if f["observaciones"] else "")
        + "</div>", unsafe_allow_html=True)


def _tarjeta_aviso(st: Any, f: pd.Series, ctx: dict[str, Any], key: str, en_cola: bool = False) -> None:
    """La paciente, el mensaje que le toca listo para mandar y qué pasó (con cuándo volver a escribirle)."""
    if en_cola:
        _cabecera(st, f)
    etapa = f["_etapa"] or (VENCIDO if f["_situacion"] == VENCIDA else AVISO)
    etapa = st.segmented_control("Mensaje", ETAPAS, default=etapa, key=f"{key}_et",
                                 help="Se elige solo según el vencimiento; podés usar otro.") or etapa
    otras = crios_de(ctx["d"], f).iloc[1:] if "d" in ctx else pd.DataFrame()
    if len(otras):
        st.caption("También tiene: " + " · ".join(
            f"{t.lower()} del {fc:%d/%m/%Y} ({s_})" if pd.notna(fc) else f"{t.lower()} ({s_})"
            for t, fc, s_ in zip(otras["tipo"], otras["_fecha_crio"], otras["_situacion"]))
            + ". El aviso queda registrado en todas.")
    texto = st.text_area("Mensaje", value=armar_mensaje(f, ctx["textos"][etapa], ctx["tarifa"], ctx["hoy"],
                                                         ctx["textos"].get(DATOS_PAGO, "")),
                         height=150, key=f"{key}_txt_{etapa}", label_visibility="collapsed")
    wa, ml = link_whatsapp(f["telefono"], texto), link_mail(f["mail"], texto)
    tel = re.sub(r"\D", "", _txt(f["telefono"]).split("/")[0])
    c1, c2, c3 = st.columns(3)
    if wa:
        c1.link_button("WhatsApp", wa, icon=":material/chat:", use_container_width=True, type="primary")
    else:
        c1.button("Sin WhatsApp", key=f"{key}_nowa", disabled=True, use_container_width=True)
    if ml:
        c2.link_button("Mail", ml, icon=":material/mail:", use_container_width=True)
    else:
        c2.button("Sin mail", key=f"{key}_noml", disabled=True, use_container_width=True)
    if len(tel) >= 8:
        c3.link_button("Llamar", f"tel:{tel}", icon=":material/call:", use_container_width=True)
    with st.expander("Copiar el mensaje (para otra app)"):
        st.code(texto, language=None, wrap_lines=True)
    st.markdown("**¿Qué pasó?**")
    res = st.pills("Resultado", RESULTADOS, default=ENVIADO, key=f"{key}_res", label_visibility="collapsed") or ENVIADO
    sug = proximo_sugerido(etapa, res, f["_hasta"], ctx["hoy"])
    c4, c5, c6 = st.columns([2, 2, 3])
    medio = c4.selectbox("Por dónde", MEDIOS, key=f"{key}_medio")
    prox = None
    if sug is not None:
        prox = c5.date_input("Volver a escribir", value=sug.date(), format="DD/MM/YYYY", key=f"{key}_prox_{res}_{etapa}")
    nota = c6.text_input("Nota", key=f"{key}_nota", placeholder="Paga el viernes, pide el CBU…")
    if res == DICE_PAGO:
        st.info("Si el pago ya está, registralo en la ficha («Cobrar») o en «Cobros en caja».")
    if res == BAJA_RES:
        st.warning("Queda como «Baja pendiente» y no se le escribe más hasta que se resuelva.")
    if res == EQUIVOCADO:
        st.warning("Queda en «Contacto a corregir» hasta que se cambie el teléfono o el mail.")
    etiqueta = "Guardar y seguir" if en_cola else "Guardar aviso"
    if st.button(etiqueta, type="primary", key=f"{key}_ok", icon=":material/done:", use_container_width=en_cola):
        ids = [f["id"]] + (list(otras["id"]) if len(otras) else [])
        nuevo = registrar_aviso(ctx["raw_mov"], ids, usuario=ctx["usuario"], medio=medio, resultado=res,
                                proximo=prox, detalle=" · ".join(t for t in (f"Aviso: {etapa.lower()}", nota) if t))
        pestanas: list[tuple[str, pd.DataFrame | None]] = [(TABLA_MOV, nuevo)]
        if res == BAJA_RES:
            x, nuevo2, err = cambiar_estado(ctx["leer"](TABLA), nuevo, f["id"], BAJA_PEND, nota or "Quiere dar de baja",
                                            usuario=ctx["usuario"])
            if not err:
                pestanas = [(TABLA, x), (TABLA_MOV, nuevo2)]
        _guardar(st, ctx, pestanas, f"Aviso a {f['paciente']} registrado.")


def _pacientes(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    c1, c2, c3, c0 = st.columns([3, 2, 1.4, 1.6])
    q = c1.text_input("Buscar paciente", key="cr_pa_q", placeholder="Buscar paciente: nombre, DNI, teléfono…",
                      label_visibility="collapsed", icon=":material/search:")
    sits = (["Todas", AL_DIA, POR_VENCER, VENCIDA] + [f"Vencida · {t}" for t in TIPOS_DEUDA]
            + [SIN_DATOS, BAJA_PEND, FINALIZADA, "Contacto a corregir", "A revisar", "Protocolo pendiente",
               "No encontradas en el tanque", "Sin ubicación", "Duplicados"])
    sit = c2.selectbox("Situación", sits, key="cr_pa_sit", label_visibility="collapsed")
    vista_modo = c0.segmented_control("Ver", ["Por paciente", "Por crio"], default="Por paciente", key="cr_pa_modo",
                                      label_visibility="collapsed") or "Por paciente"
    if sit == "Duplicados":
        _duplicados(st, d, ctx)
        return
    anios = sorted({int(a) for a in d["_anio"] if a}, reverse=True)
    anio = c3.selectbox("Año de crio", ["Todos los años"] + anios, key="cr_pa_anio", label_visibility="collapsed")
    x = _filtro_tipo(st, d, "cr_pa_tipo")
    if q:
        nq = _norm(q)
        texto = (x["paciente"] + " " + x["pareja"] + " " + x["dni"] + " " + x["telefono"] + " " + x["medico"]
                 + " " + x["obra_social"]).map(_norm)
        x = x[texto.str.contains(nq, regex=False)]
    if sit == "Contacto a corregir":
        x = x[x["_corregir"]]
    elif sit == "A revisar":
        x = x[x["_revisar"] & (x["_situacion"] != FINALIZADA)]
    elif sit.startswith("Vencida · "):
        x = x[x["_deuda_tipo"] == sit.split(" · ", 1)[1]]
    elif sit == "Protocolo pendiente":
        x = x[x["_protocolo"] != ""]
    elif sit == "No encontradas en el tanque":
        x = x[x["_no_encontrado"]]
    elif sit == "Sin ubicación":
        x = x[(x["tanque"] == "") & (x["_situacion"] != FINALIZADA)]
    elif sit != "Todas":
        x = x[x["_situacion"] == sit]
    if anio != "Todos los años":
        x = x[x["_anio"] == anio]
    x = x.sort_values(["_fecha_crio", "_orden"], ascending=[False, True], na_position="last")
    if vista_modo == "Por paciente":
        pp = por_paciente(x).sort_values(["_sit_rank", "_deuda"], ascending=[True, False])
        if sit == "Protocolo pendiente":
            paso = dict(zip(x["_pkey"], x["_protocolo"]))
            pp["Protocolo"] = pp["_pkey"].map(paso)
        vista_p = pp.drop(columns=["_pkey", "_id", "_deuda", "_sit_rank"])
        st.caption(f"{len(pp)} pacientes · {len(x)} crios"
                   + (f" · deben {dinero(float(x['_deuda'].sum()))}" if x["_deuda"].sum() else "")
                   + " · tocá una fila para abrir su historial")
        ev = st.dataframe(vista_p, hide_index=True, use_container_width=True, on_select="rerun",
                          selection_mode="single-row", key="cr_pa_tabla_p", height=min(36 * (len(vista_p) + 1) + 4, 420))
        sel = _seleccion(ev)
        ids_sel = [pp.iloc[sel[0]]["_id"]] if sel and sel[0] < len(pp) else []
        _abrir_desde_lista(st, d, ctx, ids_sel, x, q)
        return
    vista = pd.DataFrame({
        "Paciente": (x["paciente"] + x["pareja"].map(lambda p: f" / {p}" if p else "")).values,
        "Tipo": x["tipo"].values,
        "Cant.": [("" if pd.isna(c) else (int(q_) if pd.notna(q_) else int(c))) for c, q_ in zip(x["_cantidad"], x["_quedan"])],
        "Crio": x["_fecha_crio"].dt.strftime("%d/%m/%Y").fillna("").values,
        "Cubierto hasta": x["_hasta"].dt.strftime("%d/%m/%Y").fillna("").values,
        "Situación": x["_situacion"].values,
        "Debe": [dinero(v) if v else "" for v in x["_deuda"]],
        "Obra social": x["obra_social"].values,
        "Último aviso": x["_ult_aviso"].dt.strftime("%d/%m/%Y").fillna("").values,
        "Revisar": [(r or ("contacto" if c else "")) for r, c in zip(x["revisar"], x["_corregir"])],
        "Deuda": x["_deuda_tipo"].values if "_deuda_tipo" in x.columns else "",
    })
    if not (sit == VENCIDA or sit.startswith("Vencida · ")):
        vista = vista.drop(columns=["Deuda"])
    if sit not in ("A revisar", "Contacto a corregir"):
        vista = vista.drop(columns=["Revisar"])

    def color(s: pd.Series) -> list[str]:
        c = {AL_DIA: "color:#2F7D4F;font-weight:600", POR_VENCER: "color:#9A6A1E;font-weight:600",
             VENCIDA: "color:#B14E5E;font-weight:700", BAJA_PEND: "color:#9A6A1E", FINALIZADA: "color:#8A7F85"}
        return [c.get(v, "") for v in s]

    try:
        estilo = vista.style.apply(color, subset=["Situación"])
    except Exception:
        estilo = vista
    deuda_x = float(x["_deuda"].sum())
    st.caption(f"{len(x)} crios · {int(x['_quedan'].fillna(x['_cantidad']).fillna(0).sum())} en custodia"
               + (f" · deben {dinero(deuda_x)}" if deuda_x else "") + " · tocá una fila para abrir su historial")
    ev = st.dataframe(estilo, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row",
                      key="cr_pa_tabla", height=min(36 * (len(vista) + 1) + 4, 420))
    sel = _seleccion(ev)
    _abrir_desde_lista(st, d, ctx, [x.iloc[sel[0]]["id"]] if sel and sel[0] < len(x) else [], x, q)


def _abrir_desde_lista(st: Any, d: pd.DataFrame, ctx: dict[str, Any], ids_sel: list[str], x: pd.DataFrame,
                       q: str) -> None:
    abrir = st.session_state.pop("cr_reabrir", None)
    elegido = ""
    if ids_sel:
        elegido = ids_sel[0]
    elif q and x["_pkey"].nunique() == 1 and len(x):  # la búsqueda dejó una sola paciente
        elegido = crios_de(d, x.iloc[0], solo_vivas=False).iloc[0]["id"]
    if elegido:
        st.session_state["cr_ficha"] = elegido
        if st.session_state.get("cr_pa_ult") != elegido:  # recién elegida: se abre su ficha
            st.session_state["cr_pa_ult"] = elegido
            abrir = abrir or elegido
    actual = st.session_state.get("cr_ficha")
    c4, c5 = st.columns([3, 1])
    if actual in set(d["id"]):
        nom = d.loc[d["id"] == actual, "paciente"].iloc[0]
        if c4.button(f"Abrir historial de {nom}", key="cr_pa_abrir", type="primary", icon=":material/folder_open:",
                     use_container_width=True):
            abrir = actual
    c5.download_button("Excel", data=excel(d, ctx["raw_mov"]), file_name=f"criopreservacion_{ctx['hoy']:%Y%m%d}.xlsx",
                       icon=":material/download:", key="cr_pa_xls", use_container_width=True,
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    if abrir in set(d["id"]):
        _ventana_ficha(st, d, d[d["id"] == abrir].iloc[0], ctx)


def _duplicados(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    dup = ctx["duplicados"]
    if not dup:
        st.success("No hay posibles duplicados.")
        return
    por_id = d.set_index("id")
    for a, b, motivo in dup[:30]:
        fa, fb = por_id.loc[a], por_id.loc[b]
        with st.container(border=True):
            st.markdown(f"**{motivo}**")
            c1, c2 = st.columns(2)
            for col, fx_ in ((c1, fa), (c2, fb)):
                col.markdown(f"{_e(fx_['paciente'])}{(' / ' + _e(fx_['pareja'])) if fx_['pareja'] else ''}  \n"
                             f"{_e(fx_['tipo'])} · crio {_e(fmt_fecha(fx_['fecha_crio']) or '—')} · "
                             f"{_e(fx_['cantidad'] or '?')} · {_e(fx_['obra_social'] or '—')} · DNI {_e(fx_['dni'] or '—')}")
            b1, b2, b3 = st.columns(3)
            opciones = []
            if "dos veces" in motivo:
                opciones.append(("duplicada", "Es la misma crio (dar de baja la 2.ª)", b1))
            else:
                opciones.append(("mismo nombre", "Es la misma paciente (unificar nombre)", b1))
            opciones.append(("distintas", "Son distintas", b2))
            for decision, etiqueta, col in opciones:
                if col.button(etiqueta, key=f"cr_dup_{decision}_{a}_{b}", use_container_width=True):
                    x, m, err = resolver_duplicado(ctx["leer"](TABLA), ctx["raw_mov"], a, b, decision, usuario=ctx["usuario"])
                    if err:
                        st.error(err)
                    else:
                        _guardar(st, ctx, [(TABLA, x), (TABLA_MOV, m)], "Listo.")
    if len(dup) > 30:
        st.caption(f"Y {len(dup) - 30} más: aparecen a medida que se resuelven estos.")


def _ventana_ficha(st: Any, d: pd.DataFrame, f: pd.Series, ctx: dict[str, Any]) -> None:
    """La ficha completa de la paciente en una ventana: historia, avisar, cobrar, usos y datos."""
    c = {**ctx, "dialogo_id": f["id"]}

    def cuerpo() -> None:
        todas = crios_de(d, f, solo_vivas=False)
        g = f
        if len(todas) > 1:  # todas las crios de la paciente en la misma ventana
            et = {i: f"{t} · {fc:%d/%m/%Y}" if pd.notna(fc) else t for i, t, fc in
                  zip(todas["id"], todas["tipo"], todas["_fecha_crio"])}
            elegida = st.segmented_control("Crio", list(et), default=f["id"], format_func=lambda i: et[i],
                                           key=f"cr_vf_sel_{f['id']}", label_visibility="collapsed") or f["id"]
            g = todas[todas["id"] == elegida].iloc[0]
            c["dialogo_id"] = g["id"]
        _ficha(st, d, g, c)

    titulo = f["paciente"] + (f" / {f['pareja']}" if f["pareja"] else "")
    try:
        st.dialog(titulo, width="large")(cuerpo)()
    except (TypeError, AttributeError):  # sin ventanas: se muestra debajo
        st.divider()
        _ficha(st, d, f, ctx)


def _ficha(st: Any, d: pd.DataFrame, f: pd.Series, ctx: dict[str, Any]) -> None:
    mov = normalizar_mov(ctx["raw_mov"])
    mv = mov[mov["registro_id"] == f["id"]]
    otras = crios_de(d, f, solo_vivas=False).iloc[1:] if "_pkey" in d.columns else d.iloc[0:0]
    _cabecera(st, f)
    if f["revisar"]:
        st.warning(f"Revisar de la planilla: {f['revisar']}.")
    if f["_corregir"]:
        st.warning("Contacto a corregir: " + ("el último aviso dio «dato equivocado»." if f["_ult_resultado"] == EQUIVOCADO
                                               else "no tiene teléfono ni mail válidos.") + " Cambialo en «Datos».")
    if f.get("_protocolo"):
        st.warning(f"Protocolo de mora: toca «{f['_protocolo']}» (pestaña «Usos y estado»).")
    if f["_no_encontrado"]:
        st.error("En el último control de tanque no se encontró. Revisar con embriología.")
    if len(otras) and not ctx.get("dialogo_id"):
        st.info("Tiene otra(s) crio(s): " + " · ".join(
            f"{t} {fc:%d/%m/%Y}" if pd.notna(fc) else t for t, fc in zip(otras["tipo"], otras["_fecha_crio"])))
    tabs = st.tabs(["Historia", "Avisar", "Pagos", "Usos y estado", "Documentos", "Datos"])
    with tabs[0]:
        _historia(st, f, mv, ctx)
    with tabs[1]:
        _tarjeta_aviso(st, f, ctx, key=f"cr_fa_{f['id']}")
    with tabs[2]:
        _cobrar(st, f, ctx)
    with tabs[3]:
        _usar(st, f, d, ctx)
    with tabs[4]:
        _documentos(st, f, mv, ctx)
    with tabs[5]:
        _editar(st, f, ctx)
        _eliminar(st, f, mv, ctx)


def _eliminar(st: Any, f: pd.Series, mv: pd.DataFrame, ctx: dict[str, Any]) -> None:
    """Borrar una crio cargada por error (administradores, o quien la cargó)."""
    if not (ctx["es_admin"] or (_txt(f.get("creado_por")).lower() == ctx["usuario"].lower() and ctx["usuario"])):
        return
    k = f"cr_del_{f['id']}"
    with st.expander("Eliminar esta crio (cargada por error)", icon=":material/delete:"):
        activos = mv[(mv["estado"] != ANULADO) & mv["tipo"].isin([PAGO, COBERTURA, *USOS])]
        if len(activos):
            st.warning(f"Tiene {len(activos)} pago(s) / uso(s) cargados: se anulan también"
                       + (" (y los recibos en Caja Administración)." if (activos["caja_id"] != "").any() else "."))
        motivo = st.text_input("Motivo", key=f"{k}_mot", placeholder="Cargada dos veces, paciente equivocada…")
        ok = st.checkbox("Sí, eliminarla", key=f"{k}_chk")
        if st.button("Eliminar", type="primary", icon=":material/delete:", key=f"{k}_ok", disabled=not ok):
            from vitae.modulos import caja_administracion as ca

            res = eliminar_crio(ctx["leer"](TABLA), ctx["raw_mov"], ctx["leer"](ca.TABLA), ctx["leer"](ca.TABLA_HISTORIAL),
                                f["id"], motivo, usuario=ctx["usuario"])
            if res["error"]:
                st.error(res["error"])
                return
            ctx = {**ctx, "dialogo_id": None}
            st.session_state.pop("cr_ficha", None)
            _guardar(st, ctx, [(ca.TABLA, res["caja"]), (ca.TABLA_HISTORIAL, res["caja_hist"]), (TABLA_MOV, res["mov"]),
                               (TABLA, res["raw"])], f"Crio de {f['paciente']} eliminada.")


def _documentos(st: Any, f: pd.Series, mv: pd.DataFrame, ctx: dict[str, Any]) -> None:
    """Consentimientos y otros papeles de la crio (PDF en la carpeta de Drive de Vitae)."""
    docs = mv[(mv["tipo"] == DOCUMENTO) & (mv["estado"] != ANULADO)]
    for _, m in docs.iterrows():
        c1, c2 = st.columns([4, 1])
        c1.markdown(f"**{_e(m['detalle'])}** · {_e(fmt_fecha(m['fecha']))} · {_e(m['usuario'])}")
        if m["ref"]:
            c2.link_button("Abrir", m["ref"], icon=":material/open_in_new:", use_container_width=True)
    if docs.empty:
        st.caption("Todavía no tiene documentos.")
    k = f"cr_doc_{f['id']}"
    nombre = st.text_input("Nombre del documento", key=f"{k}_n", placeholder="Consentimiento de criopreservación…")
    arch = st.file_uploader("PDF", type=["pdf"], key=f"{k}_a")
    link = st.text_input("…o el link si ya está en Drive", key=f"{k}_l", placeholder="https://drive.google.com/…")
    if st.button("Guardar documento", key=f"{k}_ok", icon=":material/upload_file:"):
        url = _txt(link)
        if arch is not None and not url:
            try:
                from vitae.core import drive
                from vitae.core.config import _secret

                carpeta = str(_secret("CRIO_DRIVE_CARPETA", "") or "")
                nom = f"{f['paciente']} - {nombre or arch.name} - {ctx['hoy']:%Y%m%d}.pdf".replace("/", "-")
                url = drive.subir(nom, arch.getvalue(), carpeta)
            except Exception as exc:
                st.error(f"No pude subirlo a Drive: {exc}")
                return
        nuevo, err = agregar_documento(ctx["raw_mov"], f["id"], usuario=ctx["usuario"],
                                       nombre=nombre or (arch.name if arch is not None else ""), link=url)
        if err:
            st.error(err)
        else:
            _guardar(st, ctx, [(TABLA_MOV, nuevo)], "Documento guardado.")


def _tanques(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    """Dónde está cada crio y el control con embriología: se recorre un tanque y se marca lo que está."""
    vivas = d[d["_situacion"] != FINALIZADA]
    t = vivas.assign(_t=vivas["tanque"].map(lambda v: _txt(v) or "Sin ubicación"))
    resumen_t = (t.groupby("_t").agg(Crios=("id", "count"), Unidades=("_cantidad", "sum"),
                                     Controladas=("_ult_control", lambda s_: int(s_.notna().sum())),
                                     No_encontradas=("_no_encontrado", "sum"),
                                     Ultimo=("_ult_control", "max")).reset_index()
                 .rename(columns={"_t": "Tanque", "No_encontradas": "No encontradas", "Ultimo": "Último control"}))
    resumen_t["Unidades"] = resumen_t["Unidades"].fillna(0).astype(int)
    resumen_t["Último control"] = resumen_t["Último control"].dt.strftime("%d/%m/%Y").fillna("")
    st.dataframe(resumen_t, hide_index=True, use_container_width=True)
    opciones = list(resumen_t["Tanque"])
    tanque = st.selectbox("Tanque para controlar o ubicar", opciones, key="cr_tq_sel",
                          index=opciones.index("Sin ubicación") if "Sin ubicación" in opciones else 0)
    x = t[t["_t"] == tanque].sort_values(["canister", "goblet", "paciente"])
    if x.empty:
        return
    ed_base = pd.DataFrame({"Está": [True] * len(x), "Paciente": x["paciente"].values, "Tipo": x["tipo"].values,
                            "Cant.": [("" if pd.isna(c) else int(c)) for c in x["_quedan"].fillna(x["_cantidad"])],
                            "Crio": x["_fecha_crio"].dt.strftime("%d/%m/%Y").fillna("").values,
                            "Tanque": x["tanque"].values, "Canister": x["canister"].values, "Goblet": x["goblet"].values,
                            "Pajuelas": x["pajuelas"].values,
                            "Último control": x["_ult_control"].dt.strftime("%d/%m/%Y").fillna("").values})
    cc = st.column_config
    ed = st.data_editor(ed_base, hide_index=True, use_container_width=True, num_rows="fixed", key=f"cr_tq_ed_{tanque}",
                        disabled=["Paciente", "Tipo", "Cant.", "Crio", "Último control"],
                        column_config={"Está": cc.CheckboxColumn("Está", help="Destildá lo que no se encontró")})
    c1, c2, c3 = st.columns([2, 3, 2])
    fecha_c = c1.date_input("Fecha del control", value=ctx["hoy"], format="DD/MM/YYYY", key="cr_tq_f")
    nota = c2.text_input("Quién controló / nota", key="cr_tq_n", placeholder="Embriología: …")
    con_control = c3.toggle("Registrar el control", value=tanque != "Sin ubicación", key=f"cr_tq_ctl_{tanque}",
                            help="Si sólo cargás ubicaciones, dejalo apagado.")
    if st.button("Guardar", type="primary", key="cr_tq_ok", icon=":material/inventory:"):
        x_raw, m = normalizar(ctx["leer"](TABLA)), ctx["raw_mov"]
        cambios = 0
        for (_, fila), (_, e) in zip(x.iterrows(), ed.iterrows()):
            nuevos = {c: _txt(e[col]) for c, col in (("tanque", "Tanque"), ("canister", "Canister"),
                                                     ("goblet", "Goblet"), ("pajuelas", "Pajuelas"))}
            if any(nuevos[c] != fila[c] for c in nuevos):
                x2, m2, err = editar(x_raw, m, fila["id"], nuevos, usuario=ctx["usuario"])
                if not err:
                    x_raw, m = x2, m2
                    cambios += 1
        if con_control:
            m = registrar_control(m, {i: (ESTA if bool(e["Está"]) else NO_ESTA) for i, (_, e) in zip(x["id"], ed.iterrows())},
                                  usuario=ctx["usuario"], tanque="" if tanque == "Sin ubicación" else tanque,
                                  nota=nota, fecha_=fecha_c)
        no = int((~ed["Está"].astype(bool)).sum()) if con_control else 0
        _guardar(st, ctx, [(TABLA, x_raw if cambios else None), (TABLA_MOV, m)],
                 ("Control guardado" + (f": {no} no encontrada(s)" if no else "") if con_control else "Ubicaciones guardadas")
                 + (f" · {cambios} ubicación(es) cambiada(s)." if cambios else "."))


def _configuracion(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    st.markdown("##### Valor del mantenimiento")
    _valor(st, d, ctx)
    st.markdown("##### Datos para pagar")
    with st.form("cr_dp"):
        dp = st.text_input("Van en los mensajes", value=ctx["textos"].get(DATOS_PAGO, ""),
                           placeholder="Alias VITAE.CRIO · CBU 000… · titular Vitae Medicina Reproductiva")
        if st.form_submit_button("Guardar datos para pagar"):
            x, n = guardar_plantillas(ctx["leer"](TABLA_MENSAJES), {DATOS_PAGO: dp}, ctx["usuario"])
            if n:
                _guardar(st, ctx, [(TABLA_MENSAJES, x)], "Datos para pagar guardados.")
            else:
                st.info("No hay cambios.")
    st.markdown("##### Protocolo de mora")
    pasos = ctx["pasos"]
    base = (pd.DataFrame({"Paso": pasos["paso"], "Días": pasos["_dias"], "Detalle": pasos["detalle"]}) if len(pasos)
            else pd.DataFrame(columns=["Paso", "Días", "Detalle"]))
    cc = st.column_config
    ed = st.data_editor(base, num_rows="dynamic", hide_index=True, use_container_width=True, key="cr_proto_ed",
                        column_config={"Paso": cc.TextColumn("Paso", required=True),
                                       "Días": cc.NumberColumn("Días de vencida", min_value=0, step=30),
                                       "Detalle": cc.TextColumn("Detalle")})
    c1, c2 = st.columns(2)
    if c1.button("Guardar protocolo", key="cr_proto_ok", type="primary"):
        _guardar(st, ctx, [(TABLA_PROTOCOLO, guardar_protocolo(ed, ctx["usuario"]))], "Protocolo guardado.")
    if not len(pasos) and c2.button("Usar los pasos sugeridos", key="cr_proto_sug"):
        sug = pd.DataFrame([{"Paso": p_, "Días": d_, "Detalle": t_} for p_, d_, t_ in PROTOCOLO_SUGERIDO])
        _guardar(st, ctx, [(TABLA_PROTOCOLO, guardar_protocolo(sug, ctx["usuario"]))], "Protocolo cargado.")
    st.markdown("##### Mensajes a las pacientes")
    st.caption("Campos que se completan solos: " + " · ".join(f"{k} = {v}" for k, v in CAMPOS_MENSAJE.items()))
    ejemplo = d[d["_etapa"] != ""].head(1)
    with st.form("cr_msj"):
        nuevos = {}
        for e in ETAPAS:
            nuevos[e] = st.text_area(f"{e} · {DESC_ETAPA[e]}", value=ctx["textos"][e], height=110, key=f"cr_msj_{e}")
        c1, c2 = st.columns(2)
        ok = c1.form_submit_button("Guardar mensajes", type="primary")
        base = c2.form_submit_button("Volver a los mensajes de base")
    if len(ejemplo):
        with st.expander("Cómo queda con una paciente"):
            for e in ETAPAS:
                st.markdown(f"**{e}**")
                st.write(armar_mensaje(ejemplo.iloc[0], ctx["textos"][e], ctx["tarifa"], ctx["hoy"],
                                       ctx["textos"].get(DATOS_PAGO, "")))
    if ok or base:
        x, n = guardar_plantillas(ctx["leer"](TABLA_MENSAJES), dict(MENSAJES_BASE) if base else nuevos, ctx["usuario"])
        if not n:
            st.info("No hay cambios.")
        else:
            _guardar(st, ctx, [(TABLA_MENSAJES, x)], "Mensajes guardados.")


def _cobros(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    c = ctx["cobros"]
    vista = pd.DataFrame({"Pasar": True, "Recibo": c["recibo"].map(lambda n: f"{int(numero(n)):05d}" if numero(n) else ""),
                          "Fecha": c["fecha"].dt.strftime("%d/%m/%Y"), "En caja": c["paciente_caja"],
                          "Concepto": c["concepto"],
                          "Importe": [dinero(i, m) for i, m in zip(c["importe"], c["moneda"])],
                          "Crio": [f"{p} · {t}" for p, t in zip(c["paciente"], c["tipo"])],
                          "Meses": c["meses"].astype(float)})
    cc = st.column_config
    ed = st.data_editor(vista, hide_index=True, use_container_width=True, key="cr_cb_ed", num_rows="fixed",
                        disabled=["Recibo", "Fecha", "En caja", "Concepto", "Importe", "Crio"],
                        column_config={"Pasar": cc.CheckboxColumn("Pasar"),
                                       "Meses": cc.NumberColumn("Meses que cubre", min_value=1, max_value=60, step=1)})
    if (c["otras"] > 0).any():
        st.caption("Las que tienen más de una crio posible quedaron con la más reciente: revisá en la ficha.")
    elegidos = c.assign(meses=list(ed["Meses"]))[list(ed["Pasar"])]
    if st.button(f"Pasar {len(elegidos)} cobro(s) a sus crios", type="primary", key="cr_cb_ok",
                 disabled=elegidos.empty, icon=":material/link:"):
        nuevo, n = vincular_cobros(ctx["leer"](TABLA), ctx["raw_mov"], elegidos, usuario=ctx["usuario"], hoy=ctx["hoy"])
        _guardar(st, ctx, [(TABLA_MOV, nuevo)], f"{n} cobro(s) pasados a sus crios.")


def _guardar(st: Any, ctx: dict[str, Any], pestanas: list[tuple[str, pd.DataFrame | None]], ok: str) -> bool:
    try:
        for t, df in pestanas:
            if df is not None:
                ctx["guardar"](t, df)
    except Exception as exc:
        if type(exc).__name__ in {"RerunException", "StopException"}:
            raise
        st.error(f"No se pudo guardar ({type(exc).__name__}): {exc}")
        return False
    st.session_state["cr_aviso"] = ok
    if ctx.get("dialogo_id"):
        st.session_state["cr_reabrir"] = ctx["dialogo_id"]  # vuelve a abrir la ficha con lo guardado
    st.rerun()
    return True


def _filtro_tipo(st: Any, d: pd.DataFrame, key: str) -> pd.DataFrame:
    tipos = [t for t in TIPOS_CRIO if (d["tipo"] == t).any()]
    if len(tipos) <= 1:
        return d
    t = st.pills("Tipo", ["Todos"] + tipos, default="Todos", key=key, label_visibility="collapsed") or "Todos"
    return d if t == "Todos" else d[d["tipo"] == t]


def _seleccion(ev: Any) -> list[int]:
    try:
        return list(ev.selection.rows)  # type: ignore[union-attr]
    except Exception:
        try:
            return list(ev["selection"]["rows"])  # type: ignore[index]
        except Exception:
            return []


PAGO_HOY, PAGO_ANTERIOR, AL_DIA_YA = "Cobrar un pago", "Cargar un pago anterior", "Poner al día"


def _cobrar(st: Any, f: pd.Series, ctx: dict[str, Any]) -> None:
    """Pagos de la ficha (Ramiro, dic-2026: la planilla quedó desactualizada y hay pagos que no están):
    cobrar un pago de hoy, cargar uno que ya se cobró antes (no pasa por ninguna caja) o poner la crio al día
    directamente (fija hasta cuándo está cubierta, con el motivo). Todo queda en la Historia."""
    tarifa, hoy = ctx["tarifa"], ctx["hoy"]
    k = f"cr_co_{f['id']}"
    que = st.segmented_control("Qué hacer", [PAGO_HOY, PAGO_ANTERIOR, AL_DIA_YA], default=PAGO_HOY, key=f"{k}_que",
                               label_visibility="collapsed") or PAGO_HOY
    if que == AL_DIA_YA:
        _poner_al_dia(st, f, ctx)
        return
    anterior = que == PAGO_ANTERIOR
    if anterior:
        k = f"{k}_ant"
    c1, c2, c3 = st.columns(3)
    forma = c1.selectbox("Cómo se pagó", FORMAS, key=f"{k}_forma")
    periodo = c2.selectbox("Qué cubre", ["1 año", "6 meses", "Otros meses", "A cuenta (según el importe)"],
                           key=f"{k}_per")
    fecha_ = c3.date_input("Fecha", value=hoy, format="DD/MM/YYYY", key=f"{k}_f")
    c4, c5, c6 = st.columns(3)
    moneda = c4.selectbox("Moneda", MONEDAS, key=f"{k}_mon")
    cot = c5.number_input("Cotización del día", min_value=0.0, step=1.0, format="%.2f", key=f"{k}_cot",
                          disabled=moneda != "USD")
    meses = {"1 año": 12.0, "6 meses": 6.0}.get(periodo, 0.0)
    if periodo == "Otros meses":
        meses = float(c6.number_input("Meses", min_value=1, max_value=60, value=12, step=1, key=f"{k}_m"))
    sug = sugerencia_pago(tarifa, meses) if meses else 0.0
    if moneda == "USD" and cot > 0:
        sug = round(sug / cot, 2)
    importe = st.number_input("Importe" + (" (opcional)" if anterior else ""), min_value=0.0,
                              value=0.0 if anterior else float(sug), step=1000.0 if moneda == "ARS" else 10.0,
                              format="%.2f", key=f"{k}_imp_{periodo}_{moneda}_{forma}")
    if periodo.startswith("A cuenta"):
        en_pesos = importe * (cot if moneda == "USD" else 1)
        meses = meses_por_importe(en_pesos, tarifa)
        if not tarifa:
            st.warning("Para un pago a cuenta hace falta el valor del mantenimiento (sección «Valor»).")
    desde = f["_hasta"] if pd.notna(f["_hasta"]) else f["_fecha_crio"]
    if meses and pd.notna(desde):
        st.caption(f"Cubre {meses:g} meses: del {desde:%d/%m/%Y} al {_mas_meses(desde, meses):%d/%m/%Y}"
                   + (" · ya cobrado: no entra en ninguna caja" if anterior else
                      (" · entra en Caja Administración con su recibo" if forma == "Efectivo" else "")
                      + (" · llega a Caja VMR para aceptarlo" if forma in ("Mercado Pago", "Transferencia") else "")))
    detalle = st.text_input("Detalle (opcional)", key=f"{k}_det")
    if st.button("Cargar pago anterior" if anterior else "Registrar", type="primary", key=f"{k}_ok",
                 icon=":material/history:" if anterior else ":material/payments:"):
        leer = ctx["leer"]
        from vitae.modulos import caja_administracion as ca

        con_caja = forma == "Efectivo" and not anterior
        res = registrar_pago(leer(TABLA), ctx["raw_mov"], leer(ca.TABLA) if con_caja else None,
                             leer(ca.TABLA_HISTORIAL) if con_caja else None, f["id"], usuario=ctx["usuario"],
                             fecha_=fecha_, forma=forma, meses=meses, importe=importe, moneda=moneda, cotizacion=cot,
                             detalle=detalle, hoy=hoy, anterior=anterior)
        if res["error"]:
            st.error(res["error"])
            return
        if anterior:
            _guardar(st, ctx, [(TABLA_MOV, res["mov"])], "Pago anterior cargado: la crio quedó al día con ese pago.")
            return
        ok = "Pago registrado." + (f" Recibo N° {ca.nro(res['recibo'])} en Caja Administración." if res["recibo"] else "")
        if res.get("vinculado"):
            ok = (f"Pago registrado. Ya estaba en Caja Administración (recibo N° {ca.nro(res['recibo'])}): "
                  "quedó vinculado, no se cargó otro ingreso.")
        if forma in ("Mercado Pago", "Transferencia", "Otro") and importe > 0:
            ok += " Quedó como solicitud en Caja VMR."
        if res["recibo"]:
            st.session_state["cr_recibo"] = res["id"]
        _guardar(st, ctx, [(ca.TABLA, res["caja"]), (ca.TABLA_HISTORIAL, res["caja_hist"]), (TABLA_MOV, res["mov"])], ok)
    _recibo_reciente(st, f, ctx)


def _recibo_reciente(st: Any, f: pd.Series, ctx: dict[str, Any]) -> None:
    mov_id = st.session_state.get("cr_recibo")
    if not mov_id:
        return
    mov = normalizar_mov(ctx["raw_mov"])
    m = mov[(mov["id"] == mov_id) & (mov["registro_id"] == f["id"])]
    if m.empty or not m.iloc[0]["caja_id"]:
        return
    _boton_recibo(st, m.iloc[0], ctx, key="cr_rec_nuevo")


def _boton_recibo(st: Any, m: pd.Series, ctx: dict[str, Any], key: str) -> None:
    from vitae.modulos import caja_administracion as ca
    from vitae.modulos import recibos as rc

    caja = ca.normalizar(ctx["leer"](ca.TABLA))
    c = caja[caja["id"] == m["caja_id"]]
    if c.empty:
        return
    datos = ca.datos_recibo(c.iloc[0])
    st.download_button(f"Recibo N° {datos['numero']} (PDF)", data=rc.pdf_recibo(datos, ctx.get("logo")),
                       file_name=f"recibo_{datos['numero']}.pdf", mime="application/pdf", key=key,
                       icon=":material/picture_as_pdf:", on_click="ignore")


def _usar(st: Any, f: pd.Series, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    k = f"cr_us_{f['id']}"
    c1, c2, c3 = st.columns(3)
    tipo = c1.selectbox("Qué pasó", USOS, key=f"{k}_t",
                        format_func=lambda t: "Descongelamiento (uso en TEC)" if t == DESCONGELAMIENTO else t)
    quedan = f["_quedan"]
    cant = c2.number_input("Cantidad", min_value=1, value=1, step=1, key=f"{k}_c",
                           max_value=int(quedan) if pd.notna(quedan) and quedan >= 1 else None)
    fecha_ = c3.date_input("Fecha", value=ctx["hoy"], format="DD/MM/YYYY", key=f"{k}_f")
    c_r, c_d = st.columns([2, 3])
    res = c_r.selectbox("Resultado", [""] + RESULTADOS_USO, key=f"{k}_r") if tipo == DESCONGELAMIENTO else ""
    det = c_d.text_input("Detalle", key=f"{k}_d", placeholder="TEC del…, destino del traslado…")
    if st.button("Registrar", key=f"{k}_ok", type="primary"):
        nuevo, err = registrar_uso(ctx["raw_mov"], d, f["id"], usuario=ctx["usuario"], tipo=tipo, fecha_=fecha_,
                                   cantidad=cant, detalle=det, resultado=res)
        if err:
            st.error(err)
        else:
            _guardar(st, ctx, [(TABLA_MOV, nuevo)], f"{tipo} registrado.")
    pasos = ctx.get("pasos")
    if pasos is not None and len(pasos) and f["_situacion"] == VENCIDA:
        st.divider()
        mov = normalizar_mov(ctx["raw_mov"])
        hechos = mov[(mov["registro_id"] == f["id"]) & (mov["tipo"] == PROTOCOLO) & (mov["estado"] != ANULADO)]
        hechos_por = dict(zip(hechos["resultado"], hechos["fecha"]))
        vencida = -int(f["_dias"]) if pd.notna(f["_dias"]) else 0
        st.markdown("**Protocolo de mora**")
        for paso, di, det_p in zip(pasos["paso"], pasos["_dias"], pasos["detalle"]):
            hecho = hechos_por.get(paso)
            estado_p = (f"✅ hecho el {fmt_fecha(hecho)}" if hecho else ("⏰ toca ahora" if vencida >= di
                                                                       else f"a los {di} días de vencida"))
            c_a, c_b = st.columns([4, 1])
            c_a.markdown(f"{_e(paso)} · {estado_p}" + (f"  \n<small>{_e(det_p)}</small>" if det_p else ""),
                         unsafe_allow_html=True)
            if not hecho and vencida >= di and c_b.button("Hecho", key=f"{k}_pr_{paso}", use_container_width=True):
                nuevo = registrar_protocolo(ctx["raw_mov"], f["id"], paso, usuario=ctx["usuario"])
                _guardar(st, ctx, [(TABLA_MOV, nuevo)], f"«{paso}» registrado.")
    st.divider()
    c4, c5 = st.columns([2, 3])
    estado = c4.selectbox("Estado", ESTADOS, index=ESTADOS.index(f["estado"]) if f["estado"] in ESTADOS else 0,
                          key=f"{k}_e", help="Baja pendiente: decidió descartar, donar o cesar y falta firmar / hacerlo.")
    motivo = c5.text_input("Motivo", value=f["motivo_estado"], key=f"{k}_mo")
    if st.button("Cambiar estado", key=f"{k}_eok"):
        x, m, err = cambiar_estado(ctx["leer"](TABLA), ctx["raw_mov"], f["id"], estado, motivo, usuario=ctx["usuario"])
        if err:
            st.error(err)
        else:
            _guardar(st, ctx, [(TABLA, x), (TABLA_MOV, m)], "Estado actualizado.")


def _poner_al_dia(st: Any, f: pd.Series, ctx: dict[str, Any]) -> None:
    """Fija hasta cuándo está cubierta (por defecto, el próximo aniversario de la crio), con el motivo."""
    k = f"cr_al_{f['id']}"
    actual = f"cubierta hasta el {f['_hasta']:%d/%m/%Y}" if pd.notna(f["_hasta"]) else "sin vencimiento cargado"
    st.markdown(f"Hoy figura **{_e(f['_situacion'])}** · {_e(actual)}.")
    prox = proximo_vencimiento(f["fecha_crio"], ctx["hoy"])
    c1, c2 = st.columns([2, 3])
    h = c1.date_input("Cubierta hasta", value=prox.date(), format="DD/MM/YYYY", key=f"{k}_h")
    mo = c2.text_input("Motivo", key=f"{k}_m", placeholder="Pagó antes; la planilla no estaba actualizada")
    if st.button("Poner al día", type="primary", key=f"{k}_ok", icon=":material/event_available:"):
        nuevo, err = ajustar_vencimiento(ctx["raw_mov"], f["id"], usuario=ctx["usuario"], hasta=h, motivo=mo)
        if err:
            st.error(err)
        else:
            _guardar(st, ctx, [(TABLA_MOV, nuevo)], f"Quedó cubierta hasta el {pd.Timestamp(h):%d/%m/%Y}.")


def _editar(st: Any, f: pd.Series, ctx: dict[str, Any]) -> None:
    k = f"cr_ed_{f['id']}"
    with st.form(k):
        c1, c2, c3 = st.columns(3)
        tipo = c1.selectbox("Tipo", TIPOS_CRIO, index=TIPOS_CRIO.index(f["tipo"]))
        fc = c2.date_input("Fecha de crio", value=f["_fecha_crio"].date() if pd.notna(f["_fecha_crio"]) else ctx["hoy"],
                           format="DD/MM/YYYY")
        cant = c3.text_input("Cantidad", value=f["cantidad"])
        c4, c5 = st.columns(2)
        pac = c4.text_input("Paciente", value=f["paciente"])
        par = c5.text_input("Pareja", value=f["pareja"])
        c6, c7, c8 = st.columns(3)
        dni = c6.text_input("DNI", value=f["dni"])
        med = c7.text_input("Médico", value=f["medico"])
        pgta = c8.text_input("PGTA", value=f["pgta"])
        c9, c10 = st.columns(2)
        os_ = c9.text_input("Obra social", value=f["obra_social"])
        pa = c10.selectbox("Primer año", PRIMER_ANIO,
                           index=PRIMER_ANIO.index(f["primer_anio"]) if f["primer_anio"] in PRIMER_ANIO else 4)
        c11, c12 = st.columns(2)
        tel = c11.text_input("Teléfono", value=f["telefono"])
        mail = c12.text_input("Mail", value=f["mail"])
        obs = st.text_area("Observaciones", value=f["observaciones"], height=80)
        st.markdown("**Ubicación y embriología**")
        u1, u2, u3, u4 = st.columns(4)
        tq = u1.text_input("Tanque", value=f["tanque"])
        cn = u2.text_input("Canister", value=f["canister"])
        gb = u3.text_input("Goblet", value=f["goblet"])
        pj = u4.text_input("Pajuelas / varillas", value=f["pajuelas"])
        e1, e2, e3 = st.columns(3)
        dia = e1.text_input("Día de desarrollo", value=f["dia"], placeholder="D5, D6…")
        cal = e2.text_input("Calidad", value=f["calidad"], placeholder="4AA, 3BB…")
        pgr = e3.text_input("Resultado PGT", value=f["pgt_resultado"], placeholder="Euploide, mosaico…")
        if st.form_submit_button("Guardar cambios", type="primary"):
            x, m, err = editar(ctx["leer"](TABLA), ctx["raw_mov"], f["id"],
                               {"tipo": tipo, "fecha_crio": fc, "cantidad": cant, "paciente": pac, "pareja": par,
                                "dni": dni, "medico": med, "pgta": pgta, "obra_social": os_, "primer_anio": pa,
                                "telefono": tel, "mail": mail, "observaciones": obs, "tanque": tq, "canister": cn,
                                "goblet": gb, "pajuelas": pj, "dia": dia, "calidad": cal, "pgt_resultado": pgr},
                               usuario=ctx["usuario"])
            if err:
                st.info(err)
            else:
                _guardar(st, ctx, [(TABLA, x), (TABLA_MOV, m)], "Datos actualizados.")
    if f["planilla"]:
        st.caption(f"Como estaba en la planilla ({f['hoja']}): {f['planilla']}")


def _historia(st: Any, f: pd.Series, mv: pd.DataFrame, ctx: dict[str, Any]) -> None:
    base = f["cubierto_hasta"] or ("" if f["hoja"] else hasta_inicial(f["fecha_crio"], f["obra_social"], f["primer_anio"]))
    _, periodos = cadena(base, mv.assign(_o=range(len(mv))).sort_values(["creado_el", "_o"], kind="mergesort"))
    eventos = [(f["_fecha_crio"], f"<b>Criopreservación</b> · {_e(f['cantidad'] or '?')} {_e(unidad(f['tipo']))}"
                + (f" · primer año: {_e(f['primer_anio'])}" if f["primer_anio"] else ""), "", "")]
    for _, m in mv.iterrows():
        t = m["tipo"]
        if t in (PAGO, COBERTURA):
            imp = dinero(numero(m["importe"]), m["moneda"]) if numero(m["importe"]) else ""
            de, ha = periodos.get(m["id"], (fecha(m["desde"]), fecha(m["hasta"])))
            txt = (f"<b>{_e(t)}</b> · {_e(m['forma'])} {_e(imp)} · cubre {_e(fmt_fecha(de))} al "
                   f"{_e(fmt_fecha(ha))}" + (f" · recibo N° {_e(m['numero_recibo'])}" if m["numero_recibo"] else "")
                   + (" · pago anterior (ya cobrado)" if m.get("anterior") == "Sí" else ""))
        elif t in USOS:
            txt = (f"<b>{_e(t)}</b> · {_e(m['cantidad'])} {_e(unidad(f['tipo'], numero(m['cantidad'])))}"
                   + (f" · {_e(m['resultado'])}" if m["resultado"] else ""))
        elif t == CONTROL:
            txt = f"<b>Control de tanque</b> · {_e(m['resultado'])}"
        elif t == DOCUMENTO:
            txt = (f'<b>Documento</b> · <a href="{_e(m["ref"])}" target="_blank">{_e(m["detalle"])}</a>'
                   if m["ref"] else f"<b>Documento</b> · {_e(m['detalle'])}")
        elif t == PROTOCOLO:
            txt = f"<b>Protocolo</b> · {_e(m['resultado'])}"
        elif t == CONTACTO:
            txt = f"<b>Aviso</b> · {_e(m['medio'])}" + (f" · {_e(m['resultado'])}" if m["resultado"] else "") + (
                f" · volver a escribir el {_e(fmt_fecha(m['proximo']))}" if m["proximo"] else "")
        elif t == AJUSTE:
            txt = f"<b>Vencimiento corregido</b> · cubierta hasta {_e(fmt_fecha(m['hasta']))}"
        else:
            txt = f"<b>{_e(t)}</b>"
        if m["detalle"] and t != DOCUMENTO:
            txt += f" · {_e(m['detalle'])}"
        if m["estado"] == ANULADO:
            txt += f" · ANULADO ({_e(m['motivo_anulacion'])})"
        eventos.append((fecha(m["fecha"]), txt, m["usuario"], "an" if m["estado"] == ANULADO else ""))
    eventos.sort(key=lambda e: (pd.Timestamp.min if pd.isna(e[0]) else e[0]), reverse=True)
    st.markdown('<ul class="cr-t">' + "".join(
        f'<li class="{c}"><i>{_e(fmt_fecha(fe))}{(" · " + _e(u)) if u else ""}</i><br>{t}</li>'
        for fe, t, u, c in eventos) + "</ul>", unsafe_allow_html=True)
    if f["planilla"]:
        st.caption(f"Planilla ({f['hoja']}): {f['planilla']}")
    with st.form(f"cr_nota_{f['id']}", clear_on_submit=True):
        c1, c2 = st.columns([1, 4])
        fn = c1.date_input("Fecha", value=ctx["hoy"], format="DD/MM/YYYY")
        tn = c2.text_input("Agregar a la historia", placeholder="Llamó, pidió el CBU, embriología confirmó…")
        if st.form_submit_button("Agregar", icon=":material/add:"):
            nuevo, err = agregar_nota(ctx["raw_mov"], f["id"], usuario=ctx["usuario"], texto=tn, fecha_=fn)
            if err:
                st.error(err)
            else:
                _guardar(st, ctx, [(TABLA_MOV, nuevo)], "Agregado a la historia.")
    activos = mv[mv["estado"] != ANULADO]
    editables = activos[activos["tipo"] != AJUSTE]
    if len(editables):
        with st.expander("Corregir un registro"):
            et = {i: f"{fmt_fecha(fe)} · {t}{(' · ' + _txt(de)[:50]) if de else ''}"
                  for i, fe, t, de in zip(editables["id"], editables["fecha"], editables["tipo"], editables["detalle"])}
            mid = st.selectbox("Registro", list(et), format_func=lambda i: et[i], key=f"cr_co_sel_{f['id']}")
            m = editables[editables["id"] == mid].iloc[0]
            c3, c4 = st.columns([1, 4])
            nf = c3.date_input("Fecha", value=fecha(m["fecha"]).date() if pd.notna(fecha(m["fecha"])) else ctx["hoy"],
                               format="DD/MM/YYYY", key=f"cr_co_f_{mid}")
            nd = c4.text_input("Detalle", value=re.sub(r"\s*\[corregido[^\]]*\]$", "", m["detalle"]),
                               key=f"cr_co_d_{mid}")
            if st.button("Guardar corrección", key=f"cr_co_ok_{mid}"):
                nuevo, err = corregir_mov(ctx["raw_mov"], mid, usuario=ctx["usuario"], fecha_=nf, detalle=nd)
                if err:
                    st.info(err)
                else:
                    _guardar(st, ctx, [(TABLA_MOV, nuevo)], "Registro corregido.")
    con_recibo = activos[activos["caja_id"] != ""]
    for _, m in con_recibo.iterrows():
        _boton_recibo(st, m, ctx, key=f"cr_hi_rec_{m['id']}")
    anulables = activos[[puede_anular(r, ctx["usuario"], ctx["es_admin"]) for r in activos.to_dict("records")]]
    if len(anulables):
        with st.expander("Anular una carga equivocada"):
            opciones = list(anulables["id"])
            et = {i: f"{fmt_fecha(fe)} · {t} {('· ' + dinero(numero(im), mo)) if numero(im) else ''}"
                     + (f" · {_txt(de)[:40]}" if t == NOTA and de else "")
                  for i, fe, t, im, mo, de in zip(anulables["id"], anulables["fecha"], anulables["tipo"],
                                                  anulables["importe"], anulables["moneda"], anulables["detalle"])}
            mid = st.selectbox("Movimiento", opciones, format_func=lambda i: et[i], key=f"cr_an_{f['id']}")
            mot = st.text_input("Motivo", key=f"cr_an_m_{f['id']}")
            if st.button("Anular", key=f"cr_an_ok_{f['id']}"):
                from vitae.modulos import caja_administracion as ca

                leer = ctx["leer"]
                res = anular_mov(ctx["raw_mov"], leer(ca.TABLA), leer(ca.TABLA_HISTORIAL), mid, mot,
                                 usuario=ctx["usuario"])
                if res["error"]:
                    st.error(res["error"])
                else:
                    previo = normalizar_mov(ctx["raw_mov"])
                    dest = previo.loc[previo["id"] == mid, "caja_destino"]
                    dest = _txt(dest.iloc[0]) if len(dest) else ""
                    ok = "Movimiento anulado." + (f" Ya había entrado en {dest}: corregilo también ahí."
                                                  if dest and dest != "Descartada" else "")
                    _guardar(st, ctx, [(ca.TABLA, res["caja"]), (ca.TABLA_HISTORIAL, res["caja_hist"]),
                                       (TABLA_MOV, res["mov"])], ok)


def _nueva(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    with st.form("cr_nueva", clear_on_submit=True):
        c1, c2, c3 = st.columns(3)
        tipo = c1.selectbox("Qué se criopreservó", TIPOS_CRIO)
        fc = c2.date_input("Fecha de crio", value=ctx["hoy"], format="DD/MM/YYYY")
        cant = c3.number_input("Cantidad", min_value=1, value=1, step=1)
        c4, c5 = st.columns(2)
        pac = c4.text_input("Paciente (APELLIDO, Nombre)")
        par = c5.text_input("Pareja (opcional)")
        c6, c7, c8 = st.columns(3)
        dni = c6.text_input("DNI")
        med = c7.text_input("Médico")
        pgta = c8.selectbox("PGTA", ["NO", "SI", ""])
        c9, c10 = st.columns(2)
        os_ = c9.text_input("Obra social")
        pa = c10.selectbox("Primer año", PRIMER_ANIO, index=4,
                           help="IPS cubre el primer año aunque no lo marques. «Debe»: no pagó la crio inicial.")
        c11, c12 = st.columns(2)
        tel = c11.text_input("Teléfono")
        mail = c12.text_input("Mail")
        obs = st.text_area("Observaciones", height=70)
        u1, u2, u3, u4 = st.columns(4)
        tq = u1.text_input("Tanque")
        cn = u2.text_input("Canister")
        gb = u3.text_input("Goblet")
        pj = u4.text_input("Pajuelas / varillas")
        e1, e2, e3 = st.columns(3)
        dia = e1.text_input("Día de desarrollo", placeholder="D5, D6…")
        cal = e2.text_input("Calidad", placeholder="4AA, 3BB…")
        pgr = e3.text_input("Resultado PGT", placeholder="Euploide…")
        if st.form_submit_button("Guardar", type="primary"):
            x, id_, err = alta(ctx["leer"](TABLA), usuario=ctx["usuario"], tipo=tipo, fecha_crio=fc, paciente=pac,
                               cantidad=cant, obra_social=os_, primer_anio=pa, pareja=par, dni=dni, medico=med,
                               pgta=pgta, telefono=tel, mail=mail, observaciones=obs, tanque=tq, canister=cn,
                               goblet=gb, pajuelas=pj, dia=dia, calidad=cal, pgt_resultado=pgr)
            if err:
                st.error(err)
            else:
                st.session_state["cr_ir"] = ("Pacientes", id_)
                _guardar(st, ctx, [(TABLA, x)], f"Crio de {pac.upper()} cargada.")


def _analisis(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    x = _filtro_tipo(st, d, "cr_an_tipo")
    ren = renovacion(x, ctx["raw_mov"], ctx["hoy"])
    rec = recuperado_por_mes(x, ctx["raw_mov"])
    vm_ = vencimientos_por_mes(x, ctx["hoy"])
    _kpis(st, [
        ("Renovación", f"{ren['pct']:.0f}%" if ren["pct"] is not None else "—",
         f"{ren['renovaron']} de {ren['vencieron']} vencimientos del último año, dentro de 60 días", ""),
        ("Deuda recuperada", dinero(float(rec["Pesos"].sum())) if len(rec) else dinero(0),
         f"{int(rec['Pagos'].sum()) if len(rec) else 0} pagos de mantenimientos vencidos", "ok" if len(rec) else ""),
        ("Próximos 12 meses", f"{int(vm_['Vencen'].sum())} vencimientos",
         (f"{dinero(vm_['Vencen'].sum() * ctx['tarifa'])} al valor de hoy" if ctx["tarifa"] else ""), ""),
    ])
    if len(rec):
        st.markdown("##### Deuda recuperada por mes")
        st.bar_chart(pd.DataFrame({"Pesos": rec["Pesos"].values},
                                  index=pd.DatetimeIndex([pd.Period(m_, freq="M").to_timestamp() for m_ in rec["_mes"]],
                                                         name="Mes")), height=200, color="#2F7D4F")
    if (x["_situacion"] == VENCIDA).any() and ctx["tarifa"]:
        _bloque_deuda(st, x, "cr_an_deuda")
    pa = por_anio(x)
    if len(pa):
        st.markdown("##### Crios por año")
        st.bar_chart(pa.set_index("Año")[["Crios"]], height=230)
        st.dataframe(pa, hide_index=True, use_container_width=True)
    c1, c2 = st.columns(2)
    vm = vencimientos_por_mes(x, ctx["hoy"])
    c1.markdown("##### Vencimientos de los próximos 12 meses")
    c1.bar_chart(vm.set_index("Mes"), height=220)
    if ctx["tarifa"]:
        c1.caption(f"{int(vm['Vencen'].sum())} renovaciones · {dinero(vm['Vencen'].sum() * ctx['tarifa'])} al valor de hoy")
    ad = antiguedad_deuda(x)
    c2.markdown("##### Deuda por antigüedad")
    c2.dataframe(ad, hide_index=True, use_container_width=True,
                 column_config={"Monto": st.column_config.NumberColumn("Monto", format="$ %.0f")})
    st.markdown("##### Por obra social")
    st.dataframe(por_obra_social(x), hide_index=True, use_container_width=True,
                 column_config={"Debe": st.column_config.NumberColumn("Debe", format="$ %.0f")})
    cm = cobrado_por_mes(ctx["raw_mov"])
    if len(cm):
        st.markdown("##### Cobrado por mes")
        eje = pd.DatetimeIndex([pd.Period(m, freq="M").to_timestamp() for m in cm["_mes"]], name="Mes")
        st.bar_chart(pd.DataFrame({"Pesos": cm["Pesos"].values}, index=eje), height=220)
        if cm["Dólares"].sum():
            st.bar_chart(pd.DataFrame({"Dólares": cm["Dólares"].values}, index=eje), height=180, color="#2e7d32")


def _valor(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    tar = normalizar_tarifas(ctx["leer"](TABLA_TARIFAS))
    if len(tar):
        st.dataframe(pd.DataFrame({"Desde": tar["desde"].map(fmt_fecha), "Valor anual": _num(tar["valor_anual"]),
                                   "Cargó": tar["usuario"]}).iloc[::-1], hide_index=True, use_container_width=True,
                     column_config={"Valor anual": st.column_config.NumberColumn("Valor anual", format="$ %.0f")})
    with st.form("cr_valor"):
        c1, c2 = st.columns(2)
        v = c1.number_input("Valor anual del mantenimiento", min_value=0.0, value=float(ctx["tarifa"] or 0),
                            step=1000.0, format="%.0f")
        desde = c2.date_input("Desde", value=ctx["hoy"], format="DD/MM/YYYY")
        if st.form_submit_button("Guardar valor", type="primary"):
            x, err = nueva_tarifa(ctx["leer"](TABLA_TARIFAS), v, desde, ctx["usuario"])
            if err:
                st.error(err)
            else:
                _guardar(st, ctx, [(TABLA_TARIFAS, x)], f"Valor actualizado: {dinero(v)} por año.")


def _importar_pagos(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    """Archivo de pagos recientes de crio (Ramiro, 4/12/2026): cada pago con su crio, nuevo / ya estaba / revisar;
    se corrige en la lista y se cargan los elegidos sin duplicar nada."""
    import hashlib

    from vitae.modulos import caja_administracion as ca
    from vitae.modulos import crio_pagos_archivo as cpa

    arch = st.file_uploader("Archivo de pagos de crio", type=["xlsx", "xlsm"], key="cr_imp_pag")
    if arch is None:
        return
    try:
        filas = cpa.leer(arch.name, arch.getvalue())
    except Exception as exc:
        st.error(f"No pude leer el archivo ({type(exc).__name__}).")
        return
    if filas.empty:
        st.warning("No encontré una hoja con FECHA y PACIENTE.")
        return
    leer = ctx["leer"]
    raw = leer(TABLA)
    vals = sorted(set(normalizar_tarifas(leer(TABLA_TARIFAS))["valor_anual"].map(numero)) | {ctx["tarifa"]})
    a = cpa.analizar(filas, raw, ctx["raw_mov"], leer(ca.TABLA), ctx["hoy"],
                     tarifas=[v * k for v in vals if v > 0 for k in (1.0, 1.21)])  # sin y con IVA
    opciones, et = cpa.opciones_crio(preparar(raw, ctx["raw_mov"], ctx["hoy"]))
    orden = {cpa.REVISAR: 0, cpa.NUEVO: 1, cpa.YA: 2}
    a = a.assign(_o=a["estado"].map(orden)).sort_values(["_o", "fecha"], kind="mergesort").drop(columns="_o")
    a = a.reset_index(drop=True)
    _kpis(st, [("Nuevos", str(int((a["estado"] == cpa.NUEVO).sum())), "listos para cargar", "ok"),
               ("Para revisar", str(int((a["estado"] == cpa.REVISAR).sum())), "elegí la crio o corregí", "amb"),
               ("Ya estaban", str(int((a["estado"] == cpa.YA).sum())), "no se cargan otra vez", ""),
               ("En el archivo", str(len(a)), f"{fmt_fecha(a['fecha'].min())} a {fmt_fecha(a['fecha'].max())}", "")])
    vista = pd.DataFrame({
        "Cargar": a["cargar"].astype(bool), "Estado": a["estado"], "Fecha": a["fecha"].dt.date,
        "Paciente (archivo)": a["paciente_archivo"], "Qué es": a["que_es"], "Crio": a["crio"],
        "Meses": a["meses"].astype(int), "Forma": a["forma"], "Importe": a["importe"].astype(float),
        "Moneda": a["moneda"], "Motivo": a["motivo"], "Detalle": a["detalle"]})
    cc = st.column_config
    k = hashlib.sha1(arch.getvalue()).hexdigest()[:10]
    ed = st.data_editor(
        vista, hide_index=True, use_container_width=True, num_rows="fixed", key=f"cr_imp_pag_ed_{k}", height=520,
        disabled=["Estado", "Paciente (archivo)", "Motivo", "Detalle"],
        column_config={"Cargar": cc.CheckboxColumn("Cargar"), "Fecha": cc.DateColumn("Fecha", format="DD/MM/YYYY"),
                       "Qué es": cc.SelectboxColumn("Qué es", options=cpa.QUE_ES, required=True),
                       "Crio": cc.SelectboxColumn("Crio", options=opciones, width="large"),
                       "Meses": cc.NumberColumn("Meses que cubre", min_value=0, max_value=120, step=1),
                       "Forma": cc.SelectboxColumn("Forma", options=FORMAS, required=True),
                       "Importe": cc.NumberColumn("Importe", min_value=0.0, format="localized"),
                       "Moneda": cc.SelectboxColumn("Moneda", options=MONEDAS, required=True),
                       "Detalle": cc.TextColumn("Del archivo", width="large")})
    elegidos = a.assign(fecha=pd.to_datetime(ed["Fecha"]), que_es=list(ed["Qué es"]), crio=list(ed["Crio"]),
                        meses=list(ed["Meses"]), forma=list(ed["Forma"]), importe=list(ed["Importe"]),
                        moneda=list(ed["Moneda"]))[list(ed["Cargar"])]
    if st.button(f"Cargar {len(elegidos)} pago(s)", type="primary", key=f"cr_imp_pag_ok_{k}", disabled=elegidos.empty,
                 icon=":material/upload:"):
        res = cpa.cargar(raw, ctx["raw_mov"], elegidos, usuario=ctx["usuario"], opciones=et, hoy=ctx["hoy"])
        if not res["pagos"] and res["errores"]:
            for e in res["errores"]:
                st.error(e)
            return
        aviso = f"{res['pagos']} pago(s) cargados" + (f" y {res['crios']} crio(s) nuevas" if res["crios"] else "") + "."
        if res["errores"]:
            aviso += " No se cargaron: " + " · ".join(res["errores"])
        _guardar(st, ctx, ([(TABLA, res["raw"])] if res["crios"] else []) + [(TABLA_MOV, res["mov"])], aviso)


def _importar(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    que = st.segmented_control("Qué importar", ["Planilla de crio", "Pagos recientes"], default="Planilla de crio",
                               key="cr_imp_que", label_visibility="collapsed") or "Planilla de crio"
    if que == "Pagos recientes":
        _importar_pagos(st, d, ctx)
        return
    arch = st.file_uploader("Planilla de criopreservación", type=["xlsx", "xlsm"], key="cr_imp_arch")
    if arch is None:
        return
    try:
        leidas = leer_planilla(arch.getvalue(), arch.name)
    except Exception as exc:
        st.error(f"No pude leer el archivo ({type(exc).__name__}).")
        return
    if leidas.empty:
        st.warning("No encontré hojas con la columna PACIENTE.")
        return
    ya = set(d["id"]) if len(d) else set()
    leidas = leidas.assign(_ya=leidas["id"].isin(ya))
    por_hoja = leidas.groupby("hoja").agg(Crios=("id", "count"), Revisar=("revisar", lambda s: int((s != "").sum())),
                                          Ya_cargadas=("_ya", "sum")).reset_index()
    por_hoja = por_hoja.rename(columns={"hoja": "Hoja", "Ya_cargadas": "Ya cargadas"})
    por_hoja["_o"] = por_hoja["Hoja"].map(lambda h: int(h) if str(h).isdigit() else 0)
    st.dataframe(por_hoja.sort_values("_o").drop(columns="_o"), hide_index=True, use_container_width=True)
    prev = preparar(leidas.drop(columns=["fila", "_ya"]), None, ctx["hoy"], ctx["tarifa"])
    vista = pd.DataFrame({"Hoja": leidas["hoja"], "Fila": leidas["fila"], "Paciente": prev["paciente"],
                          "Crio": prev["_fecha_crio"].dt.strftime("%d/%m/%Y").fillna(""),
                          "Cant.": prev["cantidad"], "Obra social": prev["obra_social"],
                          "Primer año": prev["primer_anio"],
                          "Cubierto hasta": prev["_hasta"].dt.strftime("%d/%m/%Y").fillna(""),
                          "Situación": prev["_situacion"], "Revisar": leidas["revisar"]})
    solo = st.toggle("Ver sólo las que hay que revisar", key="cr_imp_rev")
    st.dataframe(vista[vista["Revisar"] != ""] if solo else vista, hide_index=True, use_container_width=True, height=380)
    st.caption(f"{len(leidas)} crios · {int((prev['_situacion'] == VENCIDA).sum())} vencidas · "
               f"{int((prev['_situacion'] == BAJA_PEND).sum())} con baja pendiente · "
               f"{int((leidas['revisar'] != '').sum())} para revisar")
    actualizar = st.checkbox("Actualizar las que ya están con los datos de la planilla", key="cr_imp_act",
                             help="Los pagos y avisos cargados en la app se conservan.")
    nuevas = int((~leidas["_ya"]).sum())
    if st.button(f"Importar ({nuevas} nuevas)", type="primary", key="cr_imp_ok", icon=":material/upload:",
                 disabled=nuevas == 0 and not actualizar):
        x, m, n, a = importar(ctx["leer"](TABLA), ctx["raw_mov"], leidas.drop(columns=["fila", "_ya"]),
                              usuario=ctx["usuario"], actualizar=actualizar)
        _guardar(st, ctx, [(TABLA, x), (TABLA_MOV, m)],
                 f"Importadas {n} crios" + (f" y actualizadas {a}" if a else "") + ".")
