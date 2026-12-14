#include <Arduino.h>
#include <SPI.h>
#include <Ethernet.h>
#include "esp_camera.h"

#if !defined(ARDUINO_USB_CDC_ON_BOOT) || !ARDUINO_USB_CDC_ON_BOOT
#error "Enable USB CDC On Boot to keep Serial debug off GPIO43/44."
#endif

#define W5500_CS   1
#define W5500_MOSI 41
#define W5500_SCK  42
#define W5500_MISO 47
#define W5500_RST  14

#define CAM_PIN_D0 11
#define CAM_PIN_D1 9
#define CAM_PIN_D2 8
#define CAM_PIN_D3 10
#define CAM_PIN_D4 12
#define CAM_PIN_D5 18
#define CAM_PIN_D6 17
#define CAM_PIN_D7 16

#define CAM_PIN_XCLK  15
#define CAM_PIN_PCLK  13
#define CAM_PIN_VSYNC 6
#define CAM_PIN_HREF  7
#define CAM_PIN_SIOD  4
#define CAM_PIN_SIOC  5

#define CAM_PIN_PWDN  -1
#define CAM_PIN_RESET -1

#define CAM_RX1_PIN 44
#define CAM_TX1_PIN 43

HardwareSerial NodeSerial(1);

byte mac[] = {0x02, 0x10, 0x51, 0x78, 0x14, 0x45};

IPAddress ESP_IP(192, 168, 10, 2);
IPAddress PI_IP(192, 168, 10, 1);
IPAddress SUBNET(255, 255, 255, 0);

EthernetClient tcpClient;
EthernetClient httpCamClient;

const uint16_t TCP_PORT = 5000;
const uint16_t HTTP_CAM_PORT = 8000;

bool cameraReady = false;
int snapCounter = 0;

static char downlinkLine[512];
static size_t downlinkLineLen = 0;
static bool downlinkDroppingLine = false;
static uint32_t downlinkPcmRemaining = 0;

static uint32_t toSensorBytes = 0;
static uint32_t fromSensorBytes = 0;

void usbLog(const char* text) {
  if (Serial && Serial.availableForWrite() > 0) {
    Serial.println(text);
  }
}

// Chi doc trang thai, khong reset hay khoi tao lai Ethernet.
void printEthernetDiagnostics() {
  if (!Serial) return;

  auto hardware = Ethernet.hardwareStatus();
  auto link = Ethernet.linkStatus();

  const char* hardwareName = "UNKNOWN";

  switch (hardware) {
    case EthernetNoHardware:
      hardwareName = "NO_HARDWARE";
      break;

    case EthernetW5100:
      hardwareName = "W5100";
      break;

    case EthernetW5200:
      hardwareName = "W5200";
      break;

    case EthernetW5500:
      hardwareName = "W5500";
      break;

    default:
      break;
  }

  const char* linkName = "UNKNOWN";

  if (link == LinkON) {
    linkName = "ON";
  } else if (link == LinkOFF) {
    linkName = "OFF";
  }

  Serial.printf(
    "[ETH DIAG] CHIP=%s LINK=%s RST_GPIO14=%d\n",
    hardwareName,
    linkName,
    digitalRead(W5500_RST)
  );

  Serial.print("[ETH DIAG] IP=");
  Serial.print(Ethernet.localIP());

  Serial.print(" MASK=");
  Serial.print(Ethernet.subnetMask());

  Serial.print(" GATEWAY=");
  Serial.println(Ethernet.gatewayIP());

  if (hardware == EthernetNoHardware) {
    Serial.println(
      "[ETH DIAG] Khong nhan duoc chip Ethernet qua SPI. "
      "Kiem tra RST, CS, SCK, MOSI, MISO va GND."
    );
  } else if (hardware != EthernetW5500) {
    Serial.println(
      "[ETH DIAG] Chip nhan duoc khong phai W5500."
    );
  } else if (link == LinkOFF) {
    Serial.println(
      "[ETH DIAG] Da nhan W5500 nhung LAN chua co link."
    );
  }
}

