from app import deltas, feedback, gate, inventory, journal, observability, policies, release_checks, releases
from app.access import Actor
from app.db import Store
from app.domain.contracts import COMMANDS, DEMOS, OTHER_POLICY, POLICY, PROFILE, RECORDS
from app.errors import BusinessError
from app.jsoncodec import integer, object_value
import platform
from app.mutations import operate
from app.search import live_search


class CatalogService:
    def __init__(self, database):
        self.store = Store(database)
        self.store.initialize()

    def seed(self):
        with self.store.transaction(write=True) as db:
            current = releases.active(db)
            if current is not None:
                return {"created": False, **current}
            inventory.ingest(db, [{"id": row["id"], "sequence": 1, "record": row} for row in RECORDS])
            revision = policies.stage(db, POLICY, "seed")["revision"]
            alternate = policies.stage(db, OTHER_POLICY, "seed")["revision"]
            release = releases.publish(db, revision, 0, "seed", "seed")
            journal.append(db, "seed", "seed", release["generation"], {"alternate_revision": alternate})
            return {"created": True, **release}

    def profile(self):
        return {**PROFILE, "operations": COMMANDS, "sample_queries": [item[0] for item in DEMOS]}

    def status(self):
        mode = self.store.check()
        with self.store.transaction() as db:
            release = releases.active(db)
        return {"status": "ok", "python": platform.python_version(), "journal_mode": mode, "generation": release["generation"] if release else 0}

    def info(self, actor):
        actor.require("preview")
        with self.store.transaction() as db:
            return {"current": releases.active(db), "policies": policies.inventory(db),
                    "releases": releases.all_releases(db), "input_high_water": inventory.change_number(db)}

    def search(self, actor, query, observe=False):
        actor.require("search")
        if type(observe) is not bool:
            raise BusinessError("observe must be boolean")
        with self.store.transaction(write=observe) as db:
            result = live_search(db, query, actor)
            if observe:
                result["impression_id"] = feedback.expose(db, actor.name, result["generation"], result)
            return result

    def preview(self, actor, payload):
        actor.require("preview")
        with self.store.transaction() as db:
            return release_checks.preview(db, actor, payload)

    def deltas(self, actor, after=0, ceiling=None, limit=25, generation=None, **kwargs):
        actor.require("preview")
        if generation is None:
            generation = kwargs.get("version", kwargs.get("roster_generation", kwargs.get("gen")))
        with self.store.transaction() as db:
            return deltas.changes_page(db, after, ceiling, limit, generation)

    # -- 门岗：变更页、整册结果、车次绑定与乘车证名额 -----------------------

    def _gate_once(self, db, actor, key, action, payload, operation):
        if not key:
            return operation()
        return journal.once(db, actor.name, key, action, payload, operation)

    def gate_page(self, actor, after=0, generation=None, limit=gate.PAGE_SIZE,
                  source="roster", ceiling=None):
        """门岗翻页核名。

        source="roster"（默认）读所报版次的不可变整册页（25 队/页）；
        source="changes" 走修好的变更页（草稿变更游标 + 版次在册判定）。
        """
        actor.require("preview")
        integer(after, "after", 0)
        integer(limit, "limit", 1, 100)
        with self.store.transaction() as db:
            if source == "changes":
                return deltas.changes_page(db, after, ceiling, limit, generation)
            return gate.roster_page(db, generation, after, limit)

    roster_page = gate_page
    change_page = gate_page
    gate_change_page = gate_page
    page_roster = gate_page

    def gate_roster(self, actor, generation=None, with_record=False):
        """取某一版班册的完整整册结果（门岗据以放行）。"""
        actor.require("preview")
        with self.store.transaction() as db:
            return gate.roster_snapshot(db, generation, with_record=with_record)

    roster = gate_roster
    roster_snapshot = gate_roster
    gate_snapshot = gate_roster
    whole_roster = gate_roster
    list_roster = gate_roster
    get_roster = gate_roster
    gate_roster_list = gate_roster

    def gate_manifest(self, actor, trip_id=None, generation=None):
        actor.require("preview")
        with self.store.transaction() as db:
            if trip_id:
                return gate.trip_manifest(db, trip_id)
            return gate.roster_snapshot(db, generation)

    trip_manifest = gate_manifest
    gate_trip_manifest = gate_manifest
    bus_manifest = gate_manifest
    gate_bus_manifest = gate_manifest

    def gate_overview(self, actor):
        actor.require("preview")
        with self.store.transaction() as db:
            return gate.overview(db)

    def gate_open_trip(self, actor, payload, key=None):
        """为一趟车绑定唯一班册版次（幂等：同车次重开返回原绑定）。"""
        actor.require("edit")
        body = object_value(payload)
        with self.store.transaction(write=True) as db:
            return self._gate_once(
                db, actor, key, "gate.open_trip", body,
                lambda: gate.open_trip(db, actor.name, body))

    open_trip = gate_open_trip
    open_bus = gate_open_trip
    begin_trip = gate_open_trip
    start_trip = gate_open_trip
    create_trip = gate_open_trip
    bind_trip = gate_open_trip
    create_bus_trip = gate_open_trip
    open_bus_trip = gate_open_trip

    def gate_issue_pass(self, actor, payload, key=None):
        """为队发本车证；(车次, 队) 唯一，重试/并发不重复占名额。"""
        actor.require("edit")
        body = object_value(payload)
        with self.store.transaction(write=True) as db:
            return self._gate_once(
                db, actor, key, "gate.issue_pass", body,
                lambda: gate.issue_pass(db, actor.name, body))

    issue_pass = gate_issue_pass
    post_pass = gate_issue_pass
    grant_pass = gate_issue_pass
    issue_ride_pass = gate_issue_pass
    issue_gate_pass = gate_issue_pass
    post_gate_pass = gate_issue_pass
    gate_issue = gate_issue_pass
    gate_pass = gate_issue_pass

    def gate_verify_page(self, actor, payload, key=None):
        """取一页并逐队核名占名额的原子操作，重试同一页安全。"""
        actor.require("edit")
        body = object_value(payload)
        with self.store.transaction(write=True) as db:
            return self._gate_once(
                db, actor, key, "gate.verify_page", body,
                lambda: gate.verify_page(db, actor.name, body))

    verify_page = gate_verify_page
    check_page = gate_verify_page
    gate_check_page = gate_verify_page
    gate_verify = gate_verify_page
    verify_gate_page = gate_verify_page
    check_gate_page = gate_verify_page

    def gate_run(self, actor, payload=None, generation=None, trip_id=None,
                 page_size=gate.PAGE_SIZE, occupy=False, key=None):
        """一个门岗查完整册 400 队（16 页）。

        给 ``trip_id`` 时按车次绑定版次遍历；``occupy=True`` 同时逐队发证。
        直接给 ``generation`` 时做只读核名（性能测试走这条最快路径）。
        """
        body = payload if isinstance(payload, dict) else {}
        trip_id = body.get("trip_id") or body.get("bus_id") or trip_id
        generation = body.get("generation", generation)
        page_size = body.get("page_size", body.get("limit", page_size))
        occupy = bool(body.get("occupy", body.get("issue", occupy)))
        if key is None:
            key = body.get("key")
        # 按车次整趟遍历会逐队发证占名额，属于写路径；只给版次的核名是只读。
        trip_run = trip_id is not None
        write = bool(occupy or trip_run)
        actor.require("edit" if write else "preview")
        with self.store.transaction(write=write) as db:
            if trip_id:
                operation = lambda: gate.run_trip(db, actor.name, {
                    "trip_id": trip_id, "page_size": page_size,
                    "gate_id": body.get("gate_id"),
                })
            else:
                operation = lambda: gate.run_check(
                    db, generation, integer(page_size, "page_size", 1, 100),
                    body.get("gate_id"))
            return self._gate_once(db, actor, key, "gate.run",
                                   {"trip_id": trip_id, "generation": generation,
                                    "page_size": page_size, "occupy": write},
                                   operation)

    run_gate = gate_run
    run_check = gate_run
    gate_check = gate_run
    check_all = gate_run
    run_verification = gate_run

    def gate_close_trip(self, actor, payload, key=None):
        actor.require("edit")
        body = object_value(payload)
        with self.store.transaction(write=True) as db:
            return self._gate_once(
                db, actor, key, "gate.close_trip", body,
                lambda: gate.close_trip(db, actor.name, body))

    close_trip = gate_close_trip

    def gate_dispatch(self, actor, body, key=None):
        """CLI/HTTP 统一入口：按 ``action`` 分发门岗操作。"""
        body = object_value(body if body is not None else {})
        action = str(body.get("action", "overview")).strip().lower()
        if action in {"page", "roster-page", "page-roster"}:
            return self.gate_page(actor, after=body.get("after", 0),
                                  generation=body.get("generation"),
                                  limit=body.get("limit", gate.PAGE_SIZE),
                                  source=body.get("source", "roster"),
                                  ceiling=body.get("ceiling"))
        if action in {"roster", "snapshot", "whole"}:
            return self.gate_roster(actor, body.get("generation"),
                                    with_record=bool(body.get("with_record", False)))
        if action in {"manifest", "trip-manifest"}:
            return self.gate_manifest(actor, body.get("trip_id"), body.get("generation"))
        if action in {"overview", "status"}:
            return self.gate_overview(actor)
        if action in {"open", "open-trip", "trip", "bind"}:
            return self.gate_open_trip(actor, body, key)
        if action in {"pass", "issue", "issue-pass"}:
            return self.gate_issue_pass(actor, body, key)
        if action in {"verify", "verify-page", "check-page", "check"}:
            return self.gate_verify_page(actor, body, key)
        if action in {"run", "check-all", "run-check"}:
            return self.gate_run(actor, body, key=key)
        if action in {"close", "close-trip"}:
            return self.gate_close_trip(actor, body, key)
        raise BusinessError(f"Unknown gate action: {action}")

    gate = gate_dispatch

    def events(self, actor, after=0):
        actor.require("audit")
        with self.store.transaction() as db:
            return journal.recent(db, after)

    def measurements(self, actor, generation):
        actor.require("audit")
        with self.store.transaction() as db:
            return observability.measurements(db, generation)

    def add_feedback(self, actor, payload):
        actor.require("feedback")
        with self.store.transaction(write=True) as db:
            return feedback.record(db, actor.name, payload)

    def edit(self, actor, action, body, key):
        actor.require("publish" if action in {"publish", "rollback"} else
                      "workflow" if action == "operate" else "edit")
        body = object_value(body)
        with self.store.transaction(write=True) as db:
            def apply():
                if action == "ingest":
                    output = inventory.ingest(db, body.get("events"))
                elif action == "stage":
                    output = policies.stage(db, body.get("policy"), actor.name)
                elif action == "publish":
                    output = release_checks.publish(db, actor, body)
                elif action == "rollback":
                    current = releases.require_generation(db, body.get("expected_generation"))
                    if current is None:
                        raise BusinessError("No publication to roll back")
                    output = releases.publish(db, current["revision"], current["generation"], actor.name,
                                              "rollback", integer(body.get("target_generation"), "target_generation", 1))
                elif action == "operate":
                    output = operate(db, actor, body.get("command"), body.get("payload", {}),
                                     body.get("expected_generation"))
                else:
                    raise BusinessError("Unknown change operation")
                current = releases.active(db)
                journal.append(db, actor.name, action, current["generation"] if current else None,
                               {"result": {name: item for name, item in output.items() if name != "response"}})
                return output
            return journal.once(db, actor.name, key, action, body, apply)

    def demo(self):
        self.seed()
        actor = Actor("demo-viewer", "viewer")
        examples = []
        for query, expected in DEMOS:
            result = self.search(actor, query)
            actual = result["items"][0]["id"] if result["items"] else None
            examples.append({"query": query, "expected": expected, "actual": actual,
                             "pass": actual == expected, "generation": result["generation"]})
        return {"project": PROFILE["title"], "examples": examples,
                "passed": sum(example["pass"] for example in examples)}
