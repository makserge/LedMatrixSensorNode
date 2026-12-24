#include "ota_trial.h"
#include <Arduino.h>
#include <WiFi.h>
#include <atomic>
#include <esp_ota_ops.h>
#include <esp_system.h>
#include "ota_trial_policy.h"

// Overrides the core's weak default (false), with which initArduino() keeps a new image before setup() even runs.
extern "C" bool verifyRollbackLater() { return true; }

static std::atomic<bool> onTrial(false);
static std::atomic<bool> wifiStage(false), webStarted(false);
static std::atomic<uint32_t> wifiStageMs(0), webStartedMs(0), loopMs(0);

// Once: from the monitor task or from a restart, whichever comes first.
static void keepImage(const char* why) {
    if (!onTrial.exchange(false)) return;
    // Not if something else has been made the boot image meanwhile (the setup portal's update page): the call below
    // marks the boot image, and that one has to have its own trial.
    if (esp_ota_get_boot_partition() != esp_ota_get_running_partition()) return;
    const esp_err_t err = esp_ota_mark_app_valid_cancel_rollback();
    Serial.printf("[OTA] New firmware kept (%s)%s\n", why, err == ESP_OK ? "" : " - MARKING IT FAILED");
}

// ESP.restart() is deliberate (setup portal timed out, Wi-Fi reset): not a fault of the image. A panic or a watchdog
// reset does not come here.
static void keepOnRestart() { keepImage("restart on purpose"); }

static void otaTrialTask(void*) {
    bool wasConnected = false;
    uint32_t connectedSinceMs = 0;
    while (onTrial) {
        vTaskDelay(pdMS_TO_TICKS(500));
        OtaTrialFacts f;
        f.wifiStage = wifiStage;
        f.wifiStageMs = wifiStageMs;
        f.webStarted = webStarted;
        f.webStartedMs = webStartedMs;
        f.loopMs = loopMs;
        f.nowMs = millis();   // after the stamps above, so that none of them is ahead of it
        f.wifiConnected = f.wifiStage && WiFi.status() == WL_CONNECTED;
        if (f.wifiConnected && !wasConnected) connectedSinceMs = f.nowMs;
        wasConnected = f.wifiConnected;
        f.connectedSinceMs = connectedSinceMs;

        const OtaTrialVerdict verdict = otaTrialVerdict(f);
        if (verdict == OTA_TRIAL_KEEP) {
            keepImage(f.webStarted ? "web UI running" : "no Wi-Fi to try it on");
        } else if (verdict == OTA_TRIAL_ROLL_BACK && onTrial.exchange(false)) {   // first: it restarts the node
            Serial.println("[OTA] New firmware has no working web UI - going back to the previous one");
            Serial.flush();
            esp_ota_mark_app_invalid_rollback_and_reboot();   // returns only if there is nothing to go back to
            Serial.println("[OTA] No previous firmware to go back to");
        }
    }
    vTaskDelete(NULL);
}

void otaTrialBegin() {
    esp_ota_img_states_t state;
    if (esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) != ESP_OK) return;
    if (state == ESP_OTA_IMG_NEW) {   // the bootloader moves NEW to PENDING_VERIFY, if it knows rollback
        Serial.println("[OTA] This bootloader has no rollback: flash once over USB to get it");
    }
    if (state != ESP_OTA_IMG_PENDING_VERIFY) return;
    Serial.println("[OTA] New firmware on trial");
    onTrial = true;
    // Above loop() and the other tasks, so that a busy one cannot keep it from deciding.
    if (esp_register_shutdown_handler(keepOnRestart) != ESP_OK ||
        xTaskCreate(otaTrialTask, "OtaTrial", 4096, NULL, 3, NULL) != pdPASS) {
        keepImage("the trial could not be set up");
    }
}

void otaTrialWifiStage() {
    wifiStageMs = millis();
    wifiStage = true;
}

void otaTrialWebStarted() {
    webStartedMs = millis();
    loopMs = millis();
    webStarted = true;
}

void otaTrialLoop() { loopMs = millis(); }

bool otaTrialRunning() { return onTrial; }
