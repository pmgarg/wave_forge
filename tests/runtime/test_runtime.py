"""Builds the WaveForge C runtime with CMake and runs its CTest suite.

Every test configures its own build directory under pytest's temporary directory (or under
``WF_RUNTIME_TEST_BUILD_ROOT`` when that is set), so nothing is written into the repository.
A test is skipped, with the reason, when a tool it needs is not installed.

    python3 -m pytest tests/runtime -q
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
RUNTIME = REPO / "runtime"
FREERTOS = REPO / "third_party" / "freertos"

PORTABLE_TESTS = {"test_pool", "test_context", "test_conn", "test_ingress", "test_app", "test_sca", "test_verdict"}
PORTABLE_TESTS |= {"test_time"}   # WINNF-TIME: time service and one-shot / absolute timers
PORTABLE_TESTS |= {"test_events"}   # WP-B: event channels and log service
PORTABLE_TESTS |= {"test_time_stamps"}   # WINNF-TIME2: nanosecond send stamps
PORTABLE_TESTS |= {"test_loan_tag"}   # FIX-RT R14: stale loan handles refused
PORTABLE_TESTS |= {"test_ctl"}   # WP-F: control plane between CPU domains (wf/wf_ctl.h)
PORTABLE_TESTS |= {"test_conn_retarget"}   # FIX-SCA S-08: connections pointed at another port at run time
PORTABLE_TESTS |= {"test_component_stop"}   # STOP-BUG: failed component stops, release after one
PORTABLE_TESTS |= {"test_remote_lock"}   # FIX-RT R15: REMOTE encode and send outside the short lock
PORTABLE_TESTS |= {"test_log_lock"}   # FIX-RT R15: wf_log formats outside the console lock
# test_verdict reports a failed run: its process must exit with 1 although wf_main returns 0.
EXPECTED_EXIT = {"test_verdict": 1}
POSIX_TESTS = PORTABLE_TESTS | {"test_shm_ring", "test_unix_socket", "test_sca_remote", "test_heap_guard", "test_signal"}
POSIX_TESTS |= {"test_time_shared"}   # WINNF-TIME2: time table shared between processes (fork), sync estimator
POSIX_TESTS |= {"test_peer_liveness", "test_log_console"}   # FIX-RT: R20 peer liveness, n5 log console
FREERTOS_TESTS = {f"{name}_freertos" for name in PORTABLE_TESTS} | {"test_freertos_sim", "test_signal_freertos"}
# Regression tests for the findings of docs/review/02 are added by their own work package.
REVIEW_PREFIX = "test_review02_"


def assert_posix_tests_only(passed: set[str]) -> None:
    """Every POSIX test ran and passed, and nothing else did except the review regression tests."""
    assert POSIX_TESTS <= passed, f"missing: {sorted(POSIX_TESTS - passed)}"
    extra = {name for name in passed - POSIX_TESTS if not name.startswith(REVIEW_PREFIX)}
    extra = {name for name in extra if not name.endswith("_baremetal") and name != "test_baremetal"}   # BAREMETAL
    assert not extra, f"unexpected tests in this configuration: {sorted(extra)}"

ALLOCATORS = ("malloc", "calloc", "realloc", "free", "aligned_alloc", "posix_memalign", "memalign", "valloc",
              "strdup", "strndup", "asprintf", "vasprintf")
WARNINGS = ["-std=c11", "-Wall", "-Wextra", "-Wpedantic", "-Wshadow", "-Wconversion", "-Werror"]


def need_tools(*tools: str) -> None:
    missing = [tool for tool in tools if shutil.which(tool) is None]
    if missing:
        pytest.skip(f"tool(s) not installed: {', '.join(missing)}")


def run(cmd, *, cwd=None, env=None, timeout=900) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, timeout=timeout, capture_output=True, text=True)


def tail(proc: subprocess.CompletedProcess, lines: int = 80) -> str:
    text = (proc.stdout or "") + (proc.stderr or "")
    return "\n".join(text.splitlines()[-lines:])


def freertos_fetched() -> bool:
    return (FREERTOS / "tasks.c").is_file() and (FREERTOS / "portable/ThirdParty/GCC/Posix/port.c").is_file()


@pytest.fixture(scope="module")
def build_root(tmp_path_factory) -> Path:
    override = os.environ.get("WF_RUNTIME_TEST_BUILD_ROOT")
    if override:
        root = Path(override)
        root.mkdir(parents=True, exist_ok=True)
        return root
    return tmp_path_factory.mktemp("wf_runtime")


def configure_and_build(build: Path, *options: str, env: dict | None = None) -> None:
    need_tools("cmake", "ninja")
    if build.exists():
        shutil.rmtree(build)
    proc = run(["cmake", "-S", RUNTIME, "-B", build, "-G", "Ninja", *options], env=env)
    assert proc.returncode == 0, f"cmake configure failed\n{tail(proc)}"
    proc = run(["cmake", "--build", build], env=env)
    assert proc.returncode == 0, f"build failed\n{tail(proc)}"
    assert "warning:" not in proc.stdout + proc.stderr, f"the runtime must build without warnings\n{tail(proc)}"


def ctest(build: Path, env_extra: dict | None = None) -> tuple[set[str], set[str]]:
    """Run ctest; return (passed, failed) test names."""
    need_tools("ctest")
    env = dict(os.environ)
    env.update(env_extra or {})
    proc = run(["ctest", "--output-on-failure", "--timeout", "600"], cwd=build, env=env, timeout=1800)
    out = proc.stdout + proc.stderr
    passed = set(re.findall(r"Test\s+#\d+:\s+(\S+)\s+\.+\s+Passed", out))
    failed = set(re.findall(r"Test\s+#\d+:\s+(\S+)\s+\.+\s*\*\*\*\s*\S+", out))
    assert proc.returncode == 0 and not failed, f"ctest failed: {sorted(failed)}\n{tail(proc, 200)}"
    assert re.search(r"100% tests passed, 0 tests failed out of \d+", out), tail(proc)
    return passed, failed


def sanitizer_usable(build_root: Path, flag: str) -> str | None:
    """Return None when a program built with -fsanitize=<flag> runs here, else the reason."""
    probe = build_root / f"probe_{flag.replace(',', '_')}"
    probe.mkdir(parents=True, exist_ok=True)
    src = probe / "probe.c"
    src.write_text("#include <pthread.h>\nstatic void *f(void *a) { return a; }\n"
                   "int main(void) { pthread_t t; pthread_create(&t, 0, f, 0); pthread_join(t, 0); return 0; }\n")
    exe = probe / "probe"
    proc = run(["gcc", f"-fsanitize={flag}", "-pthread", src, "-o", exe])
    if proc.returncode != 0:
        return f"gcc cannot link -fsanitize={flag} (runtime library not installed)"
    proc = run([exe], timeout=60)
    if proc.returncode != 0:
        return f"a -fsanitize={flag} program does not run on this host: {tail(proc, 3)}"
    return None


# ---------------------------------------------------------------------------------------
# default build: POSIX platform, plus the FreeRTOS simulator when the kernel was fetched
# ---------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def default_build(build_root: Path) -> Path:
    need_tools("gcc", "cmake", "ninja", "ctest")
    build = build_root / "default"
    configure_and_build(build)
    return build


def test_posix_suite(default_build: Path) -> None:
    passed, _ = ctest(default_build)
    assert POSIX_TESTS <= passed, f"missing: {sorted(POSIX_TESTS - passed)}"


def test_freertos_simulator_suite(default_build: Path) -> None:
    if not freertos_fetched():
        pytest.skip("third_party/freertos is absent: run third_party/fetch_freertos.sh to build the simulator platform")
    # The module-scoped build already contains the FreeRTOS variants; run just those.
    proc = run(["ctest", "--output-on-failure", "--timeout", "600", "-R", "freertos"], cwd=default_build, timeout=1800)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, tail(proc, 200)
    passed = set(re.findall(r"Test\s+#\d+:\s+(\S+)\s+\.+\s+Passed", out))
    assert FREERTOS_TESTS <= passed, f"missing: {sorted(FREERTOS_TESTS - passed)}"


def test_posix_only_configuration(build_root: Path) -> None:
    """The runtime must build and pass without the FreeRTOS kernel (a fresh clone has none)."""
    need_tools("gcc", "cmake", "ninja", "ctest")
    build = build_root / "posix_only"
    configure_and_build(build, f"-DWF_FREERTOS_DIR={build_root / 'no-such-dir'}")
    passed, _ = ctest(build)
    assert_posix_tests_only(passed)


def test_runtime_objects_do_not_reference_the_allocator(default_build: Path) -> None:
    """No first-party runtime object may reference malloc and friends (the guard wrappers aside)."""
    need_tools("nm")
    objects = [default_build / "libwf_runtime.a"]
    objects += [p for p in (default_build / "CMakeFiles").rglob("*.o")
                if "wf_freertos_kernel" not in str(p) and "wf_runtime.dir" not in str(p)]
    assert (default_build / "libwf_runtime.a").is_file()
    assert any("wf_osal_posix" in str(p) for p in objects)
    offenders = []
    for obj in objects:
        proc = run(["nm", "-u", obj])
        assert proc.returncode == 0, tail(proc)
        for line in proc.stdout.splitlines():
            parts = line.split()
            if parts and parts[-1].split("@")[0] in ALLOCATORS:
                offenders.append(f"{obj.name}: {parts[-1]}")
    assert not offenders, offenders


def test_runtime_sources_do_not_call_the_allocator() -> None:
    pattern = re.compile(r"(?<![A-Za-z0-9_])(" + "|".join(ALLOCATORS) + r")\s*\(")
    offenders = []
    for folder in ("src", "platform", "transports"):
        for path in sorted((RUNTIME / folder).rglob("*.[ch]")):
            if path.name in ("wf_heap_guard.c", "FreeRTOSConfig.h"):
                continue            # the wrappers themselves; third-party configuration macros
            text = re.sub(r"/\*.*?\*/", "", path.read_text(), flags=re.S)
            text = re.sub(r"//[^\n]*", "", text)
            text = re.sub(r'"(?:\\.|[^"\\])*"', '""', text)
            for match in pattern.finditer(text):
                offenders.append(f"{path.relative_to(REPO)}: {match.group(1)}")
    assert not offenders, offenders


# ---------------------------------------------------------------------------------------
# backward compatibility of wf.h: code written before fields were appended
# ---------------------------------------------------------------------------------------
OLD_STYLE_C = """\
#include "wf/wf.h"
/* Written against the header as it was before kinds, the connection table and the device
 * state fields were appended: positional property rows, no new field anywhere. */
