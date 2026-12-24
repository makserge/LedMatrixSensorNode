// Host test of the web update's checks.   make -C test/host ota
#include <stdio.h>
#include <string>
#include "ota_image.h"

static int fails = 0;
#define CHECK(c) do { if (!(c)) { printf("  FAIL line %d: %s\n", __LINE__, #c); fails++; } } while (0)

// The image in pieces of `chunk` bytes, as the upload delivers it.
static bool accepted(const std::string& image, size_t chunk, const char* marker) {
    OtaMarkerScanner s;
    s.begin(marker);
    for (size_t i = 0; i < image.size(); i += chunk) {
        const size_t n = image.size() - i < chunk ? image.size() - i : chunk;
        s.feed((const uint8_t*)image.data() + i, n);
    }
    return s.found();
}

int main() {
    const std::string own = OTA_BOARD_MARKER;
    const std::string rev1 = "<LedMatrixSensorNode:board=rev1>", rev2 = "<LedMatrixSensorNode:board=rev2>";
    const std::string other = own == rev1 ? rev2 : rev1;
    const std::string pad("\xE9\x00\x01<<Led", 8);
    CHECK(own.find('<', 1) == std::string::npos);                    // what the scanner relies on

    for (size_t chunk : {(size_t)1, (size_t)2, (size_t)7, (size_t)31, (size_t)1436, (size_t)100000}) {
        CHECK(accepted(pad + own + pad, chunk, own.c_str()));
        CHECK(accepted(own, chunk, own.c_str()));
        CHECK(accepted(pad + own.substr(0, 9) + own, chunk, own.c_str()));   // a false start, then the marker
        CHECK(!accepted(pad + other + pad, chunk, own.c_str()));
        CHECK(!accepted(pad + pad, chunk, own.c_str()));                     // no marker: an older image
        CHECK(!accepted(pad + own.substr(0, own.size() - 1), chunk, own.c_str()));
    }
    CHECK(!accepted("", 1, own.c_str()));

    printf(fails ? "%d FAILED\n" : "ALL PASSED\n", fails);
    return fails ? 1 : 0;
}
