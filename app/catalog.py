"""Versioned champion metadata for display and pick validation (Member D).

IDs are Riot's numeric champion keys: the same integers A stores from match-v5
(participants[].championId) and B's encoder uses. Names come from Riot Data
Dragon; the catalog version is pinned into each session so a saved game always
shows the names it was played with.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG_DIR = ROOT / "assets" / "champions"
RED_TEAM_PATH = ROOT / "assets" / "red_team.json"
CURRENT_CATALOG = "ddragon-16.23.1"
TEAM_SIZE = 5


@dataclass(frozen=True)
class Catalog:
    version: str
    names: dict[int, str]

    def name(self, champion_id: int) -> str:
        return self.names.get(champion_id, f"Champion #{champion_id}")

    def options(self, exclude: tuple[int, ...] = ()) -> list[int]:
        """Champion IDs sorted by display name."""
        return sorted((i for i in self.names if i not in exclude), key=lambda i: self.names[i].lower())


class CatalogNotFound(LookupError):
    pass


@lru_cache(maxsize=8)
def load_catalog(version: str = CURRENT_CATALOG) -> Catalog:
    path = CATALOG_DIR / f"{version}.json"
    if not path.is_file():
        raise CatalogNotFound(f"Champion catalog {version} is not in assets/champions/")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["version"] != version:
        raise ValueError(f"Catalog file {path.name} declares version {data['version']}")
    names = {int(c["id"]): c["name"] for c in data["champions"]}
    if len(names) != len(data["champions"]):
        raise ValueError(f"Catalog {version} repeats a champion ID")
    return Catalog(version, names)


@lru_cache(maxsize=1)
def red_team() -> dict:
    """The predefined red composition: {'version', 'champion_catalog', 'champions': [{id, role}]}."""
    return json.loads(RED_TEAM_PATH.read_text(encoding="utf-8"))


def red_team_ids() -> list[int]:
    return [c["id"] for c in red_team()["champions"]]


def validate_blue_picks(picks, red_ids, catalog: Catalog) -> list[str]:
    """Return user-facing problems with a blue selection; empty means it can start.

    This is only the UI gate. C's create_initial_state and A's storage validate
    the same rules again when the game starts.
    """
    picks = list(picks or [])
    problems = []
    if len(picks) < TEAM_SIZE:
        problems.append(f"Pick {TEAM_SIZE - len(picks)} more champion{'s' if TEAM_SIZE - len(picks) != 1 else ''}.")
    elif len(picks) > TEAM_SIZE:
        problems.append(f"Pick exactly {TEAM_SIZE} champions.")
    dupes = sorted({p for p in picks if picks.count(p) > 1})
    if dupes:
        problems.append("Each champion can be picked once: " + ", ".join(catalog.name(d) for d in dupes) + ".")
    taken = [p for p in dict.fromkeys(picks) if p in set(red_ids)]
    if taken:
        problems.append("Already on Red: " + ", ".join(catalog.name(t) for t in taken) + ".")
    unknown = [p for p in dict.fromkeys(picks) if p not in catalog.names]
    if unknown:
        problems.append("Not in the champion catalog: " + ", ".join(map(str, unknown)) + ".")
    return problems
