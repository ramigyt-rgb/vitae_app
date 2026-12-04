"""Evolución anual: qué creció y qué bajó de verdad, año contra año, en todos los aspectos de Vitae.

Regla de oro (la misma del Panel general): cada número sale de la MISMA lectura que hace su módulo
(Prácticas, Cajas, Proveedores, Honorarios, Deudas impositivas, Deuda total, Agenda…). Este archivo no
inventa cuentas nuevas: junta lo que ya calcula cada módulo, mes a mes, y lo compara.

- Cada importe se ve de tres formas: en pesos (lo que dice la planilla), en pesos de un mismo mes
  (ajustado por el IPC del INDEC: lo que dice si creció de verdad) y en dólares (promedio del mes).
- Pesos y dólares nunca se suman: lo que está en dólares va aparte.
- VMR y VM por separado, y el total de Vitae (la suma de las dos y de lo que es de Vitae en general).
- Flujos (facturado, salidas, cirugías…) se suman en el período; saldos (deuda, plata disponible) se
  comparan al empezar y al terminar el período.
- El año en curso se compara contra los mismos meses del año anterior.
- Cobertura: qué meses de cada área tienen datos cargados, para no sacar conclusiones de un año a
  medio cargar.

Los índices (inflación mensual y dólar) están en la pestaña ``evolucion_indices`` y se actualizan
desde fuentes públicas (INDEC vía datos.gob.ar / ArgentinaDatos) o a mano.
"""
from __future__ import annotations

import json
import re
import unicodedata
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Callable

import numpy as np
import pandas as pd

TABLA = "evolucion_indices"
COL_INDICES = ["mes", "inflacion", "dolar_oficial", "dolar_blue", "origen", "actualizado_el"]
A_MANO = "a mano"
DOLARES = {"oficial": "dolar_oficial", "blue": "dolar_blue"}

VMR, VM, VITAE, TOTAL = "VMR", "VM", "VITAE", "Total"
EMPRESAS = [VMR, VM, VITAE]
NOMBRE_EMPRESA = {VMR: "VMR", VM: "VM", VITAE: "Vitae (general)", TOTAL: "Total Vitae"}
MESES_CORTOS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]

HECHO = ["fuente", "ind", "empresa", "moneda", "mes", "valor", "dim", "clave"]

# Áreas en el orden en que se muestran.
AREAS = ["Ingresos", "Egresos", "Resultado", "Deuda", "Plata disponible", "Operación"]


@dataclass(frozen=True)
class Indicador:
    area: str
    nombre: str
    tipo: str = "$"  # "$" importe · "n" cantidad
    sentido: int = 1  # +1 subir es bueno · -1 subir es malo · 0 neutro
    saldo: bool = False  # True: se compara al empezar y al terminar el período (no se suma)
    fuente: str = ""
    nota: str = ""


INDICADORES: dict[str, Indicador] = {
    # ---- Ingresos
    "fact": Indicador("Ingresos", "Facturado (Prácticas)", fuente="Prácticas",
                      nota="Lo facturado en Prácticas VMR / VM, por mes de la práctica (igual que la pantalla)."),
    "cobr": Indicador("Ingresos", "Cobrado de lo facturado (Prácticas)", fuente="Prácticas",
                      nota="De lo facturado en el período, lo que figura «Completo» (cobrado)."),
    "fact_usd": Indicador("Ingresos", "Facturado en dólares (Prácticas)", fuente="Prácticas"),
    "arca_emit": Indicador("Ingresos", "Facturas emitidas (ARCA)", fuente="Facturación ARCA",
                           nota="Total de los comprobantes emitidos; las notas de crédito restan."),
    "recep": Indicador("Ingresos", "Cobros en recepción", fuente="Caja Administración / Quirófano",
                       nota="Lo cobrado con recibo en Caja Administración (VMR) y Caja Quirófano (VM)."),
    "crio_cobro": Indicador("Ingresos", "Criopreservación: mantenimiento cobrado", fuente="Criopreservación"),
    "med_venta": Indicador("Ingresos", "Medicamentos: ventas particulares", fuente="Medicamentos"),
    "gine_rec": Indicador("Ingresos", "Gine Vitae: recaudado", fuente="Gine Vitae"),
    "mamo_ing": Indicador("Ingresos", "Mamografía: ingresos", fuente="Mamografía"),
    "alq_cob": Indicador("Ingresos", "Alquileres de consultorios: cobrado", fuente="Alquileres"),
    "inv_aporte": Indicador("Ingresos", "Aportes de inversores", sentido=0, fuente="Inversiones",
                            nota="Capital que entró de inversores (es financiación, no venta)."),
    # ---- Egresos
    "caja_sal": Indicador("Egresos", "Salidas de cajas y bancos", sentido=-1, fuente="Cajas y bancos",
                          nota="Salidas de Caja VMR, Banco Macro, Caja VM y Banco Galicia (sin saldos iniciales ni "
                               "transferencias entre cajas internas). Un pase de una caja a un banco cuenta en los dos."),
    "compras": Indicador("Egresos", "Compras a proveedores", sentido=-1, fuente="Proveedores",
                         nota="Facturas cargadas en Proveedores VMR / VM, por fecha de la factura."),
    "pagos_prov": Indicador("Egresos", "Pagos a proveedores", sentido=-1, fuente="Proveedores",
                            nota="Lo pagado de esas facturas, por fecha de pago."),
    "arca_rec": Indicador("Egresos", "Facturas recibidas (ARCA)", sentido=-1, fuente="Facturación ARCA"),
    "hon": Indicador("Egresos", "Honorarios médicos", sentido=-1, fuente="Honorarios",
                     nota="Honorarios por fecha de la práctica (sin lo «A liquidar»)."),
    "imp": Indicador("Egresos", "Impuestos y cargas sociales (devengado)", sentido=-1, fuente="Deudas impositivas",
                     nota="Obligaciones cargadas en Deudas impositivas, por período (F931 = cargas sociales)."),
    "cuotas": Indicador("Egresos", "Cuotas de planes y préstamos", sentido=-1, fuente="Planes y préstamos"),
    "gastos_com": Indicador("Egresos", "Gastos comunes", sentido=-1, fuente="Gastos comunes"),
    "med_compra": Indicador("Egresos", "Medicamentos: compras", sentido=-1, fuente="Medicamentos"),
    "mamo_gas": Indicador("Egresos", "Mamografía: gastos", sentido=-1, fuente="Mamografía"),
    "inv_int": Indicador("Egresos", "Intereses pagados a inversores", sentido=-1, fuente="Inversiones"),
    # ---- Resultado
    "caja_ent": Indicador("Resultado", "Entradas a cajas y bancos", fuente="Cajas y bancos",
                          nota="Entradas de las cajas y bancos (sin saldos iniciales ni transferencias internas)."),
    "caja_res": Indicador("Resultado", "Resultado de caja (entradas − salidas)", fuente="Cajas y bancos"),
    "arca_res": Indicador("Resultado", "Emitido − recibido (ARCA)", fuente="Facturación ARCA",
                          nota="Facturas emitidas menos recibidas: una idea del margen documentado."),
    "mamo_res": Indicador("Resultado", "Mamografía: resultado", fuente="Mamografía"),
    # ---- Deuda (saldos)
    "deuda": Indicador("Deuda", "Deuda total (cortes)", sentido=-1, saldo=True, fuente="Deuda total",
                       nota="El corte de Deuda total del mes (o el último anterior)."),
    "deuda_prov": Indicador("Deuda", "Proveedores a pagar", sentido=-1, saldo=True, fuente="Proveedores",
                            nota="Facturas de esa fecha o anteriores, menos lo pagado hasta esa fecha."),
    "deuda_imp": Indicador("Deuda", "Impuestos y cargas sociales impagos", sentido=-1, saldo=True,
                           fuente="Deudas impositivas",
                           nota="Aproximado: lo pagado sin fecha de pago se toma pagado al vencimiento."),
    "deuda_planes": Indicador("Deuda", "Planes de pago y préstamos pendientes", sentido=-1, saldo=True,
                              fuente="Planes y préstamos",
                              nota="Cuotas de meses posteriores más las de antes que siguen sin pagar."),
    "deuda_hon": Indicador("Deuda", "Honorarios médicos a pagar", sentido=-1, saldo=True, fuente="Honorarios"),
    # ---- Plata disponible (saldos)
    "disp": Indicador("Plata disponible", "Plata en cajas y bancos", saldo=True, fuente="Cajas y bancos",
                      nota="El saldo de la planilla al cierre del mes, como en cada caja."),
    "disp_recep": Indicador("Plata disponible", "Cajas de recepción", saldo=True,
                            fuente="Caja Administración / Quirófano"),
    "inv_capital": Indicador("Plata disponible", "Capital de inversores", sentido=0, saldo=True, fuente="Inversiones",
                             nota="Aportes menos devoluciones de capital hasta esa fecha."),
    # ---- Operación
    "prac": Indicador("Operación", "Prácticas", "n", fuente="Prácticas"),
    "cir_turnos": Indicador("Operación", "Cirugías agendadas", "n", fuente="Agenda Quirófano"),
    "cir_real": Indicador("Operación", "Cirugías realizadas", "n", fuente="Agenda Quirófano"),
    "cir_susp": Indicador("Operación", "Cirugías suspendidas o canceladas", "n", -1, fuente="Agenda Quirófano"),
    "cir_horas": Indicador("Operación", "Horas de quirófano (realizadas)", "n", fuente="Agenda Quirófano"),
    "recibos": Indicador("Operación", "Recibos en recepción", "n", fuente="Caja Administración / Quirófano"),
    "crio_nuevas": Indicador("Operación", "Criopreservaciones nuevas", "n", fuente="Criopreservación"),
    "crio_pagos": Indicador("Operación", "Pagos de mantenimiento de crio", "n", fuente="Criopreservación"),
    "med_unid": Indicador("Operación", "Medicamentos entregados (unidades)", "n", fuente="Medicamentos"),
    "farm_prov": Indicador("Operación", "Farmacia: provisión a pacientes (unidades)", "n", fuente="Farmacia"),
    "farm_cons": Indicador("Operación", "Farmacia: consumos (unidades)", "n", fuente="Farmacia"),
    "gine_pac": Indicador("Operación", "Gine Vitae: pacientes", "n", fuente="Gine Vitae"),
    "alq_medicos": Indicador("Operación", "Consultorios alquilados (médicos por mes)", "n", fuente="Alquileres"),
}

