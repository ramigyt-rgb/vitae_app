"""Archivos (PDF, escaneos, imágenes) guardados dentro de una planilla de Google.

Sin Google Workspace la cuenta de servicio no puede guardar archivos en Drive, así que cada archivo se guarda
comprimido y en base64, partido en celdas de una pestaña de datos (una fila por parte: ``archivo_id``,
``parte``, ``datos``). El índice (nombre, tipo, tamaño, filas) va en otra pestaña y lo maneja quien lo usa.

- Las filas se escriben siempre al final (se cuenta la columna A); al borrar se vacía sólo la columna de datos,
  así nunca quedan filas en blanco en el medio y las posiciones guardadas no se corren.
- Tamaño máximo por archivo: ``MAXIMO`` (8 MB).
"""
from __future__ import annotations

import base64
import hashlib
import re
import zlib
from typing import Any

PARTE = 45_000  # Google Sheets acepta hasta 50.000 caracteres por celda
MAXIMO = 8 * 1024 * 1024
ENCABEZADO = ["archivo_id", "parte", "datos"]


class ErrorArchivo(Exception):
    pass


def empaquetar(contenido: bytes) -> tuple[list[str], bool]:
    """→ (partes en texto, comprimido)."""
    if not contenido:
        raise ErrorArchivo("El archivo está vacío.")
    if len(contenido) > MAXIMO:
        raise ErrorArchivo(f"El archivo pesa {len(contenido) / 1024 / 1024:.1f} MB; el máximo es "
                           f"{MAXIMO // 1024 // 1024} MB. Escanealo con menos resolución o en blanco y negro.")
    z = zlib.compress(contenido, 6)
    comprimido = len(z) < len(contenido) * 0.95
    texto = base64.b64encode(z if comprimido else contenido).decode()
    return [texto[i:i + PARTE] for i in range(0, len(texto), PARTE)], comprimido


def desempaquetar(partes: list[str], comprimido: bool) -> bytes:
    datos = base64.b64decode("".join(partes))
    return zlib.decompress(datos) if comprimido else datos


def huella(contenido: bytes) -> str:
    return hashlib.sha256(contenido).hexdigest()[:16]


def mime_de(nombre: str) -> str:
    n = nombre.lower()
    for ext, m in ((".pdf", "application/pdf"), (".png", "image/png"), (".jpg", "image/jpeg"),
                   (".jpeg", "image/jpeg"), (".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                   (".xls", "application/vnd.ms-excel"), (".csv", "text/csv")):
        if n.endswith(ext):
            return m
    return "application/octet-stream"


def _asegurar_encabezado(ws: Any) -> int:
    """Filas ocupadas (con el encabezado)."""
    col = ws.col_values(1)
    if not col:
        if int(getattr(ws, "col_count", 3) or 3) > len(ENCABEZADO):
            try:  # las planillas tienen un límite de celdas: la pestaña de datos usa sólo 3 columnas
                ws.resize(cols=len(ENCABEZADO))
            except Exception:
                pass
        ws.update([ENCABEZADO], "A1", value_input_option="RAW")
        return 1
    return len(col)


def guardar(ws: Any, archivo_id: str, contenido: bytes) -> dict[str, Any]:
    """Escribe las partes al final de la pestaña. → {desde, hasta, partes, comprimido, tamano, huella}."""
    partes, comprimido = empaquetar(contenido)
    usadas = _asegurar_encabezado(ws)
    desde, hasta = usadas + 1, usadas + len(partes)
    faltan = hasta - int(getattr(ws, "row_count", hasta) or hasta)
    if faltan > 0:
        ws.add_rows(faltan + 50)
    ws.update([[archivo_id, str(i + 1), p] for i, p in enumerate(partes)], f"A{desde}:C{hasta}",
              value_input_option="RAW")
    return {"desde": desde, "hasta": hasta, "partes": len(partes), "comprimido": comprimido,
            "tamano": len(contenido), "huella": huella(contenido)}


def leer(ws: Any, archivo_id: str, desde: int, hasta: int, comprimido: bool) -> bytes:
    filas = ws.get(f"A{int(desde)}:C{int(hasta)}")
    if not filas or any((f[0] if f else "") != archivo_id for f in filas):
        raise ErrorArchivo("El archivo no está donde debería (¿se borraron filas de la pestaña a mano?).")
    partes = [f[2] if len(f) > 2 else "" for f in sorted(filas, key=lambda f: int(f[1] or 0))]
    if any(not p for p in partes):
        raise ErrorArchivo("El archivo fue borrado.")
    return desempaquetar(partes, comprimido)


def borrar(ws: Any, desde: int, hasta: int) -> None:
    """Vacía los datos (deja id y parte para que no queden filas en blanco)."""
    ws.batch_clear([f"C{int(desde)}:C{int(hasta)}"])


def nombre_seguro(nombre: str) -> str:
    n = re.sub(r"[^\w.\- ()áéíóúñÁÉÍÓÚÑ]+", "_", str(nombre or "archivo")).strip() or "archivo"
    return n[:120]
