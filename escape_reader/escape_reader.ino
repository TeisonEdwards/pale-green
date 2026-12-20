// Escape room NFC reader: ESP32 + RC522 -> Wi-Fi -> MQTT
//
// Publishes (READER_ID set in config.h):
//   escape/reader/<id>/status   "online" / "offline" (retained; "offline" is sent
//                               by the broker automatically if the ESP32 drops off)
//   escape/reader/<id>/tag      tag UID like "0402F21E5F6180" when a tag is placed
//   escape/reader/<id>/removed  UID of the tag that was just taken away
//   escape/reader/<id>/current  UID of the tag on the reader now, or "none"
//                               (retained, so a hub that restarts mid-game
//                               immediately knows what is on every reader)
//
// Wiring (ESP32 -> RC522): 3V3->3.3V, GND->GND, 5->RST, 21->SDA(SS),
//                          23->MOSI, 19->MISO, 18->SCK
//
// Libraries: MFRC522 (miguelbalboa), PubSubClient (Nick O'Leary)

#include <SPI.h>
#include <MFRC522.h>
#include <WiFi.h>
#include <ESPmDNS.h>
#include <PubSubClient.h>

#include "config.h"
#include "secrets.h"   // copy secrets.example.h to secrets.h and fill it in

#define RST_PIN 5
#define SS_PIN  21

MFRC522 rfid(SS_PIN, RST_PIN);
WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);

String topicBase;          // "escape/reader/<id>"
String currentTag;         // UID of the tag sitting on the reader, "" if none
int missedPolls = 0;       // consecutive polls with no tag seen
unsigned long lastPoll = 0;
unsigned long lastMqttAttempt = 0;

// ---------- RFID ----------

String uidToString(const MFRC522::Uid &uid) {
  String s;
  for (byte i = 0; i < uid.size; i++) {
    if (uid.uidByte[i] < 0x10) s += '0';
    s += String(uid.uidByte[i], HEX);
  }
  s.toUpperCase();
  return s;
}

// Returns the UID of a tag in the field, or "" if none.
// Uses WakeupA (not IsNewCardPresent) so a tag left on the reader keeps
// answering every poll; that's how we notice when it is removed.
String readTagInField() {
  byte atqa[2];
  byte atqaSize = sizeof(atqa);
  MFRC522::StatusCode status = rfid.PICC_WakeupA(atqa, &atqaSize);
  if (status != MFRC522::STATUS_OK && status != MFRC522::STATUS_COLLISION) {
    return "";
  }
  if (!rfid.PICC_ReadCardSerial()) {
    return "";
  }
  String uid = uidToString(rfid.uid);
  rfid.PICC_HaltA();
  return uid;
}

// ---------- Network ----------

void publish(const char *sub, const String &payload, bool retained = false) {
  String topic = topicBase + "/" + sub;
  Serial.printf("-> %s  %s\n", topic.c_str(), payload.c_str());
  if (mqtt.connected()) {
    mqtt.publish(topic.c_str(), payload.c_str(), retained);
  } else {
    Serial.println("   (not connected to MQTT, message dropped)");
  }
}

void announceCurrent() {
  publish("current", currentTag.length() ? currentTag : String("none"), true);
}

// Works out the broker's IP. Names ending in ".local" are looked up with mDNS,
// so you can use your computer's name instead of an IP that may change.
IPAddress resolveBroker() {
  IPAddress ip;
  String host = MQTT_HOST;
  if (host.endsWith(".local")) {
    ip = MDNS.queryHost(host.substring(0, host.length() - 6), 2000);
  } else {
    WiFi.hostByName(MQTT_HOST, ip);
  }
  return ip;
}

void connectMqtt() {
  IPAddress brokerIp = resolveBroker();
  if (brokerIp == IPAddress(0, 0, 0, 0)) {
    Serial.printf("Could not find broker \"%s\" on the network\n", MQTT_HOST);
    return;
  }
  Serial.printf("Connecting to MQTT broker %s (%s)... ", MQTT_HOST, brokerIp.toString().c_str());
  mqtt.setServer(brokerIp, MQTT_PORT);

  String clientId = String("escape-") + READER_ID;
  String statusTopic = topicBase + "/status";
  // Last will: if we vanish, the broker publishes "offline" for us.
  if (mqtt.connect(clientId.c_str(), statusTopic.c_str(), 1, true, "offline")) {
    Serial.println("connected");
    mqtt.publish(statusTopic.c_str(), "online", true);
    if (currentTag.length()) publish("tag", currentTag);  // re-announce tag already on the reader
    announceCurrent();
  } else {
    Serial.printf("failed (state %d)\n", mqtt.state());
  }
}

void maintainNetwork() {
  if (WiFi.status() != WL_CONNECTED) return;  // WiFi auto-reconnects on its own
  if (mqtt.connected()) {
    mqtt.loop();
    return;
  }
  if (millis() - lastMqttAttempt > 5000) {
    lastMqttAttempt = millis();
    connectMqtt();
  }
}

// ---------- Main ----------

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.printf("\nEscape reader \"%s\" starting\n", READER_ID);

  SPI.begin();
  rfid.PCD_Init();
  Serial.print("RC522 firmware: ");
  rfid.PCD_DumpVersionToSerial();

  topicBase = String("escape/reader/") + READER_ID;

  String hostname = String("escape-") + READER_ID;
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(hostname.c_str());
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.printf("Joining Wi-Fi \"%s\"", WIFI_SSID);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) {
    delay(500);
    Serial.print('.');
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("\nWi-Fi connected, my IP is %s\n", WiFi.localIP().toString().c_str());
  } else {
    Serial.println("\nWi-Fi not connected yet (will keep trying). Check SSID/password, and that it's a 2.4 GHz network.");
  }
  MDNS.begin(hostname.c_str());
}

void loop() {
  maintainNetwork();

  if (millis() - lastPoll < POLL_MS) return;
  lastPoll = millis();

  String seen = readTagInField();

  if (seen.length()) {
    missedPolls = 0;
    if (seen != currentTag) {
      if (currentTag.length()) publish("removed", currentTag);  // swapped tags
      currentTag = seen;
      publish("tag", currentTag);
      announceCurrent();
    }
  } else if (currentTag.length()) {
    // Tags occasionally miss a poll, so wait for several misses in a row.
    if (++missedPolls >= REMOVE_AFTER_MISSES) {
      publish("removed", currentTag);
      currentTag = "";
      missedPolls = 0;
      announceCurrent();
    }
  }
}
