"""车次整册放行结果（manifest）兼容模块，主实现见 :mod:`app.gate`。"""

from app.gate import *  # noqa: F401,F403
from app.gate import close_trip, open_trip, trip_manifest, verify_page  # noqa: F401

__all__ = [name for name in dir() if not name.startswith("_")]
