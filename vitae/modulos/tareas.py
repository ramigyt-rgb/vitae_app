"""Tareas Pendientes: igual a la planilla «TAREAS PENDIENTES» (FECHA, TAREA, PRIORIDAD, ESTADO, OBSERVACIONES).

- Prioridad ALTA / MEDIA / BAJA y estado PENDIENTE / INCOMPLETO / COMPLETO, con los colores de la planilla.
- Además (opcionales): responsable y fecha límite (vencida = abierta con fecha límite pasada).
- Al pasar a COMPLETO se anota cuándo; cada tarea guarda quién la cargó y quién la modificó por última vez.
- Lista: primero lo abierto (ALTA → MEDIA → BAJA, lo más viejo arriba) y lo completo al final.
- Se puede traer la planilla (Excel o la pestaña «TAREAS PENDIENTES» de Sheets) sin duplicar.
"""
from __future__ import annotations

import html
import io
import re
import unicodedata
import uuid
from datetime import date, datetime
from typing import Any, Callable

import pandas as pd

TABLA = "tareas_pendientes"
PESTANA_PLANILLA = "TAREAS PENDIENTES"
PRIORIDADES = ["ALTA", "MEDIA", "BAJA"]
PENDIENTE, INCOMPLETO, COMPLETO = "PENDIENTE", "INCOMPLETO", "COMPLETO"
ESTADOS = [PENDIENTE, INCOMPLETO, COMPLETO]
ABIERTOS = {PENDIENTE, INCOMPLETO}
COLUMNAS = ["id", "fecha", "tarea", "prioridad", "estado", "observaciones", "responsable", "fecha_limite",
            "completada_el", "creado_por", "creado_el", "modificado_por", "modificado_el"]
EDITABLES = ["fecha", "tarea", "prioridad", "estado", "observaciones", "responsable", "fecha_limite"]
FILTROS = ["Abiertas", "Pendientes", "Incompletas", "Completas", "Todas"]

COLOR_PRIORIDAD = {"ALTA": ("#FCD9DC", "#D8222F"), "MEDIA": ("#FFFFFF", "#1F1A1D"), "BAJA": ("#FFFFFF", "#1F1A1D")}
COLOR_ESTADO = {COMPLETO: ("#0B7A3B", "#FFFFFF"), PENDIENTE: ("#FCE8A6", "#7A5A00"), INCOMPLETO: ("#C1121F", "#FFFFFF")}


# ---------------------------------------------------------------------------
# Lectura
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


def fecha(v: Any) -> pd.Timestamp:
    if isinstance(v, (date, datetime, pd.Timestamp)):
        return pd.Timestamp(v).normalize() if pd.notna(v) else pd.NaT
    if isinstance(v, (int, float)) and not isinstance(v, bool) and not pd.isna(v) and 20000 < float(v) < 80000:
        return (pd.Timestamp("1899-12-30") + pd.Timedelta(days=float(v))).normalize()
    t = _txt(v)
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


def prioridad_de(v: Any) -> str:
    t = _norm(v)
    if t.startswith("alt") or t in {"urgente", "1"}:
        return "ALTA"
    if t.startswith("baj") or t == "3":
        return "BAJA"
    return "MEDIA" if t else ""


def estado_de(v: Any) -> str:
    t = _norm(v)
    if t.startswith("complet") or t.startswith("finaliz") or t.startswith("realiz") or t in {"hecho", "listo", "ok"}:
        return COMPLETO
    if t.startswith("incomplet") or t.startswith("cancel") or t.startswith("suspend"):
        return INCOMPLETO
    return PENDIENTE


_ALIAS = {"fecha": ["fecha", "fecha de carga", "fecha alta"], "tarea": ["tarea", "descripcion", "detalle", "tareas"],
          "prioridad": ["prioridad"], "estado": ["estado"], "observaciones": ["observaciones", "obs", "observacion",
                                                                             "notas", "comentarios"],
          "responsable": ["responsable", "encargado", "quien"],
          "fecha_limite": ["fecha limite", "fecha_limite", "vencimiento", "fecha de cierre", "limite"]}


