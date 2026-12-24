#ifndef OTA_IMAGE_H
#define OTA_IMAGE_H

#include <stddef.h>
#include <stdint.h>
#include <string.h>

// Every firmware image carries the marker of the board it was built for. The web update looks for this build's marker
// in the uploaded file and refuses a file without it: the image of the other board revision (which would drive a
// button's GPIO as an output), another project's, or one built before the markers existed.
// Only the own board's marker may appear in an image: never write the other one into a string.
#ifdef BOARD_REV2
#define OTA_BOARD_MARKER "<LedMatrixSensorNode:board=rev2>"
#else
#define OTA_BOARD_MARKER "<LedMatrixSensorNode:board=rev1>"
#endif

// Finds a marker in a stream that arrives in pieces. The marker's first character must not occur again in it
// (true for '<' above): then, after a mismatch, a match can only restart at the current byte.
class OtaMarkerScanner {
public:
    void begin(const char* marker) {
        marker_ = marker;
        length_ = strlen(marker);
        matched_ = 0;
        found_ = false;
    }
    void feed(const uint8_t* data, size_t size) {
        for (size_t i = 0; i < size && !found_; i++) {
            const char c = (char)data[i];
            if (c != marker_[matched_]) matched_ = 0;
            if (c == marker_[matched_] && ++matched_ == length_) found_ = true;
        }
    }
    bool found() const { return found_; }

private:
    const char* marker_ = "";
    size_t length_ = 0;
    size_t matched_ = 0;
    bool found_ = false;
};

#endif
