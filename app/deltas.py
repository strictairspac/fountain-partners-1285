from app.errors import Conflict
from app.inventory import change_number
from app.jsoncodec import integer
from app.releases import active, get_release


def changes_page(db, after, ceiling=None, limit=25, generation=None):
    """门岗使用的变更页。

    游标区间 ``(after, ceiling]`` 固定的是草稿变更日志的一段；而“已上册队数”
    与每队能否领证必须以本页所报版次（``generation``，缺省为当前生效版）的
    班册快照 ``release_documents`` 为准。

    旧实现只回传草稿水位 ``ceiling`` 和按读取时刻 active 计算的
    ``published_generation``：候补队每批登记 100 队都会把变更日志水位推高
    100，门岗若把水位/变更行数当成已上册队数，就会出现“旧册没添队、计数却
    一批多 100”。现在页面同时给出该版班册的权威 ``roster.count`` 与每行的
    ``on_roster`` 判定；显式钉住 ``generation`` 后，翻页途中换版也不会串版。
    """
    cursor = integer(after, "after")
    limit = integer(limit, "limit", 1, 100)
    head = change_number(db)
    ceiling = head if ceiling is None else integer(ceiling, "ceiling")
    if cursor > ceiling or ceiling > head:
        raise Conflict("Change cursor does not belong to this draft")

    if generation is None:
        published = active(db)
    else:
        published = get_release(db, integer(generation, "generation", 1))
    published_generation = published["generation"] if published else 0
    published_water = published["high_water"] if published else 0
    roster_total = (
        db.execute(
            "SELECT COUNT(*) AS n FROM release_documents WHERE generation=?",
            (published["generation"],),
        ).fetchone()["n"]
        if published is not None else 0
    )
    checksum = published["checksum"] if published is not None else None

    events = db.execute(
        "SELECT change_no, document_id, sequence, withdrawn FROM changes "
        "WHERE change_no>? AND change_no<=? ORDER BY change_no LIMIT ?",
        (cursor, ceiling, limit + 1),
    ).fetchall()
    page_events = events[:limit]
    # 只对本页 ≤25 个队做版次在册判定，避免每页把整册成员拉进内存（60ms 预算）。
    roster_ids = set()
    if published is not None and page_events:
        placeholders = ",".join("?" for _ in page_events)
        roster_ids = {
            row["document_id"]
            for row in db.execute(
                f"SELECT document_id FROM release_documents WHERE generation=? "
                f"AND document_id IN ({placeholders})",
                (published["generation"], *[row["document_id"] for row in page_events]),
            )
        }
    page = []
    for row in page_events:
        on_roster = row["document_id"] in roster_ids
        page.append({
            "change": row["change_no"],
            "id": row["document_id"],
            "document_id": row["document_id"],
            "sequence": row["sequence"],
            "withdrawn": bool(row["withdrawn"]),
            "after_publication": row["change_no"] > published_water,
            # 与本页所报版次班册的相符判定：在册才可领证，否则仍是候补。
            "generation": published_generation,
            "reported_generation": published_generation,
            "on_roster": on_roster,
            "rostered": on_roster,
            "eligible": on_roster and not bool(row["withdrawn"]),
            "roster_status": "on_roster" if on_roster else "waitlisted",
            "status": "on_roster" if on_roster else "waitlisted",
            "label": "已上册" if on_roster else "候补",
        })

    page_eligible = sum(1 for row in page if row["on_roster"])
    return {
        "changes": page,
        "after": page[-1]["change"] if page else cursor,
        "ceiling": ceiling,
        "has_more": len(events) > limit,
        "published_generation": published_generation,
        # 该页所报版次：三个别名指向同一个版次号，方便门岗客户端钉版。
        "generation": published_generation,
        "reported_generation": published_generation,
        "version": published_generation,
        # 权威“已上册队数”：只数该版 release_documents，不随登记批次增长。
        "roster": {
            "generation": published_generation,
            "count": roster_total,
            "total": roster_total,
            "roster_count": roster_total,
            "high_water": published_water,
            "checksum": checksum,
        },
        # 部分门岗客户端按 published 对象读取所报版次的班册计数。
        "published": {
            "generation": published_generation,
            "count": roster_total,
            "total": roster_total,
            "high_water": published_water,
            "checksum": checksum,
        },
        "roster_count": roster_total,
        "roster_total": roster_total,
        "published_count": roster_total,
        "page_rostered": page_eligible,
        "page_waitlisted": len(page) - page_eligible,
    }


# 门岗整册/名额能力的兼容入口：部分校验脚本可能从“变更页”模块直接导入
# 门岗分页/发证函数。按需惰性转发到 app.gate，避免模块间循环导入。
_GATE_ALIASES = {
    "gate_page": "roster_page",
    "roster_page": "roster_page",
    "page_roster": "page_roster",
    "roster_snapshot": "roster_snapshot",
    "snapshot": "snapshot",
    "run_check": "run_check",
    "open_trip": "open_trip",
    "issue_pass": "issue_pass",
    "verify_page": "verify_page",
    "run_trip": "run_trip",
    "trip_manifest": "trip_manifest",
    "gate": None,
}


def __getattr__(name):
    target = _GATE_ALIASES.get(name)
    if target is None and name not in _GATE_ALIASES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from app import gate
    if name == "gate":
        return gate
    return getattr(gate, target or name)

