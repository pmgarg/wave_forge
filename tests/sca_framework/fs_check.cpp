// fs_check.cpp - checks of the generated file services (wf_sca/FileServices.hpp), WP-E.
//
// Built by test_fw_files.py together with the generated FileServices.cpp and
// framework_files.cpp, without the rest of the facade:
//
//   fs_check ROOT      POSIX build: ROOT is the directory the device file system is confined
//                      to; the test prepares ROOT/link_dir and ROOT/link_file, symbolic links
//                      that point outside ROOT
//   fs_check           a build with WF_SCA_FS_POSIX=0 (the RTOS variant): the read-only
//                      domain profile only
//
// Each check prints "CHECK <name> OK|FAILED"; the last line is
// FS_CHECK_RESULT {"checks": N, "failed": N, "heap_calls": N}. heap_calls counts malloc,
// calloc and realloc calls made while the checks ran (after the "freeze" below).
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "wf_sca/FileServices.hpp"

#if defined(__GLIBC__)
extern "C" void *__libc_malloc(std::size_t);
extern "C" void *__libc_calloc(std::size_t, std::size_t);
extern "C" void *__libc_realloc(void *, std::size_t);
namespace {
volatile bool g_frozen = false;
volatile unsigned long g_heap_calls = 0;
}
extern "C" void *malloc(std::size_t n) {
    if (g_frozen) {
        g_heap_calls = g_heap_calls + 1;
    }
    return __libc_malloc(n);
}
extern "C" void *calloc(std::size_t a, std::size_t b) {
    if (g_frozen) {
        g_heap_calls = g_heap_calls + 1;
    }
    return __libc_calloc(a, b);
}
extern "C" void *realloc(void *p, std::size_t n) {
    if (g_frozen) {
        g_heap_calls = g_heap_calls + 1;
    }
    return __libc_realloc(p, n);
}
#else
namespace {
bool g_frozen = false;
unsigned long g_heap_calls = 0;
}
#endif

namespace fw = wf_sca::framework;
using S = CF::FrameworkStatus;

