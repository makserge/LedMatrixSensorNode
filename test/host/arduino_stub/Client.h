#ifndef CLIENT_STUB_H
#define CLIENT_STUB_H
#include "Arduino.h"
#include "IPAddress.h"
class Client : public Print {
public:
    virtual int connect(IPAddress ip, uint16_t port) = 0;
    virtual int connect(const char* host, uint16_t port) = 0;
    virtual int available() = 0;
    virtual int read() = 0;
    virtual void flush() = 0;
    virtual void stop() = 0;
    virtual uint8_t connected() = 0;
    using Print::write;
};
#endif
