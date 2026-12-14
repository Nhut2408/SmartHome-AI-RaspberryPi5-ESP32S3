# Hardware reference

[Project](../README.md) · [Gateway sketch](../firmware/ESP32_S3_cam/ESP32_S3_cam.ino) · [Room sketch](../firmware/ESP32_S3_Sensor_Stream/ESP32_S3_Sensor_Stream.ino) · [Bench plan](../tests/README.md)

## Hardware inventory

The pin definitions below come from the two sketches. They document the software's expectations. Compare the firmware assignments with the [KiCad project and review notes](kicad/README.md), [schematic inventory](kicad/design-inventory.csv) and [pad map](kicad/pad-map.csv). The [proposal drawings](../docs/report/README.md) illustrate an earlier design.

| Assembly | Parts identified in the source or report | What to verify on the PCB |
| --- | --- | --- |
| Host | Raspberry Pi 5, Ethernet, storage, cooling and supply | The proposal budgets an 8 GB board. Check the deployed configuration |
| Gateway | ESP32-S3 camera board, camera bus, W5500 Ethernet controller | Sensor ID, PSRAM, FPC pin order and W5500 reset routing |
| Room controller | ESP32-S3, N16R8 configuration in the source notes | Module marking, accessible GPIOs, common reference and debug interface |
| Sensors | DHT11 and RD-04 | DHT data and radar OUT routing. Radar reports presence only |
| Audio | INMP441 I²S microphone, MAX98357A I²S amplifier and speaker | Microphone slot selection, clock lines, speaker and amplifier ratings |
| Display | ST7789 SPI panel, 240 × 320 | Backlight, color order, rotation and panel revision |
| Outputs | Lamp and fan PWM control, Panasonic-compatible IR transmission | Driver topology, rated loads, IR emitter and actual receiver response |

## GPIO map

Numbers are local to each MCU. For example, GPIO14 resets the Ethernet controller on one board and reads the radar on the other. Pin names in [gpio.csv](gpio.csv) are exported directly from the sketches.

### Camera gateway

| Device | Signal | GPIO |
| --- | --- | --- |
| W5500 | CS / MOSI / SCK / MISO / RST | 1 / 41 / 42 / 47 / 14 |
| Camera | D0 / D1 / D2 / D3 | 11 / 9 / 8 / 10 |
| Camera | D4 / D5 / D6 / D7 | 12 / 18 / 17 / 16 |
| Camera | XCLK / PCLK / VSYNC / HREF | 15 / 13 / 6 / 7 |
| Camera | SCCB data / clock | 4 / 5 |
| Camera | PWDN / RESET | Both configured as −1, no dedicated control GPIO |
| UART1 | TX / RX | 43 / 44 |

### Room node

| Device | Signal | GPIO |
| --- | --- | --- |
| INMP441 | WS / SCK / SD | 4 / 5 / 6 |
| MAX98357A | DIN / BCLK / LRC | 7 / 15 / 16 |
| ST7789 | CS / RESET / DC / MOSI / SCLK / BL | 38 / 2 / 1 / 41 / 42 / 17 |
| DHT11 | Data | 8 |
| RD-04 | OUT | 14 |
| IR transmitter | Panasonic send | 3 |
| Light and fan drivers | Light PWM / fan PWM | 18 / 21 |
| UART1 | TX / RX | 43 / 44 |

### Interconnect

| Gateway end | Room end | Function |
| --- | --- | --- |
| GPIO43 TX | GPIO44 RX | Commands and playback PCM |
| GPIO44 RX | GPIO43 TX | Sensor state, recorded PCM and acknowledgements |
| GND | GND | Shared signal reference |

Use a dedicated USB debug interface separate from the inter-board link. Check the exact board revision before assigning GPIO38 to the display. Espressif lists the onboard RGB LED on GPIO48 for [DevKitC-1 v1.0](https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32s3/esp32-s3-devkitc-1/user_guide_v1.0.html) and GPIO38 for [v1.1](https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32s3/esp32-s3-devkitc-1/user_guide_v1.1.html). These are reference boards. Confirm the actual carrier revision separately.

## Hardware bring-up and fault isolation

1. With power off, trace the two crossed serial connections, ground and reset net against the fitted board. Check the supply and level requirements of each installed module.
2. Test the controllers with external loads disconnected. Record the supply behavior during camera startup, display initialization and audio playback.
3. Isolate the Ethernet path from the UART path. First confirm W5500 detection and link, then TCP connection, then a node state with a changing sequence number.
4. Measure the PWM pins before evaluating driver outputs. A valid serial reply and an output waveform are separate observations.
5. Keep annotated evidence of test points, expected signals, measured behavior and the change that resolved each issue. Use the [measurement template](../tests/bench-record.csv).

The controller GPIOs and connector labels alone cannot establish supply margins or physical load ratings. Verify the populated driver modules before load testing.
