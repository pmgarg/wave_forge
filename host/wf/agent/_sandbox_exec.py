"""Launcher of the isolated tool runner (WF-SEC-02). Standard library only; run as ``python -I THIS SPEC``.

It runs in a fresh, single-threaded process: it lowers the resource limits, moves into a new network
namespace with only a loopback interface (unless the spec allows the network), changes to the confined
working directory and replaces itself with the allowed program (``execve`` with an explicit argument list
and environment: no shell). If an isolation step fails it exits 126 with one line on stderr: fail closed.
"""
import json
import os
import resource
import socket
import struct
import sys

EXIT_ISOLATION = 126


def _fail(message: str) -> None:
    sys.stderr.write(f"wf-runner: isolation unavailable: {message}\n")
    sys.stderr.flush()
    os._exit(EXIT_ISOLATION)


def _limits(spec: dict) -> None:
    names = {"cpu_s": resource.RLIMIT_CPU, "as_bytes": resource.RLIMIT_AS, "fsize_bytes": resource.RLIMIT_FSIZE,
             "nproc": resource.RLIMIT_NPROC, "nofile": resource.RLIMIT_NOFILE, "core_bytes": resource.RLIMIT_CORE}
    for key, value in spec.get("limits", {}).items():
        if key not in names or value is None:
            continue
        soft, hard = resource.getrlimit(names[key])
        value = int(value)
        new_hard = value if hard == resource.RLIM_INFINITY or value < hard else hard
        try:
            resource.setrlimit(names[key], (min(value, new_hard), new_hard))
        except (ValueError, OSError) as exc:
            _fail(f"setrlimit {key}: {exc}")


def _loopback_up() -> None:
    SIOCGIFFLAGS, SIOCSIFFLAGS, IFF_UP = 0x8913, 0x8914, 0x1
    import fcntl
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        req = struct.pack("16sh", b"lo", 0)
        flags = struct.unpack("16sh", fcntl.ioctl(s.fileno(), SIOCGIFFLAGS, req))[1]
        fcntl.ioctl(s.fileno(), SIOCSIFFLAGS, struct.pack("16sh", b"lo", flags | IFF_UP))


def _deny_network() -> str:
    if not hasattr(os, "unshare"):
        _fail("os.unshare is not available (Python 3.12 or later on Linux is needed)")
    uid, gid = os.getuid(), os.getgid()
    try:
        os.unshare(os.CLONE_NEWNET)
        how = "netns"
    except OSError:
        try:
            os.unshare(os.CLONE_NEWUSER | os.CLONE_NEWNET)
            how = "userns+netns"
            # Keep the caller's ids so files the program creates are owned as before.
            with open("/proc/self/setgroups", "w") as f:
                f.write("deny")
            with open("/proc/self/uid_map", "w") as f:
                f.write(f"{uid} {uid} 1")
            with open("/proc/self/gid_map", "w") as f:
                f.write(f"{gid} {gid} 1")
        except OSError as exc:
            _fail(f"cannot create a network namespace: {exc}")
    try:
        _loopback_up()
    except OSError:
        pass      # no loopback: the program still has no route out, which is what matters
    return how


def main() -> None:
    try:
        spec = json.loads(sys.argv[1])
    except (IndexError, ValueError):
        _fail("bad launcher spec")
    _limits(spec)
    if spec.get("network") == "deny":
        _deny_network()
    try:
        os.chdir(spec["cwd"])
    except OSError as exc:
        _fail(f"cannot enter the working directory: {exc}")
    argv = spec["argv"]
    try:
        os.execve(argv[0], argv, spec["env"])
    except OSError as exc:
        sys.stderr.write(f"wf-runner: cannot start {os.path.basename(argv[0])}: {exc}\n")
        os._exit(127)


if __name__ == "__main__":
    main()
