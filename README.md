# Jarvis for Alexa

A Home Assistant custom integration that is the backend of a private Alexa custom skill.
"Alexa, ask my jarvis ..." sends what you said to a Home Assistant conversation agent and
Alexa reads the reply aloud. No AWS account or access token: Alexa posts straight to Home
Assistant over its Home Assistant Cloud address.

- Every request is checked as Amazon requires: certificate URL, certificate chain and name,
  SHA-256 signature of the body, timestamp within 150 s, and the skill ID.
- The endpoint path carries a random token as well.
- Slow answers get an Alexa "One moment" progressive response; past ~7 s the skill says it
  will answer later and fires `jarvis_alexa_late_answer` with the answer.
- Each Alexa speaker's ID is remembered; name its room with `jarvis_alexa.set_room` so
  "here" means that room. `sensor.jarvis_for_alexa_last_request` shows the last request,
  its answer and the speakers seen.
- `jarvis_alexa.move_device` moves a device to another existing area in two steps: the first
  call says what would move, and a later request with `confirmed` on moves it.

Setup: add the integration with the skill ID, then paste the endpoint from the notification
into the Alexa developer console (Endpoint → HTTPS), and paste
`skill/interaction-model-en-AU.json` into the skill's JSON Editor.
