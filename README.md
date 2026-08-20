# Vobiz + LiveKit — Answering Machine Detection (AMD)

A LiveKit voice agent that works out whether an outbound call was answered by a live person or by an answering machine, and takes a different path for each outcome over a Vobiz SIP trunk.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![LiveKit Agents](https://img.shields.io/badge/LiveKit%20Agents-1.5%2B-1FD5A6)](https://docs.livekit.io/agents/)
[![Docs](https://img.shields.io/badge/Docs-docs.vobiz.ai-0B7285)](https://docs.vobiz.ai)

---

## Overview

Any outbound calling programme runs into the same problem within its first hundred calls: a large share of the numbers you dial are answered by voicemail rather than by a person. If the agent starts its script the moment the line opens, it talks over a greeting, leaves half a sentence on a machine, and burns a connection that the recipient will never make sense of. Answering machine detection is the step that tells the agent which of the two situations it is in before it says anything.

This repository is a complete, runnable example of that decision. The worker dials a number through your Vobiz outbound trunk, and the first agent in the session is deliberately mute: `MachineDetectionAgent` is constructed with `tts=None`, so it can hear but cannot speak. It waits for the answered party to say something. Whatever comes back first is classified as `HUMAN` or `MACHINE`, and the session then swaps in a different agent for each branch — `HumanAnswerAgent` opens a normal conversation, `VoicemailAgent` delivers one fixed message and shuts the job down.

The classification itself is a heuristic built out of parts you already have in the stack: Deepgram transcribes the first utterance, a one-shot `gpt-4o-mini` call labels it, and a silence timeout covers the case where nothing is said at all. There is no separate AMD service in the loop. The value of the example is not the classifier — it is the branching structure around it, which stays the same whichever classifier you put in the middle. `_classify_and_route()` is a single method with a clear contract: take a transcript, return `HUMAN` or `MACHINE`. Swapping in a purpose-built detector later is a change to one function body.

By the end of this walkthrough you will have a worker running locally, registered with LiveKit under the agent name `machine-detection`, able to place an outbound call through your Vobiz trunk, decide within a few seconds who or what picked up, and take a different action for each. The whole surface is two Python files and an `.env`.

## What you can build with it

- **Voicemail drop campaigns.** When a machine answers, leave a consistent, correctly worded message and hang up straight away, rather than letting a conversational agent improvise into a recording.
- **Connect-only dialling.** Suppress the sales or support script entirely unless a person is on the line, so agent time and LLM tokens are only spent on live conversations.
- **Appointment and delivery reminders.** Reach the person if they answer; otherwise leave the reminder text as a voicemail, and record which of the two happened for follow-up.
- **Lead reactivation with clean reporting.** Split outcomes into human-answered and machine-answered before the conversation starts, so connect-rate metrics reflect actual contacts.
- **Collections and account notices.** Machine answers get a short, compliant callback message with no account detail; live answers get the full flow.
- **Retry scheduling.** Treat a machine answer as "not reached" and feed it back into a dialling queue for a later attempt instead of marking the number as contacted.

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

Note one ordering detail in `entrypoint()`, because it affects tuning. `session.start()` is called *before* `create_sip_participant()`, so `MachineDetectionAgent.on_enter()` — and therefore the silence timeout — begins running while the call is still ringing, not at the moment of answer. With `wait_until_answered=True` the dial coroutine only returns once the call connects, so a destination that rings for several seconds eats into the detection window. Raise `AMD_SILENCE_TIMEOUT` if calls to slow-answering destinations are being labelled `MACHINE` before anyone speaks.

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

## Prerequisites

- **Python 3.10 or newer.** `livekit-agents` 1.5 requires it, as noted at the top of `requirements.txt`.
- **A LiveKit Cloud project** (or a self-hosted LiveKit server), for `LIVEKIT_URL`, `LIVEKIT_API_KEY` and `LIVEKIT_API_SECRET`.
- **A Vobiz account with an outbound SIP trunk.** You need the LiveKit outbound trunk ID (`ST_…`) that points at your Vobiz trunk, plus your Vobiz SIP domain. See the [Vobiz + LiveKit integration guide](https://docs.vobiz.ai/integrations/livekit) and [Vobiz outbound trunks](https://docs.vobiz.ai/platform/sip/outbound-trunks).
- **An OpenAI API key.** Used twice — `gpt-4o-mini` for the classification and the conversation, `tts-1` for speech output.
- **A Deepgram API key.** Used for speech-to-text with the `nova-3` model in `multi` language mode.
- **A phone number you can answer, and one that goes to voicemail.** You need both to exercise the two branches.

No tunnel or public URL is required. The worker connects outward to LiveKit; nothing needs to reach it from the internet.

## Setup

1. **Clone the repository.**

   ```bash
   git clone https://github.com/vobiz-ai/Livekit-Vobiz-Machine-Detection-Agent-example.git
   cd Livekit-Vobiz-Machine-Detection-Agent-example
   ```

2. **Create and activate a virtual environment.**

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate          # Windows: .venv\Scripts\activate
   ```

3. **Install the dependencies.**

   ```bash
   pip install -r requirements.txt
   ```

4. **Create your `.env`.**

   ```bash
   cp .env.example .env
   ```

5. **Fill in the credentials.** Open `.env` and set the LiveKit, OpenAI and Deepgram values, and your Vobiz `OUTBOUND_TRUNK_ID`. Both `agent.py` and `make_call.py` call `load_dotenv(".env")` with a relative path, so `.env` must live in this directory and every command below must be run from here.

6. **Download the Silero VAD weights.** These are fetched on first use; you can warm the cache ahead of time so the first call is not delayed:

   ```bash
   python agent.py download-files
   ```

## Configuration

Every variable the code actually reads, and where it is read.

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `LIVEKIT_URL` | Yes | — | LiveKit server WebSocket URL, e.g. `wss://your-project.livekit.cloud`. Read explicitly by `make_call.py` and by the agents CLI when the worker registers. |
| `LIVEKIT_API_KEY` | Yes | — | LiveKit API key. Same two consumers. |
| `LIVEKIT_API_SECRET` | Yes | — | LiveKit API secret. Same two consumers. |
| `OPENAI_API_KEY` | Yes | — | Read by the `openai` plugin for both `openai.LLM(model="gpt-4o-mini")` and `openai.TTS(model="tts-1", voice="alloy")`. |
| `DEEPGRAM_API_KEY` | Yes | — | Read by the `deepgram` plugin for `deepgram.STT(model="nova-3", language="multi")`. |
| `OUTBOUND_TRUNK_ID` | Yes | — | LiveKit outbound SIP trunk ID (`ST_…`) for your Vobiz trunk. Read at module level in `agent.py` and passed as `sip_trunk_id` to `CreateSIPParticipantRequest`. |
| `AMD_SILENCE_TIMEOUT` | No | `4.0` | Seconds to wait for the first speech before assuming voicemail. Parsed with `float()` in `agent.py`, so it must be a number. |
| `VOICEMAIL_MESSAGE` | No | `Hello, this is Vobiz calling. We wanted to follow up with you. Please call us back at your convenience. Thank you, goodbye.` | The text `VoicemailAgent` is instructed to deliver verbatim on the machine path. |
| `VOBIZ_SIP_DOMAIN` | No | — | Your Vobiz SIP domain, e.g. `xxxx.sip.vobiz.ai`. Present in `.env.example` as a record of the trunk you configured; the sample code does not read it, because the domain is already baked into the LiveKit trunk referenced by `OUTBOUND_TRUNK_ID`. |

`.env` is listed in `.gitignore`. Keep it that way.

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

### Customising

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

## Troubleshooting

| Symptom | Likely cause | Fix |
|---------|--------------|-----|
| `make_call.py` prints `ERROR: Missing LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET in .env` | `load_dotenv(".env")` resolves relative to the current working directory, so the file was not found. | Run the script from the repository directory and confirm `.env` exists there (`cp .env.example .env`). |
| `ERROR: Phone number must start with + (E.164 format)` | `make_call.py` validates the argument before dispatching. | Pass the full international form, e.g. `--to +15550003333`. |
| Agent log shows `Machine detection requires a phone_number in job metadata.` and the job shuts down | The dispatch carried no `phone_number`. `entrypoint()` reads it from `ctx.job.metadata`. | Dispatch with `make_call.py`, which sets `metadata=json.dumps({"phone_number": phone})`. A dispatch created by hand must include the same key. |
| The call is never placed, or fails at `create_sip_participant` | `OUTBOUND_TRUNK_ID` is unset, belongs to another project, or the Vobiz trunk does not permit the destination. | Confirm the `ST_…` ID in the LiveKit project you are connected to, and check the destination is allowed on your Vobiz trunk. See [Vobiz outbound trunks](https://docs.vobiz.ai/platform/sip/outbound-trunks). |
| A live person is repeatedly labelled `MACHINE` | The silence window expired before they spoke. The timeout starts when the session starts, which is before the destination answers, so ring time counts against it. | Raise `AMD_SILENCE_TIMEOUT` (6.0 is a reasonable starting point for slow-ringing destinations). |
| A voicemail greeting is labelled `HUMAN` | Short, informal greetings such as "Hi, it's Sam, leave a message" read as conversational to the classifier. | Add the phrasing you are seeing to the `MACHINE indicators` list in `MachineDetectionAgent`'s instructions, or replace the classifier as shown under Customising. |
| Log shows `AMD classification failed (…) — defaulting to HUMAN` | The one-shot classification call raised — usually an invalid or rate-limited `OPENAI_API_KEY`, or a plugin version whose chat context API differs from the call in `_classify_and_route()`. | Check the key and your OpenAI quota, and confirm the installed `livekit-agents` version matches the `>=1.5.0` floor in `requirements.txt`. |
| The voicemail message is cut off partway | `VoicemailAgent.on_enter()` waits a fixed 2 seconds after `generate_reply()` before `ctx.shutdown()`. A long message can outlast that. | Shorten `VOICEMAIL_MESSAGE`, or increase the `asyncio.sleep(2)` in `VoicemailAgent.on_enter()`. |
| Worker starts but no dispatch ever arrives | The `agent_name` in `WorkerOptions` and the one in `make_call.py` must match, and both processes must point at the same LiveKit project. | Both are `machine-detection` as shipped. If you rename one, rename the other, and confirm both `.env` files hold the same `LIVEKIT_URL`. |

## Security notes

- **Credentials live only in `.env`.** It is covered by `.gitignore`; `.env.example` holds placeholders only. Never commit a filled-in `.env`, and rotate any key that reaches a commit.
- **Called numbers appear in logs and room names.** `make_call.py` builds the room name from the destination number, and `agent.py` logs the number it dials. Both end up in LiveKit's records. Treat those as personal data and apply the same retention rules you would to any call log.
- **Transcripts pass through third parties.** The first utterance is transcribed by Deepgram and sent to OpenAI for classification. On the human path the whole conversation follows the same route. Confirm this is compatible with your obligations before dialling real customers.
- **Leaving a voicemail is a recording of your message on someone else's system.** Keep `VOICEMAIL_MESSAGE` free of account numbers, balances, or anything else you would not want played aloud to whoever has access to that mailbox.
- **Outbound dialling is regulated.** Calling hours, consent, and disclosure requirements vary by jurisdiction. `HumanAnswerAgent` is instructed to identify itself as an AI assistant on answer; keep that behaviour.

## Roadmap

> Planned improvements to this example. Ideas and pull requests are welcome —
> open an issue to discuss anything here.

- [ ] Start the detection window on answer rather than at session start, so ring time no longer counts against `AMD_SILENCE_TIMEOUT`.
- [ ] Add beep detection on the machine path, so the message begins after the tone instead of a fixed moment.
- [ ] Emit a structured per-call outcome record (`human` / `machine` / `timeout`, transcript, duration) to stdout as JSON and optionally to a webhook, so campaign results can be aggregated.
- [ ] Persist outcomes to a store instead of leaving them in the process — the `_classified` flag and everything around it are in-memory and vanish when the job ends.
- [ ] Make the voicemail drain adaptive by waiting on the TTS completion event rather than `asyncio.sleep(2)`.
- [ ] Add a pluggable classifier interface so an external AMD service can be swapped in through configuration rather than a code edit.
- [ ] Add unit tests for `_handle_result()` covering both labels, the timeout path, and the single-outcome guard; there are none today.

## Related examples

- [LiveKit-Vobiz-Outbound](https://github.com/vobiz-ai/LiveKit-Vobiz-Outbound) — the plain outbound calling agent this example builds on, without the detection step.
- [Livekit-Vobiz-All-feature-Example](https://github.com/vobiz-ai/Livekit-Vobiz-All-feature-Example) — transfer, IVR, AMD, recording and webhooks combined in one agent.

## Contributing

Issues and pull requests are welcome. Before opening a pull request:

```bash
source .venv/bin/activate
pip install -r requirements.txt
python -m compileall agent.py make_call.py    # syntax check
python agent.py console                       # smoke-test the conversation locally
```

Please keep changes scoped to one concern, avoid committing anything from `.env`, and mask any real phone numbers in examples and log excerpts.

## References

- [LiveKit Agents — voice AI overview](https://docs.livekit.io/agents/voice-ai/overview/)
- [LiveKit — Python API reference](https://docs.livekit.io/reference/python/livekit/agents/)
- [Vobiz + LiveKit integration guide](https://docs.vobiz.ai/integrations/livekit)
- [Vobiz SIP trunking overview](https://docs.vobiz.ai/platform/sip/overview)
- [Vobiz outbound trunks](https://docs.vobiz.ai/platform/sip/outbound-trunks)

## License

Released under the [MIT License](./LICENSE) © Vobiz.

MIT is permissive: you may use, modify, and redistribute this code, including in
closed-source commercial products, provided the copyright notice and licence text
are retained. There is no warranty. If your organisation needs a different
licensing arrangement, contact [piyush@vobiz.ai](mailto:piyush@vobiz.ai).

## Built by Team Vobiz

[Vobiz](https://vobiz.ai) is a programmable voice and SIP-trunking platform for
voice APIs, SIP trunking, and AI voice agents. This repository is built and
maintained by the Vobiz team.

**Maintainer:** Piyush Sahoo — [piyush@vobiz.ai](mailto:piyush@vobiz.ai) · [LinkedIn](https://www.linkedin.com/in/piyush-s713/)

Questions, or want to talk through an integration? Open an issue on this repo,
or reach out directly at [piyush@vobiz.ai](mailto:piyush@vobiz.ai).

**Useful links:** [Docs](https://docs.vobiz.ai) · [API reference](https://docs.vobiz.ai/api-reference) · [Sign up](https://vobiz.ai)
