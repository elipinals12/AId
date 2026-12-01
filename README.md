# AId

A small, free AI helper that runs entirely on your own computer. It stays on top of other windows and is made for people who find computers hard. Works on Windows, macOS and Linux. No account needed, and after the first download nothing is sent over the internet.

## Using it

- Type a question and press **Send**, or press **Talk** and speak. After 5 seconds of quiet, AId counts down and sends it for you. Words show up while you talk.
- **Show my screen**: one click takes a screenshot and adds it to your next question so AId can see what you see. Screenshots are saved in `Pictures/AId`.
- Answers stream into the chat (AI in red on the left, you in black on the right) and are read aloud in a natural voice, English or Spanish.
- AId remembers the conversation. **New chat** starts fresh.
- AId can offer to type text or press shortcuts for you. Nothing happens until you press **Yes, do it** on the confirm card.
- **Type it for me** types the last answer wherever you click. **Stop** stops the answer and the voice.
- The window takes the full height of one side of the screen. Use the arrow button to flip sides, and drag the edge to change the width.

**Settings** has "Read answers out loud" and text size (Small, Normal, Large, Extra large). **Advanced** has the AI model picker.

## Install

Download the file for your computer from the Releases page and open it. On first launch AId copies itself to the normal place for apps, adds a shortcut, and reopens from there. Opening a newer download later updates it in place.

| OS | Download | First run | Installs to |
|---|---|---|---|
| Windows | `AId.exe` | double-click. If SmartScreen shows a warning: More info, then Run anyway | `%LOCALAPPDATA%\Programs\AId`, with Desktop and Start-menu shortcuts |
| macOS (Apple Silicon) | `AId-macos.zip` | unzip, then open AId. If macOS blocks it: System Settings, Privacy & Security, Open Anyway | `/Applications` (or `~/Applications`) |
| Linux | `AId-linux.tar.gz` | extract, then double-click `AId` | `~/.local/bin/AId`, with menu and Desktop entries |

The first launch also downloads the AI model, which can be several GB. The status line shows the percentage, and interrupted downloads resume. Opening AId a second time just brings the existing window to the front.

## Models

One model handles both text and screenshots, so the screen button works instantly with no model swap. AId picks the biggest size that fits your computer while keeping at least 4 GB, or a quarter of RAM if that is more, free for the browser and other apps.

| Size | Model | Roughly needs |
|---|---|---|
| Small | Qwen2.5-VL 3B | 5 GB |
| Medium | Qwen2.5-VL 7B | 8 GB |
| Large | Qwen2.5-VL 32B | 25 GB |
| Huge | Qwen2.5-VL 72B | 55 GB |

- With a GPU (NVIDIA VRAM, or Apple Silicon unified memory), AId picks the biggest model that fits there. Without one it stops at Medium, because bigger models are too slow on a CPU.
- If a model fails to load or there isn't enough disk space, AId falls back to the next smaller one.
- To choose a model yourself, go to Settings, then Advanced.
- Speed: while you type or talk, AId already reads your question, and the conversation so far stays cached, so text replies start almost at once. Questions with a screenshot take longer on a CPU, because the model has to look at the whole picture.

Everything runs locally. The models are 4-bit GGUF files run through llama.cpp. Speech-to-text is faster-whisper (multilingual). The voice is Kokoro (about 350 MB, downloaded once), with the OS's built-in voice as a fallback.

Settings and models are stored here:

- Windows: `%LOCALAPPDATA%\AId`
- macOS: `~/Library/Application Support/AId`
- Linux: `~/.config/AId` and `~/.local/share/AId`

## Run from source

Requires Python 3.10 or newer.

```
pip install -r requirements.txt
python main.py
```

For NVIDIA GPU speed, install llama-cpp-python with `CMAKE_ARGS="-DGGML_CUDA=on"` first. Release builds are CPU-only on Windows and Linux, and use Metal on macOS.

## Build

To build locally, run `pip install pyinstaller && python build.py`. The output goes to `dist/`. To publish a release, push a tag such as `v0.2.0`, and CI builds all three files.

## Notes

- Linux: typing and screenshots need X11, because Wayland blocks both. Voice input needs `libportaudio2`.
- macOS: allow Microphone, Accessibility (for typing) and Screen Recording (for Show my screen) when asked.
