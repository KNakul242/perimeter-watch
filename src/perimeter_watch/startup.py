"""Process startup: load site config; from phase 1, rebuild the database. No LLM call (D58)."""

import logging
from dataclasses import dataclass

from perimeter_watch import config, paths

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Runtime:
    allowlist: list[dict[str, str]]


def run() -> Runtime:
    paths.ARTIFACTS_DIR.mkdir(exist_ok=True)
    allowlist = config.load_allowlist()
    log.info("startup: allowlist=%d vehicles", len(allowlist))
    return Runtime(allowlist=allowlist)
