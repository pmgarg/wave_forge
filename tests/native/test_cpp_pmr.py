"""C++ components with std::pmr on static arenas (REQ-07, RTM WF-MEM-06).

Covers: the class API generation (`cpp_api: class`, `memory.pmr_bytes`), the model rules, the
arena resource of runtime/include/wf/wf_pmr.hpp (exhaustion with and without exceptions, the
handler, the forbidden default resource, pool versus monotonic reuse, statistics, nested
containers), the C++ heap guard (replacement operator new/delete counted by `wf_heap_guard_cxx`,
compared with the malloc wrappers alone), and the example examples/cpp_pmr_demo end to end on
Linux, on the FreeRTOS simulator and as an arm-none-eabi (Cortex-R5) cross build.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from native_support import (REF_MODEL, RELAY_MODEL, REPO, RUNTIME, generate, need_freertos, need_runtime,
                            need_tools, plan_ir, run_json, tree_digest, wf)

DEMO = REPO / "examples" / "cpp_pmr_demo"
DEMO_MODEL = DEMO / "model.json"
DEMO_USER = DEMO / "user"
PROBE_DIR = Path(__file__).resolve().parent / "fixtures" / "cpp_pmr"
R5_FLAGS = ["-mcpu=cortex-r5", "-mfloat-abi=hard", "-mfpu=vfpv3-d16"]
CXX_FLAGS = ["-std=c++17", "-Wall", "-Wextra", "-fno-exceptions", "-fno-rtti"]


def native_plan(model: Path, deployment: str):
    from wf.generators import native
    ir = plan_ir(model, deployment)
    return ir, {a.path: a for a in native.plan(ir)}


def write_model(tmp_path: Path, edit) -> Path:
    model = json.loads(DEMO_MODEL.read_text())
    edit(model)
    path = tmp_path / "model.json"
    path.write_text(json.dumps(model, indent=1))
    return path


def stats_impl(model: dict, impl: str) -> dict:
    comp = next(c for c in model["components"] if c["id"] == "Stats")
    return next(i for i in comp["implementations"] if i["id"] == impl)


# --------------------------------------------------------------------------- generation

def test_class_api_generates_header_and_class_skeleton():
    ir, arts = native_plan(DEMO_MODEL, "host_linux")
    inst = next(i for i in ir["instances"] if i["id"] == "stats")
    assert inst["cpp_api"] == "class" and inst["memory"] == {"pmr_bytes": 16384, "pmr_resource": "pool"}
    hpp = arts["gen/components/Stats/Stats.hpp"]
    assert hpp.ownership == "generated"
    text = hpp.content
    assert "class Stats_base" in text and "class Stats_view" in text
    assert "kArenaBytes = 16384u" in text and "kSlots = 1u" in text
    assert "wf::pmr::arena_kind::pool" in text
    assert "#define STATS_COMPONENT(Impl)" in text
    for hook in ("Stats_on_initialize", "Stats_on_release", "Stats_on_start", "Stats_on_stop", "Stats_on_configure",
                 "Stats_on_in"):
        assert f'extern "C" ' in text and f" {hook}(" in text, hook
    # the uses port and the properties are wrapped; read-only properties also get a setter
    for member in ("out_loan(", "out_commit(", "out_cancel(", "out_send(", "get_window(", "get_heap_probe(",
                   "set_processed(", "set_arena_peak(", "mr()", "arena()", "state()", "report_result("):
        assert member in text, member
    assert "set_window(" not in text, "a read-write property has no setter in the component API"
    user = arts["user/Stats/Stats_linux_cpp.cpp"]
    assert user.ownership == "user"
    assert "class Stats_linux_cpp final : public wf_gen::Stats_base" in user.content
    assert "STATS_COMPONENT(Stats_linux_cpp);" in user.content
    assert 'extern "C"' not in user.content
    # the C component (Sensor) is untouched by the class API
    assert "gen/components/Sensor/Sensor.hpp" not in arts


def test_rtos_variant_gets_its_own_arena_settings():
    _, arts = native_plan(DEMO_MODEL, "host_split")
    text = arts["gen/components/Stats/Stats.hpp"].content
    assert "kArenaBytes = 8192u" in text and "wf::pmr::arena_kind::monotonic" in text


def test_arena_is_shared_only_with_several_contexts(tmp_path):
    _, arts = native_plan(DEMO_MODEL, "host_linux")
    assert "false);   /* shared: the hooks run in 1 context(s) */" in arts["gen/components/Stats/Stats.hpp"].content

    def two_contexts(model):
        impl = stats_impl(model, "linux_cpp")
        impl["contexts"].append({"id": "aux", "priority": 30, "stack_bytes": 65536})
    _, arts = native_plan(write_model(tmp_path, two_contexts), "host_linux")
    assert "true);   /* shared: the hooks run in 2 context(s) */" in arts["gen/components/Stats/Stats.hpp"].content


def test_memory_defaults(tmp_path):
    def drop_memory(model):
        stats_impl(model, "linux_cpp").pop("memory")
    _, arts = native_plan(write_model(tmp_path, drop_memory), "host_linux")
    text = arts["gen/components/Stats/Stats.hpp"].content
    assert "kArenaBytes = 16384u" in text and "wf::pmr::arena_kind::pool" in text


def test_hooks_api_is_unchanged():
    """language cpp without cpp_api keeps the extern "C" hook file of before: no header, no arena."""
    ir, arts = native_plan(RELAY_MODEL, "cpp")
    assert all("cpp_api" not in i and "memory" not in i for i in ir["instances"]), "the IR of other models is unchanged"
    assert not any(p.endswith(".hpp") for p in arts)
    user = arts["user/Relay/Relay_linux_cpp.cpp"].content
    assert 'extern "C" {' in user and "_COMPONENT(" not in user


def test_cmake_cxx_flags_and_cxx_heap_guard():
    _, arts = native_plan(DEMO_MODEL, "host_linux")
    cmake = arts["gen/CMakeLists.txt"].content
    assert "set(WF_USER_CXX_FLAGS -std=c++17 -Wall -Wextra -fno-exceptions -fno-rtti)" in cmake
    assert "target_link_libraries(${target} PRIVATE wf_heap_guard_cxx)" in cmake
    assert "_COMPONENT[ \\t]*\\\\(" in cmake, "class implementations of the same component are not shared sources"
    # A C-only model is generated exactly as before: no C++ flags, no C++ guard.
    _, ref = native_plan(REF_MODEL, "host_linux")
    ref_cmake = ref["gen/CMakeLists.txt"].content
    assert "wf_heap_guard_cxx" not in ref_cmake and "-fno-rtti" not in ref_cmake and "_COMPONENT[" not in ref_cmake


@pytest.mark.parametrize("deployment", ["host_linux", "host_split", "zcu102_r5"])
def test_demo_output_hygiene_and_determinism(deployment):
    import test_generation as tg
    tg.test_plan_is_pure_and_deterministic(DEMO_MODEL, deployment)
    tg.test_text_hygiene(DEMO_MODEL, deployment)


def test_fresh_class_skeleton_compiles_without_warnings(tmp_path):
    """The untouched user template plus the generated header: warning-free with -Wpedantic -Werror."""
    need_tools("g++")
    out, user = tmp_path / "out", tmp_path / "user"
    generate(DEMO_MODEL, "host_linux", out, user)
    inc = [RUNTIME / "include", out / "gen" / "common", out / "gen" / "components" / "Stats", user / "Stats"]
    cmd = ["g++", *CXX_FLAGS, "-Wpedantic", "-Werror", "-fsyntax-only", *[f"-I{i}" for i in inc],
           str(user / "Stats" / "Stats_linux_cpp.cpp")]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("body,message", [
    ("class S final : public wf_gen::Stats_base { public: using Stats_base::Stats_base; };\nSTATS_COMPONENT(S);\n",
     "STATS_COMPONENT: define void on_in(const Reading &msg) in the class (provides port in)"),
    ("class S { public: S(Stats *, wf::pmr::arena_resource *) {} void on_in(const Reading &) {} };\n"
     "STATS_COMPONENT(S);\n", "STATS_COMPONENT: the class must derive from wf_gen::Stats_base"),
], ids=["missing-handler", "not-derived"])
def test_class_mistakes_give_clear_compile_errors(tmp_path, body, message):
    need_tools("g++")
    out, user = tmp_path / "out", tmp_path / "user"
    generate(DEMO_MODEL, "host_linux", out, user)
    src = tmp_path / "bad.cpp"
    src.write_text('#include "Stats.hpp"\n' + body)
    inc = [RUNTIME / "include", out / "gen" / "common", out / "gen" / "components" / "Stats", user / "Stats"]
    proc = subprocess.run(["g++", *CXX_FLAGS, "-fsyntax-only", *[f"-I{i}" for i in inc], str(src)],
                          capture_output=True, text=True)
    assert proc.returncode != 0
    assert message in proc.stderr, proc.stderr[-3000:]


def test_class_api_components_get_a_cpp_user_test():
    _, arts = native_plan(DEMO_MODEL, "host_linux")
    assert "user/Stats/test_Stats.cpp" in arts and "user/Stats/test_Stats.c" not in arts
    assert "user/Sensor/test_Sensor.c" in arts, "C components keep their C test file"
    test = arts["user/Stats/test_Stats.cpp"].content
    assert '#include "Stats.hpp"' in test and "wf_gen::Stats_arena_of(Stats_harness_self())" in test
    assert "void Stats_user_tests(void)" in test
    cmake = arts["gen/CMakeLists.txt"].content
    assert 'target_sources(test_Stats PRIVATE "${WF_USER_DIR}/Stats/test_Stats.cpp")' in cmake
    assert 'Stats/test_Stats.cpp" PROPERTIES COMPILE_OPTIONS "${WF_USER_CXX_FLAGS}")' in cmake
    assert 'Sensor/test_Sensor.c" PROPERTIES COMPILE_OPTIONS "${WF_USER_C_FLAGS}")' in cmake
    assert "Stats/test_Stats.c is not built into test_Stats" in cmake
    # the hooks API keeps the C test of before
    _, relay = native_plan(RELAY_MODEL, "cpp")
    assert "user/Relay/test_Relay.c" in relay and not any(p.endswith("test_Relay.cpp") for p in relay)


def test_fresh_templates_build_and_pass_component_tests(tmp_path):
    """Untouched templates (class skeleton + C++ test template) build strict; their component tests pass."""
    need_runtime()
    need_tools("g++")
    out, user = tmp_path / "out", tmp_path / "user"
    generate(DEMO_MODEL, "host_linux", out, user)
    assert (user / "Stats" / "test_Stats.cpp").is_file()
    proc = wf("test", out, "--strict", "--json", "--duration-ms", "200")
    report = json.loads(proc.stdout)
    tests = report["component_tests"]
    assert tests["failed"] == 0, json.dumps(tests)[:3000]
    stats = tests["tests"]["test_Stats"]["result"]
    assert stats["user_tests"] == 1 and stats["checks_failed"] == 0 and stats["heap_violations"] == 0


def test_cpp_user_test_heap_use_is_caught(tmp_path):
    """The heap guard also covers the C++ component tests: a plain std::vector there is a violation."""
    need_runtime()
    need_tools("g++")
    user = tmp_path / "user"
    shutil.copytree(DEMO_USER, user)
    test = user / "Stats" / "test_Stats.cpp"
    text = test.read_text()
    text = text.replace("}  // namespace\n", "void test_plain_vector()\n{\n"
                        "    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);\n"
                        "    std::vector<int32_t> plain(64, 1);\n"
                        "    WF_TEST_CHECK(plain.size() == 64u);\n}\n\n}  // namespace\n", 1)
    text = text.replace('    Stats_harness_run("second_life", test_second_life);\n',
                        '    Stats_harness_run("second_life", test_second_life);\n'
                        '    Stats_harness_run("plain_vector", test_plain_vector);\n', 1)
    test.write_text(text)
    out = tmp_path / "out"
    generate(DEMO_MODEL, "host_linux", out, user)
    proc = wf("test", out, "--strict", "--json")
    assert proc.returncode != 0
    report = json.loads(proc.stdout)
    stats = report["component_tests"]["tests"]["test_Stats"]
    assert stats["result"]["heap_violations"] >= 2, json.dumps(stats)[:2000]   # new + delete
    assert stats["result"]["user_tests"] == 8


def test_legacy_c_test_of_a_class_component_is_reported(tmp_path):
    """A test_<C>.c left next to a class implementation is not silently dropped: CMake warns."""
    need_runtime()
    need_tools("g++")
    user = tmp_path / "user"
    shutil.copytree(DEMO_USER, user)
    (user / "Stats" / "test_Stats.cpp").unlink()
    (user / "Stats" / "test_Stats.c").write_text('#include "Stats_harness.h"\nvoid Stats_user_tests(void) {}\n')
    out = tmp_path / "out"
    wf("generate", DEMO_MODEL, "--deployment", "host_linux", "--out", out, "--user-dir", user, check=True)
    (user / "Stats" / "test_Stats.cpp").unlink()     # generate wrote the template again: remove it once more
    proc = wf("build", out, "--jobs", "2")
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    log = "".join(p.read_text(errors="replace") for p in (out / "build").rglob("CMakeOutput.log")) \
        + proc.stdout + proc.stderr
    cmake = subprocess.run(["cmake", str(out / "build")], capture_output=True, text=True)
    assert "Stats/test_Stats.c is not built into test_Stats" in log + cmake.stdout + cmake.stderr


# --------------------------------------------------------------------------- model rules

@pytest.mark.parametrize("edit,needle", [
    (lambda m: next(c for c in m["components"] if c["id"] == "Sensor")["implementations"][0].update(
        memory={"pmr_bytes": 4096}), "E-EXEC-07"),
    (lambda m: next(c for c in m["components"] if c["id"] == "Sensor")["implementations"][0].update(
        cpp_api="class"), "E-EXEC-07"),
    (lambda m: stats_impl(m, "linux_cpp").update(cpp_api="hooks"), "E-EXEC-07"),      # memory without the class API
    (lambda m: stats_impl(m, "linux_cpp")["memory"].update(pmr_bytes=100), "minimum of 256"),
    (lambda m: stats_impl(m, "linux_cpp")["memory"].update(pmr_resource="malloc"), "E-SCHEMA"),
    (lambda m: stats_impl(m, "linux_cpp")["memory"].update(pmr_kib=4), "E-SCHEMA"),
    (lambda m: stats_impl(m, "linux_cpp").update(cpp_api="objects"), "E-SCHEMA"),
], ids=["memory-on-c", "class-on-c", "memory-without-class", "too-small", "bad-resource", "unknown-key", "bad-api"])
def test_model_rules(tmp_path, edit, needle):
    proc = wf("validate", write_model(tmp_path, edit))
    assert proc.returncode != 0
    assert needle in proc.stdout + proc.stderr


def test_demo_model_is_valid():
    proc = wf("validate", DEMO_MODEL)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "0 error(s), 0 warning(s)" in proc.stdout + proc.stderr


# --------------------------------------------------------------------------- wf_pmr.hpp and the C++ heap guard

@pytest.fixture(scope="module")
def probes(tmp_path_factory):
    need_runtime()
    need_tools("g++")
    build = tmp_path_factory.mktemp("cpp_pmr_probe")
    for cmd in (["cmake", "-S", str(PROBE_DIR), "-B", str(build), "-G", "Ninja", f"-DWF_RUNTIME_DIR={RUNTIME}"],
                ["cmake", "--build", str(build), "-j2"]):
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-4000:]
    return build


def probe(build: Path, exe: str, mode: str) -> tuple[int, dict, str]:
    proc = subprocess.run([str(build / exe), mode], capture_output=True, text=True, timeout=60)
    values = {}
    for line in proc.stdout.splitlines():
        if "=" in line and " " not in line:
            key, value = line.split("=", 1)
            values[key] = int(value)
    return proc.returncode, values, proc.stdout + proc.stderr


@pytest.mark.parametrize("mode,events", [
    ("guard_vector", 2),        # new + delete
    ("guard_string", 2),        # allocated inside libstdc++ (explicitly instantiated std::string)
    ("guard_new_delete", 4),    # new/delete and new[]/delete[]
    ("guard_aligned", 2),       # over-aligned new (align_val_t)
    ("guard_nothrow", 2),       # new (std::nothrow)
    ("guard_map", 20),          # node container: 10 nodes allocated and freed
    ("guard_pmr_default", 2),   # a pmr container without a resource falls back to new_delete_resource
])
def test_cxx_heap_use_after_freeze_is_a_violation(probes, mode, events):
    code, v, text = probe(probes, "probe_guard", mode)
    assert code == 0, text
    assert v["guard_active"] == 1
    assert v["violations"] == events and v["calls"] == events, text
    # The malloc wrappers alone do not see operator new (it calls malloc inside libstdc++):
    # this is why strict builds with C++ components link wf_heap_guard_cxx.
    code, v, text = probe(probes, "probe_wrap_only", mode)
    assert code == 0 and v["violations"] == 0 and v["calls"] == 0, text
    if mode == "guard_aligned":
        assert v["aligned_ok"] == 1


@pytest.mark.parametrize("mode", ["guard_pmr", "guard_pmr_nested"])
def test_pmr_containers_on_an_arena_never_reach_the_heap(probes, mode):
    code, v, text = probe(probes, "probe_guard", mode)
    assert code == 0, text
    assert v["violations"] == 0 and v["calls"] == 0, text
    if mode == "guard_pmr_nested":
        assert v["inner_on_arena"] == 1, "inner strings and vectors must use the outer container's arena"


@pytest.mark.parametrize("mode", ["exhaust_monotonic", "exhaust_pool"])
def test_exhaustion_without_exceptions_logs_and_aborts(probes, mode):
    code, v, text = probe(probes, "probe_noexc", mode)
    assert v.get("reserved") == 1, "what fits in the arena is served"
    assert "served" not in v, "nothing may be served beyond the arena"
    assert code != 0 and code in (-6, 134), f"expected abort, got {code}: {text}"
    assert re.search(r"wf: pmr: small_arena refused a request of \d+ bytes .*raise memory\.pmr_bytes", text), text


@pytest.mark.parametrize("mode", ["exhaust_monotonic", "exhaust_pool"])
def test_exhaustion_with_exceptions_throws_bad_alloc(probes, mode):
    code, v, text = probe(probes, "probe_exc", mode)
    assert code == 0, text
    assert v["bad_alloc"] == 1 and v["exhaustions"] == 1 and v["still_usable"] == 1
    assert "served" not in v


def test_exhaustion_handler_is_called_before_abort(probes):
    code, _, text = probe(probes, "probe_noexc", "exhaust_handler")
    assert code in (-6, 134), text
    assert re.search(r"handler owner=handled_arena bytes=\d+ align=\d+ reason=.*exhausted", text), text
    assert "served=1" not in text


def test_forbidden_default_resource_fails_loudly(probes):
    code, v, text = probe(probes, "probe_noexc", "default_resource")
    assert v.get("forbidden") == 1 and "served" not in v
    assert code in (-6, 134), text
    assert "std::pmr default resource refused" in text and "give it mr()" in text


def test_pool_reuses_freed_blocks_monotonic_does_not(probes):
    code, v, text = probe(probes, "probe_noexc", "reuse_pool")
    assert code == 0, text
    assert v["rounds"] == 1000 and v["in_use"] == 0 and v["allocations"] == 1000
    code, v, text = probe(probes, "probe_noexc", "reuse_monotonic")
    assert code in (-6, 134) and "rounds" not in v, text
    assert "reuse refused a request" in text


def test_arena_statistics_and_pool_options(probes):
    code, v, text = probe(probes, "probe_noexc", "stats")
    assert code == 0, text
    assert v["capacity"] == 16384 and v["is_pool"] == 1
    assert v["in_use_two"] == 600 and v["in_use_after"] == 0 and v["peak"] == 600 and v["allocations"] == 2
    # the pool's chunks must fit the arena: largest pooled block 1024, two blocks per chunk for 16 KiB
    assert v["largest_block"] == 1024 and v["blocks_per_chunk"] == 2


def test_shared_arena_is_safe_across_threads(probes):
    """An arena used by two contexts locks (wf_osal_lock): clean under TSan; without the lock TSan sees the race."""
    if not (probes / "probe_tsan").is_file():
        pytest.skip("the compiler has no thread sanitizer")
    code, v, text = probe(probes, "probe_tsan", "shared_threads")
    assert code == 0 and "ThreadSanitizer" not in text, text[-3000:]
    assert v["shared"] == 1 and v["in_use"] == 0 and v["allocations"] == 40000
    _, _, text = probe(probes, "probe_tsan", "unshared_threads")
    assert "ThreadSanitizer: data race" in text, "the probe must show why the lock is needed"
    code, v, text = probe(probes, "probe_noexc", "shared_threads")
    assert code == 0 and v["in_use"] == 0, text


def test_wf_pmr_links_for_cortex_r5(tmp_path):
    """The newlib-based arm-none-eabi tool chain has std::pmr: the arena links for the zcu102 R5."""
    need_tools("arm-none-eabi-g++")
    src = tmp_path / "r5.cpp"
    src.write_text(
        '#include "wf/wf_pmr.hpp"\n#include <string>\n#include <vector>\n'
        "alignas(std::max_align_t) static unsigned char buf[8192];\n"
        '// stand-ins for the runtime the FreeRTOS target links (wf_log, OSAL lock)\n'
        'extern "C" void wf_log(const char *, ...) {}\n'
        'extern "C" wf_status wf_osal_lock_init(wf_osal_lock *) { return WF_OK; }\n'
        'extern "C" void wf_osal_lock_acquire(wf_osal_lock *) {}\n'
        'extern "C" void wf_osal_lock_release(wf_osal_lock *) {}\n'
        'extern "C" void wf_osal_lock_destroy(wf_osal_lock *) {}\n'
        "int main() {\n"
        '    wf::pmr::arena_resource a(buf, sizeof buf, wf::pmr::arena_kind::pool, "r5", true);\n'
        "    wf::pmr::forbid_default_resource();\n"
        "    std::pmr::vector<int> v(&a); v.resize(100);\n"
        '    std::pmr::string s("longer than the small string buffer of std::string", &a);\n'
        "    return static_cast<int>(v.size() + s.size() + a.peak());\n}\n")
    elf = tmp_path / "r5.elf"
    proc = subprocess.run(["arm-none-eabi-g++", *CXX_FLAGS, "-O2", *R5_FLAGS, f"-I{RUNTIME / 'include'}", str(src),
                           "-specs=nosys.specs", "-o", str(elf)], capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stderr[-4000:]
    nm = subprocess.run(["arm-none-eabi-nm", "-C", str(elf)], capture_output=True, text=True)
    assert "std::pmr::monotonic_buffer_resource" in nm.stdout
    assert "std::pmr::__pool_resource" in nm.stdout or "unsynchronized_pool_resource" in nm.stdout


# --------------------------------------------------------------------------- the example, end to end

def build_demo(tmp_path: Path, deployment: str, model: Path = DEMO_MODEL, strict: bool = True) -> tuple[Path, Path]:
    out, user = tmp_path / deployment, tmp_path / "user"
    if not user.exists():
        shutil.copytree(DEMO_USER, user)
    generate(model, deployment, out, user)
    proc = wf("build", out, *(["--strict"] if strict else []), "--jobs", "2")
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-5000:]
    return out, user


EXPECTED_PROPS = {"stats": {"window": 16, "heap_probe": False, "processed": 300},
                  "sensor": {"count": 300, "window": 16, "summaries_ok": 300}}


def check_demo_report(report: dict, processes: set[str]) -> None:
    assert report["ok"] and report["verdict"] == "PASS", json.dumps(report)[:3000]
    assert report["heap_violations"] == 0
    tests = report["component_tests"]
    assert set(tests["tests"]) == {"test_Sensor", "test_Stats"} and tests["failed"] == 0
    assert tests["heap_violations"] == 0 and tests["heap_guard"] is True
    assert tests["tests"]["test_Stats"]["result"]["user_tests"] == 7       # test_Stats.cpp (C++)
    run = report["system"]["run"]
    assert set(run["processes"]) == processes
    instances = {i: r for p in run["processes"].values() for i, r in p["result"]["instances"].items()}
    for inst, expected in EXPECTED_PROPS.items():
        got = instances[inst]["properties"]
        assert {k: got[k] for k in expected} == expected, got
        assert instances[inst]["state"] == "RELEASED"
    peak = instances["stats"]["properties"]["arena_peak"]
    assert 0 < peak < 8192, "the containers live on the arena, well inside it"


def test_demo_host_linux_strict(tmp_path):
    need_runtime()
    need_tools("g++")
    out, user = build_demo(tmp_path, "host_linux")
    before = tree_digest(user)
    proc = wf("test", out, "--strict", "--json")
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-3000:]
    check_demo_report(json.loads(proc.stdout), {"apu_main"})
    assert tree_digest(user) == before

    # The deliberate mistake: a plain std::vector in the handler after the freeze is counted.
    proc = wf("test", out, "--strict", "--json", "--set", "stats.heap_probe=true")
    assert proc.returncode != 0
    report = json.loads(proc.stdout)
    assert report["ok"] is False and report["heap_violations"] == 600, "one new and one delete per reading"
    problem = report["system"]["run"]["processes"]["apu_main"]["problem"]
    assert "600 heap violation(s)" in problem


def test_demo_freertos_sim_strict(tmp_path):
    need_freertos()
    need_tools("g++")
    out, _ = build_demo(tmp_path, "host_split")
    proc = wf("test", out, "--strict", "--json")
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-3000:]
    check_demo_report(json.loads(proc.stdout), {"apu_main", "rpu_main"})
    # The heap guard also sees C++ heap use in the FreeRTOS simulator process.
    code, report = run_json(out, "--set", "stats.heap_probe=true")
    assert code != 0 and report["processes"]["rpu_main"]["result"]["heap_violations"] == 600
    assert report["processes"]["apu_main"]["result"]["heap_violations"] == 0


def test_demo_arena_too_small_aborts_with_a_clear_message(tmp_path):
    """The reservations of on_initialize do not fit a 1 KiB arena: the process stops at start-up."""
    need_runtime()
    need_tools("g++")

    def shrink(model):
        stats_impl(model, "linux_cpp")["memory"]["pmr_bytes"] = 1024
    out, _ = build_demo(tmp_path, "host_linux", write_model(tmp_path, shrink))
    code, report = run_json(out)
    assert code != 0 and report["ok"] is False
    proc = report["processes"]["apu_main"]
    assert proc["exit_code"] != 0
    text = json.dumps(proc)
    assert "wf: pmr: stats refused a request" in text and "raise memory.pmr_bytes" in text, text[-3000:]


def test_demo_zcu102_r5_cross_build(tmp_path):
    need_tools("arm-none-eabi-gcc", "arm-none-eabi-g++")
    out, _ = build_demo(tmp_path, "zcu102_r5")
    proc = wf("build", out, "--json")
    assert proc.returncode == 0, proc.stdout[-3000:]
    text = proc.stdout
    assert "compile check only" in text and "2 user" in text, text[-2000:]


def test_cross_build_without_cxx_compiler_fails_clearly(tmp_path):
    """A target domain whose C++ compiler is missing cannot skip the C++ component: the check fails."""
    need_tools("arm-none-eabi-gcc")
    out, user = tmp_path / "out", tmp_path / "user"
    shutil.copytree(DEMO_USER, user)
    generate(DEMO_MODEL, "zcu102_r5", out, user)
    ir_file = out / "gen" / "wf-ir.json"      # wf build reads the tool chains from the saved IR
    ir = json.loads(ir_file.read_text())
    rpu = next(d for d in ir["domains"] if d["id"] == "rpu")
    assert rpu["toolchain"]["cxx"] == "arm-none-eabi-g++"
    rpu["toolchain"]["cxx"] = "wf-no-such-g++"
    ir_file.write_text(json.dumps(ir, indent=2))
    proc = wf("build", out)
    assert proc.returncode != 0
    text = proc.stdout + proc.stderr
    assert "Stats_rtos_cpp.cpp (user; C++ tool chain 'wf-no-such-g++' is not installed)" in text, text[-3000:]


@pytest.mark.parametrize("sanitizer", ["address", "thread"])
def test_demo_under_sanitizers(tmp_path, sanitizer):
    """The class glue, the arenas and the pmr containers are clean under ASan+UBSan and TSan
    (component tests and the whole process; built by hand with the generated CMakeLists)."""
    need_runtime()
    need_tools("g++")
    out, user = tmp_path / "out", tmp_path / "user"
    shutil.copytree(DEMO_USER, user)
    generate(DEMO_MODEL, "host_linux", out, user)
    flags = f"-fsanitize={sanitizer} -fno-omit-frame-pointer -g"
    if sanitizer == "address":
        flags += " -fsanitize=undefined -fno-sanitize-recover=undefined"
    build = tmp_path / "build"
    for cmd in (["cmake", "-S", str(out / "gen"), "-B", str(build), "-G", "Ninja", f"-DWF_RUNTIME_DIR={RUNTIME}",
                 f"-DWF_USER_DIR={user}", f"-DWF_SANITIZE={sanitizer}", f"-DCMAKE_C_FLAGS={flags}",
                 f"-DCMAKE_CXX_FLAGS={flags}", f"-DCMAKE_EXE_LINKER_FLAGS=-fsanitize={sanitizer}"],
                ["cmake", "--build", str(build), "-j2"],
                ["ctest", "--test-dir", str(build), "--output-on-failure"]):
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        assert proc.returncode == 0, " ".join(cmd) + "\n" + proc.stdout[-4000:] + proc.stderr[-4000:]
    proc = subprocess.run([str(build / "wf_apu_main")], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr[-4000:]
    assert "Sanitizer" not in proc.stderr and "runtime error" not in proc.stderr, proc.stderr[-4000:]
    assert '"summaries_ok": 300' in proc.stdout
