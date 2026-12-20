"""Nom des files League (bouton « Jouer » : message d'étape au Pi)."""

from __future__ import annotations

from lcu import LcuClient

_queue_names: dict[int, str] = {}


def queue_name(lcu: LcuClient, queue_id: int) -> str:
    """Nom localisé de la file (« ARAM : Chaos »…), mis en cache."""
    if queue_id not in _queue_names:
        info = lcu.get_json(f"/lol-game-queues/v1/queues/{queue_id}") or {}
        name = info.get("description") or info.get("shortName") or ""
        if not name:
            return f"File {queue_id}"     # pas de cache : on réessaiera
        _queue_names[queue_id] = name
    return _queue_names[queue_id]
