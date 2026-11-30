"""Seguridad de la cuenta y respaldo de datos (sin depender de nada fuera de lo que ya usa Vitae).

- **Verificación en dos pasos** (TOTP, el estándar de Google Authenticator / Microsoft Authenticator): el
  secreto y los códigos de recuperación (con hash) van en la pestaña de usuarios, que la IA nunca lee.
- **Bloqueo por intentos fallidos** para todo el servidor (no sólo la pestaña del navegador): 5 intentos
  fallidos de un usuario en 15 minutos lo bloquean 15 minutos.
- **Registro de accesos** en la pestaña ``vitae_accesos`` (se agrega una fila; no se reescribe la pestaña).
- **Respaldo**: la planilla entera en Excel; a diario en una carpeta de Drive (``RESPALDO_CARPETA``, en una
  unidad compartida con la cuenta de servicio), guardando los últimos ``RESPALDO_DIAS``.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import secrets
import struct
import threading
import time
from datetime import datetime
from typing import Any
from urllib.parse import quote

EMISOR = "Vitae"
TABLA_ACCESOS = "vitae_accesos"
COLS_ACCESOS = ["fecha", "usuario", "resultado", "ip"]
INTENTOS_MAX = 5
VENTANA_SEG = 15 * 60
BLOQUEO_SEG = 15 * 60
PREFIJO_RESPALDO = "Vitae respaldo "
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# ---------------------------------------------------------------------------
# Verificación en dos pasos (TOTP, RFC 6238)
# ---------------------------------------------------------------------------
def nuevo_secreto() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _clave(secreto: str) -> bytes:
    s = secreto.strip().replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def codigo(secreto: str, momento: float | None = None, paso: int = 30) -> str:
    contador = int((time.time() if momento is None else momento) // paso)
    h = hmac.new(_clave(secreto), struct.pack(">Q", contador), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    n = (struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{n:06d}"


def verificar(secreto: str, ingresado: str, momento: float | None = None, ventana: int = 1) -> bool:
    c = "".join(ch for ch in str(ingresado or "") if ch.isdigit())
    if not secreto or len(c) != 6:
        return False
    t = time.time() if momento is None else momento
    return any(hmac.compare_digest(codigo(secreto, t + d * 30), c) for d in range(-ventana, ventana + 1))


def uri(usuario: str, secreto: str) -> str:
    return (f"otpauth://totp/{quote(EMISOR)}:{quote(usuario)}?secret={secreto}&issuer={quote(EMISOR)}"
            "&algorithm=SHA1&digits=6&period=30")


def qr_svg(texto: str, lado: int = 210) -> str:
    """Código QR en SVG (con reportlab, que ya está en la app)."""
    from reportlab.graphics import renderSVG
    from reportlab.graphics.barcode import qr
    from reportlab.graphics.shapes import Drawing

    w = qr.QrCodeWidget(texto)
    x0, y0, x1, y1 = w.getBounds()
    d = Drawing(lado, lado, transform=[lado / (x1 - x0), 0, 0, lado / (y1 - y0), 0, 0])
    d.add(w)
    return renderSVG.drawToString(d)


def secreto_agrupado(secreto: str) -> str:
    return " ".join(secreto[i:i + 4] for i in range(0, len(secreto), 4))


def _hash_codigo(c: str) -> str:
    return hashlib.sha256(("vitae-recuperacion:" + c.replace("-", "").strip().upper()).encode()).hexdigest()


def codigos_recuperacion(n: int = 8) -> tuple[list[str], str]:
    """Códigos de un solo uso por si se pierde el celular → (para mostrar una vez, hashes para guardar)."""
    alfabeto = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    codigos = ["".join(secrets.choice(alfabeto) for _ in range(4)) + "-" + "".join(secrets.choice(alfabeto) for _ in range(4))
               for _ in range(n)]
    return codigos, "|".join(_hash_codigo(c) for c in codigos)


def usar_recuperacion(hashes: str, ingresado: str) -> tuple[bool, str]:
    """→ (válido, hashes que quedan). Cada código sirve una sola vez."""
    lista = [h for h in str(hashes or "").split("|") if h]
    h = _hash_codigo(str(ingresado or ""))
    if h in lista:
        lista.remove(h)
        return True, "|".join(lista)
    return False, str(hashes or "")


def quedan_codigos(hashes: str) -> int:
    return len([h for h in str(hashes or "").split("|") if h])


# ---------------------------------------------------------------------------
# Bloqueo por intentos fallidos (compartido por todas las sesiones del servidor)
# ---------------------------------------------------------------------------
class Bloqueos:
    def __init__(self) -> None:
        self._fallos: dict[str, list[float]] = {}
        self._hasta: dict[str, float] = {}
        self._lock = threading.Lock()

    def bloqueado(self, usuario: str, ahora: float | None = None) -> int:
        """Segundos que faltan (0 = puede intentar)."""
        t = time.time() if ahora is None else ahora
        with self._lock:
            h = self._hasta.get(usuario.lower(), 0.0)
            return int(h - t) + 1 if h > t else 0

    def fallo(self, usuario: str, ahora: float | None = None) -> bool:
        """Anota un intento fallido; True si con éste queda bloqueado."""
        t = time.time() if ahora is None else ahora
        u = usuario.lower()
        with self._lock:
            lista = [x for x in self._fallos.get(u, []) if t - x < VENTANA_SEG] + [t]
            self._fallos[u] = lista
            if len(lista) >= INTENTOS_MAX:
                self._hasta[u] = t + BLOQUEO_SEG
                self._fallos[u] = []
                return True
            return False

    def ok(self, usuario: str) -> None:
        with self._lock:
            self._fallos.pop(usuario.lower(), None)
            self._hasta.pop(usuario.lower(), None)


# ---------------------------------------------------------------------------
# Registro de accesos
# ---------------------------------------------------------------------------
def registrar_acceso(usuario: str, resultado: str, ip: str = "") -> None:
    """Agrega una fila a vitae_accesos (sin reescribir la pestaña). Nunca frena el ingreso."""
    try:
        from vitae.core.database import get_or_create_worksheet

        ws = get_or_create_worksheet(TABLA_ACCESOS)
        fila = [datetime.now().strftime("%Y-%m-%d %H:%M:%S"), str(usuario or "")[:60], resultado, str(ip or "")[:60]]
        if not ws.row_values(1):
            ws.append_rows([COLS_ACCESOS, fila], value_input_option="RAW")
        else:
            ws.append_row(fila, value_input_option="RAW")
    except Exception as exc:  # pragma: no cover - sin conexión: no se registra, pero se entra igual
        print(f"[seguridad] no se pudo registrar el acceso: {type(exc).__name__}")


def resumen_accesos(df: Any, dias: int = 7, ahora: datetime | None = None) -> dict[str, Any]:
    import pandas as pd

    if df is None or getattr(df, "empty", True):
        return {"ingresos": 0, "fallidos": 0, "bloqueos": 0, "por_usuario": pd.DataFrame()}
    x = df.copy()
    x["_f"] = pd.to_datetime(x.get("fecha"), errors="coerce")
    desde = pd.Timestamp(ahora or datetime.now()) - pd.Timedelta(days=dias)
    x = x[x["_f"] >= desde]
    r = x.get("resultado", pd.Series(dtype=str)).astype(str)
    fall = x[r.str.startswith(("Clave", "Usuario", "Código"))]
    return {"ingresos": int((r == "Ingreso").sum()), "fallidos": int(len(fall)), "bloqueos": int((r == "Bloqueado").sum()),
            "por_usuario": fall.groupby("usuario").size().sort_values(ascending=False).rename("Intentos fallidos")
            .reset_index().rename(columns={"usuario": "Usuario"})}


# ---------------------------------------------------------------------------
# Respaldo
# ---------------------------------------------------------------------------
def exportar_planilla() -> bytes:
    """La planilla entera en Excel: primero la exportación de Drive (una sola llamada); si la planilla es muy
    grande para eso, pestaña por pestaña."""
    from vitae.core import drive
    from vitae.core.database import SHEET_ID, get_spreadsheet

    try:
        return drive.exportar(SHEET_ID, XLSX)
    except Exception:
        pass
    from openpyxl import Workbook

    wb = Workbook(write_only=True)
    sh = get_spreadsheet()
    for ws in sh.worksheets():
        hoja = wb.create_sheet(title=ws.title[:31])
        for fila in ws.get_all_values():
            hoja.append(fila)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def nombre_respaldo(dia: datetime) -> str:
    return f"{PREFIJO_RESPALDO}{dia:%Y-%m-%d}.xlsx"


def respaldo_diario(carpeta: str, dias: int = 30, hoy: datetime | None = None) -> str:
    """Sube el respaldo de hoy si todavía no está y borra los de más de ``dias``. → lo que hizo."""
    from vitae.core import drive

    hoy = hoy or datetime.now()
    nombre = nombre_respaldo(hoy)
    archivos = drive.listar(carpeta, PREFIJO_RESPALDO)
    hecho = ""
    if not any(a.get("name") == nombre for a in archivos):
        drive.subir(nombre, exportar_planilla(), carpeta, XLSX)
        hecho = f"subido {nombre}"
    viejos = sorted((a for a in archivos if a.get("name", "").startswith(PREFIJO_RESPALDO)), key=lambda a: a["name"])
    limite = nombre_respaldo(datetime.fromtimestamp(hoy.timestamp() - dias * 86400))
    for a in viejos:
        if a["name"] < limite:
            drive.borrar(a["id"])
    return hecho


_respaldo_lock = threading.Lock()
_respaldo_dia: dict[str, str] = {}


def respaldo_en_segundo_plano(carpeta: str, dias: int = 30) -> bool:
    """Lanza el respaldo del día una sola vez por servidor (en otro hilo: no demora la pantalla)."""
    if not carpeta:
        return False
    hoy = datetime.now().strftime("%Y-%m-%d")
    with _respaldo_lock:
        if _respaldo_dia.get(carpeta) == hoy:
            return False
        _respaldo_dia[carpeta] = hoy

    def _correr() -> None:
        try:
            r = respaldo_diario(carpeta, dias)
            print(f"[respaldo] {r or 'ya estaba el de hoy'}")
        except Exception as exc:  # pragma: no cover
            print(f"[respaldo] falló: {type(exc).__name__}: {exc}")
            with _respaldo_lock:
                _respaldo_dia.pop(carpeta, None)  # se reintenta en otro ingreso

    threading.Thread(target=_correr, daemon=True, name="vitae-respaldo").start()
    return True


BLOQUEOS = Bloqueos()