namespace {

unsigned g_checks = 0;
unsigned g_failed = 0;

__attribute__((format(printf, 2, 3)))
bool check(bool ok, const char *fmt, ...) {
    char title[256];
    va_list args;
    va_start(args, fmt);
    (void)std::vsnprintf(title, sizeof title, fmt, args);
    va_end(args);
    g_checks++;
    if (!ok) {
        g_failed++;
    }
    std::printf("CHECK %s %s\n", title, ok ? "OK" : "FAILED");
    return ok;
}

bool is(S got, S want, const char *what) {
    return check(got == want, "%s -> %s (want %s)", what, CF::to_string(got), CF::to_string(want));
}

CF::FileSystem::FileInformationType g_items[16];

std::size_t list(CF::FileSystem &fs, const char *pattern, S &status) {
    CF::FileSystem::FileInformationSequence seq = {g_items, 0, 16, 0};
    status = fs.list(pattern, seq);
    return seq.length;
}

bool listed(std::size_t n, const char *name, CF::FileSystem::FileType kind) {
    for (std::size_t i = 0; i < n; i++) {
        if (std::strcmp(g_items[i].name, name) == 0 && g_items[i].kind == kind) {
            return true;
        }
    }
    return false;
}

char g_path[1100];
const char *name_of_length(const char *dir, std::size_t n) {
    std::size_t at = static_cast<std::size_t>(std::snprintf(g_path, sizeof g_path, "%s/", dir));
    for (std::size_t i = 0; i < n; i++) {
        g_path[at++] = static_cast<char>('a' + i % 26);
    }
    g_path[at] = '\0';
    return g_path;
}

void names() {
    CF::FileErrorInfo e = {};
    is(fw::checkPathName("/a.txt", fw::NameCheck::FILE, e), S::OK, "checkPathName(/a.txt)");
    is(fw::checkPathName(name_of_length("", 40), fw::NameCheck::FILE, e), S::OK, "checkPathName(40-character name)");
    is(fw::checkPathName(name_of_length("", 41), fw::NameCheck::FILE, e), S::INVALID_FILE_NAME,
       "checkPathName(41-character name)");
    check(e.errorNumber == CF::CF_ENAMETOOLONG, "41-character name: errorNumber CF_ENAMETOOLONG");
    // 1024 characters: "/" + 24 components of 40 characters and "/" + a last one.
    char path[1100];
    std::size_t at = 0;
    while (at + 41 <= 1024) {
        path[at++] = '/';
        for (int i = 0; i < 40; i++) {
            path[at++] = 'p';
        }
    }
    path[at++] = '/';
    while (at < 1024) {
        path[at++] = 'q';
    }
    path[at] = '\0';
    is(fw::checkPathName(path, fw::NameCheck::FILE, e), S::OK, "checkPathName(1024-character path)");
    path[at++] = 'q';
    path[at] = '\0';
    is(fw::checkPathName(path, fw::NameCheck::FILE, e), S::INVALID_FILE_NAME, "checkPathName(1025-character path)");
    is(fw::checkPathName("/a/../b", fw::NameCheck::FILE, e), S::INVALID_FILE_NAME, "checkPathName(/a/../b)");
    is(fw::checkPathName("/..", fw::NameCheck::FILE, e), S::INVALID_FILE_NAME, "checkPathName(/..)");
    is(fw::checkPathName("/./a", fw::NameCheck::FILE, e), S::INVALID_FILE_NAME, "checkPathName(/./a)");
    is(fw::checkPathName("a.txt", fw::NameCheck::FILE, e), S::INVALID_FILE_NAME, "checkPathName(relative)");
    is(fw::checkPathName("/a//b", fw::NameCheck::FILE, e), S::INVALID_FILE_NAME, "checkPathName(/a//b)");
    is(fw::checkPathName("/a b", fw::NameCheck::FILE, e), S::INVALID_FILE_NAME, "checkPathName(space)");
    is(fw::checkPathName("/a/*.xml", fw::NameCheck::FILE, e), S::INVALID_FILE_NAME, "checkPathName(wildcard in a file name)");
    is(fw::checkPathName("/a/*.xml", fw::NameCheck::PATTERN, e), S::OK, "checkPathName(pattern /a/*.xml)");
    is(fw::checkPathName("/*/b", fw::NameCheck::PATTERN, e), S::INVALID_FILE_NAME, "checkPathName(pattern /*/b)");
    check(fw::matchName("*.sad.xml", "X.sad.xml") && fw::matchName("?b*", "ab") && fw::matchName("*", "")
              && !fw::matchName("*.spd.xml", "X.sad.xml") && !fw::matchName("a?", "a"),
          "matchName: * and ? (SCA448)");
}

// The read-only domain profile through the file manager. Returns the SAD path, or "".
void domain(CF::FileManager &mgr, char *sad, std::size_t room) {
    S st = S::OK;
    std::size_t n = list(mgr, "/domain/*.sad.xml", st);
    sad[0] = '\0';
    if (!check(st == S::OK && n == 1, "list(/domain/*.sad.xml) -> %s, %zu match(es)", CF::to_string(st), n)) {
        return;
    }
    (void)std::snprintf(sad, room, "/domain/%s", g_items[0].name);
    const std::uint64_t size = g_items[0].size;
    n = list(mgr, "/domain/framework/", st);
    check(st == S::OK && listed(n, "DomainManager.spd.xml", CF::FileSystem::FileType::PLAIN),
          "list(/domain/framework/) shows DomainManager.spd.xml");
    n = list(mgr, "/domain/*", st);
    check(st == S::OK && listed(n, "framework", CF::FileSystem::FileType::DIRECTORY), "list(/domain/*) shows the directory framework");
    bool there = false;
    check(mgr.exists(sad, there) == S::OK && there, "exists(%s) -> true", sad);
    check(mgr.exists("/domain/none.xml", there) == S::OK && !there, "exists(/domain/none.xml) -> false");
    CF::File *file = nullptr;
    if (!is(mgr.open(sad, true, file), S::OK, "open(SAD, read_Only)")) {
        return;
    }
    static std::uint8_t text[65536];
    CF::OctetSequence data = {text, 0, sizeof text - 1};
    S r = file->read(data, 64);
    check(r == S::OK && data.length == 64 && file->filePointer() == 64, "read(64) -> 64 octets, filePointer 64");
    is(file->setFilePointer(0), S::OK, "setFilePointer(0)");
    r = file->read(data, sizeof text - 1);
    text[data.length] = 0;
    check(r == S::OK && data.length == size && std::strstr(reinterpret_cast<char *>(text), "<softwareassembly") != nullptr,
          "read(all) -> %zu octets, a softwareassembly", data.length);
    r = file->read(data, 10);
    check(r == S::OK && data.length == 0, "read at the end of the file -> 0 octets (SCA325)");
    std::uint32_t sz = 0;
    check(file->sizeOf(sz) == S::OK && sz == size, "sizeOf -> %u", sz);
    is(file->setFilePointer(sz + 1), S::INVALID_FILE_POINTER, "setFilePointer(size + 1)");
    is(file->write(data), S::IO_EXCEPTION, "write on the read-only file system");
    is(file->close(), S::OK, "close");
    is(file->close(), S::FILE_EXCEPTION, "close again");
    is(mgr.open(sad, false, file), S::FILE_EXCEPTION, "open(SAD, for write) on the read-only file system");
    check(mgr.lastFileError().errorNumber == CF::CF_EROFS, "the exception propagates CF_EROFS (SCA405)");
    is(mgr.remove(sad), S::FILE_EXCEPTION, "remove on the read-only file system");
    is(mgr.open("/domain/missing.xml", true, file), S::FILE_EXCEPTION, "open(missing file)");
    is(mgr.open("/domain/../etc/passwd", true, file), S::INVALID_FILE_NAME, "open(/domain/../etc/passwd)");
    // The open file table has a fixed size.
    CF::File *open_files[WF_SCA_FS_MAX_OPEN_FILES];
    bool all = true;
    for (auto &f : open_files) {
        all = all && mgr.open(sad, true, f) == S::OK;
    }
    check(all, "%d files open at once", WF_SCA_FS_MAX_OPEN_FILES);
    is(mgr.open(sad, true, file), S::FILE_EXCEPTION, "one more open file than the table holds");
    for (auto *f : open_files) {
        (void)f->close();
    }
    CF::DataType items[3] = {};
    items[0].id = CF::FileSystem::SIZE;
    items[1].id = CF::FileSystem::AVAILABLE_SPACE;
    CF::Properties props = {items, 2, 3};
    check(mgr.query(props) == S::OK && items[0].value.ulonglong_value >= size && items[0].type == CF::PropertyType::ULONGLONG,
          "query(SIZE, AVAILABLE_SPACE) -> SIZE %llu (SCA441)", static_cast<unsigned long long>(items[0].value.ulonglong_value));
    items[2].id = "COLOUR";
    props.length = 3;
    check(mgr.query(props) == S::UNKNOWN_FILE_SYSTEM_PROPERTIES && items[2].invalid && !items[0].invalid,
          "query(unknown id) -> UNKNOWN_FILE_SYSTEM_PROPERTIES, the entry marked invalid");
}

void mounts(CF::FileManager &mgr, CF::FileSystem &fs) {
    is(mgr.mount("/domain", &fs), S::MOUNT_POINT_ALREADY_EXISTS, "mount(/domain) again");
    is(mgr.mount("/x", nullptr), S::INVALID_FILE_SYSTEM, "mount(/x, null)");
    is(mgr.mount("x", &fs), S::INVALID_FILE_NAME, "mount(x): not absolute (SCA461)");
    is(mgr.mount(name_of_length("", 41), &fs), S::INVALID_FILE_NAME, "mount(41-character name)");
    is(mgr.unmount("/none"), S::NON_EXISTENT_MOUNT, "unmount(/none)");
    is(mgr.mount("/extra", &fs), S::OK, "mount(/extra)");
    check(mgr.getMounts().length >= 2, "getMounts -> %zu mount(s)", mgr.getMounts().length);
    is(mgr.unmount("/extra"), S::OK, "unmount(/extra)");
}

#if WF_SCA_FS_POSIX
void posix(CF::FileManager &mgr, const char *sad) {
    S st = S::OK;
    std::size_t n = list(mgr, "/", st);
    check(st == S::OK && listed(n, "domain", CF::FileSystem::FileType::FILE_SYSTEM)
              && listed(n, "node", CF::FileSystem::FileType::FILE_SYSTEM),
          "list(/) -> the mounts domain and node (%zu entries)", n);
    CF::File *file = nullptr;
    if (!is(mgr.create("/node/a.txt", file), S::OK, "create(/node/a.txt)")) {
        return;
    }
    check(std::strcmp(file->fileName(), "/a.txt") == 0 && file->filePointer() == 0,
          "fileName %s, filePointer 0 (SCA397)", file->fileName());
    std::uint8_t hello[] = {'h', 'e', 'l', 'l', 'o'};
    CF::OctetSequence out = {hello, 5, 5};
    check(file->write(out) == S::OK && file->filePointer() == 5, "write(5 octets) -> filePointer 5 (SCA328)");
    is(file->close(), S::OK, "close");
    is(mgr.create("/node/a.txt", file), S::FILE_EXCEPTION, "create(/node/a.txt) again (SCA357)");
    is(mgr.open("/node/a.txt", true, file), S::OK, "open(/node/a.txt, read_Only)");
    std::uint8_t back[16] = {};
    CF::OctetSequence in = {back, 0, sizeof back};
    check(file->read(in, 16) == S::OK && in.length == 5 && std::memcmp(back, "hello", 5) == 0,
          "read -> the 5 octets written (SCA323)");
    is(file->write(out), S::IO_EXCEPTION, "write on a file opened read-only");
    is(file->close(), S::OK, "close");
    is(mgr.open("/node/a.txt", false, file), S::OK, "open(/node/a.txt, for write)");
    check(file->filePointer() == 5, "filePointer at the end of the file (SCA398)");
    (void)file->close();
    bool there = false;
    is(mgr.remove("/node/a.txt"), S::OK, "remove(/node/a.txt)");
    check(mgr.exists("/node/a.txt", there) == S::OK && !there, "exists(/node/a.txt) -> false after remove");
    is(mgr.remove("/node/a.txt"), S::FILE_EXCEPTION, "remove(/node/a.txt) again");
    // Names (SCA1).
    is(mgr.create(name_of_length("/node", 41), file), S::INVALID_FILE_NAME, "create(41-character name)");
    if (is(mgr.create(name_of_length("/node", 40), file), S::OK, "create(40-character name)")) {
        (void)file->close();
        (void)mgr.remove(name_of_length("/node", 40));
    }
    // Directories.
    is(mgr.mkdir("/node/d1/d2"), S::OK, "mkdir(/node/d1/d2): with its parent (SCA367)");
    is(mgr.mkdir("/node/d1/d2"), S::FILE_EXCEPTION, "mkdir(/node/d1/d2) again (SCA368)");
    n = list(mgr, "/node/d1/", st);
    check(st == S::OK && n == 1 && listed(n, "d2", CF::FileSystem::FileType::DIRECTORY), "list(/node/d1/) -> d2");
    is(mgr.rmdir("/node/d1"), S::FILE_EXCEPTION, "rmdir(/node/d1): not empty (SCA371)");
    is(mgr.rmdir("/node/d1/d2"), S::OK, "rmdir(/node/d1/d2)");
    is(mgr.rmdir("/node/d1"), S::OK, "rmdir(/node/d1)");
    // Copy between file systems and inside one.
    is(mgr.copy(sad, "/node/copy.sad.xml"), S::OK, "copy(the SAD, /node/copy.sad.xml): between file systems");
    is(mgr.copy("/node/copy.sad.xml", "/node/copy2.xml"), S::OK, "copy inside /node");
    is(mgr.copy("/node/copy2.xml", "/node/copy2.xml"), S::INVALID_FILE_NAME, "copy to itself (SCA345)");
    n = list(mgr, "/node/copy*", st);
    check(st == S::OK && n == 2 && g_items[0].size > 0 && g_items[0].size == g_items[1].size && g_items[0].hasTimes
              && g_items[0].modifiedTime > 0,
          "list(/node/copy*) -> 2 plain files of the same size, with times (SCA445-SCA447)");
    (void)mgr.remove("/node/copy.sad.xml");
    (void)mgr.remove("/node/copy2.xml");
    // Escapes.
    is(mgr.open("/node/../outside.txt", true, file), S::INVALID_FILE_NAME, "open(/node/../outside.txt)");
    is(mgr.create("/node/../outside.txt", file), S::INVALID_FILE_NAME, "create(/node/../outside.txt)");
    is(mgr.remove("/node/../outside.txt"), S::INVALID_FILE_NAME, "remove(/node/../outside.txt)");
    is(mgr.mkdir("/node/../d"), S::INVALID_FILE_NAME, "mkdir(/node/../d)");
    check(mgr.exists("/node/../outside.txt", there) == S::INVALID_FILE_NAME, "exists(/node/../outside.txt) -> INVALID_FILE_NAME");
    n = list(mgr, "/node/../*", st);
    check(st == S::INVALID_FILE_NAME && n == 0, "list(/node/../*) -> INVALID_FILE_NAME");
    is(mgr.open("/node/link_file", true, file), S::FILE_EXCEPTION, "open(a symbolic link to a file outside)");
    is(mgr.open("/node/link_dir/secret.txt", true, file), S::FILE_EXCEPTION,
       "open(a file behind a symbolic link to a directory outside)");
    is(mgr.create("/node/link_dir/planted.txt", file), S::FILE_EXCEPTION, "create(behind a symbolic link)");
    is(mgr.mkdir("/node/link_dir/sub"), S::FILE_EXCEPTION, "mkdir(behind a symbolic link)");
    is(mgr.remove("/node/link_file"), S::FILE_EXCEPTION, "remove(a symbolic link): not a plain file");
    check(mgr.exists("/node/link_dir/secret.txt", there) == S::OK && !there, "exists(behind a symbolic link) -> false");
    n = list(mgr, "/node/link_dir/*", st);
    check(n == 0, "list(/node/link_dir/*) -> nothing (%s)", CF::to_string(st));
    n = list(mgr, "/node/*", st);
    check(st == S::OK && !listed(n, "link_dir", CF::FileSystem::FileType::DIRECTORY)
              && !listed(n, "link_file", CF::FileSystem::FileType::PLAIN),
          "list(/node/*) shows no symbolic link");
}
#endif

}  // namespace

