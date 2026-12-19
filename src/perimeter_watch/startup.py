"""Process startup: rebuild the database from input/ + extraction cache. No LLM call (D58)."""

import hashlib
import logging
import os
import tempfile
import threading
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


_BUILD_LOCK = threading.Lock()


def scenario_build_id(scenario: "paths.Scenario") -> str:
    return build_id([PACKAGE_DIR, scenario.extraction_cache, scenario.input_dir])


def run(scenario: "paths.Scenario | None" = None) -> Runtime:
    """Build a fresh database for a scenario (default: the text patrol, exactly as before) and
    swap it in atomically. Safe under concurrency (I-015)."""
    sc = scenario or paths.default_scenario()
    sc.db_path.parent.mkdir(parents=True, exist_ok=True)
    allowlist = config.load_allowlist(sc.allowlist)
    db_path = sc.db_path
    with _BUILD_LOCK:
        fd, name = tempfile.mkstemp(prefix=db_path.stem + ".", suffix=".building",
                                    dir=db_path.parent)  # fmt: skip
        os.close(fd)
        tmp = Path(name)
        try:
            conn = store.connect(tmp)
            try:
                store.init_schema(conn)
                counts = ingest.ingest(conn, sc.frames, sc.telemetry)
                counts |= rebuild.rebuild(conn, sc.extraction_cache, config.EXTRACTION_MODEL,
                                          config.PROMPT_VERSION, allowlist=allowlist)  # fmt: skip
            finally:
                conn.close()
            tmp.replace(db_path)  # atomic: a reader never sees a half-built file
        finally:
            tmp.unlink(missing_ok=True)  # only if the build failed before the swap
    log.info("startup: scenario=%s db=%s %s", sc.name, db_path, counts)
    return Runtime(allowlist=allowlist, db_path=db_path, counts=counts)
