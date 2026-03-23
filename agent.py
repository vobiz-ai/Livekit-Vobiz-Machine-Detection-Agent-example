"""
04 - Machine Detection Agent
=============================
Detects whether the answered call hit a live human or an answering machine /
voicemail system, then takes the appropriate action.

Detection approach:
  1. After the SIP call is answered, the agent listens silently for
     a configurable window (default 4 s).
  2. It analyzes the first speech segment:
       - Short silence or beep-pattern → voicemail
       - "Hello", "Hi", conversational turn → human
  3. Voicemail path: play a pre-recorded message and hang up.
  4. Human path: hand off to the normal OutboundAssistant.

This is a *heuristic / LLM-based* implementation that works without a
dedicated AMD (Automatic Machine Detection) service.  For production use
you can replace the LLM classification with a purpose-built AMD API call
and map the result to the same branching logic shown here.

LiveKit hooks used:
  - session.on("user_speech_committed")   – first real transcript
  - asyncio.wait_for with timeout         – silence detection
"""

import asyncio
import json
import logging
import os
from typing import Optional

from dotenv import load_dotenv
from livekit import agents, api
from livekit.agents import Agent, AgentSession, RoomInputOptions, llm
from livekit.plugins import deepgram, noise_cancellation, openai, silero

load_dotenv(".env")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("machine-detection")

OUTBOUND_TRUNK_ID = os.getenv("OUTBOUND_TRUNK_ID")

# How long (seconds) to wait for first speech before assuming voicemail
AMD_SILENCE_TIMEOUT = float(os.getenv("AMD_SILENCE_TIMEOUT", "4.0"))

# Voicemail message to leave when an answering machine is detected
VOICEMAIL_MESSAGE = os.getenv(
    "VOICEMAIL_MESSAGE",
    "Hello, this is Vobiz calling. We wanted to follow up with you. "
    "Please call us back at your convenience. Thank you, goodbye.",
)


# ---------------------------------------------------------------------------
# Human-answer agent (active conversation)
# ---------------------------------------------------------------------------

class HumanAnswerAgent(Agent):
    """
    Normal outbound conversation agent, activated after a human is detected.
    """

    def __init__(self) -> None:
        super().__init__(
            instructions="""
            You are a professional outbound voice assistant for Vobiz.

            The call has just been answered by a live person.

            Key behaviors:
            1. Introduce yourself clearly as an AI assistant from Vobiz.
            2. State the purpose of the call briefly.
            3. Ask if now is a good time to talk.
            4. Be concise and respectful of their time.
            5. If they ask to be called back, acknowledge and end the call politely.
            """
        )

    async def on_enter(self) -> None:
        await self.session.generate_reply(
            instructions=(
                "Greet the caller, introduce yourself as an AI assistant from Vobiz, "
                "and ask if now is a good time to talk."
            )
        )


# ---------------------------------------------------------------------------
# Voicemail agent
# ---------------------------------------------------------------------------

class VoicemailAgent(Agent):
    """
    Plays the voicemail message, then signals the session to end.
    """

    def __init__(self, ctx: agents.JobContext) -> None:
        super().__init__(
            instructions=(
                "You are leaving a voicemail. Deliver exactly the message given "
                "to you via on_enter() instructions and then say goodbye. "
                "Do not ad-lib or add extra content."
            )
        )
        self._ctx = ctx

    async def on_enter(self) -> None:
        await self.session.generate_reply(
            instructions=f"Leave this exact voicemail message verbatim: {VOICEMAIL_MESSAGE}"
        )
        # Give TTS time to finish, then close
        await asyncio.sleep(2)
        logger.info("Voicemail delivered — shutting down.")
        self._ctx.shutdown()


# ---------------------------------------------------------------------------
# Machine Detection logic
# ---------------------------------------------------------------------------

