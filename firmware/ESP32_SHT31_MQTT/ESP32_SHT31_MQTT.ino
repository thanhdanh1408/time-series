// ESP32 CH340 30P + SHT31, the actual verified wiring: SDA=22, SCL=21.
// Libraries: Adafruit SHT31 Library, Adafruit BusIO, ArduinoMqttClient.
// Edit arduino_secrets.h locally before uploading. Never print the Wi-Fi password.
#include <WiFi.h>
#include <Wire.h>
#include <Adafruit_SHT31.h>
#include <ArduinoMqttClient.h>
#include <esp_sntp.h>
#include <esp_timer.h>
#include <atomic>
#include <math.h>
#include <time.h>
#include <sys/time.h>
#include "arduino_secrets.h"
#include "mqtt_endpoint.h"

constexpr int SDA_PIN = 22;
constexpr int SCL_PIN = 21;
constexpr uint32_t SAMPLE_INTERVAL_MS = 2000;
constexpr char DEVICE_ID[] = "esp32_sht31_01";
constexpr char FIRMWARE_VERSION[] = "sht31-mqtt-v1.2.2-i2c-recovery";

WiFiClient network;
MqttClient mqtt(network);
Adafruit_SHT31 sensor(&Wire);
std::atomic<bool> ntpSynced(false);
bool configReady = false;
bool sensorReady = false;
bool previousWifiConnected = false;
uint32_t sequenceNumber = 0;
uint32_t lastSample = 0;
uint32_t lastWifiAttempt = 0;
uint32_t lastMqttAttempt = 0;
uint32_t lastSensorAttempt = 0;
char bootId[17];
char topic[96];
bool diagnosticWifiPaused = false;
uint32_t diagnosticWifiResumeAt = 0;
char diagnosticCommand[40];
size_t diagnosticLength = 0;

// Explicit local UART commands, used only after the uninterrupted soak test.
// No credential output, no remote control topic, and no change to sampling/wiring.
void diagnosticSerial(uint32_t tick) {
  while (Serial.available()) {
    char value = (char)Serial.read();
    if (value == '\r') continue;
    if (value == '\n') {
      diagnosticCommand[diagnosticLength] = '\0';
      if (strcmp(diagnosticCommand, "TEST_WIFI_OFF_15000") == 0) {
        mqtt.stop();
        diagnosticWifiPaused = true;
        diagnosticWifiResumeAt = tick + 15000;
        WiFi.disconnect(false, false);
        WiFi.mode(WIFI_OFF);
        Serial.printf("[DIAG_WIFI_OFF] uptime_ms=%lu duration_ms=15000\n", (unsigned long)tick);
      } else if (strncmp(diagnosticCommand, "TEST_CLOCK ", 11) == 0) {
        const unsigned long nonce = strtoul(diagnosticCommand + 11, nullptr, 10);
        struct timeval clockValue;
        gettimeofday(&clockValue, nullptr);
        const unsigned long long unixUs = (unsigned long long)clockValue.tv_sec * 1000000ULL + clockValue.tv_usec;
        Serial.printf("[DIAG_CLOCK] nonce=%lu unix_us=%llu ntp=%u\n", nonce, unixUs, ntpSynced.load() ? 1 : 0);
      } else if (strcmp(diagnosticCommand, "TEST_REBOOT") == 0) {
        Serial.println("[DIAG_REBOOT]");
        Serial.flush();
        delay(100);
        ESP.restart();
      } else if (diagnosticLength > 0) {
        Serial.println("[DIAG_UNKNOWN_COMMAND]");
      }
      diagnosticLength = 0;
    } else if (diagnosticLength + 1 < sizeof(diagnosticCommand)) {
      diagnosticCommand[diagnosticLength++] = value;
    } else {
      diagnosticLength = 0;
    }
  }
  if (diagnosticWifiPaused && (int32_t)(tick - diagnosticWifiResumeAt) >= 0) {
    diagnosticWifiPaused = false;
    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    lastWifiAttempt = tick;
    Serial.printf("[DIAG_WIFI_RESUME] uptime_ms=%lu\n", (unsigned long)tick);
  }
}

