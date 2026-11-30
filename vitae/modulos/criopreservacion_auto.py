"""Criopreservación al día sola: lo que aparece en Facturación VMR y en la Agenda se carga sin pedir confirmación.

- **Mantenimiento facturado a una obra social** (Facturación VMR: «mantenimiento» + crio / embriones / óvulos /
  semen; no particular) → cobertura de obra social por 12 meses en la crio de esa paciente. Sólo si la factura es
  de cerca del vencimiento o después (desde 4 meses antes) y posterior a lo que ya decía la planilla.
- **Crio nueva facturada** (criopreservación / vitrificación que no es mantenimiento) de una paciente que no tiene
  una crio de esa fecha (±15 días) → se da de alta. Cantidad y primer año quedan «para revisar» y la crio queda
  «Sin datos» hasta completarlos (para no inventar deuda).
- **TEC realizada** en la Agenda (transferencia de embriones criopreservados) → descongelamiento de los embriones
  (la cantidad si está escrita, si no 1; nunca más de los que quedan).

Cada cosa queda en la historia con usuario «automático» y una referencia: nunca se carga dos veces.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date
from typing import Any

import pandas as pd

from vitae.modulos import criopreservacion as cr

_PARTICULAR = re.compile(r"\b(part|particular|s c|sin cargo|sin obra social)\b")
_MANT = re.compile(r"\b(mant\w*|anualidad|renovacion)\b")
_CRIO = re.compile(r"\b(crio\w*|vitrif\w*)\b")
_MATERIAL = re.compile(r"\b(crio\w*|embri\w*|ovoc\w*|ovul\w*|semen|vitrif\w*)\b")
_TEC = re.compile(r"\b(tec|transfer\w* (de )?embri\w* (crio\w*|congel\w*|vitrif\w*)|descongel\w*)\b")


def _ref(origen: str, *partes: Any) -> str:
    return f"{origen}:" + hashlib.md5("|".join(cr._norm(p) for p in partes).encode()).hexdigest()[:12].upper()


def _tipo(texto: str) -> str:
    n = cr._norm(texto)
    if "semen" in n:
        return "Semen"
    if "ovoc" in n or "ovul" in n:
        return "Óvulos"
    return "Embriones"


def _buscar(d: pd.DataFrame, nombre: str, tipo: str = "", vivas: bool = True) -> pd.Series | None:
    x = d[d["_situacion"] != cr.FINALIZADA] if vivas else d
    if tipo:
        x = x[x["tipo"] == tipo]
    mejores = [(cr.parecido(nombre, p + " " + pa), i) for i, p, pa in zip(x.index, x["paciente"], x["pareja"])]
    mejores = [(sc, i) for sc, i in mejores if sc >= 0.75]
    if not mejores:
        return None
    mejores.sort(key=lambda z: (-z[0], -(x.at[z[1], "_fecha_crio"].value if pd.notna(x.at[z[1], "_fecha_crio"]) else 0)))
    return x.loc[mejores[0][1]]


def _desde_planilla(r: pd.Series) -> pd.Timestamp:
    """Lo anterior a esta fecha ya estaba en la planilla (o es de antes de la crio)."""
    fs = [f for f in (cr._ultima_fecha_planilla(r["planilla"]), r["_fecha_crio"]) if pd.notna(f)]
    return max(fs) if fs else pd.Timestamp.min


def _facturacion(raw_fact: pd.DataFrame | None) -> pd.DataFrame:
    if cr._vacio(raw_fact):
        return pd.DataFrame()
    from vitae.modulos import facturacion as fx

    data, _ = fx._prepare_facturacion(raw_fact)
    if data.empty:
        return data
    fecha = data["_fecha_servicio"]
    if "_fecha_dia" in data.columns:
        fecha = fecha.combine_first(pd.to_datetime(data["_fecha_dia"], errors="coerce"))
    data = data.assign(_f=fecha.combine_first(data["_fecha_base"]))
    anulada = data["_estado_norm"].astype(str).str.contains("anul", na=False)
    return data[~anulada & data["_f"].notna() & (data["_paciente"].astype(str).str.strip() != "")]


def _agenda(raw_ag: pd.DataFrame | None) -> pd.DataFrame:
    if cr._vacio(raw_ag):
        return pd.DataFrame()
    from vitae.modulos import quirofano as qx

    _, ag, _ = qx._preparar_dataframe(raw_ag)
    return ag[(ag["estado"] == "Realizado") & ag["_fecha_dt"].notna() & (ag["paciente"].astype(str).str.strip() != "")]


def sincronizar(raw: pd.DataFrame | None, mov: pd.DataFrame | None, raw_fact: pd.DataFrame | None,
                raw_agenda: pd.DataFrame | None, hoy: date | None = None
                ) -> tuple[pd.DataFrame | None, pd.DataFrame | None, list[str]]:
    """(crios si cambiaron, movimientos si cambiaron, qué se cargó)."""
    hoy = hoy or cr._hoy()
    x, m = cr.normalizar(raw), cr.normalizar_mov(mov)
    if x.empty:
        return None, None, []
    refs = set(m["ref"]) | set(x["ref"])
    hechos: list[str] = []
    cambio_x = cambio_m = False
    # 1) Facturación VMR: coberturas y crios nuevas
    try:
        fact = _facturacion(raw_fact)
    except Exception:
        fact = pd.DataFrame()
    if len(fact):
        d = cr.preparar(x, m, hoy)
        ult_crio = d["_fecha_crio"].max()
        for _, f in fact.sort_values("_f").iterrows():
            proc = cr._norm(f["_procedimiento"])
            if not _MATERIAL.search(proc):
                continue
            es_mant = bool(_MANT.search(proc))
            if not es_mant and not _CRIO.search(proc):
                continue
            if not es_mant:  # «CRIO 2026», «CRIO 25-26» o en el aniversario de una crio que ya tiene = mantenimiento
                previa = _buscar(d, f["_paciente"], _tipo(proc))
                if previa is not None and pd.notna(previa["_fecha_crio"]) and f["_f"] > previa["_fecha_crio"] + pd.Timedelta(days=60):
                    aniv = abs(((f["_f"] - previa["_fecha_crio"]).days % 365) - 182) >= 122  # a ±60 días del aniversario
                    if re.search(r"\b(20\d{2}|\d{2} \d{2})\b", proc) or aniv:
                        es_mant = True
            ref = _ref("FACT", f["_paciente"], f["_f"].strftime("%Y-%m-%d"), proc)
            if ref in refs:
                continue
            os_ = cr._txt(f["_obra_social"]).upper()
            if es_mant:
                if _PARTICULAR.search(cr._norm(os_)) or os_ == "SIN OBRA SOCIAL":
                    continue  # lo particular se cobra por caja
                r = _buscar(d, f["_paciente"], _tipo(proc) if re.search(r"semen|ovoc|ovul", proc) else "")
                if r is None or f["_f"] <= _desde_planilla(r):
                    continue
                if pd.notna(r["_hasta"]) and f["_f"] < r["_hasta"] - pd.Timedelta(days=120):
                    continue
                res = cr.registrar_pago(x, m, None, None, r["id"], usuario=cr.AUTOMATICO, fecha_=f["_f"],
                                        forma="Obra social", meses=12, hoy=hoy,
                                        detalle=f"Facturado a {os_} en Facturación VMR: {f['_procedimiento']}")
                if res["error"]:
                    continue
                m = res["mov"]
                m.loc[m.index[-1], "ref"] = ref
                refs.add(ref)
                cambio_m = True
                hechos.append(f"Cobertura de {os_} para {r['paciente']}")
                d = cr.preparar(x, m, hoy)
            else:
                if pd.isna(ult_crio) or f["_f"] <= ult_crio - pd.Timedelta(days=15):
                    continue  # lo de antes ya estaba en la planilla
                tipo = _tipo(proc)
                misma = d[(d["_pkey"] == cr.clave_paciente(f["_paciente"])) | d["paciente"].map(
                    lambda p: cr.parecido(p, f["_paciente"]) >= 0.75)]
                misma = misma[(misma["tipo"] == tipo) & misma["_fecha_crio"].notna()
                              & ((misma["_fecha_crio"] - f["_f"]).abs() <= pd.Timedelta(days=15))]
                if len(misma):
                    refs.add(ref)
                    continue
                fila = {c: "" for c in x.columns}
                fila.update({"id": f"CR-{ref.split(':')[1][:10]}", "tipo": tipo, "fecha_crio": f["_f"].strftime("%Y-%m-%d"),
                             "paciente": cr._txt(f["_paciente"]).upper(), "obra_social": os_,
                             "medico": cr._txt(f.get("_medico", "")).upper().replace("SIN MÉDICO", ""),
                             "primer_anio": "Sin dato", "estado": cr.VIGENTE, "hoja": "Facturación VMR", "ref": ref,
                             "revisar": "cargada sola desde Facturación VMR: completar cantidad, primer año y contacto",
                             "creado_por": cr.AUTOMATICO, "creado_el": cr._ahora()})
                x = pd.concat([x, pd.DataFrame([fila], columns=x.columns)], ignore_index=True)
                refs.add(ref)
                cambio_x = True
                hechos.append(f"Crio nueva de {fila['paciente']} ({tipo.lower()}, {f['_f']:%d/%m/%Y})")
                d = cr.preparar(x, m, hoy)
    # 2) Agenda: TEC realizadas → descongelamiento
    try:
        ag = _agenda(raw_agenda)
    except Exception:
        ag = pd.DataFrame()
    if len(ag):
        d = cr.preparar(x, m, hoy)
        for _, a in ag.sort_values("_fecha_dt").iterrows():
            texto = cr._norm(f"{a['procedimiento']} {a.get('observaciones', '')}")
            if not _TEC.search(texto):
                continue
            fa = pd.Timestamp(a["_fecha_dt"]).normalize()
            ref = _ref("AGENDA", a["paciente"], fa.strftime("%Y-%m-%d"), a["procedimiento"])
            if ref in refs:
                continue
            r = _buscar(d, a["paciente"], "Embriones")
            if r is None or fa <= _desde_planilla(r) or (pd.notna(r["_fecha_crio"]) and fa <= r["_fecha_crio"]):
                continue
            mc = re.search(r"(\d+)\s*(embr|emb\b)", texto)
            n = int(mc[1]) if mc else 1
            if pd.notna(r["_quedan"]):
                if r["_quedan"] < 1:
                    continue
                n = min(n, int(r["_quedan"]))
            nuevo, err = cr.registrar_uso(m, d, r["id"], usuario=cr.AUTOMATICO, tipo=cr.DESCONGELAMIENTO, fecha_=fa,
                                          cantidad=n, resultado="Transferido", ref=ref,
                                          detalle=f"TEC del {fa:%d/%m/%Y} (Agenda Quirófano)"
                                          + ("" if mc else " · cantidad no escrita: se tomó 1"))
            if err:
                continue
            m = nuevo
            refs.add(ref)
            cambio_m = True
            hechos.append(f"TEC de {r['paciente']}: {n} {cr.unidad('Embriones', n)} descongelado(s)")
            d = cr.preparar(x, m, hoy)
    return (x if cambio_x else None), (m if cambio_m else None), hechos