def _mapa(df: pd.DataFrame) -> dict[str, Any]:
    cols = {c: _norm(c).replace("_", " ") for c in df.columns}
    out: dict[str, Any] = {}
    for clave, alias in _ALIAS.items():
        for a in alias:
            c = next((c for c, n in cols.items() if n == _norm(a).replace("_", " ") and c not in out.values()), None)
            if c is not None:
                out[clave] = c
                break
    return out


def normalizar(raw: pd.DataFrame | None) -> pd.DataFrame:
    """La pestaña con las columnas del módulo (lee también la planilla con FECHA, TAREA, PRIORIDAD…)."""
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    if len(x.columns) == 1 and _norm(x.columns[0]) == "sin datos":
        x = pd.DataFrame()
    mapa = _mapa(x)
    out = pd.DataFrame(index=x.index)
    for c in COLUMNAS:
        fuente = mapa.get(c, c if c in x.columns else None)
        out[c] = x[fuente].map(_txt) if fuente is not None else ""
    extra = [c for c in x.columns if c not in set(mapa.values()) | set(COLUMNAS)]
    for c in extra:
        out[c] = x[c].map(_txt)
    out = out[out["tarea"] != ""].reset_index(drop=True).astype(object)
    out["prioridad"] = out["prioridad"].map(prioridad_de).replace("", "MEDIA")
    out["estado"] = out["estado"].map(estado_de)
    for c in ("fecha", "fecha_limite", "completada_el"):
        out[c] = out[c].map(lambda v: _iso(v) if _txt(v) else "")
    sin = out["id"] == ""
    if sin.any():
        # Estable entre lecturas (fila + tarea), para que los botones encuentren la tarea antes del primer guardado.
        import hashlib

        out.loc[sin, "id"] = [f"T-{hashlib.md5(f'{i}|{t}'.encode()).hexdigest()[:10].upper()}"
                              for i, t in zip(out.index[sin], out.loc[sin, "tarea"])]
    return out


def preparar(raw: pd.DataFrame | None, hoy: date | None = None) -> pd.DataFrame:
    x = normalizar(raw)
    h = pd.Timestamp(hoy or date.today())
    x["_fecha"] = pd.to_datetime(x["fecha"].map(fecha), errors="coerce")
    x["_limite"] = pd.to_datetime(x["fecha_limite"].map(fecha), errors="coerce")
    x["_abierta"] = x["estado"].isin(ABIERTOS).astype(bool)
    x["_vencida"] = (x["_abierta"] & x["_limite"].notna() & (x["_limite"] < h)).astype(bool)
    x["_orden"] = range(len(x))
    return x


def ordenar(x: pd.DataFrame) -> pd.DataFrame:
    """Abiertas primero (ALTA → MEDIA → BAJA; vencidas y más viejas arriba); completas al final."""
    pr = x["prioridad"].map({p: i for i, p in enumerate(PRIORIDADES)}).fillna(1)
    es = x["estado"].map({PENDIENTE: 0, INCOMPLETO: 0, COMPLETO: 1})
    clave = x.assign(_es=es, _pr=pr, _v=~x["_vencida"], _f=x["_fecha"].fillna(pd.Timestamp.max))
    return clave.sort_values(["_es", "_pr", "_v", "_f", "_orden"], kind="mergesort").drop(columns=["_es", "_pr", "_v", "_f"])


def filtrar(x: pd.DataFrame, filtro: str = "Abiertas", prioridad: list[str] | None = None, buscar: str = "") -> pd.DataFrame:
    m = pd.Series(True, index=x.index)
    if filtro == "Abiertas":
        m &= x["_abierta"]
    elif filtro == "Pendientes":
        m &= x["estado"] == PENDIENTE
    elif filtro == "Incompletas":
        m &= x["estado"] == INCOMPLETO
    elif filtro == "Completas":
        m &= x["estado"] == COMPLETO
    if prioridad:
        m &= x["prioridad"].isin(prioridad)
    if _txt(buscar):
        b = _norm(buscar)
        m &= pd.Series([b in _norm(f"{t} {o} {r}") for t, o, r in zip(x["tarea"], x["observaciones"], x["responsable"])],
                       index=x.index, dtype=bool)
    return x[m]