void resetW5500() {
  pinMode(W5500_RST, OUTPUT);

  digitalWrite(W5500_RST, LOW);
  delay(100);

  digitalWrite(W5500_RST, HIGH);
  delay(500);
}

bool startCamera() {
  camera_config_t config = {};

  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer = LEDC_TIMER_0;

  config.pin_d0 = CAM_PIN_D0;
  config.pin_d1 = CAM_PIN_D1;
  config.pin_d2 = CAM_PIN_D2;
  config.pin_d3 = CAM_PIN_D3;
  config.pin_d4 = CAM_PIN_D4;
  config.pin_d5 = CAM_PIN_D5;
  config.pin_d6 = CAM_PIN_D6;
  config.pin_d7 = CAM_PIN_D7;

  config.pin_xclk = CAM_PIN_XCLK;
  config.pin_pclk = CAM_PIN_PCLK;
  config.pin_vsync = CAM_PIN_VSYNC;
  config.pin_href = CAM_PIN_HREF;

  config.pin_sccb_sda = CAM_PIN_SIOD;
  config.pin_sccb_scl = CAM_PIN_SIOC;

  config.pin_pwdn = CAM_PIN_PWDN;
  config.pin_reset = CAM_PIN_RESET;

  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;
  config.frame_size = FRAMESIZE_VGA;
  config.jpeg_quality = 8;
  config.fb_count = 1;
  config.grab_mode = CAMERA_GRAB_WHEN_EMPTY;

  if (psramFound()) {
    config.frame_size = FRAMESIZE_XGA;
    config.fb_location = CAMERA_FB_IN_PSRAM;
  } else {
    config.fb_location = CAMERA_FB_IN_DRAM;
  }

  esp_err_t cameraError = esp_camera_init(&config);

  if (cameraError != ESP_OK) {
    Serial.printf(
      "[CAM] INIT FAILED: 0x%X\n",
      (unsigned)cameraError
    );
    return false;
  }

  sensor_t* sensor = esp_camera_sensor_get();

  if (sensor != nullptr && sensor->id.PID == OV3660_PID) {
    sensor->set_vflip(sensor, 1);
    sensor->set_brightness(sensor, 0);
    sensor->set_contrast(sensor, 1);
    sensor->set_sharpness(sensor, 1);
    sensor->set_whitebal(sensor, 1);
    sensor->set_exposure_ctrl(sensor, 1);

    const int denoiseResult =
      sensor->set_denoise ? sensor->set_denoise(sensor, 2) : -1;

    const int bpcResult = sensor->set_bpc(sensor, 1);
    const int wpcResult = sensor->set_wpc(sensor, 1);

    Serial.printf(
      "[CAM] OV3660 denoise=2 (%d), BPC=1 (%d), WPC=1 (%d)\n",
      denoiseResult,
      bpcResult,
      wpcResult
    );
  }

  return true;
}

void sendSnapError(const char* requestId) {
  if (tcpClient.connected()) {
    tcpClient.printf("[SNAP_ERR:%s]\n", requestId);
  }
}

