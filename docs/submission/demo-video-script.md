# resQbox demo video v2 (Wokwi firmware + live map) — narration

Total 1:55. Problem 0:00–0:19, working solution 0:19–1:26, impact and what next 1:26–1:55.

- **0:01** This is the Kolli Hills ghat road in Tamil Nadu. Seventy hairpin bends, with long stretches of no mobile signal, shown in red.
- **0:10** Crash here, and an injured driver cannot call 112. Nobody knows for half an hour or more, and the golden hour slips away.
- **0:19** Now the real firmware, running on an ESP32 in the Wokwi simulator, and linked to the live map. Its car is in the no-signal zone. We hit it with a 2 g impact.
- **0:31** The detector confirms the crash in nine milliseconds. The box beeps, and gives fifteen seconds to cancel. Nobody does, so it sends a signed SOS over LoRa.
- **0:42** Half a kilometre away, a second ESP32, a volunteer unit, hears it. Its screen shows the crash, the distance and the direction. The driver presses Accept.
- **0:53** This volunteer also has mobile signal, so it acts as a gateway. The station has the alert in five seconds, dispatches an ambulance through 108, and the confirmation travels back over LoRa.
- **1:07** On the live map, it all comes together. The box turns green and counts down the ambulance arrival, while the volunteer drives to the crash.
- **1:16** Where there is signal, resQbox takes the fastest route. This box sends over the mobile network and LoRa together, and the station has it within seconds.
- **1:26** In this run, the station knew in five seconds, not the twenty minutes it takes to find the car, drive to signal, and call. The patient reaches hospital in sixty minutes, not eighty.
- **1:38** Next, we build the ESP32 and LoRa prototype, already designed and priced, test it on this ghat road, and pilot it with 108 and fleet operators. resQbox. Help gets called, even where the phone cannot.

Voice: Kokoro TTS, am_michael, speed 1.1. Wokwi footage is VIRO's screen recording of the real firmware; problem and end-card shots come from the local map sim.
