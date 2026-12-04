# Room Voice Engine

An always-on, **fully local** voice assistant for the bedroom workspace. It runs
in the background with a microphone and speaker, can **become anyone you
describe**, speaks in a **voice you design (or clone)**, learns **your voice**
through fine-tuning, and exposes a local API so Home Assistant and your future
AIs can plug into it.

No Sarvam, OpenAI or any other cloud API. After a one-time model download it
works with the internet unplugged.

```
 mic ─► wake word ─► end-of-speech ─► Whisper STT ─► commands? ─► Home Assistant? ─► persona LLM ─► Kokoro/XTTS ─► speaker
       (openWakeWord)  (WebRTC VAD)   (your fine-tune)  (become/switch)  (device control)   (Ollama)    (persona voice)
                                                         ▲
                     local API :8765 (HTTP + WebSocket) ─┘  ◄── Home Assistant, scripts, other AIs, dashboards
```

| Piece | Local model | Why this one |
|---|---|---|
| Wake word | openWakeWord (`hey_jarvis` built-in, or train your own) | Tiny, CPU-only, custom wake words possible |
| Speech-to-text | faster-whisper `small` int8 → your fine-tuned model | Handles Indian-accented English + Hinglish; fine-tunable |
| Brain | Ollama (`qwen3.5:2b` already installed; `qwen3:4b`/`gemma3:4b` for smarter) | Local, streams tokens so speech starts early |
| Voice | Kokoro-82M (ONNX), 20+ voices, blendable per persona | Real-time on a CPU laptop |
| Voice cloning (optional) | XTTS v2 | Custom voice from a 10–30 s clip; slow on CPU |

Built from your earlier projects: the spoken-output rules and the
sentence-safe speech cleanup come from **sarvam-voice-agent**. The "personal
dictionary + corrections" idea comes from **heykivi**, and its semantic memory is
the natural next module to port (see Roadmap).

## Quick start (Windows)

```powershell
cd C:\Users\nipun\OneDrive\Desktop\Projects\room-voice-engine
powershell -ExecutionPolicy Bypass -File scripts\install.ps1        # venv in %USERPROFILE%\.room-voice-engine
$py = "$env:USERPROFILE\.room-voice-engine\venv\Scripts\python.exe"
& $py scripts\download_models.py                                     # ~0.9 GB, one time
ollama pull qwen3.5:2b                                               # already installed on this laptop
& $py -m voice_engine say "Hello, I am working." --persona aria      # test the speaker
& $py -m voice_engine chat                                           # type to it; it answers out loud
& $py -m voice_engine run                                            # always-on: say "Hey Jarvis..."
powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1   # start at every logon
```

Models, the virtual environment and your recordings live in
`%USERPROFILE%\.room-voice-engine`, **not** in OneDrive, so gigabytes don't sync.

## Becoming anyone (personas)

Say any of these after the wake word:

| You say | What happens |
|---|---|
| "Become a grumpy pirate captain" / "Act like my strict gym coach" / "Pretend to be a 1950s radio host" | The LLM designs the character (name, personality, greeting), picks a matching voice, **saves** it to `personas/custom/`, and switches to it |
| "Switch to coach" / "Talk to Alfred" | Switch to an existing persona |
| "Who can you be?" · "Who are you?" | List personas / describe the current one |
| "Go back to normal" | Back to the default (Aria) |
| "Forget this conversation" | Clear the current persona's memory |
| "Stop" | Stop talking (or say the wake word mid-sentence to interrupt) |

Each persona has its **own conversation history**, so characters never bleed
into each other. That was the bug in sarvam-voice-agent, now fixed there too.

Hand-written personas are YAML files in `personas/`:

```yaml
id: coach
name: Coach
prompt: |
  You are Coach, a high-energy but kind productivity coach...
voice:
  backend: kokoro
  kokoro_voice: "am_fenrir:0.7,am_michael:0.3"   # blend voices to design a new one
  speed: 1.1
  lang: en-us
temperature: 0.8
greeting: Let's go!
```

List voices with `python -m voice_engine voices`. `a*` = American, `b*` = British,
`h*` = Indian/Hindi; `f`/`m` = female/male. To **clone** a voice, see
`personas/cloned-voice.example.yaml.txt`. Only clone your own voice, or a voice whose
owner has agreed to it.

## Room Control dashboard

Open **http://127.0.0.1:8765** while the engine runs. One page for everything:

- **Lights & devices:** tap to toggle, slide to dim, scene buttons (Work, Focus, Relax,
  Good night, All off). Live state updates when voice or another app changes something.
- **AI assistant:** chat by typing, switch personas, "become anyone", stop or forget.
- **Audio:** microphone on/off (privacy), assistant voice volume, mic boost with a live
  level meter and wake-word score, and PC media keys (play/pause, next, volume) for
  Spotify, YouTube, VLC and so on.
- **Persona & voice designer:** edit any persona's character, blend two voices, set
  speed, accent and creativity, preview the voice, then save or use it now.
- **Live activity:** every wake, transcript, reply and device change.

To use it from your phone, set `api.host: 0.0.0.0`, set a `VOICE_ENGINE_TOKEN`,
and open `http://<laptop-ip>:8765`.

## Devices (lights, fans, sockets)