void captureAndUploadToPi(const char* requestId) {
  if (!cameraReady) {
    sendSnapError(requestId);
    return;
  }

  camera_fb_t* frame = esp_camera_fb_get();

  if (!frame) {
    sendSnapError(requestId);
    return;
  }

  ++snapCounter;

  Serial.printf(
    "[CAM] JPEG %ux%u (%u bytes)\n",
    (unsigned)frame->width,
    (unsigned)frame->height,
    (unsigned)frame->len
  );

  bool uploadOK = false;
  httpCamClient.stop();

  if (httpCamClient.connect(PI_IP, HTTP_CAM_PORT)) {
    httpCamClient.println("POST /upload HTTP/1.1");
    httpCamClient.println("Host: 192.168.10.1:8000");
    httpCamClient.println("Content-Type: image/jpeg");

    httpCamClient.printf(
      "Content-Length: %u\r\n",
      (unsigned)frame->len
    );

    httpCamClient.printf(
      "X-Image-Number: %d\r\n",
      snapCounter
    );

    httpCamClient.printf(
      "X-Request-ID: %s\r\n",
      requestId
    );

    httpCamClient.println("Connection: close\r\n");

    size_t sent = 0;
    unsigned long started = millis();

    while (sent < frame->len && millis() - started < 5000) {
      size_t count = min((size_t)2048, frame->len - sent);

      size_t written = httpCamClient.write(
        frame->buf + sent,
        count
      );

      if (written == 0) {
        delay(1);
        continue;
      }

      sent += written;
    }

    unsigned long responseStarted = millis();

    while (
      (httpCamClient.connected() || httpCamClient.available()) &&
      millis() - responseStarted < 1500
    ) {
      if (httpCamClient.available()) {
        String line = httpCamClient.readStringUntil('\n');

        if (
          line.startsWith("HTTP/1.0 200 ") ||
          line.startsWith("HTTP/1.1 200 ")
        ) {
          uploadOK = sent == frame->len;
        }

        break;
      }

      delay(1);
    }

    httpCamClient.stop();
  }

  esp_camera_fb_return(frame);

  if (uploadOK) {
    usbLog("[CAM] UPLOAD OK");
  } else {
    usbLog("[CAM] UPLOAD FAILED");
    sendSnapError(requestId);
  }
}

void processPiDownlink(const uint8_t* data, size_t length) {
  size_t index = 0;

  while (index < length) {
    if (downlinkPcmRemaining > 0) {
      size_t count = min(
        (size_t)downlinkPcmRemaining,
        length - index
      );

      size_t written = NodeSerial.write(
        data + index,
        count
      );

      if (written == 0) {
        tcpClient.stop();
        return;
      }

      index += written;
      toSensorBytes += written;
      downlinkPcmRemaining -= written;
      continue;
    }

    uint8_t c = data[index++];

    if (c == '\r') continue;

    if (c != '\n') {
      if (downlinkLineLen < sizeof(downlinkLine) - 1) {
        downlinkLine[downlinkLineLen++] = (char)c;
      } else {
        downlinkDroppingLine = true;
      }

      continue;
    }

    if (downlinkDroppingLine) {
      downlinkDroppingLine = false;
      downlinkLineLen = 0;
      continue;
    }

    downlinkLine[downlinkLineLen] = '\0';

    if (
      strncmp(downlinkLine, "[SNAP:", 6) == 0 &&
      downlinkLineLen == 19 &&
      downlinkLine[18] == ']'
    ) {
      char requestId[13];

      memcpy(requestId, downlinkLine + 6, 12);
      requestId[12] = '\0';

      bool valid = true;

      for (int i = 0; i < 12; ++i) {
        char value = requestId[i];

        if (
          !(
            (value >= '0' && value <= '9') ||
            (value >= 'a' && value <= 'f')
          )
        ) {
          valid = false;
          break;
        }
      }

      if (valid) {
        captureAndUploadToPi(requestId);
      }

    } else if (downlinkLineLen > 0) {
      toSensorBytes += NodeSerial.write(
        (const uint8_t*)downlinkLine,
        downlinkLineLen
      );

      toSensorBytes += NodeSerial.write((uint8_t)'\n');
      NodeSerial.flush();

      unsigned long audioLength = 0;

      if (
        sscanf(downlinkLine, "[AUDIO:%lu]", &audioLength) == 1 &&
        audioLength > 0
      ) {
        downlinkPcmRemaining = (uint32_t)audioLength;
      }
    }

    downlinkLineLen = 0;
  }
}