int main(int argc, char **argv) {
    std::printf("fs_check: file services, WF_SCA_FS_POSIX=%d\n", WF_SCA_FS_POSIX);
    std::fflush(stdout);
    static fw::DomainFileServices services;
    static fw::DeviceFileSystem device_fs;
    CF::FileManager &mgr = services.fileMgr();
    const S created = device_fs.create(argc > 1 ? argv[1] : "fs_root");
#if WF_SCA_FS_POSIX
    is(created, S::OK, "DeviceFileSystem.create(ROOT)");
    is(mgr.mount("/node", device_fs.fileSystem()), S::OK, "mount(/node, the device file system)");
#else
    is(created, S::NOT_SUPPORTED, "DeviceFileSystem.create without an OS file system");
    check(device_fs.fileSystem() == nullptr, "no device file system");
#endif
    // The freeze: from here on no malloc, calloc or realloc may run.
    g_frozen = true;
    names();
    static char sad[200];
    domain(mgr, sad, sizeof sad);
    mounts(mgr, services.profileFileSystem());
#if WF_SCA_FS_POSIX
    posix(mgr, sad);
#endif
    const unsigned long heap = g_heap_calls;
    g_frozen = false;
    check(heap == 0, "no heap use after the freeze: %lu call(s)", heap);
    std::printf("FS_CHECK_RESULT {\"checks\": %u, \"failed\": %u, \"heap_calls\": %lu}\n", g_checks, g_failed, heap);
    return g_failed == 0 ? 0 : 1;
}
