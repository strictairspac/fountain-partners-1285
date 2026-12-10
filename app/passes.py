"""乘车证（pass）发放与名额台账的兼容模块，主实现见 :mod:`app.gate`。"""

from app.gate import *  # noqa: F401,F403
from app.gate import (  # noqa: F401
    issue_pass,
    open_trip,
    pass_count,
    run_trip,
    trip_manifest,
    verify_page,
)

__all__ = [name for name in dir() if not name.startswith("_")]
