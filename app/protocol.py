from urllib.parse import parse_qs, urlsplit

from app.errors import BusinessError, Missing, PayloadTooLarge
from app.jsoncodec import MAX_BODY, load, object_value


def read_body(handler):
    if handler.headers.get("Transfer-Encoding"):
        raise BusinessError("Chunked request bodies are unsupported")
    if handler.headers.get_content_type() != "application/json":
        raise BusinessError("Content-Type must be application/json")
    lengths = handler.headers.get_all("Content-Length", [])
    if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdecimal():
        raise BusinessError("Provide a valid Content-Length")
    count = int(lengths[0])
    if not 0 < count <= MAX_BODY:
        raise PayloadTooLarge("JSON body must contain between 1 byte and 1 MiB")
    raw = handler.rfile.read(count)
    if len(raw) != count:
        raise BusinessError("Request body was incomplete")
    return object_value(load(raw))


def target(path):
    split = urlsplit(path)
    if split.scheme or split.netloc or split.fragment:
        raise BusinessError("Invalid request target")
    try:
        query = parse_qs(split.query, keep_blank_values=True, max_num_fields=8)
    except ValueError as error:
        raise BusinessError("Too many query parameters") from error
    if any(len(values) != 1 for values in query.values()):
        raise BusinessError("Repeated query parameter")
    return split.path, {key: values[0] for key, values in query.items()}


def query_integer(query, field, default=None, optional=False):
    raw = query.get(field)
    if raw is None and (optional or default is not None):
        return default
    if raw is None or not raw.isascii() or not raw.isdecimal() or len(raw) > 10:
        raise BusinessError(f"Invalid {field}")
    return int(raw)


def generation_param(query):
    for field in ("generation", "version", "roster_generation", "gen"):
        value = query_integer(query, field, optional=True)
        if value is not None:
            return value
    return None


def dispatch_get(service, actor, path, query):
    if path == "/v1/profile":
        return service.profile()
    if path == "/v1/releases":
        return service.info(actor)
    if path == "/v1/deltas":
        return service.deltas(actor, query_integer(query, "after", 0),
                              query_integer(query, "ceiling", optional=True), query_integer(query, "limit", 25),
                              generation_param(query))
    if path == "/v1/audit":
        return {"events": service.events(actor, query_integer(query, "after", 0))}
    if path == "/v1/measurements":
        return service.measurements(actor, query_integer(query, "generation"))
    if path in {"/v1/gate/page", "/v1/gate/pages", "/v1/roster/page", "/v1/gate/changes"}:
        source = "changes" if path.endswith("/changes") else query.get("source", "roster")
        return service.gate_page(
            actor, query_integer(query, "after", 0),
            generation_param(query),
            query_integer(query, "limit", 25), source,
            query_integer(query, "ceiling", optional=True))
    if path in {"/v1/gate/roster", "/v1/roster", "/v1/gate/snapshot"}:
        return service.gate_roster(actor, generation_param(query))
    if path in {"/v1/gate/manifest", "/v1/gate/trip", "/v1/trips"}:
        return service.gate_manifest(
            actor, query.get("trip_id") or query.get("bus_id"),
            generation_param(query))
    if path == "/v1/gate/overview":
        return service.gate_overview(actor)
    raise Missing("No such endpoint")


def dispatch_post(service, actor, path, payload, key):
    if path == "/v1/search":
        return service.search(actor, payload.get("query"), payload.get("observe", False))
    if path == "/v1/preview":
        return service.preview(actor, payload)
    if path == "/v1/feedback":
        return service.add_feedback(actor, payload)
    if path in {"/v1/gate/trips", "/v1/trips", "/v1/gate/open"}:
        return service.gate_open_trip(actor, payload, key)
    if path in {"/v1/gate/passes", "/v1/passes", "/v1/gate/issue"}:
        return service.gate_issue_pass(actor, payload, key)
    if path in {"/v1/gate/verify", "/v1/gate/check", "/v1/gate/check-page",
                "/v1/gate/verify-page"}:
        return service.gate_verify_page(actor, payload, key)
    if path in {"/v1/gate/run", "/v1/gate/run-check"}:
        return service.gate_run(actor, payload, key=key)
    if path in {"/v1/gate/close", "/v1/gate/close-trip"}:
        return service.gate_close_trip(actor, payload, key)
    if path == "/v1/gate":
        return service.gate_dispatch(actor, payload, key)
    commands = {"ingest", "stage", "publish", "rollback", "operate"}
    prefix = "/v1/"
    if path.startswith(prefix) and path[len(prefix):] in commands:
        return service.edit(actor, path[len(prefix):], payload, key)
    raise Missing("No such endpoint")
