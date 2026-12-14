# V1 architecture and audio processing

[Project](../../README.md) · [Pin map](../../hardware/README.md) · [Framing](../protocol.md) · [Proposed design](../report/README.md)

[![V1 data paths — open the demonstration](system.png)](https://www.youtube.com/watch?v=d6SU66fm2kI)

## Where processing runs

```mermaid
flowchart TB
  mic["INMP441"] -->|I2S| room["ESP32-S3 room node"]
  sensors["DHT11 and RD-04"] --> room
  room -->|PWM and IR| devices["Lamp, fan and AC transmitter"]
  room -->|SPI and I2S| outputs["TFT and speaker"]
  room <-->|UART1| gw["ESP32-S3 gateway"]
  cam["Parallel camera"] --> gw
  gw <-->|SPI| eth["W5500"]
  eth <-->|TCP 5000| pi["Pi 5 coordinator"]
  eth -->|HTTP 8000 JPEG| pi
  pi <-->|Local inference| ai["Whisper, YOLO and Qwen"]
  pi <-->|Optional MQTT| broker["Broker and app interface"]
```

The node has separate I²S ports for microphone input and playback. Its LVGL task updates the display while the sketch handles serial traffic. The gateway consumes snapshot commands locally. The Pi keeps separate queues and events for state, recorded audio, playback and camera responses.

## From microphone to command

| Stage | What the code does | Interpretation |
| --- | --- | --- |
| Capture | Read stereo 32-bit slots, take the first sample of each pair, shift right by 14, clip to signed 16-bit | Check microphone channel selection before tuning thresholds |
| Start | Require two consecutive blocks at or above a peak of 600 | A single isolated peak does not start recording |
| Pre-roll | Retain 16,000 bytes of recent samples in a circular buffer | 16,000 ÷ 32,000 bytes/s gives up to 0.5 s of audio |
| Stop | Refresh the voice timer at peak ≥ 420. Stop when elapsed time exceeds 650 ms and time since voice exceeds 900 ms | The VAD buffer is capped at four seconds including pre-roll, or less if memory is limited |
| Pi energy check | New wake request needs peak ≥ 3,357 and RMS ≥ 478. Follow-up uses 1,800 and 220 | The checks apply to the captured segment before transcription |
| Recognition | Try Tiny first. Small can recover a missed or uncertain command. Medium can reuse the original PCM | Wake-word requirements and follow-up state determine which paths are allowed |

The capture-level test and the worker checks run separately. In [speech_worker.py](../../raspberry-pi/speech_worker.py), Tiny and Small receive the wake thresholds even when the caller passes a follow-up through the lower initial gate. Medium uses the lower pair. The worker also trims around active samples with a margin of 3,200 samples on each side.

All amplitude thresholds use PCM sample counts. They are configuration values for this signal chain, not calibrated sound levels. The source comment attributes the wake thresholds to ten speech samples. Those recordings were not in the export.

```mermaid
flowchart TD
  A["PCM16 capture"] --> B{"Peak and RMS pass?"}
  B -->|No| R["Reject this capture"]
  B -->|Yes| C["Tiny transcription"]
  C --> D{"Accepted fast command?"}
  D -->|Yes| K["Validate command"]
  D -->|No| E{"Eligible background rejection?"}
  E -->|Confident noise| R
  E -->|Continue| F["Small fallback if enabled"]
  F --> G{"Wake and command policy"}
  G -->|Fast command| K
  G -->|Agreed wake only| H["Prompt for a command"]
  G -->|No permitted wake| R
  G -->|Unresolved request| I["Medium on the same PCM"]
  I --> J{"Transcript and wake valid?"}
  J -->|No| R
  J -->|Command| K
  J -->|Wake only| H
```

This simplified flow follows [ai_mode.py](../../raspberry-pi/ai_mode.py). A mode change can cancel processing. The optional acoustic check is eligible after a Tiny wake miss on a new turn. With missing weights or an inference error, the gate lets recognition continue.

## Feature extraction

Both feature paths use 16 kHz PCM, 400-sample Hann windows (25 ms), a 160-sample hop (10 ms), a 512-point FFT and 32 Mel bands spanning 80–7,600 Hz.

- [acoustic_gate.py](../../raspberry-pi/acoustic_gate.py) centers and scales the signal, then summarizes log-Mel bands, MFCCs and deltas. Spectral centroid, bandwidth, flatness, flux, zero crossings and energy statistics contribute to a 163-value vector. The tree-based path checks noise probability and distance from stored examples.
- [audio_frontend.py](../../raspberry-pi/audio_frontend.py) centers the waveform, normalizes log-Mel power and interpolates time to 128 positions. It clips values to ±6 and returns a float32 array of shape `(1, 32, 128)`. The ONNX path adds a batch dimension.
- [voice_ml.py](../../raspberry-pi/voice_ml.py) classifies text after transcription. Its JSON model is separate from the acoustic model.

## Data rate and timing

At 16 kHz and two bytes per sample, a mono stream produces 32,000 bytes/s. With 8N1 framing, that needs about 320,000 line bits/s before headers. At the configured 2,000,000 baud this is 16% of one direction's nominal capacity during real-time streaming. A four-second buffer holds 128,000 bytes and its ideal one-way serial transfer takes 0.64 s. These are calculated limits. Buffering, blocking capture, protocol overhead and inference add latency.

## Camera and speech output

An active scan requests individual snapshots while presence remains asserted, with a target window of 15 seconds and at most 15 requests. Inference uses a confidence threshold of 0.25. The scan ranks labels by vote count and breaks ties using summed confidence. Although the configuration declares `EMOTION_MIN_VOTES = 2`, the selection function accepts a nonempty score set without checking that setting. A single eligible frame can therefore determine the label. The reported score is the mean confidence for the winning label, not a measured accuracy.

The Pi can answer through Edge TTS and FFmpeg, with Piper as a fallback. The node receives length-framed mono audio and writes both speaker slots. The [bench plan](../../tests/README.md) separates digital checks from speaker, microphone and actuator measurements.
