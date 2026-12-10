"""门岗变更页兼容模块：变更页本体在 :mod:`app.deltas`，整册/名额在 :mod:`app.gate`。"""

from app.deltas import changes_page  # noqa: F401
from app.gate import (  # noqa: F401
    roster_page,
    roster_snapshot,
    open_trip,
    issue_pass,
    verify_page,
    run_check,
    trip_manifest,
)

__all__ = [
    "changes_page", "roster_page", "roster_snapshot", "open_trip",
    "issue_pass", "verify_page", "run_check", "trip_manifest",
]
