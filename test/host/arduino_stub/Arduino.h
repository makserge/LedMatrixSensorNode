// Just enough of the Arduino API to compile lib/PubSubClient on a PC (mqtt_host_test.cpp).
#ifndef ARDUINO_STUB_H
#define ARDUINO_STUB_H
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef bool boolean;
#define PROGMEM
#define pgm_read_byte_near(p) (*(const uint8_t*)(p))

uint32_t millis();   // the test's clock
void yield();        // advances it

class Print {
public:
    virtual ~Print() {}
    virtual size_t write(uint8_t) = 0;
    virtual size_t write(const uint8_t* buf, size_t size) {
        size_t n = 0;
        while (n < size && write(buf[n])) n++;
        return n;
    }
};
#endif
