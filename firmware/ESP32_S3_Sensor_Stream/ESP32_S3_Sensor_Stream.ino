#include <Arduino.h>
#include <SPI.h>
#include <DHT.h>
#include <driver/i2s.h>
#include <Adafruit_GFX.h>
#include <Adafruit_ST7789.h>
#include <IRremoteESP8266.h>
#include <ir_Panasonic.h>
#include <ArduinoJson.h>
#include <time.h>
#include "esp_system.h"
#include "src/gui/gui_bridge.h"

#define ST77XX_DARKGREY      0x7BEF
#define ST77XX_DARKGREEN     0x03E0
#define ST77XX_ORANGE        0xFD20

// =====================================================
// 1. SƠ ĐỒ CHÂN PHẦN CỨNG MCU 2 (ESP32-S3)
// =====================================================
// Micro I2S (INMP441)
#define I2S_MIC_WS_IO        4
#define I2S_MIC_SCK_IO       5
#define I2S_MIC_SD_IO        6
#define I2S_MIC_PORT         I2S_NUM_0

// Loa I2S (MAX98357A)
#define I2S_SPK_DIN_IO       7
#define I2S_SPK_BCLK_IO      15
#define I2S_SPK_LRC_IO       16
#define I2S_SPK_PORT         I2S_NUM_1

// Màn hình TFT SPI (ST7789 240x320)
#define TFT_CS               38
#define TFT_RST              2
#define TFT_DC               1
#define TFT_MOSI             41
#define TFT_SCLK             42
#define TFT_BL               17

// Cảm biến nhiệt ẩm DHT11
#define DHTPIN               8
#define DHTTYPE              DHT11

// RD-04: chỉ đọc OUT, không phát xung TRIG và không suy ra khoảng cách.
#define RADAR_OUT_PIN        14
#define RADAR_ACTIVE_LEVEL   HIGH
// Ai-Thinker Rd-04 V1.1.1: khoảng 15 giây phân tích nhiễu khi cấp nguồn.
#define RADAR_STARTUP_MS     15000UL
#define RADAR_ON_DEBOUNCE_MS 200UL
#define RADAR_OFF_DEBOUNCE_MS 1200UL

// Hồng ngoại máy lạnh Panasonic
#define IR_SEND_PIN          3

// Điều chế xung PWM (Đèn & Quạt)
#define PIN_PWM_LIGHT        18
#define PIN_PWM_FAN          21

// Giao tiếp UART1 sang MCU 1 (ESP32-S3-CAM)
#define UART1_TX_PIN         43
#define UART1_RX_PIN         44

// =====================================================
// 2. THÔNG SỐ CẤU HÌNH & BỘ ĐỆM ÂM THANH / VAD
// =====================================================
#define SAMPLE_RATE          16000
#define BUFFER_SIZE          256
#define PWM_FREQ             5000
#define PWM_RESOLUTION       8

#define VAD_SPEECH_THRESHOLD 600
#define VAD_SILENCE_THRESH   420
#define PREROLL_BYTES        16000

SPIClass tftSPI(FSPI);
Adafruit_ST7789 tft = Adafruit_ST7789(&tftSPI, TFT_CS, TFT_DC, TFT_RST);
DHT dht(DHTPIN, DHTTYPE);
HardwareSerial NodeSerial(1);
IRPanasonicAc ac(IR_SEND_PIN);

float currentTemp       = 28.0;
float currentHum        = 60.0;
int currentSoundVol     = 0;

uint8_t fanSpeed        = 0;
uint8_t lightBrightness = 0;
bool acPower            = false;
uint8_t acTemp          = 25;

String systemMode       = "MANUAL";
String currentEmotion   = "CHUA QUET";
String uiStatus         = "[MANUAL] DIEU KHIEN QUA APP";

bool isBusyAudio        = false;
bool personInZone       = false;
bool radarRaw = false;
bool radarPublishPending = false;
unsigned long radarChangedMs = 0;

uint8_t* globalAudioBuf = nullptr;
size_t maxAudioBufSize  = 0;
uint8_t* preRollBuf     = nullptr;

