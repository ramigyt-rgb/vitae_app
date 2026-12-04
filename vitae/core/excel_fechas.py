"""Fechas de un Excel leídas como se ven en la planilla (Ramiro, 4/12/2026).

Al tipear «dic-25» en Google Sheets, la hoja lo guarda como el 25 de diciembre del año en curso y lo muestra con
formato mes-día («dic-25»). Leído como fecha, quedaba diciembre del año en que se tipeó (2026), no diciembre 2025.
Una fecha cuyo formato muestra mes y día pero no el año se lee como el texto que se ve.
"""
from __future__ import annotations

import io
import re
from datetime import date, datetime
from typing import Any

MES_CORTO = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def como_se_ve(v: Any, formato: Any) -> Any:
    """«mmm-dd» → «dic-25» (texto, como se ve); cualquier otro valor o formato queda igual."""
    if not isinstance(v, (datetime, date)):
        return v
    f = re.sub(r'\[[^\]]*\]|"[^"]*"|\\.', "", str(formato or "")).lower()
    if "y" in f or "a" in f.replace("am/pm", "") or "d" not in f or "m" not in f or f.find("m") > f.find("d"):
        return v
    return f"{MES_CORTO[v.month - 1]}-{v.day:02d}"


def fechas_mes_dia(contenido: bytes) -> dict[str, dict[tuple[int, int], tuple[datetime, str]]]:
    """Por hoja: (fila, columna) 1-based → (fecha guardada, texto que se ve) de las celdas «mmm-dd»."""
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(contenido), data_only=True)
    out: dict[str, dict[tuple[int, int], tuple[datetime, str]]] = {}
    for ws in wb.worksheets:
        celdas = {}
        for fila in ws.iter_rows():
            for c in fila:
                if isinstance(c.value, (datetime, date)):
                    t = como_se_ve(c.value, c.number_format)
                    if isinstance(t, str):
                        celdas[(c.row, c.column)] = (c.value, t)
        if celdas:
            out[ws.title] = celdas
    return out


def aplicar(matriz: Any, celdas: dict[tuple[int, int], tuple[datetime, str]]) -> Any:
    """Pone el texto que se ve en la matriz de pandas (header=None). Si la posición no coincide (pandas recortó
    filas o columnas vacías), busca la misma fecha en la matriz."""
    import pandas as pd

    m = matriz.copy()
    alto, ancho = m.shape
    for (r, c), (v, t) in celdas.items():
        ts = pd.Timestamp(v)
        try:
            actual = m.iat[r - 1, c - 1] if r - 1 < alto and c - 1 < ancho else None
            if isinstance(actual, (datetime, date)) and pd.Timestamp(actual) == ts:
                m.iat[r - 1, c - 1] = t
                continue
        except Exception:
            pass
        mask = m.map(lambda x: isinstance(x, (datetime, date)) and pd.Timestamp(x) == ts)
        m = m.mask(mask, t)
    return m
