"""sca_corba with a second, independent ORB: a JacORB (Java) client drives the omniORB (C++)
server generated for examples/sca_showcase.

The client is the Maven project tests/sca_corba/jacorb_client: the JacORB IDL compiler compiles
the IDL of the generated tree (gen/sca/idl and gen/sca_corba/idl), then the client reads the IOR
file of the server and calls, through JacORB: identifier, query, configure, start/stop of one
component, three requests that must be refused with their CF user exception, and releaseObject.
With the framework facade (WP-G) it also lists the domain profile through CF::FileManager, and a
Java CosEventComm::PushConsumer, connected to ODM_Channel through CosEventChannelAdmin, receives
the ComponentChangeEventType ADDED of application.initialize.

Skipped with the reason when java, mvn or the omniORB build tools are missing, or when Maven
cannot download the JacORB artifacts. Maven's local repository is $WF_MAVEN_REPO when set,
otherwise Maven's default (~/.m2/repository); once filled, Maven runs offline.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from corba_support import SHOWCASE_MODEL, Server, build_targets, configure, generate, missing_build_tools, steps

PROJECT = Path(__file__).resolve().parent / "jacorb_client"
SERVER = "scashowcase_corba_server"
FRAMES = 300

# Maven output that means "could not download", not "the project is wrong".
_OFFLINE_MARKERS = ("Could not resolve", "could not be resolved", "Cannot access", "Could not transfer",
                    "Unknown host", "Connection refused", "Network is unreachable", "has not been downloaded")


def maven_command() -> str | None:
    for candidate in (os.environ.get("WF_MVN"), shutil.which("mvn"), "/opt/maven/bin/mvn"):
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def build_client(mvn: str, project: Path, out: Path) -> tuple[Path, str]:
    """Compile the IDL and the client; returns the Java classpath. Skips when Maven cannot download."""
    cmd = [mvn, "-B", "-q", f"-Dwf.sca.idl={out / 'gen/sca/idl'}", f"-Dwf.corba.idl={out / 'gen/sca_corba/idl'}",
           "compile", "dependency:build-classpath", "-Dmdep.outputFile=target/classpath.txt"]
    framework = out / "gen/sca/framework/idl"
    if (framework / "CF_framework.idl").is_file():   # WP-G: CF::FileManager for the client
        cmd[3:3] = [f"-Dwf.framework.idl={framework}", f"-Dwf.extra.idl={framework / 'CF_framework.idl'}"]
    if os.environ.get("WF_MAVEN_REPO"):
        cmd.insert(1, f"-Dmaven.repo.local={os.environ['WF_MAVEN_REPO']}")
    done = subprocess.run(cmd[:1] + ["-o"] + cmd[1:], cwd=project, capture_output=True, text=True, timeout=900)
    if done.returncode != 0:      # first run: nothing in the local repository yet
        done = subprocess.run(cmd, cwd=project, capture_output=True, text=True, timeout=900)
    if done.returncode != 0 and any(m in done.stdout + done.stderr for m in _OFFLINE_MARKERS):
        pytest.skip("Maven cannot download the JacORB artifacts: " + (done.stdout + done.stderr)[-600:])
    assert done.returncode == 0, done.stdout[-6000:] + done.stderr[-3000:]
    classpath = (project / "target/classpath.txt").read_text().strip()
    return project / "target/classes", classpath


def test_jacorb_client_drives_the_omniorb_server(tmp_path):
    reason = missing_build_tools()
    if reason:
        pytest.skip(reason)
    java, mvn = shutil.which("java"), maven_command()
    if java is None or shutil.which("javac") is None:
        pytest.skip("java/javac is not installed")
    if mvn is None:
        pytest.skip("Maven (mvn) is not installed")
    if not SHOWCASE_MODEL.is_file():
        pytest.skip("examples/sca_showcase is not in this checkout")

    out, build, project = tmp_path / "out", tmp_path / "build", tmp_path / "jacorb_client"
    done = generate(SHOWCASE_MODEL, "host_linux", out)
    assert done.returncode == 0, done.stdout + done.stderr
    shutil.copytree(PROJECT, project, ignore=shutil.ignore_patterns("target"))
    classes, classpath = build_client(mvn, project, out)

    conf = configure(out, build, SHOWCASE_MODEL.parent / "user", strict=True)
    assert conf.returncode == 0, conf.stdout[-4000:] + conf.stderr[-4000:]
    made = build_targets(build, [SERVER])
    assert made.returncode == 0, made.stdout[-8000:] + made.stderr[-4000:]

    server = Server(build / SERVER, tmp_path / "run")
    try:
        server.wait_ready()
        client = subprocess.run([java, "-cp", f"{classes}{os.pathsep}{classpath}", "wfinterop.JacorbInteropClient",
                                 str(server.ior_file), "--frames", str(FRAMES)],
                                capture_output=True, text=True, timeout=180, cwd=server.workdir)
        code = server.wait_exit()
    finally:
        server.close()
    assert client.returncode == 0, client.stdout + client.stderr + server.output()
    assert client.stdout.rstrip().splitlines()[-1] == "RESULT ok", client.stdout
    log = steps(client.stdout)
    assert all(verdict == "ok" for verdict, _ in log.values()), client.stdout
    assert re.search(r"through org\.jacorb\.orb\.ORB \(JacORB 3\.", log["resolve application"][1])
    assert log["application.identifier"][1] == "ScaShowcase.apu_main"
    assert log["application.components"][1] == "radio(device) ctl(application) modem(application)"
    assert log[f"configure modem.total_frames={FRAMES}"][1].startswith(f"query returns {FRAMES}")
    assert log["configure unknown property of modem"][1].startswith(
        "refused as expected: CF::PropertySet::InvalidConfiguration")
    assert log["query unknown property of modem"][1].startswith("refused as expected: CF::UnknownProperties")
    assert log["getProvidesPorts with an unknown port on modem"][1] == \
        "refused as expected: CF::PortAccessor::InvalidPort"
    assert log["wait for traffic"][1].startswith(f"modem.frames_ok={FRAMES} ")
    assert log["modem.stop"][1] == "started=false" and log["modem.start again"][1] == "started=true"
    if (out / "gen/sca_corba/include/wf_corba/framework.hpp").is_file():   # WP-G
        assert log["FileManager.list /domain/*.sad.xml"][1].startswith("ScaShowcase.sad.xml (")
        # a Java PushConsumer (DSI) on ODM_Channel through CosEventChannelAdmin (DII)
        assert log["ODM_Channel connect_push_consumer"][1].startswith("for_consumers, obtain_push_supplier, "
                                                                      "connect_push_consumer")
        assert log["connect_push_consumer again"][1] == "refused as expected: CosEventChannelAdmin::AlreadyConnected"
        assert log["ODM_Channel event"][1] == ("ComponentChangeEventType ADDED ScaShowcase.apu_main "
                                               "(APPLICATION_MANAGER_COMPONENT) from ScaShowcase.apu_main")
        assert log["ODM_Channel disconnect_push_supplier"][1] == "1 event(s) received"
        assert "event channels: 1 event(s) pushed to remote consumers, 0 failed, 0 dropped" in server.output()
    assert code == 0, server.output()
    result = server.result()
    assert result["status"] == "ok" and result["heap_violations"] == 0, result
    assert result["instances"]["modem"]["properties"]["frames_ok"] == FRAMES
