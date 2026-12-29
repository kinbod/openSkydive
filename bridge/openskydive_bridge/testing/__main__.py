"""CLI helpers for configured testing cases and offline report uploads.

Usage:
  python -m openskydive_bridge.testing validate path/to/cases.yaml
  python -m openskydive_bridge.testing run --request request.json --queue DIR
  python -m openskydive_bridge.testing upload --queue DIR --base-url URL
The project token is read from OPENSKYDIVE_BACKEND_TOKEN, never from the command line.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from pathlib import Path

from .case_model import CaseValidationError, load_cases
from .report import ReportQueue, Uploader


def _utf8_streams() -> None:
    """Write what the desktop parses, whatever this console's own codepage is.

    A Windows left in a legacy codepage gives a redirected stdout GBK, and a report quoting a page with an
    emoji in it then raises on the way out: the run had passed, and the caller saw a crash and no JSON.
    Saying it here, at the one place that knows these lines are a machine-readable stream, covers the CLI
    for whoever starts it.
    """
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):  # a stream that will not be reconfigured is not worth dying over
            stream.reconfigure(encoding="utf-8", errors="replace")


def _validate(path: Path) -> int:
    try:
        cases = load_cases(path.read_text(encoding="utf-8"))
    except (OSError, CaseValidationError) as error:
        print(f"{path}: {error}", file=sys.stderr)
        return 1
    print(json.dumps([{"id": case.id, "name": case.name, "steps": len(case.steps)} for case in cases], ensure_ascii=False))
    return 0


def _upload(args: argparse.Namespace) -> int:
    token = os.environ.get("OPENSKYDIVE_BACKEND_TOKEN", "").strip()
    if not token:
        print("OPENSKYDIVE_BACKEND_TOKEN is not set", file=sys.stderr)
        return 2
    queue = ReportQueue(args.queue)
    if args.run:
        report = queue.load(args.run)
        store = queue.store_for(args.run)
        uploader = Uploader(args.base_url, token, retries=args.retries)
        result = uploader.upload_run(report, store)
        queue.mark_uploaded(args.run)
        print(json.dumps({"run_id": result.run_id, "artifacts": result.artifacts, "attempts": result.attempts}))
        return 0
    uploader = Uploader(args.base_url, token, retries=args.retries)
    results = uploader.upload_pending(queue)
    print(json.dumps([{"run_id": result.run_id, "artifacts": result.artifacts} for result in results]))
    return 0


def _run(args: argparse.Namespace) -> int:
    from .runner import run_session

    try:
        request = json.loads(args.request.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(json.dumps({"ok": False, "error": f"could not read request: {error}"}), flush=True)
        return 2
    token = request.pop("token", None)
    if token and not os.environ.get("OPENSKYDIVE_BACKEND_TOKEN"):
        os.environ["OPENSKYDIVE_BACKEND_TOKEN"] = str(token)
    def progress(event: dict) -> None:
        print(json.dumps({"event": event}, ensure_ascii=False, default=str), flush=True)

    try:
        result = run_session(request, args.queue, events=progress)
    except Exception as error:
        print(json.dumps({"ok": False, "error": f"{type(error).__name__}: {error}", "summary": f"{type(error).__name__}: {error}"}), flush=True)
        return 1
    print(json.dumps(result, ensure_ascii=False, default=str), flush=True)
    if not result.get("ok"):
        return 1
    # A run that completed with failing cases is a failing test run. The desktop reads the JSON either way; a
    # script asking "did the cases pass?" only ever sees this number.
    return 0 if result.get("status") == "completed" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="openskydive-testing", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    validate = sub.add_parser("validate", help="parse and validate a YAML case file")
    validate.add_argument("file", type=Path)
    run = sub.add_parser("run", help="run one configured/exploratory testing session")
    run.add_argument("--request", type=Path, required=True)
    run.add_argument("--queue", type=Path, required=True)
    upload = sub.add_parser("upload", help="upload pending local reports to the backend")
    upload.add_argument("--queue", type=Path, required=True)
    upload.add_argument("--base-url", required=True)
    upload.add_argument("--run", help="upload only this run id")
    upload.add_argument("--retries", type=int, default=3)
    args = parser.parse_args(argv)
    _utf8_streams()
    if args.command == "validate":
        return _validate(args.file)
    if args.command == "run":
        return _run(args)
    return _upload(args)


if __name__ == "__main__":
    raise SystemExit(main())
