# AId

A small, free AI helper that runs entirely on your own computer. It stays on top of other windows and is made for people who find computers hard. Works on Windows, macOS and Linux. No account needed, and after the first download nothing is sent over the internet.

## Using it

- Type a question and press **Send**, or press **Talk**, speak, then press **Done talking**.
- Answers show up in the window and are read aloud in a natural voice (English or Spanish, picked to match the answer).
- AId remembers the whole conversation, so follow-up questions work. To start fresh, use Settings, then "Start a new conversation".
- **Type it for me**: after a 4-second countdown, AId types its last answer wherever you clicked.
- **Stop**: stops the answer and the voice.

The **Settings** window has "Read answers out loud", text size, and "Start a new conversation".
**Advanced** (folded inside Settings) has the Screen helper (beta) and the AI model picker.

## Install

Download the file for your computer from the Releases page and open it. On first launch AId copies itself to the normal place for apps, adds a shortcut, and reopens from there. Opening a newer download later updates it in place.

| OS | Download | First run | Installs to |
|---|---|---|---|
| Windows | `AId.exe` | double-click. If SmartScreen shows a warning: More info, then Run anyway | `%LOCALAPPDATA%\Programs\AId`, with Desktop and Start-menu shortcuts |
| macOS (Apple Silicon) | `AId-macos.zip` | unzip, then open AId. If macOS blocks it: System Settings, Privacy & Security, Open Anyway | `/Applications` (or `~/Applications`) |
| Linux | `AId-linux.tar.gz` | extract, then double-click `AId` | `~/.local/bin/AId`, with menu and Desktop entries |

The first launch also downloads the AI model, which can be several GB. The status line shows the percentage, and interrupted downloads resume. Opening AId a second time just brings the existing window to the front.

## Models

There are six sizes, and AId picks the biggest one that fits your computer while leaving room for everyday use. It keeps at least 4 GB, or a quarter of RAM if that is more, free for the browser and other apps.

| Size | Text model | Screen-helper model | Roughly needs |
|---|---|---|---|
| Tiny | Qwen2.5 1.5B | Qwen2.5-VL 3B | 2 GB |
| Small | Qwen2.5 3B | Qwen2.5-VL 3B | 3 GB |
| Medium | Qwen2.5 7B | Qwen2.5-VL 7B | 6 GB |
| Large | Qwen2.5 14B | Qwen2.5-VL 7B | 11 GB |
| Extra large | Qwen2.5 32B | Qwen2.5-VL 32B | 24 GB |
| Huge | Qwen2.5 72B | Qwen2.5-VL 72B | 56 GB |

- With a GPU (NVIDIA VRAM, or Apple Silicon unified memory), AId picks the biggest model that fits there.
- Without a GPU it stops at Medium, or at Large with 8 or more cores, because bigger models run on the CPU too slowly to read along with.
- If a model fails to load or there isn't enough disk space, AId falls back to the next smaller one.
- To choose a model yourself, use Settings, then Advanced, then AI model.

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
- macOS: allow Microphone, Accessibility (for typing) and Screen Recording (for the screen helper) when asked.
