# Host test of the spectrum signal chain.
# Written from SPEC-LED.md and public standards (W3C Web Audio API AnalyserNode maths); no third-party code.
#
#   make -C test/host                                      # g++ (C++11)
#   make -C test/host CXX=gcc LANGOPT="-x c -std=c99"      # a plain C compiler: the sources are C99 / C++ common subset
#
# Targets: all (= run), run (build + run), check (reference header up to date, then run), clean.
#          mqtt: the patched lib/PubSubClient (a C++ compiler with AddressSanitizer). ota: the web update's checks and the rollback policy.

CXX ?= g++
LANGOPT ?= -x c++ -std=c++11
OPT ?= -O2
PYTHON ?= python3
WARN = -Wall -Wextra -pedantic
INC = -I../../include

TARGET = spectrum_host_test
SOURCES = spectrum_host_test.cpp ../../src/spectrum_dsp.cpp
DEPS = spectrum_expected.h ../../include/spectrum_dsp.h

MQTT_TARGET = mqtt_host_test
MQTT_SOURCES = mqtt_host_test.cpp ../../lib/PubSubClient/src/PubSubClient.cpp
MQTT_DEPS = ../../lib/PubSubClient/src/PubSubClient.h $(wildcard arduino_stub/*.h)
SANITIZE ?= -fsanitize=address,undefined -fno-sanitize-recover=all -g

.PHONY: all run check mqtt ota clean

all: run

$(TARGET): $(SOURCES) $(DEPS)
	$(CXX) $(LANGOPT) $(WARN) $(OPT) $(INC) $(SOURCES) -o $@ -lm

run: $(TARGET)
	./$(TARGET)

$(MQTT_TARGET): $(MQTT_SOURCES) $(MQTT_DEPS)
	$(CXX) -std=c++11 -Wall $(SANITIZE) -Iarduino_stub -I../../lib/PubSubClient/src $(MQTT_SOURCES) -o $@

mqtt: $(MQTT_TARGET)
	./$(MQTT_TARGET)

ota_host_test: ota_host_test.cpp ../../include/ota_image.h ../../include/ota_trial_policy.h
	$(CXX) -std=c++11 $(WARN) $(SANITIZE) $(INC) ota_host_test.cpp -o $@

ota: ota_host_test
	./ota_host_test

check:
	$(PYTHON) -I -B ../../tools/tests/spectrum_reference.py --check
	$(MAKE) run

clean:
	rm -rf $(TARGET) $(TARGET).exe $(MQTT_TARGET) $(MQTT_TARGET).exe ota_host_test ota_host_test.exe *.dSYM
