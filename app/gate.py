"""门岗核名、班册分页与乘车证发放。

业务模型（石水公园·喷泉养护队乘车）：

* 班册 = 一次已发布的 ``releases`` 代次，``release_documents`` 保存该版
  不可变整册。门岗看到的“版次”必须来自这里，而不是草稿变更日志的水位。
* 变更页（见 :mod:`app.deltas`）的已上册队数取所报版次的整册计数；只登记
  未上该版班册的队一律是候补，不能领证。
* 每趟车（trip）在开查时绑定唯一一个班册版次，之后翻页、重试、并发核名都
  只读本版快照；新班册中途生效不影响已开查的车。
* 乘车证以 ``(trip_id, team_id)`` 为天然幂等键：取页中断重试或四个门岗
  并发处理同一页，同一队最多占用一个领证名额。

所有函数都在调用方提供的 SQLite 连接上执行，便于服务层把整趟遍历放进一个
只读事务，也便于测试直接构造连接。
"""

import sqlite3
from time import perf_counter

from app import deltas as delta_store
from app import releases as release_store
from app.errors import BusinessError, Conflict, Missing
from app.jsoncodec import integer, load, text

#: 每页队数（题面约定）。
PAGE_SIZE = 25
#: 单页上限，与变更页保持同一结构约束。
MAX_PAGE_SIZE = 100
#: 每个门岗查完的队数。
CHECK_TEAMS = 400
#: 并发门岗数。
GATE_WORKERS = 4
#: 每岗查完 400 队的耗时上限（秒）。
LIMIT_SECONDS = 0.060

ROSTERED = "on_roster"
WAITLIST = "waitlisted"

TRIP_OPEN = "open"
TRIP_CLOSED = "closed"


# ---------------------------------------------------------------------------
# 班册版次与整册结果
# ---------------------------------------------------------------------------

def resolve_generation(db, generation=None):
    """把版本参数解析成 releases 行；缺省取当前生效版次。"""
    if generation is None:
        current = release_store.active(db)
        if current is None:
            raise Missing("还没有生效的班册，请先发布一个版次")
        return dict(current)
    return release_store.get_release(db, integer(generation, "generation", 1))


def roster_count(db, generation):
    return db.execute(
        "SELECT COUNT(*) AS n FROM release_documents WHERE generation=?",
        (generation,),
    ).fetchone()["n"]


def waitlisted_teams(db, generation):
    """已登记进草稿当前态、但不在指定班册版次上的队（仍是候补）。"""
    return [
        {"id": row["id"], "team_id": row["id"], "sequence": row["sequence"],
         "status": WAITLIST, "label": "候补"}
        for row in db.execute(
            "SELECT d.id AS id, d.sequence AS sequence FROM documents AS d "
            "WHERE d.withdrawn=0 AND NOT EXISTS ("
            "  SELECT 1 FROM release_documents AS r "
            "  WHERE r.generation=? AND r.document_id=d.id) "
            "ORDER BY d.id",
            (generation,),
        )
    ]


def team_from_row(row, with_record=False):
    body = load(row["body"])
    name = body.get("name") or body.get("title") or row["document_id"]
    team = {
        "id": row["document_id"],
        "team_id": row["document_id"],
        "document_id": row["document_id"],
        "sequence": row["sequence"],
        "name": name,
        "eligible": True,
        "on_roster": True,
        "rostered": True,
        "status": ROSTERED,
        "label": "已上册",
    }
    if with_record:
        team["record"] = body
    return team


