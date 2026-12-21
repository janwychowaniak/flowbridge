"""Picks the destination of an event (section 6 of the spec)."""

from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from flowbridge.config import Route
from flowbridge.events import Event, FieldNote, Json, Missing, read_field


@dataclass(frozen=True, slots=True)
class Destination:
    """Where an event goes. Log entries name it by route, key and host, not by URL (LOG-5)."""

    route: int
    key: str
    url: str

    @property
    def host(self) -> str:
        return urlsplit(self.url).hostname or ""


def find_destination(
    routes: Sequence[Route], event: Event
) -> tuple[Destination | None, list[FieldNote]]:
    """Returns the first route's destination that fits, with a note for every unusable field."""
    notes: list[FieldNote] = []
    for index, route in enumerate(routes):
        value = read_field(event, route.field)
        if isinstance(value, Missing):
            notes.append(FieldNote(route.field, "missing"))
            continue
        key = _mapping_key(value)
        if key is None:
            notes.append(FieldNote(route.field, "type_mismatch", value))
        elif key in route.mappings:
            return Destination(index, key, route.mappings[key]), notes
    return None, notes


def _mapping_key(value: Json) -> str | None:
    """The text to look up: text itself and the decimal form of an integer (RTE-2)."""
    if isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None
