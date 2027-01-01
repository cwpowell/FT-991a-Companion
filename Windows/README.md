# Windows program and installer

These files are built by GitHub, because a Windows program can only be built on Windows. Download
them from the **Releases** page of this repository. The version is in the file names.

To make a new build, go to **Actions**, choose **Build installers**, then **Run workflow**, and leave
the Version box empty: the version is the one in `ft991a-companion.py`. The finished files are attached to
a *draft* release; publish it to make them public. A build stops with an error if the program it made
is not the version in `ft991a-companion.py`.

| File | What it is |
| --- | --- |
| `FT-991A-Companion-Setup-<version>.exe` | The installer. It adds a Start menu entry and an uninstaller, with an optional desktop shortcut, and needs no administrator rights unless you choose to install for all users. |
| `FT-991A-Companion-<version>.exe` | The program on its own. Copy it anywhere and run it; nothing is installed. |

Both contain Python, Qt, the sound library and the Opus library (`opus.dll`, from the
`Contributions` folder), so there is nothing else to install.

## Good to know

- **The first start:** the program is not signed, so Windows SmartScreen may say "Windows protected
  your PC". Click **More info**, then **Run anyway**.
- **A newer `opus.dll`:** the installer also puts `opus.dll` beside the program. If a copy sits
  next to `FT-991A-Companion.exe`, it is used instead of the one built in, so you can replace it with a
  newer one. No system folder is involved.
- **No virtual audio cables are needed.** FreeDV, WSJT-Z and other programs get the audio through the TCI server on
  the Bridge tab.
- **The installer replaces FT-991A Panel (1.x)** where that is installed. Its settings are taken over the first time.
- Windows must allow desktop apps to use the microphone (Settings, then Privacy, then Microphone).
- Settings are kept in `C:\Users\<you>\.ft991a-companion.json`.
