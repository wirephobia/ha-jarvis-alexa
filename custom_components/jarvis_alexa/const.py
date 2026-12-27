"""Constants for Jarvis for Alexa."""

DOMAIN = "jarvis_alexa"

CONF_SKILL_ID = "skill_id"
CONF_AGENT_ID = "agent_id"
CONF_VOICE = "voice"
CONF_PATH_TOKEN = "path_token"

DEFAULT_AGENT_ID = "conversation.whole_house_claude_conversation"
DEFAULT_VOICE = "Brian"

API_BASE = "/api/jarvis_alexa"

# Alexa must hear back within 8 s. Say "one moment" after this long,
# and give up waiting (answer arrives later as an event) after the second.
PROGRESSIVE_AFTER = 2.5
ANSWER_DEADLINE = 7.0

MAX_TIMESTAMP_SKEW = 150  # seconds, Amazon's rule
MAX_SPEECH_CHARS = 6000

EVENT_REQUEST = "jarvis_alexa_request"
EVENT_LATE_ANSWER = "jarvis_alexa_late_answer"
SIGNAL_REQUEST = "jarvis_alexa_request_signal"

# Optional Home Assistant script that may play an answer on the room's own speaker.
# It returns {"handled": true} when it has; otherwise Alexa speaks the answer.
REPLY_SCRIPT = "jarvis_alexa_reply"
REPLY_SCRIPT_TIMEOUT = 1.5

STORAGE_KEY = "jarvis_alexa_rooms"
PEOPLE_STORAGE_KEY = "jarvis_alexa_people"
STORAGE_VERSION = 1
