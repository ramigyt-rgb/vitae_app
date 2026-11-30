"""Subir archivos a una carpeta de Google Drive con la cuenta de servicio de Vitae.

La carpeta tiene que estar compartida con la cuenta de servicio (como Editor). Importante: Google no deja que
una cuenta de servicio sea dueña de archivos en «Mi unidad» de una persona (no tiene espacio propio); por eso
la carpeta tiene que estar en una **unidad compartida** de Google Workspace. Si no, Drive contesta
«storageQuotaExceeded» y se avisa en pantalla.
"""
from __future__ import annotations

import json
from typing import Any

SUBIR = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&supportsAllDrives=true&fields=id,webViewLink"


class ErrorDrive(Exception):
    pass


def _credenciales() -> Any:
    from vitae.core.database import get_gs_client

    cliente = get_gs_client()
    auth = getattr(getattr(cliente, "http_client", None), "auth", None) or getattr(cliente, "auth", None)
    if auth is None:
        raise ErrorDrive("No encontré las credenciales de Google.")
    return auth


def subir(nombre: str, contenido: bytes, carpeta_id: str, mime: str = "application/pdf") -> str:
    """Sube el archivo y devuelve el link para verlo."""
    if not carpeta_id:
        raise ErrorDrive("Falta la carpeta de Drive (secreto CRIO_DRIVE_CARPETA).")
    from google.auth.transport.requests import AuthorizedSession

    sesion = AuthorizedSession(_credenciales())
    limite = "vitae_archivo_limite"
    meta = json.dumps({"name": nombre, "parents": [carpeta_id]})
    cuerpo = (f"--{limite}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{meta}\r\n"
              f"--{limite}\r\nContent-Type: {mime}\r\n\r\n").encode() + contenido + f"\r\n--{limite}--".encode()
    r = sesion.post(SUBIR, data=cuerpo, headers={"Content-Type": f"multipart/related; boundary={limite}"}, timeout=60)
    if r.status_code >= 300:
        texto = r.text[:300]
        if "storageQuotaExceeded" in texto:
            raise ErrorDrive("Drive no deja guardar en esa carpeta: tiene que estar en una unidad compartida "
                             "(Google Workspace) y compartida con la cuenta de servicio.")
        if r.status_code == 404:
            raise ErrorDrive("No encuentro la carpeta: revisá que esté compartida con la cuenta de servicio.")
        raise ErrorDrive(f"Drive contestó {r.status_code}.")
    datos = r.json()
    return datos.get("webViewLink") or f"https://drive.google.com/file/d/{datos.get('id', '')}/view"
