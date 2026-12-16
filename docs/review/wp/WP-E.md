# WP-E: Framework services (File, FileSystem, FileManager)

Status: implemented; tests green for this package (see the end). Spec: section 4 "WP-E" of
`docs/review/06-sca41-gap-analysis.md`; rows 1, 35, 42, 47-50.

## What was implemented

- **CF interfaces** (`CF/CFFramework.hpp`): `CF::File`, `CF::FileSystem` and `CF::FileManager`
  in the facade's C++ mapping (status return values, caller storage, no heap): `fileName`,
  `filePointer`, `read`, `write`, `sizeOf`, `close`, `setFilePointer`; `remove`, `copy`,
  `exists`, `list` (with `*` and `?`), `create`, `open`, `mkdir`, `rmdir`, `query` (SIZE,
  AVAILABLE_SPACE); `mount`, `unmount`, `getMounts`. New status values for the IDL exceptions
  `IOException`, `InvalidFilePointer`, `UnknownFileSystemProperties`, `InvalidFileSystem`,
  `MountPointAlreadyExists`, `NonExistentMount`. SCA1 limits as constants (40, 1024).
- **Realisations** (`wf_sca/FileServices.hpp`, `src/FileServices.cpp`, new templates):
  - `StaticFileSystem`: read-only, over constant tables. `framework_files.cpp` (generated)
    holds every descriptor of the deployment (SAD, DCD, DMD, DPD, PDD, ADD, SPD/SCD/PRF, the
    facade's SPDs). This is the RTOS variant too (`WF_SCA_FS_POSIX=0`: no OS call at all).
  - `PosixFileSystem`: one directory. Paths are walked one component at a time with
    `openat(O_NOFOLLOW | O_DIRECTORY)`; `.`/`..` are invalid names, symbolic links are never
    followed (open, create, mkdir, list, remove), special files are refused, so nothing leaves
    the root. Fixed table of `WF_SCA_FS_MAX_OPEN_FILES` (8) open files; `pread`/`pwrite` with
    the facade's own file pointer; directory listing with `getdents64` into a stack buffer
    (opendir allocates). The root is opened before the freeze point.
  - `MountFileManager`: fixed mount table (`WF_SCA_FS_MAX_MOUNTS` = 8), longest-prefix
    delegation with the mount point removed (SCA404, SCA406), exceptions propagated with their
    errorNumber/msg (SCA405), copy between file systems, `query` sums (SCA383, SCA441),
    `list("/")` shows each mount point as `FILE_SYSTEM`.
- **Facade hooks** (marked `WP-E`): `DomainManager::fileMgr()` returns the domain's file
  manager, which mounts the domain profile at `/domain` when the DomainManager is built.
  `DeviceManager::createFileSystem(dir)` creates the file system of its node's OS file system
  (SCA217); `DomainManager::registerComponent` of a DeviceManager mounts it at `/<label>` and
  `unregisterComponent` unmounts it (SCA218). The DCD of a Linux domain now carries
  `filesystemnames/filesystemname mountname="/<board>_<domain>" deviceid="<domain>_executable_device"`.
- **IDL** (`CF_framework.idl`): File, FileSystem and FileManager are marked realised (WaveForge
  wording); README lists the new files and the behaviour.
- **sca_demo** (`demo/sca_demo_files.inc`, hooks in `sca_demo.cpp.tmpl`): new steps
  `DeviceManager(..).createFileSystem(sca_fs/<label>)`, `DomainManager.fileMgr.list(/) -> OK:
  /domain, /<label> (FILE_SYSTEM)`, and after the freeze point: the SAD read through
  `FileManager.open(/domain/<Model>.sad.xml)`, create/write/close/open/read/remove under the
  root, `copy` from `/domain` to the device directory, and `create(/<label>/../escape.txt)` /
  a 41-character name refused with `INVALID_FILE_NAME`. Heap violations stay 0.

## Requirement ids / gap rows

| Ids | State | Note |
|---|---|---|
| SCA1, SCA400, SCA402, SCA403 (row 1) | FULL | Checked on every path; tests at 40/41 and 1024/1025 |
| SCA321-SCA337, SCA443 (File, row 47) | FULL | - |
| SCA320 | PARTIAL | Direct on a file system: FULL. Through FileManager, `fileName` is the path inside the mounted file system, without the mount point |
| SCA338-SCA375, SCA440, SCA445-SCA448 (FileSystem, row 48) | FULL | Created time on POSIX is the status change time (POSIX keeps no birth time) |
| SCA376-SCA384, SCA441, SCA461 (FileManager, row 49) | FULL | A full mount table returns FILE_EXCEPTION (ENOSPC), outside the IDL's exceptions |
| SCA397-SCA399, SCA401, SCA404-SCA406, SCA408, SCA409 (components, row 50) | FULL | SCA363 vs SCA398: open for write puts the pointer at the end (SCA398) |
| SCA217, SCA218 (row 42) | PARTIAL | One POSIX file system per Linux DeviceManager, mounted at the DCD's `filesystemname`; the host directory is chosen at start-up. The RTOS variant (`WF_SCA_FS_POSIX=0`) is compiled and tested on the host, but the facade is not built for RTOS processes yet, so no R5 image contains it |
| Row 35 (`fileMgr` stub) | FULL | `fileMgr()` is a working file manager |

## Files

New: `host/wf/generators/sca/framework/files.py`,
`host/wf/generators/sca/framework/templates/FileServices.hpp.tmpl`, `FileServices.cpp.tmpl`,
`sca_demo_files.inc.tmpl`, `tests/sca_framework/test_fw_files.py`, `tests/sca_framework/fs_check.cpp`.

Changed (small marked hooks): `framework/templates/CFFramework.hpp.tmpl` (file interface
section, status values), `Framework.hpp.tmpl`, `Framework.cpp.tmpl`, `sca_demo.cpp.tmpl`,
`framework/__init__.py`, `framework/code.py` (CMake sources), `framework/idl.py` (comments),
`framework/readme.py`, `host/wf/generators/sca/descriptors.py` (DCD `filesystemnames`),
`tests/sca_framework/fw_support.py` (LIBRARY, DEMO), `tests/sca_framework/test_fw_demo.py`
(sequence).

## Tests

- `pytest tests/sca_framework/test_fw_files.py -q`: 28 passed (generation checks for all six
  example deployments; `fs_check` POSIX build: 92 checks, 0 failed, 0 heap calls after the
  freeze, symbolic-link and `..` escapes refused and nothing outside the root touched; RTOS
  build `-DWF_SCA_FS_POSIX=0`: 0 failed, 0 heap calls).
- `pytest tests/sca_framework/test_fw_descriptors.py -q`: 92 passed (official DTDs, with the
  new DCD `filesystemnames`). `pytest tests/sca/test_sca_descriptors.py -q`: 121 passed.
- `CMAKE_BUILD_PARALLEL_LEVEL=2 pytest tests/sca_framework/test_fw_demo.py -q`: 20 passed
  (ref_waveform and sca_showcase host_linux, strict builds; the sequence includes the WP-E
  steps, `heap_violations` 0).
- Fixed after a coordinator report: `sca_demo_files.inc` had a `-Wformat-truncation` warning
  (fatal under `-Werror`); every `snprintf` result is now checked and the mount-name buffer
  is sized from `WF_SCA_FS_MAX_MOUNTS`.
- `pytest tests/sca_framework -q --deselect tests/sca_framework/test_fw_demo.py`: 342 passed
  (at 20:00 UTC). `tests/sca/test_sca_reports.py::test_every_document_states_its_status` failed
  at that time for `platform/wf_sca_platform.hpp` (WP-C's file, not this package).

## What remains

- The DeviceManager's root directory is a start-up argument (`sca_demo` uses
  `sca_fs/<label>` below its working directory), not a DCD value: the DCD has no element for a
  host directory.
- No file system on an RTOS node other than the read-only domain profile (no flash driver);
  writable RTOS storage would need hardware.
- `FileManager` does not list nested mount points inside a mounted file system's listing.
- Files larger than 4 GiB are refused (the IDL's `unsigned long` file pointer).

## User guide text (for docs/user-guide.md)

File services (SCA 4.1 File, FileSystem, FileManager). `DomainManager::fileMgr()` is a file
manager with a fixed mount table. `/domain` is a read-only file system over the deployment's
descriptors, compiled into the program (`framework_files.cpp`), so every node, also an RTOS
one, can read its domain profile: `fileMgr().open("/domain/<Model>.sad.xml", true, file)`.
On Linux, `DeviceManager::createFileSystem(dir)` (before registration) creates a file system
confined to `dir`; registering the DeviceManager mounts it at `/<board>_<domain>`, the
`filesystemname` of its DCD. Names follow SCA1: absolute paths of at most 1024 characters,
names of at most 40 characters from `A-Z a-z 0-9 . _ -`; `.` and `..` are invalid
(`INVALID_FILE_NAME`) and symbolic links are never followed, so no path leaves the directory.
At most 8 files are open per file system and 8 mounts exist (`WF_SCA_FS_MAX_OPEN_FILES`,
`WF_SCA_FS_MAX_MOUNTS`). No operation allocates, so the file services can be used after the
freeze point. `sca_demo` shows the mounts, reads the SAD through `fileMgr` and writes, copies
and removes files under `sca_fs/` in its working directory.
