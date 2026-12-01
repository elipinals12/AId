# AId

# ⬇️ Get AId

## 🪟 Windows

### 1. Click: **[Download AId for Windows](https://github.com/elipinals12/AId/releases/latest/download/AId.exe)**
### 2. Open the downloaded file.
If a blue box says *"Windows protected your PC"*: click **More info**, then **Run anyway**.

## 🍎 Mac

### 1. Press **⌘ Command + Space**, type **Terminal**, press **Enter**.
### 2. Copy this line, paste it in the window, press **Enter**:
```
curl -fsSL https://github.com/elipinals12/AId/releases/latest/download/install.sh | sh
```

## 🐧 Linux

### 1. Press **Ctrl + Alt + T** to open Terminal.
### 2. Copy this line, paste it (**Ctrl + Shift + V**), press **Enter**:
```
curl -fsSL https://github.com/elipinals12/AId/releases/latest/download/install.sh | sh
```

### ✅ Done. AId opens by itself and is added to your apps. The first time it downloads its AI (a few GB, a bar shows progress). After that it works without internet.

<details>
<summary>Other ways to install</summary>

- **Windows, no warning box:** right-click Start, choose **Terminal** or **PowerShell**, paste and press Enter:
  `irm https://github.com/elipinals12/AId/releases/latest/download/install.ps1 | iex`
- **Mac, by download:** [Apple chip (M1 and newer)](https://github.com/elipinals12/AId/releases/latest/download/AId-macos.zip) or [Intel](https://github.com/elipinals12/AId/releases/latest/download/AId-macos-intel.zip). Open the zip, then open **AId**. If the Mac blocks it: **System Settings**, **Privacy & Security**, scroll down, **Open Anyway**.
- **Linux, by download:** [AId-linux.tar.gz](https://github.com/elipinals12/AId/releases/latest/download/AId-linux.tar.gz). Right-click it, **Extract Here**, double-click **AId**.
- All versions: [Releases page](https://github.com/elipinals12/AId/releases)

</details>

---

A small, free AI helper that runs entirely on your own computer. It stays on top of other windows and is made for people who find computers hard. Works on Windows, macOS and Linux. No account needed, and after the first download nothing is sent over the internet.

## Using it

- Type a question and press **Send**, or press **Talk** and speak. After 5 seconds of quiet, AId counts down and sends it for you. Words show up while you talk.
- **Show my screen**: one click takes a screenshot and adds it to your next question so AId can see what you see. Screenshots are saved in `Pictures/AId`.
- Answers stream into the chat (AI in red on the left, you in black on the right) and are read aloud in a natural voice.
- **Language**: about 200 languages. English, Español and Français are one click on the first screen; **More languages** has a search for the rest. The first launch uses your computer's language. Each step uses the best route for that language:
  - AI: answers directly in languages it is strong in (English, Spanish, French, Portuguese, German, Italian, Russian, Chinese, Japanese, Korean, Vietnamese, Thai, Arabic, Indonesian, Dutch, Turkish). For all others your words are translated to English, the AI answers, and the answer is translated back (NLLB-200, offline, ~620 MB, downloaded only when needed). Names can come out translated.
  - Speaking: 99 languages (Whisper). For the others, type.
  - Voice: natural Kokoro voice for English, Spanish, French, Italian, Portuguese; Piper voices (~60 MB each) for about 60 more; otherwise the computer's own voice.
  - Buttons: written by hand in Spanish and French, translated automatically for the rest.
- AId remembers the conversation. **New chat** starts fresh. **Chats** lists earlier chats, screenshots included (click a screenshot to see it big); open one and keep talking where you left off. Old screenshots aren't re-sent to the AI, only the text, so it stays fast.
- AId can offer to type text or press shortcuts for you. What it types is separate from what it says. Nothing happens until you press **Yes, do it**; for typing you then get 5 seconds to click the box it should go in.
- **Type it for me** offers again the last thing AId proposed to type. **Stop** stops the answer and the voice.
- The window takes the full height of one side of the screen. Use the arrow button to flip sides, and drag the edge to change the width.

**Settings** has language, "Read answers out loud" and text size (Small, Normal, Large, Extra large). **Advanced** has the AI model picker.

## Install details

`install.sh` (Mac/Linux) and `install.ps1` (Windows) download the right file from the latest release, put it in place and open it; files fetched this way skip the Gatekeeper/SmartScreen prompts. Opened any other way, on first launch AId copies itself to the normal place for apps, adds a shortcut, and reopens from there. Opening a newer download later updates it in place. Opening AId a second time just brings the existing window to the front. Interrupted downloads resume.

| OS | File | Installs to |
|---|---|---|
| Windows | `AId.exe` | `%LOCALAPPDATA%\Programs\AId`, with Desktop and Start-menu shortcuts |
| macOS | `AId-macos.zip` (Apple chip), `AId-macos-intel.zip` (Intel) | `/Applications` (or `~/Applications`) |
| Linux | `AId-linux.tar.gz` | `~/.local/bin/AId`, with menu and Desktop entries |

All releases: [github.com/elipinals12/AId/releases](https://github.com/elipinals12/AId/releases)

## System requirements

| | Needs |
|---|---|
| Windows | Windows 10 or 11, 64-bit (also Windows 11 on ARM) |
| Mac | macOS 11 or newer, Apple chip or Intel |
| Linux | 64-bit Intel/AMD; Ubuntu 20.04+, Debian 11+, Mint 20+, Fedora 34+ or similar; X11 session for typing and screenshots |
| Memory | 8 GB minimum, 16 GB or more recommended |
| Disk | about 5 GB free (more for bigger models) |
| Internet | only for the first download and when you pick a new language or model |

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

Settings, saved chats and models are stored here:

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

To build locally, run `pip install pyinstaller && python build.py`. The output goes to `dist/`. To publish a release, push a tag such as `v0.2.0`; CI builds Windows, Mac (Apple chip + Intel) and Linux (on Debian 11 for older distros), and attaches the install scripts.

## Notes

- Linux: typing and screenshots need X11, because Wayland blocks both. The microphone library (PortAudio) is bundled; a system copy is used if present.
- macOS: allow Microphone, Accessibility (for typing) and Screen Recording (for Show my screen) when asked.