void timeSynced(struct timeval *) {
  ntpSynced.store(true);
}

bool initializeSensor() {
  // Preserve the verified wiring first, then support the usual ESP32 pin order.
  const int pins[][2] = {{SDA_PIN, SCL_PIN}, {SCL_PIN, SDA_PIN}};
  for (const auto &pair : pins) {
    Wire.end();
    Wire.begin(pair[0], pair[1], 100000);
    Wire.setTimeOut(100);
    if (sensor.begin(0x44) || sensor.begin(0x45)) {
      sensor.heater(false);
      Serial.printf("[SENSOR_READY] SDA=%d SCL=%d\n", pair[0], pair[1]);
      return true;
    }
  }
  Serial.println("[SENSOR_NOT_FOUND] Tried SDA22/SCL21 and SDA21/SCL22 at 0x44/0x45. Check 3V3, GND and wiring.");
  return false;
}

void setup() {
  Serial.begin(115200);
  delay(1200);
  Serial.println("\n# ESP32_SHT31_MQTT v1.2.2 MQTT endpoint and I2C recovery");
  snprintf(bootId, sizeof(bootId), "%08lx%08lx", (unsigned long)esp_random(), (unsigned long)esp_random());
  snprintf(topic, sizeof(topic), "iot/%s/telemetry", DEVICE_ID);
  sensorReady = initializeSensor();
  Serial.printf("[BOOT_ID] %s\n", bootId);
  Serial.printf("[TOPIC] %s\n", topic);
  Serial.printf("[BROKER] %s:%u\n", MQTT_ENDPOINT, MQTT_PORT);

  configReady = strlen(WIFI_SSID) > 0 && strlen(WIFI_PASSWORD) > 0 &&
      strcmp(WIFI_PASSWORD, "DIEN_MAT_KHAU_WIFI") != 0 &&
      strcmp(WIFI_SSID, "TEN_WIFI_2_4_GHZ") != 0 &&
      strlen(MQTT_ENDPOINT) > 0 && strcmp(MQTT_ENDPOINT, "127.0.0.1") != 0;
  if (!configReady) {
    Serial.println("[CONFIG_REQUIRED] Edit arduino_secrets.h locally, then upload again.");
    return;
  }

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  lastWifiAttempt = millis();
  mqtt.setId(String(DEVICE_ID) + "-" + WiFi.macAddress());
  mqtt.setCleanSession(true);
  mqtt.setKeepAliveInterval(15000);
  mqtt.setConnectionTimeout(2500);
  sntp_set_time_sync_notification_cb(timeSynced);
  configTime(0, 0, "pool.ntp.org", "time.google.com");
  Serial.println("[WIFI_CONNECTING]");
}

