"""Which model bundle a session uses (Member D).

* New sessions use the *published* bundle named by ``models/published.json``
  (written only by the pipeline's validated publish step). Without that file
  the committed ``models/champion_v1`` bundle is used.
* A saved session pins B's version identifiers at creation. Resuming it looks
  up the bundle with exactly those identifiers, so publishing a new model never
  changes a game that is already in progress.

Inference is B's ChampionPredictor; nothing here encodes features or computes
probabilities.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from src.modeling.champion_predict import ChampionPredictor

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUNDLE = Path("champion_v1") / "bundle.json"
PINNED_KEYS = ("dataset", "features", "opening_model", "in_game_model")


class BundleNotFound(LookupError):
    """No bundle on disk matches a saved session's pinned model versions."""


def models_dir() -> Path:
    return Path(os.getenv("MODELS_DIR", ROOT / "models"))


def pointer_path() -> Path:
    return models_dir() / "published.json"


def published_bundle_path() -> Path:
    pointer = pointer_path()
    if pointer.is_file():
        data = json.loads(pointer.read_text(encoding="utf-8"))
        return models_dir() / data["bundle"]
    return models_dir() / DEFAULT_BUNDLE


def published_info() -> dict:
    """Pointer contents for display; describes the default when nothing was published."""
    pointer = pointer_path()
    if pointer.is_file():
        return json.loads(pointer.read_text(encoding="utf-8"))
    return {"bundle": str(DEFAULT_BUNDLE), "published_by": "committed default", "published_at": None}


_cache: dict[Path, tuple[float, ChampionPredictor]] = {}


def load_predictor(path: Path) -> ChampionPredictor:
    """Load once per file version; a replaced file is reloaded, an unchanged one is reused."""
    path = Path(path).resolve()
    mtime = path.stat().st_mtime
    hit = _cache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    predictor = ChampionPredictor(path)
    _cache[path] = (mtime, predictor)
    return predictor


def _candidates():
    published = published_bundle_path()
    if published.is_file():
        yield published
    for path in sorted(models_dir().rglob("bundle.json")):
        if "candidates" not in path.relative_to(models_dir()).parts and path != published:
            yield path


def bundle_for_versions(versions: dict) -> Path:
    """Find the bundle a saved session was created with."""
    wanted = {k: versions.get(k) for k in PINNED_KEYS}
    for path in _candidates():
        try:
            got = load_predictor(path).versions
        except (OSError, ValueError, KeyError):
            continue
        if {k: got.get(k) for k in PINNED_KEYS} == wanted:
            return path
    raise BundleNotFound(
        "This saved game used model " + str(wanted.get("in_game_model"))
        + ", which is not in models/. Restore that bundle directory to resume it.")


def write_pointer(bundle_path: Path, *, published_by: str, extra: dict | None = None) -> dict:
    """Atomically point new sessions at ``bundle_path`` (used by the pipeline)."""
    bundle_path = Path(bundle_path)
    record = {
        "bundle": str(bundle_path.relative_to(models_dir())),
        "versions": ChampionPredictor(bundle_path).versions,
        "published_at": datetime.now(timezone.utc).isoformat(),
        "published_by": published_by,
        **(extra or {}),
    }
    pointer = pointer_path()
    tmp = pointer.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(pointer)
    return record
