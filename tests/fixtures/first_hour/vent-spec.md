# GH-4 greenhouse vent controller: requirements, version 1

This specification is invented for the first-hour walk (scripts/first_hour_walk.py). It describes no real product. The controller opens and closes one roof vent from an inside temperature sensor and a rain sensor, and drives a heat alarm on the panel. Every clause is its own paragraph and starts with its number.

V1 Venting

V1.1 When inside_temp rises above 28 °C, the controller shall set vent_cmd to 1.

V1.2 When inside_temp falls below 22 °C, the controller shall set vent_cmd to 0.

V2 Rain

V2.1 When rain_sensor changes from 0 to 1, the controller shall set vent_cmd to 0.

V3 Heat alarm

V3.1 When inside_temp has stayed above 35 °C for at least 60 s, the controller shall set heat_alarm to 1.
