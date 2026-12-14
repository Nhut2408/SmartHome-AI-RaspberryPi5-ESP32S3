# Communication protocol

[Project](../README.md) · [Pi parser](../raspberry-pi/wire_protocol.py) · [Gateway](../firmware/ESP32_S3_cam/README.md) · [Room node](../firmware/ESP32_S3_Sensor_Stream/README.md)

## Transport

| Link | Endpoints | Payload |
| --- | --- | --- |
| UART1 | Cross GPIO43 TX to GPIO44 RX on each board, with shared ground | 2,000,000 baud, 8N1. The USB debug rate is 115,200 |
| TCP | Gateway `192.168.10.2` connects to Pi `192.168.10.1:5000` | Bidirectional text and counted PCM blocks |
| HTTP | Gateway to Pi `POST /upload` on port 8000 | One JPEG with `Content-Length`, `X-Request-ID` and `X-Image-Number` |
| Private MQTT | Pi to a configured TLS broker, port 8883 by default | Commands, state, availability and assistant messages under a namespace |
| ThingSpeak | Optional MQTT bridge | Telemetry and a separate command channel. Both identifiers must be supplied locally |

## Device command

```mermaid
sequenceDiagram
    participant P as Pi coordinator
    participant G as Camera gateway
    participant N as Room node
    P->>G: CMD with request ID and target
    G->>N: Forward line over UART
    N->>N: Validate values and check recent IDs
    N->>N: Apply new request and collect state
    N-->>G: ACK with ID and reported state
    G-->>P: Forward ACK over TCP
    P->>P: Compare status, ID and requested fields
```

Text frames end with LF. A valid example for a lamp command follows.

```text
[CMD:{"req_id":"req_123abc","device":"light","light":128}]
```

The room node validates request IDs of 1–24 characters, fan and lamp PWM from 0 to 255, mode `AI` or `MANUAL`, and an optional `ac` object with integer `power` of 0 or 1 and `temp` from 16 to 30. A successful `ACK` contains the request ID, `status` and current state. Invalid commands may return `ERROR`. The node keeps the last eight completed IDs to avoid a second action on a retry.

For a new action, the Pi can attempt transmission twice, allowing 2.5 seconds for the ACK per successful send. It rejects mismatched returned values. A matching lamp or fan state reported within the configured ten-second freshness window can avoid a redundant command. The IR path has no physical receiver confirmation.

## Audio, presence and camera messages

| Request or event | Behavior |
| --- | --- |
| `[GET_STATE]` or `[PING]` | `[STATE:{...}]` carries sample sequence, validity, environmental readings, radar and actuator values |
| `[PERSON_NEAR]` | Radar assertion after filtering. A state frame carries the raw and debounced flags |
| `[LISTEN_VAD:6]` | `[ACK_VAD]` followed by a recording or `[VAD_TIMEOUT]`. A memory fallback can use fixed recording |
| `[RECORD:4]` | The fixed capture path acknowledges with `[ACK_REC]` |
| `[VOICE:N]` | After LF, read exactly N microphone bytes. The Pi accepts positive even lengths up to 480,000 bytes |
| `[AUDIO:N]` | Wait for `[READY_AUDIO]`, send N playback bytes, then expect `[PLAY_DONE]` or `[AUDIO_ERR]`. The streaming node accepts up to 256,000 bytes |
| `[SNAP:012345abcdef]` | Gateway consumes a 12-character lowercase hexadecimal ID and sends JPEG via HTTP. Capture or upload failure can produce `[SNAP_ERR:012345abcdef]` |
| `[LINK:1]`, `[CLOCK:...]`, `[UI:...]` | Link indication, clock update and display stage |

The Pi's stream parser never scans a PCM payload for text delimiters. While a recording is incomplete, it raises a timeout after more than three seconds without data or more than fifteen seconds total. A partial frame must be discarded. The Pi's text limit is 512 bytes. Keep outbound control lines within the sensor's 511-character buffer and the JSON document's capacity.

For snapshots, the server checks the request ID, bounds the body at 2 MiB, reads the declared byte count and checks JPEG boundary markers. This is a transport check. The separate vision path decodes images.

## App command format

The [private MQTT handler](../raspberry-pi/private_mqtt.py) listens on `<namespace>/command`. A message uses `id`, `ts` in Unix milliseconds, `target` and a `fields` object. Retained commands are ignored. A timestamp may be up to 30 seconds old or 10 seconds ahead of the Pi clock.

| Key | Meaning | Accepted values |
| --- | --- | --- |
| `field1` | Fan level | 0–3, mapped to PWM 0, 85, 170 or 255 |
| `field2` | Light brightness | Integer percent 0–100, converted to 8-bit PWM |
| `field4` and `field6` | AC power and temperature | 0 or 1 and 16–30 °C, sent together |
| `field7` | Mode | 0 for manual, 1 for AI |

The app ID and the MCU request ID have different scopes. The Pi translates a validated request into hardware commands. The app client itself is outside this repository.

## Inspection points

1. On connection, the Pi sends the startup mode, clock and a state query. Confirm the value of `sensor_valid` and advancing `sample_seq` before trusting environmental readings.
2. Trace a command ID from the Pi send log to the node ACK. Measure the actual PWM output on the corresponding GPIO.
3. For playback issues, distinguish a missing ready event, a short payload and a missing completion event. Reproduce the framing logic offline with [test_runtime.py](../tests/test_runtime.py).
