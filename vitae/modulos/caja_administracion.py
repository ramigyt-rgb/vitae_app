"""Caja Administración (VMR, sólo efectivo): lo que cobran las administrativas en recepción.

- Ingresos (con recibo de pago en PDF, numeración propia correlativa 0001, 0002…) y rendiciones de dinero
  a Ramiro, que son la única salida (en «Cargar» sólo hay ingresos; el tipo Egreso queda sólo para datos viejos).
  En Caja Quirófano (``CON_SALIDAS``) también hay salidas: pagos al personal de una cirugía de Agenda Quirófano
  (instrumentador/a, circulante, enfermera) y compras en efectivo a proveedores, con quién recibe y sin comprobante. Pesos y dólares por separado; los dólares llevan la cotización del día (a mano).
- **Rendición**: queda «pendiente de confirmar» hasta que rchar toca «Recibido»; recién ahí entra como
  ingreso en Caja VMR → Efectivo (con la referencia de la rendición). Confirmada, sólo rchar la cambia.
- Cada movimiento guarda quién lo cargó y cuándo, y la última modificación; todo cambio queda en el
  historial (``caja_administracion_historial``: antes / después). Nada se borra: se anula.
- **Medicación** (sólo VMR, dic-2026): los ingresos llevan rubro «Medicación» (los de Medicamentos Fertilidad, solos);
  la rendición lleva dos importes (general → Caja VMR · Efectivo; medicación → Efectivo Medicación).
- **Mercado Pago** (sólo VMR): con recibo, no es efectivo de la caja; queda pendiente hasta que Ramiro lo confirma
  y entra en Caja VMR → Mercado Pago (``[id]`` en observaciones).
- **Profesionales** (sólo Caja Administración; Ramiro, 4/12/2026): lo que se cobra para un profesional (su plata, no
  entra a Caja VMR) va como ingreso con recibo marcado «de» ese profesional, y sale con «Rendir a profesionales»
  (quién entregó, quién recibió y constancia en PDF para firmar). No va en la rendición a Ramiro ni toca Honorarios.
- **Histórico** (Excel de ingresos de antes): cuenta para el análisis mes a mes, nunca para el saldo.
  Al importarlo, los recibos se renumeran por fecha.
"""
from __future__ import annotations

import io
import re
import unicodedata
import uuid
from datetime import date, datetime
from typing import Any, Callable

import pandas as pd

# Otra caja igual (Caja Quirófano) carga este mismo archivo con sus datos en _CFG_CAJA (ver caja_quirofano.py).
_CFG: dict[str, Any] = dict(globals().get("_CFG_CAJA") or {})
NOMBRE = _CFG.get("nombre", "Caja Administración")
TABLA = _CFG.get("tabla", "caja_administracion")
TABLA_HISTORIAL = _CFG.get("tabla_historial", "caja_administracion_historial")
TABLA_CAJA_VMR = _CFG.get("tabla_destino", "caja_vmr")  # adonde entra la rendición cuando se confirma
DESTINO = _CFG.get("destino", "Caja VMR")
DESTINO_LARGO = _CFG.get("destino_largo", "Caja VMR → Efectivo")
EDITORES_TOTALES = set(_CFG.get("editores", {"rchar"}))  # confirman rendiciones y ven todo
QUIEN = _CFG.get("quien", "Ramiro")  # a quién se le rinde
EMPRESA = _CFG.get("empresa", "Vitae Medicina Reproductiva")
PREFIJO_ID = _CFG.get("prefijo_id", "CA")
K = _CFG.get("clave", "ca")  # prefijo de las claves de pantalla

INGRESO, EGRESO, RENDICION = "Ingreso", "Egreso", f"Rendición a {QUIEN}"
CON_PROFESIONALES = not _CFG  # sólo Caja Administración
RENDICION_PROF = "Rendición a profesional"
TIPOS = [INGRESO, EGRESO, RENDICION] + ([RENDICION_PROF] if CON_PROFESIONALES else [])
PROFESIONALES = "Profesionales"
TABLA_HONORARIOS = "honorarios_medicos"  # de ahí salen los nombres de los médicos
MONEDAS = ["ARS", "USD"]
PENDIENTE, CONFIRMADA = "Pendiente de confirmar", "Confirmada"
ACTIVO, ANULADO = "Activo", "Anulado"
CONCEPTO_RENDICION_VMR = _CFG.get("concepto_rendicion", "RENDICIÓN CAJA ADMINISTRACIÓN")
# Sólo Caja Administración (VMR; Ramiro, dic-2026): el efectivo de medicación va aparte (rubro «Medicación») y la
# rendición lleva dos importes (general → Caja VMR · Efectivo; medicación → Efectivo Medicación). Los cobros por
# Mercado Pago llevan recibo, no son efectivo y quedan pendientes hasta que Ramiro confirma → Caja VMR · Mercado Pago.
CON_MEDICACION = bool(_CFG.get("medicacion", not _CFG))
MEDICACION, GENERAL = "Medicación", "General"
EFECTIVO, MERCADO_PAGO = "Efectivo", "Mercado Pago"
MEDIOS = [EFECTIVO, MERCADO_PAGO] if CON_MEDICACION else [EFECTIVO]
# Sólo Caja Quirófano (Ramiro, dic-2026): además de la rendición, salen pagos al personal (con la cirugía de
# Agenda Quirófano si se quiere) y compras en efectivo a proveedores (no tocan Proveedores VM). Sin comprobante.
CON_SALIDAS = bool(_CFG.get("salidas", False))
TIPOS_SALIDA = ["Instrumentador/a", "Circulante", "Enfermera", "Proveedor", "Otro"]
PERSONAL = TIPOS_SALIDA[:3]
SIN_CIRUGIA = "No está en la agenda"
TABLA_AGENDA = "agenda_quirofano"

COLUMNAS = ["id", "numero_recibo", "fecha", "tipo", "paciente", "dni", "concepto", "moneda", "importe",
            "cotizacion", "observaciones", "historico", "estado", "motivo_anulacion", "rendicion_estado",
            "rendicion_confirmada_por", "rendicion_confirmada_el", "creado_por", "creado_el", "modificado_por",
            "modificado_el", "rubro", "medio", "importe_medicacion", "mp_estado", "mp_confirmado_por",
            "mp_confirmado_el", "pagado_a", "tipo_salida", "cirugia", "profesional", "recibio", "numero_constancia"]
COL_HISTORIAL = ["fecha_hora", "usuario", "id", "numero_recibo", "accion", "campo", "antes", "despues"]
EDITABLES = ["fecha", "paciente", "dni", "concepto", "moneda", "importe", "cotizacion", "observaciones", "rubro",
             "importe_medicacion", "pagado_a", "tipo_salida", "cirugia", "profesional", "recibio"]
NOMBRES = {"fecha": "Fecha", "paciente": "Paciente", "dni": "DNI", "concepto": "Concepto", "moneda": "Moneda",
           "importe": "Importe", "cotizacion": "Cotización", "observaciones": "Observaciones", "tipo": "Tipo",
           "estado": "Estado", "rendicion_estado": "Rendición", "numero_recibo": "N° recibo", "rubro": "Rubro",
           "importe_medicacion": "Medicación", "pagado_a": "Quién recibe", "tipo_salida": "Tipo de salida",
           "cirugia": "Cirugía", "profesional": "Profesional", "recibio": "Recibió"}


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
    t = str(v).strip()
    return "" if t.lower() in {"nan", "none", "nat"} else t


