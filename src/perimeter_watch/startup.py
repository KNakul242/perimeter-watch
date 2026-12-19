"""Process startup: rebuild the database from input/ + extraction cache. No LLM call (D58)."""

import logging
from dataclasses import dataclass
from pathlib import Path

from perimeter_watch import config, ingest, paths, rebuild, store

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Runtime:
    allowlist: list[dict[str, str]]
    db_path: Path
    counts: dict[str, int]


def run() -> Runtime:
    """Build a fresh database. Sources are append-only, so the old file is replaced."""
    paths.ARTIFACTS_DIR.mkdir(exist_ok=True)
    allowlist = config.load_allowlist()
    db_path = paths.DB_PATH
    tmp = db_path.with_suffix(".building")
    tmp.unlink(missing_ok=True)
    conn = store.connect(tmp)
    try:
        store.init_schema(conn)
        counts = ingest.ingest(conn, paths.FRAMES, paths.TELEMETRY)
        counts |= rebuild.rebuild(
            conn, paths.EXTRACTION_CACHE, config.EXTRACTION_MODEL, config.PROMPT_VERSION
        )
    finally:
        conn.close()
    tmp.replace(db_path)  # atomic: a reader never sees a half-built file
    log.info("startup: db=%s %s", db_path, counts)
    return Runtime(allowlist=allowlist, db_path=db_path, counts=counts)
