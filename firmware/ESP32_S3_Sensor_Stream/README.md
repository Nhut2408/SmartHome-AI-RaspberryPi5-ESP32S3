# ESP32-S3 room node · sensing, audio and actuation

[Project](../../README.md) · [Sketch](ESP32_S3_Sensor_Stream.ino) · [Hardware](../../hardware/README.md) · [Audio](../../docs/architecture/README.md)

## Responsibilities and pins

The room node reads environmental and presence signals, buffers microphone audio, plays responses, updates a TFT and translates validated requests into PWM and infrared output.

| Function | Board signals |
| --- | --- |
| INMP441 input | I²S0 WS 4, BCLK 5, SD 6 |
| MAX98357A output | I²S1 DIN 7, BCLK 15, LRC 16 |
| DHT11 and RD-04 | Data 8 and active-high presence 14 |
| ST7789 | CS 38, DC 1, RST 2, MOSI 41, SCK 42, backlight 17 |
| Lamp, fan and Panasonic IR | PWM 18, PWM 21 and IR 3 |
| Camera board | UART1 TX 43 to RX 44 and RX 44 from TX 43, common ground |

## Working principle

The firmware publishes sensor status and receives commands through UART1. It debounces the radar output, validates DHT readings and updates an LVGL dashboard. The GUI uses a dedicated task in [gui_bridge.cpp](src/gui/gui_bridge.cpp). The [runtime](src/gui/runtime/) and [generated files](src/gui/generated/) provide dashboard behavior, fonts and animation frames.

The microphone driver reads two 32-bit slots, selects one, shifts by 14 bits and clips to signed PCM16. The speaker path duplicates each incoming mono sample into two output slots. The Panasonic IR routine stops the I²S peripherals during transmission and then restarts them.

## Build and run

1. Open [ESP32_S3_Sensor_Stream.ino](ESP32_S3_Sensor_Stream.ino) with its entire `src/` subtree. Use the ESP32 Arduino core 3.3.12 and LVGL 8.4 configuration recorded in the export. Install Adafruit GFX, Adafruit ST7735 and ST7789, DHT, IRremoteESP8266 and ArduinoJson with their dependencies. Exact versions of the other libraries were not recorded.
2. Use [lv_conf.h](../config/lv_conf.h) for this sketch. In an isolated Arduino sketchbook, put it in `libraries/lv_conf.h` alongside `libraries/lvgl/`. Keep `LV_COLOR_DEPTH=16` and `LV_COLOR_16_SWAP=0`. Avoid overwriting another project's shared configuration.
3. For the documented N16R8 target, select ESP32-S3, 16 MB flash, OPI PSRAM and USB CDC On Boot. Verify the installed module and choose a partition layout that fits the compiled application.
4. Run **Verify** and inspect the size report. Start with actuator loads disconnected. Upload only to the room node and monitor USB at 115200.

## Test procedure

1. Record PSRAM allocation, the startup beep and TFT behavior. Verify the display colors and orientation before editing the panel configuration.
2. Observe `STATE` heartbeats. Check that the DHT updates its sequence and that invalid readings are flagged. Allow the radar's 15-second startup interval.
3. Compare UART TX and RX on the two boards. Check for `ACK_VAD`, a byte-counted `VOICE` frame or `VAD_TIMEOUT`. Repeat during playback with `READY_AUDIO` and `PLAY_DONE`.
4. Probe GPIO18 and GPIO21 at 0, 128 and 255. Use the intermediate duty setting for frequency measurement. Test IR independently. Check that microphone capture resumes afterward.

See the [wire protocol](../../docs/protocol.md) for request ranges and [bench plan](../../tests/README.md) for evidence to record. The GUI sources came from a separate stable export. The package does not prove which GUI revision was flashed.
