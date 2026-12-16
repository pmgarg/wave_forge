// Review 05 S-07: a consumer compiled with the compiler's default flags (no -fno-rtti of its
// own) that derives from wf_sca::Resource. Its vtable is emitted here (key function below);
// with RTTI on it would refer to "typeinfo for wf_sca::Resource", which the adapter library
// (built with -fno-rtti) does not define. The library exports -fno-rtti as a usage
// requirement, so this file is compiled without RTTI and links.
#include <cstdio>

#include "wf_sca/Resource.hpp"

struct ConsumerResource : wf_sca::Resource {
    CF::Status runTest(std::uint32_t testid, CF::Properties &testValues) noexcept override;
};

CF::Status ConsumerResource::runTest(std::uint32_t testid, CF::Properties &testValues) noexcept {
    (void)testid;
    (void)testValues;
    return CF::Status::OK;
}

int main() {
    std::puts("RESULT ok");
    return 0;
}
