#ifndef OTA_TRIAL_POLICY_H
#define OTA_TRIAL_POLICY_H

#include <stdint.h>

// When a freshly updated image is kept and when the previous one comes back (see ota_trial.h). No Arduino here, so
// that test/host/ota_host_test.cpp can run it. All times are millis() since this boot.
static const uint32_t OTA_TRIAL_MS = 60000;        // how long each condition below has to hold
static const uint32_t OTA_TRIAL_LOOP_MS = 5000;    // loop() counts as running if it ran this recently

enum OtaTrialVerdict { OTA_TRIAL_WAIT, OTA_TRIAL_KEEP, OTA_TRIAL_ROLL_BACK };

struct OtaTrialFacts {
    uint32_t nowMs;
    bool wifiStage;             // setup() reached the Wi-Fi setup
    uint32_t wifiStageMs;
    bool wifiConnected;
    uint32_t connectedSinceMs;  // valid while wifiConnected
    bool webStarted;            // the web server, which takes the next update
    uint32_t webStartedMs;
    uint32_t loopMs;            // the last pass of loop(), which serves it (webStartedMs before the first)
};

// Wi-Fi being away is never a reason to roll back: without a connection the image is kept once it has lasted
// OTA_TRIAL_MS in the Wi-Fi setup (the setup portal, which has an update page of its own, is up by then).
static inline OtaTrialVerdict otaTrialVerdict(const OtaTrialFacts& f) {
    if (f.webStarted) {
        if (f.nowMs - f.loopMs >= OTA_TRIAL_MS) return OTA_TRIAL_ROLL_BACK;          // nothing serves the web UI
        if (f.nowMs - f.webStartedMs >= OTA_TRIAL_MS && f.nowMs - f.loopMs < OTA_TRIAL_LOOP_MS) return OTA_TRIAL_KEEP;
        return OTA_TRIAL_WAIT;
    }
    if (!f.wifiStage) return f.nowMs >= OTA_TRIAL_MS ? OTA_TRIAL_ROLL_BACK : OTA_TRIAL_WAIT;   // setup() hangs
    if (f.wifiConnected) {                                                           // connected, yet no web server
        return f.nowMs - f.connectedSinceMs >= OTA_TRIAL_MS ? OTA_TRIAL_ROLL_BACK : OTA_TRIAL_WAIT;
    }
    return f.nowMs - f.wifiStageMs >= OTA_TRIAL_MS ? OTA_TRIAL_KEEP : OTA_TRIAL_WAIT;
}

#endif
