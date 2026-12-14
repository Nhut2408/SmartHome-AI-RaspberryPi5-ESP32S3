# AI Smart Home System – Raspberry Pi 5 & ESP32-S3

[Tiếng Việt](README.vi.md) · [Watch the demo on YouTube](https://www.youtube.com/watch?v=d6SU66fm2kI) · [Hardware and GPIO](hardware/README.md) · [KiCad](hardware/kicad/README.md) · [Validation](tests/README.md)

A Vietnamese voice assistant for a room-scale smart home. A Raspberry Pi 5 interprets requests and checks device feedback. Two ESP32-S3 boards handle the microphone, speaker, sensors, camera, display and outputs. The boards exchange audio and device commands over a wired link.

<p align="center">
  <a href="https://www.youtube.com/watch?v=d6SU66fm2kI"><img src="images/prototype.jpg" width="640" alt="Assembled prototype with the TFT dashboard and front speaker"></a><br>
  <a href="https://www.youtube.com/watch?v=d6SU66fm2kI"><b>▶ Watch the prototype in action</b></a>
</p>

## My contributions

I proposed the project, designed the hardware and selected the modules. I worked on sound recognition, including amplitude thresholds and feature extraction. I also took measurements and traced faults across the testboard, PCB and software. The full system was a team effort.

## Hardware design

The carrier brings together the two ESP32-S3 boards, W5500 Ethernet, I²S audio and separate lamp and fan PWM outputs. The KiCad layout contains 21 footprints and 229 bottom-copper track segments. The photograph shows the assembled prototype. The board revision inside the enclosure has not been matched to this layout.

| Schematic overview | Bottom copper viewed from above |
| :---: | :---: |
| [![Schematic overview](images/schematic-overview.png)](images/schematic-overview.png) | [![PCB routing](images/pcb-routing.png)](images/pcb-routing.png) |

[KiCad design review](hardware/kicad/README.md) · [Component cross-check](hardware/kicad/design-inventory.csv) · [Pad and net map](hardware/kicad/pad-map.csv)

This is a design snapshot for review. Verify the UART header orientation, display variant and schematic-only components before fabrication.

## What the system does

- **Voice and manual control.** Change lamp brightness or fan speed, or send Panasonic air-conditioner commands by infrared. The Pi checks the state returned with a command acknowledgement.
- **Room monitoring.** Read DHT11 temperature and humidity, debounce the RD-04 presence signal and show status on an ST7789 display using LVGL.
- **Camera snapshots.** Request individual JPEG images from the gateway. With compatible weights, the Pi aggregates expression classifications over several images.
- **Speech and reasoning.** Route simple requests directly and send contextual questions to a local Qwen model through Ollama. Speech output uses Edge TTS when available, with a Piper fallback. Some services require internet access.

## Hardware and software architecture

[![System architecture](docs/architecture/system.png)](https://www.youtube.com/watch?v=d6SU66fm2kI)

| Module | What runs there | Interfaces |
| --- | --- | --- |
| [Room node](firmware/ESP32_S3_Sensor_Stream/README.md) | Voice activity detection, environmental sensing, display and device outputs | I²S, SPI, GPIO, PWM, IR, UART1 |
| [Camera gateway](firmware/ESP32_S3_cam/README.md) | Camera capture and bidirectional forwarding between UART and W5500 Ethernet | Camera data bus, SCCB, SPI, TCP, HTTP |
| [Raspberry Pi 5](raspberry-pi/README.md) | Python V1 coordinator, speech recognition, command checks, vision, speech synthesis and optional MQTT | TCP 5000, HTTP 8000, local Ollama, MQTT |

The room node sends PCM16 audio and telemetry through the gateway. For a new lamp setting, the Pi sends a request ID and an 8-bit PWM value. The node applies it and returns the current state. A mismatched value prevents the Pi from reporting success. A matching ACK confirms the controller state only. Actual lamp output, fan speed and IR reception require independent measurement.

[Follow a command through the system](docs/protocol.md) · [Review the pin map and component list](hardware/README.md) · [Compare the proposal with V1](docs/report/README.md)

## Audio processing

The microphone path converts I²S samples to **16 kHz mono PCM16**. Two consecutive blocks with a peak of at least 600 trigger recording. A circular buffer retains up to 500 ms before the trigger. On the Pi, both peak and RMS must pass the selected gate before recognition.

The code supports a 163-value acoustic feature vector and a separate 32 × 128 log-Mel representation. Tiny and Small can resolve short commands. Medium can reuse the same recording when the wake-word policy permits. [Signal processing notes](docs/architecture/README.md) explain the thresholds, feature paths and behavior when weights are absent.

## Quick start

Run the offline checks from the repository root with Python 3.12 and NumPy. No boards, network services or trained weights are needed for the tests.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r tests/requirements.txt
python -B -m unittest discover -s tests -v
```

On Windows, activate with `.\.venv\Scripts\Activate.ps1` in PowerShell. For deployment, follow the three module guides above. Keep the Arduino sketch folders intact and use [lv_conf.h](firmware/config/lv_conf.h) with LVGL 8.4. The [Pi guide](raspberry-pi/README.md) lists the models, services and local configuration required for each feature.

## Testing and engineering trade-offs

**20 host checks passed** on Windows with Python 3.12.14 and NumPy 2.3.5. They cover the Python runtime and selected firmware constants and files. The source export omits trained weights, the mobile client and raw bench logs. Firmware compilation and end-to-end operation on boards remain unverified for this snapshot.

| Engineering problem | Approach in the source |
| --- | --- |
| A PCM sample can contain a newline or a command tag | Parse the announced byte count before looking for another text line. |
| A retry can repeat an actuator command | Reuse the request ID. The node remembers eight completed IDs and replies with current state. |
| A repeated sensor packet can skew a mean | Skip invalid readings and repeated sample sequence numbers in the Pi's 20-second buckets. |

See the [test plan and results](tests/README.md) and [original proposal figures](docs/report/README.md). The next bench checks are UART integrity at 2 Mbaud, PWM output at several duty settings, and recognition performance across different noise levels.

## Repository guide

| Path | Contents |
| --- | --- |
| [raspberry-pi](raspberry-pi/) | 20 Python runtime modules, dependencies and sample broker configurations |
| [firmware](firmware/) | Two independent Arduino sketches, display assets and LVGL configuration |
| [hardware](hardware/) | KiCad project, component inventory, GPIO tables and board checks |
| [images](images/) | Prototype photograph and design previews |
| [docs](docs/) | Architecture, protocol and selected design figures |
| [tests](tests/) | Reproducible offline checks and a hardware measurement plan |

## Author

Fourth-year Computer Engineering student at the Industrial University of Ho Chi Minh City (IUH). This portfolio documents my work on a team prototype, with a focus on hardware integration, signal processing and debugging.