void loop() {
  const uint32_t tick = millis();
  if (!configReady) {
    if (tick - lastSample >= 5000) {
      lastSample = tick;
      Serial.println("[CONFIG_REQUIRED] Wi-Fi password has not been configured locally.");
    }
    delay(5);
    return;
  }

  diagnosticSerial(tick);
  const bool wifiConnected = WiFi.status() == WL_CONNECTED;
  if (wifiConnected && !previousWifiConnected) {
    Serial.print("[WIFI_CONNECTED] IP="); Serial.println(WiFi.localIP());
    lastMqttAttempt = tick - 5000;
  }
  if (!wifiConnected && previousWifiConnected) {
    mqtt.stop();
    Serial.println("[WIFI_DISCONNECTED]");
  }
  previousWifiConnected = wifiConnected;
  if (!wifiConnected && !diagnosticWifiPaused && tick - lastWifiAttempt >= 10000) {
    lastWifiAttempt = tick;
    WiFi.reconnect();
    Serial.println("[WIFI_RETRY]");
  }
  if (wifiConnected && !mqtt.connected() && tick - lastMqttAttempt >= 5000) {
    lastMqttAttempt = tick;
    if (mqtt.connect(MQTT_ENDPOINT, MQTT_PORT)) Serial.println("[MQTT_CONNECTED] publishing QoS=1, retained=false");
    else Serial.printf("[MQTT_CONNECT_FAILED] code=%d\n", mqtt.connectError());
  }
  if (mqtt.connected()) mqtt.poll();

  if (!sensorReady && tick - lastSensorAttempt >= 5000) {
    lastSensorAttempt = tick;
    sensorReady = initializeSensor();
  }
  if (tick - lastSample < SAMPLE_INTERVAL_MS) {
    delay(2);
    return;
  }
  lastSample = tick;
  ++sequenceNumber;
  float t = NAN, h = NAN;
  const bool valid = sensorReady && sensor.readBoth(&t, &h) &&
      isfinite(t) && isfinite(h) && t >= -40 && t <= 125 && h >= 0 && h <= 100;
  const char *status = valid ? "ok" : (sensorReady ? "read_error" : "not_found");
  char temperature[24] = "null", humidity[24] = "null";
  if (valid) {
    snprintf(temperature, sizeof(temperature), "%.2f", t);
    snprintf(humidity, sizeof(humidity), "%.2f", h);
  }
  char timestampJson[64] = "null";
  const bool timeReady = ntpSynced.load();
  if (timeReady) {
    struct timeval tv;
    gettimeofday(&tv, nullptr);
    struct tm utc;
    gmtime_r(&tv.tv_sec, &utc);
    char base[32];
    strftime(base, sizeof(base), "%Y-%m-%dT%H:%M:%S", &utc);
    snprintf(timestampJson, sizeof(timestampJson), "\"%s.%03ldZ\"", base, (long)(tv.tv_usec / 1000));
  }
  const unsigned long long uptime = (unsigned long long)(esp_timer_get_time() / 1000);
  char payload[900];
  const int length = snprintf(payload, sizeof(payload),
      "{\"schema_version\":\"sht31.v1\",\"source\":\"esp32_sht31\","
      "\"device_id\":\"%s\",\"boot_id\":\"%s\",\"message_id\":\"%s:%s:%lu\","
      "\"sequence_number\":%lu,\"uptime_ms\":%llu,\"timestamp\":%s,\"time_quality\":\"%s\","
      "\"measurements\":{\"temperature_c\":%s,\"humidity_pct\":%s},"
      "\"units\":{\"temperature_c\":\"degC\",\"humidity_pct\":\"%%RH\"},"
      "\"sensor_status\":\"%s\",\"sample_interval_ms\":%lu,\"wifi_rssi_dbm\":%ld,"
      "\"firmware_version\":\"%s\"}",
      DEVICE_ID, bootId, DEVICE_ID, bootId, (unsigned long)sequenceNumber,
      (unsigned long)sequenceNumber, uptime, timestampJson, timeReady ? "ntp" : "unsynced",
      temperature, humidity, status, (unsigned long)SAMPLE_INTERVAL_MS,
      (long)WiFi.RSSI(), FIRMWARE_VERSION);
  if (length < 0 || length >= (int)sizeof(payload)) {
    Serial.println("[PAYLOAD_TOO_LARGE]");
    return;
  }
  Serial.printf("[READ] seq=%lu temp=%s humidity=%s status=%s\n",
                (unsigned long)sequenceNumber, temperature, humidity, status);
  if (!mqtt.connected()) {
    Serial.printf("[SEND_SKIPPED] seq=%lu network not ready; no offline queue\n", (unsigned long)sequenceNumber);
    return;
  }
  if (!mqtt.beginMessage(topic, (unsigned long)length, false, (uint8_t)1)) {
    Serial.println("[MQTT_BEGIN_FAILED]");
    return;
  }
  const size_t written = mqtt.write((const uint8_t *)payload, (size_t)length);
  const int sent = mqtt.endMessage();
  if (written == (size_t)length && sent == 1) {
    Serial.printf("[MQTT_PUBLISHED] seq=%lu qos=1; check dashboard for database receipt\n", (unsigned long)sequenceNumber);
  } else {
    Serial.printf("[MQTT_SEND_FAILED] seq=%lu\n", (unsigned long)sequenceNumber);
  }
}