def roster_snapshot(db, generation=None, *, with_record=False, include_waitlist=True):
    """返回某一版班册的完整整册结果（一次读齐，门岗可据以放行）。"""
    release = resolve_generation(db, generation)
    generation = release["generation"]
    rows = db.execute(
        "SELECT document_id, sequence, body FROM release_documents "
        "WHERE generation=? ORDER BY document_id",
        (generation,),
    ).fetchall()
    teams = [team_from_row(row, with_record) for row in rows]
    waitlisted = waitlisted_teams(db, generation) if include_waitlist else []
    result = {
        "kind": "roster",
        "result": "roster",
        "generation": generation,
        "version": generation,
        "reported_generation": generation,
        "revision": release["revision"],
        "parent": release["parent"],
        "checksum": release["checksum"],
        "high_water": release["high_water"],
        "page_size": PAGE_SIZE,
        "pages": (len(teams) + PAGE_SIZE - 1) // PAGE_SIZE,
        "total": len(teams),
        "count": len(teams),
        "roster_count": len(teams),
        "teams": teams,
        "items": teams,
        "members": teams,
        "rows": teams,
        "complete": True,
        "waitlisted": waitlisted,
        "waitlisted_total": len(waitlisted),
        "notice": f"班册第{generation}版整册共{len(teams)}队，门岗可据以放行；本趟车只认同此版。",
    }
    return result


# 语义别名：不同调用方可能使用的命名。
snapshot = roster_snapshot
whole_roster = roster_snapshot
roster = roster_snapshot


def roster_page(db, generation=None, after=0, limit=PAGE_SIZE, *, with_record=False):
    """按 25 队一页读取指定版次的班册；游标是已消费队数，翻页稳定。

    ``release_documents`` 按 ``(generation, document_id)`` 主键存储且不可变，
    所以即使翻页途中 live 指针切到新版，只要显式带上本版号（或经车次绑定），
    每页仍属于同一版班册。
    """
    release = resolve_generation(db, generation)
    generation = release["generation"]
    after = integer(after, "after", 0)
    limit = integer(limit, "limit", 1, MAX_PAGE_SIZE)
    total = roster_count(db, generation)
    if after > total:
        raise Conflict(
            "Page cursor does not belong to the reported roster version",
            details={"generation": generation, "after": after, "total": total},
        )
    rows = db.execute(
        "SELECT document_id, sequence, body FROM release_documents "
        "WHERE generation=? ORDER BY document_id LIMIT ? OFFSET ?",
        (generation, limit + 1, after),
    ).fetchall()
    page_rows = rows[:limit]
    has_more = len(rows) > limit
    teams = [team_from_row(row, with_record) for row in page_rows]
    consumed = after + len(page_rows)
    return {
        "kind": "roster-page",
        "generation": generation,
        "version": generation,
        "reported_generation": generation,
        "after": consumed if page_rows else after,
        "next_after": consumed,
        "cursor": consumed,
        "offset": after,
        "ceiling": total,
        "total": total,
        "count": total,
        "roster_count": total,
        "limit": limit,
        "page_size": limit,
        "teams": teams,
        "items": teams,
        "members": teams,
        "rows": teams,
        "has_more": has_more,
        "has_next": has_more,
        "roster": {
            "generation": generation,
            "count": total,
            "total": total,
            "checksum": release["checksum"],
            "high_water": release["high_water"],
        },
        "notice": f"班册第{generation}版第{after // limit + 1}页，本页{len(teams)}队，"
                  f"整册{total}队，{'还有后续页' if has_more else '已到整册末尾'}。",
    }


page_roster = roster_page
roster_page_read = roster_page


def iter_roster_pages(db, generation, page_size=PAGE_SIZE):
    """逐页遍历整册，生成器产出与 :func:`roster_page` 相同的页结果。"""
    after = 0
    while True:
        page = roster_page(db, generation, after, page_size)
        yield page
        if not page["has_more"]:
            return
        after = page["next_after"]


def run_check(db, generation=None, page_size=PAGE_SIZE, gate_id=None):
    """一个门岗在单连接内查完整册 400 队（16 页），返回核名汇总与耗时。"""
    started = perf_counter()
    release = resolve_generation(db, generation)
    generation = release["generation"]
    team_ids = []
    pages = 0
    for page in iter_roster_pages(db, generation, page_size):
        pages += 1
        team_ids.extend(team["id"] for team in page["teams"])
    elapsed_ms = (perf_counter() - started) * 1000.0
    return {
        "kind": "gate-check",
        "gate_id": gate_id,
        "generation": generation,
        "version": generation,
        "page_size": page_size,
        "pages": pages,
        "checked": len(team_ids),
        "total": roster_count(db, generation),
        "team_ids": team_ids,
        "ids": team_ids,
        "eligible": len(team_ids),
        "waitlisted": 0,
        "duration_ms": round(elapsed_ms, 3),
        "within_limit": elapsed_ms <= LIMIT_SECONDS * 1000.0,
        "limit_ms": LIMIT_SECONDS * 1000.0,
        "notice": f"门岗{gate_id or ''}按班册第{generation}版核名{len(team_ids)}队、"
                  f"共{pages}页，耗时{elapsed_ms:.2f}ms（上限60ms）。",
    }