def resumen(x: pd.DataFrame, hoy: date | None = None) -> dict[str, int]:
    h = pd.Timestamp(hoy or date.today())
    comp = pd.to_datetime(x["completada_el"].str[:10], errors="coerce")
    return {"abiertas": int(x["_abierta"].sum()), "pendientes": int((x["estado"] == PENDIENTE).sum()),
            "incompletas": int((x["estado"] == INCOMPLETO).sum()), "completas": int((x["estado"] == COMPLETO).sum()),
            "alta": int((x["_abierta"] & (x["prioridad"] == "ALTA")).sum()), "vencidas": int(x["_vencida"].sum()),
            "completas_mes": int((comp.dt.to_period("M") == h.to_period("M")).sum()), "total": int(len(x))}


# ---------------------------------------------------------------------------
# Cambios (devuelven la pestaña entera para guardar)
# ---------------------------------------------------------------------------
def nueva(raw: pd.DataFrame | None, *, tarea: str, prioridad: str = "MEDIA", estado: str = PENDIENTE,
          fecha_: Any = None, observaciones: str = "", responsable: str = "", fecha_limite: Any = None,
          usuario: str = "") -> tuple[pd.DataFrame | None, str]:
    x = normalizar(raw)
    if not _txt(tarea):
        return None, "Escribí la tarea."
    est = estado_de(estado)
    fila = {c: "" for c in x.columns}
    fila.update({"id": f"T-{uuid.uuid4().hex[:10].upper()}", "fecha": _iso(fecha_ or date.today()), "tarea": _txt(tarea),
                 "prioridad": prioridad_de(prioridad) or "MEDIA", "estado": est, "observaciones": _txt(observaciones),
                 "responsable": _txt(responsable), "fecha_limite": _iso(fecha_limite) if fecha_limite else "",
                 "completada_el": date.today().strftime("%Y-%m-%d") if est == COMPLETO else "",
                 "creado_por": usuario, "creado_el": _ahora()})
    return pd.concat([x, pd.DataFrame([fila], columns=x.columns)], ignore_index=True), ""


def cambiar(raw: pd.DataFrame | None, id_: str, cambios: dict[str, Any], *, usuario: str = "") -> tuple[pd.DataFrame | None, str]:
    x = normalizar(raw)
    m = x.index[x["id"] == id_]
    if not len(m):
        return None, "No encontré la tarea (puede que la hayan cambiado): recargá la página."
    i = m[0]
    hubo = False
    for c, v in cambios.items():
        if c not in EDITABLES:
            continue
        if c in ("fecha", "fecha_limite"):
            v = _iso(v) if v not in (None, "") else ""
        elif c == "prioridad":
            v = prioridad_de(v) or "MEDIA"
        elif c == "estado":
            v = estado_de(v)
        else:
            v = _txt(v)
        if c == "tarea" and not v:
            return None, "La tarea no puede quedar vacía."
        if x.at[i, c] != v:
            if c == "estado":
                x.at[i, "completada_el"] = date.today().strftime("%Y-%m-%d") if v == COMPLETO else ""
            x.at[i, c] = v
            hubo = True
    if not hubo:
        return None, "No hay cambios."
    x.at[i, "modificado_por"], x.at[i, "modificado_el"] = usuario, _ahora()
    return x, ""


def borrar(raw: pd.DataFrame | None, id_: str) -> pd.DataFrame:
    x = normalizar(raw)
    return x[x["id"] != id_].reset_index(drop=True)