char uartLine[512];
int uartPos = 0;
uint32_t sampleSequence = 0;
bool sensorValid = false;
bool piLinked = false;
String displayStage = "OPENING";
bool guiMicOpen = false;
bool guiSpeaking = false;
bool guiCommandCapture = false;
time_t clockEpoch = 0;
uint32_t clockMillis = 0;

void drawClock() { updateTFT(); }


void initI2SMic() {
  i2s_config_t cfg = {
    .mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX),
    .sample_rate = SAMPLE_RATE,
    .bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT,
    .channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT,
    .communication_format = i2s_comm_format_t(I2S_COMM_FORMAT_STAND_I2S),
    .intr_alloc_flags = ESP_INTR_FLAG_LEVEL1,
    .dma_buf_count = 6,
    .dma_buf_len = BUFFER_SIZE,
    .use_apll = false,
    .tx_desc_auto_clear = false,
    .fixed_mclk = 0
  };
  i2s_pin_config_t pin = {
    .bck_io_num = I2S_MIC_SCK_IO,
    .ws_io_num = I2S_MIC_WS_IO,
    .data_out_num = I2S_PIN_NO_CHANGE,
    .data_in_num = I2S_MIC_SD_IO
  };
  i2s_driver_install(I2S_MIC_PORT, &cfg, 0, NULL);
  i2s_set_pin(I2S_MIC_PORT, &pin);
  i2s_zero_dma_buffer(I2S_MIC_PORT);
}

void initI2SSpeaker() {
  i2s_config_t cfg = {
    .mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX),
    .sample_rate = SAMPLE_RATE,
    .bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT,
    .channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT,
    .communication_format = i2s_comm_format_t(I2S_COMM_FORMAT_STAND_I2S),
    .intr_alloc_flags = ESP_INTR_FLAG_LEVEL1,
    .dma_buf_count = 6,
    .dma_buf_len = BUFFER_SIZE,
    .use_apll = false,
    .tx_desc_auto_clear = true,
    .fixed_mclk = 0
  };
  i2s_pin_config_t pin = {
    .bck_io_num = I2S_SPK_BCLK_IO,
    .ws_io_num = I2S_SPK_LRC_IO,
    .data_out_num = I2S_SPK_DIN_IO,
    .data_in_num = I2S_PIN_NO_CHANGE
  };
  i2s_driver_install(I2S_SPK_PORT, &cfg, 0, NULL);
  i2s_set_pin(I2S_SPK_PORT, &pin);
  i2s_zero_dma_buffer(I2S_SPK_PORT);
}

void playBeep(float freqHz, int durationMs) {
  int totalSamples = (SAMPLE_RATE * durationMs) / 1000;
  int16_t buffer[BUFFER_SIZE * 2];
  size_t bytesWritten;
  int idx = 0;
  while (idx < totalSamples) {
    int n = min(BUFFER_SIZE, totalSamples - idx);
    for (int i = 0; i < n; i++) {
      int16_t val = (int16_t)(sin((2.0 * PI * freqHz * (idx + i)) / SAMPLE_RATE) * 7000.0);
      buffer[i * 2]     = val;
      buffer[i * 2 + 1] = val;
    }
    bytesWritten = 0;
    if (i2s_write(I2S_SPK_PORT, buffer, n * 4, &bytesWritten,
                  pdMS_TO_TICKS(250)) != ESP_OK || bytesWritten != (size_t)n * 4) {
      Serial.println("[I2S] Beep write timeout");
      break;
    }
    idx += n;
  }
  i2s_zero_dma_buffer(I2S_SPK_PORT);
}

void updateRadar(bool publish) {
  unsigned long now = millis();
  bool raw = digitalRead(RADAR_OUT_PIN) == RADAR_ACTIVE_LEVEL;
  if (raw != radarRaw) {
    radarRaw = raw;
    radarChangedMs = now;
  }
  unsigned long stableMs = raw ? RADAR_ON_DEBOUNCE_MS : RADAR_OFF_DEBOUNCE_MS;
  if (now >= RADAR_STARTUP_MS && raw != personInZone && now - radarChangedMs >= stableMs) {
    personInZone = raw;
    radarPublishPending = true;
    updateTFT();
  }
  // Never insert a text tag inside a length-framed PCM transmission.
  if (publish && radarPublishPending) {
    radarPublishPending = false;
    sendCurrentState("STATE", "radar");
    if (personInZone) {
      NodeSerial.print("[PERSON_NEAR]\n");
      NodeSerial.flush();
    }
  }
}