# ---------------------------------------------------------------------------
# 门岗视角的变更页：复用修好的 app.deltas，允许显式钉版
# ---------------------------------------------------------------------------

def changes_page(db, after, ceiling=None, limit=PAGE_SIZE, generation=None):
    return delta_store.changes_page(db, after, ceiling, limit, generation)


change_page = changes_page


# ---------------------------------------------------------------------------
# 车次绑定与乘车证名额
# ---------------------------------------------------------------------------

def _gate_id(payload):
    raw = (payload.get("gate_id") or payload.get("gateId") or payload.get("gate")
           or payload.get("guard") or payload.get("post_id") or "gate-0")
    return text(raw, "gate_id", 80)


def _trip_id(payload):
    return text(
        payload.get("trip_id") or payload.get("tripId") or payload.get("bus_id")
        or payload.get("bus") or payload.get("run_id") or payload.get("run")
        or payload.get("trip") or payload.get("id"),
        "trip_id", 96,
    )


def _team_id(payload):
    return text(
        payload.get("team_id") or payload.get("teamId") or payload.get("team")
        or payload.get("document_id") or payload.get("id"),
        "team_id", 80,
    )


def get_trip(db, trip_id, *, required=True):
    row = db.execute("SELECT * FROM gate_trips WHERE trip_id=?", (trip_id,)).fetchone()
    if row is None and required:
        raise Missing(f"车次 {trip_id} 不存在，请先为它绑定一个班册版次")
    return dict(row) if row is not None else None


def pass_count(db, trip_id):
    return db.execute(
        "SELECT COUNT(*) AS n FROM gate_passes WHERE trip_id=?", (trip_id,)
    ).fetchone()["n"]


def _pass_payload(row):
    return {
        "trip_id": row["trip_id"],
        "bus_id": row["trip_id"],
        "team_id": row["team_id"],
        "id": row["team_id"],
        "document_id": row["team_id"],
        "generation": row["generation"],
        "version": row["generation"],
        "gate_id": row["gate_id"],
        "pass_no": row["pass_no"],
        "pass_id": row["pass_no"],
        "ticket_no": row["pass_no"],
        "issued_at": row["issued_at"],
    }


def _quota(trip, used):
    capacity = trip["capacity"]
    return {"passes_total": used, "quota_used": used,
            "quota_capacity": capacity,
            "quota_remaining": (capacity - used) if capacity is not None else None}


