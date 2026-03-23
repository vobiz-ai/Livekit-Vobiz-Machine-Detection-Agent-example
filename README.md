# 04 — Machine Detection Agent (AMD)

Demonstrates **Automatic Machine Detection (AMD)** — detecting whether a call was answered by a live human or a voicemail/answering machine, then taking the appropriate action.

---

## What It Does

```
Outbound call placed to +91XXXXXXXXXX
      ↓
AMDAgent listens silently (up to 4 seconds)
      ↓
  ┌── First speech detected ──────────────────────────────┐
  │                                                        │
  │  LLM classifies transcript:                           │
  │  "Hello?" / "Haan?" → HUMAN                           │
  │  "You have reached..." / "Leave a message" → MACHINE  │
  └───────────────────────────────────────────────────────┘
      ↓                              ↓
  HUMAN path                    MACHINE path
  HumanAnswerAgent              VoicemailAgent
  "Hi, I'm calling              Plays pre-recorded
   from Vobiz…"                 message + hangs up
```

---

## Detection Logic

### Silence timeout
If no speech is heard within `AMD_SILENCE_TIMEOUT` seconds (default: 4s) → assumed to be voicemail.

### LLM classification
First speech segment is passed to `gpt-4o-mini` with this system prompt:

```
MACHINE indicators:
- "You have reached", "Please leave a message", "After the tone"
- Music or on-hold audio at pick-up
- Unusually formal/scripted greeting

HUMAN indicators:
- Conversational greetings: "Hello?", "Haan?", "Who is this?"
- Natural speech, background noise
```

Response: exactly one word — `HUMAN` or `MACHINE`.

---

## Key Concepts

| Concept | Implementation |
|---------|---------------|
| Silent listening | AMD agent has `tts=None` |
| First speech capture | `session.on("user_speech_committed")` |
| LLM classification | `session.llm.chat(...)` one-shot |
| Agent switching | `session.update_agent(HumanAnswerAgent())` |
| Silence fallback | `asyncio.wait_for(..., timeout=AMD_SILENCE_TIMEOUT)` |

---

## Environment Variables

```bash
# LiveKit Cloud
LIVEKIT_URL=wss://your-project.livekit.cloud
LIVEKIT_API_KEY=APIxxxxxxxxxx
LIVEKIT_API_SECRET=xxxxxxxxxxxxxxxxxxxxxxxxxx

# OpenAI
OPENAI_API_KEY=sk-xxxx

# Deepgram
DEEPGRAM_API_KEY=xxxx

# Vobiz SIP
VOBIZ_SIP_DOMAIN=xxxx.sip.vobiz.ai
OUTBOUND_TRUNK_ID=ST_xxxxxxxxxxxx

# AMD Configuration
AMD_SILENCE_TIMEOUT=4.0   # seconds to wait before assuming voicemail

# Voicemail message (played when machine detected)
VOICEMAIL_MESSAGE=Hello, this is Vobiz calling. Please call us back at your convenience. Thank you.
```

---

## Setup

```bash
source ".venv/bin/activate"
cd 04-machine-detection-agent
```

---

## Running

### Step 1 — Start the agent worker

```bash
python agent.py start
```

```
INFO  registered worker  agent_name=machine-detection
```

### Step 2 — Place a call

```bash
python ../make_call.py --to +91XXXXXXXXXX --agent machine-detection
```

**To test the voicemail path**, call a number you know goes to voicemail (e.g., a busy number or your own voicemail).

---

## Testing Each Path

### Human path
Call a number you will pick up. Answer with "Hello?" — AMD should detect `HUMAN` and switch to `HumanAnswerAgent`.

### Machine / voicemail path
Let the call go to voicemail. AMD should detect `MACHINE` (or timeout after 4s), switch to `VoicemailAgent`, play the message, and hang up.

### Tune the timeout
```bash
AMD_SILENCE_TIMEOUT=2.0   # more aggressive — less wait time
AMD_SILENCE_TIMEOUT=6.0   # more patient — useful for slow voicemail greetings
```

---

## Code Walkthrough

### The AMD Agent (silent listener)

```python
class MachineDetectionAgent(Agent):
    def __init__(self, ctx):
        super().__init__(
            instructions="Classify speech as HUMAN or MACHINE...",
            tts=None,   # AMD agent never speaks
        )

    async def on_enter(self):
        # Wait for first speech OR timeout
        try:
            await asyncio.wait_for(self._detect(), timeout=AMD_SILENCE_TIMEOUT)
        except asyncio.TimeoutError:
            await self._handle_result("MACHINE")   # silence = voicemail assumed
```

### Switching agents

```python
async def _handle_result(self, label: str):
    if "MACHINE" in label:
        self.session.update_agent(VoicemailAgent(self._ctx))
    else:
        self.session.update_agent(HumanAnswerAgent())
```

`session.update_agent()` is the LiveKit 1.5 API for mid-call agent switching. The new agent's `on_enter()` fires immediately.

---

## Customising

**Replace LLM with a dedicated AMD service:**
```python
# In _classify_and_route(), replace the LLM call with:
result = await my_amd_service.classify(transcript)
label = "MACHINE" if result.is_machine else "HUMAN"
```

**Custom voicemail message per campaign:**
```python
VOICEMAIL_MESSAGE = os.getenv(
    "VOICEMAIL_MESSAGE",
    "Hi, this is {agent_name} from {company}. Please call {callback_number}."
)
```

**Add a "press 1 to speak to a human" prompt for IVR detection:**
```python
# After detecting MACHINE, check for IVR before leaving voicemail
if "press" in transcript.lower() or "para" in transcript.lower():
    self.session.update_agent(IVRNavigatorAgent())
```

---

## Expected Logs

**Human detected:**
```
INFO  AMD: waiting for first speech (timeout=4.0s)…
INFO  AMD first transcript: 'Hello?'
INFO  AMD result: HUMAN
INFO  AMD → human path
```

**Voicemail detected:**
```
INFO  AMD: waiting for first speech (timeout=4.0s)…
INFO  AMD first transcript: 'You have reached the voicemail of...'
INFO  AMD result: MACHINE
INFO  AMD → voicemail path
INFO  Voicemail delivered — shutting down.
```

**Silence timeout:**
```
INFO  AMD: waiting for first speech (timeout=4.0s)…
INFO  AMD: timeout — no speech detected → treating as voicemail
```

---

## Docs

- [AgentSession.update_agent](https://docs.livekit.io/reference/python/livekit/agents/)
- [LiveKit Agents voice activity](https://docs.livekit.io/agents/voice-ai/overview/)