void readAllSensors() {
  updateRadar(false);
  static unsigned long lastRead = 0;
  if (sampleSequence && millis() - lastRead < 3500UL) return;
  lastRead = millis();
  float t = dht.readTemperature();
  float h = dht.readHumidity();
  if (!isnan(t) && t > -10.0 && t < 60.0) currentTemp = t;
  if (!isnan(h) && h >= 0.0 && h <= 100.0) currentHum = h;
  sensorValid = !isnan(t) && !isnan(h) &&
                t > -10 && t < 60 && h >= 0 && h <= 100;
  ++sampleSequence;
}

void initTFTDisplay() {
  pinMode(TFT_BL, OUTPUT);
  digitalWrite(TFT_BL, HIGH);
  tftSPI.begin(TFT_SCLK, -1, TFT_MOSI, TFT_CS);
  tft.init(240, 320);
  tft.setRotation(3);  // Rotate 180 degrees for the printed enclosure.
  tft.invertDisplay(false);  // This panel previously showed RGBW as CMYK (inverted).
  tft.fillScreen(ST77XX_BLACK);
  if (!guiBegin(&tft)) Serial.println("[GUI] Startup failed; UART/audio remain available");
}

void updateTFT() {
  GuiSnapshot v = {};
  v.temperature = currentTemp; v.humidity = currentHum;
  v.sensorValid = sensorValid; v.linked = piLinked;
  v.light = lightBrightness; v.fan = fanSpeed;
  v.acOn = acPower; v.acTemperature = acTemp;
  v.person = personInZone; v.radarReady = millis() >= RADAR_STARTUP_MS;
  v.micOpen = guiMicOpen; v.speaking = guiSpeaking; v.commandCapture = guiCommandCapture;
  v.epoch = clockEpoch; v.clockBase = clockMillis;
  snprintf(v.mode, sizeof(v.mode), "%s", systemMode.c_str());
  snprintf(v.stage, sizeof(v.stage), "%s", displayStage.c_str());
  snprintf(v.status, sizeof(v.status), "%s", uiStatus.c_str());
  guiPublish(v);
}

void recordAndSend(int seconds) {
  if (globalAudioBuf == nullptr) {
    NodeSerial.print("[VAD_TIMEOUT]\n");
    return;
  }
  isBusyAudio = true;
  systemMode = "AI";
  guiCommandCapture = true; guiMicOpen = true; displayStage = "CAPTURING";
  uiStatus = "[MIC MO] DANG NGHE CAU LENH";
  updateTFT();
  NodeSerial.print("[ACK_REC]\n");
  NodeSerial.flush();
  int targetBytes = min(SAMPLE_RATE * 2 * seconds, (int)maxAudioBufSize);
  targetBytes -= targetBytes % 2;
  int recorded = 0;
  int32_t rawSamples[BUFFER_SIZE * 2];
  int16_t mono16[BUFFER_SIZE];
  size_t bytesRead = 0;
  unsigned long started = millis();
  i2s_zero_dma_buffer(I2S_MIC_PORT);
  while (recorded < targetBytes && millis() - started < (unsigned long)(seconds + 2) * 1000UL) {
    updateRadar(false);
    if (i2s_read(I2S_MIC_PORT, rawSamples, sizeof(rawSamples), &bytesRead, pdMS_TO_TICKS(100)) != ESP_OK || bytesRead == 0) continue;
    int monoCount = bytesRead / (2 * sizeof(int32_t));
    for (int i = 0; i < monoCount; ++i) {
      int32_t sample = rawSamples[i * 2] >> 14;
      mono16[i] = (int16_t)constrain(sample, -32768, 32767);
    }
    int count = min(monoCount * (int)sizeof(int16_t), targetBytes - recorded);
    memcpy(globalAudioBuf + recorded, mono16, count);
    recorded += count;
  }
  guiMicOpen = false; displayStage = "PROCESSING";
  uiStatus = "[AI BUSY] DANG PHAN TICH GIONG NOI";
  updateTFT();
  if (recorded > 0) {
    NodeSerial.printf("[VOICE:%d]\n", recorded);
    NodeSerial.write(globalAudioBuf, recorded);
  } else {
    NodeSerial.print("[VAD_TIMEOUT]\n");
  }
  NodeSerial.flush();
  isBusyAudio = false;
  guiMicOpen = false; displayStage = "PROCESSING";
  uiStatus = "[AI BUSY] DANG PHAN TICH GIONG NOI";
  updateTFT();
}

