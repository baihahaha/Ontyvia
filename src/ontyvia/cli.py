"""Command line: ontyvia demo | serve | validate | discover"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import yaml

from ontyvia.errors import OntyviaError, ValidationFailed


def main():
    parser = argparse.ArgumentParser(prog="ontyvia", description="Operational ontology platform (prototype)")
    parser.add_argument("--project", type=Path, default=Path("examples/banking"), help="project folder")
    parser.add_argument("--state", type=Path, help="local state folder (default: var/<project>)")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="create the example data and publish its ontology")
    init.add_argument("--reset", action="store_true", help="delete this project's existing local state first")
    serve = sub.add_parser("serve", help="run the API and web UI on localhost")
    serve.add_argument("--port", type=int, default=8321)
    sub.add_parser("validate", help="check the project's ontology files without publishing")
    discover = sub.add_parser("discover", help="let the engineering agent draft a proposal")
    discover.add_argument("namespace")
    discover.add_argument("description")
    discover.add_argument("--document", action="append", default=[])
    discover.add_argument("--asset", action="append", default=[], help="source.asset")
    args = parser.parse_args()
    sys.path.insert(0, str(Path.cwd()))  # executors and functions are loaded from the project
    try:
        run(args)
    except ValidationFailed as e:
        for i in e.issues:
            print(f"{i.severity}: {i.element} {i.field}: {i.message} [{i.code}]", file=sys.stderr)
        sys.exit(f"error: {e}")
    except OntyviaError as e:
        sys.exit(f"error: {e}")


def run(args):
    from ontyvia.workspace import Workspace

    if args.command == "validate":
        from ontyvia.core.metamodel import Namespace
        from ontyvia.core.validation import validate

        issues = validate([Namespace.model_validate(yaml.safe_load(p.read_text()))
                           for p in sorted((args.project / "ontology").glob("*.yaml"))])
        if issues:
            raise ValidationFailed(f"{len(issues)} issue(s) found", issues)
        print("The ontology is valid.")
        return
    state = args.state or Path("var") / args.project.name
    marker = state / "ontyvia.db"
    if args.command == "init":
        if marker.exists() and not args.reset:
            raise OntyviaError(f"{state} already exists. Use --reset to start again.")
        if marker.exists():
            shutil.rmtree(state)
        elif state.exists() and any(state.iterdir()):
            raise OntyviaError(f"{state} is not an Ontyvia state folder; refusing to use it")
        try:
            Workspace(args.project, state).seed()
        except BaseException:
            shutil.rmtree(state, ignore_errors=True)
            raise
        print(f"Ready. Local state is in {state}.")
        return
    if not marker.exists():
        raise OntyviaError(f"{state} does not exist yet. Run: ontyvia --project {args.project} init")
    ws = Workspace(args.project, state)
    if args.command == "serve":
        import uvicorn

        from ontyvia.api.app import create_app

        ws.engine.recover()  # also fails early if the deployment is not valid
        print(f"Ontyvia is running at http://127.0.0.1:{args.port}")
        uvicorn.run(create_app(ws), host="127.0.0.1", port=args.port, log_level="warning")
    elif args.command == "discover":
        from ontyvia.ai.agent import RunRequest

        assets: dict[str, list[str]] = {}
        for a in args.asset:
            source, _, name = a.partition(".")
            assets.setdefault(source, []).append(name)
        requester = next(a for a in ws.actors.values() if "modeler" in a.roles)
        result = ws.engineer().run(RunRequest(namespace=args.namespace, description=args.description,
                                              documents=args.document, assets=assets), requester)
        print(json.dumps({k: v for k, v in result.items() if k != "steps"}, indent=2))


if __name__ == "__main__":
    main()
