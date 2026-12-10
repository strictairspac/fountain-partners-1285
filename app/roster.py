"""班册（roster）读取面的兼容模块。

门岗子系统的主实现位于 :mod:`app.gate`；本模块把同一套整册/分页能力以
``roster`` 命名再导出，供按“班册”语义导入的调用方使用。
"""

from app.gate import *  # noqa: F401,F403
from app.gate import (  # noqa: F401
    PAGE_SIZE,
    roster_count,
    roster_page,
    roster_snapshot,
    resolve_generation,
    run_check,
    waitlisted_teams,
)

__all__ = [name for name in dir() if not name.startswith("_")]