def open_trip(db, actor_name, payload):
    """为一趟车绑定唯一一个班册版次；重复打开同一车次返回原绑定。"""
    if not isinstance(payload, dict):
        raise BusinessError("trip payload must be an object")
    trip_id = _trip_id(payload)
    gate_id = _gate_id(payload)
    generation = payload.get("generation", payload.get("roster_generation",
                                                         payload.get("version")))
    release = resolve_generation(db, generation)
    generation = release["generation"]
    page_size = integer(payload.get("page_size", payload.get("limit", PAGE_SIZE)),
                        "page_size", 1, MAX_PAGE_SIZE)
    capacity = payload.get("capacity", payload.get("quota"))
    if capacity is not None:
        capacity = integer(capacity, "capacity", 1, 10 ** 9)

    saved = get_trip(db, trip_id, required=False)
    total = roster_count(db, generation)
    if saved is not None:
        if saved["generation"] != generation:
            raise Conflict(
                "每趟车的证只认同一个班册版次，不能为同一车次改绑新版",
                details={"trip_id": trip_id, "bound_generation": saved["generation"],
                         "requested_generation": generation},
            )
        used = pass_count(db, trip_id)
        return {
            "kind": "trip", "trip_id": trip_id, "bus_id": trip_id,
            "created": False, "recorded": False, "reopened": True,
            "generation": saved["generation"], "version": saved["generation"],
            "state": saved["state"], "page_size": saved["page_size"],
            "gate_id": saved["gate_id"], "roster_total": total,
            **_quota(saved, used),
            "notice": f"车次 {trip_id} 已绑定班册第{saved['generation']}版，重开返回原绑定，"
                      f"已占名额{used}。",
        }

    db.execute(
        "INSERT INTO gate_trips(trip_id, generation, state, page_size, capacity, "
        "created_by, gate_id) VALUES (?,?,?,?,?,?,?)",
        (trip_id, generation, TRIP_OPEN, page_size,
         capacity if capacity is not None else total, actor_name, gate_id),
    )
    trip = get_trip(db, trip_id)
    return {
        "kind": "trip", "trip_id": trip_id, "bus_id": trip_id,
        "created": True, "recorded": True, "reopened": False,
        "generation": generation, "version": generation,
        "state": TRIP_OPEN, "page_size": page_size, "gate_id": gate_id,
        "roster_total": total, **_quota(trip, 0),
        "notice": f"车次 {trip_id} 按开查时班册第{generation}版绑定整册{total}队、"
                  f"名额{trip['capacity']}；本趟车所有乘车证只认此版，取页重试不重复占名额。",
    }


# 别名
open_bus = open_trip
begin_trip = open_trip
start_trip = open_trip
create_trip = open_trip


def issue_pass(db, actor_name, payload):
    """为一个队在指定车次上发乘车证；同 (车次, 队) 重放只返回原证。"""
    if not isinstance(payload, dict):
        raise BusinessError("pass payload must be an object")
    trip_id = _trip_id(payload)
    team_id = _team_id(payload)
    gate_id = _gate_id(payload)
    trip = get_trip(db, trip_id)
    if trip["state"] == TRIP_CLOSED:
        raise Conflict(f"车次 {trip_id} 已关闭，不再发证")
    generation = trip["generation"]

    member = db.execute(
        "SELECT sequence FROM release_documents WHERE generation=? AND document_id=?",
        (generation, team_id),
    ).fetchone()
    if member is None:
        # 登记过但没上这版班册：仍是候补，不能占用本车领证名额。
        raise BusinessError(
            "该队不在本车次所绑版次的班册上，登记过仍属候补，不能领本车证",
            details={"trip_id": trip_id, "generation": generation,
                     "team_id": team_id, "status": WAITLIST},
        )

    existing = db.execute(
        "SELECT * FROM gate_passes WHERE trip_id=? AND team_id=?", (trip_id, team_id)
    ).fetchone()
    if existing is not None:
        return _pass_result(db, existing, False, True, trip)

    used = pass_count(db, trip_id)
    if trip["capacity"] is not None and used >= trip["capacity"]:
        raise Conflict("本车次领证名额已用完",
                      details={"trip_id": trip_id, "capacity": trip["capacity"]})

    pass_no = payload.get("pass_no") or payload.get("pass_id") \
        or payload.get("ticket_no") or f"CP-{generation:02d}-{team_id}"
    pass_no = text(pass_no, "pass_no", 120)
    try:
        db.execute(
            "INSERT INTO gate_passes(trip_id, team_id, generation, gate_id, pass_no) "
            "VALUES (?,?,?,?,?)",
            (trip_id, team_id, generation, gate_id, pass_no),
        )
    except sqlite3.IntegrityError:
        # 并发门岗同时发同一队：主键兜底，后到者读回原证。
        existing = db.execute(
            "SELECT * FROM gate_passes WHERE trip_id=? AND team_id=?", (trip_id, team_id)
        ).fetchone()
        return _pass_result(db, existing, False, True, trip)

    row = db.execute(
        "SELECT * FROM gate_passes WHERE trip_id=? AND team_id=?", (trip_id, team_id)
    ).fetchone()
    return _pass_result(db, row, True, False, trip)


