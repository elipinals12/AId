#!/bin/sh
# macOS deps that run on macOS 11+, not just the build machine's version.
# pip normally picks the newest wheels (many need macOS 13/14: the app then crashes at start on older Macs).
set -e
ARCH="$(uname -m)"  # arm64 / x86_64
PLAT="macosx_11_0_$ARCH"
python -m pip install --upgrade pip
REQ="$(mktemp)"
grep -v -E "^(llama|pyautogui|kokoro)" requirements.txt > "$REQ"
cat >> "$REQ" <<R
onnxruntime==1.19.2
espeakng-loader>=0.2.4
phonemizer>=3.4.0
diskcache>=5.6.1
jinja2>=2.11.3
typing-extensions>=4.5.0
pyinstaller
R
WH="$(mktemp -d)"
pip download --only-binary=:all: --platform "$PLAT" --python-version 3.11 --implementation cp -d "$WH" -r "$REQ"
pip install --no-index --find-links "$WH" -r "$REQ"
pip install --no-deps kokoro-onnx  # wants onnxruntime 1.20+ (macOS 13+); 1.19 runs it, else the OS voice is used
pip install pyautogui              # pure python + pyobjc (universal wheels)
# llama.cpp from source: portable CPU code (GGML_NATIVE=OFF: no "illegal instruction" on older CPUs)
CMAKE_ARGS="-DGGML_NATIVE=OFF $CMAKE_ARGS" pip install --no-deps --no-binary llama-cpp-python llama-cpp-python
