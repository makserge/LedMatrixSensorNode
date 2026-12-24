#ifndef OTA_TRIAL_H
#define OTA_TRIAL_H

// Rollback after a web update. The first boot of an uploaded image is a trial: unless the image is kept, the next
// reset boots the previous one again (the bootloader's app rollback). A crash or watchdog reset during the trial is
// such a reset. ota_trial_policy.h says when the image is kept, and when the node goes back by itself. A deliberate
// ESP.restart() keeps it. Images flashed over USB are not tried.
void otaTrialBegin();        // early in setup()
void otaTrialWifiStage();    // the Wi-Fi setup is about to start
void otaTrialWebStarted();   // the web server is up
void otaTrialLoop();         // every pass of loop()
bool otaTrialRunning();      // still on trial: the other slot holds the image to go back to

#endif
