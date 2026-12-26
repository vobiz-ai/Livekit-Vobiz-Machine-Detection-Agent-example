# Reference: LiveKit answering machine detection agent

The details behind this example. To set it up and run it, start with the [README](./README.md).

## How it works

The worker dials out, then keeps quiet and listens. Two things can end the listening window: the first committed transcript arrives, or `AMD_SILENCE_TIMEOUT` seconds elapse with nothing said. Both routes converge on `_handle_result()`, which is guarded by a `self._classified` flag so only the first outcome takes effect.

```
Outbound call placed to +15550003333
      ↓
MachineDetectionAgent starts — tts=None, so it listens without speaking
      ↓
  ┌── First speech committed ─────────────────────────────┐
  │                                                        │
  │  gpt-4o-mini classifies the transcript:                │
  │  "Hello?" / "Who is this?"          → HUMAN            │
  │  "You have reached..." /                               │
  │  "Please leave a message"           → MACHINE          │
  └────────────────────────────────────────────────────────┘
      ↓                              ↓
  HUMAN path                    MACHINE path
  HumanAnswerAgent              VoicemailAgent
  Introduces itself and         Speaks VOICEMAIL_MESSAGE,
  opens the conversation        waits 2 s, calls ctx.shutdown()

  ── or, if nothing is heard within AMD_SILENCE_TIMEOUT ──
      ↓
  asyncio.TimeoutError → treated as MACHINE → VoicemailAgent
```

The agent switch is `session.update_agent(...)`, the LiveKit Agents 1.5 API for replacing the active agent mid-session. The replacement's `on_enter()` fires immediately, which is why `HumanAnswerAgent.on_enter()` produces the greeting and `VoicemailAgent.on_enter()` delivers the message — neither needs a trigger of its own.

Note one ordering detail in `entrypoint()`, because it affects tuning. `session.start()` is called *before* `create_sip_participant()`, so `MachineDetectionAgent.on_enter()` — and therefore the silence timeout — begins running while the call is still ringing, not at the moment of answer. With `wait_until_answered=True` the dial coroutine only returns once the call connects, so a destination that rings for several seconds eats into the detection window. Raise `AMD_SILENCE_TIMEOUT` if calls to slow-answering destinations are being labeled `MACHINE` before anyone speaks.

## Architecture

| File | Responsibility |
|------|----------------|
| `agent.py` | The whole worker. Defines the three agents, the detection and routing logic, the `entrypoint()` that dials out, and the `WorkerOptions` registration under `agent_name="machine-detection"`. |
| `agent.py` → `MachineDetectionAgent` | Silent classifier. Built with `tts=None`, waits on `user_speech_committed` or the timeout, then routes exactly once. |
| `agent.py` → `HumanAnswerAgent` | The live-person path. A normal outbound assistant that introduces itself, states the purpose, and asks whether now is a good time. |
| `agent.py` → `VoicemailAgent` | The machine path. Speaks `VOICEMAIL_MESSAGE` verbatim, sleeps 2 seconds so TTS can finish, then calls `ctx.shutdown()`. |
| `make_call.py` | Dispatch script. Validates that the number is E.164, builds a room name, and creates an agent dispatch carrying `{"phone_number": ...}` as job metadata. |
| `.env.example` | Template for the credentials and the two AMD tuning values. Copy to `.env`. |
| `requirements.txt` | Pinned floors for `livekit-agents`, `livekit-api`, the OpenAI, Deepgram, Silero and noise-cancellation plugins, and `python-dotenv`. |

## Running it

Two terminals, both with the virtual environment activated and both in the repository directory.

**Terminal 1 — start the worker.**

```bash
python agent.py start
```

You should see the worker register:

```
INFO  registered worker  agent_name=machine-detection
```

Leave it running. This process holds the LiveKit connection and receives dispatches.

**Terminal 2 — place a call.**

```bash
python make_call.py --to +15550003333
```

`make_call.py` prints the agent name, the destination and the generated room name, then confirms the dispatch:

```
Agent  : machine-detection
Calling: +15550003333
Room   : machine-detection-15550003333-4821
--------------------------------------------------
Dispatched — ID: AD_xxxxxxxxxxxx
Agent is dialing. Watch the agent terminal for logs.
```

The number must be E.164 and start with `+`; `make_call.py` rejects anything else before contacting LiveKit. There is no `--agent` flag — the agent name is fixed to `machine-detection` in the script, matching the `agent_name` in `WorkerOptions`.

### Exercising both paths

