# LiveKit answering machine detection agent

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Vobiz docs](https://img.shields.io/badge/Vobiz-docs-E83C00.svg)](https://www.vobiz.ai/docs/examples/livekit-vobiz-machine-detection-agent-example)

Find out whether a person or a voicemail machine answered an outbound call before your LiveKit AI agent says anything, and take a different action for each.

**Built with:** Python, LiveKit Agents, a Vobiz outbound SIP trunk, OpenAI `gpt-4o-mini` and `tts-1`, Deepgram `nova-3`

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/how-it-works-dark.svg">
  <img src="./assets/how-it-works-light.svg" alt="The agent dials out through Vobiz and listens without speaking; the first words are classified as a person or a machine, and a different agent takes over for each.">
</picture>

1. The worker dials the number through your Vobiz trunk, and the first agent listens without speaking.
2. The phone network rings the phone, and a person or a voicemail machine answers.
3. The first words are spoken: a greeting from a person, or a voicemail message.
4. The phone network carries the audio through Vobiz to the agent. Deepgram transcribes the first words, and `gpt-4o-mini` labels them HUMAN or MACHINE. Silence past `AMD_SILENCE_TIMEOUT` counts as MACHINE.
5. For a person, `HumanAnswerAgent` starts the conversation. For a machine, `VoicemailAgent` leaves `VOICEMAIL_MESSAGE` and ends the call.

> [!NOTE]
> The silence timer starts while the call is still ringing, so ring time counts against it. If people who answer slowly are labeled `MACHINE`, raise `AMD_SILENCE_TIMEOUT` (6 seconds is a good start).

## Before you start

- Python 3.10 or newer.
- A [LiveKit Cloud](https://cloud.livekit.io) project, or a self-hosted LiveKit server.
- A Vobiz outbound SIP trunk, and a LiveKit outbound trunk (`ST_…`) that points at it. See [LiveKit and Vobiz: real-time AI calls on SIP](https://www.vobiz.ai/docs/integrations/livekit).
- An OpenAI API key and a Deepgram API key.
- One number you'll answer and one that goes to voicemail, to test both paths.

No tunnel or public URL is needed: the worker connects out to LiveKit.

## Run it

### 1. Clone the repo

```bash
git clone https://github.com/vobiz-ai/Livekit-Vobiz-Machine-Detection-Agent-example.git
cd Livekit-Vobiz-Machine-Detection-Agent-example
```

### 2. Install the dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python agent.py download-files
```

The last command downloads the Silero VAD model, so the first call isn't delayed.

### 3. Configure

```bash
cp .env.example .env
```

Fill in `.env` with the variables under [Configuration](#configuration). Run every command from the repo folder: the scripts load `.env` from the current directory.

### 4. Start the agent worker

```bash
python agent.py start
```

The worker registers with LiveKit as `machine-detection`. Leave it running.

### 5. Place a call

In a second terminal, in the same folder:

```bash
python make_call.py --to +91XXXXXXXXXX
```

The number must be in E.164 format, starting with `+`. For inbound calls, route a Vobiz number to a LiveKit inbound trunk with a dispatch rule for `machine-detection` instead.

### 6. Test it

Call a phone you'll answer and say "Hello?": the agent introduces itself and asks if now is a good time. Call a number that goes to voicemail: the agent leaves the voicemail message and hangs up.

## Configuration

| Variable | Required | Default | Description |
|---|---|---|---|
| `LIVEKIT_URL` | Yes | None | LiveKit project URL, such as `wss://your-project.livekit.cloud`. |
| `LIVEKIT_API_KEY` | Yes | None | LiveKit API key. |
| `LIVEKIT_API_SECRET` | Yes | None | LiveKit API secret. |
| `OPENAI_API_KEY` | Yes | None | Used for the LLM (`gpt-4o-mini`) and speech (`tts-1`). |
| `DEEPGRAM_API_KEY` | Yes | None | Used for speech-to-text (`nova-3`). |
| `OUTBOUND_TRUNK_ID` | Yes | None | The LiveKit outbound trunk ID (`ST_…`) that points at your Vobiz trunk. |
| `AMD_SILENCE_TIMEOUT` | No | `4.0` | Seconds to wait for the first words before treating the call as a machine. |
| `VOICEMAIL_MESSAGE` | No | A short callback message | What the agent says to a voicemail machine. |

## Troubleshooting

| Problem | Likely cause | Fix |
|---------|--------------|-----|
| `make_call.py` prints `ERROR: Missing LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET in .env` | `load_dotenv(".env")` resolves relative to the current working directory, so the file was not found. | Run the script from the repository directory and confirm `.env` exists there (`cp .env.example .env`). |
| `ERROR: Phone number must start with + (E.164 format)` | `make_call.py` validates the argument before dispatching. | Pass the full international form, e.g. `--to +15550003333`. |
| Agent log shows `Machine detection requires a phone_number in job metadata.` and the job shuts down | The dispatch carried no `phone_number`. `entrypoint()` reads it from `ctx.job.metadata`. | Dispatch with `make_call.py`, which sets `metadata=json.dumps({"phone_number": phone})`. A dispatch created by hand must include the same key. |
| The call is never placed, or fails at `create_sip_participant` | `OUTBOUND_TRUNK_ID` is unset, belongs to another project, or the Vobiz trunk does not permit the destination. | Confirm the `ST_…` ID in the LiveKit project you are connected to, and check the destination is allowed on your Vobiz trunk. See [Vobiz outbound trunks](https://www.vobiz.ai/docs/platform/sip/outbound-trunks). |
| A live person is repeatedly labeled `MACHINE` | The silence window expired before they spoke. The timeout starts when the session starts, which is before the destination answers, so ring time counts against it. | Raise `AMD_SILENCE_TIMEOUT` (6.0 is a reasonable starting point for slow-ringing destinations). |
| A voicemail greeting is labeled `HUMAN` | Short, informal greetings such as "Hi, it's Sam, leave a message" read as conversational to the classifier. | Add the phrasing you are seeing to the `MACHINE indicators` list in `MachineDetectionAgent`'s instructions, or replace the classifier as shown under Customizing. |
| Log shows `AMD classification failed (…) — defaulting to HUMAN` | The one-shot classification call raised — usually an invalid or rate-limited `OPENAI_API_KEY`, or a plugin version whose chat context API differs from the call in `_classify_and_route()`. | Check the key and your OpenAI quota, and confirm the installed `livekit-agents` version matches the `>=1.5.0` floor in `requirements.txt`. |
| The voicemail message is cut off partway | `VoicemailAgent.on_enter()` waits a fixed 2 seconds after `generate_reply()` before `ctx.shutdown()`. A long message can outlast that. | Shorten `VOICEMAIL_MESSAGE`, or increase the `asyncio.sleep(2)` in `VoicemailAgent.on_enter()`. |
| Worker starts but no dispatch ever arrives | The `agent_name` in `WorkerOptions` and the one in `make_call.py` must match, and both processes must point at the same LiveKit project. | Both are `machine-detection` as shipped. If you rename one, rename the other, and confirm both `.env` files hold the same `LIVEKIT_URL`. |

## Before you go to production

- **Credentials live only in `.env`.** It is covered by `.gitignore`; `.env.example` holds placeholders only. Never commit a filled-in `.env`, and rotate any key that reaches a commit.
- **Called numbers appear in logs and room names.** `make_call.py` builds the room name from the destination number, and `agent.py` logs the number it dials. Both end up in LiveKit's records. Treat those as personal data and apply the same retention rules you would to any call log.
- **Transcripts pass through third parties.** The first utterance is transcribed by Deepgram and sent to OpenAI for classification. On the human path the whole conversation follows the same route. Confirm this is compatible with your obligations before dialing real customers.
- **Leaving a voicemail is a recording of your message on someone else's system.** Keep `VOICEMAIL_MESSAGE` free of account numbers, balances, or anything else you would not want played aloud to whoever has access to that mailbox.
- **Outbound dialing is regulated.** Calling hours, consent, and disclosure requirements vary by jurisdiction. `HumanAnswerAgent` is instructed to identify itself as an AI assistant on answer; keep that behavior.

## Learn more

- [Docs page for this example](https://www.vobiz.ai/docs/examples/livekit-vobiz-machine-detection-agent-example)
- [Reference](./REFERENCE.md): the full call flow, file layout, endpoints and customization notes
- [Answering machine detection on Vobiz calls](https://www.vobiz.ai/docs/call/machine-detection): Vobiz's own answering machine detection on the Call API.
- [LiveKit all-in-one voice agent for Vobiz](https://github.com/vobiz-ai/Livekit-Vobiz-All-feature-Example): AMD plus triage, handoffs and transfers in one agent.
- [LiveKit outbound voice agent over Vobiz SIP](https://github.com/vobiz-ai/LiveKit-Vobiz-Outbound): start with a plain outbound agent.
- [LiveKit and Vobiz: real-time AI calls on SIP](https://www.vobiz.ai/docs/integrations/livekit): set up the Vobiz and LiveKit trunks.

## Support

- **A problem with this example:** [open an issue](https://github.com/vobiz-ai/Livekit-Vobiz-Machine-Detection-Agent-example/issues).
- **Your account, your numbers or a live call:** in the [Vobiz Console](https://console.vobiz.ai), click **Support** > **Submit a Ticket**. Include the call UUID and the time of the call. Never share your Auth Token.
- **Platform status:** [status.vobiz.ai](https://status.vobiz.ai)

## License

[MIT](./LICENSE) © Vobiz

**Maintainer:** Piyush Sahoo · [LinkedIn](https://www.linkedin.com/in/piyush-s713/)
