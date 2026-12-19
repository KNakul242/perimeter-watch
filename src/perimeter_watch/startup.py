"""Process startup: rebuild the database from input/ + extraction cache. No LLM call (D58)."""

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path

from perimeter_watch import config, ingest, paths, rebuild, store

log = logging.getLogger(__name__)


PACKAGE_DIR = Path(__file__).resolve().parent
# Everything a rebuild depends on: code (incl. prompts), extraction cache, input streams.
BUILD_INPUTS = [PACKAGE_DIR, paths.EXTRACTION_CACHE, paths.INPUT_DIR]


def build_id(inputs: list[Path] | None = None) -> str:
    """Hash of the code and data a rebuild depends on. The dashboard keys its cached database
    on this, so a deploy that changes any of them rebuilds instead of serving a stale one."""
    h = hashlib.sha256()
    for root in inputs or BUILD_INPUTS:
        files = sorted(root.rglob("*")) if root.is_dir() else [root]
        for f in files:
            if f.is_file() and "__pycache__" not in f.parts:
                h.update(str(f.relative_to(root.parent)).encode())
                h.update(f.read_bytes())
    return h.hexdigest()[:16]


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
