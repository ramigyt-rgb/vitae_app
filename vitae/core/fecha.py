"""Fecha y hora de Argentina para toda la app.

El servidor (Streamlit Cloud) corre en hora UTC: sin esto, de 21 a 24 h la app ya creía que era el día
siguiente. ``instalar()`` se llama al arrancar ``app.py`` y pone la zona horaria del proceso en Argentina,
así ``datetime.now()``, ``date.today()`` y ``pd.Timestamp.today()`` dan la hora de acá en todos los módulos.
``ahora()`` y ``hoy()`` lo hacen explícito (sin depender de la zona del proceso).
"""
from __future__ import annotations

import calendar
import os
import time
from datetime import date, datetime

ZONA = "America/Argentina/Buenos_Aires"


def instalar() -> None:
    os.environ["TZ"] = ZONA
    try:
        time.tzset()
    except AttributeError:  # pragma: no cover - Windows
        pass


def ahora() -> datetime:
    """Fecha y hora de Argentina (sin zona, para guardar y mostrar)."""
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo(ZONA)).replace(tzinfo=None)
    except Exception:  # pragma: no cover - sin base de zonas horarias
        from datetime import timedelta, timezone

        return datetime.now(timezone(timedelta(hours=-3))).replace(tzinfo=None)


def hoy() -> date:
    return ahora().date()


def sello() -> str:
    """«AAAA-MM-DD HH:MM:SS» en hora argentina."""
    return ahora().strftime("%Y-%m-%d %H:%M:%S")


def fin_de_mes(d: date) -> date:
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def es_fin_de_mes(d: date | None = None) -> bool:
    d = d or hoy()
    return d == fin_de_mes(d)
