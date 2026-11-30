"""Componentes visuales compartidos por todos los módulos."""
from __future__ import annotations

import html
import re
from typing import Any

import streamlit as st

from vitae.core.navegacion import EMPRESAS, grupo_de

_ICONO = re.compile(r":material/[a-z0-9_]+:\s*")


def sin_icono(texto: Any) -> str:
    """Quita los ':material/…:' de un texto (los desplegables no los muestran)."""
    return _ICONO.sub("", str(texto))


def encabezado_modulo(module_name: str, cfg: dict[str, Any] | None = None, descripcion: str | None = None) -> None:
    """Encabezado igual para todas las pantallas:

        GRUPO · EMPRESA
        Título del módulo
        Descripción breve
    """
    cfg = cfg or {}
    empresa = str(cfg.get("empresa", "") or "").strip().upper()
    partes = [p for p in (grupo_de(module_name), EMPRESAS.get(empresa, empresa) if empresa else None) if p]
    kicker = " · ".join(partes)
    # La «descripcion» de MODULES es para la IA (cómo leer la planilla): nunca se muestra en pantalla.
    texto = descripcion or ""
    st.markdown(
        f"""
        <div class="vitae-page-head">
          {f'<div class="vitae-page-kicker">{html.escape(kicker)}</div>' if kicker else ''}
          <div class="vitae-page-title">{html.escape(module_name)}</div>
          {f'<div class="vitae-page-sub">{html.escape(texto)}</div>' if texto else ''}
        </div>
        """,
        unsafe_allow_html=True,
    )


def tarjetas_kpi(tarjetas: list[tuple[str, str, str, str]]) -> None:
    """Fila de indicadores: (título, valor, aclaración, color del punto).

    Mismo estilo que Facturación; en el celular se acomodan de a dos.
    """
    columnas = st.columns(len(tarjetas))
    for col, (titulo, valor, pie, color) in zip(columnas, tarjetas):
        with col:
            st.markdown(
                f'<div class="vitae-kpi"><div class="vitae-kpi-label">'
                f'<span class="vitae-kpi-dot" style="background:{html.escape(color)}"></span>{html.escape(titulo)}</div>'
                f'<div class="vitae-kpi-value">{html.escape(valor)}</div>'
                f'<div class="vitae-kpi-foot">{html.escape(pie)}</div></div>',
                unsafe_allow_html=True,
            )


def logo_data_uri() -> str | None:
    """Logo como data URI (incrustado en la página).

    Evita depender del servidor de imágenes temporales de Streamlit: en algunos
    celulares esas imágenes no cargaban y aparecía un «?» con un «0».
    """
    global _LOGO_CACHE
    if _LOGO_CACHE is None:
        try:
            import base64

            from vitae.core.config import LOGO_PATH

            _LOGO_CACHE = "data:image/png;base64," + base64.b64encode(LOGO_PATH.read_bytes()).decode("ascii")
        except Exception:
            _LOGO_CACHE = ""
    return _LOGO_CACHE or None


_LOGO_CACHE: str | None = None
