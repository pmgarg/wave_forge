"""Records which copy of the SCA 4.1 DTDs the framework descriptor tests validated against."""
from __future__ import annotations


def pytest_terminal_summary(terminalreporter):
    from fw_support import dtd_dir

    path = dtd_dir()
    if path is None:
        label = "none (the DTD checks were skipped)"
    elif "sca41-official" in path.parts or "WF_SCA_OFFICIAL_DIR" in str(path):
        label = f"official, at {path}"
    else:
        label = f"{path}"
    terminalreporter.write_line(f"SCA 4.1 DTDs used by tests/sca_framework: {label}")