class MachineDetectionAgent(Agent):
    """
    Silent listener that classifies the answer as human or machine.
    Does NOT speak until a classification is made.
    """

    def __init__(self, ctx: agents.JobContext) -> None:
        super().__init__(
            instructions="""
            You are a silent classifier. You will receive the first thing
            the answered party says after picking up. Classify it as either
            HUMAN or MACHINE.

            HUMAN indicators:
            - Conversational greetings: "Hello?", "Hi", "Yes?", "Who is this?"
            - Background noise consistent with a live person
            - Short pauses then a spoken response

            MACHINE indicators:
            - Phrases like: "You have reached", "Please leave a message",
              "We are unable to take your call", "After the tone", "Beep"
            - Unusually formal or scripted greeting
            - Music or on-hold audio at pick-up

            Respond with EXACTLY one word: HUMAN or MACHINE
            """,
            # Silence the agent's voice output — we only want the LLM classification
            tts=None,
        )
        self._ctx = ctx
        self._classified = False

    async def on_enter(self) -> None:
        logger.info("AMD: listening for first speech (timeout=%.1fs)…", AMD_SILENCE_TIMEOUT)
        # Silence detection: if no speech arrives within the timeout, assume voicemail
        try:
            await asyncio.wait_for(self._wait_for_classification(), timeout=AMD_SILENCE_TIMEOUT)
        except asyncio.TimeoutError:
            logger.info("AMD: timeout — no speech detected → treating as voicemail")
            await self._handle_result("MACHINE")

    async def _wait_for_classification(self) -> None:
        """Block until a speech transcript arrives, then classify it."""
        first_transcript: asyncio.Future = asyncio.get_event_loop().create_future()

        @self.session.on("user_speech_committed")
        def _on_speech(msg):
            if not first_transcript.done():
                first_transcript.set_result(msg.transcript if hasattr(msg, "transcript") else str(msg))

        transcript = await first_transcript
        logger.info("AMD: first transcript = %r", transcript)
        await self._classify_and_route(transcript)

    async def _classify_and_route(self, transcript: str) -> None:
        """Ask the LLM to classify the transcript, then route."""
        try:
            response = await self.session.llm.chat(
                chat_ctx=llm.ChatContext().append(
                    role="system",
                    text=self.instructions or "",
                ).append(
                    role="user",
                    text=transcript,
                )
            ).collect()
            label = (response.text or "HUMAN").strip().upper()
        except Exception as exc:
            logger.warning("AMD classification failed (%s) — defaulting to HUMAN", exc)
            label = "HUMAN"

        logger.info("AMD result: %s", label)
        await self._handle_result(label)

    async def _handle_result(self, label: str) -> None:
        if self._classified:
            return
        self._classified = True

        if "MACHINE" in label:
            logger.info("AMD → voicemail path")
            self.session.update_agent(VoicemailAgent(self._ctx))
        else:
            logger.info("AMD → human path")
            self.session.update_agent(HumanAnswerAgent())


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

async def entrypoint(ctx: agents.JobContext):
    logger.info("Room: %s", ctx.room.name)

    phone_number: Optional[str] = None
    try:
        if ctx.job.metadata:
            phone_number = json.loads(ctx.job.metadata).get("phone_number")
    except Exception:
        pass

    if not phone_number:
        logger.error("Machine detection requires a phone_number in job metadata.")
        ctx.shutdown()
        return

    session = AgentSession(
        stt=deepgram.STT(model="nova-3", language="multi"),
        llm=openai.LLM(model="gpt-4o-mini"),
        tts=openai.TTS(model="tts-1", voice="alloy"),
        vad=silero.VAD.load(),
    )

    await session.start(
        room=ctx.room,
        agent=MachineDetectionAgent(ctx),
        room_input_options=RoomInputOptions(
            noise_cancellation=noise_cancellation.BVCTelephony(),
        ),
    )

    logger.info("Dialing %s …", phone_number)
    await ctx.api.sip.create_sip_participant(
        api.CreateSIPParticipantRequest(
            room_name=ctx.room.name,
            sip_trunk_id=OUTBOUND_TRUNK_ID,
            sip_call_to=phone_number,
            participant_identity=f"sip_{phone_number}",
            wait_until_answered=True,
        )
    )
    logger.info("Call answered — AMD listening…")


if __name__ == "__main__":
    agents.cli.run_app(
        agents.WorkerOptions(
            entrypoint_fnc=entrypoint,
            agent_name="machine-detection",
        )
    )