def importar(raw: pd.DataFrame | None, planilla: pd.DataFrame, *, usuario: str = "") -> tuple[pd.DataFrame, int, int]:
    """Agrega las tareas de la planilla; si una ya existe (misma tarea) le actualiza estado, prioridad y
    observaciones. Devuelve (pestaña, nuevas, actualizadas)."""
    x = normalizar(raw)
    p = normalizar(planilla)
    clave = {_norm(t): i for i, t in zip(x.index, x["tarea"])}
    nuevas = act = 0
    filas = []
    for _, r in p.iterrows():
        k = _norm(r["tarea"])
        if k in clave:
            i = clave[k]
            cambio = False
            for c in ("prioridad", "estado", "observaciones", "fecha"):
                if r[c] and x.at[i, c] != r[c]:
                    if c == "estado":
                        x.at[i, "completada_el"] = date.today().strftime("%Y-%m-%d") if r[c] == COMPLETO else ""
                    x.at[i, c] = r[c]
                    cambio = True
            if cambio:
                x.at[i, "modificado_por"], x.at[i, "modificado_el"] = usuario, _ahora()
                act += 1
            continue
        fila = {c: "" for c in x.columns}
        fila.update({c: r[c] for c in ("fecha", "tarea", "prioridad", "estado", "observaciones", "responsable",
                                       "fecha_limite")})
        fila.update({"id": f"T-{uuid.uuid4().hex[:10].upper()}", "creado_por": usuario, "creado_el": _ahora(),
                     "completada_el": date.today().strftime("%Y-%m-%d") if r["estado"] == COMPLETO else ""})
        filas.append(fila)
        clave[k] = -1
        nuevas += 1
    if filas:
        x = pd.concat([x, pd.DataFrame(filas, columns=x.columns)], ignore_index=True)
    return x, nuevas, act


def leer_excel(contenido: bytes, nombre: str = "") -> pd.DataFrame:
    """La hoja que tiene TAREA (encabezado en la primera fila que lo nombra)."""
    if nombre.lower().endswith(".csv"):
        hojas = {"CSV": pd.read_csv(io.BytesIO(contenido), header=None, dtype=object, sep=None, engine="python")}
    else:
        hojas = pd.read_excel(io.BytesIO(contenido), sheet_name=None, header=None, dtype=object)
    for nombre_h, df in sorted(hojas.items(), key=lambda kv: 0 if "tarea" in _norm(kv[0]) else 1):
        df = df.dropna(how="all").dropna(axis=1, how="all")
        for k in range(min(len(df), 15)):
            vals = [_norm(v) for v in df.iloc[k].tolist()]
            if "tarea" in vals:
                cuerpo = df.iloc[k + 1:].copy()
                cuerpo.columns = [(_txt(v) or f"col{j}") for j, v in enumerate(df.iloc[k].tolist())]
                return cuerpo.reset_index(drop=True)
    return pd.DataFrame()


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
_CSS = """<style>
.tp-k{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:.6rem;margin:.1rem 0 .8rem}
.tp-k div{border:1px solid #E8E3E6;border-radius:12px;padding:.55rem .8rem;background:#fff}
.tp-k span{display:block;font-size:.7rem;text-transform:uppercase;letter-spacing:.04em;color:#8A7F85;font-weight:600}
.tp-k b{font-size:1.35rem;color:#1F1A1D;font-variant-numeric:tabular-nums}
.tp-k .r b{color:#C1121F}.tp-k .v b{color:#0B7A3B}
.tp-cols,.tp-row{display:grid;grid-template-columns:86px minmax(0,1.6fr) 84px 104px minmax(0,1.3fr);gap:.5rem;
 align-items:center;padding:.38rem .8rem}
.tp-pad .tp-cols,.tp-pad .tp-row{padding-right:calc(.8rem + 76px)}
.tp-cols{background:#B5306B;color:#fff;font-size:.72rem;font-weight:700;letter-spacing:.04em;text-transform:uppercase}
.tp-cols div{text-align:center}
.tp-row{font-size:.86rem;color:#1F1A1D}
.tp-f{text-align:center;color:#3A3236;font-variant-numeric:tabular-nums}
.tp-row small{display:block;color:#8A7F85;font-size:.72rem}
.tp-b{display:inline-block;width:100%;text-align:center;font-size:.72rem;font-weight:800;letter-spacing:.03em;
 border-radius:4px;padding:.12rem .2rem}
.tp-o{text-align:center;color:#3A3236;font-size:.82rem;overflow-wrap:anywhere}
.tp-venc{color:#C1121F;font-weight:700}
.tp-ok .tp-t{color:#6E6268}
div[class*="st-key-tpblk_"]{border:1px solid #E8E3E6;border-radius:10px;overflow:hidden;background:#fff;
 gap:0 !important;padding:0 !important;margin-bottom:.9rem}
div[class*="st-key-tpblk_"] div[data-testid="stVerticalBlock"]{gap:0 !important}
div[class*="st-key-tpblk_"] div[data-testid="stElementContainer"],div[class*="st-key-tpblk_"] div[data-testid="stMarkdown"],
div[class*="st-key-tpblk_"] div[data-testid="stMarkdownContainer"],div[class*="st-key-tpblk_"] .stMarkdown{
 margin:0 !important;padding:0 !important}
div[class*="st-key-tpblk_"] div[data-testid="stMarkdownContainer"] p{margin:0}
div[class*="st-key-tprm_"]{border-top:1px solid #EFE8EC}
div[class*="st-key-tprm_"] div[data-testid="stHorizontalBlock"]{gap:0 !important;flex-wrap:nowrap !important}
div[class*="st-key-tprm_"] div[data-testid="stColumn"]{min-width:0 !important}
div[class*="st-key-tprm_"] div[data-testid="stColumn"]:first-child{flex:1 1 auto !important;width:auto !important}
div[class*="st-key-tprm_"] div[data-testid="stColumn"]:not(:first-child){flex:0 0 38px !important;width:38px !important;
 max-width:38px !important}
div[class*="st-key-tpbtn_"]{display:flex;justify-content:center}
div[class*="st-key-tpbtn_"] button{min-height:1.8rem;height:1.8rem;width:1.8rem;padding:0;border-radius:7px;color:#8C2853}
div[class*="st-key-tpbtn_"] button:hover{background:#F7E9EF;color:#5E1A39}
@media (max-width:640px){
 .tp-cols{display:none}
 .tp-row{grid-template-columns:minmax(0,1fr) 92px;gap:.15rem .5rem}
 .tp-row .tp-f,.tp-row .tp-o,.tp-row .tp-p{display:none}
}
</style>"""