def _norm(v: Any) -> str:
    t = unicodedata.normalize("NFKD", _txt(v).lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def numero(v: Any) -> float:
    """$ 1.234,56 / 1234.56 / 1,234.56 → float."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return 0.0 if pd.isna(v) else float(v)
    t = _txt(v).replace("$", "").replace("US", "").replace("u$s", "").replace(" ", "")
    if not t:
        return 0.0
    neg = t.startswith("-") or (t.startswith("(") and t.endswith(")"))
    t = t.strip("-()")
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(",", ".") if len(t.split(",")[-1]) != 3 else t.replace(",", "")
    elif t.count(".") > 1 or (t.count(".") == 1 and len(t.split(".")[-1]) == 3 and len(t.split(".")[0]) <= 3
                              and t.split(".")[0] not in {"0", ""}):
        t = t.replace(".", "")
    try:
        x = float(t)
    except ValueError:
        return 0.0
    return -x if neg else x


def fecha(v: Any) -> pd.Timestamp:
    if isinstance(v, (date, datetime, pd.Timestamp)):
        return pd.Timestamp(v).normalize() if pd.notna(v) else pd.NaT
    if isinstance(v, (int, float)) and not isinstance(v, bool) and not pd.isna(v) and 20000 < float(v) < 80000:
        return (pd.Timestamp("1899-12-30") + pd.Timedelta(days=float(v))).normalize()  # fecha de Excel
    t = _txt(v)
    if not t:
        return pd.NaT
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", t)
    if m:
        try:
            return pd.Timestamp(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            return pd.NaT
    m = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", t)
    if m:
        anio = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        try:
            return pd.Timestamp(anio, int(m[2]), int(m[1]))
        except ValueError:
            return pd.NaT
    return pd.NaT


def _iso(v: Any) -> str:
    f = fecha(v)
    return "" if pd.isna(f) else f.strftime("%Y-%m-%d")


def _ahora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _si(v: Any) -> bool:
    return _norm(v) in {"true", "1", "si", "s", "yes", "x"}


def dinero(v: float, moneda: str = "ARS") -> str:
    x = float(v or 0)
    s = f"{abs(x):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if x < 0 else "") + ("US$ " if moneda == "USD" else "$ ") + s


def nro(n: Any) -> str:
    """Número de recibo con 5 dígitos, como la planilla de recibos (00226)."""
    try:
        return f"{int(float(n)):05d}"
    except (TypeError, ValueError):
        return ""


def normalizar(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    if len(x.columns) == 1 and _norm(x.columns[0]) == "sin datos":
        x = pd.DataFrame()
    for c in COLUMNAS:
        if c not in x.columns:
            x[c] = ""
    x = x[COLUMNAS + [c for c in x.columns if c not in COLUMNAS]].astype(object)
    x = x.where(pd.notnull(x), "")
    for c in x.columns:
        x[c] = x[c].map(_txt)
    x = x[(x["id"] != "") | (x["importe"] != "")].reset_index(drop=True)
    sin = x["id"] == ""
    if sin.any():
        x.loc[sin, "id"] = [f"{PREFIJO_ID}-{uuid.uuid4().hex[:10].upper()}" for _ in range(int(sin.sum()))]
    x.loc[x["estado"] == "", "estado"] = ACTIVO
    x.loc[x["tipo"] == "", "tipo"] = INGRESO
    x.loc[x["moneda"] == "", "moneda"] = "ARS"
    return x


def preparar(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = normalizar(raw)
    x["_fecha"] = pd.to_datetime(x["fecha"].map(fecha), errors="coerce")
    x["_mes"] = pd.Series([str(f.to_period("M")) if pd.notna(f) else "" for f in x["_fecha"]], index=x.index, dtype=object)
    x["_importe"] = x["importe"].map(numero).abs().astype(float)
    x["_cotizacion"] = x["cotizacion"].map(numero).astype(float)
    x["_historico"] = x["historico"].map(_si).astype(bool)
    x["_activo"] = (x["estado"] != ANULADO).astype(bool)
    x["_mp"] = (x["medio"] == MERCADO_PAGO).astype(bool)  # cobro por Mercado Pago: no es efectivo de la caja
    x["_medicacion"] = (x["rubro"] == MEDICACION).astype(bool)
    x["_ingreso"] = x["_importe"].where((x["tipo"] == INGRESO) & x["_activo"] & ~x["_mp"], 0.0)
    x["_egreso"] = x["_importe"].where(x["tipo"].isin([EGRESO, RENDICION, RENDICION_PROF]) & x["_activo"], 0.0)
    x["_ingreso_med"] = x["_ingreso"].where(x["_medicacion"], 0.0)
    x["_egreso_med"] = x["importe_medicacion"].map(numero).abs().astype(float).where(
        (x["tipo"] == RENDICION) & x["_activo"], 0.0).clip(upper=x["_egreso"])
    x["_prof"] = (x["profesional"] != "").astype(bool)
    x["_ingreso_prof"] = x["_ingreso"].where(x["_prof"], 0.0)
    x["_egreso_prof"] = x["_egreso"].where(x["tipo"] == RENDICION_PROF, 0.0)
    x["_en_pesos"] = x["_importe"].where(x["moneda"] != "USD", x["_importe"] * x["_cotizacion"])
    x["_orden"] = range(len(x))
    return x


# ---------------------------------------------------------------------------
# Saldo y análisis
# ---------------------------------------------------------------------------
def caja_real(d: pd.DataFrame) -> pd.DataFrame:
    """Lo que cuenta para el saldo: no histórico y no anulado."""
    return d[~d["_historico"] & d["_activo"]]


def saldo(d: pd.DataFrame, moneda: str = "ARS", hasta: pd.Timestamp | None = None, rubro: str | None = None) -> float:
    """Efectivo en caja; ``rubro`` = MEDICACION (lo de medicación sin rendir), PROFESIONALES (lo cobrado para
    profesionales y todavía no entregado) o GENERAL (el resto: lo que se rinde a Ramiro)."""
    r = caja_real(d)
    r = r[r["moneda"] == moneda]
    if hasta is not None:
        r = r[r["_fecha"] < hasta]
    total = float(r["_ingreso"].sum() - r["_egreso"].sum())
    med = float(r["_ingreso_med"].sum() - r["_egreso_med"].sum())
    prof = float(r["_ingreso_prof"].sum() - r["_egreso_prof"].sum())
    return round(med if rubro == MEDICACION else prof if rubro == PROFESIONALES
                 else total - med - prof if rubro == GENERAL else total, 2)


def a_rendir_profesionales(d: pd.DataFrame) -> pd.DataFrame:
    """Por profesional y moneda: lo cobrado para él, lo entregado y lo que falta entregar."""
    cols = ["profesional", "moneda", "cobrado", "entregado", "pendiente", "cobros", "ultima_entrega"]
    r = caja_real(d)
    r = r[r["_prof"]]
    if r.empty:
        return pd.DataFrame(columns=cols)
    filas = []
    for (p, m), g in r.groupby(["profesional", "moneda"]):
        ent = g[g["tipo"] == RENDICION_PROF]
        cob = float(g["_ingreso_prof"].sum())
        entregado = float(g["_egreso_prof"].sum())
        filas.append({"profesional": p, "moneda": m, "cobrado": cob, "entregado": entregado,
                      "pendiente": round(cob - entregado, 2), "cobros": int((g["_ingreso_prof"] > 0).sum()),
                      "ultima_entrega": ent["_fecha"].max() if len(ent) else pd.NaT})
    return pd.DataFrame(filas, columns=cols).sort_values(["pendiente", "profesional"], ascending=[False, True]) \
        .reset_index(drop=True)


def nombres_profesionales(d: pd.DataFrame, honorarios: pd.DataFrame | None = None) -> list[str]:
    """Los médicos de Honorarios médicos (de Prácticas VMR) y los profesionales ya usados en la caja, sin repetir."""
    nombres: dict[str, str] = {}
    try:
        from vitae.modulos import honorarios as hon

        if isinstance(honorarios, pd.DataFrame) and not honorarios.empty:
            h = hon.preparar(honorarios)
            for clave_, nombre in hon.nombre_medico(h).items():
                if clave_:
                    nombres.setdefault(clave_, _txt(nombre).upper())
        clave_de = hon.medico_clave
    except Exception:
        clave_de = _norm
    for p in d.loc[d["profesional"] != "", "profesional"] if not d.empty else []:
        nombres.setdefault(clave_de(p), p)
    return sorted(set(nombres.values()))


def mp_pendientes(d: pd.DataFrame) -> pd.DataFrame:
    """Cobros por Mercado Pago que Ramiro todavía no confirmó."""
    return d[(d["tipo"] == INGRESO) & d["_activo"] & d["_mp"] & ~d["_historico"] & (d["mp_estado"] != CONFIRMADA)]


def rendiciones_pendientes(d: pd.DataFrame) -> pd.DataFrame:
    return d[(d["tipo"] == RENDICION) & d["_activo"] & (d["rendicion_estado"] != CONFIRMADA)]


def analisis_mensual(d: pd.DataFrame) -> pd.DataFrame:
    """Ingresos mes a mes (histórico incluido): pesos, dólares, dólares en pesos y total en pesos."""
    i = d[(d["tipo"] == INGRESO) & d["_activo"] & (d["_mes"] != "")]
    if i.empty:
        return pd.DataFrame(columns=["Mes", "_mes", "Recibos", "Pesos", "Dólares", "Dólares en pesos",
                                     "Total en pesos", "Dólares sin cotización"])
    filas = []
    for m, g in i.groupby("_mes"):
        ars = float(g.loc[g["moneda"] != "USD", "_importe"].sum())
        usd = g[g["moneda"] == "USD"]
        conv = float((usd["_importe"] * usd["_cotizacion"]).sum())
        filas.append({"Mes": m, "_mes": m, "Recibos": int(len(g)), "Pesos": ars, "Dólares": float(usd["_importe"].sum()),
                      "Dólares en pesos": conv, "Total en pesos": ars + conv,
                      "Dólares sin cotización": float(usd.loc[usd["_cotizacion"] <= 0, "_importe"].sum())})
    out = pd.DataFrame(filas).sort_values("_mes").reset_index(drop=True)
    return out


def promedios(mensual: pd.DataFrame, hoy: date | None = None) -> dict[str, float]:
    """Promedio mensual del total en pesos: de todo, de los últimos 12 y de los últimos 6 meses cerrados."""
    if mensual.empty:
        return {"todo": 0.0, "12": 0.0, "6": 0.0, "meses": 0, "usd_todo": 0.0, "usd_12": 0.0, "usd_6": 0.0}
    actual = str(pd.Period(hoy or date.today(), freq="M"))
    cerrados = mensual[mensual["_mes"] < actual]
    base = cerrados if len(cerrados) else mensual
    # Los dólares sin cotización no se pasan a pesos: tienen su propio promedio (nunca se suman a los pesos)
    usd = base["Dólares sin cotización"]
    return {"todo": float(base["Total en pesos"].mean()), "12": float(base.tail(12)["Total en pesos"].mean()),
            "6": float(base.tail(6)["Total en pesos"].mean()), "meses": int(len(base)),
            "usd_todo": float(usd.mean()), "usd_12": float(usd.tail(12).mean()), "usd_6": float(usd.tail(6).mean())}


# ---------------------------------------------------------------------------
# Altas, cambios, anulaciones y rendiciones (devuelven las pestañas a guardar)
# ---------------------------------------------------------------------------
def _hist(usuario: str, fila: dict[str, Any] | pd.Series, accion: str, campo: str = "", antes: Any = "",
          despues: Any = "") -> dict[str, str]:
    return {"fecha_hora": _ahora(), "usuario": usuario, "id": _txt(fila.get("id")),
            "numero_recibo": _txt(fila.get("numero_recibo")), "accion": accion, "campo": campo,
            "antes": _txt(antes), "despues": _txt(despues)}


def _con_historial(hist: pd.DataFrame | None, filas: list[dict[str, str]]) -> pd.DataFrame:
    h = hist.copy() if isinstance(hist, pd.DataFrame) else pd.DataFrame()
    if len(h.columns) == 1 and _norm(h.columns[0]) == "sin datos":
        h = pd.DataFrame()
    for c in COL_HISTORIAL:
        if c not in h.columns:
            h[c] = ""
    return pd.concat([h, pd.DataFrame(filas, columns=COL_HISTORIAL)], ignore_index=True)


def siguiente_recibo(x: pd.DataFrame) -> int:
    nums = [int(numero(n)) for n in x["numero_recibo"] if _txt(n)]
    return (max(nums) if nums else 0) + 1


def validar(tipo: str, f: Any, importe: Any, moneda: str, cotizacion: Any, concepto: str, paciente: str,
            historico: bool = False, medio: str = EFECTIVO, pagado_a: str = "", tipo_salida: str = "",
            cirugia: str = "", profesional: str = "") -> str:
    if tipo not in TIPOS:
        return "Elegí si es ingreso, egreso o rendición."
    if pd.isna(fecha(f)):
        return "Falta la fecha."
    if numero(importe) <= 0:
        return "El importe tiene que ser mayor a cero."
    if moneda not in MONEDAS:
        return "La moneda es pesos o dólares."
    if tipo == INGRESO and moneda == "USD" and numero(cotizacion) <= 0 and not historico:
        return "En dólares, poné la cotización del día."
    if tipo == INGRESO and not _txt(paciente) and not historico:
        return "Falta el nombre de la paciente (va en el recibo)."
    if tipo == EGRESO and _txt(tipo_salida):  # salida de Caja Quirófano
        if tipo_salida not in TIPOS_SALIDA:
            return "Elegí el tipo de salida."
        if not _txt(pagado_a):
            return "Falta a quién se le paga."
    if tipo == EGRESO and not _txt(concepto):
        return "Falta el concepto (qué se pagó o se compró)."
    if medio not in MEDIOS:
        return "Forma de pago no válida."
    if medio == MERCADO_PAGO and moneda != "ARS":
        return "Mercado Pago es en pesos."
    if tipo == RENDICION_PROF and not _txt(profesional):
        return "Elegí el profesional."
    if tipo == INGRESO and _txt(profesional) and medio == MERCADO_PAGO:
        return "Lo de un profesional se cobra en efectivo (Mercado Pago no queda en la caja)."
    return ""


def alta(raw: pd.DataFrame | None, hist: pd.DataFrame | None, *, usuario: str, tipo: str, fecha_: Any,
         importe: Any, moneda: str = "ARS", cotizacion: Any = "", paciente: str = "", dni: str = "",
         concepto: str = "", observaciones: str = "", rubro: str = "", medio: str = EFECTIVO,
         importe_medicacion: Any = 0, pagado_a: str = "", tipo_salida: str = "",
         cirugia: str = "", profesional: str = "",
         recibio: str = "") -> tuple[pd.DataFrame | None, pd.DataFrame | None, str, str]:
    """(pestaña, historial, id nuevo, error). Ingreso: ``rubro`` MEDICACION y ``medio`` EFECTIVO / MERCADO_PAGO.
    Rendición: ``importe`` = lo general e ``importe_medicacion`` = lo de medicación (se guarda el total)."""
    x = normalizar(raw)
    medio = medio or EFECTIVO
    med = abs(numero(importe_medicacion)) if tipo == RENDICION and CON_MEDICACION else 0.0
    if tipo == RENDICION:
        importe = abs(numero(importe)) + med
    salida = tipo == EGRESO and CON_SALIDAS
    if salida and not _txt(tipo_salida):
        return None, None, "", "Elegí el tipo de salida."
    if salida and not _txt(concepto) and _txt(cirugia) and cirugia != SIN_CIRUGIA:
        concepto = _txt(cirugia)  # sin concepto escrito, el detalle es la cirugía (nunca el tipo de salida)
    prof = _txt(profesional).upper() if CON_PROFESIONALES and tipo in (INGRESO, RENDICION_PROF) else ""
    if prof and tipo == INGRESO and rubro == MEDICACION:
        return None, None, "", "Un cobro de un profesional no es medicación."
    err = validar(tipo, fecha_, importe, moneda, cotizacion, concepto, paciente, medio=medio,
                  pagado_a=pagado_a if salida else "", tipo_salida=tipo_salida if salida else "",
                  cirugia=cirugia if salida else "", profesional=prof)
    if err:
        return None, None, "", err
    fila = {c: "" for c in x.columns}
    fila.update({
        "id": f"{PREFIJO_ID}-{uuid.uuid4().hex[:10].upper()}", "fecha": _iso(fecha_), "tipo": tipo,
        "paciente": _txt(paciente).upper(), "dni": _txt(dni), "moneda": moneda,
        "concepto": _txt(concepto) or (f"Rendición de dinero a {QUIEN}" if tipo == RENDICION else
                                        f"Entrega de dinero a {prof}" if tipo == RENDICION_PROF else ""),
        "importe": f"{abs(numero(importe)):.2f}",
        "cotizacion": f"{numero(cotizacion):.2f}" if moneda == "USD" and numero(cotizacion) > 0 else "",
        "observaciones": _txt(observaciones), "historico": "", "estado": ACTIVO,
        "rendicion_estado": PENDIENTE if tipo == RENDICION else "",
        "creado_por": usuario, "creado_el": _ahora(), "modificado_por": "", "modificado_el": "",
        "rubro": MEDICACION if (tipo == INGRESO and rubro == MEDICACION and CON_MEDICACION and not prof) else "",
        "medio": MERCADO_PAGO if (tipo == INGRESO and medio == MERCADO_PAGO) else "",
        "importe_medicacion": f"{med:.2f}" if med else "",
        "mp_estado": PENDIENTE if (tipo == INGRESO and medio == MERCADO_PAGO) else "",
        "pagado_a": _txt(pagado_a).upper() if salida else "", "tipo_salida": _txt(tipo_salida) if salida else "",
        "cirugia": _txt(cirugia) if salida else "", "profesional": prof,
        "recibio": (_txt(recibio).upper() or prof) if tipo == RENDICION_PROF else ""})
    if tipo == INGRESO:
        fila["numero_recibo"] = str(siguiente_recibo(x))
    if tipo == RENDICION_PROF:
        nums = [int(numero(n)) for n in x["numero_constancia"] if _txt(n)]
        fila["numero_constancia"] = str((max(nums) if nums else 0) + 1)
    out = pd.concat([x, pd.DataFrame([fila], columns=x.columns)], ignore_index=True)
    h = _con_historial(hist, [_hist(usuario, fila, "Alta", "", "",
                                    f"{tipo} {dinero(numero(importe), moneda)} "
                                    f"{fila['paciente'] or fila['pagado_a'] or fila['concepto']}"
                                    + (f" · profesional {prof}" if prof else ""))])
    return out, h, fila["id"], ""


def concepto_visible(f: pd.Series | dict[str, Any]) -> str:
    """El detalle de un movimiento. Las salidas cargadas el 2/12 llevaban el tipo como concepto
    («Instrumentador/a · cirugía…»): eso no se muestra (Ramiro: «nada que ver»)."""
    con, ts = _txt(f.get("concepto")), _txt(f.get("tipo_salida"))
    if f.get("tipo") == EGRESO and ts and (con == ts or con.startswith(f"{ts} · ")):
        return con[len(ts):].lstrip(" ·")
    return con


def cirugias(agenda: pd.DataFrame | None, hoy: date | None = None, dias_atras: int = 60,
             dias_adelante: int = 7) -> list[str]:
    """Las cirugías de Agenda Quirófano de los últimos ``dias_atras`` días (y las próximas), la más nueva primero:
    «02/12/2026 08:00 · PEREZ ANA · Histeroscopía · Dr. López». Sin las canceladas ni suspendidas."""
    if not isinstance(agenda, pd.DataFrame) or agenda.empty:
        return []
    hoy = pd.Timestamp(hoy or date.today()).normalize()
    try:
        from vitae.modulos import quirofano as qx

        x, _, _ = qx._preparar_dataframe(agenda)
        x = x.assign(_f=x["_fecha_dt"])
    except Exception:
        x = agenda.rename(columns={c: _norm(c).replace(" ", "_") for c in agenda.columns}).copy()
        for c in ("fecha", "hora_inicio", "paciente", "procedimiento", "medico", "estado"):
            if c not in x.columns:
                x[c] = ""
        x["_f"] = x["fecha"].map(fecha)
    x = x[x["_f"].notna() & (x["_f"] >= hoy - pd.Timedelta(days=dias_atras))
          & (x["_f"] <= hoy + pd.Timedelta(days=dias_adelante))]
    x = x[~x["estado"].map(lambda e: any(p in _norm(e) for p in ("cancel", "suspend")))]
    x = x.sort_values(["_f", "hora_inicio"], ascending=False)
    out = []
    for r in x.to_dict("records"):
        partes = [f"{r['_f']:%d/%m/%Y}" + (f" {_txt(r['hora_inicio'])}" if _txt(r["hora_inicio"]) else ""),
                  _txt(r["paciente"]).upper(), _txt(r["procedimiento"]), _txt(r["medico"])]
        out.append(" · ".join(p for p in partes if p))
    return list(dict.fromkeys(out))


def puede_editar(fila: pd.Series | dict[str, Any], usuario: str) -> tuple[bool, str]:
    if _txt(usuario).lower() in EDITORES_TOTALES:
        return True, ""
    if _si(fila.get("historico")):
        return False, f"Los registros del histórico sólo los cambia {QUIEN}."
    if fila.get("tipo") == RENDICION and fila.get("rendicion_estado") == CONFIRMADA:
        return False, f"La rendición ya fue confirmada por {QUIEN}: sólo él puede cambiarla."
    if fila.get("medio") == MERCADO_PAGO and fila.get("mp_estado") == CONFIRMADA:
        return False, f"El cobro por Mercado Pago ya fue confirmado por {QUIEN}: sólo él puede cambiarlo."
    return True, ""


def editar(raw: pd.DataFrame | None, hist: pd.DataFrame | None, id_: str, cambios: dict[str, Any], *,
           usuario: str) -> tuple[pd.DataFrame | None, pd.DataFrame | None, str]:
    x = normalizar(raw)
    m = x.index[x["id"] == id_]
    if not len(m):
        return None, None, "No encontré el movimiento (puede que lo hayan cambiado): recargá la página."
    i = m[0]
    ok, motivo = puede_editar(x.loc[i], usuario)
    if not ok:
        return None, None, motivo
    nuevos = {}
    for c, v in cambios.items():
        if c not in EDITABLES:
            continue
        if c == "fecha":
            v = _iso(v)
        elif c in ("importe", "importe_medicacion"):
            v = f"{abs(numero(v)):.2f}" if numero(v) else ""
        elif c == "rubro":
            v = _txt(v) if _txt(v) in (MEDICACION, GENERAL) and CON_MEDICACION else ""
        elif c == "cotizacion":
            v = f"{numero(v):.2f}" if numero(v) > 0 else ""
        elif c in ("paciente", "pagado_a", "profesional", "recibio"):
            v = _txt(v).upper()
        else:
            v = _txt(v)
        antes = x.at[i, c]
        igual = (numero(antes) == numero(v)) if c in ("importe", "cotizacion", "importe_medicacion") else (antes == v)
        if not igual:
            nuevos[c] = (antes, v)
    if not nuevos:
        return None, None, "No hay cambios."
    fila = x.loc[i].to_dict()
    fila.update({c: v for c, (_, v) in nuevos.items()})
    err = validar(fila["tipo"], fila["fecha"], fila["importe"], fila["moneda"], fila["cotizacion"], fila["concepto"],
                  fila["paciente"], _si(fila["historico"]), medio=fila.get("medio") or EFECTIVO,
                  pagado_a=fila.get("pagado_a", ""), tipo_salida=fila.get("tipo_salida", ""),
                  cirugia=fila.get("cirugia", ""), profesional=fila.get("profesional", ""))
    if not err and fila.get("profesional") and fila.get("rubro") == MEDICACION:
        err = "Un cobro de un profesional no es medicación."
    if not err and numero(fila.get("importe_medicacion")) > numero(fila["importe"]) + 0.004:
        err = "Lo de medicación no puede ser más que el total."
    if err:
        return None, None, err
    for c, (_, v) in nuevos.items():
        x.at[i, c] = v
    x.at[i, "modificado_por"], x.at[i, "modificado_el"] = usuario, _ahora()
    h = _con_historial(hist, [_hist(usuario, x.loc[i], "Modificación", NOMBRES.get(c, c), a, v)
                              for c, (a, v) in nuevos.items()])
    return x, h, ""


def marcar_rubros(raw: pd.DataFrame | None, hist: pd.DataFrame | None, cambios: dict[str, str], *,
                  usuario: str) -> tuple[pd.DataFrame, pd.DataFrame, int]:
    """Marca recibos como «Medicación» o «General» (desde el análisis de Caja VMR; vale también para el histórico).
    → (pestaña, historial, cuántos cambiaron)."""
    x = normalizar(raw)
    filas, n = [], 0
    for id_, rubro in cambios.items():
        m = x.index[x["id"] == id_]
        if not len(m) or rubro not in (MEDICACION, GENERAL):
            continue
        i = m[0]
        if x.at[i, "rubro"] == rubro:
            continue
        antes = x.at[i, "rubro"]
        x.at[i, "rubro"] = rubro
        x.at[i, "modificado_por"], x.at[i, "modificado_el"] = usuario, _ahora()
        filas.append(_hist(usuario, x.loc[i], "Modificación", "Rubro", antes, rubro))
        n += 1
    return x, _con_historial(hist, filas), n


def anular(raw: pd.DataFrame | None, hist: pd.DataFrame | None, id_: str, motivo: str, *, usuario: str,
           restaurar: bool = False) -> tuple[pd.DataFrame | None, pd.DataFrame | None, str]:
    x = normalizar(raw)
    m = x.index[x["id"] == id_]
    if not len(m):
        return None, None, "No encontré el movimiento."
    i = m[0]
    ok, por_que = puede_editar(x.loc[i], usuario)
    if not ok:
        return None, None, por_que
    if not restaurar and not _txt(motivo):
        return None, None, "Escribí el motivo de la anulación."
    if not restaurar and x.at[i, "mp_estado"] == CONFIRMADA:
        return None, None, f"Primero deshacé la confirmación de Mercado Pago (ya entró en {DESTINO})."
    x.at[i, "estado"] = ACTIVO if restaurar else ANULADO
    x.at[i, "motivo_anulacion"] = "" if restaurar else _txt(motivo)
    x.at[i, "modificado_por"], x.at[i, "modificado_el"] = usuario, _ahora()
    h = _con_historial(hist, [_hist(usuario, x.loc[i], "Restauración" if restaurar else "Anulación", "Estado",
                                    ANULADO if restaurar else ACTIVO, ACTIVO if restaurar else f"{ANULADO}: {motivo}")])
    return x, h, ""


def _ref(id_: str) -> str:
    return f"[{id_}]"


def confirmar_rendicion(raw: pd.DataFrame | None, hist: pd.DataFrame | None, raw_vmr: pd.DataFrame | None, id_: str,
                        *, usuario: str, quien: str = "") -> tuple[Any, Any, Any, str]:
    """Ramiro recibió la plata: la rendición pasa a Confirmada y entra en Caja VMR → Efectivo."""
    if _txt(usuario).lower() not in EDITORES_TOTALES:
        return None, None, None, f"Sólo {QUIEN} confirma las rendiciones."
    x = normalizar(raw)
    m = x.index[(x["id"] == id_) & (x["tipo"] == RENDICION)]
    if not len(m):
        return None, None, None, "No encontré la rendición."
    i = m[0]
    if x.at[i, "estado"] == ANULADO:
        return None, None, None, "La rendición está anulada."
    if x.at[i, "rendicion_estado"] == CONFIRMADA:
        return None, None, None, "Ya estaba confirmada."
    from vitae.modulos import caja as cj

    vmr = raw_vmr.copy() if isinstance(raw_vmr, pd.DataFrame) else pd.DataFrame()
    if any(_ref(id_) in _txt(v) for c in vmr.columns for v in vmr[c]):
        return None, None, None, f"Esa rendición ya figura en {DESTINO}."
    f = x.loc[i]
    obs = " · ".join(p for p in (f"Rendición {_ref(id_)}", _txt(f["observaciones"])) if p)
    total = numero(f["importe"])
    med = min(abs(numero(f["importe_medicacion"])), total) if CON_MEDICACION else 0.0
    nueva_vmr = vmr
    if total - med > 0.004:
        nueva_vmr = cj.fila_nueva(nueva_vmr, fecha=f["fecha"], concepto=CONCEPTO_RENDICION_VMR, entrada=round(total - med, 2),
                                  moneda=f["moneda"], quien=(quien or _txt(f["creado_por"])).upper(), medio="Efectivo",
                                  observaciones=obs, caja=cj.EFECTIVO)
    if med > 0.004:  # lo de medicación entra en la parte «Efectivo Medicación» de Caja VMR → Efectivo
        nueva_vmr = cj.fila_nueva(nueva_vmr, fecha=f["fecha"], concepto=f"{CONCEPTO_RENDICION_VMR} · MEDICACIÓN",
                                  entrada=round(med, 2), moneda=f["moneda"],
                                  quien=(quien or _txt(f["creado_por"])).upper(), medio="Efectivo",
                                  observaciones=obs, caja=cj.EFECTIVO, frasco=cj.EFECTIVO_MEDICACION)
    x.at[i, "rendicion_estado"] = CONFIRMADA
    x.at[i, "rendicion_confirmada_por"], x.at[i, "rendicion_confirmada_el"] = usuario, _ahora()
    h = _con_historial(hist, [_hist(usuario, x.loc[i], "Rendición confirmada", "Rendición", PENDIENTE,
                                    f"{CONFIRMADA} · entró en {DESTINO_LARGO}")])
    return x, h, nueva_vmr, ""


def desconfirmar_rendicion(raw: pd.DataFrame | None, hist: pd.DataFrame | None, raw_vmr: pd.DataFrame | None,
                           id_: str, *, usuario: str) -> tuple[Any, Any, Any, str]:
    """Vuelve a pendiente y saca el ingreso de Caja VMR (sólo rchar)."""
    if _txt(usuario).lower() not in EDITORES_TOTALES:
        return None, None, None, f"Sólo {QUIEN} puede deshacer una confirmación."
    x = normalizar(raw)
    m = x.index[x["id"] == id_]
    if not len(m) or x.at[m[0], "rendicion_estado"] != CONFIRMADA:
        return None, None, None, "No está confirmada."
    i = m[0]
    vmr = raw_vmr.copy() if isinstance(raw_vmr, pd.DataFrame) else pd.DataFrame()
    marca = vmr.apply(lambda r: any(_ref(id_) in _txt(v) for v in r), axis=1) if len(vmr) else pd.Series(dtype=bool)
    vmr = vmr[~marca].reset_index(drop=True) if len(vmr) else vmr
    x.at[i, "rendicion_estado"] = PENDIENTE
    x.at[i, "rendicion_confirmada_por"] = x.at[i, "rendicion_confirmada_el"] = ""
    h = _con_historial(hist, [_hist(usuario, x.loc[i], "Confirmación deshecha", "Rendición", CONFIRMADA,
                                    f"{PENDIENTE} · se sacó de {DESTINO}")])
    return x, h, vmr, ""


def confirmar_mp(raw: pd.DataFrame | None, hist: pd.DataFrame | None, raw_vmr: pd.DataFrame | None, id_: str,
                 *, usuario: str) -> tuple[Any, Any, Any, str]:
    """Ramiro vio el cobro por Mercado Pago: pasa a Confirmado y entra en Caja VMR → Mercado Pago."""
    if _txt(usuario).lower() not in EDITORES_TOTALES:
        return None, None, None, f"Sólo {QUIEN} confirma los cobros por Mercado Pago."
    x = normalizar(raw)
    m = x.index[(x["id"] == id_) & (x["medio"] == MERCADO_PAGO)]
    if not len(m):
        return None, None, None, "No encontré el cobro."
    i = m[0]
    if x.at[i, "estado"] == ANULADO:
        return None, None, None, "El cobro está anulado."
    if x.at[i, "mp_estado"] == CONFIRMADA:
        return None, None, None, "Ya estaba confirmado."
    from vitae.modulos import caja as cj

    vmr = raw_vmr.copy() if isinstance(raw_vmr, pd.DataFrame) else pd.DataFrame()
    if any(_ref(id_) in _txt(v) for c in vmr.columns for v in vmr[c]):
        return None, None, None, f"Ese cobro ya figura en {DESTINO}."
    f = x.loc[i]
    obs = " · ".join(p for p in (f"{NOMBRE} {_ref(id_)}", f"Recibo N° {nro(f['numero_recibo'])}",
                                 MEDICACION if f["rubro"] == MEDICACION else "", _txt(f["observaciones"])) if p)
    nueva = cj.fila_nueva(vmr, fecha=f["fecha"], concepto=(_txt(f["concepto"]) or "COBRO").upper(),
                          entrada=numero(f["importe"]), moneda=f["moneda"], quien=_txt(f["paciente"]).upper(),
                          medio=MERCADO_PAGO, observaciones=obs, caja=cj.MERCADO_PAGO, categoria="Ingreso")
    x.at[i, "mp_estado"] = CONFIRMADA
    x.at[i, "mp_confirmado_por"], x.at[i, "mp_confirmado_el"] = usuario, _ahora()
    h = _con_historial(hist, [_hist(usuario, x.loc[i], "Mercado Pago confirmado", "Mercado Pago", PENDIENTE,
                                    f"{CONFIRMADA} · entró en {DESTINO} → Mercado Pago")])
    return x, h, nueva, ""


def desconfirmar_mp(raw: pd.DataFrame | None, hist: pd.DataFrame | None, raw_vmr: pd.DataFrame | None, id_: str,
                    *, usuario: str) -> tuple[Any, Any, Any, str]:
    """Vuelve a pendiente y lo saca de Caja VMR → Mercado Pago (sólo rchar)."""
    if _txt(usuario).lower() not in EDITORES_TOTALES:
        return None, None, None, f"Sólo {QUIEN} puede deshacer una confirmación."
    x = normalizar(raw)
    m = x.index[x["id"] == id_]
    if not len(m) or x.at[m[0], "mp_estado"] != CONFIRMADA:
        return None, None, None, "No está confirmado."
    i = m[0]
    vmr = raw_vmr.copy() if isinstance(raw_vmr, pd.DataFrame) else pd.DataFrame()
    marca = vmr.apply(lambda r: any(_ref(id_) in _txt(v) for v in r), axis=1) if len(vmr) else pd.Series(dtype=bool)
    vmr = vmr[~marca].reset_index(drop=True) if len(vmr) else vmr
    x.at[i, "mp_estado"] = PENDIENTE
    x.at[i, "mp_confirmado_por"] = x.at[i, "mp_confirmado_el"] = ""
    h = _con_historial(hist, [_hist(usuario, x.loc[i], "Confirmación deshecha", "Mercado Pago", CONFIRMADA,
                                    f"{PENDIENTE} · se sacó de {DESTINO}")])
    return x, h, vmr, ""


# ---------------------------------------------------------------------------
# Importar el Excel histórico de ingresos
# ---------------------------------------------------------------------------
_CLAVES_IMPORT = {
    "fecha": ["fecha", "dia", "fecha de pago", "fecha pago"],
    "paciente": ["paciente", "nombre", "apellido y nombre", "apellido", "cliente", "recibimos de", "pagador"],
    "dni": ["dni", "documento", "doc", "cuit"],
    "concepto": ["concepto", "practica", "detalle", "descripcion", "prestacion", "tratamiento", "motivo"],
    "importe": ["importe", "monto", "total", "ingreso", "pesos", "valor", "efectivo", "importe ars", "$"],
    "usd": ["usd", "dolares", "u$s", "us$", "importe usd", "dolar"],
    "moneda": ["moneda"],
    "cotizacion": ["cotizacion", "tipo de cambio", "tc", "cambio"],
    "observaciones": ["observaciones", "obs", "nota", "notas", "comentario"],
    "recibo": ["recibo", "n recibo", "nro recibo", "numero de recibo", "n de recibo", "nro", "numero", "comprobante"],
}
_COT = re.compile(r"\bcot(?:izacion|izaci[oó]n|\.)?\s*:?\s*\$?\s*(\d[\d.,]*)", re.I)
MONEDA_COL = "__moneda"  # moneda según el formato de la celda (US$ / $), cuando el Excel lo tiene
_FECHA_TXT = re.compile(r"^\s*(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d{1,2}-\d{1,2})")


def detectar_columnas(df: pd.DataFrame) -> dict[str, str]:
    cols = {c: _norm(c) for c in df.columns if c != MONEDA_COL}
    out: dict[str, str] = {}
    for clave, alias in _CLAVES_IMPORT.items():
        for a in alias:
            hallada = next((c for c, n in cols.items() if n == _norm(a) and c not in out.values()), None)
            if hallada is None:
                hallada = next((c for c, n in cols.items() if _norm(a) and n.startswith(_norm(a))
                                and c not in out.values()), None)
            if hallada is not None:
                out[clave] = hallada
                break
    return out


def _moneda_formato(fmt: Any) -> str:
    f = str(fmt or "").lower()
    if any(k in f for k in ("us$", "usd", "u$s", "[$us", "u$d", "u$")):
        return "USD"
    return "ARS" if "$" in f else ""


def _hojas_crudas(contenido: bytes, nombre: str) -> dict[str, pd.DataFrame]:
    """Valores de cada hoja (sin encabezado) y, por fila, la moneda del formato de sus importes."""
    n = nombre.lower()
    if n.endswith(".csv"):
        return {"CSV": pd.read_csv(io.BytesIO(contenido), header=None, dtype=object, sep=None, engine="python")}
    if n.endswith(".xls"):
        return pd.read_excel(io.BytesIO(contenido), sheet_name=None, header=None, dtype=object)
    from openpyxl import load_workbook  # xlsx y xlsm (con macros): las macros no se ejecutan ni se leen

    wb = load_workbook(io.BytesIO(contenido), data_only=True, read_only=True, keep_vba=False)
    out: dict[str, pd.DataFrame] = {}
    for ws in wb.worksheets:
        try:
            ws.reset_dimensions()  # algunos archivos guardan mal el tamaño de la hoja
        except AttributeError:
            pass
        filas, monedas = [], []
        for fila in ws.iter_rows():
            vals, mon = [], ""
            for c in fila:
                v = getattr(c, "value", None)
                vals.append(v)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    m = _moneda_formato(getattr(c, "number_format", ""))
                    mon = "USD" if "USD" in (m, mon) else (m or mon)
            filas.append(vals)
            monedas.append(mon)
        if not filas:
            continue
        ancho = max(len(f) for f in filas)
        df = pd.DataFrame([f + [None] * (ancho - len(f)) for f in filas], dtype=object)
        if any(monedas):
            df[MONEDA_COL] = monedas
        out[ws.title] = df
    wb.close()
    return out


def _es_fecha(v: Any) -> bool:
    return isinstance(v, (date, datetime, pd.Timestamp)) or bool(_FECHA_TXT.match(_txt(v)))


def _es_numero(v: Any) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return not pd.isna(v)
    t = _txt(v).replace("$", "").replace(" ", "")
    return bool(t) and bool(re.fullmatch(r"-?[\d.,]+", t)) and numero(t) != 0


def _inferir_columnas(df: pd.DataFrame) -> list[str]:
    """Nombres para una hoja sin encabezado, según lo que tiene cada columna: N° de recibo (enteros), fecha,
    paciente (primer texto), importe (el número más grande), concepto (segundo texto)."""
    tipos: dict[Any, str] = {}
    medianas: dict[Any, float] = {}
    for c in df.columns:
        if c == MONEDA_COL:
            continue
        vals = [v for v in df[c].tolist() if _txt(v)]
        if not vals:
            continue
        n = len(vals)
        if sum(_es_fecha(v) for v in vals) / n >= 0.6:
            tipos[c] = "fecha"
        elif sum(_es_numero(v) for v in vals) / n >= 0.6:
            nums = [abs(numero(v)) for v in vals if _es_numero(v)]
            tipos[c] = "entero" if all(float(x).is_integer() and x < 1_000_000 for x in nums) else "numero"
            medianas[c] = float(pd.Series(nums).median()) if nums else 0.0
        else:
            tipos[c] = "texto"
    nombres = {c: f"Columna {j + 1}" for j, c in enumerate(df.columns)}
    fechas = [c for c in df.columns if tipos.get(c) == "fecha"]
    if fechas:
        nombres[fechas[0]] = "Fecha"
    nums = [c for c in df.columns if tipos.get(c) in ("numero", "entero")]
    if nums:
        imp = max(nums, key=lambda c: (tipos[c] == "numero", medianas.get(c, 0)))
        nombres[imp] = "Importe"
        resto = [c for c in nums if c != imp and tipos[c] == "entero"]
        if resto:
            nombres[resto[0]] = "Recibo"
    textos = [c for c in df.columns if tipos.get(c) == "texto"]
    for c, nom in zip(textos, ["Paciente", "Concepto", "Observaciones"]):
        nombres[c] = nom
    if MONEDA_COL in df.columns:
        nombres[MONEDA_COL] = MONEDA_COL
    return [nombres[c] for c in df.columns]


def leer_excel(contenido: bytes, nombre: str = "") -> dict[str, pd.DataFrame]:
    """Hojas del archivo (xlsx, xlsm, xls o csv). El encabezado es la primera fila que dice «fecha»; si la hoja no
    tiene encabezado (como la hoja Base de la planilla de recibos), las columnas se reconocen por su contenido."""
    out = {}
    for hoja, df in _hojas_crudas(contenido, nombre).items():
        df = df.dropna(how="all").dropna(axis=1, how="all")
        if df.empty:
            continue
        datos = [c for c in df.columns if c != MONEDA_COL]
        if not datos:
            continue
        df = df[df[datos].apply(lambda c: c.map(lambda v: bool(_txt(v)))).any(axis=1)]
        if df.empty:
            continue
        fila_enc = None
        for k in range(min(len(df), 15)):
            vals = [_norm(v) for v in df.iloc[k][datos].tolist()]
            if any(v.startswith("fecha") for v in vals):
                fila_enc = k
                break
        if fila_enc is None and any(_es_fecha(v) for v in df.iloc[0][datos].tolist()):
            cuerpo = df.copy()
            cuerpo.columns = _inferir_columnas(df)
            out[str(hoja)] = cuerpo.reset_index(drop=True)
            continue
        fila_enc = fila_enc or 0
        enc = [(_txt(v) or f"Columna {j + 1}") if c != MONEDA_COL else MONEDA_COL
               for j, (c, v) in enumerate(zip(df.columns, df.iloc[fila_enc].tolist()))]
        vistos: dict[str, int] = {}
        for j, e in enumerate(enc):
            vistos[e] = vistos.get(e, 0) + 1
            if vistos[e] > 1:
                enc[j] = f"{e} ({vistos[e]})"
        cuerpo = df.iloc[fila_enc + 1:].copy()
        cuerpo.columns = enc
        out[str(hoja)] = cuerpo.reset_index(drop=True)
    return out


def hoja_sugerida(hojas: dict[str, pd.DataFrame]) -> str:
    """La hoja «Base» si está; si no, la que más ingresos tiene."""
    for h in hojas:
        if _norm(h) == "base":
            return h
    return max(hojas, key=lambda h: len(filas_importables(hojas[h], detectar_columnas(hojas[h])))) if hojas else ""


def filas_importables(df: pd.DataFrame, mapa: dict[str, str], *, umbral_usd: float = 0.0) -> pd.DataFrame:
    """Las filas del Excel como ingresos (sin totales ni filas vacías).

    La moneda sale de la columna Moneda / Importe en dólares si están; si no, del formato de la celda (US$ / $);
    si tampoco, con ``umbral_usd`` los importes menores se toman como dólares (la planilla de recibos mezcla
    600,00 dólares con 600.000,00 pesos en la misma columna). ``moneda_segun`` dice de dónde salió."""
    def col(k: str) -> pd.Series:
        c = mapa.get(k)
        return df[c] if c and c in df.columns else pd.Series([""] * len(df), index=df.index)

    f = col("fecha").map(fecha)
    imp = col("importe").map(numero)
    usd = col("usd").map(numero)
    mon = col("moneda").map(lambda v: "USD" if _norm(v) in {"usd", "us", "dolar", "dolares", "u s"} else
                            "ARS" if _txt(v) else "")
    fmt = df[MONEDA_COL] if MONEDA_COL in df.columns else pd.Series([""] * len(df), index=df.index)
    rec = col("recibo").map(lambda v: str(int(numero(v))) if _es_numero(v) and numero(v) > 0 else "")
    filas = []
    for k in df.index:
        pac, con = _txt(col("paciente")[k]), _txt(col("concepto")[k])
        if _norm(pac).startswith("total") or _norm(con).startswith("total"):
            continue
        cot = numero(col("cotizacion")[k])
        if cot <= 0:  # la planilla a veces anota la cotización en el concepto: «( COT 1571 - 600 USD)»
            mc = _COT.search(con)
            cot = numero(mc[1]) if mc else 0.0
        base = {"fecha": f[k], "recibo": rec[k], "paciente": pac.upper(), "dni": _txt(col("dni")[k]), "concepto": con,
                "cotizacion": cot, "observaciones": _txt(col("observaciones")[k])}
        if mon[k] and imp[k] > 0:
            filas.append({**base, "moneda": mon[k], "importe": imp[k], "moneda_segun": "Columna moneda"})
            continue
        if imp[k] > 0:
            if _txt(fmt[k]) in ("USD", "ARS"):
                m, segun = _txt(fmt[k]), "Formato de la celda"
            elif umbral_usd and imp[k] < umbral_usd:
                m, segun = "USD", "Importe chico"
            else:
                m, segun = "ARS", ""
            filas.append({**base, "moneda": m, "importe": imp[k], "moneda_segun": segun})
        if usd[k] > 0:
            filas.append({**base, "moneda": "USD", "importe": usd[k], "moneda_segun": "Columna dólares"})
    out = pd.DataFrame(filas, columns=["fecha", "recibo", "paciente", "dni", "concepto", "moneda", "importe",
                                       "cotizacion", "observaciones", "moneda_segun"])
    return out[out["fecha"].notna()].reset_index(drop=True)


def renumerar(x: pd.DataFrame, fijos: set[str] | None = None) -> pd.DataFrame:
    """Recibos correlativos por fecha (y orden de carga).

    Con ``fijos`` (ingresos que traen su número de la planilla de recibos) esos números se respetan y los demás
    ingresos siguen después del último."""
    x = x.copy()
    ing = x[x["tipo"] == INGRESO].copy()
    ing["_f"] = ing["fecha"].map(fecha)
    ing["_o"] = range(len(ing))
    ing = ing.sort_values(["_f", "creado_el", "_o"], kind="mergesort", na_position="last")
    fijos = fijos or set()
    usados = [int(numero(n)) for n in ing.loc[ing["id"].isin(fijos), "numero_recibo"] if numero(n) > 0]
    n = max(usados) if usados else 0
    for i in ing.index:
        if x.at[i, "id"] in fijos and numero(x.at[i, "numero_recibo"]) > 0:
            continue
        n += 1
        x.at[i, "numero_recibo"] = str(n)
    return x


def importar(raw: pd.DataFrame | None, hist: pd.DataFrame | None, filas: pd.DataFrame, *, usuario: str,
             historico: bool = True, reemplazar_historico: bool = True) -> tuple[pd.DataFrame, pd.DataFrame, int]:
    x = normalizar(raw)
    if reemplazar_historico:
        x = x[~x["historico"].map(_si)].reset_index(drop=True)
    nuevas = []
    fijos: set[str] = set()
    for _, r in filas.iterrows():
        id_ = f"{PREFIJO_ID}-{uuid.uuid4().hex[:10].upper()}"
        rec = _txt(r.get("recibo")) if "recibo" in filas.columns else ""
        if rec:
            fijos.add(id_)
        nuevas.append({**{c: "" for c in x.columns}, "id": id_, "numero_recibo": rec, "fecha": _iso(r["fecha"]),
                       "tipo": INGRESO, "paciente": _txt(r["paciente"]), "dni": _txt(r["dni"]),
                       "concepto": _txt(r["concepto"]), "moneda": r["moneda"], "importe": f"{float(r['importe']):.2f}",
                       "cotizacion": f"{float(r['cotizacion']):.2f}" if float(r["cotizacion"] or 0) > 0 else "",
                       "observaciones": _txt(r["observaciones"]), "historico": "true" if historico else "",
                       "estado": ACTIVO, "creado_por": usuario, "creado_el": _ahora()})
    x = pd.concat([x, pd.DataFrame(nuevas, columns=x.columns)], ignore_index=True)
    x = renumerar(x, fijos)
    detalle = ("con sus números de recibo; los cargados en la app siguen después del último" if fijos
               else "recibos renumerados por fecha")
    h = _con_historial(hist, [_hist(usuario, {"id": "", "numero_recibo": ""}, "Importación", "",
                                    "", f"{len(nuevas)} ingresos {'históricos ' if historico else ''}desde Excel; {detalle}")])
    return x, h, len(nuevas)


def datos_recibo(f: pd.Series | dict[str, Any]) -> dict[str, Any]:
    return {"empresa": EMPRESA, "numero": nro(f.get("numero_recibo")), "fecha": fecha(f.get("fecha")).date()
            if pd.notna(fecha(f.get("fecha"))) else date.today(), "recibimos_de": _txt(f.get("paciente")),
            "documento": _txt(f.get("dni")), "concepto": _txt(f.get("concepto")), "importe": numero(f.get("importe")),
            "moneda": _txt(f.get("moneda")) or "ARS",
            "forma_pago": MERCADO_PAGO if _txt(f.get("medio")) == MERCADO_PAGO else EFECTIVO,
            "observaciones": _txt(f.get("observaciones"))}


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
_CSS = """<style>
.ca-k{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:.6rem;margin:.2rem 0 .8rem}
.ca-k div{border:1px solid #E8E3E6;border-radius:12px;padding:.6rem .8rem;background:#fff}
.ca-k span{display:block;font-size:.72rem;text-transform:uppercase;letter-spacing:.04em;color:#8A7F85;font-weight:600}
.ca-k b{font-size:1.25rem;color:#1F1A1D;font-variant-numeric:tabular-nums}
.ca-k small{display:block;color:#8A7F85;font-size:.74rem}
.ca-tit{display:flex;justify-content:space-between;gap:.6rem;padding:.55rem .9rem;background:#F7EFF3;
 border-bottom:1px solid #EADDE4}
.ca-tit b{font-size:.8rem;letter-spacing:.05em;text-transform:uppercase;color:#5E1A39}
.ca-tit span{font-size:.78rem;color:#6E6268}
.ca-cols,.ca-row{display:grid;grid-template-columns:58px 84px minmax(0,1.3fr) minmax(0,1fr) 118px 118px 118px;
 gap:.5rem;align-items:center;padding:.42rem .9rem}
.ca-pad .ca-cols,.ca-pad .ca-row,.ca-pad .ca-tit{padding-right:calc(.9rem + 76px)}
.ca-cols{font-size:.68rem;font-weight:600;color:#8A7F85;text-transform:uppercase;letter-spacing:.04em}
.ca-row{font-size:.86rem;color:#1F1A1D}
.ca-row small{display:block;color:#8A7F85;font-size:.72rem}
.ca-n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.ca-in{color:#2F7D4F}.ca-out{color:#A33B4C}.ca-s{color:#6E6268;font-size:.82rem}
.ca-anul{opacity:.45;text-decoration:line-through}
.ca-tag{display:inline-block;font-size:.66rem;font-weight:700;padding:.05rem .4rem;border-radius:999px;margin-left:.3rem;
 text-decoration:none}
.ca-pend{background:#FFF3DC;color:#8A5A00}.ca-conf{background:#E4F1D8;color:#2F6B2F}
.ca-med{background:#EDE7F6;color:#4A2C82}
.ca-prof{background:#E3F1EC;color:#22644C}
.ca-ini,.ca-tot{background:#FBF8FA;font-weight:650}
.ca-sal{background:#5E1A39;color:#fff;font-weight:700}.ca-sal .ca-n{color:#fff}
div[class*="st-key-cablk_"]{border:1px solid #E8E3E6;border-radius:12px;overflow:hidden;background:#fff;
 gap:0 !important;padding:0 !important;margin-bottom:.9rem}
div[class*="st-key-cablk_"] div[data-testid="stVerticalBlock"]{gap:0 !important}
div[class*="st-key-cablk_"] div[data-testid="stElementContainer"],div[class*="st-key-cablk_"] div[data-testid="stMarkdown"],
div[class*="st-key-cablk_"] div[data-testid="stMarkdownContainer"],div[class*="st-key-cablk_"] .stMarkdown{
 margin:0 !important;padding:0 !important}
div[class*="st-key-cablk_"] div[data-testid="stMarkdownContainer"] p{margin:0}
div[class*="st-key-carm_"]{border-top:1px solid #F1ECEF}
div[class*="st-key-carm_"] div[data-testid="stHorizontalBlock"]{gap:0 !important;flex-wrap:nowrap !important}
div[class*="st-key-carm_"] div[data-testid="stColumn"]{min-width:0 !important}
div[class*="st-key-carm_"] div[data-testid="stColumn"]:first-child{flex:1 1 auto !important;width:auto !important}
div[class*="st-key-carm_"] div[data-testid="stColumn"]:not(:first-child){flex:0 0 38px !important;width:38px !important;
 max-width:38px !important}
div[class*="st-key-cabtn_"]{display:flex;justify-content:center}
div[class*="st-key-cabtn_"] button{min-height:1.8rem;height:1.8rem;width:1.8rem;padding:0;border-radius:7px;color:#8C2853}
div[class*="st-key-cabtn_"] button:hover{background:#F7E9EF;color:#5E1A39}
@media (max-width:640px){
 .ca-cols{display:none}
 .ca-row{grid-template-columns:minmax(0,1fr) auto;gap:.1rem .6rem}
 .ca-row .ca-c-n,.ca-row .ca-c-f,.ca-row .ca-s{display:none}
}
</style>"""


def _e(t: Any) -> str:
    import html

    return html.escape(_txt(t))


def _row(n: str, f: str, quien: str, concepto: str, ent: str, sal: str, sdo: str, *, clase: str = "",
         chico: str = "", tag: str = "") -> str:
    return (f'<div class="ca-row {clase}"><div class="ca-c-n">{_e(n)}</div><div class="ca-c-f">{_e(f)}</div>'
            f'<div>{_e(quien)}{tag}{f"<small>{_e(chico)}</small>" if chico else ""}</div><div>{_e(concepto)}</div>'
            f'<div class="ca-n ca-in">{ent}</div><div class="ca-n ca-out">{sal}</div>'
            f'<div class="ca-n ca-s">{sdo}</div></div>')


def _kpis(st: Any, items: list[tuple[str, str, str]]) -> None:
    st.markdown('<div class="ca-k">' + "".join(f"<div><span>{_e(a)}</span><b>{_e(b)}</b><small>{_e(c)}</small></div>"
                                                for a, b, c in items) + "</div>", unsafe_allow_html=True)


def render(st: Any, *, leer: Callable[[str], pd.DataFrame], guardar: Callable[[str, pd.DataFrame], Any],
           usuario: str, hoy: date | None = None, logo: Any = None) -> None:
    hoy = hoy or date.today()
    usuario = _txt(usuario).lower()
    es_ramiro = usuario in EDITORES_TOTALES
    st.markdown(_CSS, unsafe_allow_html=True)
    aviso = st.session_state.pop(f"{K}_aviso", None)
    if aviso:
        st.success(aviso)
    raw = leer(TABLA)
    d = preparar(raw)
    secciones = (["Caja", "Cargar", f"Rendir a {QUIEN}"] + (["Rendir a profesionales"] if CON_PROFESIONALES else [])
                 + ([MERCADO_PAGO] if CON_MEDICACION else [])
                 + (["Análisis", "Historial", "Importar"] if es_ramiro else []))
    pend = rendiciones_pendientes(d)

    def _detalle(m: str) -> str:
        if not CON_MEDICACION:
            return "sin el histórico" if m == "ARS" else ""
        prof = saldo(d, m, rubro=PROFESIONALES) if CON_PROFESIONALES else 0.0
        return (f"general {dinero(saldo(d, m, rubro=GENERAL), m)} · medicación {dinero(saldo(d, m, rubro=MEDICACION), m)}"
                + (f" · profesionales {dinero(prof, m)}" if abs(prof) > 0.004 else ""))

    kp = [("Efectivo en caja · pesos", dinero(saldo(d, "ARS")), _detalle("ARS"))]
    if (caja_real(d)["moneda"] == "USD").any():
        kp.append(("Efectivo en caja · dólares", dinero(saldo(d, "USD"), "USD"), _detalle("USD")))
    mp = mp_pendientes(d) if CON_MEDICACION else d.iloc[0:0]
    if len(mp):
        kp.append(("Mercado Pago sin confirmar", str(len(mp)), dinero(float(mp["_importe"].sum()))))
    if len(pend):
        kp.append(("Rendiciones sin confirmar", str(len(pend)),
                   " · ".join(dinero(pend.loc[pend["moneda"] == m, "_importe"].sum(), m) for m in MONEDAS
                              if (pend["moneda"] == m).any())))
    _kpis(st, kp)
    seccion = st.segmented_control("Sección", secciones, default="Caja", key=f"{K}_seccion",
                                   label_visibility="collapsed") or "Caja"
    ctx = {"leer": leer, "guardar": guardar, "usuario": usuario, "es_ramiro": es_ramiro, "hoy": hoy, "logo": logo}
    if seccion == "Caja":
        _render_caja(st, d, ctx)
    elif seccion == "Cargar":
        _render_cargar(st, d, ctx)
    elif seccion == f"Rendir a {QUIEN}":
        _render_rendir(st, d, ctx)
    elif seccion == "Rendir a profesionales":
        _render_rendir_prof(st, d, ctx)
    elif seccion == MERCADO_PAGO:
        _render_mp(st, d, ctx)
    elif seccion == "Análisis":
        _render_analisis(st, d, hoy)
    elif seccion == "Historial":
        _render_historial(st, leer)
    else:
        _render_importar(st, d, ctx)


def _guardar_todo(st: Any, ctx: dict[str, Any], pestanas: list[tuple[str, pd.DataFrame]], ok: str) -> bool:
    from vitae.core import permisos

    try:
        for t, df in pestanas:
            if t == TABLA_CAJA_VMR:  # la rendición confirmada entra sola en la caja de destino (la hace la app)
                with permisos.sistema():
                    ctx["guardar"](t, df)
            else:
                ctx["guardar"](t, df)
    except Exception as exc:
        st.error(f"No se pudo guardar: {exc}" if isinstance(exc, PermissionError)
                 else f"No se pudo guardar ({type(exc).__name__}). Probá de nuevo.")
        return False
    st.session_state[f"{K}_aviso"] = ok
    st.rerun()
    return True


def _render_caja(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    hoy = ctx["hoy"]
    reales = caja_real(d)
    actual = str(pd.Period(hoy, freq="M"))
    meses = sorted(set(d.loc[~d["_historico"], "_mes"]) - {""} | {actual}, reverse=True)
    c1, c2 = st.columns([1, 1.4])
    from vitae.core.helpers import nombre_mes_es

    mes = c1.selectbox("Mes", meses, key=f"{K}_mes", format_func=nombre_mes_es)
    buscar = c2.text_input("Buscar", key=f"{K}_buscar", placeholder="Paciente, concepto o N° de recibo")
    inicio = pd.Period(mes, freq="M").start_time
    vistos = d[(d["_mes"] == mes) & ~d["_historico"] & ~d["_mp"]]  # Mercado Pago no es efectivo: va en su sección
    if buscar.strip():
        b = _norm(buscar)
        vistos = vistos[[b in _norm(f"{p} {c} {nro(n)} {o}") for p, c, n, o in
                         zip(vistos["paciente"], vistos["concepto"], vistos["numero_recibo"], vistos["observaciones"])]]
    abrir: tuple[str, Any] | None = None
    for moneda in MONEDAS:
        mov = vistos[vistos["moneda"] == moneda].sort_values(["_fecha", "creado_el", "_orden"], kind="mergesort")
        if moneda == "USD" and mov.empty and not (reales["moneda"] == "USD").any():
            continue
        ini = saldo(d, moneda, inicio)
        din = lambda v: dinero(v, moneda)  # noqa: E731
        cab = (f'<div class="ca-tit"><b>Efectivo · {"pesos" if moneda == "ARS" else "dólares"}</b>'
               f'<span>{len(mov)} movimientos · saldo {din(saldo(d, moneda, inicio + pd.offsets.MonthBegin(1)))}</span></div>'
               '<div class="ca-cols"><div>Recibo</div><div>Fecha</div><div>Paciente / detalle</div><div>Concepto</div>'
               '<div class="ca-n">Ingreso</div><div class="ca-n">Egreso</div><div class="ca-n">Saldo</div></div>')
        if not buscar.strip():
            cab += _row("", f"{inicio:%d/%m/%Y}", "SALDO INICIAL", "", din(ini), "", "", clase="ca-ini")
        bloque = re.sub(r"[^A-Za-z0-9_]", "_", f"{mes}_{moneda}")
        corrido = ini
        with st.container(key=f"cablk_{bloque}"):
            st.markdown(f'<div class="ca-pad">{cab}</div>', unsafe_allow_html=True)
            for j, (i, f) in enumerate(mov.iterrows()):
                activo = bool(f["_activo"])
                corrido += (f["_ingreso"] - f["_egreso"]) if activo else 0
                tag = ""
                if f["tipo"] == RENDICION and activo:
                    tag = (f'<span class="ca-tag ca-conf">confirmada</span>' if f["rendicion_estado"] == CONFIRMADA
                           else f'<span class="ca-tag ca-pend">pendiente</span>')
                if f["tipo"] == INGRESO and f["_medicacion"]:
                    tag = '<span class="ca-tag ca-med">medicación</span>'
                if f["tipo"] == INGRESO and f["_prof"]:
                    tag = f'<span class="ca-tag ca-prof">de {_e(f["profesional"])}</span>'
                if f["tipo"] == RENDICION and f["_egreso_med"] > 0:
                    tag += f'<span class="ca-tag ca-med">medicación {din(f["_egreso_med"])}</span>'
                if not activo:
                    tag = '<span class="ca-tag ca-pend">anulado</span>'
                quien = f["paciente"] if f["tipo"] == INGRESO else (f"RENDICIÓN A {QUIEN.upper()}"
                                                                     if f["tipo"] == RENDICION
                                                                     else f"ENTREGA A {f['profesional']}"
                                                                     if f["tipo"] == RENDICION_PROF
                                                                     else f["pagado_a"] or "EGRESO")
                chico = " · ".join(p for p in (f"DNI {f['dni']}" if f["dni"] else "",
                                               f"recibió {f['recibio']}" if f["tipo"] == RENDICION_PROF
                                               and f["recibio"] and f["recibio"] != f["profesional"] else "",
                                               f"cotización {dinero(f['_cotizacion'])}" if moneda == "USD"
                                               and f["_cotizacion"] else "", f["observaciones"]) if p)
                imp = din(f["_importe"])
                h = _row(nro(f["numero_recibo"]), f"{f['_fecha']:%d/%m/%Y}" if pd.notna(f["_fecha"]) else "—", quien,
                         concepto_visible(f), imp if f["tipo"] == INGRESO else "", "" if f["tipo"] == INGRESO else imp,
                         "" if buscar.strip() else din(corrido), clase="" if activo else "ca-anul", chico=chico, tag=tag)
                with st.container(key=f"carm_{bloque}_{j}"):
                    a, b, c = st.columns([1, 0.035, 0.035], vertical_alignment="center")
                    a.markdown(h, unsafe_allow_html=True)
                    if f["tipo"] == INGRESO and activo and b.button(
                            "", icon=":material/receipt_long:", key=f"cabtn_rec_{bloque}_{j}", type="tertiary",
                            help="Recibo de pago (PDF)"):
                        abrir = ("recibo", i)
                    if c.button("", icon=":material/edit:", key=f"cabtn_ed_{bloque}_{j}", type="tertiary",
                                help="Ver o corregir"):
                        abrir = ("editar", i)
            tot_i = float(mov["_ingreso"].sum())
            tot_e = float(mov["_egreso"].sum())
            pie = _row("", "", "TOTAL", "", din(tot_i), din(tot_e), "", clase="ca-tot")
            if not buscar.strip():
                pie += _row("", "", "SALDO", "", din(corrido), "", "", clase="ca-sal")
            st.markdown(f'<div class="ca-pad">{pie}</div>', unsafe_allow_html=True)
    if abrir:
        accion, i = abrir
        (_dialogo_recibo if accion == "recibo" else _dialogo_editar)(st, d.loc[i], ctx)


def _dialogo_recibo(st: Any, f: pd.Series, ctx: dict[str, Any]) -> None:
    from vitae.modulos import recibos as rc

    datos = datos_recibo(f)

    def cuerpo() -> None:
        st.markdown(f"**Recibo N° {datos['numero']}** · {datos['recibimos_de']} · "
                    f"{rc.dinero(datos['importe'], datos['moneda'])}")
        st.caption(f"{datos['concepto']} · {datos['fecha']:%d/%m/%Y}")
        st.download_button("Descargar recibo (PDF)", data=rc.pdf_recibo(datos, ctx.get("logo")),
                           file_name=f"recibo_{datos['numero']}.pdf", mime="application/pdf", type="primary",
                           icon=":material/picture_as_pdf:", use_container_width=True, on_click="ignore",
                           key=f"{K}_pdf_{f['id']}")

    st.dialog("Recibo de pago", width="medium")(cuerpo)()


def _dialogo_editar(st: Any, f: pd.Series, ctx: dict[str, Any]) -> None:
    ok, motivo = puede_editar(f, ctx["usuario"])
    k = f"{K}_ed_{f['id']}"

    def cuerpo() -> None:
        quien = f"cargado por {f['creado_por'] or '—'} el {f['creado_el'] or '—'}"
        if f["modificado_el"]:
            quien += f" · última modificación: {f['modificado_por']} el {f['modificado_el']}"
        st.caption(f"{f['tipo']}{' · recibo N° ' + nro(f['numero_recibo']) if f['numero_recibo'] else ''} · {quien}")
        if f["tipo"] == RENDICION:
            st.caption(f"Rendición: {f['rendicion_estado'] or PENDIENTE}"
                       + (f" (por {f['rendicion_confirmada_por']} el {f['rendicion_confirmada_el']})"
                          if f["rendicion_estado"] == CONFIRMADA else ""))
        if f["estado"] == ANULADO:
            st.warning(f"Anulado: {f['motivo_anulacion']}")
        if not ok:
            st.info(motivo)
            return
        c1, c2 = st.columns(2)
        fe = c1.date_input("Fecha", value=f["_fecha"].date() if pd.notna(f["_fecha"]) else ctx["hoy"],
                           format="DD/MM/YYYY", key=f"{k}_f")
        mon = c2.selectbox("Moneda", MONEDAS, index=MONEDAS.index(f["moneda"]) if f["moneda"] in MONEDAS else 0,
                           key=f"{k}_m", format_func=lambda m: "Pesos" if m == "ARS" else "Dólares")
        c3, c4 = st.columns(2)
        imp = c3.number_input("Importe", min_value=0.0, value=float(f["_importe"]), step=1000.0, format="%.2f",
                              key=f"{k}_i")
        cot = c4.number_input("Cotización del día", min_value=0.0, value=float(f["_cotizacion"]), step=10.0,
                              format="%.2f", key=f"{k}_c", disabled=mon != "USD")
        pac, dni = f["paciente"], f["dni"]
        if f["tipo"] == INGRESO:
            c5, c6 = st.columns([1.6, 1])
            pac = c5.text_input("Paciente", value=f["paciente"], key=f"{k}_p")
            dni = c6.text_input("DNI", value=f["dni"], key=f"{k}_d")
        extra: dict[str, Any] = {}
        if f["tipo"] == EGRESO and (CON_SALIDAS or f["tipo_salida"]):
            c7, c8 = st.columns([1, 1.6])
            ts = c7.selectbox("Tipo de salida", TIPOS_SALIDA, key=f"{k}_ts",
                              index=TIPOS_SALIDA.index(f["tipo_salida"]) if f["tipo_salida"] in TIPOS_SALIDA else None)
            extra["tipo_salida"] = ts or ""
            extra["pagado_a"] = c8.text_input("Quién recibe", value=f["pagado_a"], key=f"{k}_pa")
            if ts in PERSONAL:
                try:
                    agenda = ctx["leer"](TABLA_AGENDA)
                except Exception:
                    agenda = None
                ops = list(dict.fromkeys(([f["cirugia"]] if f["cirugia"] else []) + cirugias(agenda, ctx["hoy"])))
                extra["cirugia"] = st.selectbox("Cirugía (opcional)", ops, key=f"{k}_cir", placeholder="Sin cirugía",
                                                index=ops.index(f["cirugia"]) if f["cirugia"] in ops else None) or ""
        con = st.text_input("Concepto", value=concepto_visible(f), key=f"{k}_co")
        obs = st.text_input("Observaciones", value=f["observaciones"], key=f"{k}_o")
        if CON_MEDICACION and f["tipo"] == INGRESO:
            extra["rubro"] = MEDICACION if st.checkbox(MEDICACION, value=bool(f["_medicacion"]), key=f"{k}_med") else ""
        if CON_PROFESIONALES and f["tipo"] == INGRESO:
            ops = list(dict.fromkeys(([f["profesional"]] if f["profesional"] else [])
                                     + _nombres_prof(preparar(ctx["leer"](TABLA)), ctx)))
            extra["profesional"] = st.selectbox("De un profesional", ops, key=f"{k}_prof", placeholder="No",
                                                index=ops.index(f["profesional"]) if f["profesional"] in ops else None,
                                                accept_new_options=True) or ""
        if f["tipo"] == RENDICION_PROF:
            extra["recibio"] = st.text_input("Recibió", value=f["recibio"], key=f"{k}_rec")
        if CON_MEDICACION and f["tipo"] == RENDICION:
            extra["importe_medicacion"] = st.number_input("De eso, medicación", min_value=0.0,
                                                          value=float(f["_egreso_med"]), step=1000.0, format="%.2f",
                                                          key=f"{k}_imed")
        g1, g2 = st.columns(2)
        if g1.button("Guardar cambios", type="primary", use_container_width=True, key=f"{k}_g"):
            x, h, err = editar(ctx["leer"](TABLA), ctx["leer"](TABLA_HISTORIAL), f["id"],
                               {"fecha": fe, "moneda": mon, "importe": imp, "cotizacion": cot if mon == "USD" else "",
                                "paciente": pac, "dni": dni, "concepto": con, "observaciones": obs, **extra},
                               usuario=ctx["usuario"])
            if err:
                st.error(err)
            else:
                _guardar_todo(st, ctx, [(TABLA, x), (TABLA_HISTORIAL, h)], "Cambios guardados.")
        with g2.popover("Anular" if f["estado"] != ANULADO else "Restaurar", use_container_width=True):
            if f["estado"] != ANULADO:
                mot = st.text_input("Motivo", key=f"{k}_mot")
                if st.button("Confirmar anulación", key=f"{k}_an"):
                    x, h, err = anular(ctx["leer"](TABLA), ctx["leer"](TABLA_HISTORIAL), f["id"], mot,
                                       usuario=ctx["usuario"])
                    if err:
                        st.error(err)
                    else:
                        _guardar_todo(st, ctx, [(TABLA, x), (TABLA_HISTORIAL, h)], "Movimiento anulado.")
            elif st.button("Confirmar restauración", key=f"{k}_re"):
                x, h, err = anular(ctx["leer"](TABLA), ctx["leer"](TABLA_HISTORIAL), f["id"], "", usuario=ctx["usuario"],
                                   restaurar=True)
                if err:
                    st.error(err)
                else:
                    _guardar_todo(st, ctx, [(TABLA, x), (TABLA_HISTORIAL, h)], "Movimiento restaurado.")

    st.dialog("Movimiento", width="medium")(cuerpo)()


def _render_cargar(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    if CON_SALIDAS:
        que = st.segmented_control("Qué", ["Cobro", "Salida"], default="Cobro", key=f"{K}_n_que",
                                   label_visibility="collapsed") or "Cobro"
        if que == "Salida":
            _render_salida(st, d, ctx)
            return
    tipo = INGRESO  # en Caja Administración sólo hay ingresos: lo que sale de la caja es la rendición
    with st.form(f"{K}_nuevo", clear_on_submit=True):
        c1, c2, c3 = st.columns([1, 1, 1])
        fe = c1.date_input("Fecha", value=ctx["hoy"], format="DD/MM/YYYY", key=f"{K}_n_fecha")
        mon = c2.selectbox("Moneda", MONEDAS, key=f"{K}_n_moneda", format_func=lambda m: "Pesos" if m == "ARS" else "Dólares")
        imp = c3.number_input("Importe", min_value=0.0, step=1000.0, format="%.2f", key=f"{K}_n_importe")
        c4, c5 = st.columns([1.6, 1])
        pac = c4.text_input("Paciente", key=f"{K}_n_pac", placeholder="APELLIDO NOMBRE")
        dni = c5.text_input("DNI (opcional)", key=f"{K}_n_dni")
        c6, c7 = st.columns([1.6, 1])
        con = c6.text_input("Concepto", key=f"{K}_n_con", placeholder="Práctica o motivo")
        cot = c7.number_input("Cotización del día (si es en dólares)", min_value=0.0, step=10.0, format="%.2f",
                              key=f"{K}_n_cot")
        medio, rubro, prof = EFECTIVO, "", ""
        if CON_MEDICACION:
            c8, c9 = st.columns([1.6, 1])
            medio = c8.radio("Cobro", MEDIOS, horizontal=True, key=f"{K}_n_medio")
            rubro = MEDICACION if c9.checkbox(MEDICACION, key=f"{K}_n_med") else ""
        if CON_PROFESIONALES:
            prof = st.selectbox("De un profesional", _nombres_prof(d, ctx), index=None, key=f"{K}_n_prof",
                                placeholder="No: es de Vitae", accept_new_options=True) or ""
        obs = st.text_input("Observaciones (opcional)", key=f"{K}_n_obs")
        enviar = st.form_submit_button("Guardar", type="primary", use_container_width=True)
    if enviar:
        x, h, id_, err = alta(ctx["leer"](TABLA), ctx["leer"](TABLA_HISTORIAL), usuario=ctx["usuario"], tipo=tipo,
                              fecha_=fe, importe=imp, moneda=mon, cotizacion=cot, paciente=pac, dni=dni, concepto=con,
                              observaciones=obs, rubro=rubro, medio=medio, profesional=prof)
        if err:
            st.error(err)
            return
        n = x.loc[x["id"] == id_, "numero_recibo"].iloc[0]
        _guardar_todo(st, ctx, [(TABLA, x), (TABLA_HISTORIAL, h)],
                      f"Guardado. Recibo N° {nro(n)}: lo bajás con el botón de recibo en "
                      + (f"«{MERCADO_PAGO}». Queda pendiente hasta que {QUIEN} lo confirme." if medio == MERCADO_PAGO
                         else "«Caja»."))


def _render_salida(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    """Caja Quirófano: pago al personal de una cirugía o compra en efectivo a un proveedor (sin comprobante)."""
    v = st.session_state.get(f"{K}_s_v", 0)
    tipo_s = st.segmented_control("Tipo de salida", TIPOS_SALIDA, key=f"{K}_s_tipo_{v}") or ""
    c1, c2, c3 = st.columns([1, 1, 1])
    fe = c1.date_input("Fecha", value=ctx["hoy"], format="DD/MM/YYYY", key=f"{K}_s_fecha_{v}")
    mon = c2.selectbox("Moneda", MONEDAS, key=f"{K}_s_moneda_{v}",
                       format_func=lambda m: "Pesos" if m == "ARS" else "Dólares")
    imp = c3.number_input("Importe", min_value=0.0, step=1000.0, format="%.2f", key=f"{K}_s_importe_{v}")
    quien = st.text_input("Proveedor" if tipo_s == "Proveedor" else "Quién recibe", key=f"{K}_s_quien_{v}",
                          placeholder="NOMBRE DEL PROVEEDOR" if tipo_s == "Proveedor" else "APELLIDO NOMBRE")
    cir = ""
    if tipo_s in PERSONAL:
        try:
            agenda = ctx["leer"](TABLA_AGENDA)
        except Exception:
            agenda = None
        cir = st.selectbox("Cirugía (opcional)", cirugias(agenda, ctx["hoy"]), index=None, key=f"{K}_s_cir_{v}",
                           placeholder="Sin cirugía") or ""
    con = st.text_input("Concepto", key=f"{K}_s_con_{v}",
                        placeholder="Qué se compró" if tipo_s in ("Proveedor", "Otro", "") else "Qué se pagó")
    obs = st.text_input("Observaciones (opcional)", key=f"{K}_s_obs_{v}")
    if st.button("Registrar salida", type="primary", use_container_width=True, key=f"{K}_s_ok_{v}"):
        x, h, _, err = alta(ctx["leer"](TABLA), ctx["leer"](TABLA_HISTORIAL), usuario=ctx["usuario"], tipo=EGRESO,
                            fecha_=fe, importe=imp, moneda=mon, concepto=con, observaciones=obs, pagado_a=quien,
                            tipo_salida=tipo_s, cirugia=cir)
        if err:
            st.error(err)
            return
        mas = " Es más de lo que había en caja." if numero(imp) > saldo(d, mon) + 0.004 else ""
        st.session_state[f"{K}_s_v"] = v + 1
        _guardar_todo(st, ctx, [(TABLA, x), (TABLA_HISTORIAL, h)], f"Salida registrada: {dinero(numero(imp), mon)} a "
                      f"{_txt(quien).upper()}.{mas}")


def _nombres_prof(d: pd.DataFrame, ctx: dict[str, Any]) -> list[str]:
    try:
        hon = ctx["leer"](TABLA_HONORARIOS)
    except Exception:
        hon = None
    return nombres_profesionales(d, hon)


def datos_constancia(f: pd.Series | dict[str, Any]) -> dict[str, Any]:
    """Constancia de entrega de dinero a un profesional (con el formato del recibo, para firmar)."""
    return {"empresa": EMPRESA, "numero": nro(f.get("numero_constancia")),
            "fecha": fecha(f.get("fecha")).date() if pd.notna(fecha(f.get("fecha"))) else date.today(),
            "titulo": "CONSTANCIA DE ENTREGA", "etiqueta_de": "Entregamos a",
            "recibimos_de": _txt(f.get("profesional")), "concepto": _txt(f.get("concepto")),
            "importe": numero(f.get("importe")), "moneda": _txt(f.get("moneda")) or "ARS", "forma_pago": EFECTIVO,
            "renglones_extra": [("Recibió", _txt(f.get("recibio"))), ("Entregó", _txt(f.get("creado_por")))],
            "observaciones": _txt(f.get("observaciones")), "firma": "Firma y aclaración de quien recibe",
            "pie": "Constancia de entrega de dinero cobrado para el profesional en Caja Administración."}


def _render_rendir_prof(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    """Lo cobrado para cada profesional: cuánto falta entregarle, registrar la entrega y su constancia."""
    pend = a_rendir_profesionales(d)
    abiertos = pend[pend["pendiente"].abs() > 0.004]
    if len(abiertos):
        st.dataframe(pd.DataFrame({
            "Profesional": abiertos["profesional"], "Moneda": abiertos["moneda"].map({"ARS": "Pesos", "USD": "Dólares"}),
            "Cobrado": abiertos["cobrado"], "Entregado": abiertos["entregado"], "Falta entregar": abiertos["pendiente"],
            "Cobros": abiertos["cobros"]}), hide_index=True, use_container_width=True,
            column_config={c: st.column_config.NumberColumn(c, format="localized")
                           for c in ("Cobrado", "Entregado", "Falta entregar")})
    else:
        st.success("No hay plata de profesionales para entregar.")
    v = st.session_state.get(f"{K}_rp_v", 0)
    nombres = list(dict.fromkeys(list(abiertos["profesional"]) + _nombres_prof(d, ctx)))
    c1, c2 = st.columns([1.6, 1])
    prof = c1.selectbox("Profesional", nombres, index=0 if len(abiertos) else None, key=f"{K}_rp_prof_{v}",
                        placeholder="Elegí el profesional", accept_new_options=True) or ""
    mon = c2.selectbox("Moneda", MONEDAS, key=f"{K}_rp_mon_{v}", format_func=lambda m: "Pesos" if m == "ARS" else "Dólares")
    falta = float(pend.loc[(pend["profesional"] == _txt(prof).upper()) & (pend["moneda"] == mon), "pendiente"].sum())
    c3, c4 = st.columns(2)
    fe = c3.date_input("Fecha", value=ctx["hoy"], format="DD/MM/YYYY", key=f"{K}_rp_fecha_{v}")
    imp = c4.number_input("Importe que se entrega", min_value=0.0, step=1000.0, format="%.2f",
                          value=max(falta, 0.0), key=f"{K}_rp_imp_{prof}_{mon}_{v}")
    rec = st.text_input("Recibió", value=_txt(prof).upper(), key=f"{K}_rp_rec_{prof}_{v}")
    obs = st.text_input("Observaciones (opcional)", key=f"{K}_rp_obs_{v}")
    if st.button("Registrar entrega", type="primary", use_container_width=True, key=f"{K}_rp_ok_{v}",
                 icon=":material/payments:"):
        x, h, _, err = alta(ctx["leer"](TABLA), ctx["leer"](TABLA_HISTORIAL), usuario=ctx["usuario"],
                            tipo=RENDICION_PROF, fecha_=fe, importe=imp, moneda=mon, observaciones=obs,
                            profesional=prof, recibio=rec)
        if err:
            st.error(err)
            return
        mas = (" Es más de lo cobrado para ese profesional." if numero(imp) > falta + 0.004 else "")
        st.session_state[f"{K}_rp_v"] = v + 1
        _guardar_todo(st, ctx, [(TABLA, x), (TABLA_HISTORIAL, h)],
                      f"Entrega registrada: {dinero(numero(imp), mon)} a {_txt(prof).upper()}.{mas}")
    r = d[(d["tipo"] == RENDICION_PROF) & d["_activo"]].sort_values(["_fecha", "creado_el"], ascending=False)
    if r.empty:
        return
    st.markdown("##### Entregas")
    abrir = None
    for j, (i, f) in enumerate(r.head(40).iterrows()):
        c1, c2 = st.columns([3, 1], vertical_alignment="center")
        c1.markdown(f"**{f['_fecha']:%d/%m/%Y}** · {f['profesional']} · {dinero(f['_importe'], f['moneda'])} · "
                    f"entregó {f['creado_por'] or '—'} · recibió {f['recibio'] or f['profesional']}"
                    + (f" · {f['observaciones']}" if f["observaciones"] else ""))
        if c2.button("Constancia", key=f"{K}_rp_pdf_{f['id']}", icon=":material/picture_as_pdf:",
                     use_container_width=True):
            abrir = i
    if abrir is not None:
        _dialogo_constancia(st, d.loc[abrir], ctx)


def _dialogo_constancia(st: Any, f: pd.Series, ctx: dict[str, Any]) -> None:
    from vitae.core.descarga import html_botones
    from vitae.modulos import recibos as rc

    datos = datos_constancia(f)

    def cuerpo() -> None:
        import streamlit.components.v1 as components

        st.markdown(f"**Constancia N° {datos['numero']}** · {datos['recibimos_de']} · "
                    f"{rc.dinero(datos['importe'], datos['moneda'])}")
        components.html(html_botones(rc.pdf_recibo(datos, ctx.get("logo")), f"constancia_{datos['numero']}.pdf",
                                     "Constancia (PDF)", mime="application/pdf",
                                     titulo=f"Constancia de entrega N° {datos['numero']}"), height=64)

    st.dialog("Constancia de entrega", width="medium")(cuerpo)()


def _render_rendir(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    c1, c2 = st.columns(2)
    fe = c1.date_input("Fecha", value=ctx["hoy"], format="DD/MM/YYYY", key=f"{K}_r_fecha")
    mon = c2.selectbox("Moneda", MONEDAS, key=f"{K}_r_moneda", format_func=lambda m: "Pesos" if m == "ARS" else "Dólares")
    v = st.session_state.get(f"{K}_r_v", 0)
    med = 0.0
    if CON_MEDICACION:  # propone lo que hay de cada parte; se puede cambiar
        c3, c4 = st.columns(2)
        imp = c3.number_input("General", min_value=0.0, step=1000.0, format="%.2f", key=f"{K}_r_gen_{mon}_{v}",
                              value=max(saldo(d, mon, rubro=GENERAL), 0.0))
        med = c4.number_input(MEDICACION, min_value=0.0, step=1000.0, format="%.2f", key=f"{K}_r_med_{mon}_{v}",
                              value=max(saldo(d, mon, rubro=MEDICACION), 0.0))
    else:
        imp = st.number_input("Importe que se entrega", min_value=0.0, step=1000.0, format="%.2f",
                              key=f"{K}_r_importe_{v}")
    obs = st.text_input("Observaciones (opcional)", key=f"{K}_r_obs_{v}")
    enviar = st.button("Registrar rendición", type="primary", use_container_width=True, key=f"{K}_r_ok_{v}")
    if enviar:
        if CON_MEDICACION and (numero(imp) > saldo(d, mon, rubro=GENERAL) + 0.004
                               or numero(med) > saldo(d, mon, rubro=MEDICACION) + 0.004):
            st.warning("Es más de lo que hay en caja; se registra igual.")
        elif numero(imp) > saldo(d, mon) + 0.004:
            st.warning("El importe es mayor que lo que hay en caja; se registra igual.")
        x, h, _, err = alta(ctx["leer"](TABLA), ctx["leer"](TABLA_HISTORIAL), usuario=ctx["usuario"], tipo=RENDICION,
                            fecha_=fe, importe=imp, moneda=mon, observaciones=obs, importe_medicacion=med)
        if err:
            st.error(err)
            return
        st.session_state[f"{K}_r_v"] = v + 1
        _guardar_todo(st, ctx, [(TABLA, x), (TABLA_HISTORIAL, h)], "Rendición registrada: queda pendiente hasta que "
                      f"{QUIEN} la confirme.")
    r = d[(d["tipo"] == RENDICION) & d["_activo"]].sort_values("_fecha", ascending=False)
    if r.empty:
        return
    st.markdown("##### Rendiciones")
    for _, f in r.head(40).iterrows():
        c1, c2 = st.columns([3, 1.2], vertical_alignment="center")
        estado = f["rendicion_estado"] or PENDIENTE
        partes = (f" (general {dinero(f['_importe'] - f['_egreso_med'], f['moneda'])} · medicación "
                  f"{dinero(f['_egreso_med'], f['moneda'])})" if f["_egreso_med"] > 0 else "")
        c1.markdown(f"**{f['_fecha']:%d/%m/%Y}** · {dinero(f['_importe'], f['moneda'])}{partes} · "
                    f"{'✅ ' if estado == CONFIRMADA else '⏳ '}{estado}"
                    + (f" · {f['observaciones']}" if f["observaciones"] else ""))
        if not ctx["es_ramiro"]:
            continue
        if estado != CONFIRMADA:
            if c2.button("Recibido", key=f"{K}_conf_{f['id']}", type="primary", icon=":material/check:",
                         use_container_width=True):
                x, h, vmr, err = confirmar_rendicion(ctx["leer"](TABLA), ctx["leer"](TABLA_HISTORIAL),
                                                     ctx["leer"](TABLA_CAJA_VMR), f["id"], usuario=ctx["usuario"])
                if err:
                    st.error(err)
                else:
                    _guardar_todo(st, ctx, [(TABLA_CAJA_VMR, vmr), (TABLA, x), (TABLA_HISTORIAL, h)],
                                  f"Rendición confirmada: entró en {DESTINO_LARGO}.")
        elif c2.button("Deshacer", key=f"{K}_desc_{f['id']}", icon=":material/undo:", use_container_width=True,
                       help=f"Vuelve a pendiente y la saca de {DESTINO}"):
            x, h, vmr, err = desconfirmar_rendicion(ctx["leer"](TABLA), ctx["leer"](TABLA_HISTORIAL),
                                                    ctx["leer"](TABLA_CAJA_VMR), f["id"], usuario=ctx["usuario"])
            if err:
                st.error(err)
            else:
                _guardar_todo(st, ctx, [(TABLA_CAJA_VMR, vmr), (TABLA, x), (TABLA_HISTORIAL, h)],
                              f"Confirmación deshecha: se sacó de {DESTINO}.")


def _render_mp(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    """Cobros por Mercado Pago: con recibo; entran en Caja VMR → Mercado Pago cuando Ramiro los confirma."""
    r = d[(d["tipo"] == INGRESO) & d["_mp"] & ~d["_historico"]].copy()
    if r.empty:
        st.info("No hay cobros por Mercado Pago.")
        return
    r["_pend"] = (r["mp_estado"] != CONFIRMADA) & r["_activo"]
    r = r.sort_values(["_pend", "_fecha", "_orden"], ascending=[False, False, False])
    abrir = None
    for j, (i, f) in enumerate(r.head(80).iterrows()):
        estado = ANULADO if not f["_activo"] else (f["mp_estado"] or PENDIENTE)
        c1, c2, c3 = st.columns([3, 0.4, 1.2], vertical_alignment="center")
        c1.markdown(f"**{f['_fecha']:%d/%m/%Y}** · N° {nro(f['numero_recibo'])} · {f['paciente']} · "
                    f"{dinero(f['_importe'], f['moneda'])}" + (f" · {f['concepto']}" if f["concepto"] else "")
                    + (f" · {MEDICACION.lower()}" if f["_medicacion"] else "")
                    + f" · {'✅ ' if estado == CONFIRMADA else '⏳ ' if estado == PENDIENTE else ''}{estado}")
        if f["_activo"] and c2.button("", icon=":material/receipt_long:", key=f"{K}_mp_rec_{j}", type="tertiary",
                                      help="Recibo de pago (PDF)"):
            abrir = i
        if not ctx["es_ramiro"] or not f["_activo"]:
            continue
        if estado != CONFIRMADA:
            if c3.button("Recibido", key=f"{K}_mp_ok_{f['id']}", type="primary", icon=":material/check:",
                         use_container_width=True):
                x, h, vmr, err = confirmar_mp(ctx["leer"](TABLA), ctx["leer"](TABLA_HISTORIAL),
                                              ctx["leer"](TABLA_CAJA_VMR), f["id"], usuario=ctx["usuario"])
                if err:
                    st.error(err)
                else:
                    _guardar_todo(st, ctx, [(TABLA_CAJA_VMR, vmr), (TABLA, x), (TABLA_HISTORIAL, h)],
                                  f"Cobro confirmado: entró en {DESTINO} → {MERCADO_PAGO}.")
        elif c3.button("Deshacer", key=f"{K}_mp_des_{f['id']}", icon=":material/undo:", use_container_width=True,
                       help=f"Vuelve a pendiente y lo saca de {DESTINO}"):
            x, h, vmr, err = desconfirmar_mp(ctx["leer"](TABLA), ctx["leer"](TABLA_HISTORIAL),
                                             ctx["leer"](TABLA_CAJA_VMR), f["id"], usuario=ctx["usuario"])
            if err:
                st.error(err)
            else:
                _guardar_todo(st, ctx, [(TABLA_CAJA_VMR, vmr), (TABLA, x), (TABLA_HISTORIAL, h)],
                              f"Confirmación deshecha: se sacó de {DESTINO}.")
    if abrir is not None:
        _dialogo_recibo(st, d.loc[abrir], ctx)


def _render_analisis(st: Any, d: pd.DataFrame, hoy: date) -> None:
    from vitae.core.helpers import nombre_mes_es

    m = analisis_mensual(d)
    if m.empty:
        st.info("Todavía no hay ingresos para analizar.")
        return
    p = promedios(m, hoy)
    hay_usd = bool((m["Dólares sin cotización"] > 0).any())

    def _mas_usd(k: str) -> str:
        return f" + {dinero(p[k], 'USD')}" if hay_usd and p[k] else ""

    _kpis(st, [("Promedio mensual", dinero(p["todo"]) + _mas_usd("usd_todo"), f"{p['meses']} meses cerrados"),
               ("Últimos 12 meses", dinero(p["12"]) + _mas_usd("usd_12"), "promedio por mes"),
               ("Últimos 6 meses", dinero(p["6"]) + _mas_usd("usd_6"), "promedio por mes"),
               ("Mejor mes", dinero(m["Total en pesos"].max()), nombre_mes_es(m.loc[m["Total en pesos"].idxmax(), "_mes"]))])
    eje = pd.DatetimeIndex([pd.Period(x, freq="M").to_timestamp() for x in m["_mes"]], name="Mes")
    if hay_usd:
        c1, c2 = st.columns(2)
        c1.markdown("##### Pesos")
        c1.bar_chart(pd.DataFrame({"Pesos": m["Total en pesos"].values}, index=eje), height=240)
        c2.markdown("##### Dólares")
        c2.bar_chart(pd.DataFrame({"Dólares": m["Dólares sin cotización"].values}, index=eje), height=240,
                     color="#2e7d32")
    else:
        st.bar_chart(pd.DataFrame({"Total en pesos": m["Total en pesos"].values}, index=eje), height=260)
    vista = m.drop(columns=["_mes"]).iloc[::-1].copy()
    vista["Mes"] = vista["Mes"].map(nombre_mes_es)
    cfg = {c: st.column_config.NumberColumn(c, format="$ %.2f") for c in ("Pesos", "Dólares en pesos", "Total en pesos")}
    cfg["Dólares"] = st.column_config.NumberColumn("Dólares", format="US$ %.2f")
    cfg["Dólares sin cotización"] = st.column_config.NumberColumn("Dólares sin cotización", format="US$ %.2f")
    st.dataframe(vista, hide_index=True, use_container_width=True, column_config=cfg)
    ing = d[(d["tipo"] == INGRESO) & d["_activo"]]
    if len(ing):
        sin_cot = (ing["moneda"] == "USD") & (ing["_cotizacion"] <= 0)
        por = (ing.assign(c=ing["concepto"].map(lambda t: _txt(t).upper() or "SIN CONCEPTO"),
                          p=ing["_en_pesos"].where(~sin_cot, 0.0), u=ing["_importe"].where(sin_cot, 0.0))
               .groupby("c").agg(Recibos=("id", "count"), Pesos=("p", "sum"), Dolares=("u", "sum"))
               .sort_values(["Pesos", "Dolares"], ascending=False).head(15).reset_index()
               .rename(columns={"c": "Concepto", "Dolares": "Dólares"}))
        if not hay_usd:
            por = por.drop(columns=["Dólares"])
        st.markdown("##### Por concepto")
        st.dataframe(por, hide_index=True, use_container_width=True,
                     column_config={"Pesos": st.column_config.NumberColumn("Pesos", format="$ %.2f"),
                                    "Dólares": st.column_config.NumberColumn("Dólares", format="US$ %.2f")})


def _render_historial(st: Any, leer: Callable[[str], pd.DataFrame]) -> None:
    h = leer(TABLA_HISTORIAL)
    if not isinstance(h, pd.DataFrame) or h.empty or len(h.columns) < 3:
        st.info("Todavía no hay cambios registrados.")
        return
    h = h.rename(columns={c: str(c).strip().lower() for c in h.columns})
    for c in COL_HISTORIAL:
        if c not in h.columns:
            h[c] = ""
    h = h[COL_HISTORIAL].iloc[::-1]
    quien = st.selectbox("Usuario", ["Todos"] + sorted({_txt(u) for u in h["usuario"] if _txt(u)}), key=f"{K}_h_u")
    if quien != "Todos":
        h = h[h["usuario"] == quien]
    st.dataframe(h.rename(columns={"fecha_hora": "Cuándo", "usuario": "Quién", "numero_recibo": "Recibo",
                                   "accion": "Acción", "campo": "Dato", "antes": "Antes", "despues": "Después"})
                 .drop(columns=["id"]), hide_index=True, use_container_width=True)


def _render_importar(st: Any, d: pd.DataFrame, ctx: dict[str, Any]) -> None:
    arch = st.file_uploader("Excel de ingresos", type=["xlsm", "xlsx", "xls", "csv"], key=f"{K}_imp_arch")
    if arch is None:
        return
    try:
        hojas = leer_excel(arch.getvalue(), arch.name)
    except Exception as exc:
        st.error(f"No pude leer el archivo ({type(exc).__name__}).")
        return
    if not hojas:
        st.warning("El archivo está vacío.")
        return
    nombres = list(hojas)
    sug = hoja_sugerida(hojas)
    hoja = st.selectbox("Hoja", nombres, index=nombres.index(sug) if sug in nombres else 0,
                        key=f"{K}_imp_hoja_{arch.name}") if len(hojas) > 1 else nombres[0]
    df = hojas[hoja]
    auto = detectar_columnas(df)
    opciones = ["—"] + [c for c in df.columns if c != MONEDA_COL]
    etiquetas = {"recibo": "N° de recibo", "fecha": "Fecha", "paciente": "Paciente", "importe": "Importe",
                 "concepto": "Concepto", "dni": "DNI", "usd": "Importe en dólares", "moneda": "Moneda",
                 "cotizacion": "Cotización", "observaciones": "Observaciones"}
    cols = st.columns(5)
    mapa = {}
    for j, (clave, etq) in enumerate(etiquetas.items()):
        v = cols[j % 5].selectbox(etq, opciones, index=opciones.index(auto[clave]) if auto.get(clave) in opciones else 0,
                                  key=f"{K}_imp_{clave}_{hoja}")
        if v != "—":
            mapa[clave] = v
    umbral = 0.0
    sin_moneda = "moneda" not in mapa and "usd" not in mapa
    if sin_moneda:
        umbral = float(st.number_input("Importes menores a esto son dólares", min_value=0.0, value=10000.0,
                                       step=1000.0, format="%.0f", key=f"{K}_imp_umbral"))
    filas = filas_importables(df, mapa, umbral_usd=umbral)
    if filas.empty:
        st.warning("No encontré ingresos con fecha e importe. Revisá las columnas elegidas.")
        return
    ars, usd = filas[filas["moneda"] == "ARS"], filas[filas["moneda"] == "USD"]
    recs = sorted(int(r) for r in filas["recibo"] if r)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Ingresos", len(filas))
    c2.metric("Fechas", f"{filas['fecha'].min():%d/%m/%y} a {filas['fecha'].max():%d/%m/%y}")
    c3.metric("Pesos", dinero(ars["importe"].sum()))
    c4.metric("Dólares", dinero(usd["importe"].sum(), "USD"))
    if recs:
        rep = sorted({r for r in recs if recs.count(r) > 1})
        st.caption(f"Recibos {nro(recs[0])} a {nro(recs[-1])} · el próximo en la app será {nro(recs[-1] + 1)}"
                   + (f" · repetidos: {', '.join(nro(r) for r in rep[:10])}" if rep else ""))
    chicos = int((filas["moneda_segun"] == "Importe chico").sum())
    if chicos:
        st.warning(f"{chicos} importes quedaron en dólares por ser menores a {dinero(umbral)}. Revisá la columna "
                   "Moneda antes de importar.")
    vista = filas.assign(fecha=filas["fecha"].dt.strftime("%d/%m/%Y"),
                         recibo=[nro(r) if r else "" for r in filas["recibo"]])
    cc = st.column_config
    ed = st.data_editor(
        vista[["recibo", "fecha", "paciente", "concepto", "moneda", "importe", "moneda_segun"]],
        key=f"{K}_imp_ed_{hoja}_{umbral}", hide_index=True, use_container_width=True, num_rows="fixed",
        disabled=["recibo", "fecha", "paciente", "concepto", "importe", "moneda_segun"],
        column_config={"recibo": "Recibo", "fecha": "Fecha", "paciente": "Paciente", "concepto": "Concepto",
                       "moneda": cc.SelectboxColumn("Moneda", options=MONEDAS, required=True),
                       "importe": cc.NumberColumn("Importe", format="%.2f"), "moneda_segun": "Moneda según"})
    filas = filas.assign(moneda=list(ed["moneda"]))
    historico = st.checkbox("Es histórico (sólo para el análisis, no suma al saldo)", value=True, key=f"{K}_imp_hist")
    if st.button(f"Importar {len(filas)} ingresos", type="primary", key=f"{K}_imp_ok", icon=":material/upload:"):
        x, h, n = importar(ctx["leer"](TABLA), ctx["leer"](TABLA_HISTORIAL), filas, usuario=ctx["usuario"],
                           historico=historico)
        _guardar_todo(st, ctx, [(TABLA, x), (TABLA_HISTORIAL, h)],
                      f"Importados {n} ingresos" + (" con sus números de recibo." if recs else
                                                    ". Los recibos quedaron numerados por fecha."))
