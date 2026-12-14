# ESP32-S3 camera and Ethernet gateway

[Project](../../README.md) · [Sketch](ESP32_S3_cam.ino) · [GPIO map](../../hardware/README.md) · [Protocol](../../docs/protocol.md)

## Responsibilities

This Arduino sketch connects the camera and W5500 to the Pi. It forwards the sensor board's UART stream, handles snapshot requests locally and keeps counted audio blocks separate from newline-delimited commands.

## Hardware and pins

Use an ESP32-S3 camera board matching the parallel camera bus in the [pin map](../../hardware/README.md), a compatible camera, a W5500 SPI interface and the room node. The code contains an OV3660-specific tuning branch. Verify the fitted sensor before applying that identification to a board.

| Interface | GPIO assignment |
| --- | --- |
| UART1 | TX 43, RX 44, common ground with the other board |
| W5500 | CS 1, MOSI 41, SCK 42, MISO 47, reset 14 |
| Camera | D0–D7 on 11, 9, 8, 10, 12, 18, 17, 16. XCLK 15, PCLK 13, VSYNC 6, HREF 7, SDA 4, SCL 5 |

## Working principle and I/O

The gateway opens TCP to `192.168.10.1:5000` from a static `192.168.10.2` configuration. It forwards ordinary lines and PCM data to the sensor node. A valid `SNAP` request triggers one JPEG upload to the Pi at `/upload` on port 8000. The gateway sends the request ID in the HTTP upload headers. The sketch selects XGA with PSRAM or VGA with DRAM, using one frame buffer. The configured 20 MHz clock drives the camera XCLK signal. Ethernet SPI speed depends on the installed library.

## Build and run

1. Install Arduino IDE with an ESP32-S3 board package, `SPI`, `esp_camera.h` and an Ethernet library exposing `EthernetClient::setConnectionTimeout`, `hardwareStatus` and `linkStatus`. Record the selected Ethernet version and path from the verbose build output. The archive does not identify the original build library.
2. Open `ESP32_S3_cam.ino` in this folder and select the matching S3 camera board, flash and PSRAM settings. Enable **USB CDC On Boot**. The sketch enforces this to keep debug output off GPIO43/44.
3. Verify the physical reset line. The sketch pulses W5500 RST on GPIO14 low for 100 ms and waits 500 ms after release. Check the network values against the [Pi setup](../../raspberry-pi/README.md).
4. Run **Verify** before uploading to the camera board. Use a separate session for the room-node sketch.

## Test procedure

- Monitor USB at 115200. Record PSRAM detection, camera initialization and the `ETH DIAG` chip and link fields separately.
- Start the Pi coordinator. Check for `CONNECTED TO PI`, then verify that the sensor board returns state across the bridge.
- Request a snapshot through the Pi. Match the 12-character request ID with the JPEG received and check dimensions against the memory configuration.
- During an audio transfer check for missing bytes, write timeouts and delayed state updates. Record results with the [test sheet](../../tests/bench-record.csv).

The 2 Mbaud setting is a source configuration. Its reliability on the assembled wiring remains a bench test.
