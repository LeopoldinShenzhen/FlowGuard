"""CLI for the local synthetic desk, receipt checks and MCP operator tasks."""

import argparse
import json
import sys
from pathlib import Path

from cryptography.exceptions import InvalidSignature

from .demo import FAULTS, demo_session
from .engine import Engine
from .ledger import Ledger
from .service import create_server, expense_spec, expense_tool
from .signing import issue_approval, keypair, public_key, publish, verify


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="flowguard", description=__doc__)
    parser.add_argument("--state", type=Path, default=Path(".flowguard"))
    commands = parser.add_subparsers(dest="cmd", required=True)
    demo = commands.add_parser("demo", help="Run a local, synthetic expense submission")
    demo.add_argument("--drift", action="store_true")
    demo.add_argument("--fault", choices=FAULTS, default="none")
    demo.add_argument("--receipt", type=Path)
    approve = commands.add_parser("approve", help="Sign one request as the offline demo operator")
    approve.add_argument("--key", required=True, type=Path)
    approve.add_argument("--ttl", type=int, default=300)
    for command in (demo, approve):
        command.add_argument("--operation-id", required=True)
        command.add_argument("--target", default="E-017")
        command.add_argument("--amount", default="19.50")
        command.add_argument("--memo", default="Rail ticket")
    check = commands.add_parser("verify", help="Verify a receipt against a trusted public key")
    check.add_argument("receipt", type=Path)
    check.add_argument("--public-key", type=Path, required=True)
    status = commands.add_parser("status")
    status.add_argument("operation_id")
    serve = commands.add_parser("serve", help="Start the MCP stdio server")
    serve.add_argument("--approver", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "verify":
            body = verify(
                public_key(args.public_key),
                "receipt",
                json.loads(args.receipt.read_text(encoding="utf-8")),
            )
            result = {"signature": "valid", "body": body}
        elif args.cmd == "status":
            result = Ledger(args.state / "operations.sqlite3").status(args.operation_id) or {
                "state": "unknown"
            }
        elif args.cmd == "serve":
            create_server(args.state, args.approver, [expense_tool(args.state)]).run(
                transport="stdio"
            )
            return 0
        else:
            params = {
                key: getattr(args, key) for key in ("operation_id", "target", "amount", "memo")
            }
            spec = expense_spec()
            fingerprint = spec.fingerprint(params)
            if args.cmd == "approve":
                key = keypair(args.key)
                publish(key, args.key.with_suffix(".pub"))
                result = issue_approval(key, fingerprint, args.ttl)
            else:
                if args.receipt and args.receipt.parent.resolve() == args.state.resolve():
                    args.state.mkdir(parents=True, exist_ok=True, mode=0o700)
                if args.receipt and (
                    args.receipt.exists()
                    or args.receipt.is_symlink()
                    or not args.receipt.parent.is_dir()
                    or args.receipt.resolve()
                    in {
                        (args.state / name).resolve()
                        for name in (
                            "operations.sqlite3",
                            "expenses.sqlite3",
                            "receipt.key",
                            "receipt.pub",
                        )
                    }
                ):
                    raise ValueError("Choose a new receipt path under an existing directory")
                engine = Engine(args.state)
                with demo_session(args.state, drift=args.drift, fault=args.fault) as (
                    browser,
                    _,
                    read,
                ):
                    result = engine.run(spec, params, browser, read, authorize=fingerprint.__eq__)
                if args.receipt and "receipt" in result:
                    with args.receipt.open("x", encoding="utf-8") as file:
                        json.dump(result["receipt"], file, indent=2)
    except (
        InvalidSignature,
        RuntimeError,
        PermissionError,
        KeyError,
        TypeError,
        ValueError,
        OSError,
    ) as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 2 if result.get("status") == "pending" else 0
