"""`wf studio MODEL`: serve the Studio editor for one model file on the local machine."""
from __future__ import annotations

import sys
import threading
import webbrowser
from pathlib import Path


def cmd_studio(args) -> int:
    from wf import service  # imported lazily so `wf --help` stays fast

    model_path = Path(args.model)
    if model_path.exists() and not model_path.is_file():
        print(f"wf studio: not a model file: {model_path}", file=sys.stderr)
        return 2
    creating = not model_path.exists()
    if creating and model_path.suffix.lower() != ".json":
        print(f"wf studio: model file not found: {model_path}", file=sys.stderr)
        print("hint: to start a new model, name a .json file that does not exist yet", file=sys.stderr)
        return 2
    if not 0 <= args.port <= 65535:
        print("wf studio: --port must be between 0 and 65535", file=sys.stderr)
        return 2
    remote = not service.is_loopback(args.host)
    if remote and not args.i_understand_remote:
        print(f"wf studio: {args.host} is not a loopback address. The Studio is a single-user local tool: bound to "
              "another address it is protected only by its session token. Use the default 127.0.0.1 with an SSH "
              "tunnel, or pass --i-understand-remote to bind anyway.", file=sys.stderr)
        return 2
    pack_dirs = [Path(p) for p in (getattr(args, "packs", None) or [])]
    try:
        server = service.make_server(model_path, host=args.host, port=args.port, pack_dirs=pack_dirs,
                                     verbose=args.verbose)
    except OSError as exc:
        print(f"wf studio: cannot listen on {args.host}:{args.port}: {exc.strerror or exc}", file=sys.stderr)
        print("hint: pick another port with --port, or --port 0 for any free port", file=sys.stderr)
        return 5
    if remote:
        print(f"WARNING: listening on {args.host}, which is not a loopback address. The Host-header guard cannot "
              "protect a service bound this way: it is protected only by the session token, sent in clear text "
              "over HTTP. Anyone who can reach this port and learn the token can rewrite the model and start "
              "builds. The Studio is not meant to be exposed; prefer 127.0.0.1 and an SSH tunnel.", file=sys.stderr)
    if not (server.service.dist_dir / "index.html").is_file():
        print(f"note: the UI is not built ({server.service.dist_dir}/index.html is missing); "
              "run `npm install && npm run build` in studio/. The API is still served.", file=sys.stderr)
    url = server.url
    print(f"WaveForge Studio for {server.service.model_path}")
    if creating:
        print("  the file does not exist yet: the Studio offers the template gallery and creates it from your choice")
    print(f"  {url}   (Ctrl+C to stop)", flush=True)
    if not args.no_browser:
        threading.Timer(0.3, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\nstopping", file=sys.stderr)
    finally:
        server.server_close()
    return 0


def register(subparsers) -> None:
    p = subparsers.add_parser("studio", help="open the graphical editor for a model (local web service)")
    p.add_argument("model", help="model JSON file; it stays the single source of truth")
    p.add_argument("--port", type=int, default=8765, help="TCP port (default 8765; 0 = any free port)")
    p.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1, loopback only)")
    p.add_argument("--i-understand-remote", action="store_true",
                   help="allow --host to be a non-loopback address (the service is then protected only by its token)")
    p.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    p.add_argument("--verbose", action="store_true", help="log every request to stderr")
    p.set_defaults(func=cmd_studio)
