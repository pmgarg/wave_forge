# WaveForge

Draw a radio waveform as components and connections, say which part runs on Linux, which on the
RTOS and which in the FPGA, and generate the interfaces, threads, timers, transports, SCA
descriptors and documents. You write the logic: scheduler, routing, application.

- Design: [docs/design.md](docs/design.md)
- What has been built and run: [docs/status.md](docs/status.md)
- User guide: [docs/user-guide.md](docs/user-guide.md)
- Showcase: [video (11 min)](docs/showcase/media/waveforge-showcase.mp4),
  [illustrated user guide (PDF)](docs/showcase/media/WaveForge-User-Guide.pdf),
  [live demo run sheet](docs/showcase/demo-run-sheet.md)
- Adding a board: [docs/board-packs.md](docs/board-packs.md)
- Background: [research report](reports/SCA%20waveform%20framework%20architecture.md),
  [baseline review](reports/WaveForge%20baseline%20design%20review.md),
  [revised architecture and roadmap](reports/WaveForge%20revised%20architecture%20and%20roadmap.md)

## Quick start

Requirements: Python 3.11+, GCC or Clang, CMake 3.16+, Ninja. Verilator 5 for the FPGA domain.
Node is only needed to rebuild the studio.

```
pip install -e .
third_party/fetch_freertos.sh            # FreeRTOS kernel for the simulated RTOS domain

wf validate examples/ref_waveform/model.json
wf generate examples/ref_waveform/model.json --deployment host_linux --out out/host_linux
wf build out/host_linux --strict
wf run out/host_linux

wf studio examples/ref_waveform/model.json
```

The reference waveform has four deployments of the same model and the same user code:

| Deployment | Linux | RTOS | FPGA |
|---|---|---|---|
| `host_linux` | application, MAC, PHY model in one process | | |
| `host_split` | application, PHY model | MAC on the FreeRTOS simulator | |
| `host_full` | application | MAC on the FreeRTOS simulator | PHY as RTL in Verilator |
| `zcu102` | application, cross-compiled | MAC, compile check | PHY RTL and Vivado script |

`examples/ref_waveform/baremetal` places the MAC on a bare-metal core instead (host simulation, and
a compile check for the R5). The other examples cover the SCA features (`sca_showcase`), C++
components with `std::pmr` (`cpp_pmr_demo`) and a time-stamped transceiver (`transceiver_loopback`).
All of this runs as host simulation; see the [user guide](docs/user-guide.md).

## Wording

Output is SCA 4.1-aligned (SCA-targeting) and is not a compliance claim: compliance is decided by
an accredited laboratory. Descriptors are validated against the official SCA 4.1 DTDs when the
official release files have been imported (`third_party/import_sca41_official.sh`; they are not in
the repository), and otherwise against a third-party copy of them (see [docs/status.md](docs/status.md)). The `zcu102` board pack is
illustrative: nothing generated for it has run on hardware.
