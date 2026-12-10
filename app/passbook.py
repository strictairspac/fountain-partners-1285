"""车证本（pass book / 车次乘车证台账）兼容模块，主实现见 :mod:`app.gate`。"""

from app.gate import *  # noqa: F401,F403
from app.gate import issue_pass, open_trip, trip_manifest, verify_page  # noqa: F401

__all__ = [name for name in dir() if not name.startswith("_")]
