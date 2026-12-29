#include <Arduino.h>
#include <Wire.h>
#include "wifi_management.h"
#include "constants.h"
#include "co2_sensor.h"
#include "temp_humidity_sensor.h"
#include "light_sensor.h"
#include "spectrum_analyzer.h"
#include "display_manager.h"
#include "mqtt_manager.h"
#include "ntp_clock.h"
#include "i2c_mutex.h"
#include "ota_trial.h"
#include "web_server_ui.h"

void setup() {
    Serial.begin(115200);
    otaTrialBegin();               // a freshly updated image can still be rolled back from here on

    initI2CMutex();

    Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN);

    initDisplayTask();
    initWiFiManagement();
    initSpectrumAnalyzerTask();
    initCo2SensorTask();
    initTempHumiditySensorTask();
    initNtpClockTask();
    initLightSensorTask();
    initMqttTask();
}

void loop() {
    webUi.loop(); // web UI + OTA; a successful upload reboots from inside this call
    updateWiFiManagement();
    vTaskDelay(pdMS_TO_TICKS(5));
}
