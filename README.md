# porcaria

Porcaria captures speech with Parakeet, optionally processes the transcript with llama.cpp or OpenRouter, and delivers it to the clipboard, a quick note, a task manager or Kokoro speech synthesis. The CLI talks to a long-lived daemon over a Unix socket.

## Install

Run one of these commands from the repository root.

```sh
# GPU workstation with local speech
uv tool install '.[parakeet,kokoro]'

# CPU laptop with local speech and OpenRouter
uv tool install --torch-backend cpu '.[parakeet,kokoro]'

# Text-only cleanup and task commands
uv tool install .
```

OpenRouter uses the bundled HTTP client. Voice capture requires ffmpeg and a working PulseAudio or PipeWire source. Parakeet and Kokoro download their models on first use.

## First-run setup

The default `home` profile runs all models locally. For a laptop, set up the [travel profile](#travel-profile) before starting the daemon. Text-only use can skip `serve all`.

```sh
porcaria config edit                # seed + open ~/.config/porcaria/config.toml in $EDITOR
porcaria daemon start               # background daemon (UDS at $XDG_RUNTIME_DIR/porcaria/)
porcaria serve all --model small    # start the active profile’s local servers
porcaria status                     # confirm providers + servers are healthy
```

To tear everything down: `porcaria serve all --stop`. For a one-key toggle suitable for a Hyprland bind, use `porcaria serve all --toggle` (see the keybind section below).

If the daemon is running, use `porcaria daemon reload` after each config edit.

## Cheat-sheet

| Command                                        | What it does                                                       |
|------------------------------------------------|--------------------------------------------------------------------|
| `porcaria dictate`                             | Toggle recording → transcribe → clipboard                          |
| `porcaria dictate --clean`                     | Toggle recording → transcribe → LLM-polish → clipboard             |
| `porcaria dictate --sinks note`                | Toggle recording → transcribe → quick-note file (no clipboard)     |
| `porcaria dictate --sinks clipboard,note`      | Send the transcript to both clipboard and a quick-note file        |
| `porcaria dictate --sinks speaker`             | Read the transcript back aloud through the speakers                |
| `porcaria dictate --route ask --sinks clipboard,speaker` | Ask the active LLM, copy its answer and read it aloud |
| `porcaria dictate --route task`                | Toggle recording → voice-command the task CLI (fazerei)            |
| `porcaria transcribe clip.wav`                 | Transcribe an existing WAV through the active ASR                  |
| `porcaria speak "hello world"`                 | Synthesize + play speech through the speakers                      |
| `porcaria speak "hello" --out /tmp/hi.wav`     | Save synthesized audio to a file                                   |
| `porcaria clean --in notes.txt`                | Run text through the LLM cleanup pass                              |
| `porcaria task "add pay rent to personal"`     | Execute a voice-style command without audio capture                |
| `porcaria status`                              | Active profile, local server health and OpenRouter key readiness                      |
| `porcaria serve all --model small` / `--model large` | Start local services. On home, pick Qwen3-4B or gpt-oss-120b. |
| `porcaria serve all --stop`                    | Stop all local model servers                                       |
| `porcaria serve all --toggle`                  | Start if stopped, stop if running — the one-keybind behaviour       |
| `porcaria daemon {start,stop,status,reload}`   | Daemon lifecycle                                                   |
| `porcaria config {show,path,edit,validate,defaults}` | Config inspection + editing                                  |

## Hyprland keybinds

Recommended Hyprland keybinds:

| Keybind           | Command                                     |
|-------------------|---------------------------------------------|
| Super+Alt+D       | `porcaria dictate`                          |
| Super+Alt+Shift+D | `porcaria dictate --clean`                  |
| Super+Alt+S       | `porcaria dictate --route ask --sinks clipboard,speaker` |
| Super+Alt+V       | `porcaria dictate --route task`             |
| Super+Alt+P       | `porcaria dictate --route secret`            |
| Super+Alt+N       | `porcaria dictate --sinks note`             |
| Super+Alt+Shift+N | `porcaria dictate --clean --sinks note,clipboard` |
| Super+Alt+L       | `porcaria serve all --toggle --model small` |
| Super+Alt+Shift+L | `porcaria serve all --toggle --model large` |

Paste into `~/.config/hypr/hyprland.conf`:

```
bind = SUPER_ALT,       D, exec, porcaria dictate
bind = SUPER_ALT_SHIFT, D, exec, porcaria dictate --clean
bind = SUPER_ALT,       S, exec, porcaria dictate --route ask --sinks clipboard,speaker
bind = SUPER_ALT,       V, exec, porcaria dictate --route task
bind = SUPER_ALT,       P, exec, porcaria dictate --route secret
bind = SUPER_ALT,       N, exec, porcaria dictate --sinks note
bind = SUPER_ALT_SHIFT, N, exec, porcaria dictate --clean --sinks note,clipboard
bind = SUPER_ALT,       L, exec, porcaria serve all --toggle --model small
bind = SUPER_ALT_SHIFT, L, exec, porcaria serve all --toggle --model large
```

### How the keybinds behave

Press **Super+Alt+D** to start recording. The shortcut you use to stop determines what happens.

- **Super+Alt+S** asks the active LLM to respond. Try “Why does bread rise?” Kokoro reads the answer aloud and the same answer goes to the clipboard. Each recording starts a fresh conversation.
- **Super+Alt+D** copies the transcript. **Super+Alt+Shift+D** polishes the wording first.
- **Super+Alt+V** runs a Fazerei command and reads out task query results.

For a literal read-back, stop with `porcaria dictate --sinks clipboard,speaker`.

**Server toggles** start the local services for the active profile when all are down and stop those services if any is up. On `home`, the model flag chooses the llama.cpp size at startup. On `travel`, either binding toggles only Parakeet and Kokoro. A running standalone llama.cpp server for passwords stays up. Explicit `serve all --stop` stops all supervised services.

Waybar can read `$XDG_RUNTIME_DIR/porcaria/status.json`. Use `profile.llm` to select between `servers.llamacpp.ok` and `servers.openrouter.configured`. The latter only checks the local credential. Status refreshes never call OpenRouter.

### Routes vs sinks

- **`--route NAME`** chooses how to process the recording. `default` sends the transcript to the sinks, optionally polished with `--clean`. `ask` sends the LLM's answer instead. `task` executes a Fazerei command. `secret` uses a local model to select an allowed `pass` entry and only copies that password to the clipboard. The secret route rejects `--sinks`.

  > **TODO — multiple task backends.** The task route currently hard-codes fazerei, so its desktop notifications ("Task complete" / "Task failed") don't name the underlying tool. When a second task backend lands, make those summaries descriptive (e.g. "Fazerei: task complete" / "Todoist: task complete") — mostly by pushing the backend name through `_handle_fazerei` in `src/porcaria/pipeline/dictate.py` or introducing per-backend notify wrappers.
- **`--sinks LIST`** chooses where the text goes. `clipboard` copies it, `note` saves a quick note, and `speaker` reads it aloud. Combine them with commas as in `--sinks clipboard,note`.

For example, `--route task --sinks note` runs the command AND saves the raw utterance to a note for audit. Defaults: `--route default --sinks clipboard`.

## Pipe examples

Every command reads/writes plain text where possible, so you can chain them:

```sh
# Transcribe a file, then LLM-polish it
porcaria transcribe interview.wav | porcaria clean

# Speak the output of a shell command
echo "build complete" | porcaria speak -

# Pipe synthesized audio into an alternative player
porcaria speak "hello" --stdout | pw-play -

# Save a voice memo to a specific file
porcaria speak "reminder: call alex tomorrow" --out /tmp/memo.wav

# Run a voice-style command with no microphone (for scripting/testing)
porcaria task "mark 42 done"

# Transcribe a file and send the text into the task executor
porcaria transcribe voice-note.wav | xargs -0 porcaria task
```

`dictate`, `transcribe`, `clean`, and `task` all accept `-` where a path/text argument is expected, so stdin composition Just Works.

## Run the daemon under systemd

Skip the "did I forget to start the daemon?" step by letting systemd manage it. Drop this into `~/.config/systemd/user/porcaria.service`:

```ini
[Unit]
Description=porcaria voice-AI daemon
After=default.target

[Service]
Type=simple
ExecStart=%h/.local/bin/porcaria daemon start --foreground
Restart=on-failure
RestartSec=2

[Install]
WantedBy=default.target
```

Then:

```sh
systemctl --user daemon-reload
systemctl --user enable --now porcaria.service
journalctl --user -u porcaria.service -f    # tail the logs
```

## Config recipes

Edits go in `~/.config/porcaria/config.toml` (created by `porcaria config edit`). The full schema lives in `src/porcaria/config/defaults.toml`; every field there can be overridden.

### Travel profile

Put the raw OpenRouter key on one line in `$XDG_CONFIG_HOME/openrouter/api-key` (normally `~/.config/openrouter/api-key`). Use permissions `700` on the directory and `600` on the file. The daemon reads it for each request, so rotating the file needs no restart. The key never belongs in the TOML file.

Set `OPENROUTER_API_KEY_FILE` in the daemon's environment for a different path. If the default file is absent, Porcaria falls back to the variable named by `api_key_env` (default `OPENROUTER_API_KEY`). An explicit path must work. Environment changes require a daemon restart.

For a new install, set `active_profile = "travel"` at the top of the config. Older generated configs may still select Whisper, OpenAI TTS or Claude. Update those existing sections to match the following settings.

```toml
active_profile = "travel"

[profiles.travel]
asr = "parakeet"
tts = "kokoro"
llm = "openrouter"
sinks = ["clipboard"]

[servers.parakeet]
device = "auto"  # uses CUDA when available and CPU otherwise

[llm.openrouter]
model = "deepseek/deepseek-v4.1-flash-1214"
share_task_data = false
```

Run `porcaria daemon reload` after editing. Restart Parakeet if you changed its device. Try `echo "hello world" | porcaria clean` to test the text path. Each model request may incur a charge. Porcaria requests latency-based routing, zero data retention endpoints and disabled reasoning.

- Plain dictation and speech playback stay local. `--clean` sends the transcript to OpenRouter and delivers the raw transcript if cleanup fails. `porcaria clean` reports errors directly.
- `--route ask` sends the current transcript and a short voice-assistant prompt to OpenRouter. It has no conversation history, web access, task data or tools. If the request fails, Porcaria reports the error and leaves the clipboard untouched.
- `porcaria task` and `dictate --route task` send the request text and date context. By default, Porcaria keeps the existing task list and results local. Use numeric IDs for edits, completion and deletion. Name searches can use `list --search`. Local Kokoro can read the query output aloud.
- Set `share_task_data = true` only if you want the full task list sent with each task request for matching by name. This also enables OpenRouter summaries of spoken query results.
- `porcaria secret` and `dictate --route secret` always require local llama.cpp. Start it separately with `porcaria serve llm --model small` when travelling. Secret dictation requires local Parakeet. Neither route sends password entry names to OpenRouter.

**Record from a specific PulseAudio source**:

```toml
[capture]
pulse_source = "alsa_input.pci-0000_00_1f.3.analog-stereo"   # see `pactl list short sources`
```

After any edit: `porcaria daemon reload`.

`PORCARIA_PROFILE`, `PORCARIA_ASR`, `PORCARIA_TTS`, `PORCARIA_LLM`, `PORCARIA_LLM_URL`, etc. work as env overrides for one-off runs.

## Troubleshooting

| Symptom                                                           | Fix                                                                                      |
|-------------------------------------------------------------------|------------------------------------------------------------------------------------------|
| `porcaria speak "hi"` dumps binary to the terminal                | Upgrade — `speak` now plays by default on a TTY. Use `--stdout` to force pipe mode.      |
| `daemon not running; …subcommand requires the daemon`             | `porcaria daemon start` (or enable the systemd unit above).                              |
| `transcribe` hangs or returns empty text                          | `porcaria serve asr` to restart Parakeet; check `porcaria status` and daemon.log.        |
| `serve all` reports `ModuleNotFoundError: kokoro_onnx` / `torch`  | Porcaria auto-detects `~/.local/share/uv/tools/{kokoro-tts,nano-parakeet}/bin/python`. If yours live elsewhere, set `[servers.kokoro] python_executable = "..."` and `[servers.parakeet] python_executable = "..."` in config.toml. |
| My `config edit` didn't take effect                               | Run `porcaria daemon reload` — the daemon caches provider clients until reloaded.        |
| `no audio player found`                                           | Install one of: `pw-play` (pipewire), `ffplay` (ffmpeg), `paplay` (pulseaudio).          |
| `porcaria daemon status` says `ipc_ok: false`                     | Stale socket. `porcaria daemon stop`, delete `$XDG_RUNTIME_DIR/porcaria/ipc.sock`, start again. |

Daemon log lives at `$XDG_RUNTIME_DIR/porcaria/daemon.log` (usually `/run/user/$UID/porcaria/daemon.log`). Set `PORCARIA_TIMING=1` before starting the daemon to get per-stage timing logs in `pipeline.dictate`.

## Config reference

`~/.config/porcaria/config.toml` — see `src/porcaria/config/defaults.toml` for the full schema. Env overrides: `PORCARIA_PROFILE`, `PORCARIA_ASR`, `PORCARIA_TTS`, `PORCARIA_LLM`, `PORCARIA_LLM_URL`, etc.