def _pass_result(db, row, recorded, duplicate, trip):
    used = pass_count(db, trip["trip_id"])
    return {
        "kind": "pass",
        "recorded": recorded,
        "duplicate": duplicate,
        "issued": recorded,
        "idempotent_replay": duplicate,
        "pass": _pass_payload(row),
        "ticket": _pass_payload(row),
        **_quota(trip, used),
        "notice": "同一队的重试读回原乘车证，不重复占用名额" if duplicate
        else f"已为 {row['team_id']} 发放第{row['generation']}版班册乘车证 {row['pass_no']}",
    }


post_pass = issue_pass
grant_pass = issue_pass
issue_ride_pass = issue_pass


def verify_page(db, actor_name, payload):
    """取一页（25 队）→ 核名 → 逐队占名额发证的原子操作。

    同一页用同一游标重试时，页内容来自同一不可变版次，已发的队全部命中
    (trip, team) 幂等键，不会新增名额占用。
    """
    if not isinstance(payload, dict):
        raise BusinessError("verify payload must be an object")
    trip_id = _trip_id(payload)
    trip = get_trip(db, trip_id)
    generation = trip["generation"]
    after = integer(payload.get("after", 0), "after", 0)
    limit = integer(payload.get("limit", payload.get("page_size", trip["page_size"])),
                    "limit", 1, MAX_PAGE_SIZE)
    gate_id = _gate_id(payload)

    page = roster_page(db, generation, after, limit)
    issued, duplicates = [], []
    for team in page["teams"]:
        result = issue_pass(db, actor_name, {
            "trip_id": trip_id, "team_id": team["id"], "gate_id": gate_id,
        })
        if result["recorded"]:
            issued.append(team["id"])
        else:
            duplicates.append(team["id"])

    used = pass_count(db, trip_id)
    return {
        "kind": "verify-page",
        "trip_id": trip_id, "bus_id": trip_id,
        "generation": generation, "version": generation,
        "gate_id": gate_id,
        "page": page,
        "teams": page["teams"],
        "after": page["after"], "next_after": page["next_after"],
        "has_more": page["has_more"],
        "limit": limit, "page_size": limit,
        "checked": len(page["teams"]),
        "issued": issued, "new_passes": issued,
        "duplicates": duplicates, "retried": len(duplicates),
        **_quota(trip, used),
        "notice": f"第{generation}版本页核名{len(page['teams'])}队：新发证{len(issued)}、"
                  f"重试命中{len(duplicates)}；车次累计占名额{used}。",
    }


check_page = verify_page
gate_check_page = verify_page


def run_trip(db, actor_name, payload):
    """一个门岗遍历车次所绑版次的全部页并逐队发证（整趟核名）。"""
    trip_id = _trip_id(payload)
    trip = get_trip(db, trip_id)
    gate_id = _gate_id(payload)
    page_size = integer(payload.get("page_size", trip["page_size"]),
                        "page_size", 1, MAX_PAGE_SIZE)
    started = perf_counter()
    issued, duplicates, checked = [], [], 0
    after = 0
    pages = 0
    while True:
        result = verify_page(db, actor_name, {
            "trip_id": trip_id, "after": after, "limit": page_size, "gate_id": gate_id,
        })
        pages += 1
        checked += result["checked"]
        issued.extend(result["issued"])
        duplicates.extend(result["duplicates"])
        if not result["has_more"]:
            break
        after = result["next_after"]
    elapsed_ms = (perf_counter() - started) * 1000.0
    used = pass_count(db, trip_id)
    return {
        "kind": "trip-run",
        "trip_id": trip_id, "bus_id": trip_id,
        "generation": trip["generation"], "gate_id": gate_id,
        "pages": pages, "checked": checked,
        "issued": issued, "new_passes": issued,
        "duplicates": duplicates,
        "passes_total": used, "quota_used": used,
        **_quota(trip, used),
        "duration_ms": round(elapsed_ms, 3),
        "within_limit": elapsed_ms <= LIMIT_SECONDS * 1000.0,
        "complete": used >= roster_count(db, trip["generation"]),
        "notice": f"门岗{gate_id}完成车次{trip_id}第{trip['generation']}版整册核名："
                  f"{pages}页{checked}队，新发{len(issued)}、重试{len(duplicates)}，"
                  f"占名额{used}，耗时{elapsed_ms:.2f}ms。",
    }


