"""Caja VM, Caja VMR y Banco Galicia VM: la planilla mensual (efectivo o cuenta bancaria).

Se ve como la planilla que se completa a mano: por mes, saldo inicial,
cada movimiento con su fecha, descripción, entrada o salida y de quién es,
los colores de Alquileres y Caja gastos comunes, el TOTAL y el SALDO; debajo,
la caja en dólares.

Trabaja sobre la pestaña existente (``caja_vm`` / ``caja_vmr``) sin
reescribir filas que no se tocan: editar cambia sólo las celdas modificadas
y cargar agrega filas al final. Suma dos columnas si faltan: ``rubro``
(Alquileres, Caja gastos comunes o General) y ``moneda`` (ARS / USD). Los
movimientos en dólares cargados antes con la marca "[USD]" se siguen
reconociendo.

Saldo inicial: si un mes tiene una fila "SALDO INICIAL", ese es su saldo
inicial (como en la planilla) y no se cuenta como entrada; si no, es el saldo
con que cerró el mes anterior.

Cajas internas (Caja VMR): Efectivo (la caja de siempre), Mercado Pago y
Medicación. Cada una tiene sus propios movimientos, saldo inicial y saldo;
el total de la caja es la suma. Una fila sin caja interna es de Efectivo.

- Transferencia entre cajas internas (categoría «Transferencia»): dos filas,
  sale de una y entra en la otra. Mueve saldo entre cajas, pero no es una
  entrada ni una salida del total.
- Frascos (categoría «Frasco»): apartan plata dentro de una caja sin que salga
  (p. ej. «Reserva» en Mercado Pago). Entrada = apartar, salida = devolver al
  disponible. No cambian el saldo de la caja ni el total: sólo cómo se reparte
  (Disponible + frascos). Un gasto hecho «desde un frasco» es un movimiento
  normal con el frasco anotado: baja la caja y el frasco.
"""
from __future__ import annotations

import html
import io
import re
from datetime import date, datetime
from typing import Any, Callable

import pandas as pd
import streamlit as st

from vitae.modulos.pagos_pendientes import MESES_ES, _sin_acentos, _texto, nombre_mes, numero, pesos

try:
    from vitae.core.helpers import leer_fechas_ar
except Exception:  # pragma: no cover
    def leer_fechas_ar(valores):
        return pd.to_datetime(pd.Series(valores), dayfirst=True, errors="coerce")

try:
    from vitae.core.movil import es_movil
except Exception:  # pragma: no cover
    def es_movil() -> bool:
        return False

try:
    from vitae.core.ui import tarjetas_kpi
except Exception:  # pragma: no cover
    def tarjetas_kpi(tarjetas):
        for col, (t, v, p, _) in zip(st.columns(len(tarjetas)), tarjetas):
            col.metric(t, v, p)


GENERAL = "General"
ALQUILERES = "Alquileres"
GASTOS_COMUNES = "Caja gastos comunes"
RUBROS = [GENERAL, ALQUILERES, GASTOS_COMUNES]
# Alquileres y Caja gastos comunes son de VM: VMR no los cobra (Ramiro, dic-2026)
TABLAS_SIN_RUBROS = {"caja_vmr", "banco_macro_vmr"}


def rubros_de(tabla: str) -> list[str]:
    return [GENERAL] if str(tabla).lower() in TABLAS_SIN_RUBROS else list(RUBROS)
EFECTIVO = "Efectivo"
MERCADO_PAGO = "Mercado Pago"
MEDICACION = "Medicación"
EMERGENCIA = "Fondo de emergencia"
CAJAS_INTERNAS = {"caja_vmr": [EFECTIVO, MERCADO_PAGO, MEDICACION, EMERGENCIA]}
# Frascos con monto a devolver (cargados a mano): una pestaña por caja, p. ej. ``caja_vmr_frascos``.
COLS_METAS = ["caja", "frasco", "a_devolver", "moneda", "nota", "actualizado_por", "actualizado_el"]
EFECTIVO_MEDICACION = "Efectivo Medicación"  # parte del Efectivo de Caja VMR: cobros de medicación en efectivo
FRASCOS_BASE = {"caja_vmr": {MERCADO_PAGO: ["Reserva"], EFECTIVO: [EFECTIVO_MEDICACION]}}
TRANSFERENCIA = "Transferencia"
FRASCO = "Frasco"
FONDO_RUBRO = {ALQUILERES: "#E4F1D8", GASTOS_COMUNES: "#FBE4D8", GENERAL: "transparent"}
BORDE_RUBRO = {ALQUILERES: "#9CC47A", GASTOS_COMUNES: "#E9A383", GENERAL: "#D9D2D6"}
MONEDAS = ["ARS", "USD"]
SECCIONES = ["Planilla", "Cargar movimiento", "Editar", "Historial", "Importar"]
SECCION_MEDICACION = "Análisis medicación"
SECCION_VMR = "Análisis VMR"


def etiquetas(tabla: str) -> dict[str, str]:
    """Textos de la pantalla: la misma planilla sirve para cajas y para bancos."""
    if str(tabla).startswith("banco_"):
        return {"quien": "Observación", "pesos": "Cuenta en pesos", "dolares": "Cuenta en dólares",
                "buscar": "Descripción u observación", "quien_ej": "Ej.: SALMORAL N, CORNEJO POR SOLER…",
                "unidad": "la cuenta", "planilla": "planilla del banco"}
    return {"quien": "Quién", "pesos": "Caja en pesos", "dolares": "Caja en dólares",
            "buscar": "Descripción, quién u observación", "quien_ej": "Ej.: SOLER, AGUIRRE…",
            "unidad": "la caja", "planilla": "planilla de caja"}
SIN_FECHA = "Sin fecha"

_TAG = re.compile(r"^\s*\[(USD|ARS)\]\s*", re.I)


def dinero(valor: Any, moneda: str = "ARS") -> str:
    texto = pesos(valor)
    return texto.replace("$", "US$ ", 1) if moneda == "USD" else texto


def _iso(valor: Any) -> str:
    if isinstance(valor, (datetime, pd.Timestamp)):
        return valor.strftime("%Y-%m-%d")
    if isinstance(valor, date):
        return valor.isoformat()
    f = leer_fechas_ar(pd.Series([valor])).iloc[0]
    return "" if pd.isna(f) else f.strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# Columnas de la pestaña
# ---------------------------------------------------------------------------
_NOMBRES = {
    "fecha": ["fecha", "date", "fecha_movimiento", "dia"],
    "concepto": ["concepto", "descripcion", "detalle"],
    "ingreso": ["ingreso", "entrada", "credito", "haber"],
    "egreso": ["egreso", "salida", "debito", "debe"],
    "moneda": ["moneda", "currency"],
    "rubro": ["rubro"],
    "quien": ["responsable", "quien", "referencia"],
    "observaciones": ["observaciones", "observacion", "notas", "nota"],
    "categoria": ["categoria", "tipo"],
    "medio": ["medio", "medio_de_pago"],
    "cuenta": ["caja_interna", "cuenta", "subcaja"],
    "frasco": ["frasco"],
}
_OPCIONALES = {"cuenta", "frasco"}  # sólo se crean cuando hacen falta (Caja VM no las necesita)
_CREAR = {"fecha": "fecha", "concepto": "concepto", "ingreso": "ingreso", "egreso": "egreso",
          "moneda": "moneda", "rubro": "rubro", "quien": "responsable", "observaciones": "observaciones",
          "categoria": "categoria", "medio": "medio", "cuenta": "caja_interna", "frasco": "frasco"}


