"""Cotización del dólar para Presupuestos: **dólar blue en Salta, venta** (infodolar.com), la que usa Ramiro.

- Se lee sola cada 30 minutos (en memoria del servidor y en la pestaña ``cotizacion_dolar``: una fila por día con la
  última lectura). Si la página no responde o cambió, se usa la última leída con aviso de desactualizada y un
  administrador la puede cargar a mano.
- La página no tiene una API: se lee el HTML y se toman los importes de la tabla «Dólar Blue en Salta» (compra y
  venta, los primeros importes de más de $ 100 después del título; las variaciones del día son chicas o negativas).
"""
from __future__ import annotations

import html as _html
import re
import unicodedata
from datetime import datetime, timedelta
from typing import Any, Callable

import pandas as pd

TABLA = "cotizacion_dolar"
COLS = ["fecha", "hora", "compra", "venta", "fuente", "origen", "usuario", "actualizado_el"]
URL = "https://www.infodolar.com/cotizacion-dolar-provincia-salta.aspx"
FUENTE = "Dólar blue Salta (venta) · infodolar.com"
AUTO, MANO = "automática", "a mano"
MINUTOS = 30          # cada cuánto se vuelve a leer
REINTENTO = 5         # si falló, cada cuánto se reintenta
VIEJA = 90            # minutos: pasado esto se avisa «desactualizada»
_MEMORIA: dict[str, Any] = {}


def _txt(v: Any) -> str:
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    s = str(v).strip()
    return "" if s.lower() in {"nan", "none", "nat", "<na>"} else s


