// Host test of the web update's checks.   make -C test/host ota
#include <stdio.h>
#include <string>
#include "ota_image.h"
#include "ota_trial_policy.h"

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

// A boot of the node, second by second: when the trial ends and how. -1 = never happens.
struct Boot { long wifiStage, connected, web, loopStops; };
static OtaTrialVerdict run(const Boot& b, uint32_t& atMs) {
    for (uint32_t now = 0; now <= 600000; now += 500) {
        OtaTrialFacts f = {};
        f.nowMs = now;
        f.wifiStage = b.wifiStage >= 0 && now >= (uint32_t)b.wifiStage;
        f.wifiStageMs = f.wifiStage ? b.wifiStage : 0;
        f.wifiConnected = b.connected >= 0 && now >= (uint32_t)b.connected;
        f.connectedSinceMs = f.wifiConnected ? b.connected : 0;
        f.webStarted = b.web >= 0 && now >= (uint32_t)b.web;
        f.webStartedMs = f.webStarted ? b.web : 0;
        f.loopMs = (b.loopStops >= 0 && now > (uint32_t)b.loopStops) ? b.loopStops : now;
        const OtaTrialVerdict v = otaTrialVerdict(f);
        if (v != OTA_TRIAL_WAIT) { atMs = now; return v; }
    }
    return OTA_TRIAL_WAIT;
}

static void trialTests() {
    uint32_t at = 0;
    CHECK(run({1000, 4000, 4500, -1}, at) == OTA_TRIAL_KEEP && at == 64500);        // a normal boot
    CHECK(run({1000, -1, -1, -1}, at) == OTA_TRIAL_KEEP && at == 61000);            // Wi-Fi away: portal up, image kept
    CHECK(run({1000, 120000, 120500, -1}, at) == OTA_TRIAL_KEEP && at == 61000);    // ... before the router returns
    CHECK(run({1000, 50000, 50500, -1}, at) == OTA_TRIAL_KEEP && at == 110500);     // a slow router
    CHECK(run({-1, -1, -1, -1}, at) == OTA_TRIAL_ROLL_BACK && at == 60000);         // setup() hangs before Wi-Fi
    CHECK(run({1000, 4000, -1, -1}, at) == OTA_TRIAL_ROLL_BACK && at == 64000);     // connected, no web server
    CHECK(run({1000, 4000, 4500, 4500}, at) == OTA_TRIAL_ROLL_BACK && at == 64500); // loop() never runs
    CHECK(run({1000, 4000, 4500, 30000}, at) == OTA_TRIAL_ROLL_BACK && at == 90000);// loop() stops
    CHECK(run({1000, 4000, 4500, 63000}, at) == OTA_TRIAL_KEEP);                    // a short stall is not a stop
}

int main() {
    trialTests();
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
