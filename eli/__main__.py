"""Console entry point. `python -m eli` and the `eli` script both call this.

Flags:
  --headless, -H   Run as a terminal REPL without any GUI.  Useful for
                   scripting, servers, and headless environments.
  --trust-agent <path> [--force]
                   Register a custom agent file as trusted (adds its SHA-256
                   hash to config/trusted_agents.json) then exit.
  --mcp-server     Run ELI as an MCP server on stdin/stdout, for other apps.
  --mcp-config [--allow-control]
                   Print the mcpServers entry to paste into another app's config.
  --license, --licence
                   Print the licence (AGPL-3.0 and its NOTICE) ELI ships under, then exit. Same
                   command in every download.
  --setup          Open the GUI with the model setup first.
  --help, -h       Print this, then exit.

Any other --option is refused and nothing starts: `eli --bundle legal` is another
ELI's command, and this program opened its own window as if nothing had been asked.
"""
from __future__ import annotations
import sys


# Every --option this program takes (Qt reads single-dash ones such as -platform itself).
_OPTIONS = frozenset({"--license", "--licence", "--mcp-server", "--mcp-config", "--allow-control",
                      "--trust-agent", "--force", "--headless", "--setup", "--help"})


def main() -> int:
    args = sys.argv[1:]

    if "--help" in args or "-h" in args:
        print(__doc__)
        return 0
    unknown = [a for a in args if a.startswith("--") and a.split("=", 1)[0] not in _OPTIONS]
    if unknown:
        print(f"ELI v2 does not take {', '.join(unknown)}; nothing was started. "
              f"Its options are listed by --help.", file=sys.stderr)
        return 2

    # ── Licence ───────────────────────────────────────────────────────────────
    # Before anything is imported or initialised: asking for the terms must work
    # on a broken install too.
    if "--license" in args or "--licence" in args:
        from eli.runtime.license_info import print_license
        return print_license()

    # ── ELI as an MCP server ──────────────────────────────────────────────────
    # Before any GUI/engine import: the protocol owns stdout.
    if "--mcp-server" in args:
        from eli.integrations.mcp.server import main as _mcp_main
        return _mcp_main()
    if "--mcp-config" in args:
        import json
        from eli.integrations.mcp.server import connection_config
        print(json.dumps(connection_config("--allow-control" in args), indent=2))
        return 0

    # ── Trust-agent utility ───────────────────────────────────────────────────
    if "--trust-agent" in args:
        idx = args.index("--trust-agent")
        if idx + 1 < len(args):
            from pathlib import Path
            from eli.cognition import agent_trust
            target = Path(args[idx + 1]).expanduser().resolve()
            if not target.exists():
                print(f"Error: file not found: {target}", file=sys.stderr)
                return 1
            # Goes through agent_trust so the CLI and the GUI write the SAME
            # provenance-carrying grant. It also scans first: approving code
            # without looking at it is what the old path did.
            force = "--force" in args
            result = agent_trust.grant(target, approved_by="cli", force=force)
            if not result.get("ok"):
                print(f"Refused to approve {target.name}:", file=sys.stderr)
                for problem in result.get("problems", []):
                    print(f"  - {problem}", file=sys.stderr)
                print("\nRe-run with --force if you wrote this code and understand "
                      "the findings.", file=sys.stderr)
                return 1
            scan = result.get("scan") or {}
            print(result.get("response", f"{target.name} approved."))
            print(f"  scan: {scan.get('verdict', '?')} (score {scan.get('score', 0)}/100)"
                  + ("" if scan.get("complete") else " — coverage partial"))
            return 0
        else:
            print("Error: --trust-agent requires a file path argument", file=sys.stderr)
            return 1

    # ── First-run/boot DB + machine-inventory bootstrap (idempotent) ─────────
    # Ensures the full schema exists and the app index is populated even when ELI
    # was not launched via install.sh (copied tree / portable bundle / bare run).
    try:
        from eli.core.init_data import bootstrap_once
        bootstrap_once()
    except Exception:
        import logging
        logging.getLogger("eli.boot").debug("boot bootstrap skipped", exc_info=True)

    # ── Headless REPL ────────────────────────────────────────────────────────
    if "--headless" in args or "-H" in args:
        from eli.cli.headless import run_headless
        return int(run_headless() or 0)

    # ── GUI (default) ────────────────────────────────────────────────────────
    from eli.gui.app import main as _gui_main
    return int(_gui_main() or 0)


if __name__ == "__main__":
    raise SystemExit(main())
