# BPM Sync

BPM Sync is a fork of BPMtoOSC. It has its own app name, bundle ID and settings folder, so it can be installed next to BPMtoOSC without affecting it.

Finally an easy, reliable and free way to keep the Resolume BPM in sync.
Just open the program, enter your resolume IP, set your audio input and hit start!

Since I was looking for something like this to avoid standing there the whole night smashing the spacebar and couldn't find anything samiliar, especially for free, I too matters into my own hands.
The app detects the beats per minute from an audio input and sending (custom) OSC commands to set the BPM-Counter inside Resolume (or any other LJ / VJ Software with OSC input).


If you want to change the OSC commands that are sent or any problems occur, edit or delete the
`%Appdata%\Roaming\BPMSync\lastsession.ini` file.


<a href="url"><img src="https://user-images.githubusercontent.com/8715042/204784228-d0d6669f-5fe1-4689-aa9a-840369e1eebe.gif" align="center" width="500" ></a>


In case you want to edit the code yourself, make sure to use Python 3.9.13 and the package-versions defined in the requirements-windows.txt file (requirements.txt holds the macOS versions, see below).

The beat detection itself was inspired and relies on the work from [DrLuke](https://github.com/DrLuke/aubio-beat-osc).


## macOS

This is a macOS port of [d00mfish/BPM-to-OSC](https://github.com/d00mfish/BPM-to-OSC), licensed under the GPL-3.0 like the original (see `LICENSE`).
It is tested on Apple Silicon only (macOS 27, Python 3.11). Intel Macs and Windows are untested with these changes; the Windows code paths are kept behind platform checks.

### Setup

You need the Xcode Command Line Tools (PyAudio and aubio are compiled during the install) and [Homebrew](https://brew.sh).
Install in exactly this order:

```sh
xcode-select --install                     # skip if already installed
brew install python@3.11 portaudio

cd BPM-to-OSC
/opt/homebrew/bin/python3.11 -m venv .venv
.venv/bin/pip install numpy==1.26.4
CFLAGS="-I/opt/homebrew/include" LDFLAGS="-L/opt/homebrew/lib" .venv/bin/pip install PyAudio==0.2.14
CFLAGS="-Wno-error=incompatible-function-pointer-types" .venv/bin/pip install --no-build-isolation aubio==0.4.9
.venv/bin/pip install -r requirements.txt
```

Why it has to be done this way:
- **Python 3.11 from Homebrew:** wxPython needs a framework build of Python (Homebrew's is one), and the aubio build has only been tested with 3.11.
- **PyAudio** has no macOS wheels. It is built against Homebrew's PortAudio, which isn't on the compiler's default search path on Apple Silicon (`/opt/homebrew`).
- **aubio** has no wheels either. It has to be built against the numpy 1.x that is already installed (`--no-build-isolation`); otherwise pip builds it against numpy 2, which aubio 0.4.9 doesn't support. Current clang also rejects a const-only function pointer mismatch in aubio's `ufuncs.c`. The `CFLAGS` turn that error back into a warning; the mismatch is harmless.

### Building the app

```sh
./build_mac.sh
```

builds `dist/BPM Sync.app` and `dist/BPMSync.dmg` (bundle ID `io.github.slakkie4i20.bpmsync`). Drag the app to Applications from the DMG; an installed BPMtoOSC.app is left alone.

The icons are generated from `assets/icon-source.png` by `./make_icon.sh` (image steps in `tools/prep_icon.py`); run it again after changing the artwork:

- `assets/AppIcon.icon`: the app icon for macOS 26 and later, an Icon Composer icon with the artwork as one full-bleed layer. macOS draws the rounded shape, edge and shadow. `build_mac.sh` compiles it into the app's `Assets.car` with Xcode's `actool`.
- `assets/BPMSync.icns`: the disk image and volume icon, and the fallback app icon.

Building with the app icon needs **Xcode** (26 or newer), not only the Command Line Tools. Without it, `build_mac.sh` still builds and prints a warning. The app then has only the `.icns`, which macOS 26+ shows on a grey plate at some sizes in Finder and the Dock.

### Running from source

Start the app with:

```sh
./run_mac.sh
```

(or `.venv/bin/python main_gui.py`). To check beat detection in the terminal only, run `.venv/bin/python beatfinder.py`.

### Config file

`~/Library/Application Support/BPMSync/lastsession.ini`

It has the same content as on Windows. Edit it to change the OSC commands, or delete it to reset to the defaults.

On the first start, when the `BPMSync` folder doesn't exist yet, BPM Sync copies `lastsession.ini` from BPMtoOSC's folder (`~/Library/Application Support/BPMtoOSC/`, or `%Appdata%\Roaming\BPMtoOSC\` on Windows) if there is one. BPMtoOSC's own file is never moved or changed, and after that first start the two apps keep separate settings.

### Microphone permission

The first time BPM Sync opens an audio input, macOS asks for microphone access for the app you launched it from (Terminal, iTerm, VS Code, ...).
If access is denied there is no error message: the level meter stays empty and no beats are detected.
To fix it, allow that app under **System Settings → Privacy & Security → Microphone** and restart it.

### Resolume

Enable OSC input in Resolume's preferences (OSC tab) and make sure its incoming port matches the port set in BPM Sync (default **7000**).
If Resolume runs on the same Mac, use `127.0.0.1` as the IP.

### Testing without Resolume

```sh
.venv/bin/python osc_listen.py            # default 127.0.0.1 7000, or: osc_listen.py <ip> <port>
```

This prints every OSC message BPM Sync sends and converts the tempo value back to BPM.
**Only run it while testing:** it binds the same port Resolume listens on, so only one of the two can receive the messages. Stop it with Ctrl+C before a show.

### Bar trigger

BPM Sync can press a key every N bars, for example to launch the next clip in Resolume on a phrase boundary.
The key goes to **whichever app has keyboard focus**, so keep Resolume in front while it is on.

- **⚙** (top right) opens the settings: on/off, the number of bars (4, 8, 16, 32, 64 or a custom number up to 256) and the key (A–Z, 0–9, Space, F1–F12, default **W**).
- **BAR TRIGGER ON / OFF** under the beat LEDs switches it quickly. While it's on, the button is amber. Next to it, the counter shows the current bar, e.g. **Bar 5/16**, and flashes when the key is pressed.
- **Test key** in the settings presses the selected key once after a 3-second countdown, so you can switch to Resolume and check what it does.
- Everything is off by default. The key is only pressed while BPM Sync is running (between START and STOP) and the bar trigger is on. Test key is the only exception.

How bars are counted:

- The counter models Resolume's own tempo clock, not the detected beats. Bar 1 starts at START (as soon as the first tempo has been sent) and at **RESYNC BAR**, the same moment Resolume resets its bar. It then advances at the tempo that was last sent to Resolume, 4 beats per bar. Missed or quiet beats (breakdowns) therefore don't make it drift.
- The key is pressed on the downbeat after N complete bars: Bar 16/16 → key → Bar 1/16.
- **Tempo changes** (TAP, +1/-1, x2, /2, the 1/2 button, sync on/off, drift of the detected tempo) only change the speed from the moment the new tempo is sent. The position in the bar carries on. With 1/2 on, Resolume gets half the tempo, so the bars are twice as long, as they are in Resolume.
- **TAP does not realign the bar** (it doesn't in Resolume either). To realign, press RESYNC BAR on a downbeat.
- Changing the number of bars while running re-maps the position, counted from the last RESYNC BAR (bar 20 is 4/16 or 20/32). It never presses the key by itself.

The settings are saved in the `[BAR_TRIGGER]` section of `lastsession.ini` (`enabled`, `bars`, `key`).

#### Accessibility permission

macOS only delivers key presses from another app if that app is allowed under **System Settings → Privacy & Security → Accessibility**. Without it the key presses are dropped silently, so BPM Sync checks this permission. While the bar trigger is on and the permission is missing, it shows a red hint with an **Open Accessibility Settings** button. The settings dialog always shows the current state.

- **BPM Sync.app:** allow **BPM Sync**.
- **From source** (`./run_mac.sh`): allow the app you start it from (Terminal, iTerm, VS Code, ...), as with the microphone permission.
- **After every rebuild** of the app, the old entry no longer applies, because macOS ties it to the app's ad-hoc signature. Remove BPM Sync from the list and allow it again, or reset it with `tccutil reset Accessibility io.github.slakkie4i20.bpmsync`.
- If the hint is gone but no key arrives, quit and restart BPM Sync.

Limits:

- Keys are sent as key positions on a US keyboard layout. On other layouts (e.g. AZERTY) some letters and digits land on a different character. Space and F1–F12 work on any layout.
- While an app has **Secure Keyboard Entry** on (Terminal's menu option, password fields), macOS may block the key presses.
- Modifier keys are never sent along. Holding ⌘ while the key fires still sends a plain W, not ⌘W.

### Tempo lock

With **SYNC ON**, false tempo readings (typically in breakdowns, e.g. 120 inside a 148 track) would go straight to Resolume. The tempo lock holds them back. It is **on by default**. Switch it off or change it under **⚙ → Tempo lock**.

- After START, every reading is sent as before until 8 beats in a row agree within ±2 BPM. Then it **locks** onto that tempo.
- While locked, readings within the **max jump** (default 10 BPM) of the locked tempo are sent as normal, so DJ pitch changes are followed. Half and double readings (74 or 296 at 148) count as the same tempo.
- A reading further away is **held back**: the last good tempo keeps being sent. Resolume and the bar trigger's bar counter keep running at it, so phrases stay aligned through the breakdown.
- A different tempo that stays stable (±2 BPM, no gaps over 4 s) for **90 seconds** (adjustable, 5 to 120) is accepted as a real track change.
- The indicator next to the bar counter shows the state:
  - **LOCKING 5/8**;
  - **LOCKED 148** (teal);
  - **LOCKED 148 / holding 128 · 12/90 s** (violet), while a different tempo is held back.

  Its numbers are detected tempos, before the 1/2 halving. The LIVE display always shows the raw detected tempo, SEND what is sent.
- **Release by hand: click the indicator.** A held tempo is accepted and sent at once. Then it locks again after 8 consistent beats. This changes the tempo only: RESYNC BAR stays separate and only resets the bar (phase), and a release doesn't reset the bar counter.
- TAP, +1/-1, x2 and /2 work as before (they switch sync off, and the lock only works with sync on). START, STOP and switching sync back on start the lock over.

The settings are saved in the `[TEMPO_LOCK]` section of `lastsession.ini` (`enabled`, `max_jump`, `hold_seconds`).

### Tests

```sh
.venv/bin/python -m unittest discover tests
```

Covers the bar counter (timing, tempo changes, RESYNC, halftime), the key events and the tempo lock (simulated breakdowns, track changes, half/double readings, pitch drift, release, and the path from the beat detector to Resolume and the bar counter). The tests never post a key press, open an audio stream or send OSC.