def _e(t: Any) -> str:
    return html.escape(_txt(t))


def _badge(texto: str, colores: tuple[str, str]) -> str:
    fondo, letra = colores
    return f'<span class="tp-b" style="background:{fondo};color:{letra}">{_e(texto)}</span>'


def fila_html(r: pd.Series) -> str:
    f = r["_fecha"]
    lim = r["_limite"]
    extra = " · ".join(p for p in (
        f"Responsable: {_e(r['responsable'])}" if r["responsable"] else "",
        (f'<span class="tp-venc">vencida el {lim:%d/%m/%Y}</span>' if r["_vencida"] else f"hasta el {lim:%d/%m/%Y}")
        if pd.notna(lim) and r["_abierta"] else "",
        f"completada el {fecha(r['completada_el']):%d/%m/%Y}" if r["estado"] == COMPLETO and pd.notna(fecha(r["completada_el"])) else "",
    ) if p)
    clase = "tp-row tp-ok" if r["estado"] == COMPLETO else "tp-row"
    fe = f"{f:%d/%m/%Y}" if pd.notna(f) else ""
    detalle = f"<small>{extra}</small>" if extra else ""
    pri = _badge(r["prioridad"], COLOR_PRIORIDAD.get(r["prioridad"], ("#FFFFFF", "#1F1A1D")))
    est = _badge(r["estado"], COLOR_ESTADO[r["estado"]])
    return (f'<div class="{clase}"><div class="tp-f">{fe}</div><div class="tp-t">{_e(r["tarea"])}{detalle}</div>'
            f'<div class="tp-p">{pri}</div><div>{est}</div><div class="tp-o">{_e(r["observaciones"])}</div></div>')


