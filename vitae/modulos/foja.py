"""Foja Quirúrgica (VM): lógica, sin pantalla.

- Una **foja** por cirugía (normalmente sale de un turno de la Agenda Quirófano), con número correlativo por año
  (``2026-0001``), el equipo (cirujano, ayudante, anestesista, instrumentadora, circulante, enfermería) y los datos
  del paciente, que se cargan una vez y van a todas las hojas.
- Cada **hoja** (``foja_hojas.HOJAS``) la completa el rol que corresponde. Estados: Borrador → Confirmada (queda
  bloqueada, lista para firmar) → Firmada. También «No corresponde» (con motivo).
- **Firma digital certificada** (Ley 25.506): la app arma un PDF con las hojas confirmadas de un profesional (un
  «lote»), el profesional lo firma con su firma digital (Plataforma de Firma Digital Remota, firmar.gob.ar, o token)
  y lo sube. La app controla que el PDF tenga firma digital, que el firmante sea ese profesional (CUIL) y que sea el
  mismo documento que se armó (los firmadores agregan la firma al final del archivo, así que el original tiene que
  estar intacto al principio). La validación criptográfica completa la hace el verificador oficial; acá se guarda el
  PDF firmado tal cual.
- Las hojas que firma el paciente en papel (consentimiento, certificación de internación) se imprimen y se sube el
  escaneo.
- **Historia clínica** (Ley 26.529): nada se borra; lo confirmado no se edita (se reabre con motivo, si no está
  firmado) y cada cambio queda en ``foja_historial``. Lo firmado sólo se puede anular con motivo (queda el PDF).

Datos de salud: ninguna pestaña ``foja_*`` la lee la IA.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import unicodedata
import uuid
from datetime import date, datetime, time as dtime
from typing import Any, Callable, Iterable

import pandas as pd

from vitae.modulos import foja_hojas as fh

TABLA = "foja_quirurgica"
T_HOJAS = "foja_hojas"
T_PROF = "foja_profesionales"
T_FIRMAS = "foja_firmas"
T_HIST = "foja_historial"
T_ARCH = "foja_archivos"
T_ARCH_DATOS = "foja_archivos_datos"
TABLAS = [TABLA, T_HOJAS, T_PROF, T_FIRMAS, T_HIST, T_ARCH, T_ARCH_DATOS]
MODULO = "Foja Quirúrgica"

COLUMNAS: dict[str, list[str]] = {
    TABLA: ["id", "numero", "fecha", "hora", "sala", "turno_ref", "paciente", "dni", "obra_social", "procedimiento",
            "tipo_anestesia", "medico_agenda", "anestesista_agenda", "cirujano", "ayudante", "anestesista",
            "instrumentadora", "circulante", "enfermeria", "paciente_datos", "facturada_el", "factura_nota",
            "anulada_motivo", "creado_por", "creado_el", "actualizado_el"],
    T_HOJAS: ["id", "foja_id", "hoja", "datos", "estado", "responsable", "actualizado_por", "actualizado_el",
              "confirmado_por", "confirmado_el", "huella", "firma_id", "escaneo_id", "motivo"],
    T_PROF: ["id", "nombre", "rol", "matricula", "especialidad", "cuil", "usuario", "activo"],
    T_FIRMAS: ["id", "profesional", "hojas", "estado", "creado_por", "creado_el", "original_id", "original_huella",
               "original_largo", "archivo_id", "firmante", "cuil_firmante", "emisor", "firmado_el", "verificacion",
               "subido_por", "subido_el"],
    T_HIST: ["fecha", "usuario", "foja_id", "hoja", "accion", "detalle"],
    T_ARCH: ["id", "foja_id", "ref", "tipo", "nombre", "mime", "tamano", "huella", "desde", "hasta", "comprimido",
             "subido_por", "subido_el"],
}

BORRADOR, CONFIRMADA, FIRMADA, NO_CORRESPONDE = "Borrador", "Confirmada", "Firmada", "No corresponde"
SIN_EMPEZAR = "Sin empezar"
EN_CURSO, COMPLETA, FIRMADA_FOJA, FACTURADA, ANULADA = "En curso", "Completa", "Firmada", "Facturada", "Anulada"
ESTADOS_FOJA = [EN_CURSO, COMPLETA, FIRMADA_FOJA, FACTURADA, ANULADA]
MAX_JSON = 45_000  # una celda de Google Sheets acepta 50.000 caracteres


class ErrorFoja(Exception):
    """Error para mostrar tal cual (castellano)."""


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
    return "" if s.lower() in {"nan", "nat", "none", "null"} else s


def norm(v: Any) -> str:
    s = unicodedata.normalize("NFKD", _txt(v).lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def solo_digitos(v: Any) -> str:
    return re.sub(r"\D", "", _txt(v))


def ahora() -> str:
    try:
        from vitae.core import fecha

        return fecha.ahora().strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def hoy() -> date:
    try:
        from vitae.core import fecha

        return fecha.hoy()
    except Exception:
        return date.today()


def nuevo_id(prefijo: str = "") -> str:
    return f"{prefijo}{uuid.uuid4().hex[:10].upper()}"


def normalizar(df: pd.DataFrame | None, tabla: str) -> pd.DataFrame:
    cols = COLUMNAS.get(tabla)
    df = pd.DataFrame() if df is None else df.copy()
    if not cols:
        return df
    for c in cols:
        if c not in df.columns:
            df[c] = ""
    df = df[cols + [c for c in df.columns if c not in cols]]
    return df.fillna("").astype(str).reset_index(drop=True)


def a_fecha(v: Any) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = _txt(v)
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S", "%d-%m-%Y"):
        try:
            return datetime.strptime(s[:19] if "%H" in fmt else s[:10], fmt).date()
        except ValueError:
            continue
    try:
        x = pd.to_datetime(s, dayfirst=True, errors="coerce")
        return None if pd.isna(x) else x.date()
    except Exception:
        return None


def a_hora(v: Any) -> str:
    if isinstance(v, dtime):
        return v.strftime("%H:%M")
    s = _txt(v)
    m = re.match(r"^(\d{1,2})[:.hH]?(\d{2})?", s)
    if not m:
        return ""
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    return f"{h:02d}:{mi:02d}" if 0 <= h < 24 and 0 <= mi < 60 else ""


def fecha_ar(v: Any) -> str:
    d = a_fecha(v)
    return d.strftime("%d/%m/%Y") if d else ""


def edad(fecha_nac: Any, al: Any = None) -> str:
    n = a_fecha(fecha_nac)
    if not n:
        return ""
    a = a_fecha(al) or hoy()
    e = a.year - n.year - ((a.month, a.day) < (n.month, n.day))
    return str(e) if 0 <= e < 130 else ""


def cargar_json(v: Any) -> dict[str, Any]:
    s = _txt(v)
    if not s:
        return {}
    try:
        d = json.loads(s)
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def volcar_json(d: dict[str, Any]) -> str:
    s = json.dumps(d, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(s) > MAX_JSON:
        raise ErrorFoja("La hoja tiene demasiado texto para guardarse (máx. ~45.000 caracteres). Acortá alguna "
                        "descripción o dividí el registro.")
    return s


def huella_datos(d: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(d, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Almacenamiento (Google Sheets de la app; en las pruebas, memoria)
# ---------------------------------------------------------------------------
class AlmacenSheets:
    """Pestañas de la planilla principal. Las hojas y el historial se escriben por fila (no se reescribe la pestaña
    entera, que con los años crece mucho)."""

    def leer(self, tabla: str) -> pd.DataFrame:
        from vitae.core.database import get_df

        return normalizar(get_df(tabla), tabla)

    def guardar(self, tabla: str, df: pd.DataFrame) -> None:
        from vitae.core import permisos
        from vitae.core.database import sync_df_to_sheet

        with permisos.sistema():  # los permisos por rol los controla el módulo
            sync_df_to_sheet(tabla, normalizar(df, tabla), limpiar_cache=False)

    def _ws(self, tabla: str):
        from vitae.core.database import get_or_create_worksheet

        return get_or_create_worksheet(tabla)

    def _cache(self, tabla: str, cambiar: Callable[[pd.DataFrame], pd.DataFrame]) -> None:
        from vitae.core import database as db

        with db._cache_lock:
            if tabla in db._cache_tablas:
                db._cache_tablas[tabla] = cambiar(normalizar(db._cache_tablas[tabla], tabla))

    def upsert(self, tabla: str, fila: dict[str, Any]) -> None:
        cols = COLUMNAS[tabla]
        ws = self._ws(tabla)
        encabezado = ws.row_values(1)
        if encabezado[:len(cols)] != cols:  # pestaña nueva o con otras columnas: se reescribe entera una vez
            df = self.leer(tabla)
            df = df[df["id"] != str(fila["id"])]
            self.guardar(tabla, pd.concat([df, pd.DataFrame([fila])], ignore_index=True))
            return
        valores = [_txt(fila.get(c, "")) for c in cols]
        ids = ws.col_values(1)
        if str(fila["id"]) in ids[1:]:
            r = ids.index(str(fila["id"])) + 1
        else:
            r = len(ids) + 1
            if r > ws.row_count:
                ws.add_rows(200)
        ws.update([valores], f"A{r}", value_input_option="RAW")

        def cambiar(df: pd.DataFrame) -> pd.DataFrame:
            df = df[df["id"] != str(fila["id"])]
            return pd.concat([df, pd.DataFrame([dict(zip(cols, valores))])], ignore_index=True)

        self._cache(tabla, cambiar)

    def agregar(self, tabla: str, filas: list[dict[str, Any]]) -> None:
        if not filas:
            return
        cols = COLUMNAS[tabla]
        ws = self._ws(tabla)
        if ws.row_values(1)[:len(cols)] != cols:
            df = self.leer(tabla)
            self.guardar(tabla, pd.concat([df, pd.DataFrame(filas)], ignore_index=True))
            return
        valores = [[_txt(f.get(c, "")) for c in cols] for f in filas]
        r = len(ws.col_values(1)) + 1
        if r + len(valores) > ws.row_count:
            ws.add_rows(len(valores) + 200)
        ws.update(valores, f"A{r}", value_input_option="RAW")
        self._cache(tabla, lambda df: pd.concat([df, pd.DataFrame([dict(zip(cols, v)) for v in valores])],
                                                ignore_index=True))

    def hoja_archivos(self):
        return self._ws(T_ARCH_DATOS)


# ---------------------------------------------------------------------------
# Equipo (profesionales) y permisos por rol
# ---------------------------------------------------------------------------
def profesionales(alm: Any, solo_activos: bool = False) -> pd.DataFrame:
    df = alm.leer(T_PROF)
    if solo_activos:
        df = df[~df["activo"].str.lower().isin(["no", "false", "0"])]
    return df.reset_index(drop=True)


def profesional_de_usuario(alm: Any, usuario: str) -> dict[str, str] | None:
    u = _txt(usuario).lower()
    if not u:
        return None
    df = profesionales(alm, solo_activos=True)
    m = df[df["usuario"].str.strip().str.lower() == u]
    return m.iloc[0].to_dict() if len(m) else None


def prof_por_id(alm: Any, pid: str, df: pd.DataFrame | None = None) -> dict[str, str] | None:
    df = profesionales(alm) if df is None else df
    m = df[df["id"] == _txt(pid)]
    return m.iloc[0].to_dict() if len(m) else None


def nombre_prof(p: dict[str, str] | None) -> str:
    return _txt((p or {}).get("nombre"))


def sello(p: dict[str, str] | None) -> list[str]:
    """Líneas del sello: nombre, especialidad / rol y matrícula."""
    if not p:
        return []
    out = [nombre_prof(p)]
    esp = _txt(p.get("especialidad")) or _txt(p.get("rol"))
    if esp:
        out.append(esp)
    if _txt(p.get("matricula")):
        out.append(f"Mat. {_txt(p.get('matricula'))}")
    return out


def guardar_profesional(alm: Any, datos: dict[str, Any], usuario: str) -> str:
    nombre = _txt(datos.get("nombre"))
    if not nombre:
        raise ErrorFoja("Falta el nombre.")
    if _txt(datos.get("rol")) not in fh.ROLES:
        raise ErrorFoja("Elegí el rol.")
    cuil = solo_digitos(datos.get("cuil"))
    if cuil and len(cuil) != 11:
        raise ErrorFoja("El CUIL tiene que tener 11 números.")
    df = profesionales(alm)
    pid = _txt(datos.get("id")) or nuevo_id("P")
    u = _txt(datos.get("usuario")).lower()
    if u and len(df[(df["usuario"].str.lower() == u) & (df["id"] != pid)]):
        raise ErrorFoja(f"El usuario «{u}» ya está asignado a otro profesional.")
    fila = {"id": pid, "nombre": nombre, "rol": datos["rol"], "matricula": _txt(datos.get("matricula")),
            "especialidad": _txt(datos.get("especialidad")), "cuil": cuil, "usuario": u,
            "activo": "No" if str(datos.get("activo", "Sí")) in ("No", "False", "false") else "Sí"}
    df = df[df["id"] != pid]
    alm.guardar(T_PROF, pd.concat([df, pd.DataFrame([fila])], ignore_index=True))
    historial(alm, usuario, "", "", "Equipo", f"{nombre} · {fila['rol']}")
    return pid


def buscar_profesional(nombre: Any, rol: str, df: pd.DataFrame) -> str:
    """El id del profesional del rol cuyo nombre coincide con el texto (apellido alcanza). '' si no hay uno claro."""
    t = set(norm(nombre).replace("dra ", "").replace("dr ", "").split()) - {"dr", "dra", "lic", "de", "la", "del"}
    if not t:
        return ""
    cand = []
    for _, p in df[(df["rol"] == rol) & ~df["activo"].str.lower().isin(["no"])].iterrows():
        tp = set(norm(p["nombre"]).split()) - {"dr", "dra", "lic", "de", "la", "del"}
        comun = t & tp
        if comun and (comun == t or comun == tp or len(comun) >= 2):
            cand.append((len(comun), p["id"]))
    cand.sort(reverse=True)
    if not cand or (len(cand) > 1 and cand[0][0] == cand[1][0]):
        return ""
    return cand[0][1]


class Contexto:
    """Quién está usando el módulo y qué puede hacer."""

    def __init__(self, usuario: str, es_admin: bool, prof: dict[str, str] | None):
        self.usuario = _txt(usuario)
        self.es_admin = bool(es_admin)
        self.prof = prof
        self.rol = _txt((prof or {}).get("rol")) if prof else ("" if es_admin else fh.ADMINISTRACION)
        self.pid = _txt((prof or {}).get("id"))

    @property
    def administra(self) -> bool:
        return self.es_admin or self.rol == fh.ADMINISTRACION

    def ve_foja(self, foja: dict[str, Any]) -> bool:
        if self.administra or self.rol in (fh.INSTRUMENTADORA, fh.CIRCULANTE, fh.ENFERMERIA):
            return True
        if self.rol == fh.CIRUJANO:
            return self.pid in (foja.get("cirujano"), foja.get("ayudante"))
        if self.rol == fh.ANESTESISTA:
            return self.pid == foja.get("anestesista")
        return False

    def edita_hoja(self, foja: dict[str, Any], hoja_k: str) -> bool:
        if _txt(foja.get("anulada_motivo")) or _txt(foja.get("facturada_el")):
            return False
        if self.es_admin:
            return True
        rol = fh.hoja(hoja_k)["rol"]
        if rol == fh.ADMINISTRACION:
            return self.rol in (fh.ADMINISTRACION, fh.CIRUJANO) and self.ve_foja(foja)
        return self.rol == rol and self.ve_foja(foja)

    def edita_paciente(self, foja: dict[str, Any]) -> bool:
        if _txt(foja.get("anulada_motivo")) or _txt(foja.get("facturada_el")):
            return False
        return self.administra or (self.rol == fh.CIRUJANO and self.ve_foja(foja))


def contexto(alm: Any, usuario: str, es_admin: bool) -> Contexto:
    return Contexto(usuario, es_admin, profesional_de_usuario(alm, usuario))


# ---------------------------------------------------------------------------
# Historial
# ---------------------------------------------------------------------------
def historial(alm: Any, usuario: str, foja_id: str, hoja: str, accion: str, detalle: str = "") -> None:
    try:
        alm.agregar(T_HIST, [{"fecha": ahora(), "usuario": _txt(usuario), "foja_id": foja_id, "hoja": hoja,
                              "accion": accion, "detalle": _txt(detalle)[:500]}])
    except Exception:
        pass  # el historial nunca frena el guardado


# ---------------------------------------------------------------------------
# Fojas
# ---------------------------------------------------------------------------
def fojas(alm: Any) -> pd.DataFrame:
    return alm.leer(TABLA)


def foja(alm: Any, foja_id: str) -> dict[str, Any] | None:
    df = fojas(alm)
    m = df[df["id"] == _txt(foja_id)]
    return m.iloc[0].to_dict() if len(m) else None


def proximo_numero(df: pd.DataFrame, anio: int) -> str:
    n = 0
    for v in df["numero"] if "numero" in df.columns else []:
        m = re.match(rf"^{anio}-(\d+)$", _txt(v))
        if m:
            n = max(n, int(m.group(1)))
    return f"{anio}-{n + 1:04d}"


def turno_ref(fecha_v: Any, hora_v: Any, paciente: Any) -> str:
    base = f"{a_fecha(fecha_v) or ''}|{a_hora(hora_v)}|{norm(paciente)}"
    return hashlib.sha1(base.encode()).hexdigest()[:12]


def turnos_sin_foja(agenda: pd.DataFrame, existentes: pd.DataFrame) -> pd.DataFrame:
    """Turnos de la Agenda (ya limpios: fecha, hora_inicio, paciente…) que todavía no tienen foja."""
    if agenda is None or agenda.empty:
        return pd.DataFrame()
    a = agenda.copy()
    a["_ref"] = [turno_ref(f, h, p) for f, h, p in zip(a.get("fecha", ""), a.get("hora_inicio", ""),
                                                          a.get("paciente", ""))]
    usados = set(existentes.loc[existentes["anulada_motivo"].eq(""), "turno_ref"]) if len(existentes) else set()
    return a[~a["_ref"].isin(usados)].reset_index(drop=True)


def crear_foja(alm: Any, ctx: Contexto, turno: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    """Nueva foja (desde un turno de la Agenda o a mano). → la fila creada."""
    if not ctx.administra and ctx.rol != fh.CIRUJANO:
        raise ErrorFoja("Sólo administración o el cirujano pueden abrir una foja.")
    t = dict(turno or {})
    t.update({k: v for k, v in extra.items() if v not in (None, "")})
    paciente = _txt(t.get("paciente"))
    f = a_fecha(t.get("fecha")) or hoy()
    if not paciente:
        raise ErrorFoja("Falta el paciente.")
    df = fojas(alm)
    ref = turno_ref(f, t.get("hora_inicio") or t.get("hora"), paciente) if turno else ""
    if ref and len(df[(df["turno_ref"] == ref) & (df["anulada_motivo"] == "")]):
        raise ErrorFoja("Ese turno ya tiene foja.")
    profs = profesionales(alm)
    cir = _txt(t.get("cirujano")) or buscar_profesional(t.get("medico"), fh.CIRUJANO, profs)
    ane = _txt(t.get("anestesista_id")) or buscar_profesional(t.get("anestesista"), fh.ANESTESISTA, profs)
    if ctx.rol == fh.CIRUJANO and not cir:
        cir = ctx.pid
    pdatos = {"apellido_nombre": paciente, "obra_social": _txt(t.get("obra_social")),
              "afiliado": _txt(t.get("numero_afiliado")), "telefono": _txt(t.get("telefono")),
              "autorizacion": _txt(t.get("autorizacion")), "dni": _txt(t.get("dni"))}
    fila = {c: "" for c in COLUMNAS[TABLA]}
    fila.update({
        "id": nuevo_id("F"), "numero": proximo_numero(df, f.year), "fecha": f.isoformat(),
        "hora": a_hora(t.get("hora_inicio") or t.get("hora")), "sala": _txt(t.get("sala")), "turno_ref": ref,
        "paciente": paciente, "dni": pdatos["dni"], "obra_social": pdatos["obra_social"],
        "procedimiento": _txt(t.get("procedimiento")), "tipo_anestesia": _txt(t.get("tipo_anestesia")),
        "medico_agenda": _txt(t.get("medico")), "anestesista_agenda": _txt(t.get("anestesista")),
        "cirujano": cir, "anestesista": ane,
        "instrumentadora": _txt(t.get("instrumentadora_id")), "circulante": _txt(t.get("circulante_id")),
        "enfermeria": _txt(t.get("enfermeria_id")), "ayudante": _txt(t.get("ayudante_id")),
        "paciente_datos": volcar_json({k: v for k, v in pdatos.items() if v}),
        "creado_por": ctx.usuario, "creado_el": ahora(), "actualizado_el": ahora(),
    })
    alm.guardar(TABLA, pd.concat([df, pd.DataFrame([fila])], ignore_index=True))
    historial(alm, ctx.usuario, fila["id"], "", "Abrió la foja", f"N° {fila['numero']} · {paciente}")
    return fila


def _guardar_foja(alm: Any, fila: dict[str, Any]) -> None:
    df = fojas(alm)
    fila = dict(fila, actualizado_el=ahora())
    df = df[df["id"] != fila["id"]]
    alm.guardar(TABLA, pd.concat([df, pd.DataFrame([fila])], ignore_index=True))


def guardar_equipo(alm: Any, ctx: Contexto, foja_id: str, equipo: dict[str, str], extra: dict[str, Any]) -> None:
    f = foja(alm, foja_id)
    if not f:
        raise ErrorFoja("No encontré la foja.")
    if not ctx.edita_paciente(f):
        raise ErrorFoja("No podés cambiar los datos de esta foja.")
    antes = {k: f.get(k, "") for k, _, _ in fh.EQUIPO}
    for k, _, _ in fh.EQUIPO:
        if k in equipo:
            f[k] = _txt(equipo[k])
    for k in ("fecha", "hora", "sala", "procedimiento", "tipo_anestesia"):
        if k in extra:
            f[k] = a_fecha(extra[k]).isoformat() if k == "fecha" and a_fecha(extra[k]) else (
                a_hora(extra[k]) if k == "hora" else _txt(extra[k]))
    _guardar_foja(alm, f)
    cambios = [k for k, _, _ in fh.EQUIPO if antes.get(k, "") != f.get(k, "")]
    historial(alm, ctx.usuario, foja_id, "", "Cambió el equipo / datos de la cirugía", ", ".join(cambios))


def paciente_datos(f: dict[str, Any]) -> dict[str, Any]:
    d = cargar_json(f.get("paciente_datos"))
    d.setdefault("apellido_nombre", _txt(f.get("paciente")))
    return d


def guardar_paciente(alm: Any, ctx: Contexto, foja_id: str, datos: dict[str, Any]) -> None:
    f = foja(alm, foja_id)
    if not f:
        raise ErrorFoja("No encontré la foja.")
    if not ctx.edita_paciente(f):
        raise ErrorFoja("No podés cambiar los datos del paciente de esta foja.")
    limpio = limpiar_valores(fh.PACIENTE, datos)
    if not _txt(limpio.get("apellido_nombre")):
        raise ErrorFoja("Falta el apellido y nombre.")
    dni = solo_digitos(limpio.get("dni"))
    if limpio.get("dni") and not (6 <= len(dni) <= 9):
        raise ErrorFoja("Revisá el DNI.")
    antes = paciente_datos(f)
    f["paciente_datos"] = volcar_json(limpio)
    f["paciente"], f["dni"], f["obra_social"] = limpio["apellido_nombre"], _txt(limpio.get("dni")), _txt(
        limpio.get("obra_social"))
    _guardar_foja(alm, f)
    cambios = [c["l"] for c in fh.PACIENTE if c["t"] != "titulo" and _txt(antes.get(c["k"])) != _txt(limpio.get(c["k"]))]
    historial(alm, ctx.usuario, foja_id, "paciente", "Datos del paciente", ", ".join(cambios))


def foja_anterior_mismo_paciente(alm: Any, f: dict[str, Any]) -> dict[str, Any] | None:
    """La foja más reciente de otro día con el mismo DNI (o, si no hay DNI, el mismo nombre) y datos cargados."""
    df = fojas(alm)
    df = df[(df["id"] != f["id"]) & (df["anulada_motivo"] == "")]
    dni = solo_digitos(f.get("dni"))
    m = df[df["dni"].map(solo_digitos) == dni] if dni else df[df["paciente"].map(norm) == norm(f.get("paciente"))]
    m = m[m["paciente_datos"].str.len() > 40]
    if not len(m):
        return None
    return m.sort_values("fecha").iloc[-1].to_dict()


def marcar_facturada(alm: Any, ctx: Contexto, foja_id: str, nota: str, deshacer: bool = False) -> None:
    if not ctx.administra:
        raise ErrorFoja("Sólo administración marca la facturación.")
    f = foja(alm, foja_id)
    if not f:
        raise ErrorFoja("No encontré la foja.")
    f["facturada_el"] = "" if deshacer else ahora()
    f["factura_nota"] = "" if deshacer else _txt(nota)
    _guardar_foja(alm, f)
    historial(alm, ctx.usuario, foja_id, "", "Deshizo la facturación" if deshacer else "Marcó facturada", nota)


def anular_foja(alm: Any, ctx: Contexto, foja_id: str, motivo: str) -> None:
    if not ctx.es_admin:
        raise ErrorFoja("Sólo un administrador anula una foja.")
    if len(_txt(motivo)) < 5:
        raise ErrorFoja("Escribí el motivo.")
    f = foja(alm, foja_id)
    if not f:
        raise ErrorFoja("No encontré la foja.")
    f["anulada_motivo"] = _txt(motivo)
    _guardar_foja(alm, f)
    historial(alm, ctx.usuario, foja_id, "", "Anuló la foja", motivo)


# ---------------------------------------------------------------------------
# Hojas
# ---------------------------------------------------------------------------
def hojas_de(alm: Any, foja_id: str) -> dict[str, dict[str, Any]]:
    df = alm.leer(T_HOJAS)
    df = df[df["foja_id"] == _txt(foja_id)]
    return {r["hoja"]: r for r in df.to_dict("records")}


def estado_hoja(fila: dict[str, Any] | None, hoja_k: str) -> str:
    if hoja_k == "caratula":
        return FIRMADA if fila is None else _txt(fila.get("estado")) or FIRMADA
    if not fila:
        return SIN_EMPEZAR
    return _txt(fila.get("estado")) or BORRADOR


def resolver(origen: str, f: dict[str, Any], pac: dict[str, Any], profs: pd.DataFrame) -> Any:
    """Valor inicial de un campo: foja.x, paciente.x, equipo.x o hoy."""
    if origen == "hoy":
        return hoy().isoformat()
    grupo, _, k = origen.partition(".")
    if grupo == "foja":
        return f.get(k, "")
    if grupo == "paciente":
        return pac.get(k, "")
    if grupo == "equipo":
        return nombre_prof(prof_por_id(None, f.get(k, ""), profs)) if f.get(k) else (
            _txt(f.get("medico_agenda")) if k == "cirujano" else "")
    return ""


def datos_iniciales(alm: Any, f: dict[str, Any], hoja_k: str) -> dict[str, Any]:
    pac = paciente_datos(f)
    profs = profesionales(alm)
    out: dict[str, Any] = {}
    for c in fh.campos_que_guardan(fh.hoja(hoja_k)):
        if c.get("de"):
            v = resolver(c["de"], f, pac, profs)
            if _txt(v):
                out[c["k"]] = v
        elif c.get("def"):
            out[c["k"]] = c["def"]
    if hoja_k == "anestesia":
        out.setdefault("med_preanestesica", [])
    return out


def datos_hoja(alm: Any, f: dict[str, Any], hoja_k: str, fila: dict[str, Any] | None = None) -> dict[str, Any]:
    fila = fila if fila is not None else hojas_de(alm, f["id"]).get(hoja_k)
    return cargar_json(fila.get("datos")) if fila else datos_iniciales(alm, f, hoja_k)


def _valor_limpio(c: dict[str, Any], v: Any) -> Any:
    t = c["t"]
    if t == "fecha":
        d = a_fecha(v)
        return d.isoformat() if d else ""
    if t == "hora":
        return a_hora(v)
    if t == "numero":
        try:
            x = float(str(v).replace(",", "."))
            return "" if x != x else (int(x) if x == int(x) else round(x, 2))
        except (TypeError, ValueError):
            return ""
    if t == "multi":
        op = c.get("op") or []
        return [x for x in (v or []) if x in op]
    if t in ("opcion", "si_no"):
        op = c.get("op") or fh.SI_NO
        return v if v in op else ""
    if t == "tabla":
        filas = []
        registros = v.to_dict("records") if isinstance(v, pd.DataFrame) else list(v or [])
        for r in registros:
            fila = {col["k"]: _valor_limpio(col, (r or {}).get(col["k"])) for col in c["cols"]}
            if any(_txt(x) for x in fila.values()):
                filas.append(fila)
        return filas
    if t == "checks":
        validos = {k for k, *_ in fh.items_checklist()}
        return {k: x for k, x in dict(v or {}).items() if k in validos and x in fh.CHECK_OPCIONES}
    return _txt(v)


def limpiar_valores(campos: Iterable[dict[str, Any]], datos: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for c in campos:
        if c["t"] == "titulo":
            continue
        v = _valor_limpio(c, datos.get(c["k"]))
        if v not in ("", [], {}):
            out[c["k"]] = v
    return out


def faltantes(hoja_k: str, datos: dict[str, Any]) -> list[str]:
    """Lo mínimo para confirmar una hoja."""
    h = fh.hoja(hoja_k)
    out = [c["l"] for c in fh.campos_que_guardan(h) if c.get("obligatorio") and not datos.get(c["k"])]
    if hoja_k == "checklist":
        marcados = datos.get("verificacion") or {}
        sin = [it for k, _, _, it in fh.items_checklist() if k not in marcados]
        if sin:
            out.append(f"{len(sin)} ítem(s) del listado sin marcar")
    if hoja_k == "anestesia" and not datos.get("signos"):
        out.append("Signos vitales")
    if hoja_k == "enfermeria" and not datos.get("notas"):
        out.append("Al menos un registro de enfermería")
    if hoja_k == "indicaciones" and not datos.get("indicaciones"):
        out.append("Al menos una indicación")
    return out


def _fila_hoja(f: dict[str, Any], hoja_k: str, previa: dict[str, Any] | None) -> dict[str, Any]:
    fila = {c: "" for c in COLUMNAS[T_HOJAS]}
    fila.update(previa or {})
    fila.update({"id": f"{f['id']}:{hoja_k}", "foja_id": f["id"], "hoja": hoja_k})
    return fila


def guardar_hoja(alm: Any, ctx: Contexto, foja_id: str, hoja_k: str, datos: dict[str, Any], *,
                 confirmar: bool = False, version: str | None = None) -> dict[str, Any]:
    """Guarda el borrador (y si ``confirmar``, la bloquea lista para firmar). ``version``: el ``actualizado_el``
    que tenía la hoja al abrirla (si otro la guardó después, no se pisa)."""
    f = foja(alm, foja_id)
    if not f:
        raise ErrorFoja("No encontré la foja.")
    if not ctx.edita_hoja(f, hoja_k):
        raise ErrorFoja("Esta hoja la completa otro rol del equipo.")
    previa = hojas_de(alm, foja_id).get(hoja_k)
    est = estado_hoja(previa, hoja_k)
    if est in (CONFIRMADA, FIRMADA):
        raise ErrorFoja("La hoja ya está confirmada: para cambiarla hay que reabrirla.")
    if version is not None and previa and _txt(previa.get("actualizado_el")) != _txt(version):
        raise ErrorFoja(f"{previa.get('actualizado_por') or 'Otra persona'} guardó esta hoja mientras la tenías "
                        "abierta. Volvé a abrirla para no pisar sus cambios.")
    h = fh.hoja(hoja_k)
    limpio = limpiar_valores(h["campos"], datos)
    fila = _fila_hoja(f, hoja_k, previa)
    fila.update({"datos": volcar_json(limpio), "estado": BORRADOR, "actualizado_por": ctx.usuario,
                 "actualizado_el": ahora(), "motivo": ""})
    accion = "Guardó"
    if confirmar:
        falta = faltantes(hoja_k, limpio)
        if falta:
            raise ErrorFoja("Para confirmar falta: " + ", ".join(falta) + ".")
        resp = responsable_de(alm, ctx, f, hoja_k)
        if h["firma"] == "digital" and not resp:
            rol_txt = h["rol"].lower()
            raise ErrorFoja(f"Asigná quién es el/la {rol_txt} de esta cirugía (Equipo) para que firme la hoja.")
        fila.update({"estado": CONFIRMADA, "responsable": resp, "confirmado_por": ctx.usuario,
                     "confirmado_el": ahora(), "huella": huella_datos(limpio)})
        accion = "Confirmó"
    alm.upsert(T_HOJAS, fila)
    antes = cargar_json((previa or {}).get("datos"))
    cambios = [c["l"] for c in fh.campos_que_guardan(h) if json.dumps(antes.get(c["k"]), default=str, sort_keys=True)
               != json.dumps(limpio.get(c["k"]), default=str, sort_keys=True)]
    historial(alm, ctx.usuario, foja_id, hoja_k, accion, ", ".join(cambios)[:400])
    return fila


def responsable_de(alm: Any, ctx: Contexto, f: dict[str, Any], hoja_k: str) -> str:
    """Quién firma la hoja: el profesional que la confirma si es del rol; si no (un administrador), el del equipo."""
    rol = fh.hoja(hoja_k)["rol"]
    if ctx.prof and ctx.rol == rol:
        return ctx.pid
    clave = {fh.CIRUJANO: "cirujano", fh.ANESTESISTA: "anestesista", fh.INSTRUMENTADORA: "instrumentadora",
             fh.CIRCULANTE: "circulante", fh.ENFERMERIA: "enfermeria"}.get(rol, "")
    return _txt(f.get(clave)) if clave else ""


def no_corresponde(alm: Any, ctx: Contexto, foja_id: str, hoja_k: str, motivo: str, deshacer: bool = False) -> None:
    f = foja(alm, foja_id)
    if not f:
        raise ErrorFoja("No encontré la foja.")
    if not (ctx.edita_hoja(f, hoja_k) and (ctx.administra or ctx.rol == fh.hoja(hoja_k)["rol"])):
        raise ErrorFoja("No podés cambiar esta hoja.")
    previa = hojas_de(alm, foja_id).get(hoja_k)
    if not deshacer and estado_hoja(previa, hoja_k) in (CONFIRMADA, FIRMADA):
        raise ErrorFoja("La hoja ya está confirmada.")
    if not deshacer and len(_txt(motivo)) < 3:
        raise ErrorFoja("Escribí el motivo.")
    fila = _fila_hoja(f, hoja_k, previa)
    fila.update({"estado": BORRADOR if deshacer else NO_CORRESPONDE, "motivo": "" if deshacer else _txt(motivo),
                 "actualizado_por": ctx.usuario, "actualizado_el": ahora()})
    alm.upsert(T_HOJAS, fila)
    historial(alm, ctx.usuario, foja_id, hoja_k, "Volvió a habilitar la hoja" if deshacer else "No corresponde",
              motivo)


def reabrir(alm: Any, ctx: Contexto, foja_id: str, hoja_k: str, motivo: str) -> None:
    """Vuelve a borrador una hoja confirmada. Si estaba firmada, sólo un administrador y la firma queda anulada
    (el PDF firmado se conserva en el historial)."""
    f = foja(alm, foja_id)
    if not f:
        raise ErrorFoja("No encontré la foja.")
    previa = hojas_de(alm, foja_id).get(hoja_k)
    est = estado_hoja(previa, hoja_k)
    if est not in (CONFIRMADA, FIRMADA):
        raise ErrorFoja("La hoja no está confirmada.")
    if len(_txt(motivo)) < 5:
        raise ErrorFoja("Escribí el motivo (queda en el historial).")
    if est == FIRMADA and not ctx.es_admin:
        raise ErrorFoja("Una hoja firmada sólo la reabre un administrador.")
    if est == CONFIRMADA and not (ctx.es_admin or (ctx.edita_hoja(f, hoja_k) and (
            ctx.pid == _txt(previa.get("responsable")) or ctx.usuario == _txt(previa.get("confirmado_por"))))):
        raise ErrorFoja("Sólo quien la confirmó (o un administrador) puede reabrirla.")
    if est == CONFIRMADA and _txt(previa.get("firma_id")):
        _sacar_de_lote(alm, previa["firma_id"], previa["id"])
    fila = dict(previa)
    fila.update({"estado": BORRADOR, "confirmado_por": "", "confirmado_el": "", "firma_id": "", "escaneo_id": "",
                 "motivo": _txt(motivo), "actualizado_por": ctx.usuario, "actualizado_el": ahora()})
    alm.upsert(T_HOJAS, fila)
    historial(alm, ctx.usuario, foja_id, hoja_k, "Reabrió" + (" (anuló la firma)" if est == FIRMADA else ""),
              f"{motivo} · firma anterior: {previa.get('firma_id') or previa.get('escaneo_id') or '-'}")


def estado_foja(f: dict[str, Any], hojas: dict[str, dict[str, Any]]) -> str:
    if _txt(f.get("anulada_motivo")):
        return ANULADA
    if _txt(f.get("facturada_el")):
        return FACTURADA
    estados = [estado_hoja(hojas.get(k), k) for k in fh.ORDEN]
    validos = [e for e in estados if e != NO_CORRESPONDE]
    if all(e == FIRMADA for e in validos):
        return FIRMADA_FOJA
    if all(e in (CONFIRMADA, FIRMADA) for e in validos):
        return COMPLETA
    return EN_CURSO


def avance(hojas: dict[str, dict[str, Any]]) -> tuple[int, int, int]:
    """(confirmadas o firmadas, firmadas, total) sin contar las que no corresponden."""
    estados = [estado_hoja(hojas.get(k), k) for k in fh.ORDEN]
    validos = [e for e in estados if e != NO_CORRESPONDE]
    return (sum(e in (CONFIRMADA, FIRMADA) for e in validos), sum(e == FIRMADA for e in validos), len(validos))


def tablero(alm: Any, ctx: Contexto) -> pd.DataFrame:
    """Una fila por foja visible con su estado y avance."""
    df = fojas(alm)
    if df.empty:
        return df.assign(_estado="", _hechas=0, _firmadas=0, _total=0)
    hj = alm.leer(T_HOJAS)
    por_foja: dict[str, dict[str, dict[str, Any]]] = {}
    for r in hj.to_dict("records"):
        por_foja.setdefault(r["foja_id"], {})[r["hoja"]] = r
    filas = []
    for r in df.to_dict("records"):
        if not ctx.ve_foja(r):
            continue
        h = por_foja.get(r["id"], {})
        hechas, firmadas, total = avance(h)
        filas.append({**r, "_estado": estado_foja(r, h), "_hechas": hechas, "_firmadas": firmadas, "_total": total})
    out = pd.DataFrame(filas)
    if out.empty:
        return df.iloc[0:0].assign(_estado="", _hechas=0, _firmadas=0, _total=0)
    return out.sort_values(["fecha", "hora", "numero"], ascending=[False, False, False]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Archivos (PDF para firmar, PDF firmados, escaneos)
# ---------------------------------------------------------------------------
def guardar_archivo(alm: Any, foja_id: str, ref: str, tipo: str, nombre: str, contenido: bytes,
                    usuario: str) -> str:
    from vitae.core import archivos

    aid = nuevo_id("A")
    info = archivos.guardar(alm.hoja_archivos(), aid, contenido)
    alm.agregar(T_ARCH, [{"id": aid, "foja_id": foja_id, "ref": ref, "tipo": tipo,
                          "nombre": archivos.nombre_seguro(nombre), "mime": archivos.mime_de(nombre),
                          "tamano": info["tamano"], "huella": info["huella"], "desde": info["desde"],
                          "hasta": info["hasta"], "comprimido": "1" if info["comprimido"] else "",
                          "subido_por": usuario, "subido_el": ahora()}])
    return aid


def leer_archivo(alm: Any, archivo_id: str) -> tuple[bytes, dict[str, Any]]:
    from vitae.core import archivos

    df = alm.leer(T_ARCH)
    m = df[df["id"] == _txt(archivo_id)]
    if not len(m):
        raise ErrorFoja("No encontré el archivo.")
    a = m.iloc[0].to_dict()
    datos = archivos.leer(alm.hoja_archivos(), a["id"], int(a["desde"]), int(a["hasta"]), bool(a["comprimido"]))
    return datos, a


def subir_escaneo(alm: Any, ctx: Contexto, foja_id: str, hoja_k: str, nombre: str, contenido: bytes) -> None:
    """Hojas que firma el paciente en papel: se sube el escaneo firmado y la hoja queda «Firmada»."""
    f = foja(alm, foja_id)
    if not f:
        raise ErrorFoja("No encontré la foja.")
    if fh.hoja(hoja_k)["firma"] != "papel":
        raise ErrorFoja("Esta hoja se firma con firma digital.")
    if not (ctx.edita_hoja(f, hoja_k) or ctx.administra):
        raise ErrorFoja("No podés cambiar esta hoja.")
    previa = hojas_de(alm, foja_id).get(hoja_k)
    if estado_hoja(previa, hoja_k) != CONFIRMADA:
        raise ErrorFoja("Primero confirmá la hoja, imprimila y hacela firmar.")
    if not nombre.lower().endswith((".pdf", ".jpg", ".jpeg", ".png")):
        raise ErrorFoja("Subí el escaneo en PDF o foto (JPG / PNG).")
    aid = guardar_archivo(alm, foja_id, f"{foja_id}:{hoja_k}", "escaneo", nombre, contenido, ctx.usuario)
    fila = dict(previa, estado=FIRMADA, escaneo_id=aid, actualizado_por=ctx.usuario, actualizado_el=ahora())
    alm.upsert(T_HOJAS, fila)
    historial(alm, ctx.usuario, foja_id, hoja_k, "Subió la hoja firmada en papel", nombre)


# ---------------------------------------------------------------------------
# Firma digital: lotes
# ---------------------------------------------------------------------------
def pendientes_de_firma(alm: Any, pid: str, ctx: Contexto | None = None) -> pd.DataFrame:
    """Hojas confirmadas que firma ``pid`` y todavía no están en un lote pendiente ni firmadas."""
    hj = alm.leer(T_HOJAS)
    df = fojas(alm)
    vivas = set(df.loc[(df["anulada_motivo"] == ""), "id"])
    m = hj[(hj["estado"] == CONFIRMADA) & (hj["responsable"] == _txt(pid)) & (hj["firma_id"] == "")
           & hj["foja_id"].isin(vivas) & hj["hoja"].isin(fh.FIRMA_DIGITAL)]
    if m.empty:
        return m.assign(numero="", paciente="", fecha="", titulo="")
    info = df.set_index("id")
    m = m.copy()
    m["numero"] = m["foja_id"].map(info["numero"])
    m["paciente"] = m["foja_id"].map(info["paciente"])
    m["fecha"] = m["foja_id"].map(info["fecha"])
    m["titulo"] = m["hoja"].map(lambda k: fh.hoja(k)["titulo"])
    m["_orden"] = m["hoja"].map(fh.ORDEN.index)
    return m.sort_values(["fecha", "numero", "_orden"]).reset_index(drop=True)


def lotes(alm: Any, pid: str | None = None) -> pd.DataFrame:
    df = alm.leer(T_FIRMAS)
    if pid is not None:
        df = df[df["profesional"] == _txt(pid)]
    return df.sort_values("creado_el", ascending=False).reset_index(drop=True)


def crear_lote(alm: Any, ctx: Contexto, pid: str, hoja_ids: list[str],
               armar_pdf: Callable[[str, list[str]], bytes]) -> tuple[dict[str, Any], bytes]:
    """Arma el PDF a firmar con las hojas elegidas (de un mismo profesional). ``armar_pdf(lote_id, hoja_ids)``."""
    if not hoja_ids:
        raise ErrorFoja("Elegí al menos una hoja.")
    if not (ctx.es_admin or ctx.pid == _txt(pid)):
        raise ErrorFoja("Sólo podés armar tus propias firmas.")
    pend = pendientes_de_firma(alm, pid)
    validas = set(pend["id"])
    if any(h not in validas for h in hoja_ids):
        raise ErrorFoja("Alguna hoja ya no está pendiente de tu firma (¿la reabrieron o ya se firmó?).")
    lote_id = "FL-" + uuid.uuid4().hex[:8].upper()
    pdf = armar_pdf(lote_id, hoja_ids)
    huella = hashlib.sha256(pdf).hexdigest()
    aid = guardar_archivo(alm, "", lote_id, "para_firmar", f"{lote_id}.pdf", pdf, ctx.usuario)
    fila = {"id": lote_id, "profesional": _txt(pid), "hojas": ",".join(hoja_ids), "estado": "Pendiente",
            "creado_por": ctx.usuario, "creado_el": ahora(), "original_id": aid, "original_huella": huella,
            "original_largo": str(len(pdf))}
    alm.upsert(T_FIRMAS, {c: fila.get(c, "") for c in COLUMNAS[T_FIRMAS]})
    hj = alm.leer(T_HOJAS)
    for r in hj[hj["id"].isin(hoja_ids)].to_dict("records"):
        alm.upsert(T_HOJAS, dict(r, firma_id=lote_id))
    historial(alm, ctx.usuario, "", "", "Armó un PDF para firmar", f"{lote_id} · {len(hoja_ids)} hoja(s)")
    return fila, pdf


def _sacar_de_lote(alm: Any, lote_id: str, hoja_id: str) -> None:
    """Se reabrió una hoja que estaba en un PDF sin firmar: ese PDF ya no sirve (tiene la versión vieja). Se
    descarta entero y las demás hojas vuelven a «para firmar»."""
    df = alm.leer(T_FIRMAS)
    m = df[df["id"] == _txt(lote_id)]
    if not len(m) or m.iloc[0]["estado"] != "Pendiente":
        return
    alm.upsert(T_FIRMAS, dict(m.iloc[0].to_dict(), estado="Anulado"))
    hj = alm.leer(T_HOJAS)
    for r in hj[(hj["firma_id"] == lote_id) & (hj["estado"] == CONFIRMADA) & (hj["id"] != hoja_id)].to_dict("records"):
        alm.upsert(T_HOJAS, dict(r, firma_id=""))


def anular_lote(alm: Any, ctx: Contexto, lote_id: str) -> None:
    """Descarta un PDF armado y no firmado: sus hojas vuelven a «pendientes de firma»."""
    df = alm.leer(T_FIRMAS)
    m = df[df["id"] == _txt(lote_id)]
    if not len(m):
        raise ErrorFoja("No encontré ese PDF.")
    lote = m.iloc[0].to_dict()
    if lote["estado"] != "Pendiente":
        raise ErrorFoja("Ese PDF ya está firmado.")
    if not (ctx.es_admin or ctx.pid == lote["profesional"]):
        raise ErrorFoja("No es tuyo.")
    alm.upsert(T_FIRMAS, dict(lote, estado="Anulado"))
    hj = alm.leer(T_HOJAS)
    for r in hj[(hj["firma_id"] == lote_id) & (hj["estado"] == CONFIRMADA)].to_dict("records"):
        alm.upsert(T_HOJAS, dict(r, firma_id=""))
    historial(alm, ctx.usuario, "", "", "Descartó un PDF para firmar", lote_id)


# --- verificación del PDF firmado -------------------------------------------------------------------------------
def _der_recortar(der: bytes) -> bytes:
    """/Contents viene con ceros de relleno al final: se corta en el largo del DER."""
    if len(der) < 2 or der[0] != 0x30:
        return der
    largo = der[1]
    if largo < 0x80:
        return der[:2 + largo]
    n = largo & 0x7F
    return der[:2 + n + int.from_bytes(der[2:2 + n], "big")]


def _campos_firma(reader: Any) -> list[Any]:
    out = []
    try:
        raiz = reader.trailer["/Root"]
        form = raiz.get("/AcroForm")
        if form is None:
            return out
        pila = list(form.get_object().get("/Fields") or [])
        while pila:
            c = pila.pop().get_object()
            if c.get("/Kids"):
                pila.extend(c["/Kids"])
            if c.get("/FT") == "/Sig" and c.get("/V") is not None:
                out.append(c["/V"].get_object())
    except Exception:
        pass
    return out


def _fecha_pdf(v: Any) -> str:
    m = re.match(r"D:(\d{4})(\d{2})(\d{2})(\d{2})?(\d{2})?", _txt(v))
    if not m:
        return ""
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)} {m.group(4) or '00'}:{m.group(5) or '00'}"


def _texto_pdf(datos: bytes) -> list[str]:
    from pypdf import PdfReader

    r = PdfReader(io.BytesIO(datos))
    return [re.sub(r"\s+", " ", (p.extract_text() or "")).strip() for p in r.pages]


def verificar_firmado(firmado: bytes, original: bytes | None, huella: str, largo: int,
                      codigo: str) -> dict[str, Any]:
    """→ {ok, motivo, firmas: [{nombre, cuil, emisor, fecha, cubre_todo}], mismo: 'exacto'|'contenido'|''}."""
    from pypdf import PdfReader

    res: dict[str, Any] = {"ok": False, "motivo": "", "firmas": [], "mismo": ""}
    if not firmado.startswith(b"%PDF"):
        res["motivo"] = "El archivo no es un PDF."
        return res
    try:
        reader = PdfReader(io.BytesIO(firmado))
    except Exception:
        res["motivo"] = "No pude abrir el PDF."
        return res
    sigs = _campos_firma(reader)
    if not sigs:
        res["motivo"] = "El PDF no tiene firma digital. Firmalo en firmar.gob.ar (o con tu token) y subí el que te devuelve."
        return res
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives.serialization import pkcs7
        from cryptography.x509.oid import NameOID
    except Exception:  # sin la librería se acepta igual, sin leer el certificado
        x509 = pkcs7 = NameOID = None  # type: ignore[assignment]
    for v in sigs:
        info = {"nombre": "", "cuil": "", "emisor": "", "fecha": _fecha_pdf(v.get("/M")), "cubre_todo": False}
        try:
            br = [int(x) for x in v.get("/ByteRange")]
            info["cubre_todo"] = len(br) == 4 and br[0] == 0 and br[2] + br[3] == len(firmado)
        except Exception:
            pass
        if pkcs7 is not None:
            try:
                certs = pkcs7.load_der_pkcs7_certificates(_der_recortar(bytes(v.get("/Contents"))))
                emisores = {c.issuer for c in certs}
                hoja_cert = next((c for c in certs if c.subject not in emisores), certs[0])
                cn = hoja_cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
                sn = hoja_cert.subject.get_attributes_for_oid(NameOID.SERIAL_NUMBER)
                ecn = hoja_cert.issuer.get_attributes_for_oid(NameOID.COMMON_NAME)
                info["nombre"] = cn[0].value if cn else ""
                info["cuil"] = solo_digitos(sn[0].value) if sn else ""
                info["emisor"] = ecn[0].value if ecn else ""
            except Exception:
                pass
        if not info["nombre"]:
            info["nombre"] = _txt(v.get("/Name"))
        res["firmas"].append(info)
    if not any(f["cubre_todo"] for f in res["firmas"]):
        res["motivo"] = "La firma no abarca todo el documento (se agregó algo después de firmar)."
        return res
    if len(firmado) >= largo and hashlib.sha256(firmado[:largo]).hexdigest() == huella:
        res["mismo"] = "exacto"
    elif original is not None:
        try:
            if _texto_pdf(firmado) == _texto_pdf(original):
                res["mismo"] = "contenido"
        except Exception:
            pass
    if not res["mismo"]:
        try:
            if codigo and codigo in " ".join(_texto_pdf(firmado)) and original is None:
                res["mismo"] = "codigo"
        except Exception:
            pass
    if not res["mismo"]:
        res["motivo"] = "No es el PDF que armó la app para esta firma (o le cambiaron el contenido)."
        return res
    res["ok"] = True
    return res


def subir_firmado(alm: Any, ctx: Contexto, lote_id: str, nombre: str, contenido: bytes) -> dict[str, Any]:
    df = alm.leer(T_FIRMAS)
    m = df[df["id"] == _txt(lote_id)]
    if not len(m):
        raise ErrorFoja("No encontré ese PDF para firmar.")
    lote = m.iloc[0].to_dict()
    if lote["estado"] != "Pendiente":
        raise ErrorFoja("Ese PDF ya no está pendiente de firma.")
    if not (ctx.es_admin or ctx.pid == lote["profesional"]):
        raise ErrorFoja("Ese PDF lo tiene que firmar otro profesional.")
    original = None
    try:
        original, _ = leer_archivo(alm, lote["original_id"])
    except Exception:
        pass
    v = verificar_firmado(contenido, original, lote["original_huella"], int(lote["original_largo"] or 0), lote_id)
    if not v["ok"]:
        raise ErrorFoja(v["motivo"])
    prof = prof_por_id(alm, lote["profesional"])
    cuil = solo_digitos((prof or {}).get("cuil"))
    firma = next((f for f in v["firmas"] if cuil and f["cuil"] == cuil), None)
    if firma is None:
        if cuil:
            nombres = ", ".join(f["nombre"] or "sin nombre" for f in v["firmas"])
            raise ErrorFoja(f"La firma es de {nombres}, no de {nombre_prof(prof)} (CUIL {cuil}).")
        apellidos = set(norm(nombre_prof(prof)).split())
        firma = next((f for f in v["firmas"] if apellidos & set(norm(f["nombre"]).split())), None)
        if firma is None:
            raise ErrorFoja(f"La firma no parece de {nombre_prof(prof)}. Cargá su CUIL en «Equipo» para controlarlo.")
    aid = guardar_archivo(alm, "", lote_id, "firmado", nombre or f"{lote_id}_firmado.pdf", contenido, ctx.usuario)
    lote.update({"estado": "Firmado", "archivo_id": aid, "firmante": firma["nombre"], "cuil_firmante": firma["cuil"],
                 "emisor": firma["emisor"], "firmado_el": firma["fecha"] or ahora()[:16],
                 "verificacion": {"exacto": "Documento idéntico al armado", "contenido": "Mismo contenido",
                                  "codigo": "Código del documento"}[v["mismo"]],
                 "subido_por": ctx.usuario, "subido_el": ahora()})
    alm.upsert(T_FIRMAS, lote)
    hj = alm.leer(T_HOJAS)
    ids = [h for h in lote["hojas"].split(",") if h]
    for r in hj[hj["id"].isin(ids)].to_dict("records"):
        if r["estado"] == CONFIRMADA and r["firma_id"] == lote_id:
            alm.upsert(T_HOJAS, dict(r, estado=FIRMADA, actualizado_el=ahora()))
            historial(alm, ctx.usuario, r["foja_id"], r["hoja"], "Firmó digitalmente",
                      f"{firma['nombre']} · CUIL {firma['cuil']} · {firma['emisor']} · {lote_id}")
    return lote


def firma_de_hoja(alm: Any, fila: dict[str, Any] | None) -> dict[str, Any] | None:
    if not fila or estado_hoja(fila, fila.get("hoja", "")) != FIRMADA or not _txt(fila.get("firma_id")):
        return None
    df = alm.leer(T_FIRMAS)
    m = df[(df["id"] == fila["firma_id"]) & (df["estado"] == "Firmado")]
    return m.iloc[0].to_dict() if len(m) else None


def guardar_equipo_tabla(alm: Any, editado: pd.DataFrame, usuario: str) -> int:
    """Guarda la tabla de «Equipo» entera (alta y cambios; nadie se borra: se marca inactivo)."""
    previos = profesionales(alm)
    filas, vistos_u = [], set()
    for r in editado.fillna("").to_dict("records"):
        nombre = _txt(r.get("nombre"))
        if not nombre:
            continue
        rol = _txt(r.get("rol"))
        if rol not in fh.ROLES:
            raise ErrorFoja(f"Elegí el rol de {nombre}.")
        cuil = solo_digitos(r.get("cuil"))
        if cuil and len(cuil) != 11:
            raise ErrorFoja(f"El CUIL de {nombre} tiene que tener 11 números.")
        u = _txt(r.get("usuario")).lower()
        if u and u in vistos_u:
            raise ErrorFoja(f"El usuario «{u}» está en dos profesionales.")
        vistos_u.add(u)
        activo = r.get("activo")
        activo = "No" if activo is False or _txt(activo).lower() in ("no", "false", "0") else "Sí"
        filas.append({"id": _txt(r.get("id")) or nuevo_id("P"), "nombre": nombre, "rol": rol,
                      "matricula": _txt(r.get("matricula")), "especialidad": _txt(r.get("especialidad")),
                      "cuil": cuil, "usuario": u, "activo": activo})
    ids = {f["id"] for f in filas}
    for r in previos.to_dict("records"):  # lo que se borró de la tabla queda inactivo (las fojas lo nombran)
        if r["id"] not in ids:
            filas.append(dict(r, activo="No"))
    alm.guardar(T_PROF, pd.DataFrame(filas))
    historial(alm, usuario, "", "", "Equipo", f"{len(filas)} profesionales")
    return len(filas)


_ALIAS_AGENDA = {
    "fecha": ["fecha", "fecha_cirugia", "fecha_procedimiento", "fecha_turno", "dia"],
    "hora_inicio": ["hora_inicio", "hora", "inicio", "horario", "hora_desde"],
    "sala": ["sala", "quirofano", "quirofano_sala", "sala_quirofano"],
    "paciente": ["paciente", "nombre_paciente", "apellido_y_nombre", "apellido_nombre"],
    "procedimiento": ["procedimiento", "practica", "cirugia", "prestacion"],
    "medico": ["medico", "medico_responsable", "profesional", "cirujano"],
    "anestesista": ["anestesista", "anestesiologo"],
    "tipo_anestesia": ["tipo_anestesia", "tipo_de_anestesia", "anestesia_tipo"],
    "obra_social": ["obra_social", "obra_social_prepaga", "cobertura", "financiador"],
    "numero_afiliado": ["numero_afiliado", "n_afiliado", "nro_afiliado", "numero_de_afiliado"],
    "autorizacion": ["autorizacion", "n_autorizacion", "numero_autorizacion"],
    "telefono": ["telefono", "celular", "contacto", "whatsapp"],
    "estado": ["estado", "estado_agenda", "situacion"],
}


def turnos_agenda(df: pd.DataFrame | None, desde: date, hasta: date) -> pd.DataFrame:
    """Turnos de la Agenda Quirófano entre dos fechas (sin cancelados ni suspendidos), con nombres de columna fijos."""
    cols = list(_ALIAS_AGENDA)
    if df is None or df.empty:
        return pd.DataFrame(columns=cols)
    por_norm = {norm(c).replace(" ", "_"): c for c in df.columns}
    out = pd.DataFrame(index=df.index)
    for k, alias in _ALIAS_AGENDA.items():
        orig = next((por_norm[a] for a in alias if a in por_norm), None)
        out[k] = df[orig].map(_txt) if orig is not None else ""
    out["_fecha"] = out["fecha"].map(a_fecha)
    est = out["estado"].map(norm)
    out = out[out["_fecha"].notna() & out["paciente"].ne("")
              & ~est.str.contains("cancel|suspend", regex=True)]
    out = out[(out["_fecha"] >= desde) & (out["_fecha"] <= hasta)]
    out["hora_inicio"] = out["hora_inicio"].map(a_hora)
    out["fecha"] = out["_fecha"].map(lambda d: d.isoformat())
    return out.sort_values(["fecha", "hora_inicio"]).drop(columns="_fecha").reset_index(drop=True)