void setup() {
  Serial.begin(115200);

  unsigned long started = millis();

  while (!Serial && millis() - started < 2500) {
    delay(10);
  }

  delay(500);

  usbLog("=== MCU1 CAMERA/W5500 UART1 2000000 RX44 TX43 ===");

  if (Serial) {
    Serial.printf(
      "[BOOT] PSRAM=%s SIZE=%u FREE=%u\n",
      psramFound() ? "YES" : "NO",
      (unsigned)ESP.getPsramSize(),
      (unsigned)ESP.getFreePsram()
    );

    Serial.printf(
      "[ETH PINS] CS=%d MOSI=%d MISO=%d SCK=%d RST=%d\n",
      W5500_CS,
      W5500_MOSI,
      W5500_MISO,
      W5500_SCK,
      W5500_RST
    );
  }

  NodeSerial.setRxBufferSize(32768);

  NodeSerial.begin(
    2000000,
    SERIAL_8N1,
    CAM_RX1_PIN,
    CAM_TX1_PIN
  );

  NodeSerial.setTimeout(50);

  httpCamClient.setTimeout(200);
  httpCamClient.setConnectionTimeout(750);
  tcpClient.setConnectionTimeout(750);

  cameraReady = startCamera();

  usbLog(
    cameraReady
      ? "[CAM] CAMERA READY"
      : "[CAM] CAMERA INIT FAILED"
  );

  resetW5500();

  SPI.begin(
    W5500_SCK,
    W5500_MISO,
    W5500_MOSI,
    W5500_CS
  );

  Ethernet.init(W5500_CS);
  Ethernet.begin(mac, ESP_IP, PI_IP, PI_IP, SUBNET);

  delay(1000);

  printEthernetDiagnostics();
}

void loop() {
  static bool linkWasConnected = false;
  static unsigned long reconnectAfter = 0;

  if (!tcpClient.connected()) {
    tcpClient.stop();

    if (linkWasConnected) {
      reconnectAfter = millis() + 7000;
      linkWasConnected = false;

      NodeSerial.print("\n[LINK:0]\n");
    }

    downlinkLineLen = 0;
    downlinkDroppingLine = false;
    downlinkPcmRemaining = 0;

    static unsigned long lastTry = 0;

    if (
      (long)(millis() - reconnectAfter) >= 0 &&
      millis() - lastTry > 1500
    ) {
      lastTry = millis();

      if (tcpClient.connect(PI_IP, TCP_PORT)) {
        linkWasConnected = true;

        usbLog("[TCP] CONNECTED TO PI");

        while (NodeSerial.available()) {
          NodeSerial.read();
        }

        toSensorBytes += NodeSerial.print(
          "\n[LINK:1]\n[GET_STATE]\n"
        );
      }
    }
  }

  int downAvailable = tcpClient.available();

  if (downAvailable > 0) {
    uint8_t downBuffer[1024];

    int received = tcpClient.read(
      downBuffer,
      min(downAvailable, (int)sizeof(downBuffer))
    );

    if (received > 0) {
      processPiDownlink(downBuffer, received);
    }
  }

  int upAvailable = NodeSerial.available();

  if (upAvailable > 0) {
    uint8_t upBuffer[1024];

    int received = NodeSerial.read(
      upBuffer,
      min(upAvailable, (int)sizeof(upBuffer))
    );

    if (received > 0) {
      fromSensorBytes += received;
    }

    if (tcpClient.connected() && received > 0) {
      size_t sent = 0;
      unsigned long sendStarted = millis();

      while (
        sent < (size_t)received &&
        tcpClient.connected()
      ) {
        size_t written = tcpClient.write(
          upBuffer + sent,
          received - sent
        );

        if (written == 0) {
          tcpClient.stop();
          break;
        }

        sent += written;

        if (millis() - sendStarted > 2000UL) {
          usbLog("[TCP] Sensor uplink write timeout");
          tcpClient.stop();
          break;
        }
      }
    }
  }

  static unsigned long lastDebug = 0;

  if (millis() - lastDebug >= 5000) {
    lastDebug = millis();

    if (Serial) {
      printEthernetDiagnostics();

      if (Serial.availableForWrite() >= 80) {
        Serial.printf(
          "[GW] TCP:%d TO_SENSOR:%lu FROM_SENSOR:%lu\n",
          tcpClient.connected() ? 1 : 0,
          (unsigned long)toSensorBytes,
          (unsigned long)fromSensorBytes
        );
      }
    }
  }
}