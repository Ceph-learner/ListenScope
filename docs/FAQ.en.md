# Frequently Asked Questions (FAQ)

### 1. Can I use ListenScope without an NVIDIA GPU?
**Yes.** AI stem separation is optional. Live spectrum, pitch tracking, chord/key/BPM detection, 120s A/B time-stretch looping, metronome, and WAV export all run on CPU out of the box.

### 2. Why should I choose Per-Process Loopback capture?
Per-process loopback requires Windows 11 (Build ≥ 20348); Windows 10 users can use System Loopback. Per-process loopback captures audio only from the selected player or browser process. It prevents system notifications, voice chat, or game audio from polluting chord/pitch analysis and requires no virtual audio cable.

### 3. Why does Windows SmartScreen show a warning on first launch?
ListenScope binaries are not currently signed with a commercial code-signing certificate.
- Verify the file hash against `SHA256SUMS.txt` on the official GitHub Releases page (`Get-FileHash <filename> -Algorithm SHA256`).
- Once verified, click **More info → Run anyway**.

### 4. No signal or flat waveform after starting capture?
- Make sure the selected player process is actively playing unmuted audio. Some browsers/players spawn multiple processes—try another matching process in the dropdown, or switch temporarily to **System Loopback** to verify output.
- For headless/no-soundcard testing, run `python main.py --simulate`.

### 5. Low memory warning or AI separation refused?
ListenScope enforces three-tier RAM guardrails (5120 / 3072 / 2048 MiB) to protect 8 GB VRAM / 16 GB RAM systems from OOM crashes:
- Close memory-heavy browser tabs or background apps;
- Select a shorter A/B region before running AI separation;
- Click **E-STOP** (or press `Ctrl+Shift+E`) at any time to terminate the AI subprocess and release VRAM.

### 6. How do I quit ListenScope completely?
If minimize-to-tray is enabled in Settings, clicking the window close button hides ListenScope to the system tray. Right-click the **ListenScope tray icon** in the Windows taskbar notification area and select **Quit**.

### 7. How do I uninstall ListenScope, and where are my data and models stored?
- **Data & model location**: `settings.json`, `models/`, `exports/`, `workspace_outputs/`, and `logs/` are stored in the **application directory** by default (falling back to `~/.listenscope/models/` if the app folder is read-only).
- **Installer edition**: Uninstall via Windows *Settings → Apps* or the uninstaller in the install folder. **Both `exports/` and `models/` are preserved on uninstall and upgrades** so exported files and downloaded AI weights are never lost.
- **Portable edition**: Simply delete the extracted folder (back up `exports/` first if needed; in-app portable updates preserve `models/` and `exports/` automatically).

### 8. Will switching headphones/speakers or the Windows default output device interrupt capture?
In **System Loopback** mode, ListenScope automatically follows changes to the Windows default playback device and reconnects capture to the new output while **preserving both your 120-second rolling buffer and current A/B loop selection**. (Per-process loopback stays bound to the chosen player process directly.)

### 9. Does checking for updates online upload any data, and can I disable auto-check?
**No.** Update checks only read public version metadata from GitHub Releases and send no audio, settings, device info, or telemetry. Downloaded update packages are verified against `SHA256SUMS.txt`, and automatic update checking can be turned off in **Settings** at any time.

### 10. Why does AI stem separation require FFmpeg, and where should I install or place it?
ListenScope installers and portable builds **do not bundle FFmpeg**. CPU-based analysis (live spectrum, pitch, chords, A/B looping, and WAV analysis) works without FFmpeg; only local AI stem separation requires FFmpeg. You can provide FFmpeg via any of these three options:
1. **System `PATH`**: e.g. install via `winget install Gyan.FFmpeg` (or add the `bin` folder of an official build to `PATH`) and restart ListenScope;
2. **Beside the app**: place `ffmpeg.exe` at `<app dir>\tools\ffmpeg\bin\ffmpeg.exe`;
3. **Custom path in Settings**: open **Settings → AI & MIDI → FFmpeg Path (Optional)**, select `ffmpeg.exe`, and save.

### 11. Why does the first AI separation need internet access, and where are models stored?
Release packages exclude AI model weights. The first time you run a separation model, ListenScope downloads its weights online (~66 MB for the default 2-stem `UVR-MDX-NET-Inst_HQ_3.onnx` model, ~84 MB for 4-stem HTDemucs) and displays download progress in the Mixer panel.
- **Storage directory**: Models are saved under **`<app dir>\models\`** (or `~/.listenscope/models/` if `<app dir>` is not writable), independent of the current working directory or drive.
- **Upgrades & legacy cache**: Both installer and portable updates preserve `models/`. If complete model files already exist in an older `/tmp/audio-separator-models/` cache, ListenScope copies them safely without deleting your existing files.
