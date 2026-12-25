# PhonePad

See and control your iPhone from Windows, over Wi-Fi. No cable, no jailbreak and nothing to install on the phone.

<a href="https://github.com/NB6RULES/PhonePad/releases/latest/download/PhonePad-Setup.exe"><img src="docs/download.svg" width="280" height="60" alt="Download for Windows"></a>

## Install

You need Windows 10 or 11 (64-bit) and an iPhone on iOS 27 with Developer Mode on.

Press the button above, then run `PhonePad-Setup.exe`.
It isn't signed, so Windows may warn you. If you're happy to go on, choose **More info > Run anyway**.

PhonePad tells you when a new version is out. It installs one only when you press **Update**.

## Connect

1. Put the PC and iPhone on the same Wi-Fi. If the firewall asks, allow private networks.
2. In PhonePad, press **Pair over Wi-Fi**.
3. On the iPhone, open Settings > Developer > Paired Macs, tap your PC and type in the code.

You pair once. The first connection takes longer, because it downloads Apple's developer image.

## Use

- Click to tap, drag to swipe, scroll to scroll and type to type. Ctrl acts as Command.
- Drag the phone's edge to move the window. Ctrl + scroll changes its size. Right-click for the menu.
- If a sideways game looks turned, press the rotate button.
- Typing assumes a US keyboard layout on the iPhone. Sound stays on the iPhone.

## Command bar

Run several steps from one line, for example `open App Store; wait 2; swipe up`.

| Command | What it does |
| --- | --- |
| `open NAME` | Opens an app |
| `home` `apps` `back` `lock` | Navigation |
| `mute` `vol+` `vol-` | Sound |
| `tap X Y` `hold X Y` | Touches a point |
| `swipe up` (or `down`, `left`, `right`) | Swipes |
| `drag X1 Y1 X2 Y2` | Drags between two points |
| `type TEXT` `enter` `delete N` | Types |
| `wait SECONDS` | Pauses |

Points are percentages of the picture: `0 0` is top left and `100 100` is bottom right.

## Privacy

The picture and your input stay between the PC and the iPhone. PhonePad contacts GitHub to look for updates.

The pairing key is in the `.pymobiledevice3` folder in your Windows user folder. Anyone who has it could control
your iPhone on the same network, so don't share it. To cut a PC off, remove it on the iPhone in
Settings > Developer > Paired Macs.

## Remove

Uninstall PhonePad in Windows Settings > Apps. Settings and the log stay in `%LOCALAPPDATA%\PhonePad`.

## Work on it

Use Python 3.13: `pip install -r requirements.txt -r requirements-build.txt`, then `python app/app.py`. Add `--demo` to
try the window without a phone, and run `pytest` for the tests.

To release, change `app/VERSION` and push to `main`. GitHub builds the installer, tries it on Windows and publishes it.

## Licence

GPL-3.0-or-later. Built on [pymobiledevice3](https://github.com/doronz88/pymobiledevice3) and Qt for Python.
Not affiliated with Apple.