void listenWithSmartVAD(int waitTimeoutSec) {
  if (globalAudioBuf == nullptr || preRollBuf == nullptr) {
    recordAndSend(4);
    return;
  }

  isBusyAudio = true;
  systemMode = "AI";
  NodeSerial.print("[ACK_VAD]\n");
  NodeSerial.flush();

  guiCommandCapture = (displayStage == "WAIT_COMMAND" || displayStage == "LISTEN");
  guiMicOpen = true;
  displayStage = "CAPTURING";
  uiStatus = "[AI SAN SANG] GOI 'E TRO LY' DE RA LENH";
  updateTFT();

  i2s_zero_dma_buffer(I2S_MIC_PORT);

  int preRollWritePos = 0;
  bool preRollFull = false;
  int activeSpeechChunks = 0;
  bool triggered = false;

  int32_t rawSamples[BUFFER_SIZE * 2];
  int16_t mono16[BUFFER_SIZE];
  size_t bytesRead;

  unsigned long startWait = millis();
  unsigned long timeoutMs = (unsigned long)waitTimeoutSec * 1000UL;

  while ((millis() - startWait) < timeoutMs) {
    updateRadar(true);
    static unsigned long lastWaitHeartbeat = 0;
    if (millis() - lastWaitHeartbeat >= 3500UL) {
      lastWaitHeartbeat = millis();
      sendCurrentState("STATE", "vad_wait");
      drawClock();
    }
    if (NodeSerial.available() > 0) {
      NodeSerial.print("[VAD_TIMEOUT]\n");
      NodeSerial.flush();
      isBusyAudio = false; guiMicOpen = false; displayStage = "OPENING"; updateTFT();
      return;
    }

    if (i2s_read(I2S_MIC_PORT, rawSamples, sizeof(rawSamples), &bytesRead, 40 / portTICK_PERIOD_MS) == ESP_OK && bytesRead > 0) {
      int samples = bytesRead / sizeof(int32_t);
      int monoCount = samples / 2;
      int32_t chunkPeak = 0;

      for (int i = 0; i < monoCount; i++) {
        int32_t val32 = rawSamples[i * 2] >> 14;
        if (val32 > 32767) val32 = 32767;
        if (val32 < -32768) val32 = -32768;
        mono16[i] = (int16_t)val32;
        int32_t absVal = abs((int32_t)mono16[i]);
        if (absVal > chunkPeak) chunkPeak = absVal;
      }

      int chunkBytes = monoCount * sizeof(int16_t);
      for (int b = 0; b < chunkBytes; b++) {
        preRollBuf[preRollWritePos] = ((uint8_t*)mono16)[b];
        preRollWritePos++;
        if (preRollWritePos >= PREROLL_BYTES) {
          preRollWritePos = 0;
          preRollFull = true;
        }
      }

      if (chunkPeak >= VAD_SPEECH_THRESHOLD) {
        activeSpeechChunks++;
        if (activeSpeechChunks >= 2) {
          triggered = true;
          break;
        }
      } else {
        activeSpeechChunks = 0;
      }
    }
  }

  if (!triggered) {
    NodeSerial.print("[VAD_TIMEOUT]\n");
    NodeSerial.flush();
    isBusyAudio = false; guiMicOpen = false; displayStage = "OPENING"; updateTFT();
    return;
  }

  displayStage = "CAPTURING";
  uiStatus = "[MIC MO] DANG NGHE CAU LENH CUA BAN...";
  updateTFT();

  int recordedBytes = 0;
  if (preRollFull) {
    int tailLen = PREROLL_BYTES - preRollWritePos;
    memcpy(globalAudioBuf, preRollBuf + preRollWritePos, tailLen);
    memcpy(globalAudioBuf + tailLen, preRollBuf, preRollWritePos);
    recordedBytes = PREROLL_BYTES;
  } else {
    memcpy(globalAudioBuf, preRollBuf, preRollWritePos);
    recordedBytes = preRollWritePos;
  }

  int maxRecordBytes = min((int)(SAMPLE_RATE * 2 * 4), (int)maxAudioBufSize);
  unsigned long lastVoiceMs = millis();
  unsigned long speechStartMs = millis();

  while (recordedBytes < maxRecordBytes) {
    updateRadar(false);
    if (millis() - speechStartMs > 4500) break;
    if (i2s_read(I2S_MIC_PORT, rawSamples, sizeof(rawSamples), &bytesRead, pdMS_TO_TICKS(100)) == ESP_OK && bytesRead > 0) {
      int samples = bytesRead / sizeof(int32_t);
      int monoCount = samples / 2;
      int32_t chunkPeak = 0;

      for (int i = 0; i < monoCount; i++) {
        int32_t val32 = rawSamples[i * 2] >> 14;
        if (val32 > 32767) val32 = 32767;
        if (val32 < -32768) val32 = -32768;
        mono16[i] = (int16_t)val32;
        int32_t absVal = abs((int32_t)mono16[i]);
        if (absVal > chunkPeak) chunkPeak = absVal;
      }

      int chunkBytes = monoCount * sizeof(int16_t);
      int toCopy = min(chunkBytes, maxRecordBytes - recordedBytes);
      memcpy(globalAudioBuf + recordedBytes, mono16, toCopy);
      recordedBytes += toCopy;

      if (chunkPeak >= VAD_SILENCE_THRESH) {
        lastVoiceMs = millis();
      }

      if ((millis() - speechStartMs > 650) && (millis() - lastVoiceMs > 900)) {
        break;
      }
    }
  }

  guiMicOpen = false; displayStage = "PROCESSING";
  uiStatus = "[AI BUSY] DANG XU LY CAU LENH...";
  updateTFT();
  char hdr[32];
  int hdrLen = snprintf(hdr, sizeof(hdr), "[VOICE:%d]\n", recordedBytes);
  NodeSerial.write((uint8_t*)hdr, hdrLen);

  int sent = 0;
  while (sent < recordedBytes) {
    int toWrite = min(2048, recordedBytes - sent);
    NodeSerial.write(globalAudioBuf + sent, toWrite);
    sent += toWrite;
  }
  NodeSerial.flush();

  isBusyAudio = false;
  guiMicOpen = false; displayStage = "PROCESSING";
  uiStatus = "[AI BUSY] DANG XU LY CAU LENH...";
  updateTFT();
}