# Los números de la portada (cada uno se muestra VMR, VM y total).
CLAVE = ["fact", "cobr", "prac", "caja_ent", "caja_sal", "caja_res", "compras", "hon", "imp", "cir_real",
         "deuda", "disp"]
# Dimensiones que entran en «lo que más subió / bajó».
DIMS_RANKING = {"Obra social", "Procedimiento", "Rubro", "Sección", "Grupo", "Caja"}
# Orden en que se muestran las aperturas de cada indicador.
ORDEN_DIMS = ["Obra social", "Procedimiento", "Médico", "Caja", "Rubro", "Concepto", "Proveedor", "Sección", "Grupo",
              "Tipo", "Acreedor", "Estado", "Forma", "Modalidad", "Medicamento", "Artículo"]


def orden_dim(ind: str, dim: str) -> tuple[int, int]:
    orden = list(INDICADORES)
    return (orden.index(ind) if ind in orden else 999, ORDEN_DIMS.index(dim) if dim in ORDEN_DIMS else 99)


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
    s = str(v).strip()
    return "" if s.lower() in {"nan", "none", "nat"} else s


def _norm(v: Any) -> str:
    t = unicodedata.normalize("NFKD", _txt(v).lower())
    return "".join(c for c in t if not unicodedata.combining(c)).strip()


def numero(v: Any) -> float:
    """Importe argentino o número: «$ 1.234,56», «1234.56», 12."""
    if isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool):
        return 0.0 if pd.isna(v) else float(v)
    t = re.sub(r"[^0-9,.\-]", "", _txt(v))
    if not t or t in {"-", ".", ","}:
        return 0.0
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", t):
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return 0.0


def mes_de(v: Any) -> str:
    """Fecha, Timestamp, «2026-03», «03/2026», «15/03/2026»… → «2026-03» ('' si no se puede)."""
    if v is None:
        return ""
    if isinstance(v, (pd.Timestamp, datetime, date)):
        return "" if pd.isna(v) else f"{v.year:04d}-{v.month:02d}"
    t = _txt(v)
    if not t:
        return ""
    m = re.fullmatch(r"(\d{4})-(\d{1,2})(-\d{1,2}.*)?", t)
    if m and 1 <= int(m[2]) <= 12:
        return f"{int(m[1]):04d}-{int(m[2]):02d}"
    m = re.fullmatch(r"(\d{1,2})/(\d{4})", t)
    if m and 1 <= int(m[1]) <= 12:
        return f"{int(m[2]):04d}-{int(m[1]):02d}"
    f = pd.to_datetime(t, dayfirst=True, errors="coerce")
    return "" if pd.isna(f) else f"{f.year:04d}-{f.month:02d}"


def nombre_mes(mes: str, corto: bool = False) -> str:
    try:
        p = pd.Period(mes, freq="M")
    except Exception:
        return str(mes)
    return f"{(MESES_CORTOS if corto else MESES)[p.month - 1]} {p.year}"


def periodo_txt(anio: int, hasta: int) -> str:
    return f"{anio}" if hasta == 12 else f"ene–{MESES_CORTOS[hasta - 1]} {anio}"


def _empresa(v: Any) -> str:
    t = _norm(v)
    if not t:
        return VITAE
    if "vmr" in t or "reproduc" in t:
        return VMR
    if t in {"vm", "vitae medical"} or "medical" in t or re.search(r"\bvm\b", t):
        return VM
    return VITAE


def _concepto(v: Any) -> str:
    """Concepto libre de una caja → una clave para agrupar («PAGO LUZ 03/2026 FC 123» → «Pago luz»)."""
    t = _norm(v)
    t = re.sub(r"\[(usd|ars)\]", " ", t)
    t = re.sub(r"[^a-zñ ]+", " ", t)
    palabras = [p for p in t.split() if len(p) > 1 and p not in {"de", "del", "la", "el", "en", "por", "a", "y",
                                                                   "fc", "fact", "factura", "nro", "n"}]
    return " ".join(palabras[:3]).capitalize() or "Sin concepto"


def _vacio(df: Any) -> bool:
    return not isinstance(df, pd.DataFrame) or df.empty


def _filas(fuente: str, ind: str, empresa: str, moneda: str, meses: Any, valores: Any, dim: str = "",
           claves: Any = None) -> pd.DataFrame:
    meses = list(meses)
    n = len(meses)
    if not n:
        return pd.DataFrame(columns=HECHO)
    claves = [""] * n if claves is None else [(_txt(c) or "Sin dato") for c in claves]
    emp = list(empresa) if not isinstance(empresa, str) else [empresa] * n
    mon = list(moneda) if not isinstance(moneda, str) else [moneda] * n
    return pd.DataFrame({"fuente": fuente, "ind": ind, "empresa": emp, "moneda": mon, "mes": meses,
                         "valor": pd.to_numeric(pd.Series(list(valores)), errors="coerce").fillna(0.0).astype(float).values,
                         "dim": dim, "clave": claves})


def _agrupar(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame(columns=HECHO)
    df = df[df["mes"].astype(str).str.fullmatch(r"\d{4}-\d{2}")]
    return df.groupby(["fuente", "ind", "empresa", "moneda", "mes", "dim", "clave"], as_index=False, sort=False)[
        "valor"].sum()[HECHO]


def _seguro(nombre: str, fn: Callable[[], list[pd.DataFrame]], errores: dict[str, str]) -> list[pd.DataFrame]:
    try:
        return fn()
    except Exception as exc:  # un área con datos raros no tira abajo el análisis
        errores[nombre] = f"{type(exc).__name__}: {exc}"[:200]
        return []


# ---------------------------------------------------------------------------
# Índices: inflación (IPC INDEC) y dólar
# ---------------------------------------------------------------------------
def normalizar_indices(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    for c in COL_INDICES:
        if c not in x.columns:
            x[c] = ""
    x = x[COL_INDICES].astype(object).where(lambda d: d.notna(), "")
    x["mes"] = x["mes"].map(mes_de)
    x = x[x["mes"] != ""].drop_duplicates("mes", keep="last").sort_values("mes").reset_index(drop=True)
    for c in COL_INDICES:
        x[c] = x[c].map(_txt)
    return x


@dataclass
class Indices:
    """Inflación mensual (%) y dólar promedio del mes. Sirve para pasar a pesos de un mismo mes y a dólares."""
    tabla: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=COL_INDICES))
    dolar: str = "oficial"

    def __post_init__(self) -> None:
        t = normalizar_indices(self.tabla)
        inf = {m: numero(v) for m, v in zip(t["mes"], t["inflacion"]) if _txt(v) != ""}
        self.inflacion = inf
        col = DOLARES.get(self.dolar, "dolar_oficial")
        self.dolares = {m: numero(v) for m, v in zip(t["mes"], t[col]) if numero(v) > 0}
        self.ultimo_ipc = max(inf) if inf else ""
        self.primer_ipc = min(inf) if inf else ""
        # Índice encadenado (base 1 el primer mes) y contador de huecos: dos meses se pueden comparar si no hay
        # ningún mes sin dato entre ellos.
        self._idx: dict[str, float] = {}
        self._hueco: dict[str, int] = {}
        if inf:
            # El mes anterior al primer dato es la base (nivel 1); cada mes multiplica su inflación.
            self._idx[str(pd.Period(self.primer_ipc, freq="M") - 1)] = 1.0
            self._hueco[str(pd.Period(self.primer_ipc, freq="M") - 1)] = 0
            fin = pd.Period(self.ultimo_ipc, freq="M")
            nivel, huecos, p = 1.0, 0, pd.Period(self.primer_ipc, freq="M")
            while p <= fin:
                m = str(p)
                if m in inf:
                    nivel *= 1 + inf[m] / 100
                else:
                    huecos += 1
                self._idx[m], self._hueco[m] = nivel, huecos
                p += 1
        dol = sorted(self.dolares)
        self._dol_meses = dol

    @property
    def hay_ipc(self) -> bool:
        return bool(self.inflacion)

    @property
    def hay_dolar(self) -> bool:
        return bool(self.dolares)

    def _nivel(self, mes: str) -> tuple[float, int] | None:
        """Nivel del índice en un mes; después del último dato se toma el último (sin inflación todavía)."""
        if not self._idx:
            return None
        if mes in self._idx:
            return self._idx[mes], self._hueco[mes]
        if mes > self.ultimo_ipc:
            return self._idx[self.ultimo_ipc], self._hueco[self.ultimo_ipc]
        return None  # antes del primer dato

    def factor(self, mes: str, ref: str) -> float | None:
        """Cuánto vale hoy (en pesos de ``ref``) un peso de ``mes``. None si falta inflación en el medio."""
        a, b = self._nivel(mes), self._nivel(ref)
        if a is None or b is None or a[1] != b[1]:
            return None
        return b[0] / a[0]

    def inflacion_entre(self, desde: str, hasta: str) -> float | None:
        """Inflación (%) entre el cierre de ``desde`` y el cierre de ``hasta``."""
        f = self.factor(desde, hasta)
        return None if f is None else (f - 1) * 100

    def inflacion_promedios(self, meses_a: list[str], meses_b: list[str]) -> float | None:
        """Inflación (%) del nivel promedio de ``meses_b`` contra el de ``meses_a`` (año contra año)."""
        na = [self._nivel(m) for m in meses_a]
        nb = [self._nivel(m) for m in meses_b]
        if any(x is None for x in na + nb) or len({x[1] for x in na + nb}) > 1:
            return None
        return (np.mean([x[0] for x in nb]) / np.mean([x[0] for x in na]) - 1) * 100

    def cotizacion(self, mes: str) -> float | None:
        """Dólar promedio del mes (o el último mes anterior con dato)."""
        if mes in self.dolares:
            return self.dolares[mes]
        anteriores = [m for m in self._dol_meses if m <= mes]
        return self.dolares[anteriores[-1]] if anteriores else None

    def ref_real(self, hasta_mes: str) -> str:
        """Mes al que se llevan los pesos: el último del período (o el último con IPC publicado)."""
        if not self.ultimo_ipc:
            return hasta_mes
        return min(hasta_mes, self.ultimo_ipc)


URL_INFLACION = "https://api.argentinadatos.com/v1/finanzas/indices/inflacion"
URL_IPC_DATOS = ("https://apis.datos.gob.ar/series/api/series/?ids=148.3_INIVELNAL_DICI_M_26&format=json"
                 "&limit=5000&representation_mode=percent_change")
URL_DOLAR = "https://api.argentinadatos.com/v1/cotizaciones/dolares/{casa}"


