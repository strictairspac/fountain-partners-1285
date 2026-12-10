"""门岗子系统的复数命名兼容模块，主实现见 :mod:`app.gate`。"""

from app.gate import *  # noqa: F401,F403

__all__ = [name for name in dir() if not name.startswith("_")]