**Human path.** Call a number you will pick up, and answer with a normal "Hello?". The classifier should return `HUMAN`, and `HumanAnswerAgent` will introduce itself as an AI assistant from Vobiz and ask whether now is a good time to talk.

**Machine path.** Call a number you know routes to voicemail, and let it. Either the greeting is transcribed and classified `MACHINE`, or nothing is heard and the timeout fires — both lead to `VoicemailAgent`, which speaks `VOICEMAIL_MESSAGE` and shuts the job down.

**Tuning the window.**

```bash
AMD_SILENCE_TIMEOUT=2.0    # more aggressive — decides sooner, more likely to misread a slow answer
AMD_SILENCE_TIMEOUT=6.0    # more patient — better for long voicemail greetings and slow-ringing destinations
```

## Detection reference

### The two decision inputs

| Input | Mechanism | Outcome |
|-------|-----------|---------|
| First committed transcript | `session.on("user_speech_committed")` resolves an `asyncio.Future` inside `_wait_for_classification()` | Transcript is passed to `_classify_and_route()` |
| Silence | `asyncio.wait_for(..., timeout=AMD_SILENCE_TIMEOUT)` raises `TimeoutError` in `on_enter()` | `_handle_result("MACHINE")` — voicemail path |

### Classification prompt

The system prompt lives in `MachineDetectionAgent.__init__` and is reused as the system message of the one-shot classification call. It asks for exactly one word, `HUMAN` or `MACHINE`, and lists the signals for each:

```
HUMAN indicators:
- Conversational greetings: "Hello?", "Hi", "Yes?", "Who is this?"
- Background noise consistent with a live person
- Short pauses then a spoken response

MACHINE indicators:
- Phrases like: "You have reached", "Please leave a message",
  "We are unable to take your call", "After the tone", "Beep"
- Unusually formal or scripted greeting
- Music or on-hold audio at pick-up
```

The label is matched with `"MACHINE" in label`, so any response containing the word routes to voicemail; everything else, including an unparseable answer, routes to the human path. If the classification call itself raises, `_classify_and_route()` logs `AMD classification failed (…) — defaulting to HUMAN` and continues on the human path. Failing towards a live conversation is the deliberate choice here: a person hearing an unnecessary greeting is a much smaller problem than a machine receiving a full sales script.

### Implementation map

| Concept | Implementation |
|---------|----------------|
| Silent listening | `MachineDetectionAgent` is constructed with `tts=None` |
| First speech capture | `@self.session.on("user_speech_committed")` resolving a future |
| Classification | `self.session.llm.chat(chat_ctx=...)` — one shot, `gpt-4o-mini` |
| Agent switching | `self.session.update_agent(VoicemailAgent(ctx))` / `update_agent(HumanAnswerAgent())` |
| Silence fallback | `asyncio.wait_for(self._wait_for_classification(), timeout=AMD_SILENCE_TIMEOUT)` |
| Single-outcome guard | `self._classified` flag checked at the top of `_handle_result()` |
| Ending the call | `ctx.shutdown()` from `VoicemailAgent.on_enter()` after a 2-second TTS drain |
| Telephony audio cleanup | `RoomInputOptions(noise_cancellation=noise_cancellation.BVCTelephony())` |

### Expected logs

**Human detected:**

```
INFO  Room: machine-detection-15550003333-4821
INFO  AMD: listening for first speech (timeout=4.0s)…
INFO  Dialing +15550003333 …
INFO  Call answered — AMD listening…
INFO  AMD: first transcript = 'Hello?'
INFO  AMD result: HUMAN
INFO  AMD → human path
```

**Voicemail detected:**

```
INFO  AMD: first transcript = 'You have reached the voicemail of…'
INFO  AMD result: MACHINE
INFO  AMD → voicemail path
INFO  Voicemail delivered — shutting down.
```

**Silence timeout:**

```
INFO  AMD: listening for first speech (timeout=4.0s)…
INFO  AMD: timeout — no speech detected → treating as voicemail
INFO  AMD → voicemail path
```

### Customizing

**Replace the LLM classifier with a dedicated AMD service.** Everything downstream of the label is unchanged:

```python
# In _classify_and_route(), in place of the session.llm.chat(...) call:
result = await my_amd_service.classify(transcript)
label = "MACHINE" if result.is_machine else "HUMAN"
```

**Per-campaign voicemail text.** `VOICEMAIL_MESSAGE` is read from the environment, so a campaign can set it per worker process without touching the code.

**Detect an IVR before leaving a message.** After a `MACHINE` label, inspect the transcript for menu language and branch again rather than speaking into a menu:

```python
if "press" in transcript.lower():
    self.session.update_agent(IVRNavigatorAgent())
```
