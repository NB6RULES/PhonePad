# PhonePad

See and control your iPhone from Windows, over Wi-Fi. No cable, no jailbreak and nothing to install on the phone.

<img src="docs/phonepad.png" width="300" alt="PhonePad: an iPhone-shaped window with a control strip and a command bar">

## Install

You need Windows 10 or 11, Python 3.11 to 3.13, and an iPhone on iOS 27 with Developer Mode on.

1. Download `PhonePad.zip` from the [latest release](https://github.com/NB6RULES/PhonePad/releases/latest).
2. Extract it and run `Install PhonePad.bat`. The installer isn't signed, so Windows may warn you.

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

## Release a new version

Change `app/VERSION` and push to `main`. GitHub tests it on Windows and publishes the release.

## Remove

Delete `%LOCALAPPDATA%\PhonePad` and the two shortcuts. The log is `%LOCALAPPDATA%\PhonePad\phonepad.log`.

## Licence

GPL-3.0-or-later. Built on [pymobiledevice3](https://github.com/doronz88/pymobiledevice3) and Qt for Python.
Not affiliated with Apple.
