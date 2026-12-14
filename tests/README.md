# Validation and bench plan

[Project](../README.md) · [Protocol](../docs/protocol.md) · [Measurement sheet](bench-record.csv)

## Reproducing the offline checks

From the repository root, with NumPy installed in a Python 3.12 environment, run

```bash
python -B -m unittest discover -s tests -v
```

The tests use temporary copies of the Python modules so that importing the coordinator cannot leave a log in the checkout. There are no network connections or physical actuator commands. Warnings about absent optional command tables, acoustic models and MQTT settings are expected in these tests.

| Group | Checks | Recorded host result |
| --- | ---: | --- |
| [PCM and text framing](test_runtime.py) | 4 | Passed across all split points of a sample packet, invalid lengths, line overflow and timeout |
| [Audio and wake detection](test_runtime.py) | 7 | Passed on synthetic data including a 440 Hz tone, silence, a transient, low peaks and malformed samples |
| [Control and telemetry](test_runtime.py) | 5 | Passed for PWM conversion, invalid scenarios, simulated ACK comparison, sensor deduplication and empty MQTT settings |
| [Sketch and asset checks](test_firmware_contract.py) | 4 | Passed static comparison of UART, upload markers, sampling, PWM, GUI files and local includes |

**Recorded environment** — Windows, Python 3.12.14, NumPy 2.3.5. All 20 tests passed. Synthetic signals validate array shape, numeric stability, thresholds and parsing. They provide no speech-accuracy estimate. The four firmware checks examine source text without a compiler.

## Hardware tests still to run

Use [bench-record.csv](bench-record.csv) to log actual results. Record the board marking, firmware revision, supply, instrument settings and test conditions before comparing captures.

| ID | Stimulus and observation point | Evidence to collect |
| --- | --- | --- |
| B01 | Boot each board with loads disconnected. Observe supply and USB logs | Supply trace, PSRAM status, reset reason and display initialization |
| B02 | Decode both UART1 directions at 2,000,000 baud, 8N1. Exercise more than one capture and playback | Byte counts, framing errors, missed acknowledgements and trial count |
| B03 | Compare a DHT reading with a reference instrument. Hold the radar inactive then active after startup | Reference and measured values, validity flag, sample sequence, raw and filtered transitions |
| B04 | Request lamp and fan values 0, 128 and 255. Probe each MCU output and its driver separately | Duty cycle at each setting, frequency at 128, channel identity and actual load response |
| B05 | Record quiet room, controlled noise and spoken requests under fixed gain and distance | Peak and RMS, clipped samples, wake misses and false triggers per trial set |
| B06 | Request snapshots under different illumination | Request IDs, JPEG dimensions, transfer duration, missing images and available memory |
| B07 | Send Panasonic IR and then repeat capture and playback | IR receiver or appliance observation and confirmation of I²S recovery |
| B08 | Repeat a command ID, send a fresh ID, then interrupt and restore the gateway link | Duplicate handling, recovery time and a fresh confirmed node state |

## Remaining validation limits

The ESP32 toolchain and Arduino libraries were unavailable on the review machine. The tests did not compile or flash firmware, access a Pi or broker, load trained models, check the mobile client or measure performance on hardware. No end-to-end latency, classification accuracy, power consumption or PCB electrical compliance is claimed.