def render(st: Any, *, leer: Callable[[], pd.DataFrame], guardar: Callable[[pd.DataFrame], Any], usuario: str = "",
           hoy: date | None = None, leer_planilla: Callable[[], pd.DataFrame | None] | None = None) -> None:
    hoy = hoy or date.today()
    st.markdown(_CSS, unsafe_allow_html=True)
    aviso = st.session_state.pop("tp_aviso", None)
    if aviso:
        st.success(aviso)
    x = preparar(leer(), hoy)
    r = resumen(x, hoy)
    st.markdown('<div class="tp-k">' + "".join(
        f'<div class="{c}"><span>{_e(t)}</span><b>{v}</b></div>' for t, v, c in (
            ("Abiertas", r["abiertas"], ""), ("Alta prioridad", r["alta"], "r" if r["alta"] else ""),
            ("Incompletas", r["incompletas"], "r" if r["incompletas"] else ""),
            ("Vencidas", r["vencidas"], "r" if r["vencidas"] else ""),
            ("Completas este mes", r["completas_mes"], "v"), ("Completas en total", r["completas"], "v"))) + "</div>",
        unsafe_allow_html=True)

    def _guardar(df: pd.DataFrame, ok: str) -> None:
        try:
            guardar(df)
        except Exception as exc:
            st.error(str(exc) if isinstance(exc, PermissionError) else f"No se pudo guardar ({type(exc).__name__}).")
            return
        st.session_state["tp_aviso"] = ok
        st.rerun()

    with st.expander("Nueva tarea", icon=":material/add_task:", expanded=x.empty):
        with st.form("tp_nueva", clear_on_submit=True):
            tarea = st.text_input("Tarea", key="tp_n_tarea")
            c1, c2, c3 = st.columns(3)
            pri = c1.selectbox("Prioridad", PRIORIDADES, key="tp_n_pri")
            est = c2.selectbox("Estado", ESTADOS, key="tp_n_est")
            fe = c3.date_input("Fecha", value=hoy, format="DD/MM/YYYY", key="tp_n_fecha")
            c4, c5 = st.columns(2)
            resp = c4.text_input("Responsable (opcional)", key="tp_n_resp")
            lim = c5.date_input("Fecha límite (opcional)", value=None, format="DD/MM/YYYY", key="tp_n_lim")
            obs = st.text_input("Observaciones", key="tp_n_obs")
            ok = st.form_submit_button("Agregar tarea", type="primary", use_container_width=True)
        if ok:
            nuevo, err = nueva(leer(), tarea=tarea, prioridad=pri, estado=est, fecha_=fe, observaciones=obs,
                               responsable=resp, fecha_limite=lim, usuario=usuario)
            if err:
                st.error(err)
            else:
                _guardar(nuevo, "Tarea agregada.")

    c1, c2, c3 = st.columns([1.6, 1, 1.4])
    cuenta = {"Abiertas": r["abiertas"], "Pendientes": r["pendientes"], "Incompletas": r["incompletas"],
              "Completas": r["completas"], "Todas": r["total"]}
    filtro = c1.segmented_control("Ver", FILTROS, default="Abiertas", key="tp_filtro", label_visibility="collapsed",
                                  format_func=lambda f: f"{f} ({cuenta[f]})") or "Abiertas"
    pri_f = c2.multiselect("Prioridad", PRIORIDADES, key="tp_pri", placeholder="Prioridad", label_visibility="collapsed")
    buscar = c3.text_input("Buscar", key="tp_buscar", placeholder="Buscar tarea u observación",
                           label_visibility="collapsed")
    vista = ordenar(filtrar(x, filtro, pri_f, buscar))
    if vista.empty:
        st.info("No hay tareas con estos filtros." if len(x) else "Todavía no hay tareas.")
    else:
        abrir: tuple[str, str] | None = None
        cab = ('<div class="tp-cols"><div>Fecha</div><div>Tarea</div><div>Prioridad</div><div>Estado</div>'
               '<div>Observaciones</div></div>')
        with st.container(key="tpblk_lista"):
            st.markdown(f'<div class="tp-pad">{cab}</div>', unsafe_allow_html=True)
            for j, (_, t) in enumerate(vista.iterrows()):
                with st.container(key=f"tprm_{j}"):
                    a, b, c = st.columns([1, 0.035, 0.035], vertical_alignment="center")
                    a.markdown(fila_html(t), unsafe_allow_html=True)
                    if t["estado"] != COMPLETO and b.button("", icon=":material/check:", key=f"tpbtn_ok_{j}",
                                                            type="tertiary", help="Marcar COMPLETO"):
                        abrir = ("completar", t["id"])
                    if c.button("", icon=":material/edit:", key=f"tpbtn_ed_{j}", type="tertiary", help="Editar"):
                        abrir = ("editar", t["id"])
        if abrir and abrir[0] == "completar":
            nuevo, err = cambiar(leer(), abrir[1], {"estado": COMPLETO}, usuario=usuario)
            if err:
                st.error(err)
            else:
                _guardar(nuevo, "Tarea completa.")
        elif abrir:
            _dialogo(st, x.set_index("id").loc[abrir[1]], leer, _guardar, usuario, hoy)

    with st.expander("Traer la planilla", icon=":material/upload_file:"):
        if leer_planilla is not None and st.button(f"Traer de la pestaña «{PESTANA_PLANILLA}»", key="tp_traer"):
            pl = leer_planilla()
            if pl is None or pl.empty:
                st.warning(f"No encontré la pestaña «{PESTANA_PLANILLA}» con tareas.")
            else:
                nuevo, n, a = importar(leer(), pl, usuario=usuario)
                _guardar(nuevo, f"Planilla traída: {n} tareas nuevas, {a} actualizadas.")
        arch = st.file_uploader("O subí el Excel", type=["xlsx", "xls", "csv"], key="tp_arch")
        if arch is not None:
            pl = leer_excel(arch.getvalue(), arch.name)
            if pl.empty:
                st.warning("No encontré una columna «TAREA» en el archivo.")
            elif st.button(f"Importar {len(normalizar(pl))} tareas", type="primary", key="tp_imp"):
                nuevo, n, a = importar(leer(), pl, usuario=usuario)
                _guardar(nuevo, f"Importadas: {n} tareas nuevas, {a} actualizadas.")


