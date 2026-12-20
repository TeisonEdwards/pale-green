#pragma once

// Give each reader its own name; it becomes part of the MQTT topic:
// escape/reader/<READER_ID>/tag
#define READER_ID "reader1"

// The computer running Mosquitto. Use "<computer-name>.local" so it keeps
// working when the IP changes; an IP like "192.168.4.146" also works.
// When you move to a Linux box or Pi, change only this line.
#define MQTT_HOST "Teisons-MacBook-Pro.local"
#define MQTT_PORT 1883

// How often to check for a tag, and how many empty checks in a row
// count as "the tag was removed" (100 ms x 3 = about 0.3 s).
#define POLL_MS 100
#define REMOVE_AFTER_MISSES 3
