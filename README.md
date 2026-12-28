<div align="center">

<img src="docs/banner.png" alt="Screen Replay" width="100%">

# Screen Replay

**The last minutes of your screen, always in memory. One hotkey saves them to mp4**

![Windows 10/11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?logo=windows&logoColor=white)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Powered by OBS Studio](https://img.shields.io/badge/powered%20by-OBS%20Studio-302E31?logo=obsstudio&logoColor=white)
![License GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue)

[**Download**](https://github.com/rakukemuri/screen-replay/releases/latest) · English · [Русский](README.ru.md)

</div>

<p align="center"><img src="docs/home.png" alt="Home screen" width="80%"></p>

Screen Replay keeps the last minutes of your screen and sound in RAM using a portable copy of OBS Studio (NVENC on NVIDIA GPUs). When something worth keeping happens in a game, a call or a meeting, press the hotkey and the last 1, 5 or N minutes are saved as an mp4. The app has its own library, a player with a simple editor, burned-in subtitles and quick exports for Discord

## Features

- **Instant replay** - a buffer of up to 60 minutes in memory (20 by default), saved by a hotkey that also works inside full-screen games and on any keyboard layout
- **Separate audio tracks** - full mix, system sound, microphone and one chosen app (Discord by default), each with its own volume
- **Library** - thumbnails, duration, resolution, codec; move the mouse over a clip to scrub through it without playing
- **Editor** - trim, crop with presets (16:9, 9:16, 1:1 ...), per-track volume, export with GPU encoding
- **Export presets** - Original, 1080p, 720p and Discord, which fits a clip into the 20 MB limit by picking the best resolution and bitrate
- **Subtitles** - local speech recognition (Whisper, GigaAM, NVIDIA Parakeet), your mic and Discord voices recognised separately and burned into the video. Nothing leaves your PC
- **Looks** - 5 visual styles, light and dark themes, English and Russian interface
- **Clean exit** - OBS and everything else the app started always closes together with it

<p align="center">
  <img src="docs/library.png" alt="Library" width="49%">
  <img src="docs/player.png" alt="Editor" width="49%">
</p>

## Requirements

- Windows 10 or 11, 64-bit
- To run from source: Python 3.11 or newer from [python.org](https://www.python.org/downloads/) with "Add python.exe to PATH" ticked
- An NVIDIA GPU with a recent driver is recommended. Without it the app falls back to x264 on the CPU, which loads the processor noticeably more
- About 300 MB of disk space for OBS, plus 0.3-3 GB per speech model if you use subtitles

## Download

Get **ScreenReplay-Setup-x.y.z.exe** from the [latest release](https://github.com/rakukemuri/screen-replay/releases/latest) and run it. No Python is needed: the installer puts the program into `Program Files\Screen Replay` (you can pick another folder, or install only for yourself without administrator rights), creates Start menu and desktop shortcuts and can start Screen Replay with Windows. Closing the window keeps it in the tray. OBS Studio is required and downloaded separately from its official releases: the installer or the first start of the program offers it. The program uses only this own copy, an OBS you already have is not touched and can run at the same time. Windows Firewall may ask about OBS once: that is obs-websocket, which the app uses locally

The uninstaller asks whether to remove OBS, speech models and settings. Your clips in `Recordings` and `Edited` are never deleted

> Windows SmartScreen may warn about an unknown publisher because the installer is not code-signed yet. Press **More info → Run anyway**. Every release lists the SHA-256 of the installer, so you can check the file

## Run from source

For developers or if you prefer not to use the installer

1. Download the project: **Code → Download ZIP** and unpack it anywhere, or clone it:

   ```
   git clone https://github.com/rakukemuri/screen-replay.git
   ```

2. Run `run SCREEN_REPLAY.bat`. The first start creates a `.venv` folder and installs the Python packages, this takes a minute or two
3. The app explains why it needs OBS: press **Download OBS** (or later **Settings → Advanced → Components → Install**). It downloads portable OBS Studio from the [official GitHub releases](https://github.com/obsproject/obs-studio/releases) into the program folder. An OBS you already have installed is not touched
4. The replay buffer starts by itself. Press **Alt+F10** to save a clip (the hotkey can be changed in Settings)

Clips go to `Videos\SCREEN REPLAY\Recordings` and edits to `Videos\SCREEN REPLAY\Edited` in your user folder. Both can be changed in Settings

### Manual OBS install

You can install OBS yourself: the app shows the steps under **Install it myself**. Clear the OBS checkbox in the installer, download `OBS-Studio-33.0.3-Windows-x64.zip` from the [OBS releases page](https://github.com/obsproject/obs-studio/releases/tag/33.0.3) and unpack it (the ZIP, not the Installer) into its own folder inside the program folder, next to `Screen Replay.exe` or `main.py`, so that the path looks like `OBS-Studio-33.0.3-Windows-x64\bin\64bit\obs64.exe`. Press **Check** and the app finds it by itself. Do not put an OBS you already use there: the app changes its settings and can delete it

### Subtitles

Speech recognition is optional. Pick a model in **Settings → Advanced → Speech recognition**: the app installs the engine and downloads the model on first use

| Model | Languages | Runs on | Download |
|---|---|---|---|
| Whisper large-v3-turbo (default) | 99 | NVIDIA GPU, CPU fallback | ≈ 1.6 GB |
| Whisper large-v3 | 99 | NVIDIA GPU, CPU fallback | ≈ 3.1 GB |
| GigaAM v4 | Russian, English | CPU | ≈ 0.25 GB |
| NVIDIA Parakeet TDT 0.6B v3 | 25 European | CPU | ≈ 0.7 GB |

## Usage

| Action | How |
|---|---|
| Save the last N minutes | Hotkey (Alt+F10 by default) or the buttons on Home |
| Open a clip | Double-click it in the Library |
| Play / pause | Space |
| Seek 5 s / 1 s | ← → / Shift + ← → |
| Set start / end | I / O |
| Back to the Library | Esc |

## Troubleshooting

| Problem | Fix |
|---|---|
| Black video | Keep **Settings → Capture → Capture method** on Windows Graphics Capture. DXGI gives a black picture on HDR monitors and on laptops with two GPUs |
| "OBS is not installed" | Settings → Advanced → Components → Install, or see Manual OBS install |
| Hotkey does nothing in a game | Run the game and Screen Replay with the same rights: if the game runs as administrator, Screen Replay must too |
| Something else | The app log is `logs\app.log`, the OBS log is in `OBS-Studio-*\config\obs-studio\logs\`. Attach both to an issue |

## How it works

On start the app writes its own profile and scene collection into the portable OBS (your other OBS settings are never touched), launches OBS minimized with the replay buffer on and controls it over obs-websocket on `127.0.0.1` with a random password generated on first run. Saving asks OBS for the buffer and cuts the last N minutes with ffmpeg without re-encoding. More details for developers are in [PROJECT.md](PROJECT.md)

## Credits

- [OBS Studio](https://obsproject.com) (GPL-2.0) - capture and encoding. Not included in this repository, downloaded from the official releases
- [obsws-python](https://github.com/onyx-and-iris/obsws-python) (GPL-3.0), [PySide6](https://doc.qt.io/qtforpython/) (LGPL-3.0), [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) (BSD-2)
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper) and [Whisper](https://github.com/openai/whisper) (MIT), [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (Apache-2.0), [GigaAM](https://github.com/salute-developers/GigaAM) (MIT), [NVIDIA Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) (CC-BY-4.0)
- Amber HUD style colors based on the Evangelion UI kit by Soham Waychal (MIT), see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
- Fonts [Exo 2](https://fonts.google.com/specimen/Exo+2), [Nunito](https://fonts.google.com/specimen/Nunito), [Rubik](https://fonts.google.com/specimen/Rubik) (SIL Open Font License 1.1, see `gui/fonts/OFL.txt`)

## License

[GPL-3.0](LICENSE)