def _json(url: str, timeout: float) -> Any:
    pedido = urllib.request.Request(url, headers={"User-Agent": "Vitae/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(pedido, timeout=timeout) as resp:  # noqa: S310 (URL fija)
        return json.loads(resp.read().decode("utf-8"))


def leer_inflacion(datos: Any) -> dict[str, float]:
    """ArgentinaDatos ([{fecha, valor}] en %) o datos.gob.ar ({data: [[fecha, fracción]]}) → {mes: %}."""
    out: dict[str, float] = {}
    if isinstance(datos, dict) and isinstance(datos.get("data"), list):
        for fila in datos["data"]:
            if isinstance(fila, (list, tuple)) and len(fila) >= 2 and fila[1] is not None:
                m = mes_de(str(fila[0])[:10])
                if m:
                    out[m] = round(float(fila[1]) * 100, 4)
    elif isinstance(datos, list):
        for fila in datos:
            if isinstance(fila, dict) and fila.get("valor") is not None:
                m = mes_de(str(fila.get("fecha", ""))[:10])
                if m:
                    out[m] = round(float(fila["valor"]), 4)
    return out


def leer_dolar(datos: Any) -> dict[str, float]:
    """[{fecha, compra, venta}] diario → promedio de la venta por mes."""
    por_mes: dict[str, list[float]] = {}
    if isinstance(datos, list):
        for fila in datos:
            if not isinstance(fila, dict):
                continue
            v = fila.get("venta") or fila.get("compra")
            m = mes_de(str(fila.get("fecha", ""))[:10])
            if m and v:
                por_mes.setdefault(m, []).append(float(v))
    return {m: round(float(np.mean(v)), 2) for m, v in por_mes.items()}


def descargar_indices(timeout: float = 20.0, leer_url: Callable[[str, float], Any] | None = None
                      ) -> tuple[dict[str, dict[str, float]], list[str]]:
    """Baja inflación y dólar (oficial y blue). → ({columna: {mes: valor}}, avisos)."""
    leer = leer_url or _json
    datos: dict[str, dict[str, float]] = {}
    avisos: list[str] = []
    inf: dict[str, float] = {}
    for url in (URL_INFLACION, URL_IPC_DATOS):
        try:
            inf = leer_inflacion(leer(url, timeout))
        except Exception as exc:  # pragma: no cover - depende de la red
            avisos.append(f"Inflación ({url.split('/')[2]}): {type(exc).__name__}")
            inf = {}
        if inf:
            break
    if inf:
        datos["inflacion"] = inf
    else:
        avisos.append("No se pudo bajar la inflación.")
    for casa, col in (("oficial", "dolar_oficial"), ("blue", "dolar_blue")):
        try:
            d = leer_dolar(leer(URL_DOLAR.format(casa=casa), timeout))
        except Exception as exc:  # pragma: no cover - depende de la red
            avisos.append(f"Dólar {casa}: {type(exc).__name__}")
            d = {}
        if d:
            datos[col] = d
    return datos, avisos


def unir_indices(raw: pd.DataFrame | None, nuevos: dict[str, dict[str, float]], *, ahora: str = "",
                 origen: str = "INDEC / ArgentinaDatos") -> tuple[pd.DataFrame, int]:
    """Suma lo bajado a la pestaña. Lo corregido a mano (origen «a mano») no se pisa. → (tabla, celdas nuevas)."""
    x = normalizar_indices(raw)
    sello = ahora or datetime.now().strftime("%Y-%m-%d %H:%M")
    filas = {m: dict(r) for m, r in zip(x["mes"], x.to_dict("records"))}
    cambios = 0
    for col, valores in nuevos.items():
        for m, v in valores.items():
            f = filas.setdefault(m, {c: "" for c in COL_INDICES} | {"mes": m})
            if f.get("origen") == A_MANO and _txt(f.get(col)):
                continue
            nuevo = f"{v:.4f}".rstrip("0").rstrip(".") if col == "inflacion" else f"{v:.2f}"
            if _txt(f.get(col)) != nuevo:
                f[col] = nuevo
                f["actualizado_el"] = sello
                if f.get("origen") != A_MANO:
                    f["origen"] = origen
                cambios += 1
    out = pd.DataFrame(list(filas.values()), columns=COL_INDICES).sort_values("mes").reset_index(drop=True)
    return out.fillna(""), cambios


def aplicar_edicion_indices(raw: pd.DataFrame | None, editada: pd.DataFrame, *, ahora: str = "") -> tuple[pd.DataFrame, int]:
    """Lo que se cambió a mano en la tabla queda marcado «a mano» (la actualización automática no lo pisa)."""
    x = normalizar_indices(raw)
    previas = {m: r for m, r in zip(x["mes"], x.to_dict("records"))}
    sello = ahora or datetime.now().strftime("%Y-%m-%d %H:%M")
    filas, cambios = [], 0
    e = editada.rename(columns={"Mes": "mes", "Inflación %": "inflacion", "Dólar oficial": "dolar_oficial",
                                "Dólar blue": "dolar_blue"})
    for _, r in e.iterrows():
        m = mes_de(r.get("mes"))
        if not m:
            continue
        antes = previas.get(m, {c: "" for c in COL_INDICES} | {"mes": m})
        nueva = dict(antes)
        tocada = False
        for c in ("inflacion", "dolar_oficial", "dolar_blue"):
            v = r.get(c)
            v = "" if v is None or (isinstance(v, float) and np.isnan(v)) else _txt(v)
            if v != "" and abs(numero(v) - numero(antes.get(c))) < 1e-9 and _txt(antes.get(c)) != "":
                continue
            if v != _txt(antes.get(c)):
                nueva[c] = v
                tocada = True
        if tocada:
            nueva["origen"], nueva["actualizado_el"] = A_MANO, sello
            cambios += 1
        filas.append(nueva)
    vistos = {f["mes"] for f in filas}
    filas += [r for m, r in previas.items() if m not in vistos]
    out = pd.DataFrame(filas, columns=COL_INDICES).sort_values("mes").reset_index(drop=True)
    return out.fillna(""), cambios


# ---------------------------------------------------------------------------
# Fuentes: cada módulo → hechos mensuales (fuente, ind, empresa, moneda, mes, valor, dim, clave)
# ---------------------------------------------------------------------------
def _practicas(df: pd.DataFrame | None, empresa: str) -> list[pd.DataFrame]:
    import vitae.modulos.facturacion as fx  # la versión que ajusta la app al arrancar

    if _vacio(df):
        return []
    data, cols = fx._prepare_facturacion(df)
    data = fx._ajustar_estado_manual(data)
    a = data[~data["_cancelado"] & data["_fecha_base"].notna()].copy()
    if a.empty:
        return []
    a["_m"] = a["_fecha_base"].dt.strftime("%Y-%m")
    out = []
    F = "Prácticas"
    out.append(_filas(F, "fact", empresa, "ARS", a["_m"], a["_monto"]))
    out.append(_filas(F, "cobr", empresa, "ARS", a["_m"], a["_cobrado"]))
    out.append(_filas(F, "prac", empresa, "n", a["_m"], [1] * len(a)))
    for dim, col in (("Obra social", "_obra_social"), ("Procedimiento", "_procedimiento"), ("Médico", "_medico")):
        out.append(_filas(F, "fact", empresa, "ARS", a["_m"], a["_monto"], dim, a[col]))
        out.append(_filas(F, "prac", empresa, "n", a["_m"], [1] * len(a), dim, a[col]))
    # Dólares (columna valor_usd), aparte.
    col_usd = next((c for c in data.columns if _norm(c).replace(" ", "_") in {"valor_usd", "importe_usd"}), None)
    if col_usd is not None:
        usd = a[col_usd].map(numero)
        if (usd > 0).any():
            out.append(_filas(F, "fact_usd", empresa, "USD", a.loc[usd > 0, "_m"], usd[usd > 0]))
    return out


def detalle_precios(df: pd.DataFrame | None, empresa: str) -> pd.DataFrame:
    """Una fila por práctica con importe: para comparar precios por obra social y procedimiento."""
    import vitae.modulos.facturacion as fx

    if _vacio(df):
        return pd.DataFrame(columns=["empresa", "mes", "obra_social", "procedimiento", "monto"])
    data, _ = fx._prepare_facturacion(df)
    a = data[~data["_cancelado"] & data["_fecha_base"].notna() & (data["_monto"] > 0)]
    return pd.DataFrame({"empresa": empresa, "mes": a["_fecha_base"].dt.strftime("%Y-%m").values,
                         "obra_social": a["_obra_social"].values, "procedimiento": a["_procedimiento"].values,
                         "monto": a["_monto"].astype(float).values})


def _arca(df: pd.DataFrame | None, empresa: str) -> list[pd.DataFrame]:
    from vitae.modulos import arca as ar

    if _vacio(df):
        return []
    d = ar.preparar(df)
    d = d[d["_mes"] != ""]
    if d.empty:
        return []
    out = []
    F = "Facturación ARCA"
    mon = d["moneda"].map(lambda m: "USD" if _txt(m).upper() == "USD" else "ARS")
    e, r = d["sentido"] == ar.EMITIDA, d["sentido"] == ar.RECIBIDA
    out.append(_filas(F, "arca_emit", empresa, mon[e], d.loc[e, "_mes"], d.loc[e, "_total"]))
    out.append(_filas(F, "arca_rec", empresa, mon[r], d.loc[r, "_mes"], d.loc[r, "_total"]))
    out.append(_filas(F, "arca_rec", empresa, mon[r], d.loc[r, "_mes"], d.loc[r, "_total"], "Proveedor",
                      d.loc[r, "contraparte"]))
    signo = np.where(e, 1.0, np.where(r, -1.0, 0.0))
    out.append(_filas(F, "arca_res", empresa, mon, d["_mes"], d["_total"] * signo))
    return out


CAJAS = {"caja_vmr": ("Caja VMR", VMR), "banco_macro_vmr": ("Banco Macro VMR", VMR),
         "caja_vm": ("Caja VM", VM), "banco_galicia_vm": ("Banco Galicia VM", VM)}


def _caja(df: pd.DataFrame | None, tabla: str) -> list[pd.DataFrame]:
    from vitae.modulos import caja as cj

    if _vacio(df):
        return []
    nombre, empresa = CAJAS[tabla]
    d = cj.preparar(df, dolar_por_texto=tabla == "caja_vmr")
    d = cj._movs(d)
    d = d[(d["_mes"] != cj.SIN_FECHA) & ~d["_inicial"] & ~d["_transferencia"]]
    if d.empty:
        return []
    F = "Cajas y bancos"
    out = []
    m, mon = d["_mes"], d["_moneda"]
    for ind, col in (("caja_ent", "_entrada"), ("caja_sal", "_salida")):
        out.append(_filas(F, ind, empresa, mon, m, d[col]))
        out.append(_filas(F, ind, empresa, mon, m, d[col], "Caja", [nombre] * len(d)))
        out.append(_filas(F, ind, empresa, mon, m, d[col], "Rubro", d["_rubro"]))
    sal = d[d["_salida"] > 0]
    out.append(_filas(F, "caja_sal", empresa, sal["_moneda"], sal["_mes"], sal["_salida"], "Concepto",
                      sal["_concepto"].map(_concepto)))
    ent = d[d["_entrada"] > 0]
    out.append(_filas(F, "caja_ent", empresa, ent["_moneda"], ent["_mes"], ent["_entrada"], "Concepto",
                      ent["_concepto"].map(_concepto)))
    out.append(_filas(F, "caja_res", empresa, mon, m, d["_entrada"] - d["_salida"]))
    out.append(_filas(F, "caja_res", empresa, mon, m, d["_entrada"] - d["_salida"], "Caja", [nombre] * len(d)))
    return out


def _caja_recepcion(df: pd.DataFrame | None, tabla: str) -> list[pd.DataFrame]:
    if _vacio(df):
        return []
    if tabla == "caja_quirofano":
        from vitae.modulos import caja_quirofano as cx
        empresa = VM
    else:
        from vitae.modulos import caja_administracion as cx
        empresa = VMR
    d = cx.preparar(df)
    i = d[(d["tipo"] == cx.INGRESO) & d["_activo"] & (d["_mes"] != "")]
    if "_prof" in i.columns:  # lo cobrado para un profesional no es ingreso de VMR
        i = i[~i["_prof"].astype(bool)]
    if i.empty:
        return []
    F = "Caja Administración / Quirófano"
    mon = i["moneda"].map(lambda v: "USD" if _txt(v).upper() == "USD" else "ARS")
    nombre = cx.NOMBRE
    return [_filas(F, "recep", empresa, mon, i["_mes"], i["_importe"]),
            _filas(F, "recep", empresa, mon, i["_mes"], i["_importe"], "Caja", [nombre] * len(i)),
            _filas(F, "recibos", empresa, "n", i["_mes"], [1] * len(i))]


def _proveedores(df: pd.DataFrame | None, empresa: str) -> list[pd.DataFrame]:
    from vitae.modulos import cuenta_corriente as ccm

    if _vacio(df):
        return []
    d = ccm.normalizar(df)
    d = d[d["tipo"] == "A pagar"]
    if d.empty:
        return []
    F = "Proveedores"
    out = []
    c = d[d["_mes"] != ""]
    out.append(_filas(F, "compras", empresa, c["moneda"], c["_mes"], c["monto"]))
    out.append(_filas(F, "compras", empresa, c["moneda"], c["_mes"], c["monto"], "Proveedor", c["proveedor"]))
    p = d[d["_pago"].notna() & (d["pagado"] > 0)]
    out.append(_filas(F, "pagos_prov", empresa, p["moneda"], p["_pago"].dt.strftime("%Y-%m"), p["pagado"]))
    return out


def _honorarios(df: pd.DataFrame | None, preparar: Callable | None) -> list[pd.DataFrame]:
    if _vacio(df) or preparar is None:
        return []
    data, _ = preparar(df)
    if data is None or data.empty:
        return []
    d = data[pd.to_datetime(data["_fecha"], errors="coerce").notna()].copy()
    d["_m"] = pd.to_datetime(d["_fecha"], errors="coerce").dt.strftime("%Y-%m")
    emp = d["_empresa"].map(_empresa)
    F = "Honorarios"
    out = [_filas(F, "hon", emp, "ARS", d["_m"], d["_honorario"]),
           _filas(F, "hon", emp, "ARS", d["_m"], d["_honorario"], "Médico", d["_medico"])]
    return out


def _impuestos(df: pd.DataFrame | None, empresa: str) -> list[pd.DataFrame]:
    from vitae.modulos import deudas_impositivas as di

    if _vacio(df):
        return []
    d = di.normalizar(df)
    d = d[d["periodo"].astype(str).str.fullmatch(r"\d{4}-\d{2}")]
    if d.empty:
        return []
    F = "Deudas impositivas"
    return [_filas(F, "imp", empresa, "ARS", d["periodo"], d["deuda_total"]),
            _filas(F, "imp", empresa, "ARS", d["periodo"], d["deuda_total"], "Sección", d["seccion"])]


def _planes(df: pd.DataFrame | None) -> list[pd.DataFrame]:
    from vitae.modulos import planes as pl

    if _vacio(df):
        return []
    c = pl.cuotas(pl.normalizar(df))
    c = c[c["periodo"].astype(str).str.fullmatch(r"\d{4}-\d{2}")]
    if c.empty:
        return []
    F = "Planes y préstamos"
    emp = c["empresa"].map(lambda e: e if e in (VMR, VM) else VITAE)
    imp = c["importe_cuota"].map(numero)
    tipo = c["acreedor"].map(lambda a: pl.tipo_de(a))
    return [_filas(F, "cuotas", emp, "ARS", c["periodo"], imp),
            _filas(F, "cuotas", emp, "ARS", c["periodo"], imp, "Tipo", tipo),
            _filas(F, "cuotas", emp, "ARS", c["periodo"], imp, "Acreedor", c["acreedor"])]


def _gastos_comunes(df: pd.DataFrame | None) -> list[pd.DataFrame]:
    if _vacio(df):
        return []
    cols = {_norm(c): c for c in df.columns}
    cf, ci = cols.get("fecha"), cols.get("importe") or cols.get("monto")
    if not cf or not ci:
        return []
    meses = df[cf].map(mes_de)
    ok = meses != ""
    return [_filas("Gastos comunes", "gastos_com", VITAE, "ARS", meses[ok], df.loc[ok, ci].map(numero))]


def _agenda(df: pd.DataFrame | None, hoy: pd.Timestamp) -> list[pd.DataFrame]:
    from vitae.modulos import quirofano as qx

    if _vacio(df):
        return []
    _, d, _ = qx._preparar_dataframe(df)
    d = d[~d["_es_vacio"]].copy()
    f = pd.to_datetime(d["_fecha_dt"], errors="coerce")
    d = d[f.notna() & (f.dt.normalize() <= hoy)]
    if d.empty:
        return []
    d["_m"] = pd.to_datetime(d["_fecha_dt"]).dt.strftime("%Y-%m")
    F = "Agenda Quirófano"
    real = d[d["estado"] == "Realizado"]
    susp = d[d["estado"].isin(qx.ESTADOS_NO_OCUPAN)]
    out = [_filas(F, "cir_turnos", VM, "n", d["_m"], [1] * len(d)),
           _filas(F, "cir_real", VM, "n", real["_m"], [1] * len(real)),
           _filas(F, "cir_susp", VM, "n", susp["_m"], [1] * len(susp)),
           _filas(F, "cir_susp", VM, "n", susp["_m"], [1] * len(susp), "Estado", susp["estado"]),
           _filas(F, "cir_horas", VM, "n", real["_m"], pd.to_numeric(real["duracion_min"], errors="coerce")
                  .fillna(0) / 60)]
    for dim, col in (("Médico", "medico"), ("Procedimiento", "procedimiento"), ("Obra social", "obra_social")):
        out.append(_filas(F, "cir_real", VM, "n", real["_m"], [1] * len(real), dim, real[col]))
        out.append(_filas(F, "cir_susp", VM, "n", susp["_m"], [1] * len(susp), dim, susp[col]))
    return out


def _crio(df: pd.DataFrame | None, df_m: pd.DataFrame | None) -> list[pd.DataFrame]:
    from vitae.modulos import criopreservacion as cr

    out = []
    F = "Criopreservación"
    if not _vacio(df):
        x = cr.normalizar(df)
        f = pd.to_datetime(pd.Series([cr.fecha(v) for v in x["fecha_crio"]], index=x.index, dtype=object),
                           errors="coerce")
        x = x[f.notna()]
        m = f[f.notna()].dt.strftime("%Y-%m")
        out.append(_filas(F, "crio_nuevas", VMR, "n", m, [1] * len(x)))
        out.append(_filas(F, "crio_nuevas", VMR, "n", m, [1] * len(x), "Tipo", x["tipo"]))
    if not _vacio(df_m):
        mv = cr.normalizar_mov(df_m)
        mv = mv[(mv["tipo"] == cr.PAGO) & (mv["estado"] != cr.ANULADO)]
        f = pd.to_datetime(pd.Series([cr.fecha(v) for v in mv["fecha"]], index=mv.index, dtype=object),
                           errors="coerce")
        mv = mv[f.notna()]
        m = f[f.notna()].dt.strftime("%Y-%m")
        imp = mv["importe"].map(numero)
        mon = mv["moneda"].map(lambda v: "USD" if _txt(v).upper() == "USD" else "ARS")
        pagado = imp > 0
        out.append(_filas(F, "crio_cobro", VMR, mon[pagado], m[pagado], imp[pagado]))
        out.append(_filas(F, "crio_cobro", VMR, mon[pagado], m[pagado], imp[pagado], "Forma", mv.loc[pagado, "forma"]))
        out.append(_filas(F, "crio_pagos", VMR, "n", m, [1] * len(mv)))
    return out


def _medicamentos(df: pd.DataFrame | None) -> list[pd.DataFrame]:
    from vitae.modulos import medicamentos as md

    if _vacio(df):
        return []
    d = md.preparar(df)
    d = d[d["_activo"] & (d["_mes"] != "")]
    if d.empty:
        return []
    F = "Medicamentos"
    ent = d[d["tipo"].isin([md.ENTREGA, md.PRESTAMO])]
    venta = ent[(ent["modalidad"] == md.PARTICULAR)]
    venta_imp = venta["_importe"].where(venta["_importe"] > 0, venta["_cant"] * venta["_precio"])
    ing = d[d["tipo"] == md.INGRESO]
    compra = ing["_importe"].where(ing["_importe"] > 0, ing["_cant"] * ing["_costo"])
    return [_filas(F, "med_unid", VMR, "n", ent["_mes"], ent["_cant"]),
            _filas(F, "med_unid", VMR, "n", ent["_mes"], ent["_cant"], "Modalidad",
                   ent["modalidad"].where(ent["modalidad"] != "", ent["tipo"])),
            _filas(F, "med_unid", VMR, "n", ent["_mes"], ent["_cant"], "Medicamento", ent["medicamento"]),
            _filas(F, "med_venta", VMR, "ARS", venta["_mes"], venta_imp),
            _filas(F, "med_compra", VMR, "ARS", ing["_mes"], compra)]


def _farmacia(df: pd.DataFrame | None) -> list[pd.DataFrame]:
    if _vacio(df):
        return []
    cols = {_norm(c).replace(" ", "_"): c for c in df.columns}
    cf, ct, cc = cols.get("fecha"), cols.get("tipo"), cols.get("cantidad")
    if not (cf and ct and cc):
        return []
    meses = df[cf].map(mes_de)
    tipo = df[ct].map(_norm)
    cant = df[cc].map(numero).abs()
    F = "Farmacia"
    prov = tipo.str.startswith("provision") & (meses != "")
    anul = tipo.str.startswith("anulacion de provision") & (meses != "")
    cons = tipo.str.startswith("consumo") & (meses != "")
    out = [_filas(F, "farm_prov", VM, "n", meses[prov], cant[prov]),
           _filas(F, "farm_prov", VM, "n", meses[anul], -cant[anul]),
           _filas(F, "farm_cons", VM, "n", meses[cons], cant[cons])]
    ca = cols.get("articulo")
    if ca:
        out.append(_filas(F, "farm_prov", VM, "n", meses[prov], cant[prov], "Artículo", df.loc[prov, ca]))
        out.append(_filas(F, "farm_prov", VM, "n", meses[anul], -cant[anul], "Artículo", df.loc[anul, ca]))
    return out


def _gine(df: pd.DataFrame | None, cargar: Callable | None) -> list[pd.DataFrame]:
    if cargar is None:
        return []
    data = cargar(df if isinstance(df, pd.DataFrame) else pd.DataFrame(), "gine_vitae").get("data")
    if data is None or data.empty or "_mes" not in data.columns:
        return []
    d = data[data["_mes"].astype(str).str.fullmatch(r"\d{4}-\d{2}")]
    F = "Gine Vitae"
    return [_filas(F, "gine_pac", VM, "n", d["_mes"], [1] * len(d)),
            _filas(F, "gine_rec", VM, "ARS", d["_mes"], d["_total"] if "_total" in d.columns else [0] * len(d))]


def _mamografia(df: pd.DataFrame | None) -> list[pd.DataFrame]:
    from vitae.modulos import mamografia as mg

    if _vacio(df):
        return []
    pm = mg.por_mes(mg.normalizar(df))
    if pm.empty:
        return []
    F = "Mamografía"
    return [_filas(F, "mamo_ing", VITAE, "ARS", pm["_mes"], pm["Ingresos"]),
            _filas(F, "mamo_gas", VITAE, "ARS", pm["_mes"], pm["Gastos"]),
            _filas(F, "mamo_res", VITAE, "ARS", pm["_mes"], pm["Resultado"])]


def _alquileres(df: pd.DataFrame | None) -> list[pd.DataFrame]:
    from vitae.modulos import alquileres as alq

    if _vacio(df):
        return []
    d = alq.normalizar(df)
    if d.empty:
        return []
    F = "Alquileres"
    paga = d[d["condicion"].isin([alq.CARGO, alq.A_CUENTA])]
    return [_filas(F, "alq_cob", VITAE, "ARS", d["periodo"], alq.cobrado_efectivo(d)),
            _filas(F, "alq_medicos", VITAE, "n", paga["periodo"], [1] * len(paga))]


def _inversiones(df_i: pd.DataFrame | None, df_m: pd.DataFrame | None) -> list[pd.DataFrame]:
    from vitae.modulos import inversiones as iv

    if _vacio(df_i) or _vacio(df_m):
        return []
    _, mov = iv.preparar(df_i, df_m)
    if mov.empty:
        return []
    F = "Inversiones"
    ap = mov[(mov["tipo"] == iv.APORTE) & mov["_venc"].notna()]
    it = mov[(mov["tipo"] == iv.INTERES) & mov["_pagado"]]
    f_it = pd.to_datetime(it["fecha_pago"].map(iv.fecha), errors="coerce").fillna(it["_venc"])
    it = it[f_it.notna()]
    f_it = f_it[f_it.notna()]
    return [_filas(F, "inv_aporte", VITAE, ap["_moneda"], ap["_venc"].dt.strftime("%Y-%m"), ap["_importe"]),
            _filas(F, "inv_int", VITAE, it["_moneda"], f_it.dt.strftime("%Y-%m"), it["_importe"])]


def hechos(dfs: dict[str, pd.DataFrame], preparadores: dict[str, Callable] | None = None,
           hoy: pd.Timestamp | None = None) -> tuple[pd.DataFrame, dict[str, str]]:
    """Todos los módulos → una tabla larga de hechos mensuales. → (hechos, errores por área)."""
    hoy = (hoy or pd.Timestamp.today()).normalize()
    p = preparadores or {}
    g = dfs.get
    err: dict[str, str] = {}
    partes: list[pd.DataFrame] = []
    partes += _seguro("Prácticas VMR", lambda: _practicas(g("facturacion_vmr"), VMR), err)
    partes += _seguro("Prácticas VM", lambda: _practicas(g("facturacion_vm"), VM), err)
    partes += _seguro("Facturación VMR", lambda: _arca(g("arca_vmr"), VMR), err)
    partes += _seguro("Facturación VM", lambda: _arca(g("arca_vm"), VM), err)
    for t, (nombre, _) in CAJAS.items():
        partes += _seguro(nombre, lambda t=t: _caja(g(t), t), err)
    partes += _seguro("Caja Administración", lambda: _caja_recepcion(g("caja_administracion"), "caja_administracion"), err)
    partes += _seguro("Caja Quirófano", lambda: _caja_recepcion(g("caja_quirofano"), "caja_quirofano"), err)
    partes += _seguro("Proveedores VMR", lambda: _proveedores(g("cuenta_corriente_vmr"), VMR), err)
    partes += _seguro("Proveedores VM", lambda: _proveedores(g("cuenta_corriente_vm"), VM), err)
    partes += _seguro("Honorarios médicos", lambda: _honorarios(g("honorarios_medicos"), p.get("honorarios")), err)
    partes += _seguro("Deudas Impositivas VMR", lambda: _impuestos(g("deudas_impositivas_vmr"), VMR), err)
    partes += _seguro("Deudas Impositivas VM", lambda: _impuestos(g("deudas_impositivas_vm"), VM), err)
    partes += _seguro("Planes de pagos y préstamos", lambda: _planes(g("planes_pagos_prestamos")), err)
    partes += _seguro("Gastos comunes", lambda: _gastos_comunes(g("gastos_comunes")), err)
    partes += _seguro("Agenda Quirófano", lambda: _agenda(g("agenda_quirofano"), hoy), err)
    partes += _seguro("Criopreservación", lambda: _crio(g("criopreservacion"), g("crio_movimientos")), err)
    partes += _seguro("Medicamentos Fertilidad", lambda: _medicamentos(g("med_movimientos")), err)
    partes += _seguro("Farmacia", lambda: _farmacia(g("farmacia_movimientos")), err)
    partes += _seguro("Gine Vitae", lambda: _gine(g("gine_vitae"), p.get("gine")), err)
    partes += _seguro("Mamografía", lambda: _mamografia(g("mamografia")), err)
    partes += _seguro("Valores Alquileres", lambda: _alquileres(g("valores_alquileres")), err)
    partes += _seguro("Inversiones", lambda: _inversiones(g("inversiones"), g("inversiones_movimientos")), err)
    partes = [x for x in partes if isinstance(x, pd.DataFrame) and not x.empty]
    h = _agrupar(pd.concat(partes, ignore_index=True)) if partes else pd.DataFrame(columns=HECHO)
    h = h[h["mes"] <= str(pd.Period(hoy, freq="M"))].reset_index(drop=True)
    return h, err


# ---------------------------------------------------------------------------
# Saldos a una fecha (cierre de un mes)
# ---------------------------------------------------------------------------
def _fin_mes(mes: str) -> pd.Timestamp:
    return pd.Period(mes, freq="M").end_time.normalize()


def saldos(dfs: dict[str, pd.DataFrame], mes: str, preparadores: dict[str, Callable] | None = None,
           errores: dict[str, str] | None = None) -> pd.DataFrame:
    """Deuda y plata disponible al cierre de ``mes``. Mismas columnas que los hechos (mes = ``mes``)."""
    p = preparadores or {}
    g = dfs.get
    err = errores if errores is not None else {}
    D = _fin_mes(mes)
    partes: list[pd.DataFrame] = []

    def cajas() -> list[pd.DataFrame]:
        from vitae.modulos import caja as cj

        out = []
        for tabla, (nombre, empresa) in CAJAS.items():
            df = g(tabla)
            if _vacio(df):
                continue
            d = cj.preparar(df, dolar_por_texto=tabla == "caja_vmr")
            meses_con = [x for x in d["_mes"] if x != cj.SIN_FECHA]
            if not meses_con or min(meses_con) > mes:
                continue  # todavía no se usaba esa caja
            for mon in ("ARS", "USD"):
                v = cj.saldo_al_cierre(d, mes, mon)
                if abs(v) > 0.004:
                    out.append(_filas("Cajas y bancos", "disp", empresa, mon, [mes], [v]))
                    out.append(_filas("Cajas y bancos", "disp", empresa, mon, [mes], [v], "Caja", [nombre]))
        return out

    def recepcion() -> list[pd.DataFrame]:
        out = []
        for tabla, empresa in (("caja_administracion", VMR), ("caja_quirofano", VM)):
            df = g(tabla)
            if _vacio(df):
                continue
            if tabla == "caja_quirofano":
                from vitae.modulos import caja_quirofano as cx
            else:
                from vitae.modulos import caja_administracion as cx
            d = cx.preparar(df)
            for mon in ("ARS", "USD"):
                v = cx.saldo(d, mon, hasta=D + pd.Timedelta(days=1))
                if hasattr(cx, "PROFESIONALES"):  # la plata de los profesionales no es disponible de VMR
                    v -= cx.saldo(d, mon, hasta=D + pd.Timedelta(days=1), rubro=cx.PROFESIONALES)
                if abs(v) > 0.004:
                    out.append(_filas("Caja Administración / Quirófano", "disp_recep", empresa, mon, [mes], [v],
                                      "Caja", [cx.NOMBRE]))
                    out.append(_filas("Caja Administración / Quirófano", "disp_recep", empresa, mon, [mes], [v]))
        return out

    def deuda_cortes() -> list[pd.DataFrame]:
        from vitae.modulos import deuda_total as dtm

        df = g("deuda_total_cortes")
        if _vacio(df):
            return []
        d = dtm.deuda(dtm.preparar(df))
        cs = [c for c in sorted(set(d["corte"])) if re.fullmatch(r"\d{4}-\d{2}", str(c)) and c <= mes]
        if not cs:
            return []
        c = cs[-1]
        if (pd.Period(mes, freq="M") - pd.Period(c, freq="M")).n > 2:
            return []  # el último corte es muy viejo para esa fecha
        x = d[d["corte"] == c]
        emp = x["empresa"].map(lambda e: e if e in (VMR, VM) else VITAE)
        return [_filas("Deuda total", "deuda", emp, x["moneda"], [mes] * len(x), x["_importe"]),
                _filas("Deuda total", "deuda", emp, x["moneda"], [mes] * len(x), x["_importe"], "Grupo", x["grupo"])]

    def proveedores() -> list[pd.DataFrame]:
        from vitae.modulos import cuenta_corriente as ccm

        out = []
        for tabla, empresa in (("cuenta_corriente_vmr", VMR), ("cuenta_corriente_vm", VM)):
            df = g(tabla)
            if _vacio(df):
                continue
            d = ccm.normalizar(df)
            d = d[(d["tipo"] == "A pagar") & d["_fecha"].notna() & (d["_fecha"] <= D)]
            if d.empty:
                continue
            # Pagada después de esa fecha: a esa fecha se debía toda. Si no, lo que dice hoy (el saldo).
            pago_despues = d["_pago"].notna() & (d["_pago"] > D)
            debe = d["monto"].where(pago_despues, d["saldo"]).clip(lower=0)
            out.append(_filas("Proveedores", "deuda_prov", empresa, d["moneda"], [mes] * len(d), debe))
        return out

    def impuestos() -> list[pd.DataFrame]:
        from vitae.modulos import deudas_impositivas as di

        out = []
        for tabla, empresa in (("deudas_impositivas_vmr", VMR), ("deudas_impositivas_vm", VM)):
            df = g(tabla)
            if _vacio(df):
                continue
            d = di.normalizar(df)
            d = d[d["periodo"].astype(str).str.fullmatch(r"\d{4}-\d{2}") & (d["periodo"] <= mes)]
            if d.empty:
                continue
            fp = pd.to_datetime(d["fecha_pago"].map(_txt), dayfirst=True, errors="coerce")
            pago_hasta = fp.where(fp.notna(), d["_vto"])  # sin fecha de pago: al vencimiento
            pagado = d["importe_pagado"].where(pago_hasta.notna() & (pago_hasta <= D), 0.0)
            debe = (d["deuda_total"] - pagado).clip(lower=0)
            out.append(_filas("Deudas impositivas", "deuda_imp", empresa, "ARS", [mes] * len(d), debe))
            out.append(_filas("Deudas impositivas", "deuda_imp", empresa, "ARS", [mes] * len(d), debe, "Sección",
                              d["seccion"]))
        return out

    def planes() -> list[pd.DataFrame]:
        from vitae.modulos import planes as pl

        df = g("planes_pagos_prestamos")
        if _vacio(df):
            return []
        c = pl.cuotas(pl.normalizar(df))
        c = c[c["periodo"].astype(str).str.fullmatch(r"\d{4}-\d{2}")]
        if c.empty or c["periodo"].min() > mes:
            return []
        pend = c[(c["periodo"] > mes) | (c["estado"] != pl.PAGADA)]
        emp = pend["empresa"].map(lambda e: e if e in (VMR, VM) else VITAE)
        return [_filas("Planes y préstamos", "deuda_planes", emp, "ARS", [mes] * len(pend),
                       pend["importe_cuota"].map(numero))]

    def honorarios() -> list[pd.DataFrame]:
        prep = p.get("honorarios")
        df = g("honorarios_medicos")
        if _vacio(df) or prep is None:
            return []
        data, _ = prep(df)
        if data is None or data.empty:
            return []
        f = pd.to_datetime(data["_fecha"], errors="coerce")
        d = data[f.notna() & (f <= D)]
        if d.empty:
            return []
        fp = pd.to_datetime(d["_fecha_pago"], errors="coerce")
        pagado = d["_pagado"].where(fp.isna() | (fp <= D), 0.0)
        debe = (d["_honorario"] - pagado).clip(lower=0)
        return [_filas("Honorarios", "deuda_hon", d["_empresa"].map(_empresa), "ARS", [mes] * len(d), debe)]

    def inversiones() -> list[pd.DataFrame]:
        from vitae.modulos import inversiones as iv

        if _vacio(g("inversiones")) or _vacio(g("inversiones_movimientos")):
            return []
        _, mov = iv.preparar(g("inversiones"), g("inversiones_movimientos"))
        x = mov[mov["_venc"].notna() & (mov["_venc"] <= D) & mov["tipo"].isin([iv.APORTE, iv.DEVOLUCION])]
        if iv.DEVOLUCION in set(x["tipo"]):
            x = x[(x["tipo"] == iv.APORTE) | x["_pagado"]]
        signo = np.where(x["tipo"] == iv.APORTE, 1.0, -1.0)
        return [_filas("Inversiones", "inv_capital", VITAE, x["_moneda"], [mes] * len(x), x["_importe"] * signo)]

    for nombre, fn in (("Cajas y bancos", cajas), ("Cajas de recepción", recepcion), ("Deuda total", deuda_cortes),
                       ("Proveedores (saldo)", proveedores), ("Deudas impositivas (saldo)", impuestos),
                       ("Planes (saldo)", planes), ("Honorarios (saldo)", honorarios),
                       ("Inversiones (capital)", inversiones)):
        partes += _seguro(nombre, fn, err)
    partes = [x for x in partes if isinstance(x, pd.DataFrame) and not x.empty]
    return _agrupar(pd.concat(partes, ignore_index=True)) if partes else pd.DataFrame(columns=HECHO)


# ---------------------------------------------------------------------------
# Comparación
# ---------------------------------------------------------------------------
@dataclass
class Periodo:
    anio: int
    hasta: int  # último mes incluido (1–12)

    @property
    def meses(self) -> list[str]:
        return [f"{self.anio:04d}-{m:02d}" for m in range(1, self.hasta + 1)]

    @property
    def anterior(self) -> "Periodo":
        return Periodo(self.anio - 1, self.hasta)

    @property
    def fin(self) -> str:
        return f"{self.anio:04d}-{self.hasta:02d}"

    @property
    def inicio_saldo(self) -> str:
        """El saldo «al empezar» = el cierre del mes anterior al primero (31/12 del año anterior)."""
        return f"{self.anio - 1:04d}-12"

    @property
    def texto(self) -> str:
        return periodo_txt(self.anio, self.hasta)


def periodo_por_defecto(hoy: pd.Timestamp | None = None, anio: int | None = None) -> Periodo:
    """Años cerrados: el año entero. El año en curso: hasta el último mes cerrado."""
    hoy = (hoy or pd.Timestamp.today()).normalize()
    anio = anio or hoy.year
    if anio < hoy.year:
        return Periodo(anio, 12)
    ult = pd.Period(hoy, freq="M") - 1
    if ult.year < anio:
        return Periodo(anio, 1)
    return Periodo(anio, ult.month)


def _convertir(h: pd.DataFrame, ind: Indices, ref: str) -> pd.DataFrame:
    """Suma columnas: real (pesos de ``ref``), usd (dólares) y ok_real / ok_usd."""
    x = h.copy()
    meses = sorted(set(x["mes"]))
    fac = {m: ind.factor(m, ref) for m in meses}
    dol = {m: ind.cotizacion(m) for m in meses}
    es_ars = x["moneda"] == "ARS"
    es_usd = x["moneda"] == "USD"
    f = x["mes"].map(fac)
    d = x["mes"].map(dol)
    x["real"] = np.where(es_ars & f.notna(), x["valor"] * f.fillna(0).astype(float), np.nan)
    x["usd"] = np.where(es_ars & d.notna(), x["valor"] / d.fillna(1).astype(float),
                        np.where(es_usd, x["valor"], np.nan))
    x["ok_real"] = ~es_ars | f.notna()
    x["ok_usd"] = ~es_ars | d.notna()
    return x


def _con_total(t: pd.DataFrame, claves: list[str], valores: list[str]) -> pd.DataFrame:
    """Agrega la fila «Total» (suma de todas las empresas) por indicador, moneda, dim y clave."""
    if t.empty:
        return t
    sin_emp = [c for c in claves if c != "empresa"]
    tot = t.groupby(sin_emp, as_index=False, dropna=False).agg({**{v: "sum" for v in valores},
                                                                **{c: "min" for c in ("ok_real", "ok_usd")
                                                                   if c in t.columns}})
    for v in valores:  # NaN si todo era NaN
        if v.endswith("_real") or v.endswith("_usd"):
            nn = t.groupby(sin_emp, dropna=False)[v].apply(lambda s: s.notna().any()).reset_index(drop=True)
            tot.loc[~nn.values, v] = np.nan
    tot["empresa"] = TOTAL
    return pd.concat([t, tot[t.columns]], ignore_index=True)


def comparar(h: pd.DataFrame, s_ini: pd.DataFrame, s_fin: pd.DataFrame, per: Periodo, ind: Indices) -> pd.DataFrame:
    """Una fila por indicador × empresa × moneda × dim × clave con el período y el anterior en pesos,
    pesos de ``ref`` y dólares, y la variación de cada uno."""
    ref = ind.ref_real(per.fin)
    claves = ["ind", "empresa", "moneda", "dim", "clave"]
    act, ant = per.meses, per.anterior.meses
    filas = []
    if not h.empty:
        x = _convertir(h[h["mes"].isin(act + ant)], ind, ref)
        x["_p"] = np.where(x["mes"].isin(act), "act", "ant")
        g = x.groupby(claves + ["_p"], as_index=False, dropna=False).agg(
            valor=("valor", "sum"), real=("real", lambda s: s.sum(min_count=1)), usd=("usd", lambda s: s.sum(min_count=1)),
            ok_real=("ok_real", "min"), ok_usd=("ok_usd", "min"))
        filas.append(g)
    # Saldos: «act» = al terminar el período; «ant» = al empezar (el cierre del año anterior).
    for s, p in ((s_fin, "act"), (s_ini, "ant")):
        if s is not None and not s.empty:
            x = _convertir(s, ind, ref)
            x["_p"] = p
            filas.append(x[claves + ["_p", "valor", "real", "usd", "ok_real", "ok_usd"]])
    if not filas:
        return pd.DataFrame(columns=claves + ["act", "ant", "act_real", "ant_real", "act_usd", "ant_usd"])
    todo = pd.concat(filas, ignore_index=True)
    suma = lambda s: s.sum(min_count=1)  # noqa: E731  (todo vacío = sin dato, no 0)
    out = todo[claves].drop_duplicates().reset_index(drop=True)
    for p in ("act", "ant"):
        g = todo[todo["_p"] == p].groupby(claves, as_index=False, dropna=False).agg(
            **{p: ("valor", "sum"), f"{p}_real": ("real", suma), f"{p}_usd": ("usd", suma)})
        out = out.merge(g, on=claves, how="left")
    ok = todo.groupby(claves, dropna=False)[["ok_real", "ok_usd"]].min().reset_index()
    out = out.merge(ok, on=claves, how="left")
    # Un lado sin movimientos vale 0 (no «sin dato») si el otro se pudo convertir.
    for p in ("act", "ant"):
        for k in ("real", "usd"):
            otro = "ant" if p == "act" else "act"
            vacio = out[p].isna() & out[f"{otro}_{k}"].notna()
            out.loc[vacio, f"{p}_{k}"] = 0.0
    out[["act", "ant"]] = out[["act", "ant"]].fillna(0.0)
    out.loc[~out["ok_real"].astype(bool), ["act_real", "ant_real"]] = np.nan
    out.loc[~out["ok_usd"].astype(bool), ["act_usd", "ant_usd"]] = np.nan
    out = out[(out["act"].abs() > 0.004) | (out["ant"].abs() > 0.004)]
    out = _con_total(out, claves, ["act", "ant", "act_real", "ant_real", "act_usd", "ant_usd"])
    for a, b, v in (("act", "ant", "var"), ("act_real", "ant_real", "var_real"), ("act_usd", "ant_usd", "var_usd")):
        out[v] = [(_var(x, y)) for x, y in zip(out[a], out[b])]
    # Para cantidades y dólares no hay «real»: la variación real es la de la cantidad / dólares.
    es_n = out["moneda"] == "n"
    out.loc[es_n, "var_real"] = out.loc[es_n, "var"]
    es_usd = out["moneda"] == "USD"
    out.loc[es_usd, "var_real"] = out.loc[es_usd, "var"]
    out["area"] = out["ind"].map(lambda i: INDICADORES[i].area if i in INDICADORES else "")
    out["nombre"] = out["ind"].map(lambda i: INDICADORES[i].nombre if i in INDICADORES else i)
    orden_ind = {k: n for n, k in enumerate(INDICADORES)}
    orden_emp = {VMR: 0, VM: 1, VITAE: 2, TOTAL: 3}
    out["_o1"] = out["ind"].map(orden_ind).fillna(999)
    out["_o2"] = out["empresa"].map(orden_emp).fillna(9)
    out = out.sort_values(["_o1", "dim", "_o2", "act"], ascending=[True, True, True, False]).drop(columns=["_o1", "_o2"])
    return out.reset_index(drop=True)


def _var(a: Any, b: Any) -> float | None:
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return None
    if np.isnan(a) or np.isnan(b) or abs(b) < 0.005:
        return None
    return (a - b) / abs(b) * 100


def fila(c: pd.DataFrame, ind: str, empresa: str = TOTAL, moneda: str | None = None, dim: str = "",
         clave: str = "") -> dict[str, Any] | None:
    """La fila de un indicador (por defecto el total, en pesos o la moneda que tenga)."""
    if c.empty:
        return None
    x = c[(c["ind"] == ind) & (c["empresa"] == empresa) & (c["dim"] == dim) & (c["clave"] == clave)]
    if moneda:
        x = x[x["moneda"] == moneda]
    else:
        x = x.sort_values("moneda", key=lambda s: s.map({"ARS": 0, "n": 1, "USD": 2}))
    return x.iloc[0].to_dict() if len(x) else None


# ---------------------------------------------------------------------------
# Lecturas para la pantalla y el PDF
# ---------------------------------------------------------------------------
def ranking(c: pd.DataFrame, n: int = 6, minimo_pct: float = 3.0) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Lo que más subió y lo que más bajó de verdad (variación real; en cantidades, la de la cantidad).

    Entran los indicadores totales y sus aperturas importantes (obra social, procedimiento, rubro…) que pesan al
    menos ``minimo_pct`` % de su total. Para egresos y deudas, «subir» es malo: se ordena igual, por variación."""
    if c.empty:
        return [], []
    x = c[(c["empresa"] == TOTAL) & c["moneda"].isin(["ARS", "n"]) & c["var_real"].notna()].copy()
    if x.empty:
        return [], []
    tot = x[x["dim"] == ""].set_index(["ind", "moneda"])["act"].to_dict()
    tot_ant = x[x["dim"] == ""].set_index(["ind", "moneda"])["ant"].to_dict()

    def pesa(r: pd.Series) -> bool:
        if r["dim"] == "":
            return True
        if r["dim"] not in DIMS_RANKING:
            return False
        base = max(abs(tot.get((r["ind"], r["moneda"]), 0.0)), abs(tot_ant.get((r["ind"], r["moneda"]), 0.0)))
        return base > 0 and max(abs(r["act"]), abs(r["ant"])) / base * 100 >= minimo_pct

    x = x[x.apply(pesa, axis=1)]
    x = x[~x["ind"].isin(["caja_res", "arca_res", "mamo_res"])]  # un resultado puede cambiar de signo
    x = x[~x["clave"].isin(["Sin dato", "SIN OBRA SOCIAL", "SIN PROCEDIMIENTO", "SIN MÉDICO"])]
    # Una apertura que es casi todo el total repite lo mismo que el total: no se lista.
    if len(x):
        casi_todo = x.apply(lambda r: r["dim"] != "" and abs(r["act"]) >= 0.97 * abs(tot.get((r["ind"], r["moneda"]), 0.0))
                            and abs(r["ant"]) >= 0.97 * abs(tot_ant.get((r["ind"], r["moneda"]), 0.0)), axis=1)
        x = x[~casi_todo.astype(bool)]
    x = x[(x["ant"].abs() > 0) & (x["act"].abs() > 0) | (x["dim"] == "")]
    filas = x.to_dict("records")
    sube = sorted([f for f in filas if f["var_real"] > 0.5], key=lambda f: -f["var_real"])[:n]
    baja = sorted([f for f in filas if f["var_real"] < -0.5], key=lambda f: f["var_real"])[:n]
    return sube, baja


def precios(detalle: pd.DataFrame, per: Periodo, ind: Indices, minimo: int = 2) -> pd.DataFrame:
    """Precio promedio por obra social y procedimiento, este período contra el anterior, en pesos y en pesos de un
    mismo mes. Por obra social: el promedio ponderado por cantidad de los procedimientos que tiene en los dos."""
    cols = ["empresa", "obra_social", "procedimiento", "n_act", "n_ant", "precio_act", "precio_ant",
            "precio_act_real", "precio_ant_real", "var", "var_real", "facturado_act"]
    if detalle is None or detalle.empty:
        return pd.DataFrame(columns=cols)
    ref = ind.ref_real(per.fin)
    d = detalle[detalle["mes"].isin(per.meses + per.anterior.meses)].copy()
    if d.empty:
        return pd.DataFrame(columns=cols)
    d["_p"] = np.where(d["mes"].isin(per.meses), "act", "ant")
    fac = {m: ind.factor(m, ref) for m in set(d["mes"])}
    d["_f"] = d["mes"].map(fac)
    d["real"] = d["monto"] * d["_f"].astype(float)
    g = d.groupby(["empresa", "obra_social", "procedimiento", "_p"]).agg(
        n=("monto", "size"), monto=("monto", "sum"), real=("real", "sum"), sin_f=("_f", lambda s: s.isna().any()))
    g = g.unstack("_p")
    filas = []
    for (emp, os_, proc), r in g.iterrows():
        n_act, n_ant = r.get(("n", "act"), np.nan), r.get(("n", "ant"), np.nan)
        if not (n_act >= minimo and n_ant >= minimo):
            continue
        p_act, p_ant = r[("monto", "act")] / n_act, r[("monto", "ant")] / n_ant
        sin_f = bool(r.get(("sin_f", "act"), True)) or bool(r.get(("sin_f", "ant"), True))
        pr_act = np.nan if sin_f else r[("real", "act")] / n_act
        pr_ant = np.nan if sin_f else r[("real", "ant")] / n_ant
        filas.append({"empresa": emp, "obra_social": os_, "procedimiento": proc, "n_act": int(n_act), "n_ant": int(n_ant),
                      "precio_act": p_act, "precio_ant": p_ant, "precio_act_real": pr_act, "precio_ant_real": pr_ant,
                      "var": _var(p_act, p_ant), "var_real": _var(pr_act, pr_ant),
                      "facturado_act": float(r[("monto", "act")])})
    return pd.DataFrame(filas, columns=cols).sort_values("facturado_act", ascending=False).reset_index(drop=True)


def precios_por_obra(p: pd.DataFrame) -> pd.DataFrame:
    """Por obra social (y empresa): aumento de precio promedio ponderado por cantidad, nominal y real."""
    cols = ["empresa", "obra_social", "practicas", "var", "var_real", "facturado_act"]
    if p.empty:
        return pd.DataFrame(columns=cols)
    filas = []
    for (emp, os_), g in p.groupby(["empresa", "obra_social"]):
        w = g["n_act"].astype(float)
        var = float(np.average(g["var"].astype(float), weights=w)) if g["var"].notna().all() else None
        vr = g["var_real"].astype(float)
        var_real = float(np.average(vr, weights=w)) if vr.notna().all() else None
        filas.append({"empresa": emp, "obra_social": os_, "practicas": int(w.sum()), "var": var, "var_real": var_real,
                      "facturado_act": float(g["facturado_act"].sum())})
    return pd.DataFrame(filas, columns=cols).sort_values("facturado_act", ascending=False).reset_index(drop=True)


def cobertura(h: pd.DataFrame, anios: list[int], hoy: pd.Timestamp | None = None) -> pd.DataFrame:
    """Por área (fuente) y año: cuántos meses tienen datos. El año en curso, sobre los meses que ya pasaron."""
    hoy = (hoy or pd.Timestamp.today()).normalize()
    if h.empty:
        return pd.DataFrame()
    x = h[["fuente", "mes"]].drop_duplicates()
    x["anio"] = x["mes"].str[:4].astype(int)
    tabla = x.groupby(["fuente", "anio"])["mes"].nunique().unstack("anio").reindex(columns=anios).fillna(0).astype(int)
    tabla.index.name = "Área"
    return tabla


def meses_del_anio(anio: int, hoy: pd.Timestamp | None = None) -> int:
    """Meses cerrados del año (el año en curso: hasta el mes anterior a hoy)."""
    hoy = (hoy or pd.Timestamp.today()).normalize()
    if anio < hoy.year:
        return 12
    if anio > hoy.year:
        return 0
    return max(1, hoy.month - 1)


def anios_con_datos(h: pd.DataFrame, hoy: pd.Timestamp | None = None) -> list[int]:
    hoy = (hoy or pd.Timestamp.today()).normalize()
    if h.empty:
        return [hoy.year]
    a = sorted({int(m[:4]) for m in h["mes"] if m[:4].isdigit()})
    return [x for x in a if 2000 <= x <= hoy.year] or [hoy.year]


def por_anio(h: pd.DataFrame, saldos_cierre: dict[int, pd.DataFrame], anios: list[int], ind: Indices,
             inds: list[str], hoy: pd.Timestamp | None = None) -> pd.DataFrame:
    """Todos los años: un renglón por indicador × empresa (pesos, real y dólares por año)."""
    hoy = (hoy or pd.Timestamp.today()).normalize()
    fin = str(pd.Period(hoy, freq="M") - 1)
    ref = ind.ref_real(fin)
    filas = []
    for a in anios:
        meses = [f"{a:04d}-{m:02d}" for m in range(1, 13)]
        x = h[h["mes"].isin(meses) & h["ind"].isin(inds) & (h["dim"] == "")]
        s = saldos_cierre.get(a)
        if s is not None and not s.empty:
            x = pd.concat([x, s[s["ind"].isin(inds) & (s["dim"] == "")]], ignore_index=True)
        if x.empty:
            continue
        x = _convertir(x, ind, ref)
        g = x.groupby(["ind", "empresa", "moneda"], as_index=False).agg(
            valor=("valor", "sum"), real=("real", lambda s: s.sum(min_count=1)), usd=("usd", lambda s: s.sum(min_count=1)),
            ok_real=("ok_real", "min"), ok_usd=("ok_usd", "min"))
        g.loc[~g["ok_real"], "real"] = np.nan
        g.loc[~g["ok_usd"], "usd"] = np.nan
        g["anio"] = a
        filas.append(g)
    if not filas:
        return pd.DataFrame(columns=["ind", "empresa", "moneda", "anio", "valor", "real", "usd"])
    t = pd.concat(filas, ignore_index=True)
    tot = t.groupby(["ind", "moneda", "anio"], as_index=False).agg(
        valor=("valor", "sum"), real=("real", lambda s: s.sum(min_count=1)), usd=("usd", lambda s: s.sum(min_count=1)))
    tot["empresa"] = TOTAL
    t = pd.concat([t.drop(columns=["ok_real", "ok_usd"]), tot], ignore_index=True)
    return t


def mensual(h: pd.DataFrame, ind_: str, per: Periodo, ind: Indices, empresa: str = TOTAL,
            moneda: str = "ARS") -> pd.DataFrame:
    """Mes a mes de un indicador: este período y el anterior (pesos de ``ref``; cantidades tal cual)."""
    ref = ind.ref_real(per.fin)
    x = h[(h["ind"] == ind_) & (h["dim"] == "") & (h["moneda"] == moneda)]
    if empresa != TOTAL:
        x = x[x["empresa"] == empresa]
    x = x.groupby("mes", as_index=False)["valor"].sum()
    filas = []
    for k in range(1, per.hasta + 1):
        ma, mb = f"{per.anio:04d}-{k:02d}", f"{per.anio - 1:04d}-{k:02d}"
        va = float(x.loc[x["mes"] == ma, "valor"].sum())
        vb = float(x.loc[x["mes"] == mb, "valor"].sum())
        if moneda == "ARS":
            fa, fb = ind.factor(ma, ref), ind.factor(mb, ref)
            ra = va * fa if fa is not None else np.nan
            rb = vb * fb if fb is not None else np.nan
        else:
            ra, rb = va, vb
        filas.append({"mes": MESES_CORTOS[k - 1], "act": va, "ant": vb, "act_real": ra, "ant_real": rb})
    return pd.DataFrame(filas)


@dataclass
class Analisis:
    per: Periodo
    ind: Indices
    comparacion: pd.DataFrame
    hechos: pd.DataFrame
    precios: pd.DataFrame
    precios_obra: pd.DataFrame
    cobertura: pd.DataFrame
    anios: list[int]
    todos: pd.DataFrame
    errores: dict[str, str]
    ref: str
    inflacion_anual: float | None = None  # promedio del período contra promedio del anterior
    inflacion_punta: float | None = None  # cierre contra cierre (dic a dic)
    dolar_act: float | None = None
    dolar_ant: float | None = None
    sube: list[dict[str, Any]] = field(default_factory=list)
    baja: list[dict[str, Any]] = field(default_factory=list)


def analizar(dfs: dict[str, pd.DataFrame], indices_raw: pd.DataFrame | None, *, anio: int | None = None,
             hasta: int | None = None, dolar: str = "oficial", preparadores: dict[str, Callable] | None = None,
             hoy: pd.Timestamp | None = None, h: pd.DataFrame | None = None,
             errores: dict[str, str] | None = None) -> Analisis:
    """Todo el análisis del período (año elegido contra el anterior)."""
    hoy = (hoy or pd.Timestamp.today()).normalize()
    err: dict[str, str] = dict(errores or {})
    if h is None:
        h, e = hechos(dfs, preparadores, hoy)
        err.update(e)
    per = periodo_por_defecto(hoy, anio)
    if hasta:
        per = Periodo(per.anio, max(1, min(12, int(hasta))))
    ind = Indices(indices_raw if isinstance(indices_raw, pd.DataFrame) else pd.DataFrame(), dolar=dolar)
    s_fin = saldos(dfs, per.fin, preparadores, err)
    s_ini = saldos(dfs, per.inicio_saldo, preparadores, err)
    comp = comparar(h, s_ini, s_fin, per, ind)
    det = pd.concat([_seguro_df(lambda: detalle_precios(dfs.get("facturacion_vmr"), VMR)),
                     _seguro_df(lambda: detalle_precios(dfs.get("facturacion_vm"), VM))], ignore_index=True)
    pr = precios(det, per, ind)
    anios = anios_con_datos(h, hoy)
    cierre: dict[int, pd.DataFrame] = {}
    for a in anios:
        mes_c = f"{a:04d}-12" if a < hoy.year else str(pd.Period(hoy, freq="M") - 1)
        cierre[a] = saldos(dfs, mes_c, preparadores, err) if mes_c[:4] == str(a) else pd.DataFrame(columns=HECHO)
    todos = por_anio(h, cierre, anios, ind, list(INDICADORES), hoy)
    a = Analisis(per=per, ind=ind, comparacion=comp, hechos=h, precios=pr, precios_obra=precios_por_obra(pr),
                 cobertura=cobertura(h, anios, hoy), anios=anios, todos=todos, errores=err, ref=ind.ref_real(per.fin))
    a.inflacion_anual = ind.inflacion_promedios(per.anterior.meses, per.meses)
    a.inflacion_punta = ind.inflacion_entre(per.anterior.fin, per.fin)
    da = [ind.cotizacion(m) for m in per.meses]
    db = [ind.cotizacion(m) for m in per.anterior.meses]
    a.dolar_act = float(np.mean([v for v in da if v])) if any(da) else None
    a.dolar_ant = float(np.mean([v for v in db if v])) if any(db) else None
    a.sube, a.baja = ranking(comp)
    return a


def _seguro_df(fn: Callable[[], pd.DataFrame]) -> pd.DataFrame:
    try:
        return fn()
    except Exception:
        return pd.DataFrame(columns=["empresa", "mes", "obra_social", "procedimiento", "monto"])


# ---------------------------------------------------------------------------
# Formatos (los usan la pantalla y el PDF)
# ---------------------------------------------------------------------------
def dinero(v: Any, moneda: str = "ARS", dec: int = 0) -> str:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return "—"
    if np.isnan(n):
        return "—"
    signo = "-" if n < 0 else ""
    t = f"{abs(n):,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if moneda == "USD":
        return f"{signo}US$ {t}"
    if moneda == "n":
        if dec == 0 and abs(n) < 1000 and abs(n - round(n)) > 0.04:
            t = f"{abs(n):,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")
        return f"{signo}{t}"
    return f"{signo}$ {t}"


def corto(v: Any, moneda: str = "ARS") -> str:
    """$ 12,3 M · US$ 4,5 mil · 1.234."""
    try:
        n = float(v)
    except (TypeError, ValueError):
        return "—"
    if np.isnan(n):
        return "—"
    if moneda == "n":
        return dinero(n, "n", 1 if abs(n) < 100 and n != int(n) else 0)
    pre = "US$ " if moneda == "USD" else "$ "
    a = abs(n)
    signo = "-" if n < 0 else ""
    if a >= 1e9:
        t = f"{a / 1e9:,.2f} mil M"
    elif a >= 1e6:
        t = f"{a / 1e6:,.1f} M"
    elif a >= 1e4:
        t = f"{a / 1e3:,.0f} mil"
    else:
        t = f"{a:,.0f}"
    t = t.replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{signo}{pre}{t}"


def pct(v: Any, signo: bool = True) -> str:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return "—"
    if np.isnan(n):
        return "—"
    t = f"{abs(n):,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if not signo:
        return f"{t} %"
    return f"{'+' if n > 0.05 else '−' if n < -0.05 else ''}{t} %"


def juicio(var: Any, sentido: int) -> str:
    """«bien» / «mal» / «igual» según si subir es bueno o malo para ese indicador."""
    try:
        n = float(var)
    except (TypeError, ValueError):
        return ""
    if np.isnan(n) or abs(n) < 1 or sentido == 0:
        return "igual"
    return "bien" if (n > 0) == (sentido > 0) else "mal"


def frase(f: dict[str, Any]) -> str:
    """«Facturado · OSDE (VMR+VM): +12,3 % real»."""
    i = INDICADORES.get(f["ind"])
    nombre = i.nombre if i else f["ind"]
    det = f" · {f['clave']}" if f.get("dim") else ""
    if f["moneda"] == "n":
        return f"{nombre}{det}: {pct(f['var'])} ({dinero(f['ant'], 'n')} → {dinero(f['act'], 'n')})"
    return f"{nombre}{det}: {pct(f['var_real'])} real ({pct(f['var'])} en pesos)"