def _dialogo(st: Any, t: pd.Series, leer: Callable[[], pd.DataFrame], guardar: Callable[[pd.DataFrame, str], None],
             usuario: str, hoy: date) -> None:
    id_ = t.name
    k = f"tp_ed_{id_}"

    def cuerpo() -> None:
        quien = f"Cargada por {t['creado_por'] or '—'}" + (f" el {t['creado_el']}" if t["creado_el"] else "")
        if t["modificado_el"]:
            quien += f" · última modificación: {t['modificado_por'] or '—'} el {t['modificado_el']}"
        st.caption(quien)
        tarea = st.text_input("Tarea", value=t["tarea"], key=f"{k}_t")
        c1, c2, c3 = st.columns(3)
        pri = c1.selectbox("Prioridad", PRIORIDADES, index=PRIORIDADES.index(t["prioridad"]) if t["prioridad"] in PRIORIDADES
                           else 1, key=f"{k}_p")
        est = c2.selectbox("Estado", ESTADOS, index=ESTADOS.index(t["estado"]), key=f"{k}_e")
        fe = c3.date_input("Fecha", value=t["_fecha"].date() if pd.notna(t["_fecha"]) else None, format="DD/MM/YYYY",
                           key=f"{k}_f")
        c4, c5 = st.columns(2)
        resp = c4.text_input("Responsable", value=t["responsable"], key=f"{k}_r")
        lim = c5.date_input("Fecha límite", value=t["_limite"].date() if pd.notna(t["_limite"]) else None,
                            format="DD/MM/YYYY", key=f"{k}_l")
        obs = st.text_area("Observaciones", value=t["observaciones"], key=f"{k}_o", height=80)
        g1, g2 = st.columns(2)
        if g1.button("Guardar", type="primary", use_container_width=True, key=f"{k}_g"):
            nuevo, err = cambiar(leer(), id_, {"tarea": tarea, "prioridad": pri, "estado": est, "fecha": fe,
                                               "responsable": resp, "fecha_limite": lim, "observaciones": obs},
                                 usuario=usuario)
            if err:
                st.error(err)
            else:
                guardar(nuevo, "Tarea actualizada.")
        with g2.popover("Borrar", use_container_width=True, icon=":material/delete:"):
            st.caption("¿Borrar esta tarea? No se puede deshacer.")
            if st.button("Sí, borrar", key=f"{k}_b"):
                guardar(borrar(leer(), id_), "Tarea borrada.")

    st.dialog("Tarea", width="medium")(cuerpo)()
