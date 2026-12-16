# WP-C: Device interfaces and the PL device (status)

Status: in progress (19:50 UTC). Done so far: FPGA device adapter + Verilator test, platform
devices (board aggregate, executable devices), IDL / C++ mapping of AggregateDevice, DCD
`compositepartofdevice`, Device releaseObject (LOCKED + unregister). Pending: sca_demo steps,
AEP profile data, final test run.

New files: host/wf/generators/sca/platform_devices.py, cpp_platform_text.py,
tests/fpga/test_fpga_sca_device.py, tests/fpga/sca_device/tb_sca_device.cpp.