def _plano(v: str) -> str:
    t = unicodedata.normalize("NFKD", v.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def numero(v: Any) -> float:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return 0.0 if v != v else float(v)
    t = _txt(v).replace("$", "").replace(" ", "")
    if not t:
        return 0.0
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif t.count(".") > 1:
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return 0.0


# ---------------------------------------------------------------------------
# Lectura de la página
# ---------------------------------------------------------------------------
def leer_html(contenido: str) -> dict[str, Any] | None:
    """HTML de infodolar (Salta) → {compra, venta, hora} del dólar blue; None si no se encuentra."""
    t = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", contenido or "")
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    t = _html.unescape(t).replace("\xa0", " ")
    t = re.sub(r"\s+", " ", t)
    p = _plano(t)
    inicio = -1
    for marca in ("blue en salta", "blue salta"):
        inicio = p.find(marca)
        if inicio >= 0:
            break
    if inicio < 0:
        return None
    tramo = t[inicio:inicio + 1500]
    # la fila del blue: «Dólar Blue $ 1.645,00 (-$ 15,00) $ 1.682,00 (-$ 15,00) -0,88 % $ 37,00 15:21»
    fila = re.search(r"(?i)d[oó]lar blue(?! en)(.{0,400})", tramo)
    zona = fila.group(1) if fila else tramo
    zona = re.sub(r"\([^)]*\)", " ", zona)  # variaciones entre paréntesis
    importes = [numero(m.group(2)) for m in re.finditer(r"(-?)\s*\$\s*([\d.]+,\d{2})", zona) if not m.group(1)]
    importes = [v for v in importes if v >= 100]
    if len(importes) < 2:
        return None
    compra, venta = importes[0], importes[1]
    if not (100 <= compra <= venta <= compra * 1.25):
        return None
    hora = re.search(r"\b([01]\d|2[0-3]):[0-5]\d\b", zona)
    return {"compra": compra, "venta": venta, "hora": hora.group(0) if hora else ""}


def descargar(timeout: float = 8.0) -> dict[str, Any] | None:
    import urllib.request

    req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0 (Vitae)", "Accept-Language": "es-AR"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (URL fija)
            contenido = r.read().decode("utf-8", errors="ignore")
    except Exception:
        return None
    return leer_html(contenido)


# ---------------------------------------------------------------------------
# Pestaña
# ---------------------------------------------------------------------------
def normalizar(raw: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame()
    x = x.rename(columns={c: str(c).strip().lower() for c in x.columns})
    for c in COLS:
        if c not in x.columns:
            x[c] = ""
    x = x[COLS].astype(object)
    for c in x.columns:
        x[c] = x[c].map(_txt)
    return x[(x["fecha"] != "") & (x["venta"].map(numero) > 0)].reset_index(drop=True)


def ultima(raw: pd.DataFrame | None) -> dict[str, Any] | None:
    x = normalizar(raw)
    if x.empty:
        return None
    r = x.sort_values("actualizado_el").iloc[-1]
    return {"venta": numero(r["venta"]), "compra": numero(r["compra"]), "origen": r["origen"],
            "el": _cuando(r["actualizado_el"]), "usuario": r["usuario"]}


def _cuando(v: Any) -> datetime | None:
    f = pd.to_datetime(_txt(v), errors="coerce")
    return None if pd.isna(f) else f.to_pydatetime().replace(tzinfo=None)


def anotar(raw: pd.DataFrame | None, *, venta: float, compra: float = 0.0, origen: str = AUTO, usuario: str = "",
           ahora: datetime) -> pd.DataFrame:
    """Una fila por día: la lectura nueva reemplaza la del mismo día."""
    x = normalizar(raw)
    hoy = ahora.strftime("%Y-%m-%d")
    x = x[x["fecha"] != hoy]
    fila = {"fecha": hoy, "hora": ahora.strftime("%H:%M"), "compra": f"{compra:.2f}" if compra else "",
            "venta": f"{venta:.2f}", "fuente": FUENTE, "origen": origen, "usuario": usuario,
            "actualizado_el": ahora.strftime("%Y-%m-%d %H:%M:%S")}
    return pd.concat([x, pd.DataFrame([fila], columns=COLS)], ignore_index=True).sort_values("fecha").reset_index(drop=True)


# ---------------------------------------------------------------------------
# La de ahora
# ---------------------------------------------------------------------------
def _resultado(venta: float | None, el: datetime | None, origen: str, ahora: datetime, error: str = "") -> dict[str, Any]:
    edad = (ahora - el).total_seconds() / 60 if el else None
    return {"venta": venta, "el": el, "origen": origen, "edad_min": edad, "error": error,
            "desactualizada": bool(venta) and (edad is None or edad > VIEJA),
            "texto": (f"US$ 1 = {pesos(venta)} · {FUENTE}" + (f" · {el:%d/%m/%Y %H:%M}" if el else "")
                      + (" · cargada a mano" if origen == MANO else "")) if venta else ""}


def actual(leer: Callable[[str], Any], guardar: Callable[[str, pd.DataFrame], Any] | None, *,
           ahora: datetime | None = None, bajar: Callable[[], dict[str, Any] | None] | None = None) -> dict[str, Any]:
    """Cotización para usar ya: la de memoria si tiene menos de 30 min; si no, se lee la página (y se guarda en la
    pestaña); si falla, la última que haya, marcada desactualizada."""
    if ahora is None:
        try:
            from vitae.core import fecha as fx

            ahora = fx.ahora().replace(tzinfo=None)
        except Exception:
            ahora = datetime.now()
    m = _MEMORIA.get("dato")
    if m and _MEMORIA.get("proxima") and ahora < _MEMORIA["proxima"]:
        return _resultado(m["venta"], m["el"], m["origen"], ahora, m.get("error", ""))
    try:
        raw = leer(TABLA)
    except Exception:
        raw = None
    u = ultima(raw if isinstance(raw, pd.DataFrame) else None)
    if u and u["el"] and (ahora - u["el"]) < timedelta(minutes=MINUTOS):
        _MEMORIA.update(dato=u, proxima=u["el"] + timedelta(minutes=MINUTOS))
        return _resultado(u["venta"], u["el"], u["origen"], ahora)
    leido = (bajar or descargar)()
    if leido:
        dato = {"venta": leido["venta"], "compra": leido["compra"], "origen": AUTO, "el": ahora}
        _MEMORIA.update(dato=dato, proxima=ahora + timedelta(minutes=MINUTOS))
        if guardar is not None:
            try:
                from vitae.core import permisos

                with permisos.sistema():
                    guardar(TABLA, anotar(raw, venta=leido["venta"], compra=leido["compra"], ahora=ahora))
            except Exception:
                pass
        return _resultado(dato["venta"], ahora, AUTO, ahora)
    error = "No se pudo leer la cotización de infodolar.com."
    if u:
        dato = dict(u, error=error)
        _MEMORIA.update(dato=dato, proxima=ahora + timedelta(minutes=REINTENTO))
        return _resultado(u["venta"], u["el"], u["origen"], ahora, error)
    _MEMORIA.update(dato={"venta": None, "el": None, "origen": "", "error": error},
                    proxima=ahora + timedelta(minutes=REINTENTO))
    return _resultado(None, None, "", ahora, error)


def cargar_a_mano(leer: Callable[[str], Any], guardar: Callable[[str, pd.DataFrame], Any], venta: float, *,
                  usuario: str, ahora: datetime | None = None) -> str:
    """Un administrador escribe la cotización (cuando la página no anda). → error o ''."""
    if not venta or venta < 100:
        return "Escribí la cotización de venta (pesos por dólar)."
    if ahora is None:
        try:
            from vitae.core import fecha as fx

            ahora = fx.ahora().replace(tzinfo=None)
        except Exception:
            ahora = datetime.now()
    try:
        raw = leer(TABLA)
    except Exception:
        raw = None
    guardar(TABLA, anotar(raw if isinstance(raw, pd.DataFrame) else None, venta=float(venta), origen=MANO,
                          usuario=usuario, ahora=ahora))
    _MEMORIA.update(dato={"venta": float(venta), "compra": 0.0, "origen": MANO, "el": ahora},
                    proxima=ahora + timedelta(minutes=MINUTOS))
    return ""


def olvidar() -> None:
    _MEMORIA.clear()


def pesos(v: float) -> str:
    s = f"{abs(float(v)):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if v < 0 else ''}$ {s}"
