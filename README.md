# ⬇️ DOWNLOAD & INSTALL AId ⬇️

**Pick your computer below and follow the 2 steps.**

## 🪟 Windows
### 1. Click **[Download AId for Windows](https://github.com/elipinals12/AId/releases/latest/download/AId.exe)**
### 2. Open the downloaded file
If a blue box says *"Windows protected your PC"*: click **More info**, then **Run anyway**.

## 🍎 Mac
### 1. Press **⌘ Command + Space**, type **Terminal**, press **Enter**
### 2. Paste this line and press **Enter**
```
curl -fsSL https://github.com/elipinals12/AId/releases/latest/download/install.sh | sh
```

## 🐧 Linux
### 1. Press **Ctrl + Alt + T**
### 2. Paste this line (**Ctrl + Shift + V**) and press **Enter**
```
curl -fsSL https://github.com/elipinals12/AId/releases/latest/download/install.sh | sh
```

### ✅ That's it. AId opens and adds itself to your apps. The first time, it downloads its AI (a few GB; a bar shows progress). After that, no internet needed.

<details>
<summary>Other ways to install</summary>

- **Windows, without the warning:** right-click Start → **Terminal**, paste, Enter: `irm https://github.com/elipinals12/AId/releases/latest/download/install.ps1 | iex`
- **Mac download:** [Apple chip](https://github.com/elipinals12/AId/releases/latest/download/AId-macos.zip) · [Intel](https://github.com/elipinals12/AId/releases/latest/download/AId-macos-intel.zip). Open the zip, open **AId**. If blocked: **System Settings → Privacy & Security → Open Anyway**.
- **Linux download:** [AId-linux.tar.gz](https://github.com/elipinals12/AId/releases/latest/download/AId-linux.tar.gz). Right-click → **Extract Here** → double-click **AId**.
- [All releases](https://github.com/elipinals12/AId/releases)

</details>

<br>

---
---

<br>

# AId

## What it is

A free AI helper for people who find computers hard. It sits on one side of the screen, listens, looks at your screen when needed, searches the web for up-to-date answers, answers out loud, presses keys and types for you, and runs computer commands quietly in the background (asking first, every time). Fully hands-free: it listens from the start and after every answer, so you can use it without seeing the screen or touching the keyboard. The AI runs fully on your computer: no account. Only web search words go online (switch off in Settings).

## Using it

| Button | Does |
|---|---|
| **Talk** | On by default (hands-free): AId listens at start and again after every answer, and sends after 5 s of quiet (the countdown only starts once it has understood words; silence is never sent). The mic ignores AId's own voice. Press it before speaking (or start typing) to turn Talk off; AId remembers. Press again to turn it back on. |
| **Send** | Ask by typing (or send what you just said). If AId is still busy, the question waits and goes out by itself. **Done talking** stops listening and leaves your words in the box to check. Ctrl+A: select all in the box; elsewhere copies the whole chat. |
| **Show my screen** | Screenshot goes with your next question (saved in `Pictures/AId`). |
| **Yes, do it** | Asked once: the first time AId wants to press keys/type, and the first time it wants to look at your screen. Running a command asks every time. Say "yes" or press it; remembered (undo in Settings). |
| **Interrupt** | Stops the answer, the voice, searching and looking right away, then listens again. **New chat** does the same. |
| **Stop** | Shuts AId down completely. |
| **New chat** / **Chats** | Start fresh / reopen any earlier chat (screenshots kept, click to enlarge) and keep going. |
| **◀ ▶** | Flip sides. Drag the edge to resize. |
| **Settings** | Language, read aloud, hands-free, voice speed (0.25×–3×), ask before looking / pressing keys, web search on/off, text size. **Advanced**: AI model. |

**Tools the AI uses by itself, only when needed (each one is slow):**

| Tag the AI writes | Does |
|---|---|
| `[SEARCH: words]` | Only for facts that change (news, weather, prices, scores, who holds a job now; never for computer help). A quick extra AI step first works out the best search words from the whole chat (e.g. "weather tomorrow?" → the town you mentioned earlier). Searches the web (Bing, DuckDuckGo, Wikipedia; weather from wttr.in), reads the top pages and answers from them, citing [1], [2]; clickable source links appear under the answer. |
| `[LOOK]` | Says "this takes a moment", takes a screenshot and answers again with it, like pressing **Show my screen** itself (also automatic for "what's this error on my screen?"). The screenshot shows small in the chat; click to enlarge. |
| `[KEYS: ctrl+c]` / `[TYPE: text]` | Presses keys / types, several in a row, in the window you used last. Only when you ask; never for greetings or small talk. What it pressed/typed stays in the chat. |
| `[RUN: command]` | Runs a command hidden in the background (no terminal window; cmd on Windows, bash on Mac/Linux, from your home folder). First says in one sentence what it will do; a card shows that plus the command and asks **every time** (say or press Yes). Output goes back to the AI, which tells you the result. Stopped by **Interrupt** or after 2 min; can't answer prompts (e.g. passwords). Command + result stay in the chat. |

AId remembers the whole conversation. Old screenshots stay in the chat but only the text goes back to the AI, so it stays fast.

## Languages (~200)

English, Español and Français are one click on the first screen; **More languages** has a search for the rest. First launch uses your computer's language. You can also just switch: speak or type in another language and AId hears it, answers in it and speaks with that language's voice. "Say this in Spanish" / "translate my screen into Hindi" work too. Each step takes the best route available:

| Step | How |
|---|---|
| AI | Answers directly in en, es, fr, pt, de, it, ru, zh, ja, ko, vi, th, ar, id, nl, tr. Other languages: translated to English and back (NLLB-200, offline, ~620 MB, only downloaded if needed). Names may get translated. |
| Speaking | 99 languages (Whisper), detected automatically. Others: type. |
| Voice | Kokoro (en, es, fr, it, pt, zh) → Piper (~60 more, ~60 MB each) → the computer's own voice (also Japanese: offline voices can't read kanji). A voice that fails to download is retried later. |
| Buttons | Hand-translated for es, fr; auto-translated once for others. |

## System requirements

| | Needs |
|---|---|
| Windows | 10 or 11, 64-bit (11 on ARM works too) |
| Mac | macOS 11+, Apple chip or Intel |
| Linux | 64-bit; Ubuntu 20.04+, Debian 11+, Mint 20+, Fedora 34+ or similar; X11 (Wayland blocks typing and screenshots) |
| Memory | 8 GB minimum, 16 GB+ recommended |
| Disk | ~5 GB free (more for bigger models) |
| Internet | First download, new languages/models, web search, updates |

Mac: allow **Microphone**, **Accessibility** (typing) and **Screen Recording** (Show my screen) when asked.

## AI models

One vision model reads text and screenshots. AId picks the biggest that fits in total memory while leaving ≥4 GB (or ¼ of RAM) for other apps (16 GB → Medium); on CPU it stops at Medium. Change it in **Settings → Advanced**. Starts with whatever is already downloaded, fetches the best one in the background and switches when idle. Falls back to a smaller one if loading fails.

| Size | Model | Needs |
|---|---|---|
| Small | Qwen2.5-VL 3B | 5 GB |
| Medium | Qwen2.5-VL 7B | 8 GB |
| Large | Qwen2.5-VL 32B | 25 GB |
| Huge | Qwen2.5-VL 72B | 55 GB |

Text replies start almost instantly: AId reads along while you type or talk, and the conversation stays cached. Its instructions are read once and saved, so later starts skip that (~20 s on CPU). Screenshot questions are slower on CPU (up to a minute).

## Under the hood

| Part | Uses |
|---|---|
| AI | llama.cpp, 4-bit GGUF (Metal on Mac; CPU builds on Windows/Linux) |
| Speech in | faster-whisper |
| Voice | Kokoro (~350 MB), Piper, OS voice fallback |
| Translation | NLLB-200 distilled 600M, int8, CTranslate2 (CC-BY-NC: fine, AId is non-profit) |
| Window | customtkinter |

**Updates:** automatic. Shortly after start and then every 6 h AId checks the latest GitHub release, downloads it quietly, and switches to it at the next start or after 15 min untouched (the open chat comes back).

**Install:** the install scripts fetch the right file from the latest release and open it (no Gatekeeper/SmartScreen prompt). Any downloaded copy installs itself on first run, adds shortcuts, and later downloads update it in place. Only one AId runs at a time.

| OS | Installs to | Data (settings, chats, models) |
|---|---|---|
| Windows | `%LOCALAPPDATA%\Programs\AId` | `%LOCALAPPDATA%\AId` |
| Mac | `/Applications` (or `~/Applications`) | `~/Library/Application Support/AId` |
| Linux | `~/.local/bin/AId` + menu/desktop icons | `~/.config/AId`, `~/.local/share/AId` |

## Developers

```
pip install -r requirements.txt   # Python 3.10+
python main.py
```

- NVIDIA GPU: install llama-cpp-python with `CMAKE_ARGS="-DGGML_CUDA=on"` first.
- Build: `pip install pyinstaller && python build.py` → `dist/`.
- Self-test (every part for real: AI, stop, voice, hearing, languages, translation, search, screenshot, keys, window): `AID_SELFTEST=1 python main.py` (or the built app); `AID_SELFTEST=quick` skips the AI model. Writes `selftest.log` in the settings folder. CI runs it on every build and on older Windows/macOS and several Linux distros.
- Release: push a tag like `v0.2.0` (CI writes it into `aid/version.py`; installed copies update to it by themselves). CI builds Windows, Mac (Apple chip + Intel) and Linux (on Debian 11, PortAudio bundled) and attaches the install scripts.
