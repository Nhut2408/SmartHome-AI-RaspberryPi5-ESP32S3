# Raspberry Pi 5 · V1 coordinator

[Project](../README.md) · [Signal processing](../docs/architecture/README.md) · [Wire protocol](../docs/protocol.md)

## Responsibilities and interfaces

The Pi accepts a TCP client from the camera gateway, receives JPEG uploads on a separate HTTP endpoint, interprets Vietnamese requests and checks the MCU response before announcing a change. The source uses a flat Python package layout. Keep all 20 modules beside [server.py](server.py).

| Area | Modules | Data path |
| --- | --- | --- |
| Orchestration | [server](server.py), [wire_protocol](wire_protocol.py), [sensor_average](sensor_average.py) | TCP bytes and JPEGs to queues, state, ACKs and sensor windows |
| Speech | [ai_mode](ai_mode.py), [speech_worker](speech_worker.py), [wake_words](wake_words.py), [tiny_commands](tiny_commands.py) | Captures to wake or command hypotheses. AI mode also runs the snapshot scan |
| Audio and classification | [acoustic_gate](acoustic_gate.py), [audio_frontend](audio_frontend.py), [voice_ml](voice_ml.py) | Acoustic features and short-text intent classification |
| Reasoning | [conversation](conversation.py), [assistant_reasoning](assistant_reasoning.py), [assistant_tools](assistant_tools.py), [pi_qwen](pi_qwen.py) | Session context, response validation, weather, search and local inference |
| Device control | [manual_mode](manual_mode.py), [voice_intents](voice_intents.py), [app_assistant](app_assistant.py) | Validated device targets and scenarios |
| App and output | [private_mqtt](private_mqtt.py), [cloud_assistant](cloud_assistant.py), [speech_cache](speech_cache.py) | App messages, local Qwen requests and cached Edge TTS audio |

## Hardware and network

Use a Raspberry Pi 5 running 64-bit Linux with a wired connection to the gateway. The proposal specifies 8 GB. Configure the Pi's dedicated Ethernet interface as `192.168.10.1/24` and the gateway as `192.168.10.2`. The gateway sketch contains both the target IP and a literal HTTP Host header. Keep these consistent if changing the subnet.

The process binds TCP 5000 and HTTP 8000 on all interfaces. Limit both to a trusted lab network. The ESP links carry unencrypted audio, images and control messages. No Pi GPIO wiring is required by the active Ethernet path. A reset GPIO constant alone does not establish a connection.

## Software and setup

From the repository root, use a virtual environment with a Python version supported by the wheels available for your Pi. The [requirements file](requirements.txt) lists imported packages for the full feature set. The source archive did not include a lockfile or a known-good Linux environment.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r raspberry-pi/requirements.txt
python -m pip check
python -B -m unittest discover -s tests -v
mkdir -p "$HOME/smart_home_ai"
```

Before starting the server, provision the resources required for the functions you want to test.

| Function | External resources and expected locations |
| --- | --- |
| Speech recognition | Faster-Whisper Tiny, Small and Medium model caches. Workers request CPU INT8 inference. Preload weights for disconnected use |
| Short commands | `tiny_command_samples.json` and `voice_ml_models.json` beside the Python modules. Missing tables limit learned shortcuts |
| Optional noise classifier | `acoustic_gate_model.json` beside the modules. Schema 2 also checks `acoustic_gate.onnx` against the configured SHA-256 |
| Vision | `~/smart_home_ai/best.onnx` or `~/smart_home_ai/best.pt` with compatible class labels. OpenCV and Ultralytics load the detector |
| Local reasoning | Ollama on `127.0.0.1:11434` with the custom model name `smart-home-qwen-v2`. Supply the original model or update `OLLAMA_MODEL` for a separately validated one |
| Speech output | `edge-tts` and `ffmpeg` for the online voice. For local fallback, install `piper` and place `vi_VN-25hours_single-low.onnx` or `vi_VN-vivos-x_low.onnx` and its matching configuration in `~/smart_home_ai/tts_model/`. Verify the voice sample rate against the 16 kHz playback path |
| Music and information | `mpv` and audio under `~/smart_home_ai/music/` or `~/Music/`. Weather uses Open-Meteo. Search uses `SEARXNG_URL`, defaulting to localhost port 8080 |

Only load weights from a source you trust. These custom models and datasets are absent from this release. The desktop preview is enabled by default. On a headless Pi, set `SHOW_GUI_WINDOW` to `False` in your deployment copy.

### Optional MQTT

Leave both files absent for a local bench session. [Private broker example](config/private_mqtt.example.json) uses TLS with a namespace. [ThingSpeak example](config/mqtt_secrets.example.json) matches the legacy bridge. Copy only the file you need to `~/smart_home_ai/`, remove `.example` from its name, restrict access to the local account and fill in your own settings. For a private broker, set `enabled` to `true` after configuration.

The ThingSpeak loader also accepts `TS_MQTT_BROKER`, `TS_MQTT_PORT`, `TS_TELE_CHANNEL`, `TS_CMD_CHANNEL`, `TS_MQTT_CLIENT_ID`, `TS_MQTT_USERNAME` and `TS_MQTT_PASSWORD`. Nonempty JSON values take precedence. The legacy bridge defaults to plaintext MQTT on 1883. Leave it disabled on untrusted networks. Changing the port alone does not enable TLS.

## Run and test

```bash
SMARTHOME_START_MODE=manual python raspberry-pi/server.py
```

Manual mode avoids starting a voice session, though the server still attempts to warm up AI workers in the background. Without the environment override, the coordinator selects AI mode. The initial console banner can show “manual” regardless of the selected mode. Check the startup command and node state.

1. On an isolated link, check that the gateway connects and that a valid node state arrives. A TCP connection alone is insufficient.
2. Compare two state frames with different `sample_seq` values. Track `sensor_valid` and the raw and debounced radar fields.
3. Send a low-brightness request from a configured client and compare request ID, reported PWM and the measured output.
4. For AI tests, provision the models first and type `ai` in the server console to switch modes. Type `manual` to switch back. Then run the [bench checks](../tests/README.md).

Transcripts and diagnostics can appear under `raspberry-pi/logs/`. Snapshots and speech caches can persist in `~/received_images/` and `~/smart_home_ai/tts_cache/`. Keep these private. Online speech, weather, search and broker services can transmit data outside the Pi.
