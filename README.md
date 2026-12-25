# PhonePad

See and control your iPhone or Android phone from Windows, over Wi-Fi. No jailbreak or root, and no app to install on the phone.
An iPhone needs a cable once, to set it up.

<a href="https://github.com/NB6RULES/PhonePad/releases/latest/download/PhonePad-Setup.exe"><img src="docs/download.svg" width="280" height="60" alt="Download for Windows"></a>

<img src="https://github.com/NB6RULES/PhonePad/releases/latest/download/phonepad.png" width="300" alt="PhonePad on Windows showing an Android phone, with the control strip and command bar below">

## Install

You need Windows 10 or 11 (64-bit) and one of these:

- An iPhone on iOS 27
- An Android phone on Android 11 or later for Wi-Fi, or Android 5 or later with a cable

Press the button above, then run `PhonePad-Setup.exe`.
It isn't signed, so Windows may warn you. If you're happy to go on, choose **More info > Run anyway**.

PhonePad tells you when a new version is out. It installs one only when you press **Update**.

## Connect

Put the PC and phone on the same Wi-Fi. If the firewall asks, allow private networks. You pair once.

**iPhone**

1. In PhonePad, choose **iPhone**, then **Set up with a cable**. If you don't have Apple's free Apple Devices app,
   PhonePad offers it. Keep it open while you use the cable.
2. Plug the iPhone in, unlock it and tap **Trust**.
3. If PhonePad asks, turn on Developer Mode in Settings > Privacy & Security. The iPhone restarts; unlock it and tap
   **Turn On**. The switch is hidden until PhonePad has connected once.
4. When the picture appears and PhonePad says **Wi-Fi is set up**, unplug the cable.

The first connection takes longer, because it downloads Apple's developer image. Developer Mode lowers some of the
iPhone's protection, so leave it on only if you use it.

To pair with no cable, choose **Pair without a cable**, then open the Developer Mode page on the iPhone and tap your PC
under Other Devices. Some iPhones don't list the PC there.

**Android**

1. Turn on Developer options: in Settings > About phone, tap Build number seven times.
2. In PhonePad, choose **Android**, then **Pair over Wi-Fi**.
3. On the phone, open Developer options > Wireless debugging, turn it on, tap **Pair device with QR code** and scan the code.

Menu names vary a little between phones.

## If it doesn't connect

- **iPhone not found:** wake and unlock it, check that both are on the same Wi-Fi, and turn off any VPN on the PC and phone.
- **"Are you on a call?":** iOS blocks the picture while an app uses the microphone or camera. It connects by itself after
  you hang up or close that app.
- **The phone can't find the PC while pairing:** right-click PhonePad and choose **Allow in Windows Firewall**. It lets in
  devices on your own network only.

## Use

- Click to tap, drag to swipe, scroll to scroll and type to type. On an iPhone, Ctrl acts as Command.
- Drag the phone's edge to move the window. Ctrl + scroll changes its size. Right-click for the menu.
- If a sideways game looks turned, press the rotate button.
- Typing assumes a US keyboard layout on the phone. Sound stays on the phone.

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

## Let Claude use it

Right-click PhonePad and turn on **Let Claude send commands**. Claude, or any program on your PC, can then work the phone in
the background, without taking over your screen. It's off until you turn it on.

Write one command line, ending with a line break, to `%LOCALAPPDATA%\PhonePad\remote\command.txt`:

```
#1 open App Store; wait 2
```

PhonePad runs it, then saves the answer (`#1 Done`) in `result.txt` and the phone's screen in `screen.jpg`, in the same
folder. The number is optional. `look` only takes a picture. The files are deleted when you turn this off or close PhonePad.

## Privacy

The picture and your input stay between the PC and the phone. PhonePad contacts GitHub to look for updates.

The pairing keys are in `.pymobiledevice3` (iPhone) and `.android` (Android) in your Windows user folder. Anyone who has
them could control your phone on the same network, so don't share them. To cut a PC off:

- iPhone: remove it in Settings > Developer > Paired Computers.
- Android: remove it in Developer options > Wireless debugging, and turn Wireless debugging off when you don't need it.

## Remove

Uninstall PhonePad in Windows Settings > Apps. Settings and the log stay in `%LOCALAPPDATA%\PhonePad`.

## Work on it

Use Python 3.13: `pip install -r requirements.txt -r requirements-build.txt`, then `python tools/get_android.py` and
`python app/app.py`. Add `--demo` to
try the window without a phone, and run `pytest` for the tests.

To release, change `app/VERSION` and push to `main`. GitHub builds the installer, tries it on
Windows, drives a real Android system through it and publishes it.

## Licence

GPL-3.0-or-later. Built on [pymobiledevice3](https://github.com/doronz88/pymobiledevice3), the server from
[scrcpy](https://github.com/Genymobile/scrcpy), adb and Qt for Python.
Not affiliated with Apple or Google.