def _clave(nombre: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", _sin_acentos(nombre)).strip("_")


def columnas(raw: pd.DataFrame) -> dict[str, str | None]:
    mapa = {_clave(c): c for c in raw.columns}
    return {k: next((mapa[n] for n in nombres if n in mapa), None) for k, nombres in _NOMBRES.items()}


def asegurar_columnas(raw: pd.DataFrame, extra: tuple[str, ...] = ()) -> tuple[pd.DataFrame, dict[str, str]]:
    """Agrega las columnas que falten (al final) sin tocar las existentes. Las de cajas internas y
    frascos sólo se agregan si se piden en ``extra``."""
    out = raw.copy().astype(object)
    cols = columnas(out)
    for k, c in cols.items():
        if c is None and (k not in _OPCIONALES or k in extra):
            out[_CREAR[k]] = ""
            cols[k] = _CREAR[k]
    return out, cols  # type: ignore[return-value]


# Marcas que la app deja en «observaciones» para vincular el movimiento (pagos de proveedores, rendiciones, crio,
# medicamentos, banco, moneda). No se muestran como observación y nunca se borran al editarla.
_MARCA = re.compile(r"\[(?:[A-Z]+:[^\]]*|[A-Z]{2}-[A-Za-z0-9-]+|USD|ARS)\]")
# Cajas donde cada movimiento lleva su observación en una columna, editable por administradores (Ramiro, dic-2026)
TABLAS_CON_OBSERVACION = {"caja_vm", "banco_galicia_vm"}


def observacion_visible(valor: Any) -> str:
    """La observación tal como la escribió alguien (sin las marcas internas de la app)."""
    return re.sub(r"\s{2,}", " ", _MARCA.sub(" ", _texto(valor))).strip(" ·-")


def poner_observacion(raw: pd.DataFrame, fila: Any, texto: str, quien: str | None = None,
                      rubro: str | None = None) -> pd.DataFrame:
    """Cambia la observación de un movimiento conservando las marcas internas (y, si vienen, «Quién» y el rubro:
    General / Alquileres / Caja gastos comunes, que pinta el renglón). → la pestaña completa."""
    if raw is None or fila not in raw.index:
        raise ValueError("No se encontró el movimiento.")
    out, cols = asegurar_columnas(raw, ("observaciones",))
    c = cols["observaciones"]
    marcas = " ".join(_MARCA.findall(_texto(out.at[fila, c])))
    limpio = re.sub(r"\s+", " ", str(texto or "")).strip()
    out.at[fila, c] = f"{marcas} {limpio}".strip()
    if quien is not None:
        out.at[fila, cols["quien"]] = re.sub(r"\s+", " ", str(quien)).strip().upper()
    if rubro is not None:
        if rubro not in RUBROS:
            raise ValueError("Rubro desconocido.")
        out.at[fila, cols["rubro"]] = rubro
    return out


def normalizar_rubro(valor: Any) -> str:
    t = _sin_acentos(valor)
    if not t:
        return ""
    if "alquil" in t:
        return ALQUILERES
    if "gastos comunes" in t or "gasto comun" in t or t in {"gc", "caja gc"}:
        return GASTOS_COMUNES
    if t == "general":
        return GENERAL
    return ""


def cajas_internas(tabla: str) -> list[str]:
    return list(CAJAS_INTERNAS.get(tabla, [EFECTIVO]))


def normalizar_cuenta(valor: Any) -> str:
    t = _sin_acentos(valor).replace(" ", "").replace(".", "")
    if not t or t in {"efectivo", "caja", "cajaefectivo", "general"}:
        return EFECTIVO
    if t in {"mp", "mpago"} or t.startswith("mercado"):
        return MERCADO_PAGO
    if t.startswith("medic"):
        return MEDICACION
    if t.startswith("fondo") or "emergencia" in t:
        return EMERGENCIA
    return EFECTIVO


def normalizar_frasco(valor: Any) -> str:
    t = re.sub(r"\s+", " ", _texto(valor).strip())
    t = re.sub(r"^frasco\s+(de\s+)?", "", t, flags=re.I)
    return t[:1].upper() + t[1:] if t else ""


def _rubro_inferido(concepto: str) -> str:
    t = _sin_acentos(concepto)
    if t.startswith("alquiler") or " alquiler" in t:
        return ALQUILERES
    if t.startswith("gastos comunes") or t.startswith("gasto comun"):
        return GASTOS_COMUNES
    return GENERAL


# ---------------------------------------------------------------------------
# Lectura de la caja
# ---------------------------------------------------------------------------
def preparar(raw: pd.DataFrame | None, *, dolar_por_texto: bool = False) -> pd.DataFrame:
    """Una fila por fila de la pestaña (mismo índice), con los valores ya leídos.

    Banco con extracto importado (columna ``fuente`` = «Extracto», Banco Macro VMR): el extracto manda, se cuentan
    sólo sus filas; lo que anotó la app queda como previsto para conciliar (``banco_macro.previstos``)."""
    if isinstance(raw, pd.DataFrame) and not raw.empty and "fuente" in raw.columns:
        fuente = raw["fuente"].map(_texto).str.strip().str.lower()
        del_extracto = fuente.eq("extracto")
        if del_extracto.any():  # lo «Anterior» = cargado a mano antes de que mande el extracto (Banco Galicia VM)
            raw = raw[del_extracto | fuente.eq("anterior")]
    if raw is None or not isinstance(raw, pd.DataFrame) or raw.empty:
        return pd.DataFrame(columns=["_fecha", "_mes", "_concepto", "_entrada", "_salida", "_moneda", "_rubro",
                                     "_quien", "_obs", "_medio", "_inicial", "_orden", "_cuenta", "_frasco",
                                     "_transferencia", "_es_frasco"])
    cols = columnas(raw)

    def serie(k: str) -> pd.Series:
        c = cols.get(k)
        return raw[c].map(_texto) if c else pd.Series("", index=raw.index, dtype="object")

    d = pd.DataFrame(index=raw.index)
    fechas = leer_fechas_ar(raw[cols["fecha"]]) if cols["fecha"] else pd.Series(pd.NaT, index=raw.index)
    d["_fecha"] = pd.to_datetime(pd.Series(fechas).values, errors="coerce")
    d["_mes"] = [str(pd.Period(f, freq="M")) if pd.notna(f) else SIN_FECHA for f in d["_fecha"]]
    concepto, obs, moneda_col = serie("concepto"), serie("observaciones"), serie("moneda")

    monedas = []
    for m, c, o in zip(moneda_col, concepto, obs):
        mt = m.upper().replace("U$S", "USD").replace("US$", "USD")
        if "USD" in mt or "DOLAR" in _sin_acentos(m).upper():
            monedas.append("USD")
        elif "ARS" in mt or "PESO" in _sin_acentos(m).upper():
            monedas.append("ARS")
        else:
            texto = f"{c} {o}"
            if re.search(r"\[USD\]", texto, re.I):
                monedas.append("USD")
            elif re.search(r"\[ARS\]", texto, re.I):
                monedas.append("ARS")
            elif re.search(r"\bUSD\b|U\$S|US\$", texto, re.I) or (
                    dolar_por_texto and re.search(r"D[ÓO]LAR", texto, re.I)):
                monedas.append("USD")
            else:
                monedas.append("ARS")
    d["_moneda"] = monedas
    d["_concepto"] = concepto.map(lambda t: _TAG.sub("", t))
    d["_obs"] = obs.map(lambda t: _TAG.sub("", t))

    entrada = pd.Series([numero(v) or 0.0 for v in (raw[cols["ingreso"]] if cols["ingreso"] else [0] * len(raw))],
                        index=raw.index, dtype=float)
    salida = pd.Series([numero(v) or 0.0 for v in (raw[cols["egreso"]] if cols["egreso"] else [0] * len(raw))],
                       index=raw.index, dtype=float)
    neg_e, neg_s = entrada < 0, salida < 0
    salida = salida + entrada.where(neg_e, 0).abs()
    entrada = entrada.where(~neg_e, 0.0)
    entrada = entrada + salida.where(neg_s, 0).abs()
    salida = salida.where(~neg_s, 0.0)
    d["_entrada"], d["_salida"] = entrada.round(2), salida.round(2)

    rub = serie("rubro").map(normalizar_rubro)
    d["_rubro"] = [r or _rubro_inferido(c) for r, c in zip(rub, d["_concepto"])]
    d["_quien"] = serie("quien")
    d["_medio"] = serie("medio")
    cat = serie("categoria").map(_sin_acentos)
    d["_es_frasco"] = cat.str.startswith("frasco").astype(bool)
    d["_transferencia"] = cat.str.startswith("transferencia").astype(bool)
    d["_inicial"] = [bool((_sin_acentos(c).startswith("saldo inicial") or k == "saldo inicial") and not f)
                     for c, k, f in zip(d["_concepto"], cat, d["_es_frasco"])]
    d["_cuenta"] = serie("cuenta").map(normalizar_cuenta)
    d["_frasco"] = serie("frasco").map(normalizar_frasco)
    d["_orden"] = range(len(d))
    if "banco_orden" in raw.columns:  # extracto del banco: el orden del banco, no el de la pestaña
        bo = pd.to_numeric(raw["banco_orden"].map(lambda v: _texto(v).strip().replace(",", ".")), errors="coerce")
        if bo.notna().any():
            d["_orden"] = [float(b) if pd.notna(b) else 1e9 + k for k, b in enumerate(bo.values)]
    return d


def _movs(d: pd.DataFrame) -> pd.DataFrame:
    """Movimientos que cambian el saldo (sin los de frascos, que sólo reparten)."""
    return d[~d["_es_frasco"]] if (not d.empty and "_es_frasco" in d.columns) else d


def meses(d: pd.DataFrame) -> list[str]:
    if d.empty:
        return []
    m = sorted({x for x in d["_mes"] if x != SIN_FECHA}, reverse=True)
    return m + ([SIN_FECHA] if (d["_mes"] == SIN_FECHA).any() else [])


def libro(d: pd.DataFrame, moneda: str = "ARS", hasta: pd.Timestamp | None = None) -> pd.DataFrame:
    """Mes a mes: saldo inicial (cargado o calculado), entradas, salidas y saldo."""
    d = _movs(d)
    x = d[(d["_moneda"] == moneda) & (d["_mes"] != SIN_FECHA)] if not d.empty else d
    if hasta is not None and not x.empty:
        x = x[x["_fecha"] <= hasta]
    filas = []
    anterior = 0.0
    hubo = False
    for mes in sorted(set(x["_mes"])) if not x.empty else []:
        m = x[x["_mes"] == mes]
        ini = m[m["_inicial"]]
        mov = m[~m["_inicial"]]
        cargado = float((ini["_entrada"] - ini["_salida"]).sum()) if not ini.empty else None
        inicial = cargado if cargado is not None else anterior
        entradas, salidas = float(mov["_entrada"].sum()), float(mov["_salida"].sum())
        saldo = round(inicial + entradas - salidas, 2)
        filas.append({
            "mes": mes, "inicial": round(inicial, 2), "inicial_cargado": cargado, "inicial_calculado": round(anterior, 2),
            "diferencia": round(cargado - anterior, 2) if (cargado is not None and hubo) else 0.0,
            "entradas": round(entradas, 2), "salidas": round(salidas, 2), "saldo": saldo, "movimientos": int(len(mov)),
        })
        anterior, hubo = saldo, True
    return pd.DataFrame(filas, columns=["mes", "inicial", "inicial_cargado", "inicial_calculado", "diferencia",
                                        "entradas", "salidas", "saldo", "movimientos"])


def saldo_inicial(d: pd.DataFrame, mes: str, moneda: str = "ARS") -> float:
    lb = libro(d, moneda)
    if lb.empty:
        return 0.0
    if mes in set(lb["mes"]):
        return float(lb.loc[lb["mes"] == mes, "inicial"].iloc[0])
    previos = lb[lb["mes"] < mes]
    return float(previos["saldo"].iloc[-1]) if not previos.empty else 0.0


def resumen_mes(d: pd.DataFrame, mes: str, moneda: str = "ARS") -> dict[str, float]:
    ini = saldo_inicial(d, mes, moneda)
    d = _movs(d)
    m = d[(d["_mes"] == mes) & (d["_moneda"] == moneda) & (~d["_inicial"])] if not d.empty else d
    entradas = float(m["_entrada"].sum()) if not m.empty else 0.0
    salidas = float(m["_salida"].sum()) if not m.empty else 0.0
    return {"inicial": ini, "entradas": entradas, "salidas": salidas, "saldo": round(ini + entradas - salidas, 2),
            "movimientos": int(len(m))}


def saldo_planilla(d: pd.DataFrame, mes: str | None = None, moneda: str = "ARS") -> float:
    """EL saldo: el SALDO de la planilla del mes (todo lo cargado en ese mes, aunque tenga fecha
    posterior a hoy; sin los movimientos sin fecha). Es el número que muestran el módulo y el
    Panel general, para que nunca digan cosas distintas. Sin mes = el mes actual."""
    mes = mes or str(pd.Period(date.today(), freq="M"))
    return saldo_al_cierre(d, mes, moneda)


def saldo_actual(raw: pd.DataFrame | None, moneda: str = "ARS", *, dolar_por_texto: bool = False) -> float:
    """Saldo de hoy para el Panel general y otros resúmenes: el de la planilla del mes actual."""
    d = preparar(raw, dolar_por_texto=dolar_por_texto)
    return 0.0 if d.empty else saldo_planilla(d, None, moneda)


def sin_fecha(d: pd.DataFrame) -> int:
    return int((_movs(d)["_mes"] == SIN_FECHA).sum()) if not d.empty else 0


def saldo_hoy(d: pd.DataFrame, moneda: str = "ARS") -> float:
    """Saldo de hoy de UNA caja (interna): último mes hasta hoy, más los movimientos sin fecha."""
    if d.empty:
        return 0.0
    hoy = pd.Timestamp.today().normalize() + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
    lb = libro(d, moneda, hasta=hoy)
    base = float(lb["saldo"].iloc[-1]) if not lb.empty else 0.0
    m = _movs(d)
    sf = m[(m["_mes"] == SIN_FECHA) & (m["_moneda"] == moneda) & (~m["_inicial"])]
    return round(base + float(sf["_entrada"].sum() - sf["_salida"].sum()), 2)


# ---------------------------------------------------------------------------
# Cajas internas y frascos
# ---------------------------------------------------------------------------
def de_caja(d: pd.DataFrame, caja: str) -> pd.DataFrame:
    return d[d["_cuenta"] == caja] if not d.empty else d


def saldo_al_cierre(d: pd.DataFrame, mes: str, moneda: str = "ARS") -> float:
    """Saldo al cierre de un mes, sumando cada caja interna por separado."""
    total = 0.0
    for c in (sorted(set(d["_cuenta"])) if not d.empty else []):
        lb = libro(de_caja(d, c), moneda)
        lb = lb[lb["mes"] <= mes]
        total += float(lb["saldo"].iloc[-1]) if not lb.empty else 0.0
    return round(total, 2)


def resumen_caja(d: pd.DataFrame, mes: str, moneda: str, caja: str) -> dict[str, float]:
    """Resumen de una caja interna: entradas y salidas propias y, aparte, las transferencias con otras cajas."""
    x = de_caja(d, caja)
    r = dict(resumen_mes(x, mes, moneda))
    t = _movs(x)
    t = t[(t["_mes"] == mes) & (t["_moneda"] == moneda) & (~t["_inicial"]) & t["_transferencia"]] if not t.empty else t
    te = float(t["_entrada"].sum()) if not t.empty else 0.0
    ts = float(t["_salida"].sum()) if not t.empty else 0.0
    r["transf_entrada"], r["transf_salida"] = round(te, 2), round(ts, 2)
    r["entradas_propias"], r["salidas_propias"] = round(r["entradas"] - te, 2), round(r["salidas"] - ts, 2)
    return r


def resumen_total(d: pd.DataFrame, mes: str, moneda: str, cajas: list[str]) -> dict[str, Any]:
    """Total de la caja: suma de las cajas internas. Las transferencias entre ellas no son entradas ni salidas."""
    por = {c: resumen_caja(d, mes, moneda, c) for c in cajas}
    return {"inicial": round(sum(r["inicial"] for r in por.values()), 2),
            "entradas": round(sum(r["entradas_propias"] for r in por.values()), 2),
            "salidas": round(sum(r["salidas_propias"] for r in por.values()), 2),
            "saldo": round(sum(r["saldo"] for r in por.values()), 2),
            "movimientos": sum(r["movimientos"] for r in por.values()), "por_caja": por}


def frascos(d: pd.DataFrame, caja: str, tabla: str = "", hasta: pd.Timestamp | None = None,
            moneda: str = "ARS") -> dict[str, float]:
    """Saldo de cada frasco de una caja interna (lo apartado menos lo devuelto o gastado desde el frasco)."""
    base = {f: 0.0 for f in FRASCOS_BASE.get(tabla, {}).get(caja, [])}
    x = de_caja(d, caja)
    if x.empty:
        return base
    x = x[(x["_frasco"] != "") & (x["_moneda"] == moneda)]
    if hasta is not None:
        x = x[x["_fecha"].isna() | (x["_fecha"] <= hasta)]
    for f, g in x.groupby("_frasco", sort=False):
        base[f] = round(base.get(f, 0.0) + float((g["_entrada"] - g["_salida"]).sum()), 2)
    return base


def libro_total(d: pd.DataFrame, moneda: str, cajas: list[str]) -> pd.DataFrame:
    """Libro mes a mes del total (suma de cajas internas; sin contar las transferencias entre ellas)."""
    libros = {c: libro(de_caja(d, c), moneda) for c in cajas}
    meses_t = sorted({m for lb in libros.values() for m in lb["mes"]})
    filas = []
    for mes in meses_t:
        fila: dict[str, Any] = {"mes": mes, "inicial": 0.0, "entradas": 0.0, "salidas": 0.0, "saldo": 0.0,
                                "movimientos": 0, "diferencia": 0.0}
        for c in cajas:
            r = resumen_caja(d, mes, moneda, c)
            fila["inicial"] += r["inicial"]
            fila["entradas"] += r["entradas_propias"]
            fila["salidas"] += r["salidas_propias"]
            fila["saldo"] += r["saldo"]
            fila["movimientos"] += r["movimientos"]
            lb = libros[c]
            dif = lb.loc[lb["mes"] == mes, "diferencia"]
            fila["diferencia"] += float(dif.iloc[0]) if not dif.empty else 0.0
        filas.append({k: (round(v, 2) if isinstance(v, float) else v) for k, v in fila.items()})
    return pd.DataFrame(filas, columns=["mes", "inicial", "entradas", "salidas", "saldo", "movimientos", "diferencia"])


def por_rubro(d: pd.DataFrame, mes: str, moneda: str = "ARS") -> dict[str, dict[str, float]]:
    d = _movs(d)
    m = d[(d["_mes"] == mes) & (d["_moneda"] == moneda) & (~d["_inicial"])] if not d.empty else d
    out = {}
    for r in RUBROS:
        x = m[m["_rubro"] == r] if not m.empty else m
        out[r] = {"entradas": float(x["_entrada"].sum()) if not x.empty else 0.0,
                  "salidas": float(x["_salida"].sum()) if not x.empty else 0.0, "n": int(len(x))}
    return out


def frecuentes(d: pd.DataFrame, n: int = 25) -> list[dict[str, Any]]:
    """Movimientos que más se repiten (para cargar rápido)."""
    if d.empty:
        return []
    x = d[~d["_inicial"] & (d["_concepto"] != "") & ~d["_es_frasco"] & ~d["_transferencia"]].copy()
    x["_tipo"] = ["Entrada" if e > 0 else "Salida" for e in x["_entrada"]]
    x["_clave"] = x["_concepto"].map(lambda t: re.sub(r"\s+", " ", t.strip().upper()))
    x = x.sort_values("_fecha", na_position="first")
    grupos = x.groupby("_clave", sort=False)
    filas = []
    for clave, g in grupos:
        ult = g.iloc[-1]
        filas.append({"concepto": ult["_concepto"], "tipo": ult["_tipo"], "rubro": ult["_rubro"],
                      "quien": ult["_quien"], "moneda": ult["_moneda"], "veces": len(g),
                      "importe": float(ult["_entrada"] or ult["_salida"])})
    filas.sort(key=lambda f: (-f["veces"], f["concepto"]))
    return filas[:n]


# ---------------------------------------------------------------------------
# Escritura (sólo lo que cambia)
# ---------------------------------------------------------------------------
def _monto_texto(valor: Any) -> str:
    """Importe con punto decimal y sin miles ("25000.00"): se lee igual en todo el sistema."""
    v = round(float(valor or 0.0), 2)
    return f"{v:.2f}" if v else ""


def fila_nueva(raw: pd.DataFrame, *, fecha: Any, concepto: str, entrada: float = 0.0, salida: float = 0.0,
               moneda: str = "ARS", rubro: str = GENERAL, quien: str = "", medio: str = "Efectivo",
               observaciones: str = "", inicial: bool = False, caja: str = EFECTIVO, frasco: str = "",
               categoria: str = "") -> pd.DataFrame:
    caja = normalizar_cuenta(caja)
    extra = tuple(k for k, usar in (("cuenta", caja != EFECTIVO), ("frasco", bool(frasco))) if usar)
    out, cols = asegurar_columnas(raw, extra)
    fila = {c: "" for c in out.columns}
    fila[cols["fecha"]] = _iso(fecha)
    fila[cols["concepto"]] = concepto.strip()
    fila[cols["ingreso"]] = _monto_texto(entrada)
    fila[cols["egreso"]] = _monto_texto(salida)
    fila[cols["moneda"]] = moneda
    fila[cols["rubro"]] = rubro or GENERAL  # explícito: si no, «ALQUILER LOCAL…» se volvería Alquileres al releer
    fila[cols["quien"]] = quien.strip()
    fila[cols["observaciones"]] = observaciones.strip()
    fila[cols["categoria"]] = categoria or ("Saldo inicial" if inicial else ("Ingreso" if entrada else "Egreso"))
    fila[cols["medio"]] = medio or "Efectivo"
    if cols.get("cuenta"):
        fila[cols["cuenta"]] = "" if caja == EFECTIVO else caja
    if cols.get("frasco"):
        fila[cols["frasco"]] = normalizar_frasco(frasco)
    return pd.concat([out, pd.DataFrame([fila], columns=out.columns)], ignore_index=True)


_EDITABLES = ["fecha", "descripcion", "entrada", "salida", "moneda", "rubro", "quien", "medio", "observaciones"]


def transferencia(raw: pd.DataFrame, *, fecha: Any, desde: str, hacia: str, importe: float, moneda: str = "ARS",
                  observaciones: str = "", quien: str = "") -> pd.DataFrame:
    """Pase de plata entre dos cajas internas: sale de una y entra en la otra (no es entrada ni salida del total)."""
    desde, hacia = normalizar_cuenta(desde), normalizar_cuenta(hacia)
    if desde == hacia:
        raise ValueError("La caja de origen y la de destino son la misma.")
    out = fila_nueva(raw, fecha=fecha, concepto=f"TRANSFERENCIA A {hacia.upper()}", salida=importe, moneda=moneda,
                     quien=quien, medio="Transferencia", observaciones=observaciones, caja=desde,
                     categoria=TRANSFERENCIA)
    return fila_nueva(out, fecha=fecha, concepto=f"TRANSFERENCIA DESDE {desde.upper()}", entrada=importe,
                      moneda=moneda, quien=quien, medio="Transferencia", observaciones=observaciones, caja=hacia,
                      categoria=TRANSFERENCIA)


def mover_frasco(raw: pd.DataFrame, *, fecha: Any, caja: str, frasco: str, importe: float, apartar: bool = True,
                 moneda: str = "ARS", observaciones: str = "") -> pd.DataFrame:
    """Aparta plata en un frasco (o la devuelve al disponible). No cambia el saldo de la caja."""
    frasco = normalizar_frasco(frasco)
    if not frasco:
        raise ValueError("Falta el nombre del frasco.")
    concepto = f"APARTADO A FRASCO {frasco.upper()}" if apartar else f"DEVUELTO DE FRASCO {frasco.upper()}"
    return fila_nueva(raw, fecha=fecha, concepto=concepto, entrada=importe if apartar else 0.0,
                      salida=0.0 if apartar else importe, moneda=moneda, medio="Interno", observaciones=observaciones,
                      caja=caja, frasco=frasco, categoria=FRASCO)


def tabla_editable(d: pd.DataFrame, mes: str) -> pd.DataFrame:
    m = d[d["_mes"] == mes].sort_values(["_fecha", "_orden"], na_position="last")
    t = pd.DataFrame({
        "fecha": m["_fecha"].dt.date,
        "descripcion": m["_concepto"],
        "entrada": m["_entrada"].astype(float),
        "salida": m["_salida"].astype(float),
        "moneda": m["_moneda"],
        "rubro": m["_rubro"],
        "quien": m["_quien"],
        "medio": m["_medio"],
        "observaciones": m["_obs"],
        "caja": m["_cuenta"] if "_cuenta" in m.columns else EFECTIVO,
        "frasco": m["_frasco"] if "_frasco" in m.columns else "",
    }, index=m.index)
    return t


def aplicar_edicion(raw: pd.DataFrame, original: pd.DataFrame, editada: pd.DataFrame,
                    borrar: list[Any] | None = None) -> tuple[pd.DataFrame, int]:
    """Escribe en la pestaña sólo las celdas que cambiaron; borra las filas marcadas."""
    extra = tuple(k for k, col in (("cuenta", "caja"), ("frasco", "frasco"))
                  if col in editada.columns and col in original.columns and any(
                      _texto(a) != _texto(b) for a, b in zip(editada[col], original[col])))
    out, cols = asegurar_columnas(raw, extra)
    cambios = 0
    for idx, nueva in editada.iterrows():
        if idx not in out.index or idx not in original.index:
            continue
        vieja = original.loc[idx]
        fila_cambio = False

        def distinto(a: Any, b: Any) -> bool:
            if isinstance(a, float) or isinstance(b, float):
                return abs((numero(a) or 0.0) - (numero(b) or 0.0)) > 0.004
            return _texto(a) != _texto(b)

        if distinto(_iso(nueva["fecha"]) if _texto(nueva["fecha"]) else "", _iso(vieja["fecha"]) if _texto(vieja["fecha"]) else ""):
            out.at[idx, cols["fecha"]] = _iso(nueva["fecha"]) if _texto(nueva["fecha"]) else ""
            fila_cambio = True
        if distinto(nueva["descripcion"], vieja["descripcion"]):
            out.at[idx, cols["concepto"]] = _texto(nueva["descripcion"])
            fila_cambio = True
        montos = False
        for k, c in (("entrada", "ingreso"), ("salida", "egreso")):
            if distinto(float(numero(nueva[k]) or 0.0), float(vieja[k] or 0.0)):
                out.at[idx, cols[c]] = _monto_texto(numero(nueva[k]))
                fila_cambio = montos = True
        for k, c in (("rubro", "rubro"), ("quien", "quien"), ("medio", "medio"), ("observaciones", "observaciones")):
            if distinto(nueva[k], vieja[k]):
                v = _texto(nueva[k])
                out.at[idx, cols[c]] = "" if (k == "rubro" and v == GENERAL) else v
                fila_cambio = True
        for k, c in (("caja", "cuenta"), ("frasco", "frasco")):
            if k in editada.columns and k in original.columns and distinto(nueva[k], vieja[k]):
                v = normalizar_cuenta(nueva[k]) if k == "caja" else normalizar_frasco(nueva[k])
                out.at[idx, cols[c]] = "" if (k == "caja" and v == EFECTIVO) else v
                fila_cambio = True
        if fila_cambio or distinto(nueva["moneda"], vieja["moneda"]):
            # La moneda queda explícita: ya no depende de la marca [USD] del texto.
            out.at[idx, cols["moneda"]] = _texto(nueva["moneda"]) or "ARS"
            for c in ("concepto", "observaciones"):
                out.at[idx, cols[c]] = _TAG.sub("", _texto(out.at[idx, cols[c]]))
            fila_cambio = True
        if montos:
            cat = _sin_acentos(out.at[idx, cols["categoria"]])
            if cat in {"", "ingreso", "egreso"}:
                e = numero(out.at[idx, cols["ingreso"]]) or 0.0
                out.at[idx, cols["categoria"]] = "Ingreso" if e > 0 else "Egreso"
        cambios += int(fila_cambio)
    borrar = [b for b in (borrar or []) if b in out.index]
    if borrar:
        out = out.drop(index=borrar)
    return out.reset_index(drop=True), cambios + len(borrar)


# ---------------------------------------------------------------------------
# Importar la planilla (bloques mensuales apilados)
# ---------------------------------------------------------------------------
def _fecha_celda(v: Any) -> pd.Timestamp | None:
    if isinstance(v, (datetime, pd.Timestamp)):
        return pd.Timestamp(v).normalize()
    if isinstance(v, date):
        return pd.Timestamp(v)
    t = _texto(v)
    if not re.search(r"\d{1,4}[/-]\d{1,2}([/-]\d{2,4})?", t):
        return None
    f = leer_fechas_ar(pd.Series([t])).iloc[0]
    return None if pd.isna(f) else pd.Timestamp(f).normalize()


def _tono(rgb: str) -> str:
    """Rubro según el color de la fila (si la planilla no tiene referencias)."""
    rgb = (rgb or "").upper()[-6:]
    if not re.fullmatch(r"[0-9A-F]{6}", rgb) or rgb in {"FFFFFF", "000000"}:
        return ""
    r, g, b = int(rgb[:2], 16), int(rgb[2:4], 16), int(rgb[4:], 16)
    if g > r + 8 and g > b + 8:
        return ALQUILERES
    if r > g + 12 and r > b + 20 and g > b:
        return GASTOS_COMUNES
    return ""


def leer_planilla(filas: list[list[Any]], colores: list[list[str]] | None = None) -> dict[str, Any]:
    """Lee la planilla de caja: uno o varios meses apilados.

    Cada bloque: encabezado FECHA / DESCRIPCION / ENTRADA / SALIDA, fila SALDO
    INICIAL, movimientos, TOTAL y SALDO; luego "CAJA EN DOLARES" con su saldo
    inicial y movimientos. El color de la fila indica el rubro (las referencias
    ALQUILERES / CAJA GASTOS COMUNES de la planilla dicen qué color es cuál).
    """
    colores = colores or [[""] * len(f) for f in filas]
    leyenda: dict[str, str] = {}
    for r, fila in enumerate(filas):
        for c, v in enumerate(fila):
            t = _sin_acentos(v)
            col = colores[r][c] if r < len(colores) and c < len(colores[r]) else ""
            if not col:
                continue
            if t in {"alquileres", "alquiler"}:
                leyenda[col] = ALQUILERES
            elif "gastos comunes" in t and t.startswith("caja"):
                leyenda[col] = GASTOS_COMUNES
    textos_leyenda = {"alquileres", "alquiler", "caja gastos comunes"}

    movimientos: list[dict[str, Any]] = []
    iniciales: list[dict[str, Any]] = []
    saldos_planilla: list[dict[str, Any]] = []
    cab = None
    moneda = "ARS"
    bloque = None
    for r, fila in enumerate(filas):
        t = [_sin_acentos(v if not isinstance(v, (datetime, date)) else "") for v in fila]
        if "fecha" in t and any(x in t for x in ("descripcion", "detalle", "concepto")) and \
                any(x in t for x in ("entrada", "salida", "ingreso", "egreso")):
            def idx(*nombres: str) -> int | None:
                return next((t.index(n) for n in nombres if n in t), None)
            cab = {"fecha": idx("fecha"), "desc": idx("descripcion", "detalle", "concepto"),
                   "ent": idx("entrada", "ingreso"), "sal": idx("salida", "egreso")}
            base = max(v for v in cab.values() if v is not None)
            cab["quien"] = base + 1
            moneda, bloque = "ARS", None
            continue
        if cab is None:
            continue
        if any("caja en dolares" in x or x in {"dolares", "caja usd", "caja en usd"} for x in t):
            moneda = "USD"
            continue

        def celda(k: str) -> Any:
            j = cab.get(k)
            return fila[j] if j is not None and j < len(fila) else None

        desc = _texto(celda("desc"))
        f = _fecha_celda(celda("fecha"))
        ent, sal = numero(celda("ent")), numero(celda("sal"))
        if f is None:
            if _sin_acentos(desc) == "saldo" and bloque:
                saldos_planilla.append({"mes": bloque, "moneda": moneda, "saldo": (ent or 0.0) - (sal or 0.0)})
            continue
        if not desc:
            continue
        mes = str(pd.Period(f, freq="M"))
        if _sin_acentos(desc).startswith("saldo inicial"):
            bloque = bloque or mes
            iniciales.append({"mes": bloque if moneda == "USD" else mes, "moneda": moneda,
                              "importe": (ent or 0.0) - (sal or 0.0), "fecha": f})
            if moneda == "ARS":
                bloque = mes
            continue
        if not ent and not sal:
            continue
        bloque = bloque or mes
        jd = cab["desc"] or 0
        color = colores[r][jd] if r < len(colores) and jd < len(colores[r]) else ""
        if not color and cab["fecha"] is not None and r < len(colores) and cab["fecha"] < len(colores[r]):
            color = colores[r][cab["fecha"]]
        # Si la planilla trae colores (referencias ALQUILERES / CAJA GASTOS COMUNES), manda el color:
        # una fila blanca es General aunque diga «alquiler» (p. ej. ALQUILER LOCAL MAMOGRAFO, que se paga).
        rubro = leyenda.get(color) or _tono(color) or (GENERAL if leyenda else _rubro_inferido(desc))
        quien = _texto(celda("quien"))
        if _sin_acentos(quien) in textos_leyenda:
            quien = ""
        movimientos.append({"fecha": f, "concepto": desc, "entrada": float(ent or 0.0), "salida": float(sal or 0.0),
                            "moneda": moneda, "rubro": rubro, "quien": quien, "mes": mes})
    return {"movimientos": pd.DataFrame(movimientos), "iniciales": pd.DataFrame(iniciales),
            "saldos": pd.DataFrame(saldos_planilla), "leyenda": bool(leyenda)}


def leer_archivo(nombre: str, contenido: bytes, hoja: str | None = None) -> tuple[dict[str, Any], list[str]]:
    if nombre.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook

        libro_x = load_workbook(io.BytesIO(contenido), data_only=True)
        hojas = libro_x.sheetnames
        ws = libro_x[hoja] if hoja in hojas else libro_x.worksheets[0]
        filas, colores = [], []
        for fila in ws.iter_rows():
            filas.append([c.value for c in fila])
            cs = []
            for c in fila:
                rgb = ""
                try:
                    if c.fill is not None and c.fill.fill_type == "solid" and c.fill.fgColor.type == "rgb":
                        rgb = str(c.fill.fgColor.rgb or "").upper()
                        if rgb[-6:] in {"FFFFFF", "000000"}:
                            rgb = ""
                except Exception:
                    rgb = ""
                cs.append(rgb)
            colores.append(cs)
        return leer_planilla(filas, colores), hojas
    crudo = pd.read_csv(io.BytesIO(contenido), header=None, dtype=str, sep=None, engine="python")
    return leer_planilla(crudo.where(crudo.notna(), None).values.tolist()), []


def plan_importacion(raw: pd.DataFrame, leido: dict[str, Any], meses_sel: list[str], reemplazar: bool,
                     *, dolar_por_texto: bool = False, usar_inicial_planilla: bool = False) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Tabla resultante y control de saldos contra la planilla."""
    mov = leido["movimientos"]
    mov = mov[mov["mes"].isin(meses_sel)] if not mov.empty else mov
    base = raw.copy()
    if reemplazar and not base.empty:
        # La planilla importada es la de Efectivo: no se tocan Mercado Pago, Medicación ni los frascos.
        d0 = preparar(base, dolar_por_texto=dolar_por_texto)
        base = base.loc[~(d0["_mes"].isin(meses_sel) & (d0["_cuenta"] == EFECTIVO) & ~d0["_es_frasco"])]
    d_base = de_caja(preparar(base, dolar_por_texto=dolar_por_texto), EFECTIVO)
    nuevo = base.reset_index(drop=True)

    ini = leido["iniciales"]
    for moneda in MONEDAS:
        m_mon = mov[mov["moneda"] == moneda] if not mov.empty else mov
        i_mon = ini[(ini["moneda"] == moneda) & ini["mes"].isin(meses_sel)] if not ini.empty else ini
        meses_mon = sorted(set(m_mon["mes"]) | set(i_mon["mes"])) if (not m_mon.empty or not i_mon.empty) else []
        if not meses_mon:
            continue
        primero = meses_mon[0]
        hay_antes = (not d_base.empty) and ((d_base["_moneda"] == moneda) & (d_base["_mes"] != SIN_FECHA)
                                             & (d_base["_mes"] < primero)).any()
        fila_ini = i_mon[i_mon["mes"] == primero] if not i_mon.empty else i_mon
        if not hay_antes and not fila_ini.empty and abs(float(fila_ini["importe"].iloc[0])) > 0.004:
            imp = float(fila_ini["importe"].iloc[0])
            nuevo = fila_nueva(nuevo, fecha=pd.Period(primero, freq="M").start_time, concepto="SALDO INICIAL",
                               entrada=imp if imp > 0 else 0.0, salida=-imp if imp < 0 else 0.0,
                               moneda=moneda, inicial=True)
    for _, m in (mov.sort_values("fecha", kind="stable").iterrows() if not mov.empty else []):
        nuevo = fila_nueva(nuevo, fecha=m["fecha"], concepto=m["concepto"], entrada=m["entrada"],
                           salida=m["salida"], moneda=m["moneda"], rubro=m["rubro"], quien=m["quien"])

    if usar_inicial_planilla and not ini.empty:
        # Donde el saldo inicial de la planilla no coincide con lo calculado,
        # se registra el de la planilla (como fila SALDO INICIAL del mes).
        for mes in sorted(meses_sel):
            for moneda in MONEDAS:
                i_pl = ini[(ini["mes"] == mes) & (ini["moneda"] == moneda)]
                if i_pl.empty:
                    continue
                d_tmp = de_caja(preparar(nuevo, dolar_por_texto=dolar_por_texto), EFECTIVO)
                ya = (not d_tmp.empty) and bool(((d_tmp["_mes"] == mes) & (d_tmp["_moneda"] == moneda) & d_tmp["_inicial"]).any())
                imp = float(i_pl["importe"].iloc[0])
                if not ya and abs(saldo_inicial(d_tmp, mes, moneda) - imp) > 0.009:
                    nuevo = fila_nueva(nuevo, fecha=pd.Period(mes, freq="M").start_time, concepto="SALDO INICIAL",
                                       entrada=imp if imp > 0 else 0.0, salida=-imp if imp < 0 else 0.0,
                                       moneda=moneda, inicial=True)

    d = de_caja(preparar(nuevo, dolar_por_texto=dolar_por_texto), EFECTIVO)
    control = []
    for mes in meses_sel:
        for moneda in MONEDAS:
            r = resumen_mes(d, mes, moneda)
            i_pl = ini[(ini["mes"] == mes) & (ini["moneda"] == moneda)] if not ini.empty else ini
            s_pl = leido["saldos"]
            s_pl = s_pl[(s_pl["mes"] == mes) & (s_pl["moneda"] == moneda)] if not s_pl.empty else s_pl
            if i_pl.empty and r["movimientos"] == 0:
                continue
            control.append({
                "mes": mes, "moneda": moneda,
                "inicial_planilla": float(i_pl["importe"].iloc[0]) if not i_pl.empty else None,
                "inicial_app": r["inicial"], "entradas": r["entradas"], "salidas": r["salidas"],
                "saldo_planilla": float(s_pl["saldo"].iloc[0]) if not s_pl.empty else None,
                "saldo_app": r["saldo"], "movimientos": r["movimientos"],
            })
    return nuevo, pd.DataFrame(control)


# ---------------------------------------------------------------------------
# Excel con el formato de la planilla
# ---------------------------------------------------------------------------
def excel_caja(d: pd.DataFrame, meses_sel: list[str], titulo: str,
               partes: list[tuple[str, pd.DataFrame]] | None = None) -> bytes:
    """Excel como la planilla. Con ``partes`` hace una hoja por caja interna."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    partes = partes or [(titulo, d)]
    for n_hoja, (titulo_h, d_h) in enumerate(partes):
        ws = wb.active if n_hoja == 0 else wb.create_sheet()
        ws.title = re.sub(r"[\\/*?:\[\]]", "", titulo_h)[:31] or f"Hoja {n_hoja + 1}"
        d = d_h
        azul = PatternFill("solid", fgColor="6D9EEB")
        gris = PatternFill("solid", fgColor="CCCCCC")
        rell = {ALQUILERES: PatternFill("solid", fgColor="D9EAD3"), GASTOS_COMUNES: PatternFill("solid", fgColor="FCE5CD")}
        formato = '"$" #,##0.00'
        ws.append(["", "", "", "", "ALQUILERES"])
        ws.cell(1, 5).fill = rell[ALQUILERES]
        ws.append(["", "", "", "", "CAJA GASTOS COMUNES"])
        ws.cell(2, 5).fill = rell[GASTOS_COMUNES]
        for mes in sorted(meses_sel):
            ws.append([])
            ws.append([nombre_mes(mes).lower()])
            ws.cell(ws.max_row, 1).font = Font(bold=True)
            ws.append([""] * 5)
            for c in ws[ws.max_row][:5]:
                c.fill = azul
            ws.append(["FECHA", "DESCRIPCION", "ENTRADA", "SALIDA", "QUIEN"])
            for c in ws[ws.max_row][:5]:
                c.fill, c.font = gris, Font(bold=True)
            for moneda in MONEDAS:
                r = resumen_mes(d, mes, moneda)
                m_ = _movs(d)
                filas = m_[(m_["_mes"] == mes) & (m_["_moneda"] == moneda) & (~m_["_inicial"])].sort_values(
                    ["_fecha", "_orden"], na_position="last")
                if moneda == "USD":
                    if filas.empty and abs(r["inicial"]) < 0.005:
                        continue
                    ws.append([])
                    ws.append(["CAJA EN DOLARES"])
                    ws.cell(ws.max_row, 1).font = Font(bold=True)
                ws.append([pd.Period(mes, freq="M").start_time.to_pydatetime(), "SALDO INICIAL", r["inicial"], None, ""])
                ws.cell(ws.max_row, 2).font = Font(bold=True)
                ws.cell(ws.max_row, 3).font = Font(bold=True)
                for _, f in filas.iterrows():
                    ws.append([f["_fecha"].to_pydatetime() if pd.notna(f["_fecha"]) else None, f["_concepto"],
                               f["_entrada"] or None, f["_salida"] or None, f["_quien"]])
                    if f["_rubro"] in rell:
                        for c in ws[ws.max_row][:4]:
                            c.fill = rell[f["_rubro"]]
                ws.append([])
                ws.append(["", "TOTAL", r["inicial"] + r["entradas"], r["salidas"], ""])
                for c in ws[ws.max_row][1:4]:
                    c.font = Font(bold=True)
                ws.append(["", "SALDO", r["saldo"], None, ""])
                for c in ws[ws.max_row][1:3]:
                    c.fill, c.font = gris, Font(bold=True)
            for fila in ws.iter_rows(min_row=1, max_row=ws.max_row):
                if isinstance(fila[0].value, datetime):
                    fila[0].number_format = "d/m/yyyy"
                    fila[0].alignment = Alignment(horizontal="right")
                for c in fila[2:4]:
                    if isinstance(c.value, (int, float)):
                        c.number_format = formato if "DOLARES" not in str(ws.cell(c.row, 1).value or "") else formato
        for letra, ancho in zip("ABCDE", (13, 62, 17, 17, 24)):
            ws.column_dimensions[letra].width = ancho
    salida = io.BytesIO()
    wb.save(salida)
    return salida.getvalue()


# ---------------------------------------------------------------------------
# Vista
# ---------------------------------------------------------------------------
SIMBOLO = {"USD": "US$", "ARS": "$"}
COLOR_CAJA = {EFECTIVO: "#8C2853", MERCADO_PAGO: "#009EE3", MEDICACION: "#3E8E5E", EMERGENCIA: "#B7791F"}


def tabla_metas(tabla: str) -> str:
    return f"{tabla}_frascos"


def normalizar_metas(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    if len(x.columns) == 1 and _sin_acentos(x.columns[0]) == "sin datos":
        x = pd.DataFrame()
    for c in COLS_METAS:
        if c not in x.columns:
            x[c] = ""
    x = x[COLS_METAS].astype(object).where(lambda v: pd.notnull(v), "")
    for c in COLS_METAS:
        x[c] = x[c].map(lambda v: _texto(v).strip())
    x["caja"] = x["caja"].map(lambda v: normalizar_cuenta(v) if v else EMERGENCIA)
    x["frasco"] = x["frasco"].map(normalizar_frasco)
    x["moneda"] = [_moneda_meta(m, c) for m, c in zip(x["moneda"], x["caja"])]
    return x[x["frasco"] != ""].drop_duplicates(["caja", "frasco", "moneda"], keep="last").reset_index(drop=True)


def _moneda_meta(valor: Any, caja: str) -> str:
    """Moneda de un frasco cargado a mano. Los del Fondo de emergencia son en dólares si no dice otra cosa."""
    t = _sin_acentos(valor).upper().replace("U$S", "USD").replace("US$", "USD")
    if "USD" in t or "DOLAR" in t:
        return "USD"
    if "ARS" in t or "PESO" in t or t == "$":
        return "ARS"
    return "USD" if caja == EMERGENCIA else "ARS"


# Los frascos del fondo se cargaron primero en pesos; lo que hay que devolver a los inversores es en dólares
# (Ramiro, dic-2026). Sólo se pasan los cargados antes de este cambio y sin plata en pesos.
CORTE_FONDO_USD = "2026-12-03"


def metas_fondo_a_dolares(metas: pd.DataFrame | None, d: pd.DataFrame, tabla: str,
                          caja: str = EMERGENCIA) -> tuple[pd.DataFrame, bool]:
    """Pasa a dólares los frascos del fondo cargados en pesos antes del cambio. → (metas, ¿cambió algo?)."""
    m = normalizar_metas(metas)
    if m.empty:
        return m, False
    con_pesos = set(frascos(d, caja, tabla, moneda="ARS")) if not d.empty else set()
    if not d.empty:
        x = de_caja(d, caja)
        con_pesos |= set(x.loc[(x["_frasco"] != "") & (x["_moneda"] == "ARS"), "_frasco"])
    viejos = (m["caja"] == caja) & (m["moneda"] == "ARS") & (m["actualizado_el"].str[:10] < CORTE_FONDO_USD) \
        & (~m["frasco"].isin(con_pesos))
    if not viejos.any():
        return m, False
    m.loc[viejos, "moneda"] = "USD"
    return m.drop_duplicates(["caja", "frasco", "moneda"], keep="last").reset_index(drop=True), True


def avance_frascos(d: pd.DataFrame, metas: pd.DataFrame | None, tabla: str, caja: str = EMERGENCIA,
                   hasta: pd.Timestamp | None = None, moneda: str = "ARS") -> pd.DataFrame:
    """Cada frasco de la caja: lo acumulado, lo que hay que devolver (cargado a mano), lo que falta y el avance.
    Aparecen los frascos con plata y los cargados aunque todavía estén vacíos."""
    fr = frascos(d, caja, tabla, hasta, moneda)
    m = normalizar_metas(metas)
    m = m[(m["caja"] == caja) & (m["moneda"] == moneda)]
    nombres = list(dict.fromkeys([*m["frasco"], *fr]))
    filas = []
    for f in nombres:
        g = m[m["frasco"] == f]
        meta = (numero(g.iloc[0]["a_devolver"]) or 0.0) if len(g) else 0.0  # frasco sin monto: 0
        hay = float(fr.get(f, 0.0))
        filas.append({"frasco": f, "nota": g.iloc[0]["nota"] if len(g) else "", "a_devolver": round(meta, 2),
                      "acumulado": round(hay, 2), "falta": round(max(meta - hay, 0.0), 2) if meta else 0.0,
                      "avance": round(min(hay / meta, 1.0) * 100, 1) if meta > 0 else None})
    return pd.DataFrame(filas, columns=["frasco", "nota", "a_devolver", "acumulado", "falta", "avance"])


def aplicar_metas(metas: pd.DataFrame | None, editado: pd.DataFrame, *, caja: str, usuario: str, ahora: str,
                  moneda: str | None = "ARS") -> tuple[pd.DataFrame, str]:
    """Frascos cargados a mano (frasco, nota, a devolver) de una caja. → (pestaña completa, error).
    Con ``moneda=None`` cada fila trae su «Moneda» y se reemplazan todos los frascos de la caja."""
    m = normalizar_metas(metas)
    otras = m[~((m["caja"] == caja) & ((m["moneda"] == moneda) if moneda else True))]
    previas = {(r["frasco"], r["moneda"]): r for r in m.to_dict("records")
               if r["caja"] == caja and (moneda is None or r["moneda"] == moneda)}
    filas, vistos = [], set()
    for r in editado.to_dict("records"):
        f = normalizar_frasco(r.get("Frasco"))
        if not f:
            continue
        mon = moneda or _moneda_meta(r.get("Moneda") if isinstance(r.get("Moneda"), str) else "", caja)
        if f.lower() in vistos:
            return m, f"El frasco «{f}» está dos veces."
        vistos.add(f.lower())
        v = r.get("A devolver")
        monto = 0.0 if v is None or (isinstance(v, float) and v != v) else (numero(v) or 0.0)
        if monto < 0:
            return m, f"«{f}»: el monto no puede ser negativo."
        nota = "" if r.get("Nota") is None or (isinstance(r.get("Nota"), float) and r.get("Nota") != r.get("Nota")) \
            else str(r.get("Nota")).strip()
        fila = {"caja": caja, "frasco": f, "a_devolver": f"{monto:.2f}" if monto else "", "moneda": mon,
                "nota": nota, "actualizado_por": usuario, "actualizado_el": ahora}
        p = previas.get((f, mon))
        if p is not None and (p["a_devolver"], p["nota"]) == (fila["a_devolver"], fila["nota"]):
            fila["actualizado_por"], fila["actualizado_el"] = p["actualizado_por"], p["actualizado_el"]
        filas.append(fila)
    return pd.concat([otras, pd.DataFrame(filas, columns=COLS_METAS)], ignore_index=True)[COLS_METAS], ""


def fondo_html(d: pd.DataFrame, metas: pd.DataFrame | None, tabla: str, mes: str, saldo_fondo: float | None = None,
               caja: str = EMERGENCIA) -> str:
    """El fondo: cuánto hay, cuánto está sin asignar y cada frasco con lo acumulado contra lo que hay que devolver.
    Pesos y dólares por separado (nunca sumados); primero los dólares, que es en lo que se devuelve."""
    hasta = _hasta_mes(mes)
    bloques = []
    for moneda in ("USD", "ARS"):
        av = avance_frascos(d, metas, tabla, caja, hasta, moneda)
        if moneda == "ARS" and saldo_fondo is not None:
            saldo = float(saldo_fondo)
        else:
            saldo = resumen_caja(d, mes, moneda, caja)["saldo"] if not d.empty else 0.0
        bloques.append((moneda, av, saldo))
    con_algo = [b for b in bloques if len(b[1]) or abs(b[2]) > 0.004]
    if not con_algo:
        con_algo = [b for b in bloques if b[0] == "ARS"]
    partes = []
    for moneda, av, saldo in con_algo:
        def plata(v: float) -> str:
            return dinero(v, moneda)

        asignado = float(av["acumulado"].sum()) if len(av) else 0.0
        devolver = float(av["a_devolver"].sum()) if len(av) else 0.0
        cab = [f'<div class="cj-fr disp"><span>En el fondo</span><b>{plata(saldo)}</b></div>',
               f'<div class="cj-fr disp"><span>Sin asignar</span><b>{plata(saldo - asignado)}</b></div>']
        if devolver:
            cab.append(f'<div class="cj-fr disp"><span>A devolver</span><b>{plata(devolver)}</b></div>')
            cab.append(f'<div class="cj-fr disp"><span>Falta juntar</span><b>{plata(float(av["falta"].sum()))}</b></div>')
        tarjetas = []
        for r in av.to_dict("records"):
            pct = r["avance"]
            barra = (f'<div class="cj-obj-barra"><i style="width:{pct:.1f}%"></i></div>'
                     f'<div class="cj-obj-pie"><span>{pct:.0f}%</span><span>de {plata(r["a_devolver"])}</span></div>'
                     if pct is not None else "")
            falta = f'<div class="cj-obj-falta">Falta {plata(r["falta"])}</div>' if r["falta"] > 0.004 else (
                '<div class="cj-obj-falta ok">Completo</div>' if pct is not None else "")
            nota = f'<small>{html.escape(r["nota"])}</small>' if r["nota"] else ""
            tarjetas.append(f'<div class="cj-obj"><div class="t">{html.escape(r["frasco"])}{nota}</div>'
                            f'<div class="v">{plata(r["acumulado"])}</div>{barra}{falta}</div>')
        partes.append(f'<div class="cj-frascos">{"".join(cab)}</div>'
                      + (f'<div class="cj-objs">{"".join(tarjetas)}</div>' if tarjetas else ""))
    return "".join(partes)


def _hasta_mes(mes: str) -> pd.Timestamp:
    """Fin del mes elegido (o hoy, si es el mes en curso)."""
    hoy = pd.Timestamp.today().normalize()
    fin = pd.Period(mes, freq="M").end_time.normalize()
    return min(hoy, fin) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)


def frascos_html(d: pd.DataFrame, caja: str, tabla: str, mes: str, saldo_caja: float) -> str:
    fr = frascos(d, caja, tabla, _hasta_mes(mes))
    if not fr:
        return ""
    apartado = sum(fr.values())
    partes = [f'<div class="cj-fr disp"><span>Disponible</span><b>{pesos(saldo_caja - apartado)}</b></div>']
    partes += [f'<div class="cj-fr"><span>Frasco {html.escape(f)}</span><b>{pesos(v)}</b></div>' for f, v in fr.items()]
    return f'<div class="cj-frascos">{"".join(partes)}</div>'


def distribucion_html(d: pd.DataFrame, mes: str, tabla: str, cajas: list[str], titulo: str = "Total",
                      metas: pd.DataFrame | None = None, otro_saldo: float = 0.0) -> str:
    """Cómo se reparte el total entre las cajas internas (y, dentro de cada una, entre disponible y frascos)."""
    tot = resumen_total(d, mes, "ARS", cajas)
    usd = resumen_total(d, mes, "USD", cajas)
    hay_usd = {c for c, r in usd["por_caja"].items()
               if r["movimientos"] or abs(r["saldo"]) > 0.004 or abs(r["inicial"]) > 0.004}
    hasta = _hasta_mes(mes)
    positivo = sum(max(r["saldo"], 0.0) for r in tot["por_caja"].values()) + max(otro_saldo, 0.0) or 1.0
    total_pct = tot["saldo"] + otro_saldo  # con el banco, si va en el mismo cuadro
    barra = "".join(f'<i style="width:{max(r["saldo"], 0.0) / positivo * 100:.2f}%;background:{COLOR_CAJA.get(c, "#999")}" '
                    f'title="{html.escape(c)}"></i>' for c, r in tot["por_caja"].items())
    tarjetas = []
    for c in cajas:
        r = tot["por_caja"][c]
        color = COLOR_CAJA.get(c, "#999")
        pct = (r["saldo"] / total_pct * 100) if abs(total_pct) > 0.004 else 0.0
        lineas = [f'<div><span>Entradas</span><b class="e">{pesos(r["entradas_propias"])}</b></div>',
                  f'<div><span>Salidas</span><b class="s">{pesos(r["salidas_propias"])}</b></div>']
        if r["transf_entrada"] or r["transf_salida"]:
            neto = r["transf_entrada"] - r["transf_salida"]
            lineas.append(f'<div><span>Transferencias</span><b>{"+" if neto >= 0 else "−"}{pesos(abs(neto))}</b></div>')
        fr = frascos(d, c, tabla, hasta)
        if fr:
            apartado = sum(fr.values())
            lineas.append(f'<div class="sep"><span>Disponible</span><b>{pesos(r["saldo"] - apartado)}</b></div>')
            lineas += [f'<div><span>{html.escape(f)}</span><b>{pesos(v)}</b></div>' for f, v in fr.items()]
        if c == EMERGENCIA:
            av = avance_frascos(d, metas, tabla, c, hasta)
            if len(av) and av["a_devolver"].sum() > 0:
                lineas.append(f'<div class="sep"><span>A devolver</span><b>{pesos(float(av["a_devolver"].sum()))}</b></div>')
                lineas.append(f'<div><span>Falta juntar</span><b class="s">{pesos(float(av["falta"].sum()))}</b></div>')
        dolares = ""
        if c in hay_usd:  # la parte en dólares de la caja, aparte (nunca sumada a los pesos)
            u = usd["por_caja"][c]
            dolares = f'<div class="vu">{dinero(u["saldo"], "USD")}</div>'
            lineas.append(f'<div class="sep"><span>Entradas</span><b class="e">{dinero(u["entradas_propias"], "USD")}</b></div>')
            lineas.append(f'<div><span>Salidas</span><b class="s">{dinero(u["salidas_propias"], "USD")}</b></div>')
            fr_u = {f: v for f, v in frascos(d, c, tabla, hasta, "USD").items() if abs(v) > 0.004}
            if fr_u:
                lineas.append(f'<div><span>Disponible</span><b>{dinero(u["saldo"] - sum(fr_u.values()), "USD")}</b></div>')
                lineas += [f'<div><span>{html.escape(f)}</span><b>{dinero(v, "USD")}</b></div>' for f, v in fr_u.items()]
            if c == EMERGENCIA:
                av_u = avance_frascos(d, metas, tabla, c, hasta, "USD")
                if len(av_u) and av_u["a_devolver"].sum() > 0:
                    lineas.append(f'<div class="sep"><span>A devolver</span>'
                                  f'<b>{dinero(float(av_u["a_devolver"].sum()), "USD")}</b></div>')
                    lineas.append(f'<div><span>Falta juntar</span>'
                                  f'<b class="s">{dinero(float(av_u["falta"].sum()), "USD")}</b></div>')
        tarjetas.append(
            f'<div class="cj-caja" style="border-top-color:{color}"><div class="n"><i style="background:{color}"></i>'
            f'{html.escape(c)}<em>{pct:.0f}%</em></div><div class="v">{pesos(r["saldo"])}</div>{dolares}'
            f'<div class="d">{"".join(lineas)}</div></div>')
    total_usd = f' · {dinero(usd["saldo"], "USD")}' if hay_usd else ""
    return (f'<div class="cj-dist"><div class="cj-dist-cab"><b>{html.escape(titulo)} · {pesos(tot["saldo"])}{total_usd}</b>'
            f'<span>{"hasta hoy" if mes >= str(pd.Period(date.today(), freq="M")) else "al cierre de " + nombre_mes(mes).lower()}'
            f'</span></div><div class="cj-barra">{barra}</div><div class="cj-cajas">{"".join(tarjetas)}</div></div>')


_CSS = """
<style>
.cj-dist{border:1px solid #E8E3E6;border-radius:14px;background:#fff;padding:.75rem .9rem .9rem;margin:.2rem 0 .9rem}
.cj-dist-cab{display:flex;justify-content:space-between;align-items:baseline;gap:.6rem;margin-bottom:.45rem}
.cj-dist-cab b{font-size:.95rem;color:#3A1426}.cj-dist-cab span{font-size:.76rem;color:#8A7F85}
.cj-barra{display:flex;height:10px;border-radius:999px;overflow:hidden;background:#F1ECEF;margin-bottom:.7rem}
.cj-barra i{display:block;height:100%}
.cj-cajas{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:.6rem}
.cj-caja{border:1px solid #EEE7EA;border-top:4px solid #999;border-radius:12px;padding:.6rem .75rem;background:#FCFAFB}
.cj-caja .n{display:flex;align-items:center;gap:.4rem;font-size:.76rem;font-weight:700;letter-spacing:.04em;
  text-transform:uppercase;color:#5D5258}
.cj-caja .n i{width:9px;height:9px;border-radius:50%;display:inline-block}
.cj-caja .n em{margin-left:auto;font-style:normal;font-weight:600;color:#8A7F85;letter-spacing:0}
.cj-caja .v{font-size:1.35rem;font-weight:750;color:#1F1A1D;margin:.15rem 0 .35rem;font-variant-numeric:tabular-nums}
.cj-caja .vu{font-size:1rem;font-weight:700;color:#2F6B4F;margin:-.3rem 0 .35rem;font-variant-numeric:tabular-nums}
.cj-caja .d div{display:flex;justify-content:space-between;gap:.5rem;font-size:.8rem;color:#6E6268;padding:.08rem 0}
.cj-caja .d b{font-weight:600;color:#3A3236;font-variant-numeric:tabular-nums}
.cj-caja .d b.e{color:#2F7D4F}.cj-caja .d b.s{color:#A33B4C}
.cj-caja .d .sep{border-top:1px dashed #E2D8DD;margin-top:.25rem;padding-top:.3rem}
.cj-frascos{display:flex;flex-wrap:wrap;gap:.5rem;margin:.1rem 0 .7rem}
.cj-fr{display:flex;flex-direction:column;padding:.45rem .75rem;border-radius:10px;border:1px solid #CDE7F5;
  background:#F3FAFE;min-width:170px}
.cj-fr.disp{border-color:#E8E3E6;background:#fff}
.cj-fr span{font-size:.74rem;color:#5D5258;font-weight:600}.cj-fr b{font-size:1rem;font-variant-numeric:tabular-nums}
.cj-objs{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:.6rem;margin:.1rem 0 .8rem}
.cj-objs .cj-obj{display:block;border:1px solid #EFE0C2;border-top:4px solid #B7791F;border-radius:12px;padding:.6rem .75rem;
  background:#FFFBF3}
.cj-objs .t{font-size:.8rem;font-weight:700;color:#5D5258}.cj-objs .t small{display:block;font-weight:500;color:#8A7F85}
.cj-objs .v{font-size:1.25rem;font-weight:750;color:#1F1A1D;margin:.15rem 0 .35rem;font-variant-numeric:tabular-nums}
.cj-obj-barra{height:8px;border-radius:999px;background:#F1E6D2;overflow:hidden}
.cj-obj-barra i{display:block;height:100%;background:#B7791F}
.cj-obj-pie{display:flex;justify-content:space-between;font-size:.74rem;color:#8A7F85;margin-top:.2rem;
  font-variant-numeric:tabular-nums}
.cj-obj-falta{font-size:.8rem;color:#A33B4C;font-weight:600;margin-top:.2rem}.cj-obj-falta.ok{color:#2F7D4F}
.cj-leyenda{display:flex;flex-wrap:wrap;gap:.5rem;margin:.2rem 0 .7rem}
.cj-rub{display:flex;flex-direction:column;gap:.1rem;padding:.5rem .75rem;border-radius:10px;border:1px solid #E8E3E6;min-width:200px;flex:1;background:#fff}
.cj-rub .t{font-size:.74rem;font-weight:650;letter-spacing:.03em;text-transform:uppercase;color:#5D5258;display:flex;align-items:center;gap:.4rem}
.cj-rub .t i{display:inline-block;width:12px;height:12px;border-radius:3px}
.cj-rub .v{font-size:.84rem;color:#3A3236;font-variant-numeric:tabular-nums}
.cj-tabla{border:1px solid #E8E3E6;border-radius:12px;overflow:hidden;background:#fff;margin-bottom:.9rem}
.cj-titulo{display:flex;justify-content:space-between;align-items:center;gap:.6rem;padding:.6rem .9rem;background:#F7EFF3;border-bottom:1px solid #EADDE4}
.cj-titulo b{font-size:.8rem;letter-spacing:.05em;text-transform:uppercase;color:#5E1A39}
.cj-titulo span{font-size:.78rem;color:#6E6268}
.cj-cols,.cj-row{display:grid;grid-template-columns:86px minmax(0,1fr) 128px 128px 128px 150px;gap:.5rem;align-items:center;padding:.45rem .9rem}
.cj-cols{font-size:.7rem;font-weight:600;color:#8A7F85;text-transform:uppercase;letter-spacing:.04em;padding-top:.4rem;padding-bottom:.25rem}
.cj-row{border-top:1px solid #F1ECEF;font-size:.87rem;border-left:4px solid transparent}
.cj-fecha{color:#5D5258;font-variant-numeric:tabular-nums;white-space:nowrap}
.cj-desc{min-width:0;color:#1F1A1D;overflow-wrap:anywhere}
.cj-desc small{display:block;color:#8A7F85;font-size:.75rem}
.cj-num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.cj-ent{color:#2F7D4F}.cj-sal{color:#A33B4C}.cj-sdo{color:#6E6268;font-size:.82rem}
.cj-quien{color:#5D5258;font-size:.8rem;text-align:right;overflow-wrap:anywhere}
.cj-cols.cj-o,.cj-row.cj-o{grid-template-columns:86px minmax(0,1.25fr) 118px 118px 118px 130px minmax(0,1fr)}
.cj-obs{color:#5D5258;font-size:.8rem;min-width:0;overflow-wrap:anywhere;padding-left:.7rem;border-left:1px solid #EFE7EB;
 align-self:stretch;display:flex;align-items:center}
.cj-cols.cj-o>div:last-child{padding-left:.7rem}
.cj-ini .cj-obs,.cj-tot .cj-obs,.cj-saldo .cj-obs{border-left:0}
.cj-ini{background:#FBF8FA;font-weight:650}
.cj-tot{background:#F3EEF1;font-weight:650;border-top:1px solid #E2D8DD}
.cj-saldo{background:#5E1A39;color:#fff;font-weight:700}
.cj-saldo .cj-num,.cj-saldo .cj-desc{color:#fff}
.cj-meta{display:none}
.cj-aviso{padding:.55rem .8rem;border-radius:10px;background:#FFF6E8;border:1px solid #F1D9AE;color:#7A5A1E;font-size:.84rem;margin:.2rem 0 .7rem}
.cj-usd-vacio{font-size:.84rem;color:#6E6268;padding:.55rem .9rem;border:1px dashed #DDD3D8;border-radius:10px}
@media (max-width: 640px){
 .cj-cols{display:none}
 .cj-row{grid-template-columns:minmax(0,1fr) auto;gap:.1rem .6rem;padding:.5rem .7rem}
 .cj-row .cj-fecha,.cj-row .cj-quien,.cj-row .cj-sdo,.cj-row .cj-col-ent,.cj-row .cj-col-sal,.cj-row .cj-obs{display:none}
 .cj-cols.cj-o,.cj-row.cj-o{grid-template-columns:minmax(0,1fr) auto}
 .cj-row .cj-movil{display:block}
 .cj-meta{display:block;grid-column:1 / -1;font-size:.74rem;color:#8A7F85}
 .cj-saldo .cj-meta,.cj-tot .cj-meta{color:inherit;opacity:.85}
 .cj-titulo{flex-direction:column;align-items:flex-start;gap:.1rem;padding:.55rem .7rem}
}
.cj-movil{display:none}
div[class*="st-key-cjblk_"]{border:1px solid #E8E3E6;border-radius:12px;overflow:hidden;background:#fff;
 gap:0 !important;padding:0 !important;margin-bottom:.9rem}
div[class*="st-key-cjblk_"] div[data-testid="stVerticalBlock"]{gap:0 !important}
div[class*="st-key-cjblk_"] div[data-testid="stElementContainer"],div[class*="st-key-cjblk_"] div[data-testid="stMarkdown"],
div[class*="st-key-cjblk_"] div[data-testid="stMarkdownContainer"],div[class*="st-key-cjblk_"] .stMarkdown{
 margin:0 !important;padding:0 !important}
div[class*="st-key-cjblk_"] div[data-testid="stMarkdownContainer"] p{margin:0}
.cj-pad-rec .cj-titulo,.cj-pad-rec .cj-cols,.cj-pad-rec .cj-row{padding-right:calc(.9rem + 40px)}
.cj-pad-rec.cj-pad-2 .cj-titulo,.cj-pad-rec.cj-pad-2 .cj-cols,.cj-pad-rec.cj-pad-2 .cj-row{padding-right:calc(.9rem + 80px)}
div[class*="st-key-cjrm_"] div[data-testid="stColumn"]:not(:first-child){flex:0 0 40px !important;width:40px !important;
 max-width:40px !important}
div[class*="st-key-cjrm_"]{border-top:1px solid #F1ECEF}
div[class*="st-key-cjrm_"] .cj-row{border-top:0;background:transparent !important}
div[class*="st-key-cjrm_"] div[data-testid="stHorizontalBlock"]{gap:0 !important;flex-wrap:nowrap !important}
div[class*="st-key-cjrm_"] div[data-testid="stColumn"]{min-width:0 !important}
div[class*="st-key-cjrm_"] div[data-testid="stColumn"]:first-child{flex:1 1 auto !important;width:auto !important}
div[class*="st-key-cjrm_"] div[data-testid="stColumn"]:last-child{flex:0 0 40px !important;width:40px !important;
 max-width:40px !important}
div[class*="st-key-cjrec_"],div[class*="st-key-cjobs_"]{display:flex;justify-content:center}
div[class*="st-key-cjrec_"] button,div[class*="st-key-cjobs_"] button{min-height:1.8rem;height:1.8rem;width:1.8rem;padding:0;
 border-radius:7px;color:#8C2853}
div[class*="st-key-cjrec_"] button:hover,div[class*="st-key-cjobs_"] button:hover{background:#F7E9EF;color:#5E1A39}
</style>
"""


def _fila(fecha: str, desc: str, ent: str, sal: str, sdo: str, quien: str, *, clase: str = "",
          estilo: str = "", movil: str = "", meta: str = "", nota: str = "", obs: str | None = None) -> str:
    """Un renglón de la planilla. Con ``obs`` (aunque sea "") lleva la columna Observación a la derecha de Quién."""
    e = html.escape
    nota_html = f"<small>{e(nota)}</small>" if nota and obs is None else ""
    col_obs = f'<div class="cj-obs">{e(obs)}</div>' if obs is not None else ""
    return (f'<div class="cj-row {clase}{" cj-o" if obs is not None else ""}" style="{estilo}">'
            f'<div class="cj-fecha">{e(fecha)}</div><div class="cj-desc">{e(desc)}{nota_html}</div>'
            f'<div class="cj-num cj-ent cj-col-ent">{ent}</div><div class="cj-num cj-sal cj-col-sal">{sal}</div>'
            f'<div class="cj-num cj-sdo">{sdo}</div><div class="cj-quien">{e(quien)}</div>{col_obs}'
            f'<div class="cj-num cj-movil">{movil}</div><div class="cj-meta">{e(meta)}</div></div>')


def planilla_html(d: pd.DataFrame, mes: str, moneda: str = "ARS", *, rubro: str | None = None,
                  buscar: str = "", titulo: str = "", col_quien: str = "Quién", con_obs: bool = False) -> str:
    cab, filas, pie = planilla_partes(d, mes, moneda, rubro=rubro, buscar=buscar, titulo=titulo, col_quien=col_quien,
                                      con_obs=con_obs)
    return '<div class="cj-tabla">' + cab + "".join(f[1] for f in filas) + pie + "</div>"


def planilla_partes(d: pd.DataFrame, mes: str, moneda: str = "ARS", *, rubro: str | None = None,
                    buscar: str = "", titulo: str = "", col_quien: str = "Quién",
                    con_obs: bool = False) -> tuple[str, list[tuple[Any, str, bool, str]], str]:
    """(encabezado, [(índice de la fila, html, ¿lleva recibo?, color de fondo)], pie) de la planilla del mes."""
    r = resumen_mes(d, mes, moneda)
    m_ = _movs(d)
    filas = m_[(m_["_mes"] == mes) & (m_["_moneda"] == moneda) & (~m_["_inicial"])].sort_values(
        ["_fecha", "_orden"], na_position="last")
    filtrado = bool(rubro) or bool(buscar.strip())
    if rubro:
        filas = filas[filas["_rubro"] == rubro]
    if buscar.strip():
        b = _sin_acentos(buscar)
        mascara = [b in _sin_acentos(f"{c} {q} {o}") for c, q, o in zip(filas["_concepto"], filas["_quien"], filas["_obs"])]
        filas = filas[pd.Series(mascara, index=filas.index, dtype=bool)]  # lista vacía ≠ «ninguna columna»
    din = lambda v: dinero(v, moneda)  # noqa: E731
    partes: list[str] = []
    filas_html: list[tuple[Any, str, bool, str]] = []
    if titulo:
        partes.append(f'<div class="cj-titulo"><b>{html.escape(titulo)}</b>'
                      f'<span>{r["movimientos"]} movimientos · saldo {din(r["saldo"])}</span></div>')
    vacia = "" if con_obs else None  # renglones sin observación (saldo inicial, totales): la columna, vacía
    partes.append(f'<div class="cj-cols{" cj-o" if con_obs else ""}"><div>Fecha</div><div>Descripción</div>'
                  '<div style="text-align:right">Entrada</div>'
                  '<div style="text-align:right">Salida</div><div style="text-align:right">Saldo</div>'
                  f'<div style="text-align:right">{html.escape(col_quien)}</div>'
                  + ("<div>Observación</div>" if con_obs else "") + "</div>")
    inicio = pd.Period(mes, freq="M").start_time if mes != SIN_FECHA else None
    corrido = r["inicial"]
    if not filtrado and mes != SIN_FECHA:
        partes.append(_fila(f"{inicio.day}/{inicio.month}/{inicio.year}", "SALDO INICIAL", din(r["inicial"]), "", "", "",
                            clase="cj-ini", movil=din(r["inicial"]), meta=f"{inicio:%d/%m/%Y}", obs=vacia))
    for _, f in filas.iterrows():
        corrido += f["_entrada"] - f["_salida"]
        fecha = f"{f['_fecha'].day}/{f['_fecha'].month}/{f['_fecha'].year}" if pd.notna(f["_fecha"]) else "—"
        estilo = (f"background:{FONDO_RUBRO[f['_rubro']]};border-left-color:{BORDE_RUBRO[f['_rubro']]}"
                  if f["_rubro"] != GENERAL else "")
        movil = (f'<span class="cj-ent">+{din(f["_entrada"])}</span>' if f["_entrada"] else "") + \
                (f'<span class="cj-sal">−{din(f["_salida"])}</span>' if f["_salida"] else "")
        obs_f = observacion_visible(f["_obs"]) if con_obs else None
        meta = " · ".join(x for x in (fecha, f["_quien"], f["_rubro"] if f["_rubro"] != GENERAL else "", obs_f or "")
                          if x)
        filas_html.append((f.name, _fila(fecha, f["_concepto"] or "(sin descripción)",
                                         din(f["_entrada"]) if f["_entrada"] else "",
                                         din(f["_salida"]) if f["_salida"] else "", "" if filtrado else din(corrido),
                                         f["_quien"], estilo=estilo, movil=movil, meta=meta, nota=f["_obs"],
                                         obs=obs_f),
                           bool(f["_entrada"] > 0.004 and not f["_transferencia"]),
                           FONDO_RUBRO[f["_rubro"]] if f["_rubro"] != GENERAL else ""))
    cabecera = "".join(partes)
    partes = []
    if filtrado:
        ent, sal = float(filas["_entrada"].sum()), float(filas["_salida"].sum())
        partes.append(_fila("", f"TOTAL ({len(filas)})", din(ent), din(sal), "", "", clase="cj-tot",
                            movil=din(ent - sal), meta=f"Entradas {din(ent)} · Salidas {din(sal)}", obs=vacia))
    else:
        tot_e = r["inicial"] + r["entradas"]
        partes.append(_fila("", "TOTAL", din(tot_e), din(r["salidas"]), "", "", clase="cj-tot",
                            movil="", meta=f"Entradas {din(tot_e)} · Salidas {din(r['salidas'])}", obs=vacia))
        partes.append(_fila("", "SALDO", din(r["saldo"]), "", "", "", clase="cj-saldo", movil=din(r["saldo"]),
                            obs=vacia))
    return cabecera, filas_html, "".join(partes)


def rubros_html(d: pd.DataFrame, mes: str) -> str:
    pr = por_rubro(d, mes, "ARS")
    partes = ['<div class="cj-leyenda">']
    for rubro in (ALQUILERES, GASTOS_COMUNES, GENERAL):
        x = pr[rubro]
        color = BORDE_RUBRO[rubro] if rubro != GENERAL else "#CFC6CB"
        if rubro == ALQUILERES:
            valor = f"Cobrado {pesos(x['entradas'])}" + (f" · Salidas {pesos(x['salidas'])}" if x["salidas"] else "")
        else:
            valor = f"Entró {pesos(x['entradas'])} · Salió {pesos(x['salidas'])} · Neto {pesos(x['entradas'] - x['salidas'])}"
        partes.append(f'<div class="cj-rub"><div class="t"><i style="background:{color}"></i>{html.escape(rubro)}'
                      f' <span style="font-weight:400;text-transform:none;letter-spacing:0">({x["n"]})</span></div>'
                      f'<div class="v">{valor}</div></div>')
    partes.append("</div>")
    return "".join(partes)


def _dialogo_recibo(d: pd.DataFrame, fila: Any, tabla: str, k: str) -> None:
    """Recibo de pago de una entrada: se revisan los datos y se baja el PDF (original y duplicado)."""
    from vitae.modulos import recibos as rc

    if fila not in d.index:
        return
    r = d.loc[fila]
    try:
        pos = int(fila)  # el índice es el de la pestaña: fila de Sheets = índice + 2
    except (TypeError, ValueError):
        pos = int(list(d.index).index(fila))
    base = rc.datos_recibo(r, tabla=tabla, fila=pos)
    kk = f"{k}rec_{pos}_"

    def cuerpo() -> None:
        st.markdown(f"**{rc.dinero(base['importe'], base['moneda'])}** · recibo N° {base['numero']}")
        c1, c2 = st.columns([1.6, 1])
        de = c1.text_input("Recibimos de", value=base["recibimos_de"], key=f"{kk}de", placeholder="Apellido y nombre")
        doc = c2.text_input("DNI / CUIT (opcional)", key=f"{kk}doc")
        concepto = st.text_input("En concepto de", value=base["concepto"], key=f"{kk}con")
        c3, c4 = st.columns(2)
        forma = c3.text_input("Forma de pago", value=base["forma_pago"], key=f"{kk}forma")
        fecha = c4.date_input("Fecha", value=base["fecha"], format="DD/MM/YYYY", key=f"{kk}fecha")
        obs = st.text_input("Observaciones (opcional)", key=f"{kk}obs")
        datos = {**base, "recibimos_de": de, "documento": doc, "concepto": concepto, "forma_pago": forma,
                 "fecha": fecha or base["fecha"], "observaciones": obs}
        try:
            from vitae.core.config import LOGO_PATH

            logo = LOGO_PATH if LOGO_PATH.exists() else None
        except Exception:
            logo = None
        st.download_button("Descargar recibo (PDF)", data=rc.pdf_recibo(datos, logo),
                           file_name=f"recibo_{base['numero']}.pdf", mime="application/pdf", type="primary",
                           icon=":material/picture_as_pdf:", use_container_width=True, on_click="ignore",
                           key=f"{kk}pdf")

    st.dialog("Recibo de pago", width="medium")(cuerpo)()


def _dialogo_observacion(d: pd.DataFrame, fila: Any, k: str, anotar: Callable[..., Any],
                         con_quien: bool = False, con_rubro: bool = False) -> None:
    """Escribir o cambiar la observación de un movimiento (en los bancos, también «Quién»)."""
    if fila not in d.index:
        return
    r = d.loc[fila]
    kk = f"{k}obs_{fila}_"

    def cuerpo() -> None:
        fecha = f"{r['_fecha']:%d/%m/%Y}" if pd.notna(r["_fecha"]) else "Sin fecha"
        importe = dinero(r["_entrada"] or r["_salida"], r["_moneda"])
        st.markdown(f"**{html.escape(str(r['_concepto'] or '(sin descripción)'))}** · {fecha} · "
                    f"{'+' if r['_entrada'] else '−'}{importe}" + (f" · {html.escape(str(r['_quien']))}" if r["_quien"] else ""))
        rubro = None
        if con_rubro:
            actual = r["_rubro"] if r["_rubro"] in RUBROS else GENERAL
            rubro = st.segmented_control("Rubro", RUBROS, default=actual, key=f"{kk}rubro") or actual
        quien = st.text_input("Quién", value=str(r["_quien"] or ""), key=f"{kk}quien") if con_quien else None
        texto = st.text_area("Observación", value=observacion_visible(r["_obs"]), key=f"{kk}txt", height=110)
        if st.button("Guardar", type="primary", icon=":material/save:", key=f"{kk}ok", use_container_width=True):
            if con_rubro:
                anotar(fila, texto, quien, rubro)
            elif con_quien:
                anotar(fila, texto, quien)
            else:
                anotar(fila, texto)

    st.dialog("Observación del movimiento", width="medium")(cuerpo)()


def mostrar_planilla(d: pd.DataFrame, mes: str, moneda: str = "ARS", *, tabla: str, k: str, clave: str,
                     anotar: Callable[..., Any] | None = None, con_quien: bool = False, con_rubro: bool = False,
                     **opciones: Any) -> None:
    """La planilla del mes; en las cajas, cada entrada lleva un botón para sacar el recibo de pago en PDF. En las
    cajas con observación (``TABLAS_CON_OBSERVACION``) va la columna Observación y, con ``anotar`` (sólo
    administradores), un botón por movimiento para escribirla."""
    con_obs = str(tabla).lower() in TABLAS_CON_OBSERVACION
    opciones["con_obs"] = con_obs
    con_recibo = str(tabla).startswith("caja_")
    if not con_recibo and anotar is None:
        st.markdown(planilla_html(d, mes, moneda, **opciones), unsafe_allow_html=True)
        return
    cab, filas, pie = planilla_partes(d, mes, moneda, **opciones)
    hay_recibo = con_recibo and any(f[2] for f in filas)
    if not hay_recibo and (anotar is None or not filas):
        st.markdown('<div class="cj-tabla">' + cab + "".join(f[1] for f in filas) + pie + "</div>",
                    unsafe_allow_html=True)
        return
    botones = int(hay_recibo) + int(anotar is not None)
    pad = "cj-pad-rec cj-pad-2" if botones == 2 else "cj-pad-rec"
    bloque = re.sub(r"[^A-Za-z0-9_]+", "_", f"{k}{clave}_{moneda}")
    # Encabezado y totales de ancho completo (con lugar a la derecha para la columna de los botones);
    # cada movimiento, una fila con sus botones, pintada entera con el color del rubro.
    colores = "".join(f'div.st-key-cjrm_{bloque}_{i}{{background:{f[3]}}}' for i, f in enumerate(filas) if f[3])
    abrir, anotar_fila = None, None
    with st.container(key=f"cjblk_{bloque}"):
        st.markdown(f'<style>{colores}</style><div class="{pad}">{cab}</div>' if colores
                    else f'<div class="{pad}">{cab}</div>', unsafe_allow_html=True)
        for i, (idx, h, rec, _) in enumerate(filas):
            with st.container(key=f"cjrm_{bloque}_{i}"):
                cols = st.columns([1] + [0.04] * botones, vertical_alignment="center")
                cols[0].markdown(h, unsafe_allow_html=True)
                if hay_recibo and rec and cols[1].button("", icon=":material/receipt_long:", key=f"cjrec_{bloque}_{i}",
                                                         type="tertiary", help="Recibo de pago (PDF)"):
                    abrir = idx
                if anotar is not None and cols[-1].button("", icon=":material/edit_note:", key=f"cjobs_{bloque}_{i}",
                                                          type="tertiary", help="Observación"):
                    anotar_fila = idx
        st.markdown(f'<div class="{pad}">{pie}</div>', unsafe_allow_html=True)
    if abrir is not None:
        _dialogo_recibo(d, abrir, tabla, k)
    if anotar_fila is not None:
        _dialogo_observacion(d, anotar_fila, k, anotar, con_quien=con_quien, con_rubro=con_rubro)


def _editar_frascos_fondo(d: pd.DataFrame, metas: pd.DataFrame | None, tabla: str, k: str, version: int,
                          guardar_metas: Callable[[pd.DataFrame], Any], usuario: str,
                          error: Callable[[str, Exception], None]) -> None:
    """Frascos del fondo cargados a mano: nombre, moneda, nota y cuánto hay que devolver."""
    partes = []
    for mon in ("USD", "ARS"):
        av = avance_frascos(d, metas, tabla, EMERGENCIA, moneda=mon)
        partes.append(pd.DataFrame({"Frasco": av["frasco"].astype(str), "Moneda": SIMBOLO[mon],
                                    "Nota": av["nota"].astype(str),
                                    "A devolver": av["a_devolver"].astype(float).where(av["a_devolver"] > 0)},
                                   columns=["Frasco", "Moneda", "Nota", "A devolver"]))
    base = pd.concat(partes, ignore_index=True)
    with st.expander("Frascos (a quién y cuánto devolver)", icon=":material/savings:", expanded=base.empty):
        ed = st.data_editor(base.astype({"Frasco": object, "Moneda": object, "Nota": object}),
                            key=f"{k}metas_{version}", hide_index=True, num_rows="dynamic", use_container_width=True,
                            column_config={"Frasco": st.column_config.TextColumn("Frasco", required=True),
                                           "Moneda": st.column_config.SelectboxColumn(
                                               "Moneda", options=list(SIMBOLO.values()), default=SIMBOLO["USD"],
                                               required=True),
                                           "Nota": st.column_config.TextColumn("Nota"),
                                           "A devolver": st.column_config.NumberColumn("A devolver", min_value=0.0,
                                                                                       step=1000.0, format="localized")})
        if st.button("Guardar frascos", key=f"{k}metas_ok_{version}", type="primary", icon=":material/save:"):
            from vitae.core import fecha as _fx

            ed = ed.assign(Moneda=ed["Moneda"].map(lambda v: {b: a for a, b in SIMBOLO.items()}.get(v, v)))
            nuevo, err = aplicar_metas(metas, ed, caja=EMERGENCIA, usuario=usuario, ahora=_fx.sello(), moneda=None)
            if err:
                st.error(err)
                return
            try:
                guardar_metas(nuevo)
            except Exception as exc:
                if type(exc).__name__ in {"RerunException", "StopException"}:
                    raise
                error("No se pudieron guardar los frascos.", exc)
                return
            st.session_state[f"{k}rev"] = version + 1
            st.toast("Frascos guardados.", icon=":material/check_circle:")
            st.rerun()


ACCIONES_FONDO = ["Poner plata en el fondo", "Asignar a un frasco", "Devolver a un inversor", "Sacar del fondo"]


def poner_en_fondo(raw: pd.DataFrame, *, fecha: Any, desde: str, importe: float, moneda: str = "ARS",
                   frasco: str = "", observaciones: str = "", caja: str = EMERGENCIA) -> pd.DataFrame:
    """Pasa plata de otra caja interna al fondo y, si se elige, la asigna directo a un frasco."""
    out = transferencia(raw, fecha=fecha, desde=desde, hacia=caja, importe=importe, moneda=moneda,
                        observaciones=observaciones)
    if normalizar_frasco(frasco):
        out = mover_frasco(out, fecha=fecha, caja=caja, frasco=frasco, importe=importe, moneda=moneda,
                           observaciones=observaciones)
    return out


def devolver_desde_frasco(raw: pd.DataFrame, *, fecha: Any, frasco: str, importe: float, moneda: str = "ARS",
                          quien: str = "", observaciones: str = "", caja: str = EMERGENCIA) -> pd.DataFrame:
    """Le devuelve plata a un inversor: sale del fondo y del frasco (salida real de Caja VMR)."""
    frasco = normalizar_frasco(frasco)
    if not frasco:
        raise ValueError("Elegí el frasco.")
    return fila_nueva(raw, fecha=fecha, concepto=f"DEVOLUCIÓN A {frasco.upper()}", salida=importe, moneda=moneda,
                      quien=quien or frasco, medio="Efectivo", observaciones=observaciones, caja=caja, frasco=frasco,
                      categoria="Egreso")


def _acciones_fondo(raw: pd.DataFrame, d: pd.DataFrame, metas: pd.DataFrame | None, tabla: str, cajas: list[str],
                    k: str, version: int, guardar: Callable[..., None]) -> None:
    """Lo que se hace con el Fondo de emergencia, en un solo lugar y en palabras simples."""
    with st.container(border=True):
        accion = st.segmented_control("Qué querés hacer", ACCIONES_FONDO, default=ACCIONES_FONDO[0],
                                      key=f"{k}fondo_accion") or ACCIONES_FONDO[0]
        c1, c2, c3 = st.columns([1, 1, 1])
        m_fondo = normalizar_metas(metas)
        en_usd = abs(saldo_hoy(de_caja(d, EMERGENCIA), "USD")) > 0.004 or (
            (m_fondo["caja"] == EMERGENCIA) & (m_fondo["moneda"] == "USD")).any()
        moneda = c1.segmented_control("Moneda", MONEDAS, default="USD" if en_usd else "ARS",
                                      format_func=lambda m: SIMBOLO[m], key=f"{k}fondo_mon_{version}") or "ARS"
        importe = c2.number_input(f"Importe ({'US$' if moneda == 'USD' else '$'})", min_value=0.0, step=1000.0,
                                  format="%.2f", key=f"{k}fondo_imp_{version}")
        fecha_ = c3.date_input("Fecha", value=date.today(), format="DD/MM/YYYY", key=f"{k}fondo_fecha_{version}")
        av = avance_frascos(d, metas, tabla, EMERGENCIA, moneda=moneda)
        nombres = list(av["frasco"]) if len(av) else []
        fr = frascos(d, EMERGENCIA, tabla, moneda=moneda)
        en_fondo = saldo_hoy(de_caja(d, EMERGENCIA), moneda)
        sin_asignar = round(en_fondo - sum(fr.values()), 2)
        frasco, desde, quien = "", "", ""
        aviso = ""
        if accion == "Poner plata en el fondo":
            otras = [c for c in cajas if c != EMERGENCIA]
            a1, a2 = st.columns(2)
            desde = a1.selectbox("Sale de", otras, key=f"{k}fondo_desde_{version}")
            frasco = a2.selectbox("Para", ["Sin asignar", *nombres], key=f"{k}fondo_para_{version}")
            frasco = "" if frasco == "Sin asignar" else frasco
            disp = saldo_hoy(de_caja(d, desde), moneda) - sum(frascos(d, desde, tabla, moneda=moneda).values())
            if importe > disp + 0.004:
                aviso = f"{desde} tiene {dinero(disp, moneda)} disponible: queda en negativo."
            listo = importe > 0
        elif accion == "Asignar a un frasco":
            if not nombres:
                st.info(f"No hay frascos en {'dólares' if moneda == 'USD' else 'pesos'}: cargalos acá abajo, "
                        "en «Frascos (a quién y cuánto devolver)».")
                return
            frasco = st.selectbox("Frasco", nombres, key=f"{k}fondo_fr_{version}")
            st.caption(f"Sin asignar: {dinero(sin_asignar, moneda)}")
            if importe > sin_asignar + 0.004:
                aviso = f"Sin asignar hay {dinero(sin_asignar, moneda)}."
            listo = importe > 0
        elif accion == "Devolver a un inversor":
            con_plata = [n for n in nombres if fr.get(n, 0) > 0.004] or nombres
            if not con_plata:
                st.info("Todavía no hay frascos.")
                return
            a1, a2 = st.columns(2)
            frasco = a1.selectbox("Frasco", con_plata, key=f"{k}fondo_dev_{version}")
            quien = a2.text_input("Quién recibe", value=frasco, key=f"{k}fondo_quien_{version}_{frasco}")
            if importe > fr.get(frasco, 0.0) + 0.004:
                aviso = f"En el frasco hay {dinero(fr.get(frasco, 0.0), moneda)}."
            listo = importe > 0
        else:  # sacar del fondo (vuelve a otra caja)
            otras = [c for c in cajas if c != EMERGENCIA]
            desde = st.selectbox("Vuelve a", otras, key=f"{k}fondo_vuelve_{version}")
            if importe > sin_asignar + 0.004:
                aviso = f"Sin asignar hay {dinero(sin_asignar, moneda)} (lo de los frascos no se saca)."
            listo = importe > 0
        obs = st.text_input("Detalle (opcional)", key=f"{k}fondo_obs_{version}")
        if aviso:
            st.warning(aviso)
        if st.button(accion, type="primary", disabled=not listo, key=f"{k}fondo_ok_{version}",
                     icon=":material/savings:", use_container_width=es_movil()):
            mes_ir = str(pd.Period(fecha_, freq="M"))
            if accion == "Poner plata en el fondo":
                nuevo = poner_en_fondo(raw, fecha=fecha_, desde=desde, importe=importe, moneda=moneda, frasco=frasco,
                                       observaciones=obs)
                msg = f"{dinero(importe, moneda)} de {desde} al fondo" + (f" · frasco {frasco}" if frasco else "")
            elif accion == "Asignar a un frasco":
                nuevo = mover_frasco(raw, fecha=fecha_, caja=EMERGENCIA, frasco=frasco, importe=importe, moneda=moneda,
                                     observaciones=obs)
                msg = f"{dinero(importe, moneda)} asignados a {frasco}"
            elif accion == "Devolver a un inversor":
                nuevo = devolver_desde_frasco(raw, fecha=fecha_, frasco=frasco, importe=importe, moneda=moneda,
                                              quien=quien, observaciones=obs)
                msg = f"Devueltos {dinero(importe, moneda)} a {quien or frasco}"
            else:
                nuevo = transferencia(raw, fecha=fecha_, desde=EMERGENCIA, hacia=desde, importe=importe, moneda=moneda,
                                      observaciones=obs)
                msg = f"{dinero(importe, moneda)} del fondo a {desde}"
            guardar(nuevo, msg, mes_ir)


def _caja_efectivo(cfg: Any, *, leer: Callable[[str], Any], guardar_tabla: Callable[[str, pd.DataFrame], Any],
                   usuario: str) -> None:
    """Caja Administración (dentro de Caja VMR) / Caja Quirófano (dentro de Caja VM): el mismo módulo de siempre."""
    from vitae.modulos import vmr_conjunto as vc

    logo = None
    try:
        from vitae.core.config import LOGO_PATH

        logo = LOGO_PATH if LOGO_PATH.exists() else None
    except Exception:
        pass
    vc.modulo_efectivo(cfg).render(st, leer=leer, guardar=guardar_tabla, usuario=usuario, logo=logo)


def _total_con_banco(d: pd.DataFrame, raw: pd.DataFrame, *, tabla: str, nombre: str, total_v: str, k: str,
                     leer: Callable[[str], Any], cfg: Any, selector: Callable[..., str] | None = None) -> None:
    """Total de la empresa con una sola caja (Caja VM) y su banco: saldo de todo junto, cómo se reparte, pases para
    confirmar y el análisis de todo junto (ingresos por origen, egresos por destino)."""
    from vitae.modulos import vmr_conjunto as vc

    cajas = cajas_internas(tabla)
    m = vc.leer_banco(leer, cfg)
    pases = vc.vinculadas(raw)
    de = vc.leer_efectivo(leer, cfg)
    lista = sorted(set(meses(d)) - {SIN_FECHA} | ({vc._mes(f) for f in m["fecha"]} if len(m) else set())
                   | {str(pd.Period(date.today(), freq="M"))}, reverse=True)
    mes = st.selectbox("Mes", lista, key=f"{k}tot_mes", format_func=nombre_mes)
    r = vc.total_vmr(d, m, mes, cajas, pases, de, cfg)
    tarjetas_kpi([
        ("Saldo inicial", pesos(r["inicial"]), f"1/{int(mes[5:])}/{mes[:4]}", "#8A7F85"),
        ("Entradas", pesos(r["entradas"]), nombre_mes(mes), "#2F7D4F"),
        ("Salidas", pesos(r["salidas"]), f"{r['movimientos']} movimientos", "#A33B4C"),
        ("Saldo", pesos(r["saldo"]), f"{nombre} + {cfg.nombre_efectivo} + {cfg.banco}" if r["efectivo"]["hay"]
         else f"{nombre} + {cfg.banco}", "#8C2853"),
    ])
    try:
        pend = len(vc.candidatos(m, raw, leer(cfg.tabla_pases)))
    except Exception:
        pend = 0
    dist = distribucion_html(d, mes, tabla, cajas, total_v, None,
                             otro_saldo=r["banco"]["saldo"] + r["efectivo"]["saldo"])
    dist = dist.replace(f"</i>{EFECTIVO}<em>", f"</i>{html.escape(nombre)}<em>")  # una sola caja: se llama como el módulo
    st.markdown(vc.con_banco_html(dist, r["banco"], r["cajas"]["saldo"], pend, total_v, cfg, r["efectivo"],
                                  vc.resumen_efectivo(de, mes, "USD", cfg)), unsafe_allow_html=True)
    if pend:
        st.markdown(f'<div class="cj-aviso">{pend} movimiento(s) del banco pueden ser pases con {nombre}: '
                    f'confirmalos en {cfg.banco} → «Pases con la caja».</div>', unsafe_allow_html=True)
    if not len(m):
        st.markdown(f'<div class="cj-aviso">Todavía no se importó el extracto del {cfg.banco}: importalo en '
                    f'{cfg.banco} → «Importar».</div>', unsafe_allow_html=True)
    with st.expander(f"Análisis {cfg.empresa}", icon=":material/insights:"):
        vc.render_analisis(st, leer=leer, d=d, cajas=cajas, k=f"{k}tot_", raw_caja=raw, cfg=cfg)


def render_caja(
    raw_original: pd.DataFrame | None,
    *,
    tabla: str,
    nombre: str,
    guardar: Callable[[pd.DataFrame], Any],
    selector: Callable[..., str] | None = None,
    mostrar_error: Callable[[str, Exception], None] | None = None,
    metas: pd.DataFrame | None = None,
    guardar_metas: Callable[[pd.DataFrame], Any] | None = None,
    usuario: str = "",
    leer: Callable[[str], Any] | None = None,
    guardar_tabla: Callable[[str, pd.DataFrame], Any] | None = None,
    es_admin: bool = False,
) -> None:
    raw = raw_original.copy() if isinstance(raw_original, pd.DataFrame) else pd.DataFrame()
    dolar_txt = tabla == "caja_vmr"
    d = preparar(raw, dolar_por_texto=dolar_txt)
    rubros_t = rubros_de(tabla)
    con_rubros = len(rubros_t) > 1
    if not con_rubros and not d.empty:
        d["_rubro"] = GENERAL  # en VMR no hay alquileres ni gastos comunes: nada se pinta ni se separa por rubro
    k = f"cj_{tabla}_"
    rev_key = f"{k}rev"
    if tabla == "caja_vmr" and metas is not None:
        metas_usd, cambio = metas_fondo_a_dolares(metas, d, tabla)
        if cambio:  # una sola vez: los frascos de los inversores pasan a dólares
            metas = metas_usd
            if guardar_metas is not None:
                try:
                    guardar_metas(metas_usd)
                except Exception as exc:
                    if type(exc).__name__ in {"RerunException", "StopException"}:
                        raise

    def rev() -> int:
        return int(st.session_state.get(rev_key, 0))

    def _error(msg: str, exc: Exception) -> None:
        (mostrar_error or (lambda m, e: st.error(f"{m} {e}")))(msg, exc)

    def _guardar(nuevo: pd.DataFrame, aviso: str, mes_ir: str | None = None) -> None:
        try:
            guardar(nuevo)
        except Exception as exc:
            _error("No se pudieron guardar los cambios en Google Sheets.", exc)
            return
        st.session_state[rev_key] = rev() + 1
        if mes_ir:
            st.session_state[f"{k}mes_pendiente"] = mes_ir
        st.toast(aviso, icon=":material/check_circle:")
        st.rerun()

    st.markdown(_CSS, unsafe_allow_html=True)
    et = etiquetas(tabla)

    cajas = cajas_internas(tabla)
    multi = len(cajas) > 1
    # Caja VMR con el Banco Macro adentro (sólo administradores): pestaña del banco y total de todo VMR
    con_banco = tabla == "caja_vmr" and multi and es_admin and leer is not None and guardar_tabla is not None
    from vitae.modulos import vmr_conjunto as vc

    total_v = "Total " + nombre.replace("Caja ", "")
    vista = total_v
    if multi:
        opciones_v = [total_v, *cajas] + ([vc.VMR.nombre_efectivo, vc.BANCO] if con_banco else [])
        if st.session_state.get(f"{k}vista") not in opciones_v + [None]:
            st.session_state[f"{k}vista"] = total_v
        vista = st.segmented_control("Caja interna", opciones_v, default=total_v, key=f"{k}vista",
                                     label_visibility="collapsed") or total_v
    if con_banco and vista == vc.BANCO:
        from vitae.modulos import banco_macro_pantalla as bmp

        bmp.render(st, leer=leer, guardar=guardar_tabla, usuario=usuario)
        return
    if con_banco and vista == vc.VMR.nombre_efectivo:
        _caja_efectivo(vc.VMR, leer=leer, guardar_tabla=guardar_tabla, usuario=usuario)
        return
    # Caja VM con el Banco Galicia VM adentro (sólo administradores, dic-2026): Total VM / Caja VM / Banco Galicia
    if tabla in vc.CONJUNTOS and not multi and es_admin and leer is not None and guardar_tabla is not None:
        cfg = vc.conjunto(tabla)
        opciones_vm = [total_v, nombre, cfg.nombre_efectivo, cfg.banco]
        if st.session_state.get(f"{k}cuenta_vm") not in opciones_vm + [None]:
            st.session_state[f"{k}cuenta_vm"] = total_v
        cuenta_vm = st.segmented_control("Cuenta", opciones_vm, default=total_v, key=f"{k}cuenta_vm",
                                         label_visibility="collapsed") or total_v
        if cuenta_vm == cfg.banco:
            from vitae.modulos import banco_galicia as bg
            from vitae.modulos import banco_macro_pantalla as bmp

            bmp.render(st, leer=leer, guardar=guardar_tabla, usuario=usuario, cuenta=bg.GALICIA)
            return
        if cuenta_vm == cfg.nombre_efectivo:
            _caja_efectivo(cfg, leer=leer, guardar_tabla=guardar_tabla, usuario=usuario)
            return
        if cuenta_vm == total_v:
            _total_con_banco(d, raw, tabla=tabla, nombre=nombre, total_v=total_v, k=k, leer=leer, cfg=cfg,
                             selector=selector)
            return
    es_total = multi and vista == total_v
    m_banco = vc.leer_banco(leer) if (con_banco and es_total) else None
    pases_b = vc.vinculadas(raw) if m_banco is not None else set()
    d_ef = vc.leer_efectivo(leer, vc.VMR) if m_banco is not None else None
    dv = d if (not multi or es_total) else de_caja(d, vista)

    lista = meses(d)
    hoy_mes = str(pd.Period(date.today(), freq="M"))
    opciones = sorted(set(lista) - {SIN_FECHA} | {hoy_mes}, reverse=True) + ([SIN_FECHA] if SIN_FECHA in lista else [])
    clave_mes = f"{k}mes"
    pendiente = st.session_state.pop(f"{k}mes_pendiente", None)
    if pendiente in opciones:
        st.session_state[clave_mes] = pendiente
    if st.session_state.get(clave_mes) not in opciones:
        # Siempre arranca en el mes actual (aunque todavía no tenga movimientos:
        # muestra el saldo que viene del mes anterior).
        st.session_state[clave_mes] = hoy_mes

    c_mes, c_xls = st.columns([1.2, 1])
    with c_mes:
        mes = st.selectbox("Mes", opciones, key=clave_mes,
                           format_func=lambda m: nombre_mes(m) if m != SIN_FECHA else "Sin fecha (revisar)")
    with c_xls:
        if not d.empty and mes != SIN_FECHA:
            partes_x = [(c, de_caja(d, c)) for c in cajas] if es_total else [(vista if multi else nombre, dv)]
            st.download_button("Descargar Excel del mes", data=excel_caja(dv, [mes], nombre, partes_x),
                               file_name=f"{tabla}_{mes}.xlsx", key=f"{k}xls_{mes}",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               icon=":material/download:", use_container_width=True)

    sf = int((d["_mes"] == SIN_FECHA).sum()) if not d.empty else 0

    def _resumen(moneda: str) -> dict[str, Any]:
        if es_total and m_banco is not None and moneda == "ARS":
            return vc.total_vmr(d, m_banco, mes, cajas, pases_b, d_ef, vc.VMR)  # cajas + Caja Administración + banco
        if es_total:
            return resumen_total(d, mes, moneda, cajas)
        if multi:
            rc = resumen_caja(d, mes, moneda, vista)
            return rc
        return resumen_mes(d, mes, moneda)

    if mes != SIN_FECHA:
        r = _resumen("ARS")

        def _hay(x: dict[str, Any]) -> bool:
            return bool(x["movimientos"]) or any(abs(x[c]) > 0.004 for c in ("inicial", "entradas", "salidas", "saldo"))

        # En una caja interna, la parte en dólares también arriba (aparte, nunca sumada a los pesos)
        ru_k = _resumen("USD") if (multi and not es_total) else None
        con_usd = ru_k is not None and _hay(ru_k)
        for mon_k, x in ([("ARS", r)] if (_hay(r) or not con_usd) else []) + ([("USD", ru_k)] if con_usd else []):
            tarjetas_kpi([
                ("Saldo inicial", dinero(x["inicial"], mon_k), f"1/{int(mes[5:])}/{mes[:4]}", "#8A7F85"),
                ("Entradas", dinero(x["entradas"], mon_k), nombre_mes(mes), "#2F7D4F"),
                ("Salidas", dinero(x["salidas"], mon_k), f"{x['movimientos']} movimientos", "#A33B4C"),
                ("Saldo", dinero(x["saldo"], mon_k), "Al cierre del mes" if mes < hoy_mes else "Como la planilla del mes",
                 "#8C2853"),
            ])
        if mes == hoy_mes:
            # Movimientos ya cargados con fecha posterior a hoy (sueldos, gastos de fin de mes…).
            hoy_fin = pd.Timestamp.today().normalize() + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
            futuros = _movs(dv)
            futuros = futuros[(futuros["_mes"] == mes) & (futuros["_moneda"] == "ARS") & (futuros["_fecha"] > hoy_fin)
                              & (~futuros["_inicial"])] if not futuros.empty else futuros
            if len(futuros):
                a_hoy = r["saldo"] - float(futuros["_entrada"].sum() - futuros["_salida"].sum())
                st.caption(f":material/event_upcoming: {len(futuros)} movimiento(s) con fecha posterior a hoy. "
                           f"Sin ellos, el saldo a hoy es {pesos(a_hoy)}.")
        if multi and not es_total and (r.get("transf_entrada") or r.get("transf_salida")):
            st.caption(f":material/swap_horiz: Las entradas y salidas incluyen transferencias con otras cajas: "
                       f"entró {pesos(r['transf_entrada'])} · salió {pesos(r['transf_salida'])}.")
        for c_ in (cajas if es_total else [vista if multi else None]):
            lb = libro(de_caja(d, c_) if c_ else d, "ARS")
            dif = lb[(lb["mes"] == mes) & (lb["diferencia"].abs() > 0.009)]
            if not dif.empty:
                x = dif.iloc[0]
                quien_c = f" de {c_}" if (multi and c_) else ""
                st.markdown(f'<div class="cj-aviso">El saldo inicial{quien_c} cargado este mes ({pesos(x["inicial_cargado"])}) '
                            f'no coincide con el cierre del mes anterior ({pesos(x["inicial_calculado"])}): diferencia '
                            f'{pesos(x["diferencia"])}.</div>', unsafe_allow_html=True)
        if es_total and m_banco is not None:
            try:
                pend = len(vc.candidatos(m_banco, raw, leer(vc.TABLA_PASES)))
            except Exception:
                pend = 0
            st.markdown(vc.con_banco_html(distribucion_html(d, mes, tabla, cajas, total_v, metas,
                                                            otro_saldo=r["banco"]["saldo"] + r["efectivo"]["saldo"]),
                                          r["banco"], r["cajas"]["saldo"], pend, total_v, vc.VMR, r["efectivo"],
                                          vc.resumen_efectivo(d_ef, mes, "USD", vc.VMR)), unsafe_allow_html=True)
            if pend:
                st.markdown(f'<div class="cj-aviso">{pend} movimiento(s) del banco pueden ser pases con una caja: '
                            f'confirmalos en {vc.BANCO} → «Pases con las cajas».</div>', unsafe_allow_html=True)
        elif es_total:
            st.markdown(distribucion_html(d, mes, tabla, cajas, total_v, metas), unsafe_allow_html=True)
        elif multi and vista == EMERGENCIA:
            st.markdown(fondo_html(d, metas, tabla, mes, r["saldo"]), unsafe_allow_html=True)
            _acciones_fondo(raw, d, metas, tabla, cajas, k, rev(), _guardar)
            if guardar_metas is not None:
                _editar_frascos_fondo(d, metas, tabla, k, rev(), guardar_metas, usuario, _error)
        elif multi:
            st.markdown(frascos_html(d, vista, tabla, mes, r["saldo"]), unsafe_allow_html=True)
    if sf:
        st.markdown(f'<div class="cj-aviso">{sf} movimiento(s) sin fecha válida. Elegí «Sin fecha (revisar)» en el mes '
                    'y corregilos en Editar.</div>', unsafe_allow_html=True)

    clave_sec = f"{k}seccion"
    # Caja VMR → Efectivo: análisis del efectivo de medicación (sólo administradores; sólo lee)
    con_med = tabla == "caja_vmr" and multi and vista == EFECTIVO and es_admin and leer is not None
    con_vmr = es_total and m_banco is not None
    secciones = (SECCIONES[:1] + ([SECCION_MEDICACION] if con_med else []) + ([SECCION_VMR] if con_vmr else [])
                 + SECCIONES[1:])
    for clave_ in (clave_sec, f"{clave_sec}__movil"):  # al cambiar de caja interna, la sección tiene que existir
        if clave_ in st.session_state and st.session_state[clave_] not in secciones:
            st.session_state[clave_] = secciones[0]
    if selector:
        seccion = selector("Sección", secciones, key=clave_sec)
    else:
        seccion = st.segmented_control("Sección", secciones, default=secciones[0], key=clave_sec,
                                       label_visibility="collapsed") or secciones[0]
    if seccion == SECCION_MEDICACION and con_med:
        from vitae.modulos import medicacion_analisis as ma

        ma.render(st, leer=leer, guardar_tabla=guardar_tabla, usuario=usuario, k=k)
        return
    if seccion == SECCION_VMR and con_vmr:
        vc.render_analisis(st, leer=leer, d=d, cajas=cajas, k=k, raw_caja=raw)
        return

    # ---- Planilla ----------------------------------------------------------
    if seccion == "Planilla":
        if d.empty:
            st.info("Todavía no hay movimientos. Cargá el saldo inicial y los movimientos en «Cargar movimiento», "
                    "o traé la planilla en «Importar».")
            return
        if es_total and mes != SIN_FECHA:
            # Una planilla por caja interna, cada una con su saldo corrido.
            buscar_t = st.text_input("Buscar", key=f"{k}buscar_total", placeholder=et["buscar"])
            for c_ in cajas:
                dc = de_caja(d, c_)
                rc = resumen_mes(dc, mes, "ARS")
                if dc.empty or (rc["movimientos"] == 0 and abs(rc["inicial"]) < 0.005):
                    st.markdown(f'<div class="cj-usd-vacio"><b>{html.escape(c_)}</b> · sin movimientos este mes · '
                                f'saldo {pesos(rc["saldo"])}</div>', unsafe_allow_html=True)
                    continue
                mostrar_planilla(dc, mes, "ARS", tabla=tabla, k=k, clave=f"tot_{c_}", buscar=buscar_t, titulo=c_,
                                 col_quien=et["quien"])
                ru_c = resumen_mes(dc, mes, "USD")
                if ru_c["movimientos"] or abs(ru_c["inicial"]) > 0.004:
                    mostrar_planilla(dc, mes, "USD", tabla=tabla, k=k, clave=f"tot_{c_}", buscar=buscar_t,
                                     titulo=f"{c_} · dólares", col_quien=et["quien"])
            if m_banco is not None:  # el banco, como una caja más (sólo lo del extracto)
                try:
                    from vitae.modulos import banco_macro as bm

                    rb = leer(vc.TABLA_BANCO)
                    db = preparar(rb[bm.es_extracto(rb)]) if isinstance(rb, pd.DataFrame) and len(rb) else pd.DataFrame()
                except Exception:
                    db = pd.DataFrame()
                if db.empty or resumen_mes(db, mes, "ARS")["movimientos"] == 0:
                    st.markdown(f'<div class="cj-usd-vacio"><b>{vc.BANCO}</b> · sin movimientos este mes · saldo '
                                f'{pesos(r["banco"]["saldo"]) if mes != SIN_FECHA else ""}</div>', unsafe_allow_html=True)
                else:
                    mostrar_planilla(db, mes, "ARS", tabla=vc.TABLA_BANCO, k=k, clave="tot_banco", buscar=buscar_t,
                                     titulo=vc.BANCO, col_quien=et["quien"])
            return
        d_full = d
        d = dv  # desde acá, la planilla de la caja interna elegida
        if mes == SIN_FECHA:
            st.info("Estos movimientos no tienen una fecha válida. Corregilos en «Editar».")
        elif con_rubros and (not multi or vista == EFECTIVO):
            st.markdown(rubros_html(d, mes), unsafe_allow_html=True)
        if con_rubros:
            f1, f2 = st.columns([1.4, 1])
            with f1:
                rubro = st.pills("Rubro", ["Todos"] + rubros_t, default="Todos", key=f"{k}rubro") or "Todos"
            with f2:
                buscar = st.text_input("Buscar", key=f"{k}buscar", placeholder=et["buscar"])
        else:
            rubro = "Todos"
            buscar = st.text_input("Buscar", key=f"{k}buscar", placeholder=et["buscar"])
        anotar = None
        if tabla in TABLAS_CON_OBSERVACION and es_admin:  # observación de cada movimiento: sólo administradores

            def anotar(fila: Any, texto: str) -> None:
                try:
                    nuevo = poner_observacion(raw, fila, texto)
                except ValueError as exc:
                    st.error(str(exc))
                    return
                _guardar(nuevo, "Observación guardada.", mes)

        mostrar_planilla(d, mes, "ARS", tabla=tabla, k=k, clave=f"v_{vista}", rubro=None if rubro == "Todos" else rubro,
                         buscar=buscar, titulo=f"{vista} · pesos" if multi else et["pesos"], col_quien=et["quien"],
                         anotar=anotar)
        lb_usd = libro(d, "USD")
        ru = resumen_mes(d, mes, "USD")
        if ru["movimientos"] or abs(ru["inicial"]) > 0.004:
            mostrar_planilla(d, mes, "USD", tabla=tabla, k=k, clave=f"v_{vista}",
                             rubro=None if rubro == "Todos" else rubro, buscar=buscar,
                             titulo=f"{vista} · dólares" if multi else et["dolares"], col_quien=et["quien"],
                             anotar=anotar)
        elif mes != SIN_FECHA:
            ultimo = dinero(lb_usd["saldo"].iloc[-1], "USD") if not lb_usd.empty else "US$ 0,00"
            st.markdown(f'<div class="cj-usd-vacio"><b>{et["dolares"]}</b> · sin movimientos este mes · saldo {ultimo}</div>',
                        unsafe_allow_html=True)
        if multi:
            mov_fr = d_full[(d_full["_cuenta"] == vista) & d_full["_es_frasco"] & (d_full["_mes"] == mes)]
            if len(mov_fr):
                with st.expander(f"Movimientos de frascos ({len(mov_fr)})", icon=":material/savings:"):
                    st.dataframe(pd.DataFrame({
                        "Fecha": mov_fr["_fecha"].dt.strftime("%d/%m/%Y"), "Frasco": mov_fr["_frasco"],
                        "Apartado": mov_fr["_entrada"].where(mov_fr["_entrada"] > 0), "Devuelto": mov_fr["_salida"].where(mov_fr["_salida"] > 0),
                        "Detalle": mov_fr["_obs"]}), hide_index=True, use_container_width=True,
                        column_config={c: st.column_config.NumberColumn(c, format="localized") for c in ("Apartado", "Devuelto")})
        return

    # ---- Cargar movimiento -------------------------------------------------
    if seccion == "Cargar movimiento":
        frec = frecuentes(d)
        clave_modelo = f"{k}modelo"
        claves = {c: f"{k}alta_{c}_{rev()}" for c in ("tipo", "moneda", "desc", "imp", "rubro", "quien", "fecha",
                                                      "medio", "obs", "caja", "frasco")}

        def usar_modelo() -> None:
            sel = st.session_state.get(clave_modelo)
            f = next((x for x in frec if x["concepto"] == sel), None)
            if not f:
                return
            st.session_state[claves["tipo"]] = f["tipo"]
            st.session_state[claves["moneda"]] = f["moneda"]
            st.session_state[claves["desc"]] = f["concepto"]
            st.session_state[claves["rubro"]] = f["rubro"]
            st.session_state[claves["quien"]] = f["quien"]
            st.session_state[claves["imp"]] = float(f["importe"])

        if frec:
            st.selectbox("Partir de un movimiento frecuente (opcional)", [None] + [f["concepto"] for f in frec],
                         format_func=lambda c: "—" if c is None else
                         next(f"{c} · {x['tipo'].lower()} · {x['veces']} veces" for x in frec if x["concepto"] == c),
                         key=clave_modelo, on_change=usar_modelo)
        a1, a2 = st.columns(2)
        with a1:
            tipos = ["Entrada", "Salida", "Saldo inicial"] + (["Transferencia", "Frasco"] if multi else [])
            tipo = st.segmented_control("Tipo", tipos, default="Entrada", key=claves["tipo"]) or "Entrada"
        with a2:
            moneda = st.segmented_control("Moneda", MONEDAS, default="ARS", key=claves["moneda"]) or "ARS"
        caja_sel, frasco_sel = EFECTIVO, ""
        hoy_d = date.today()
        if multi and tipo == "Transferencia":
            st.caption("Pase de plata entre cajas internas: sale de una y entra en la otra. No cuenta como entrada ni "
                       "salida del total.")
            t1, t2 = st.columns(2)
            with t1:
                desde = st.selectbox("Desde", cajas, index=cajas.index(vista) if vista in cajas else 0, key=f"{k}tr_desde_{rev()}")
            with t2:
                hacia = st.selectbox("Hacia", [c for c in cajas if c != desde], key=f"{k}tr_hacia_{rev()}")
            t3, t4 = st.columns(2)
            with t3:
                fecha_t = st.date_input("Fecha", value=hoy_d, format="DD/MM/YYYY", key=f"{k}tr_fecha_{rev()}")
            with t4:
                imp_t = st.number_input(f"Importe ({'US$' if moneda == 'USD' else '$'})", min_value=0.0, step=1000.0,
                                        format="%.2f", key=f"{k}tr_imp_{rev()}")
            obs_t = st.text_input("Detalle (opcional)", key=f"{k}tr_obs_{rev()}")
            sd = saldo_hoy(de_caja(d, desde), moneda)
            if imp_t > sd + 0.004:
                st.warning(f"{desde} tiene {dinero(sd, moneda)}: con esta transferencia queda en negativo.")
            if st.button("Guardar transferencia", type="primary", disabled=imp_t <= 0, key=f"{k}tr_ok",
                         icon=":material/swap_horiz:", use_container_width=es_movil()):
                nuevo = transferencia(raw, fecha=fecha_t, desde=desde, hacia=hacia, importe=imp_t, moneda=moneda,
                                      observaciones=obs_t)
                _guardar(nuevo, f"Transferencia de {dinero(imp_t, moneda)}: {desde} → {hacia}",
                         str(pd.Period(fecha_t, freq="M")))
            return
        if multi and tipo == "Frasco":
            st.caption("Los frascos apartan plata dentro de una caja sin que salga: el saldo de la caja y el total no "
                       "cambian, sólo cuánto queda disponible.")
            f1_, f2_ = st.columns(2)
            with f1_:
                caja_f = st.selectbox("Caja", cajas, index=cajas.index(vista) if vista in cajas else
                                      (cajas.index(MERCADO_PAGO) if MERCADO_PAGO in cajas else 0), key=f"{k}fr_caja_{rev()}")
            existentes = list(frascos(d, caja_f, tabla))
            for mon_f in MONEDAS:
                existentes += [f for f in [*frascos(d, caja_f, tabla, moneda=mon_f),
                                           *avance_frascos(d, metas, tabla, caja_f, moneda=mon_f)["frasco"]]
                               if f not in existentes]
            with f2_:
                elegido = st.selectbox("Frasco", [*existentes, "➕ Frasco nuevo"], key=f"{k}fr_nombre_{rev()}")
            nombre_f = elegido
            if elegido == "➕ Frasco nuevo":
                nombre_f = st.text_input("Nombre del frasco nuevo", key=f"{k}fr_nuevo_{rev()}", placeholder="Ej.: Aguinaldos")
            f3_, f4_, f5_ = st.columns([1.2, 1, 1])
            with f3_:
                accion_f = st.segmented_control("Movimiento", ["Apartar", "Devolver al disponible"], default="Apartar",
                                                key=f"{k}fr_accion_{rev()}") or "Apartar"
            with f4_:
                imp_f = st.number_input(f"Importe ({'US$' if moneda == 'USD' else '$'})", min_value=0.0, step=1000.0,
                                        format="%.2f", key=f"{k}fr_imp_{rev()}")
            with f5_:
                fecha_f = st.date_input("Fecha", value=hoy_d, format="DD/MM/YYYY", key=f"{k}fr_fecha_{rev()}")
            obs_f = st.text_input("Detalle (opcional)", key=f"{k}fr_obs_{rev()}")
            saldo_c = saldo_hoy(de_caja(d, caja_f), moneda)
            fr_act = frascos(d, caja_f, tabla, moneda=moneda)
            disp = saldo_c - sum(fr_act.values())
            en_frasco = fr_act.get(normalizar_frasco(nombre_f), 0.0)
            st.caption(f"{caja_f}: saldo {dinero(saldo_c, moneda)} · disponible {dinero(disp, moneda)}"
                       + (f" · en el frasco {dinero(en_frasco, moneda)}" if nombre_f and nombre_f in fr_act else ""))
            apartar = accion_f == "Apartar"
            if apartar and imp_f > disp + 0.004:
                st.warning("Es más de lo que hay disponible en esa caja.")
            if not apartar and imp_f > en_frasco + 0.004:
                st.warning("Es más de lo que hay en el frasco.")
            if st.button("Guardar", type="primary", disabled=imp_f <= 0 or not normalizar_frasco(nombre_f),
                         key=f"{k}fr_ok", icon=":material/savings:", use_container_width=es_movil()):
                nuevo = mover_frasco(raw, fecha=fecha_f, caja=caja_f, frasco=nombre_f, importe=imp_f, apartar=apartar,
                                     moneda=moneda, observaciones=obs_f)
                _guardar(nuevo, f"{'Apartado' if apartar else 'Devuelto'} {dinero(imp_f, moneda)} "
                                f"{'a' if apartar else 'de'} frasco {normalizar_frasco(nombre_f)}",
                         str(pd.Period(fecha_f, freq="M")))
            return
        if multi:
            c_a, c_b = st.columns([1.4, 1])
            with c_a:
                caja_sel = st.segmented_control("Caja", cajas, default=vista if vista in cajas else EFECTIVO,
                                                key=claves["caja"]) or EFECTIVO
            fr_caja = frascos(d, caja_sel, tabla) if tipo in ("Entrada", "Salida") else {}
            if fr_caja:
                with c_b:
                    op = st.selectbox("¿De un frasco?", ["No (disponible)", *fr_caja], key=claves["frasco"],
                                      help="Si el gasto se paga con plata apartada en un frasco, elegilo: baja la caja y "
                                           "el frasco.")
                    frasco_sel = "" if op.startswith("No") else op
        b1, b2 = st.columns([1, 1.4])
        with b1:
            hoy = date.today()
            defecto = hoy if mes in (SIN_FECHA, hoy_mes) else pd.Period(mes, freq="M").start_time.date()
            if tipo == "Saldo inicial":
                defecto = (pd.Period(mes, freq="M").start_time.date() if mes != SIN_FECHA else hoy.replace(day=1))
            fecha = st.date_input("Fecha", value=defecto, format="DD/MM/YYYY", key=claves["fecha"] + tipo)
        with b2:
            importe = st.number_input(f"Importe ({'US$' if moneda == 'USD' else '$'})", min_value=0.0, step=1000.0,
                                      format="%.2f", key=claves["imp"])
        desc = st.text_input("Descripción", key=claves["desc"], disabled=tipo == "Saldo inicial",
                             placeholder="Ej.: ALQUILER DE CONSULTORIO" if tipo != "Saldo inicial" else "SALDO INICIAL")
        if tipo != "Saldo inicial":
            if con_rubros:
                c1, c2 = st.columns([1.4, 1])
                with c1:
                    rubro = st.segmented_control("Rubro", rubros_t, default=GENERAL, key=claves["rubro"]) or GENERAL
                with c2:
                    quien = st.text_input(et["quien"], key=claves["quien"], placeholder=et["quien_ej"])
            else:
                rubro = GENERAL
                quien = st.text_input(et["quien"], key=claves["quien"], placeholder=et["quien_ej"])
            with st.expander("Más datos", icon=":material/more_horiz:"):
                medio = st.selectbox("Medio", ["Efectivo", "Transferencia", "Tarjeta", "Cheque", "Otro"], key=claves["medio"])
                obs = st.text_input("Observaciones", key=claves["obs"])
        else:
            rubro, quien, medio, obs = GENERAL, "", "Efectivo", ""
            st.caption(f"El saldo inicial es con lo que arranca {et['unidad']} ese mes. No se cuenta como entrada; "
                       "los meses siguientes se calculan solos.")
        listo = importe > 0 and (tipo == "Saldo inicial" or desc.strip())
        etiqueta = {"Entrada": "Guardar entrada", "Salida": "Guardar salida", "Saldo inicial": "Guardar saldo inicial"}[tipo]
        if st.button(etiqueta, type="primary", disabled=not listo, key=f"{k}alta_ok", icon=":material/save:",
                     use_container_width=es_movil()):
            nuevo = fila_nueva(raw, fecha=fecha, concepto="SALDO INICIAL" if tipo == "Saldo inicial" else desc,
                               entrada=importe if tipo != "Salida" else 0.0, salida=importe if tipo == "Salida" else 0.0,
                               moneda=moneda, rubro=rubro, quien=quien, medio=medio, observaciones=obs,
                               inicial=tipo == "Saldo inicial", caja=caja_sel, frasco=frasco_sel)
            st.session_state.pop(clave_modelo, None)
            _guardar(nuevo, f"{tipo} de {dinero(importe, moneda)} guardada" + (f" en {caja_sel}" if multi else ""),
                     str(pd.Period(fecha, freq="M")))
        return

    # ---- Editar ------------------------------------------------------------
    if seccion == "Editar":
        original = tabla_editable(dv, mes)
        if not multi:
            original = original.drop(columns=["caja", "frasco"])
        if not con_rubros:
            original = original.drop(columns=["rubro"])
        if original.empty:
            st.info("Este mes no tiene movimientos.")
            return
        st.caption("Tocá una celda para cambiarla. Para borrar, marcá 🗑️ y guardá. "
                   "Sólo se modifican en Google Sheets las celdas que cambies.")
        vista = original.copy()
        vista.insert(0, "borrar", False)
        form_ed = st.form(f"{k}form_editor_{mes}_{rev()}", border=False)
        editada = form_ed.data_editor(
            vista, hide_index=True, use_container_width=True, num_rows="fixed",
            height=min(80 + 36 * len(vista), 720),
            column_config={
                "borrar": st.column_config.CheckboxColumn("🗑️", width="small"),
                "fecha": st.column_config.DateColumn("Fecha", format="DD/MM/YYYY"),
                "descripcion": st.column_config.TextColumn("Descripción", width="large"),
                "entrada": st.column_config.NumberColumn("Entrada", min_value=0.0, format="localized"),
                "salida": st.column_config.NumberColumn("Salida", min_value=0.0, format="localized"),
                "moneda": st.column_config.SelectboxColumn("Moneda", options=MONEDAS, required=True, width="small"),
                "rubro": st.column_config.SelectboxColumn("Rubro", options=rubros_t, required=True),
                "quien": st.column_config.TextColumn(et["quien"]),
                "medio": st.column_config.SelectboxColumn("Medio", options=["Efectivo", "Transferencia", "Tarjeta",
                                                                             "Cheque", "Otro", ""]),
                "observaciones": st.column_config.TextColumn("Observaciones"),
                "caja": st.column_config.SelectboxColumn("Caja", options=cajas, required=True),
                "frasco": st.column_config.TextColumn("Frasco", help="Vacío = disponible"),
            },
            key=f"{k}editor_{mes}_{rev()}_{vista}",
        )
        borrar = [i for i, v in editada["borrar"].items() if bool(v)]
        b1, b2 = form_ed.columns(2)
        with b1:
            ok = st.form_submit_button("Guardar cambios", type="primary", icon=":material/save:", use_container_width=True)
        with b2:
            if st.form_submit_button("Descartar cambios", use_container_width=True):
                st.session_state[rev_key] = rev() + 1
                st.rerun()
        if ok:
            nuevo, n = aplicar_edicion(raw, original, editada.drop(columns=["borrar"]), borrar)
            if n == 0:
                st.info("No hay cambios para guardar.")
            else:
                _guardar(nuevo, f"{n} movimiento(s) actualizados")
        return

    # ---- Historial ---------------------------------------------------------
    if seccion == "Historial":
        for moneda in MONEDAS:
            lb = libro_total(d, moneda, cajas) if es_total else libro(dv, moneda)
            if lb.empty:
                if moneda == "ARS":
                    st.info("Todavía no hay movimientos.")
                continue
            din = lambda v, m=moneda: dinero(v, m)  # noqa: E731
            st.markdown(f"**{(vista + ' · ') if multi else ''}{et['pesos'] if moneda == 'ARS' else et['dolares']}**")
            tabla_h = pd.DataFrame({
                "Mes": lb["mes"].map(nombre_mes),
                "Saldo inicial": lb["inicial"].map(din),
                "Entradas": lb["entradas"].map(din),
                "Salidas": lb["salidas"].map(din),
                "Saldo": lb["saldo"].map(din),
                "Movimientos": lb["movimientos"],
                "Control": [("✓" if abs(x) < 0.01 else f"Saldo inicial cargado difiere en {din(x)}")
                            for x in lb["diferencia"]],
            }).iloc[::-1]
            st.dataframe(tabla_h, hide_index=True, use_container_width=True,
                         height=min(60 + 35 * len(tabla_h), 520))
        if not d.empty:
            todos = [m for m in lista if m != SIN_FECHA]
            st.download_button("Descargar todos los meses en Excel (como la planilla)",
                               data=excel_caja(dv, todos, nombre,
                                               [(c, de_caja(d, c)) for c in cajas] if es_total else
                                               [(vista if multi else nombre, dv)]),
                               file_name=f"{tabla}_completa.xlsx",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               key=f"{k}xls_todo", icon=":material/download:")
        return

    # ---- Importar ----------------------------------------------------------
    if seccion == "Importar":
        if multi:
            st.caption(":material/info: La planilla que se importa es la de **Efectivo**: Mercado Pago, Medicación y "
                       "los frascos no se tocan.")
        st.caption(f"Subí la {et['planilla']} (mejor .xlsx, que conserva los colores). Se reconocen los bloques de cada "
                   f"mes: FECHA, DESCRIPCION, ENTRADA, SALIDA y la columna de {et['quien'].lower()}, el SALDO INICIAL, "
                   "el SALDO y lo que esté en dólares. El color verde o salmón define Alquileres o Caja gastos comunes.")
        archivo = st.file_uploader("Planilla", type=["xlsx", "csv"], key=f"{k}archivo", label_visibility="collapsed")
        if archivo is None:
            return
        contenido = archivo.getvalue()
        try:
            leido, hojas = leer_archivo(archivo.name, contenido)
            if len(hojas) > 1:
                hoja = st.selectbox("Hoja", hojas, key=f"{k}hoja")
                leido, _ = leer_archivo(archivo.name, contenido, hoja)
        except Exception as exc:
            _error("No pude leer el archivo.", exc)
            return
        mov = leido["movimientos"]
        if mov.empty:
            st.warning("No encontré movimientos (filas con fecha y descripción debajo de FECHA / DESCRIPCION).")
            return
        detectados = sorted(set(mov["mes"]), reverse=True)
        sel = st.multiselect("Meses a importar", detectados, default=detectados[:1], format_func=nombre_mes,
                             key=f"{k}imp_meses")
        if not sel:
            return
        existentes = [m for m in sel if m in lista]
        reemplazar = True
        if existentes:
            reemplazar = st.toggle(f"Reemplazar lo que ya hay en {', '.join(nombre_mes(m) for m in existentes)}",
                                   value=True, key=f"{k}imp_reemplazar",
                                   help="Si lo apagás, los movimientos se agregan a los que ya están (pueden quedar duplicados).")
        nuevo, control = plan_importacion(raw, leido, sel, reemplazar, dolar_por_texto=dolar_txt)
        difiere = (not control.empty) and any(
            c["inicial_planilla"] is not None and not pd.isna(c["inicial_planilla"])
            and abs(c["inicial_planilla"] - c["inicial_app"]) > 0.009 for _, c in control.iterrows())
        if difiere and st.toggle("Usar el saldo inicial de la planilla donde no coincide", value=True,
                                 key=f"{k}imp_inicial",
                                 help="Se registra como fila SALDO INICIAL de ese mes. Si lo apagás, el saldo inicial "
                                      "se calcula con el cierre del mes anterior que ya tiene la app."):
            nuevo, control = plan_importacion(raw, leido, sel, reemplazar, dolar_por_texto=dolar_txt,
                                              usar_inicial_planilla=True)
        if not control.empty:
            st.markdown("**Control contra la planilla**")
            vista_c = []
            for _, c in control.iterrows():
                din = lambda v, m=c["moneda"]: dinero(v, m)  # noqa: E731
                ok_i = c["inicial_planilla"] is None or pd.isna(c["inicial_planilla"]) or abs(c["inicial_planilla"] - c["inicial_app"]) < 0.01
                ok_s = c["saldo_planilla"] is None or pd.isna(c["saldo_planilla"]) or abs(c["saldo_planilla"] - c["saldo_app"]) < 0.01
                vista_c.append({
                    "Mes": nombre_mes(c["mes"]), "Caja": "Pesos" if c["moneda"] == "ARS" else "Dólares",
                    "Movimientos": c["movimientos"], "Saldo inicial": din(c["inicial_app"]),
                    "Entradas": din(c["entradas"]), "Salidas": din(c["salidas"]), "Saldo": din(c["saldo_app"]),
                    "Coincide con la planilla": "✓" if (ok_i and ok_s) else (
                        ("Saldo inicial: planilla " + din(c["inicial_planilla"]) if not ok_i else "")
                        + (" · " if not ok_i and not ok_s else "")
                        + ("Saldo: planilla " + din(c["saldo_planilla"]) if not ok_s else "")),
                })
            st.dataframe(pd.DataFrame(vista_c), hide_index=True, use_container_width=True)
        dn = preparar(nuevo, dolar_por_texto=dolar_txt)
        with st.expander(f"Vista previa · {nombre_mes(sel[0])}", expanded=True, icon=":material/visibility:"):
            st.markdown(planilla_html(dn, sel[0], "ARS", titulo=et["pesos"], col_quien=et["quien"]),
                        unsafe_allow_html=True)
        if st.button(f"Importar {len(sel)} mes(es)", type="primary", key=f"{k}imp_ok", icon=":material/upload_file:"):
            _guardar(nuevo, "Planilla importada", sel[0])
        return