void playIncomingAudioFromRAM(int totalBytes) {
  // Existing AUDIO framing; only receivers advertising audio_stream=1 accept 8s.
  if (totalBytes <= 0 || totalBytes > 256000 || (totalBytes % 2) || !globalAudioBuf || maxAudioBufSize < 65536) {
    NodeSerial.print("[AUDIO_ERR]\n"); return;
  }
  isBusyAudio = true; guiMicOpen = false; guiSpeaking = true; displayStage = "SPEAKING"; updateTFT();
  const size_t capacity = 65536;
  size_t readPos=0, writePos=0, buffered=0;
  int received=0, played=0;
  bool started=false, failed=false;
  unsigned long lastRx=millis(), began=millis();
  NodeSerial.print("[READY_AUDIO]\n"); NodeSerial.flush();
  i2s_zero_dma_buffer(I2S_SPK_PORT);
  int16_t stereo[BUFFER_SIZE*2];
  while(played < totalBytes) {
    int available = NodeSerial.available();
    if(available > 0 && received < totalBytes && buffered < capacity) {
      size_t count = min((size_t)available, min(capacity-buffered, capacity-writePos));
      count = min(count,(size_t)(totalBytes-received));
      int n=NodeSerial.readBytes((char*)globalAudioBuf+writePos,count);
      if(n>0) {writePos=(writePos+n)%capacity;buffered+=n;received+=n;lastRx=millis();}
    }
    if(!started && (buffered >= 8192 || received==totalBytes)) started=true;
    if(started && buffered >= 2) {
      size_t bytes=min((size_t)BUFFER_SIZE*2,buffered); bytes-=bytes%2;
      int samples=bytes/2;
      for(int i=0;i<samples;i++) {
        uint16_t lo=globalAudioBuf[readPos];readPos=(readPos+1)%capacity;
        uint16_t hi=globalAudioBuf[readPos];readPos=(readPos+1)%capacity;
        int16_t sample=(int16_t)(lo|(hi<<8));sample=(int16_t)((sample*85)/100);
        stereo[i*2]=sample;stereo[i*2+1]=sample;
      }
      size_t written=0;
      if(i2s_write(I2S_SPK_PORT,stereo,samples*4,&written,pdMS_TO_TICKS(250))!=ESP_OK || written!=(size_t)samples*4) {failed=true;break;}
      buffered-=bytes;played+=bytes;
    } else {
      if(received<totalBytes && millis()-lastRx>3000UL) {failed=true;break;}
      delay(1);
    }
    if(millis()-began>15000UL) {failed=true;break;}
    updateRadar(false);
  }
  // On failure consume only the remaining PCM frame before returning to text parsing.
  if(failed) {
    while(received<totalBytes && millis()-lastRx<3000UL && millis()-began<15000UL) {
      int available=NodeSerial.available();
      if(available>0) {int count=min(available,totalBytes-received);while(count--){NodeSerial.read();received++;}lastRx=millis();}
      else delay(1);
    }
  }
  // Wait beyond the six DMA blocks before clearing the I2S queue (no lost tail).
  if(!failed) delay(120);
  i2s_zero_dma_buffer(I2S_SPK_PORT);
  isBusyAudio=false;guiSpeaking=false;displayStage=failed?"ERROR":"OPENING";
  NodeSerial.print(failed?"[AUDIO_ERR]\n":"[PLAY_DONE]\n");NodeSerial.flush();
  updateTFT();
}

