"""Criopreservación: cargar un archivo de pagos recientes (Ramiro, 4/12/2026: «RENOVACIONES RECIENTES CRIO»).

Una fila por pago: FECHA, OBRA SOCIAL (o cómo pagó: PART, EFT, TRANSF, TARJ, OSDE, IPS, FACTURADO…), PACIENTE,
OBSERVACIONES, MANT /CRIO (años: 24, «25-26», «24 Y 25»…) y TOTAL (a veces en miles; en dólares para la crio inicial;
con puntos y comas). Cada pago se propone para su crio y dice si es nuevo, si ya estaba o si hay que revisarlo; nada
se pisa ni se duplica.

Reglas que eligió Ramiro:
- Paciente que no está y el pago es de crio inicial → se crea la crio (fecha = fecha del pago, tipo del texto),
  con el primer año pago. Si no es crio inicial, queda para revisar.
- Pagos «a cuenta» (parciales): se anotan sin mover el vencimiento; el pago que dice «cancela» cubre el año.
- Crio inicial: cubre el primer año.
- Ya estaba: el mismo pago en la crio (±7 días, mismo importe; o cobertura de obra social), un recibo de Caja
  Administración que ya es de un pago de crio, lo que la planilla vieja ya tenía, o una fila de este archivo
  cargada antes. Un recibo de Caja Administración del mismo pago que todavía no es de ninguna crio se vincula.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date
from typing import Any

import pandas as pd

from vitae.modulos import criopreservacion as cr

MANT, A_CUENTA, INICIAL, OBRA = "Mantenimiento", "A cuenta", "Crio inicial", "Obra social"
QUE_ES = [MANT, A_CUENTA, INICIAL, OBRA]
NUEVO, YA, REVISAR = "Nuevo", "Ya estaba", "Revisar"
NUEVA = "Nueva crio"
_REF = "PAGOS-ARCHIVO:"
_MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "setiembre",
          "octubre", "noviembre", "diciembre")
_NUM_PAL = {"un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7,
            "ocho": 8, "nueve": 9, "diez": 10, "once": 11, "doce": 12}


def _txt(v: Any) -> str:
    return cr._txt(v)


def _n(t: Any) -> str:
    return cr._norm(t)


# ---------------------------------------------------------------------------
# Leer el archivo
# ---------------------------------------------------------------------------
def leer(nombre: str, contenido: bytes) -> pd.DataFrame:
    """Las filas de pagos del archivo (xlsx / xlsm), de la hoja que tenga FECHA y PACIENTE."""
    import io

    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(contenido), data_only=True, read_only=True)
    for ws in wb.worksheets:
        try:
            ws.reset_dimensions()
        except Exception:
            pass
        filas = list(ws.iter_rows(values_only=True))
        cab = None
        for i, r in enumerate(filas[:30]):
            celdas = [_n(c) for c in r]
            if "fecha" in celdas and "paciente" in celdas:
                cab = i
                break
        if cab is None:
            continue
        nombres = [_n(c) for c in filas[cab]]

        def col(*claves: str) -> int | None:
            for k in claves:
                for j, nm in enumerate(nombres):
                    if nm.startswith(k):
                        return j
            return None

        jf, jo, jp, jb = col("fecha"), col("obra"), col("paciente"), col("observ")
        jm, jt = col("mant"), col("total")
        out = []
        for k, r in enumerate(filas[cab + 1:], start=cab + 2):
            r = list(r) + [None] * 12
            pac = _txt(r[jp]) if jp is not None else ""
            if not pac:
                continue
            total = r[jt] if jt is not None else None
            obs = _txt(r[jb]) if jb is not None else ""
            if total in (None, "") and obs:  # el total escrito al final de la observación
                m = re.search(r"\s{3,}([\d.,]+)\s*$", obs)
                if m:
                    total, obs = m.group(1), obs[:m.start()].strip()
            out.append({"fila": k, "fecha": cr.fecha(r[jf]) if jf is not None else pd.NaT,
                        "como": _txt(r[jo]) if jo is not None else "", "paciente": re.sub(r"\s+", " ", pac).strip(),
                        "observaciones": obs, "mant": _txt(r[jm]) if jm is not None else "", "total": _txt(total)})
        return pd.DataFrame(out, columns=["fila", "fecha", "como", "paciente", "observaciones", "mant", "total"])
    return pd.DataFrame(columns=["fila", "fecha", "como", "paciente", "observaciones", "mant", "total"])


# ---------------------------------------------------------------------------
# Entender cada fila
# ---------------------------------------------------------------------------
def forma_de(como: str, total: str) -> str:
    n = _n(f"{como} {total}")
    if re.search(r"\b(osde|ips|ipss|osprera|swiss|sancor|medife|ospe|obra soc|facturad)", n):
        return "Obra social"
    if re.search(r"\b(trans|trasn|tansf|tranf)", n):
        return "Transferencia"
    if re.search(r"\btarj", n):
        return "Otro"  # tarjeta
    return "Efectivo"


def _numero(t: str) -> float | None:
    s = re.sub(r"[^\d.,]", "", t)
    if not s:
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(".", "").replace(",", ".") if len(s.split(",")[-1]) <= 2 else s.replace(",", "")
    elif s.count(".") > 1:
        partes = s.split(".")
        s = "".join(partes[:-1]) + ("." + partes[-1] if len(partes[-1]) <= 2 else partes[-1])
    try:
        return float(s)
    except ValueError:
        return None


def _es_inicial(texto: str) -> bool:
    n = _n(texto)
    return "inicial" in n


def importe_de(total: str, texto: str, inicial: bool) -> tuple[float, str, str]:
    """(importe, moneda, problema). Valores chicos: la planilla los anotaba en miles."""
    t = _txt(total)
    if not t or re.search(r"factur", _n(t)):
        return 0.0, "ARS", ""
    v = _numero(t)
    if v is None:
        return 0.0, "ARS", f"No entiendo el importe «{t}»."
    usd = bool(re.search(r"\b(usd|u\$s|dolar)", _n(f"{t}")))
    if not usd and re.search(r"\busd\b", _n(texto)) and v < 2000:
        usd = True
    if not usd and inicial and 700 <= v <= 1100:
        usd = True  # crio inicial: 800 / 900 USD
    if usd:
        return v, "USD", ""
    if v < 5000:
        return round(v * 1000, 2), "ARS", ""
    return v, "ARS", ""


def meses_de(texto: str) -> int | None:
    """Meses escritos («6 meses», «un mes», «mes mayo, junio, julio», «febrero marzo abril»)."""
    n = _n(texto)
    m = re.search(r"\b(\d+|un|uno|una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce)\s+mes(es)?\b", n)
    if m:
        k = m.group(1)
        return int(k) if k.isdigit() else _NUM_PAL[k]
    nombres = {("septiembre" if x == "setiembre" else x) for x in _MESES if re.search(rf"\b{x}\b", n)}
    if re.search(r"\bseptimbre\b", n):
        nombres.add("septiembre")
    if nombres and (re.search(r"\bmes", n) or not re.search(r"\b(ano|anos|anual|anualidad)\b", n)):
        return len(nombres)
    return None


def anios_explicitos(texto: str) -> int | None:
    """«x 2 años», «8 años»."""
    n = _n(texto)
    m = re.search(r"\bx\s*(\d+)\s*anos?\b", n) or re.search(r"\b(\d+)\s+anos?\b", n)
    return int(m.group(1)) if m and 0 < int(m.group(1)) <= 15 else None


def anios_de_texto(texto: str) -> int | None:
    """Años escritos: «x 2 años», «8 años», «22-23-24» (3), «24 y 25» (2), «25-26» (un período), «2025 - 2026»."""
    n = _n(texto)
    if anios_explicitos(texto):
        return anios_explicitos(texto)
    anios = [int(a) % 100 for a in re.findall(r"\b(20\d\d|\d\d)\b", n) if 15 <= int(a) % 100 <= 35]
    if not anios:
        return None
    unicos = sorted(set(anios))
    if len(unicos) == 2 and unicos[1] - unicos[0] == 1 and not re.search(r"\b\d\d\s+y\s+\d\d\b", n):
        return 1  # «25-26»: un período de mantenimiento
    return len(unicos)


def clave(r: dict[str, Any]) -> str:
    base = f"{pd.Timestamp(r['fecha']).strftime('%Y-%m-%d') if pd.notna(r['fecha']) else ''}|{_n(r['paciente'])}|" \
           f"{_n(r['observaciones'])}|{_n(r['total'])}"
    return _REF + hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


def _etiqueta(r: pd.Series) -> str:
    fc = r["_fecha_crio"]
    return f"{r['paciente']} · {r['tipo']} · {fc:%d/%m/%Y}" if pd.notna(fc) else f"{r['paciente']} · {r['tipo']}"


def opciones_crio(d: pd.DataFrame) -> tuple[list[str], dict[str, str]]:
    """Las crios para elegir en la lista (etiqueta → id) y las «Nueva crio · tipo»."""
    et = {}
    for _, r in d.sort_values("paciente").iterrows():
        e = _etiqueta(r)
        if e in et:
            e = f"{e} ({r['id'][-4:]})"
        et[e] = r["id"]
    nuevas = [f"{NUEVA} · {t}" for t in cr.TIPOS_CRIO]
    return ["", *nuevas, *et], et


def analizar(filas: pd.DataFrame, raw: pd.DataFrame | None, mov: pd.DataFrame | None, caja: pd.DataFrame | None,
             hoy: date | None = None, tarifas: Any = ()) -> pd.DataFrame:
    """Una fila por pago con lo que se propone: qué es, la crio, meses, forma, importe y si es nuevo / ya estaba /
    para revisar (con el motivo). ``tarifas``: valores anuales conocidos (sin y con IVA) para deducir los años
    pagados cuando el texto no los dice."""
    from vitae.modulos import caja_administracion as ca

    hoy_ts = pd.Timestamp(hoy or cr._hoy())
    d = cr.preparar(raw, mov, hoy)
    m = cr.normalizar_mov(mov)
    vivos = m[(m["estado"] != cr.ANULADO) & m["tipo"].isin([cr.PAGO, cr.COBERTURA])]
    refs = set(m.loc[m["estado"] != cr.ANULADO, "ref"]) - {""}
    usados_caja = set(m.loc[m["estado"] != cr.ANULADO, "caja_id"]) - {""}
    c = ca.preparar(caja)
    c = c[(c["tipo"] == ca.INGRESO) & c["_activo"]] if len(c) else c
    _, et = opciones_crio(d) if len(d) else ([], {})
    por_id = {v: k for k, v in et.items()}
    salida = []
    for r in filas.sort_values(["fecha", "fila"], na_position="last").to_dict("records"):
        texto = f"{r['observaciones']} {r['mant']}"
        forma = forma_de(r["como"], r["total"])
        inicial = _es_inicial(texto) or (bool(re.search(r"\b(usd)\b", _n(r["total"]))) and not re.search(
            r"\b(mant|renov|cancel|cuenta|anual)", _n(texto)) and bool(re.search(r"criopreserv|crio", _n(texto))))
        imp, mon, prob = importe_de(r["total"], texto, inicial)
        supuesta = inicial and not _es_inicial(texto)
        n = _n(texto)
        motivos: list[str] = []
        if prob:
            motivos.append(prob)
        if pd.isna(r["fecha"]) or r["fecha"].year < 2020 or r["fecha"] > hoy_ts + pd.Timedelta(days=1):
            motivos.append("Revisá la fecha.")
        if re.search(r"\b(tto|tratamiento|honorario|descong|tec)\b", n):
            motivos.append("Incluye otras cosas además de la crio: poné sólo lo de crio.")
        if forma == "Obra social":
            que = OBRA
        elif inicial:
            que = INICIAL
        elif re.search(r"\b(a cuenta|cuenta|deja|dejo|adelanto|adelato|una parte|quedan pendiente|debe)\b", n) \
                and not re.search(r"\bcancel", n):
            que = A_CUENTA
        else:
            que = MANT
        mes_txt = meses_de(texto)
        if que == A_CUENTA and mes_txt:  # «a cuenta … febrero, marzo, abril»: paga meses
            que = MANT
        # meses que cubre
        if que == A_CUENTA:
            meses = 0
        elif que == INICIAL:
            meses = 12
        elif mes_txt:
            meses = mes_txt
        else:
            anios = anios_explicitos(texto)
            if anios is None and que in (MANT, OBRA) and imp > 0 and mon == "ARS":
                cand = [(abs(imp / t - round(imp / t)), round(imp / t)) for t in tarifas
                        if t > 0 and round(imp / t) >= 1]
                err, k = min(cand) if cand else (1.0, 0)
                if err <= 0.06 and k <= 15:
                    anios = int(k)
            if anios is None:
                anios = anios_de_texto(texto) or 1
            meses = 12 * anios
        # tipo de crio y crio que le toca
        t_hint = cr._tipo_de_concepto(texto)
        if not t_hint and re.search(r"\bovo", n):
            t_hint = "Óvulos"
        if not t_hint and re.search(r"\b(esperma|semen)", n):
            t_hint = "Semen"
        cand = d if not t_hint else d[d["tipo"] == t_hint]
        punt = [(cr.parecido(r["paciente"], f"{p} {pa}"), i) for i, p, pa in zip(cand.index, cand["paciente"], cand["pareja"])]
        punt = [(sc, i) for sc, i in punt if sc >= 0.75]
        reg = None
        otras = 0
        if punt:
            if que == INICIAL and pd.notna(r["fecha"]):  # la crio de esa fecha
                cerca = [(sc, i) for sc, i in punt if pd.notna(cand.at[i, "_fecha_crio"])
                         and abs((cand.at[i, "_fecha_crio"] - r["fecha"]).days) <= 120]
                punt = cerca or []
            if punt:
                vig = [(sc, i) for sc, i in punt if cand.at[i, "_situacion"] != cr.FINALIZADA] or punt
                vig.sort(key=lambda z: (-z[0], cand.at[z[1], "_hasta"].value if pd.notna(cand.at[z[1], "_hasta"]) else 0))
                reg = cand.loc[vig[0][1]]
                otras = len(vig) - 1
        crio = por_id.get(reg["id"], "") if reg is not None else ""
        if reg is None:
            if que == INICIAL:
                crio = f"{NUEVA} · {t_hint or 'Embriones'}"
            else:
                motivos.append("No encontré la crio de esta paciente: elegila (o «Nueva crio»).")
        if otras:
            motivos.append(f"La paciente tiene {otras + 1} crios: fijate que sea la correcta.")
        if supuesta and que == INICIAL:
            motivos.append("¿Es crio inicial (pagó en dólares) o un mantenimiento? Cambiá «Qué es» si hace falta.")
        # ¿ya estaba?
        k = clave(r)
        ya, caja_id, recibo = "", "", ""
        if k in refs:
            ya = "cargado antes desde este archivo"
        elif reg is not None:
            g = vivos[vivos["registro_id"] == reg["id"]]
            for _, p in g.iterrows():
                fp = cr.fecha(p["fecha"])
                if pd.isna(fp) or pd.isna(r["fecha"]) or abs((fp - r["fecha"]).days) > 7:
                    continue
                mismo = (p["tipo"] == cr.COBERTURA and forma == "Obra social") or (
                    imp > 0 and p["moneda"] == mon and abs(cr.numero(p["importe"]) - imp) <= max(1.0, imp * 0.02))
                if mismo:
                    ya = f"ya está en la crio ({fmt(fp)})"
                    break
            ult = cr._ultima_fecha_planilla(reg["planilla"]) if "planilla" in reg else pd.NaT
            if not ya and pd.notna(ult) and pd.notna(r["fecha"]) and r["fecha"] <= ult + pd.Timedelta(days=15):
                ya = "ya estaba en la planilla vieja"
        if not ya and forma == "Efectivo" and imp > 0 and len(c) and pd.notna(r["fecha"]):
            cc = c[((c["_fecha"] - r["fecha"]).abs() <= pd.Timedelta(days=3)) & (c["moneda"] == mon)
                   & ((c["_importe"] - imp).abs() <= max(1.0, imp * 0.02))]
            cc = cc[[cr.parecido(p, r["paciente"]) >= 0.85 for p in cc["paciente"]]] if len(cc) else cc
            if len(cc):
                fila_c = cc.iloc[0]
                if fila_c["id"] in usados_caja:
                    ya = f"el recibo N° {ca.nro(fila_c['numero_recibo'])} de Caja Administración ya es de un pago de crio"
                else:
                    caja_id, recibo = fila_c["id"], fila_c["numero_recibo"]
        estado = YA if ya else (REVISAR if motivos else NUEVO)
        salida.append({
            "clave": k, "fila": r["fila"], "fecha": r["fecha"], "paciente_archivo": r["paciente"],
            "detalle": " · ".join(x for x in (r["como"], r["observaciones"], r["mant"] and f"Mant/crio: {r['mant']}",
                                                  r["total"] and f"Total: {r['total']}") if x),
            "que_es": que, "crio": crio, "meses": int(meses), "forma": forma, "importe": float(imp), "moneda": mon,
            "caja_id": caja_id, "recibo": recibo, "estado": estado,
            "motivo": ya or " ".join(motivos) or (f"con el recibo N° {ca.nro(recibo)} de Caja Administración"
                                                  if recibo else ""),
            "cargar": estado == NUEVO})
    return pd.DataFrame(salida)


def fmt(f: Any) -> str:
    return f"{f:%d/%m/%Y}" if pd.notna(f) else ""


# ---------------------------------------------------------------------------
# Cargar
# ---------------------------------------------------------------------------
def cargar(raw: pd.DataFrame | None, mov: pd.DataFrame | None, elegidos: pd.DataFrame, *, usuario: str,
           opciones: dict[str, str], hoy: date | None = None) -> dict[str, Any]:
    """Carga los pagos elegidos (en orden de fecha) como pagos anteriores (no pasan por ninguna caja; si hay un
    recibo de Caja Administración del mismo pago, queda vinculado). Crea las crios nuevas de crio inicial.
    Devuelve {raw, mov, pagos, crios, errores}."""
    from vitae.modulos import caja_administracion as ca  # noqa: F401  (recibos)

    out: dict[str, Any] = {"raw": raw, "mov": mov, "pagos": 0, "crios": 0, "errores": []}
    x, m = raw, mov
    creadas: dict[tuple[str, str], str] = {}
    for r in elegidos.sort_values(["fecha", "fila"], na_position="last").to_dict("records"):
        crio = _txt(r["crio"])
        if not crio:
            out["errores"].append(f"Fila {r['fila']} ({r['paciente_archivo']}): falta elegir la crio.")
            continue
        if crio.startswith(NUEVA):
            tipo = crio.split("·")[-1].strip()
            k = (_n(r["paciente_archivo"]), tipo)
            id_ = creadas.get(k, "")
            if not id_:
                x2, id_, err = cr.alta(x, usuario=usuario, tipo=tipo, fecha_crio=r["fecha"],
                                       paciente=r["paciente_archivo"], cantidad=1,
                                       primer_anio="Pagado" if r["que_es"] == INICIAL else "Sin dato",
                                       observaciones="Creada desde el archivo de pagos de crio: completá la cantidad y "
                                                     "los datos.")
                if err:
                    out["errores"].append(f"Fila {r['fila']} ({r['paciente_archivo']}): {err}")
                    continue
                x2 = cr.normalizar(x2)
                if "revisar" in x2.columns:
                    x2.loc[x2["id"] == id_, "revisar"] = "Creada desde el archivo de pagos: falta la cantidad"
                x = x2
                creadas[k] = id_
                out["crios"] += 1
            meses = 0 if r["que_es"] == INICIAL else int(r["meses"])  # el primer año ya quedó pago al crearla
        else:
            id_ = opciones.get(crio, "")
            if not id_:
                out["errores"].append(f"Fila {r['fila']} ({r['paciente_archivo']}): no encontré la crio «{crio}».")
                continue
            meses = int(r["meses"])
            if r["que_es"] == INICIAL:
                f = cr.preparar(x, m, hoy).set_index("id").loc[id_]
                if cr._primer_anio_cubierto(f["obra_social"], f["primer_anio"]):
                    meses = 0  # el primer año ya figuraba cubierto
        if r["que_es"] == A_CUENTA:
            meses = 0
        detalle = f"Archivo de pagos de crio ({r['que_es'].lower()}): {r['detalle']}"
        res = cr.registrar_pago(x, m, None, None, id_, usuario=usuario, fecha_=r["fecha"], forma=r["forma"],
                                meses=meses, importe=r["importe"], moneda=r["moneda"], detalle=detalle, hoy=hoy,
                                anterior=True)
        if res["error"]:
            out["errores"].append(f"Fila {r['fila']} ({r['paciente_archivo']}): {res['error']}")
            continue
        m2 = cr.normalizar_mov(res["mov"])
        i = m2.index[m2["id"] == res["id"]][0]
        m2.at[i, "ref"] = r["clave"]
        if _txt(r.get("caja_id")):
            m2.at[i, "caja_id"], m2.at[i, "numero_recibo"] = r["caja_id"], _txt(r.get("recibo"))
            m2.at[i, "anterior"] = ""  # entró por Caja Administración: es ese recibo
        m = m2
        out["pagos"] += 1
    out["raw"], out["mov"] = x, m
    return out
