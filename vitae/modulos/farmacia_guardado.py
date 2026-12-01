"""Cómo guarda Farmacia: el stock con sus lotes y el historial de cambios (quién, cuándo, antes y después).

Lo usa ``vistas`` como callbacks de ``render_farmacia_pro``. Cada guardado:
- Stock: los lotes acompañan el total (``farmacia_lotes.al_guardar_stock``); se guarda el stock y, si cambiaron, los
  lotes.
- Se anota en ``farmacia_auditoria`` cada alta, baja o campo cambiado del stock, los movimientos y los lotes.
"""
from __future__ import annotations

from typing import Any, Callable

import pandas as pd

from vitae.core import auditoria
from vitae.modulos import farmacia_lotes as fl

HISTORIAL = "farmacia_auditoria"
NOMBRES = {"farmacia": "Stock", "farmacia_movimientos": "Movimientos", "farmacia_lotes": "Lotes"}
_IGNORAR_STOCK = ("ultima_actualizacion",)
_IGNORAR_LOTES = ("actualizado_por", "actualizado_el")


def _nombre_lote(nombres: dict[str, str]) -> Callable[[dict[str, Any]], str]:
    def f(r: dict[str, Any]) -> str:
        art = nombres.get(str(r.get("id_articulo", "")), str(r.get("id_articulo", "")))
        sec = "Quirófano" if r.get("sector") == "quirofano" else "Farmacia"
        return f"{art} · {sec} · lote {r.get('lote') or 's/lote'}"
    return f


def _nombres(*dfs: pd.DataFrame | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for d in dfs:
        if isinstance(d, pd.DataFrame) and {"id_articulo", "articulo"} <= set(d.columns):
            out.update(dict(zip(d["id_articulo"].astype(str), d["articulo"].astype(str))))
    return out


def filas_stock(antes: pd.DataFrame | None, despues: pd.DataFrame, usuario: str, ahora: str = "") -> list[dict]:
    return auditoria.diferencias(antes, despues, pestana="farmacia", usuario=usuario, clave="id_articulo",
                                 registro="articulo", ignorar=_IGNORAR_STOCK, ahora=ahora)


def filas_movimientos(antes: pd.DataFrame | None, despues: pd.DataFrame, usuario: str, ahora: str = "") -> list[dict]:
    return auditoria.diferencias(antes, despues, pestana="farmacia_movimientos", usuario=usuario,
                                 clave="id_movimiento", registro=lambda r: f"{r.get('tipo', '')} · {r.get('articulo', '')}",
                                 ahora=ahora)


def filas_lotes(antes: pd.DataFrame | None, despues: pd.DataFrame, usuario: str, nombres: dict[str, str],
                ahora: str = "") -> list[dict]:
    return auditoria.diferencias(fl.normalizar(antes) if antes is not None else None, fl.normalizar(despues),
                                 pestana="farmacia_lotes", usuario=usuario, clave="id",
                                 registro=_nombre_lote(nombres), ignorar=_IGNORAR_LOTES, ahora=ahora)


def guardar_stock(nuevo: pd.DataFrame, *, leer: Callable[[str], pd.DataFrame], escribir: Callable[[str, pd.DataFrame], Any],
                  usuario: str, anotar: Callable[[str, list], Any] = auditoria.anotar,
                  sistema: Callable[[], Any] | None = None) -> pd.DataFrame:
    """Guarda el stock (con los lotes acompañando) y anota los cambios. → el stock guardado."""
    antes = _leer(leer, "farmacia")
    lotes = _leer(leer, fl.TABLA)
    stock2, lotes2 = fl.al_guardar_stock(antes, nuevo, lotes, usuario=usuario)
    escribir("farmacia", stock2)
    filas = filas_stock(antes, stock2, usuario)
    if not fl.iguales(lotes, lotes2):
        _como_sistema(sistema, lambda: escribir(fl.TABLA, lotes2))
        filas += filas_lotes(lotes, lotes2, usuario, _nombres(antes, stock2))
    anotar(HISTORIAL, filas)
    return stock2


def guardar_movimientos(nuevo: pd.DataFrame, *, leer: Callable[[str], pd.DataFrame],
                        escribir: Callable[[str, pd.DataFrame], Any], usuario: str,
                        anotar: Callable[[str, list], Any] = auditoria.anotar) -> None:
    antes = _leer(leer, "farmacia_movimientos")
    escribir("farmacia_movimientos", nuevo)
    anotar(HISTORIAL, filas_movimientos(antes, nuevo, usuario))


def guardar_lotes(nuevo: pd.DataFrame, *, leer: Callable[[str], pd.DataFrame],
                  escribir: Callable[[str, pd.DataFrame], Any], usuario: str,
                  anotar: Callable[[str, list], Any] = auditoria.anotar) -> None:
    antes = _leer(leer, fl.TABLA)
    nuevo = fl.normalizar(nuevo)
    escribir(fl.TABLA, nuevo)
    anotar(HISTORIAL, filas_lotes(antes, nuevo, usuario, _nombres(_leer(leer, "farmacia"))))


def _leer(leer: Callable[[str], pd.DataFrame], tabla: str) -> pd.DataFrame | None:
    try:
        d = leer(tabla)
        return d if isinstance(d, pd.DataFrame) else None
    except Exception:
        return None


def _como_sistema(sistema: Callable[[], Any] | None, f: Callable[[], Any]) -> Any:
    if sistema is None:
        return f()
    with sistema():
        return f()