static wf_status q(void *self, uint32_t i, void *v, size_t cap, size_t *n)
{ (void)self; (void)i; if (cap < 4u) return WF_INVALID; *(uint32_t *)v = 7u; *n = 4u; return WF_OK; }
static wf_status c(void *self, uint32_t i, const void *v, size_t n)
{ (void)self; (void)i; (void)v; (void)n; return WF_OK; }
static const wf_component_ops ops = { .configure = c, .query = q };
static const wf_property_desc props[2] = {
    {"gain", WF_T_U32, false, (uint32_t)sizeof(uint32_t)},
    {"count", WF_T_U32, true, (uint32_t)sizeof(uint32_t)},
};
static wf_component comp = {
    .identifier = "a", .component_type = "A", .kind = WF_KIND_APPLICATION, .ops = &ops, .self = 0,
    .properties = props, .property_count = 2, .state = WF_STATE_NEW,
};
static wf_component *comps[] = { &comp };
wf_app app = { .name = "old", .components = comps, .count = 1, .stop_requested = 0 };

int wf_main(int argc, char **argv)
{
    uint32_t v = 3u;
    size_t n = 0u;
    wf_conn_stats cs = {0};
    (void)argc; (void)argv; (void)cs;
    if (wf_runtime_init() != WF_OK) return 2;
    if (wf_app_initialize(&app) != WF_OK) return 3;
    if (wf_app_configure(&app, "a", "gain", &v, sizeof v) != WF_OK) return 4;
    if (wf_app_configure(&app, "a", "count", &v, sizeof v) != WF_INVALID) return 5;   /* read-only */
    if (wf_app_query(&app, "a", "count", &v, sizeof v, &n) != WF_OK || v != 7u) return 6;
    if (wf_app_start(&app) != WF_OK || comp.state != WF_STATE_RUNNING) return 7;
    if (wf_app_stop(&app) != WF_OK) return 8;
    if (wf_app_release(&app) != WF_OK || comp.state != WF_STATE_RELEASED) return 9;
    if (wf_app_query(&app, "a", "count", &v, sizeof v, &n) != WF_OK) return 10;        /* still readable */
    wf_write_line("OLD_STYLE ok", 12);
    wf_runtime_shutdown();
    return 0;
}
"""

OLD_STYLE_CPP = """\
#include "wf/wf.h"
static const wf_property_desc props[] = { {"gain", WF_T_U32, false, 4u}, {"count", WF_T_U32, true, 4u} };
static wf_component comp = { "a", "A", WF_KIND_APPLICATION, nullptr, nullptr, props, 2, WF_STATE_NEW };
static wf_component *comps[] = { &comp };
static wf_app app = { "old", comps, 1, 0 };
int use() { return static_cast<int>(app.count + comp.property_count + props[0].bytes); }
"""


def test_tables_written_before_the_appended_fields_compile_and_behave_the_same(default_build: Path, build_root: Path) -> None:
    """Generated code of earlier versions: -Wextra -Werror, positional rows, no new field."""
    need_tools("gcc")
    work = build_root / "old_style"
    work.mkdir(parents=True, exist_ok=True)
    src = work / "old_style.c"
    src.write_text(OLD_STYLE_C)
    flags = ["-std=c11", "-Wall", "-Wextra", "-Wpedantic", "-Werror", "-I", RUNTIME / "include"]
    posix_objects = [p for p in (default_build / "CMakeFiles").rglob("*.o")
                     if "wf_osal_posix_obj" in str(p) or "wf_main_posix_obj" in str(p)]
    assert len(posix_objects) == 2, posix_objects
    exe = work / "old_style"
    proc = run(["gcc", *flags, src, *posix_objects, default_build / "libwf_runtime.a", "-pthread", "-lrt", "-o", exe])
    assert proc.returncode == 0, tail(proc)
    proc = run([exe], timeout=60)
    assert proc.returncode == 0, f"exit code {proc.returncode}\n{tail(proc)}"
    assert "OLD_STYLE ok\n" in proc.stdout
    if shutil.which("g++"):
        cpp = work / "old_style.cpp"
        cpp.write_text(OLD_STYLE_CPP)
        proc = run(["g++", "-std=c++17", "-Wall", "-Wextra", "-Wpedantic", "-Werror", "-I", RUNTIME / "include",
                    "-c", cpp, "-o", work / "old_style_cpp.o"])
        assert proc.returncode == 0, tail(proc)


# ---------------------------------------------------------------------------------------
# sanitizers (POSIX platform)
# ---------------------------------------------------------------------------------------
def test_address_and_undefined_sanitizers(build_root: Path) -> None:
    need_tools("gcc", "cmake", "ninja", "ctest")
    reason = sanitizer_usable(build_root, "address,undefined")
    if reason:
        pytest.skip(reason)
    build = build_root / "asan"
    configure_and_build(build, "-DWF_SANITIZE=address")
    passed, _ = ctest(build, {"ASAN_OPTIONS": "detect_leaks=1", "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1"})
    assert_posix_tests_only(passed)


def test_thread_sanitizer(build_root: Path) -> None:
    need_tools("gcc", "cmake", "ninja", "ctest")
    reason = sanitizer_usable(build_root, "thread")
    if reason:
        pytest.skip(reason)
    build = build_root / "tsan"
    configure_and_build(build, "-DWF_SANITIZE=thread")
    passed, _ = ctest(build, {"TSAN_OPTIONS": "halt_on_error=0"})
    assert_posix_tests_only(passed)


# ---------------------------------------------------------------------------------------
# cross compilation
# ---------------------------------------------------------------------------------------
def test_cross_compiles_for_aarch64_linux(build_root: Path) -> None:
    need_tools("aarch64-linux-gnu-gcc", "cmake", "ninja")
    build = build_root / "aarch64"
    env = dict(os.environ, CC="aarch64-linux-gnu-gcc")
    configure_and_build(build, "-DCMAKE_SYSTEM_NAME=Linux", "-DCMAKE_SYSTEM_PROCESSOR=aarch64",
                        "-DCMAKE_C_FLAGS=-Werror", env=env)
    exe = build / "tests" / "test_conn"
    assert exe.is_file()
    if shutil.which("file"):
        assert "aarch64" in run(["file", exe]).stdout
    # Run the suite under user-mode emulation when it is available; compiling is the requirement.
    sysroot = Path("/usr/aarch64-linux-gnu")
    if shutil.which("qemu-aarch64") and (sysroot / "lib" / "ld-linux-aarch64.so.1").exists():
        env_run = dict(os.environ, QEMU_LD_PREFIX=str(sysroot))
        for name in sorted(POSIX_TESTS):
            proc = run(["qemu-aarch64", build / "tests" / name], env=env_run, timeout=600)
            assert proc.returncode == EXPECTED_EXIT.get(name, 0), f"{name} failed under qemu-aarch64\n{tail(proc)}"


def test_core_compiles_for_cortex_r5(build_root: Path) -> None:
    """The OS-neutral core must compile for the bare-metal RPU compiler (compile only)."""
    need_tools("arm-none-eabi-gcc")
    out = build_root / "cortex_r5"
    out.mkdir(parents=True, exist_ok=True)
    sources = sorted((RUNTIME / "src").glob("*.c"))
    assert len(sources) >= 8
    for src in sources:
        proc = run(["arm-none-eabi-gcc", "-mcpu=cortex-r5", *WARNINGS, "-O2", "-I", RUNTIME / "include",
                    "-I", RUNTIME / "src", "-c", src, "-o", out / (src.stem + ".o")])
        assert proc.returncode == 0, f"{src.name} does not compile for cortex-r5\n{tail(proc)}"
    if shutil.which("arm-none-eabi-nm"):
        # 64-bit atomics must be inline (no libatomic on the target).
        proc = run(["arm-none-eabi-nm", "-u", *sorted(out.glob("*.o"))])
        assert "__atomic_" not in proc.stdout, proc.stdout


# ---------------------------------------------------------------------------------------
# use from another project, the way generated code does
# ---------------------------------------------------------------------------------------
CONSUMER_CMAKE = """\
cmake_minimum_required(VERSION 3.16)
project(wf_consumer C)
add_subdirectory("{runtime}" wf_runtime)
add_executable(demo demo.c)
target_link_libraries(demo PRIVATE wf_runtime wf_platform_posix)
add_executable(demo_strict demo.c)
target_link_libraries(demo_strict PRIVATE wf_runtime wf_platform_posix wf_heap_guard)
add_executable(verdict verdict.c)
target_link_libraries(verdict PRIVATE wf_runtime wf_platform_posix)
if(TARGET wf_platform_freertos_sim)
    add_executable(demo_rtos demo.c)
    target_link_libraries(demo_rtos PRIVATE wf_runtime wf_platform_freertos_sim)
    add_executable(verdict_rtos verdict.c)
    target_link_libraries(verdict_rtos PRIVATE wf_runtime wf_platform_freertos_sim)
