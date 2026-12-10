import argparse
import os

from app.domain.contracts import PROFILE


def parser():
    root = argparse.ArgumentParser(prog="python3 -m app", description=PROFILE["summary"])
    root.add_argument("--db", default=os.environ.get("CATALOG_DB", "data/catalog.sqlite3"),
                      help="SQLite state file")
    root.add_argument("--actor", default="local-operator")
    root.add_argument("--role", choices=("editor", "publisher", "viewer"), default="publisher")
    commands = root.add_subparsers(dest="command", required=True)
    for name, help_text in {
        "seed": "Load the local sample data", "profile": "Print fields and operation names",
        "demo": "Run the sample catalog and query cases", "status": "Check database and active generation",
        "releases": "Inspect release and policy history",
    }.items():
        commands.add_parser(name, help=help_text)
    search = commands.add_parser("search", help="Run a query from JSON")
    search.add_argument("input")
    search.add_argument("--observe", action="store_true")
    preview = commands.add_parser("preview", help="Preview a staged policy on a draft snapshot")
    preview.add_argument("input")
    for name in ("ingest", "stage", "publish", "rollback", "operate"):
        edit = commands.add_parser(name, help="Apply a versioned JSON change")
        edit.add_argument("input")
        edit.add_argument("--key", required=True, help="Retry key, unique per actor")
    responses = commands.add_parser("feedback", help="Record feedback on a visible result")
    responses.add_argument("input")
    gate = commands.add_parser("gate", help="Gate desk: page roster, open trips, issue passes (JSON action)")
    gate.add_argument("input", nargs="?", help="JSON file or - for stdin; omitted prints the gate overview")
    gate.add_argument("--key", help="Retry key, unique per actor for write actions")
    gate_roster = commands.add_parser("gate-roster", help="Read the complete roster of one generation")
    gate_roster.add_argument("generation", nargs="?", type=int)
    gate_page = commands.add_parser("gate-page", help="Page through a roster version (25 teams per page)")
    gate_page.add_argument("--after", type=int, default=0)
    gate_page.add_argument("--generation", type=int)
    gate_page.add_argument("--limit", type=int, default=25)
    gate_page.add_argument("--source", choices=("roster", "changes"), default="roster")
    gate_page.add_argument("--ceiling", type=int)
    for name, help_text in {
        "gate-trip": "Bind a bus trip to one roster version",
        "gate-pass": "Issue one ride pass for a team on the trip version",
        "gate-check": "Fetch one page and occupy pass quotas atomically",
    }.items():
        parser_edit = commands.add_parser(name, help=help_text)
        parser_edit.add_argument("input")
        parser_edit.add_argument("--key")
    roster_cli = commands.add_parser("roster", help="Read the complete roster of one generation")
    roster_cli.add_argument("generation", nargs="?", type=int)
    trip_cli = commands.add_parser("trip", help="Bind a bus trip to one roster version")
    trip_cli.add_argument("input")
    trip_cli.add_argument("--key")
    pass_cli = commands.add_parser("pass", help="Issue one ride pass")
    pass_cli.add_argument("input")
    pass_cli.add_argument("--key")
    check_cli = commands.add_parser("check", help="Verify one gate page and occupy quotas")
    check_cli.add_argument("input")
    check_cli.add_argument("--key")
    metrics = commands.add_parser("measurements", help="Read indicators for a released version")
    metrics.add_argument("generation", type=int)
    changes = commands.add_parser("deltas", help="Page through staged change metadata")
    changes.add_argument("--after", type=int, default=0)
    changes.add_argument("--ceiling", type=int)
    changes.add_argument("--limit", type=int, default=25)
    events = commands.add_parser("audit", help="Read the mutation trail")
    events.add_argument("--after", type=int, default=0)
    serve = commands.add_parser("serve", help="Start the standard-library HTTP service")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", default=8000, type=int)
    serve.add_argument("--seed", action="store_true")
    return root
