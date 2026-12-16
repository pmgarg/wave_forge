# Fallback state

If the work after it cannot be frozen in time, the showcase is given from this state.

| Item | Value |
|---|---|
| Commit | `4fa8028` (local tag `demo-baseline-1`) |
| Checked | 16 Dec 2026, 16:55 to 17:07 UTC, on a separate checkout of that commit |
| Showcase script | `scripts/demo.sh host_linux` ended with `RESULT: PASS`, 2000 of 2000 PDUs, heap violations 0 |
| Test suite | 765 passed, 6 skipped, 1 failed |

The one failure is `tests/fpga/test_fpga_generate.py::test_plan_is_deterministic_and_pure`. It starts
a second Python process without the checkout on its path, so that process loaded the `wf` package
installed from the live working tree and compared its output with the checkout's. It is a weakness
of the test set-up on a separate checkout, not a fault in that commit: the same test passes in the
tree it was written for. The final freeze is verified in a clean clone with its own virtual
environment so that this cannot happen.

What this state does not contain: the fixes for the findings of reviews 01, 02, 04 and 05 and the
SCA completion work. Its limits are the ones listed in the reviews.