void sendCurrentState(const char* prefixTag, const char* reqId) {
  char buf[384];
  snprintf(buf, sizeof(buf),
    "[%s:{\"req_id\":\"%s\",\"status\":\"OK\",\"audio_stream\":1,\"sample_seq\":%lu,\"sensor_valid\":%d,\"temp\":%.1f,\"hum\":%.1f,\"radar\":%d,\"radar_raw\":%d,\"fan\":%d,\"light\":%d,\"ac_power\":%d,\"ac_temp\":%d,\"mode\":\"%s\"}]\n",
    prefixTag, reqId, (unsigned long)sampleSequence, sensorValid ? 1 : 0, currentTemp, currentHum, personInZone ? 1 : 0, radarRaw ? 1 : 0, fanSpeed, lightBrightness, acPower ? 1 : 0, acTemp, systemMode.c_str());
  NodeSerial.print(buf);
  NodeSerial.flush();
}

void setAirConditionerSafe(bool turnOn, uint8_t targetTemp) {
  acPower = turnOn;
  acTemp  = targetTemp;

  i2s_stop(I2S_MIC_PORT);
  i2s_stop(I2S_SPK_PORT);
  delay(10);

  if (turnOn) {
    ac.on();
    ac.setMode(kPanasonicAcCool);
    ac.setTemp(targetTemp);
    ac.setFan(kPanasonicAcFanAuto);
  } else {
    ac.off();
  }
  ac.send();

  delay(15);
  i2s_start(I2S_SPK_PORT);
  i2s_start(I2S_MIC_PORT);
}

String completedReqIds[8];
uint8_t completedReqIndex = 0;