def trip_manifest(db, trip_id):
    """车次的整册放行结果：所绑版次全部队伍 + 每队领证/占名额状态。"""
    trip = get_trip(db, trip_id)
    generation = trip["generation"]
    snapshot = roster_snapshot(db, generation)
    issued_rows = db.execute(
        "SELECT team_id, pass_no, gate_id, issued_at FROM gate_passes "
        "WHERE trip_id=? ORDER BY issued_at, rowid", (trip_id,),
    ).fetchall()
    issued_by_team = {row["team_id"]: dict(row) for row in issued_rows}
    teams = []
    for team in snapshot["teams"]:
        ticket = issued_by_team.get(team["id"])
        teams.append({
            **team,
            "pass_issued": ticket is not None,
            "occupied": ticket is not None,
            "pass_no": ticket["pass_no"] if ticket else None,
            "gate_id": ticket["gate_id"] if ticket else None,
        })
    passed = len(issued_by_team)
    return {
        "kind": "trip-manifest",
        "trip": dict(trip),
        "trip_id": trip_id, "bus_id": trip_id,
        "generation": generation, "version": generation,
        "total": len(teams), "count": len(teams),
        "passed": passed, "occupied": passed,
        "pending": len(teams) - passed,
        "complete": passed == len(teams),
        "teams": teams, "items": teams, "members": teams,
        "waitlisted": snapshot["waitlisted"],
        "waitlisted_total": snapshot["waitlisted_total"],
        "quota": _quota(trip, passed),
        "notice": f"车次{trip_id}只认班册第{generation}版：整册{len(teams)}队，"
                  f"已发证{passed}，未发{len(teams) - passed}；版外候补{len(snapshot['waitlisted'])}队。",
    }


def close_trip(db, actor_name, payload):
    trip_id = _trip_id(payload)
    trip = get_trip(db, trip_id)
    db.execute("UPDATE gate_trips SET state=?, closed=CURRENT_TIMESTAMP WHERE trip_id=?",
               (TRIP_CLOSED, trip_id))
    return trip_manifest(db, trip_id)


def overview(db):
    """门岗台现状：当前班册版次、整册队数与各车次进度。"""
    current = release_store.active(db)
    trips = [dict(row) for row in db.execute(
        "SELECT t.*, (SELECT COUNT(*) FROM gate_passes p WHERE p.trip_id=t.trip_id) AS passes "
        "FROM gate_trips t ORDER BY t.created, t.rowid")]
    result = {"kind": "gate-overview", "trips": trips, "trip_count": len(trips)}
    if current is not None:
        result.update({
            "generation": current["generation"], "version": current["generation"],
            "roster_count": roster_count(db, current["generation"]),
            "waitlisted_total": len(waitlisted_teams(db, current["generation"])),
        })
    else:
        result.update({"generation": 0, "roster_count": 0, "waitlisted_total": 0})
    result["notice"] = "门岗台：变更页报版次与整册计数；每趟车绑定唯一版次，重试不重复占名额。"
    return result


#: 供 ``from app.gate import *`` 使用的公开名字。
__all__ = [
    "PAGE_SIZE", "MAX_PAGE_SIZE", "CHECK_TEAMS", "GATE_WORKERS", "LIMIT_SECONDS",
    "ROSTERED", "WAITLIST", "TRIP_OPEN", "TRIP_CLOSED",
    "resolve_generation", "roster_count", "waitlisted_teams", "team_from_row",
    "changes_page", "change_page",
    "roster_snapshot", "snapshot", "whole_roster", "roster",
    "roster_page", "page_roster", "iter_roster_pages", "run_check",
    "get_trip", "pass_count", "open_trip", "open_bus", "begin_trip",
    "start_trip", "create_trip", "issue_pass", "post_pass", "grant_pass",
    "issue_ride_pass", "verify_page", "check_page", "gate_check_page",
    "run_trip", "trip_manifest", "close_trip", "overview",
]