`devices.yaml` lists everything controllable. Each device uses a driver:
`virtual` (simulated, the default until hardware exists), `esphome` (the relay board
from `workspace/05-Relay-Board-Design.html`, firmware in
`workspace/smart-room/esphome/relay-board.yaml`), or `home_assistant`. Voice commands
work with any driver:

| Say | Does |
|---|---|
| "turn off the fan" · "fan band kar do" · "pankha band" | Ceiling fan off |
| "switch on the light" · "batti on kar de" | Ceiling light on |
| "dim the desk lamp to 30" | Desk lamp 30 % |
| "relax mode" · "work mode" · "all off" · "sab band kar do" | Scenes |
| "volume up" · "next song" · "pause" · "awaaz kam karo" | PC media keys |
| "what time is it" · "kitne baje hai" | Answered instantly, without the AI |

When the relay board is built, change those devices' `driver: virtual` to
`driver: esphome`, set `RELAY_BOARD_PASSWORD`, and call `POST /devices/reload` (or restart).

## Making it understand *your* voice

1. **Instant:** add the names and terms you use to `vocab/my_words.txt`, and the
   recogniser's repeat mistakes to `vocab/corrections.yaml`.
2. **Fine-tune (the real fix):**
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -Train
   & $py training\record_dataset.py          # read the prompts; 150–300 clips (20–40 min)
   & $py training\finetune_whisper.py        # LoRA on whisper-small, CPU, ~1.5–3 h
   ```
   It prints before/after word error rate and the path of your model. Put that
   path in `config.yaml → stt.model`. Record in the room, with the mic you'll
   actually use, at the distance you'll actually speak from. That matters more
   than the number of clips. Add your own Hinglish lines to `training/sentences.txt`.

## API (for Home Assistant and future AIs)

Base URL `http://127.0.0.1:8765` (interactive docs at `/docs`). Set
`VOICE_ENGINE_TOKEN` to require `Authorization: Bearer <token>`.

```powershell
curl -X POST localhost:8765/ask  -H "content-type: application/json" -d '{"text":"how should I plan my evening?"}'
curl -X POST localhost:8765/say  -H "content-type: application/json" -d '{"text":"CO2 is high, open the window","persona":"butler"}'
curl -X POST localhost:8765/personas/become -H "content-type: application/json" -d '{"prompt":"a calm Japanese tea master","voice":{"speed":0.9}}'
curl -X POST localhost:8765/personas/activate -H "content-type: application/json" -d '{"id":"coach"}'
```

`ws://127.0.0.1:8765/events` streams `wake`, `transcript`, `reply_sentence`,
`reply`, `state`, `persona` and `error` events. Other programs can react to what's said.

**Home Assistant → engine (announcements in a persona's voice):** add this to HA's `configuration.yaml`:
```yaml
rest_command:
  room_say:
    url: http://<laptop-ip>:8765/say
    method: POST
    content_type: application/json
    payload: '{"text": "{{ text }}", "persona": "{{ persona | default(''aria'') }}"}'
```
Then use `action: rest_command.room_say` with `data: {text: "...", persona: coach}` in
any automation, for example the stand-up reminder or the CO₂ alert. (Set `api.host: 0.0.0.0` and a token.)

**Engine → Home Assistant (voice control of the room):** set `home_assistant.enabled: true`
and the `HA_TOKEN` environment variable. "Turn off the ceiling light" and "set the AC to 25"
go to HA's own intent engine (including `workspace/smart-room` custom sentences).
Everything else goes to the persona.

## Performance on this laptop (measured 30 Nov 2026: i7-1165G7, 16 GB, no GPU)

| Step | Measured |
|---|---|
| Wake word "Hey Jarvis" | instant; score 1.00 on the phrase, 0.00 on normal speech |
| Whisper `small` int8, 2–3 s command | ~3.3–4 s (thread count and beam size made little difference) |
| qwen3.5:2b generation | ~10 tokens/s, with "thinking" off (on, it's 140 s per answer, so keep `think: false`) |
| First spoken chunk after you stop talking | ~4–7 s (first turn of a persona is slowest; later turns reuse Ollama's cache) |
| Kokoro voice, warmed up | 0.9× real time (faster than speech); the first call is ~2× slower, so the engine warms it at startup |
| Kokoro int8 model | 3× **slower** than the default on this CPU, so don't use `--int8` |

**Biggest speed-ups available**, in order:
1. `stt.model: base` saves ~2 s per command. Fine-tune `openai/whisper-base` to win back accuracy.
2. A standard (non-hybrid) model like `qwen3:1.7b` or `llama3.2:3b` with `llm.prefill: true`
   lets the persona prompt be cached in advance (~5 s off the first reply).
   `qwen3.5` is hybrid, so its cache only helps when a conversation continues.
3. Any NVIDIA GPU would make all of this near-instant.

**Microphone:** Windows' default mic on this laptop is the "Camo" virtual mic, which
is silent. `config.yaml` names the built-in "Microphone Array" explicitly. If you
plug in a USB or conference mic, run `python -m voice_engine devices` and update
`audio.input_device`.

## Roadmap

- Port heykivi's semantic memory (SQLite) so personas remember facts about you across days.
- Tool calling: timers, to-dos, notes, PC actions, all exposed by the API.
- Train a custom wake word ("Hey Aria") with openWakeWord's trainer.
- Speaker verification, so it only obeys your voice.