void commandError(const char* reqId) {
  StaticJsonDocument<128> response;
  response["req_id"] = reqId;
  response["status"] = "ERROR";
  NodeSerial.print("[ACK:");
  serializeJson(response, NodeSerial);
  NodeSerial.print("]\n");
  NodeSerial.flush();
}

void executeCommand(String jsonStr) {
  StaticJsonDocument<384> doc;
  if (deserializeJson(doc, jsonStr) != DeserializationError::Ok) {
    commandError("none");
    return;
  }
  const char* reqId = doc["req_id"] | "";
  if (!strlen(reqId) || strlen(reqId) > 24) { commandError("none"); return; }
  for (uint8_t i = 0; i < 8; ++i) {
    if (completedReqIds[i] == reqId) { sendCurrentState("ACK", reqId); return; }
  }

  const char* pwmKeys[] = {"fan", "light"};
  for (const char* key : pwmKeys) {
    if (doc.containsKey(key) && (!doc[key].is<int>() || doc[key].as<int>() < 0 || doc[key].as<int>() > 255)) {
      commandError(reqId); return;
    }
  }
  if (doc.containsKey("mode")) {
    String mode = doc["mode"].as<String>();
    if (mode != "AI" && mode != "MANUAL") { commandError(reqId); return; }
  }
  if (doc.containsKey("ac")) {
    if (!doc["ac"].is<JsonObject>() || !doc["ac"]["power"].is<int>() || !doc["ac"]["temp"].is<int>()) {
      commandError(reqId); return;
    }
    int power = doc["ac"]["power"].as<int>(), temp = doc["ac"]["temp"].as<int>();
    if (power < 0 || power > 1 || temp < 16 || temp > 30) { commandError(reqId); return; }
  }
  if (doc.containsKey("mode")) systemMode = doc["mode"].as<String>();
  if (doc.containsKey("fan")) {
    fanSpeed = doc["fan"].as<int>();
    ledcWrite(PIN_PWM_FAN, fanSpeed);
  }
  if (doc.containsKey("light")) {
    lightBrightness = doc["light"].as<int>();
    ledcWrite(PIN_PWM_LIGHT, lightBrightness);
  }
  if (doc.containsKey("ac")) {
    acPower = doc["ac"]["power"].as<int>() == 1;
    acTemp = doc["ac"]["temp"].as<int>();
    setAirConditionerSafe(acPower, acTemp);
  }
  if (doc.containsKey("emotion")) currentEmotion = doc["emotion"].as<String>();
  if (doc.containsKey("ui_state")) uiStatus = doc["ui_state"].as<String>();
  else if (systemMode == "MANUAL") uiStatus = "NHAN LENH TU APP";
  completedReqIds[completedReqIndex] = reqId;
  completedReqIndex = (completedReqIndex + 1) % 8;

  sendCurrentState("ACK", reqId);
  updateTFT();
}

