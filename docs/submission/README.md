# Hackathon submission files

IIT Madras Road Safety Innovation Challenge & Hackathon 2027 · Theme 3: Emergency Care that Saves Crash Victims · Team Favela

| File | What it is |
|---|---|
| [`resQbox-idea-description.pdf`](resQbox-idea-description.pdf) / [`.docx`](resQbox-idea-description.docx) | Idea submission: theme, problem, road users and place, solution, novelty, impact and how it is measured, evidence, feasibility and cost |
| [`resQbox-pitch-deck.pdf`](resQbox-pitch-deck.pdf) / [`.pptx`](resQbox-pitch-deck.pptx) | Pitch deck, 10 slides: why it matters, novelty, solution, current stage, results, impact, feasibility, scalability, team and roadmap |
| [`resQbox-demo-video.mp4`](resQbox-demo-video.mp4) | Demo video, 1:55 (problem 0:00–0:19, working solution 0:19–1:26, impact and next steps 1:26–1:55); captions in [`.srt`](resQbox-demo-video.srt), narration in [`demo-video-script.md`](demo-video-script.md) |

## Everything in the video runs from this repository

| Video | What you see | Run it yourself |
|---|---|---|
| 0:00–0:19 | Kolli Hills map with no-signal zones | `python -m resqbox.sim --open` ([`resqbox/world/`](../../resqbox/world/)) |
| 0:19–0:42 | Crash box ESP32 detects a 2 g hit, cancel window, signed SOS | [`firmware/wokwi/`](../../firmware/wokwi/) in Wokwi ([project](https://wokwi.com/projects/483570152733972481)) |
| 0:42–1:07 | Volunteer unit ESP32 gets the alert, Accept, gateway upload, confirmation back | [`firmware/wokwi-volunteer/`](../../firmware/wokwi-volunteer/) in Wokwi |
| 1:07–1:16 | Live map: box green, ambulance ETA, volunteer driving | Live site [resqbox-yt5s.onrender.com/?room=wokwi](https://resqbox-yt5s.onrender.com/?room=wokwi), or locally `RESQBOX_MQTT=1 python -m resqbox.sim` then open `http://127.0.0.1:8000/?room=wokwi` |
| 1:16–1:26 | Crash with signal: mobile network + LoRa | `python -m resqbox.sim --open`, crash a car outside the red zones |

Step-by-step instructions are in the [main README](../../README.md#-run-it-on-your-computer) and its [Wokwi section](../../README.md#-the-black-box-in-the-wokwi-simulator).

The voice-over is synthetic (Kokoro TTS). The Wokwi footage is a screen recording of the real firmware. The satellite link and the 112 / 108 hand-off are simulated.
