"""`wf mcp MODEL`: serve the tool kernel to an MCP client over stdio.

Off unless this command is started by a client. No network listener is opened; stdout carries
the protocol, so nothing else is printed there. ``wf.agent`` and the ``mcp`` SDK are imported
only when the command runs.
"""
from __future__ import annotations

import sys
from pathlib import Path


APPLY_MESSAGE = ("error: `wf mcp` no longer accepts --allow-apply: the MCP server never exposes apply_proposal, "
                 "generate, build or run. Proposals are applied with `wf agent apply MODEL ID --approve` or in the "
                 "Studio, where a person reviews the diff first.")


def cmd_mcp(args) -> int:
    if args.allow_apply:
        print(APPLY_MESSAGE, file=sys.stderr)
        return 2
    if not Path(args.model).is_file():
        print(f"error: model file not found: {args.model}", file=sys.stderr)
        return 2
    try:
        from wf.agent import mcp_server
    except ImportError as exc:
        print(f"error: the MCP server needs the `mcp` Python SDK ({exc})", file=sys.stderr)
        return 3
    from wf.agent.tools import SAFE_EFFECTS, ManifestError, ToolKernel
    try:
        # Never allow_apply and never an approval source: a client's call is not a person's approval.
        kernel = ToolKernel(args.model, read_only=args.read_only, allow_unpinned=args.allow_unpinned,
                            user_dir=args.user_dir, pack_dirs=[Path(p) for p in (args.packs or [])] or None,
                            caller="mcp")
    except ManifestError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    mode = "read-only" if args.read_only else "read and propose"
    print(f"wf mcp: serving {len(kernel.list_tools(SAFE_EFFECTS))} tools ({mode}) for project "
          f"{kernel.project.root} on stdio; apply, generate, build and run are not served", file=sys.stderr)
    try:
        mcp_server.run_stdio(kernel)
    except KeyboardInterrupt:
        pass
    return 0


def register(subparsers) -> None:
    import argparse
    p = subparsers.add_parser("mcp", help="serve the project tools to an MCP client over stdio (off unless started)")
    p.add_argument("model", help="model file; its directory is the project the tools are confined to")
    # Removed option, still parsed for one release so that an old client configuration gets a clear message.
    p.add_argument("--allow-apply", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--read-only", action="store_true", help="expose only read and compute tools (no proposals)")
    p.add_argument("--allow-unpinned", action="store_true",
                   help="start even if the tool definitions differ from the pinned manifest")
    p.add_argument("--user-dir", help="directory of user-owned code (default: <model dir>/user)")
    p.set_defaults(func=cmd_mcp)