void handleUartCommand(char* line) {
  char* p = nullptr;
  if (strncmp(line, "[CLOCK:", 7) == 0) {
    clockEpoch = (time_t)strtoull(line + 7, nullptr, 10);
    clockMillis = millis();
    piLinked = true;
    drawClock();
    return;
  }
  if (strncmp(line, "[LINK:", 6) == 0) {
    piLinked = atoi(line + 6) == 1;
    updateTFT();
    return;
  }
  if (strncmp(line, "[UI:", 4) == 0) {
    char* end = strchr(line + 4, ']');
    if (end) *end = '\0';
    displayStage = String(line + 4);
    uiStatus = "";
    updateTFT();
    return;
  }
  if ((p = strstr(line, "[CMD:")) != nullptr) {
    char* endBracket = strrchr(p, ']');
    if (endBracket) *endBracket = '\0';
    executeCommand(String(p + 5));
  } else if (strstr(line, "[GET_STATE]") != nullptr) {
    readAllSensors();
    updateTFT();
    sendCurrentState("STATE", "sync");
  } else if (strstr(line, "[PING]") != nullptr) {
    sendCurrentState("STATE", "pong");
  } else if (strstr(line, "[CANCEL_LISTEN]") != nullptr) {
    NodeSerial.print("[VAD_TIMEOUT]\n");
    NodeSerial.flush();
  } else if ((p = strstr(line, "[RECORD:")) != nullptr) {
    int sec = atoi(p + 8);
    if (sec <= 0 || sec > 8) sec = 4;
    recordAndSend(sec);
  } else if ((p = strstr(line, "[LISTEN_VAD:")) != nullptr) {
    int winSec = atoi(p + 12);
    if (winSec <= 0 || winSec > 15) winSec = 6;
    listenWithSmartVAD(winSec);
  } else if ((p = strstr(line, "[AUDIO:")) != nullptr) {
    int len = atoi(p + 7);
    playIncomingAudioFromRAM(len);
  }
}

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.printf("[BOOT] reset_reason=%d PSRAM_found=%u PSRAM_size=%u PSRAM_free=%u internal_free=%u\n",
      (int)esp_reset_reason(), psramFound()?1:0, (unsigned)ESP.getPsramSize(),
      (unsigned)ESP.getFreePsram(), (unsigned)ESP.getFreeHeap());
  if (!psramFound()) {
    Serial.println("[BOOT WARNING] N16R8: select OPI PSRAM, rebuild and upload. Audio will otherwise use the smaller RAM buffer.");
  }

  NodeSerial.setRxBufferSize(32768);
  NodeSerial.begin(2000000, SERIAL_8N1, UART1_RX_PIN, UART1_TX_PIN);
  NodeSerial.setTimeout(100);

  if (psramFound()) {
    maxAudioBufSize = 240000;
    globalAudioBuf = (uint8_t*)ps_malloc(maxAudioBufSize);
    preRollBuf     = (uint8_t*)ps_malloc(PREROLL_BYTES);
  }
  if (globalAudioBuf == nullptr) {
    maxAudioBufSize = 96000;
    globalAudioBuf = (uint8_t*)malloc(maxAudioBufSize);
  }
  if (preRollBuf == nullptr) {
    preRollBuf = (uint8_t*)malloc(PREROLL_BYTES);
  }

  pinMode(RADAR_OUT_PIN, INPUT);

  ledcAttach(PIN_PWM_LIGHT, PWM_FREQ, PWM_RESOLUTION);
  ledcAttach(PIN_PWM_FAN, PWM_FREQ, PWM_RESOLUTION);
  ledcWrite(PIN_PWM_LIGHT, 0);
  ledcWrite(PIN_PWM_FAN, 0);

  dht.begin();
  ac.begin();
  initI2SSpeaker();
  initI2SMic();
  initTFTDisplay();

  readAllSensors();
  updateTFT();
  playBeep(1000.0, 120);

  sendCurrentState("STATE", "boot");
}

void loop() {
  static bool droppingLine = false;
  static unsigned long lastCommandByte = 0;
  if ((uartPos > 0 || droppingLine) &&
      millis() - lastCommandByte > 1000UL) {
    uartPos = 0;
    droppingLine = false;
    Serial.println("[UART] Discarded incomplete command");
  }
  while (NodeSerial.available()) {
    char c = NodeSerial.read();
    lastCommandByte = millis();
    if (c == '\n' || c == '\r') {
      if (!droppingLine && uartPos > 0) {
        uartLine[uartPos] = '\0';
        uartPos = 0;
        // Audio handlers can block; reset the line before processing queued UART.
        handleUartCommand(uartLine);
      }
      uartPos = 0;
      droppingLine = false;
    } else if (!droppingLine && c >= 32 && c <= 126) {
      if (uartPos < (int)sizeof(uartLine) - 1) {
        uartLine[uartPos++] = c;
      } else {
        uartPos = 0;
        droppingLine = true;
      }
    }
  }
  updateRadar(true);
  static unsigned long lastClockPaint = 0;
  if (millis() - lastClockPaint > 1000UL) {
    lastClockPaint = millis();
    drawClock();
  }

  static unsigned long lastLocalUpdate = 0;
  if (!isBusyAudio && (millis() - lastLocalUpdate > 3500)) {
    lastLocalUpdate = millis();
    readAllSensors();
    updateTFT();
    sendCurrentState("STATE", "heartbeat");

  }
}
