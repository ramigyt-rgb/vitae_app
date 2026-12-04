"""Sesión que sobrevive a recargar la página (Ramiro, 4/12/2026).

Streamlit guarda el ingreso en la memoria de la pestaña: recargar, cerrar la pestaña o volver al celular después de
bloquearlo arrancaba una sesión nueva y pedía entrar otra vez. Ahora, después de ingresar (con el segundo paso si
lo tiene), el navegador guarda una cookie firmada que dura los minutos de la sesión desde el último uso. Con esa
cookie la app retoma el ingreso sin pedir la contraseña.

- La firma usa una clave del servidor (``SESION_CLAVE`` en Secrets o, si no está, derivada de la cuenta de servicio):
  no se puede fabricar ni cambiar de usuario.
- Incluye una huella de la contraseña: si se cambia la contraseña, las sesiones guardadas dejan de valer.
- Vence sola: la cookie y la firma tienen la hora de vencimiento (se renueva mientras se usa la app).
- «Salir» y el cierre por inactividad la borran.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

COOKIE = "vitae_sesion"


def _clave() -> bytes:
    try:
        from vitae.core.config import _secret

        propia = _secret("SESION_CLAVE", "")
        if propia:
            return hashlib.sha256(("vitae-sesion|" + propia).encode("utf-8")).digest()
        import streamlit as st

        cuenta = str(st.secrets.get("GOOGLE_SERVICE_ACCOUNT_JSON", "") or "")
        if cuenta:
            return hashlib.sha256(("vitae-sesion|" + cuenta).encode("utf-8")).digest()
    except Exception:
        pass
    return b""


def huella(password_hash: Any, password_salt: Any) -> str:
    return hashlib.sha256(f"{password_hash}|{password_salt}".encode("utf-8")).hexdigest()[:16]


def _firma(clave: bytes, usuario: str, vence: int, hue: str) -> str:
    return hmac.new(clave, f"{usuario}|{vence}|{hue}".encode("utf-8"), hashlib.sha256).hexdigest()[:40]


def emitir(usuario: str, hue: str, minutos: int, ahora: float | None = None, clave: bytes | None = None) -> str:
    """Token «datos.firma» que vale ``minutos`` desde ahora (vacío si no hay clave)."""
    clave = _clave() if clave is None else clave
    if not clave or not usuario:
        return ""
    vence = int((ahora if ahora is not None else time.time()) + minutos * 60)
    datos = base64.urlsafe_b64encode(f"{usuario}|{vence}".encode("utf-8")).decode("ascii").rstrip("=")
    return f"{datos}.{_firma(clave, usuario, vence, hue)}"


def usuario_de(token: str) -> str:
    """El usuario que dice el token (sin verificar): para buscar su huella."""
    try:
        datos = str(token or "").split(".", 1)[0]
        return base64.urlsafe_b64decode(datos + "=" * (-len(datos) % 4)).decode("utf-8").rsplit("|", 1)[0]
    except Exception:
        return ""


def valido(token: str, hue: str, ahora: float | None = None, clave: bytes | None = None) -> bool:
    clave = _clave() if clave is None else clave
    try:
        datos, firma = str(token or "").split(".", 1)
        usuario, vence_t = base64.urlsafe_b64decode(datos + "=" * (-len(datos) % 4)).decode("utf-8").rsplit("|", 1)
        vence = int(vence_t)
    except Exception:
        return False
    if not clave or not usuario:
        return False
    if (ahora if ahora is not None else time.time()) >= vence:
        return False
    return hmac.compare_digest(firma, _firma(clave, usuario, vence, hue))


def leer() -> str:
    """La cookie que mandó el navegador al abrir la sesión."""
    try:
        import streamlit as st

        return str(st.context.cookies.get(COOKIE, "") or "")
    except Exception:
        return ""


def html_poner(token: str, minutos: int) -> str:
    """Página mínima que guarda la cookie en la app (el iframe de components.html es del mismo origen)."""
    return _html(f"{COOKIE}={token}; Max-Age={int(minutos * 60)}; Path=/; SameSite=Lax")


def html_borrar() -> str:
    return _html(f"{COOKIE}=; Max-Age=0; Path=/; SameSite=Lax")


def _html(cookie: str) -> str:
    return ("<script>(function(){try{var w=window.parent||window;var c=" + json.dumps(cookie)
            + ";if(w.location.protocol==='https:'){c+='; Secure';}w.document.cookie=c;}catch(e){}})();</script>")