endif()
if(TARGET test_pool)
    message(FATAL_ERROR "runtime tests must not be built through add_subdirectory")
endif()
"""

CONSUMER_C = """\
#include "wf/wf.h"
#include <string.h>

static wf_context g_ctx;
static wf_timer g_timer;
static unsigned char g_stack[32768];
static wf_event g_queue[8];
static unsigned g_ticks;

static void on_tick(void *instance, void *msg, uint64_t arg)
{
    (void)instance; (void)msg; (void)arg;
    g_ticks++;
}

int wf_main(int argc, char **argv)
{
    (void)argc; (void)argv;
    wf_context_config cfg;
    wf_timer_config tcfg;
    if (wf_runtime_init() != WF_OK) return 2;
    memset(&cfg, 0, sizeof cfg);
    cfg.name = "demo"; cfg.priority = 10; cfg.stack = g_stack; cfg.stack_bytes = sizeof g_stack;
    cfg.queue_storage = g_queue; cfg.queue_capacity = 8; cfg.strict_heap = true;
    if (wf_context_init(&g_ctx, &cfg) != WF_OK) return 3;
    memset(&tcfg, 0, sizeof tcfg);
    tcfg.name = "tick"; tcfg.period_us = 1000; tcfg.fn = on_tick;
    if (wf_timer_init(&g_timer, &g_ctx, &tcfg) != WF_OK) return 4;
    if (wf_context_start(&g_ctx) != WF_OK) return 5;
    wf_heap_freeze();
    if (wf_timer_start(&g_timer) != WF_OK) return 7;
    wf_sleep_us(50000);
    if (wf_context_stop(&g_ctx, 1000000) != WF_OK) return 6;
    {
        char line[200];
        if (wf_context_sched_str(&g_ctx, line, sizeof line) == 0) return 8;
        wf_log("SCHED %s", line);
    }
    wf_log("ticks=%u guard=%d violations=%llu", g_ticks, (int)wf_heap_guard_active(),
           (unsigned long long)wf_heap_violations());
    wf_write_line("WF_DEMO done", 12);
    return (g_ticks >= 5 && wf_heap_violations() == 0) ? 0 : 1;
}
"""


CONSUMER_VERDICT_C = """\
#include "wf/wf.h"
static wf_app app;
int wf_main(int argc, char **argv)
{
    (void)argc; (void)argv;
    if (wf_runtime_init() != WF_OK) return 2;
    wf_app_report_result(&app, false, "sink received 0 of 10");   /* e.g. from on_stop, which still returns WF_OK */
    wf_write_line("VERDICT reported", 16);
    wf_runtime_shutdown();
    return 0;
}
"""


def test_add_subdirectory_consumer(build_root: Path) -> None:
    need_tools("gcc", "cmake", "ninja")
    header = (RUNTIME / "include" / "wf" / "wf.h").read_text()
    for needed in ("wf_timer_config", "wf_heap_freeze", "wf_heap_violations", "wf_heap_guard_active",
                   "wf_context_sched_str", "wf_app_report_result"):
        if needed not in header:
            pytest.skip(f"wf.h has no {needed}: the demo source of this test does not apply")
    src = build_root / "consumer_src"
    src.mkdir(parents=True, exist_ok=True)
    (src / "CMakeLists.txt").write_text(CONSUMER_CMAKE.format(runtime=RUNTIME.as_posix()))
    (src / "demo.c").write_text(CONSUMER_C)
    (src / "verdict.c").write_text(CONSUMER_VERDICT_C)
    build = build_root / "consumer_build"
    if build.exists():
        shutil.rmtree(build)
    proc = run(["cmake", "-S", src, "-B", build, "-G", "Ninja", "-DCMAKE_C_FLAGS=-std=c11 -Wall -Wextra -Werror"])
    assert proc.returncode == 0, tail(proc)
    proc = run(["cmake", "--build", build])
    assert proc.returncode == 0, tail(proc)
    names = ["demo", "demo_strict"] + (["demo_rtos"] if freertos_fetched() else [])
    for name in names:
        proc = run([build / name], timeout=60)
        assert proc.returncode == 0, f"{name} failed\n{tail(proc)}"
        assert "WF_DEMO done\n" in proc.stdout, proc.stdout
        expected_guard = "guard=1" if name == "demo_strict" else "guard=0"
        assert expected_guard in proc.stdout, proc.stdout
        # requested versus effective scheduling is reported, never silent
        wanted = r"SCHED demo: requested RTOS 10, got RTOS \d+;" if name == "demo_rtos" else (
            r"SCHED demo: requested FIFO 10, got OTHER 0 \(WF_RT_SCHED not set\);")
        env_plain = {k: v for k, v in os.environ.items() if k != "WF_RT_SCHED"}
        proc = run([build / name], timeout=60, env=env_plain)
        assert re.search(wanted, proc.stdout), proc.stdout
    # with the opt-in the request is either met or the report names the reason
    proc = run([build / "demo"], timeout=60, env=dict(os.environ, WF_RT_SCHED="1"))
    assert proc.returncode == 0, tail(proc)
    assert re.search(r"SCHED demo: requested FIFO 10, got (FIFO 10;|\w+ \d+ \((not permitted|not possible on this target)\);)",
                     proc.stdout), proc.stdout
    # a failure reported by a component reaches the exit status although wf_main returns 0
    for name in ["verdict"] + (["verdict_rtos"] if freertos_fetched() else []):
        proc = run([build / name], timeout=60)
        assert "VERDICT reported\n" in proc.stdout, tail(proc)
        assert proc.returncode == 1, f"{name}: exit code {proc.returncode}, expected 1"
