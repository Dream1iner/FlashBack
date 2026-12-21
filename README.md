# FlashBack

FlashBack is a macOS app for classic iPods that use a CF or SD card in
place of the hard disk.

FlashBack does these tasks:

- It prepares a card for the iPod. It writes the iPod firmware and an
  empty FAT32 music partition.
- It adds music to the card.
- It repairs iPods that disconnect from the Mac some seconds after you
  connect them.

FlashBack uses [flashpod](https://github.com/davidbarnhart/flashpod) by
David Barnhart as its engine. The flashpod command-line tool is also in
this repository. Its manual is in [FLASHPOD.md](FLASHPOD.md).

The app and the command-line tool are built from the Python code in
`flashpod/`. The `rust/` folder holds an unfinished port of flashpod to
Rust. It does not work, FlashBack does not use it, and CI does not build
it.

## Contents

- [Requirements](#requirements)
- [Install the app](#install-the-app)
- [Build the app from the source code](#build-the-app-from-the-source-code)
- [Use the app](#use-the-app)
- [Permissions](#permissions)
- [Privacy and network use](#privacy-and-network-use)
- [Known limits](#known-limits)
- [License](#license)

## Requirements

- macOS 13 (Ventura) or later.
- A Mac with Apple silicon for the ready-made app. On an Intel Mac, build
  the app from the source code.
- A classic iPod with a CF or SD card adapter, or a card reader.

## Install the app

1. Download `FlashBack-<version>-macos-arm64.zip` from the
   [Releases](../../releases) page.
2. Open the ZIP file. macOS extracts `FlashBack.app`.
3. Move `FlashBack.app` to the Applications folder.
4. Open FlashBack.

The app has an ad-hoc signature. It does not have an Apple Developer ID.
Thus, macOS stops the app the first time that you open it. To open the
app:

1. Open **System Settings** > **Privacy & Security**.
2. Find the message about FlashBack.
3. Click **Open Anyway**.
4. Enter your password or use Touch ID.

You must do this procedure only one time.

## Build the app from the source code

You need these items:

- Python 3.
- Xcode or the Xcode Command Line Tools. To install the tools, enter
  `xcode-select --install` in Terminal.
- An internet connection for the first build. The build script downloads
  PyInstaller and mutagen from PyPI.

To build the app:

1. Download or clone this repository.
2. Open Terminal in the `macos-app` folder.
3. Enter this command:

   ```sh
   ./build_app.sh
   ```

The script puts the app in `macos-app/build/FlashBack.app`.

Options of the build script:

| Option          | Result                                                    |
|-----------------|-----------------------------------------------------------|
| `--skip-engine` | Uses the engine from the last build. Use it after changes to the Swift code only. |
| `--install`     | Copies the app to `/Applications`.                        |
| `--zip`         | Makes a ZIP file for a release in `macos-app/build`.      |

You can use more than one option. For example:

```sh
./build_app.sh --install --zip
```

To update a clone to the newest code and install it as the only copy in
`/Applications`, enter `./update_app.sh` in the `macos-app` folder. To build
a branch, for example the branch of a pull request, enter
`./update_app.sh <branch>`.

## Use the app

<img width="930" height="783" alt="The FlashBack window" src="https://github.com/user-attachments/assets/3277b281-e0f0-4c9b-95cf-5053b3c65c39" />

### Prepare a card

> **Caution:** This procedure erases all data on the card.

1. Put the card in a card reader. Or connect the iPod to the Mac.
2. In the left column, select the card.
3. If the app shows a **Card Reader** section, click **Confirm Card
   Reader…**. Make sure that the disk is a card reader with the card in
   it, not a USB flash drive or a drive. Type the text that the app shows,
   for example `CARD READER disk6`, and click **Continue**. See
   [Which disks the app writes](#which-disks-the-app-writes).
4. Make sure that the **iPod** field shows the correct model. If the app
   cannot find the model, select it.
5. Make sure that the **Firmware** field shows the firmware that you want.
   The app shows only firmware for the selected model.
6. Click **Erase and Set Up…**.
7. Read the message. Click **Erase**.
8. Enter your password or use Touch ID.
9. Wait until the status light is green and shows **Done**.
10. Put the card in the iPod. Start the iPod one time.

### Which disks the app writes

The app shows only external disks. The flashpod engine decides for each
disk if the app can write to it:

- An iPod (by its USB ID or, on FireWire, its name) and a card that
  flashpod already prepared: the app writes to it.
- Any other external disk with a card or media in it: the app writes to it
  only after you type `CARD READER diskN`. macOS shows a card reader and a
  USB flash drive in the same way, so the app cannot tell them apart. The
  confirmation is for that disk only. It stops when you select another
  disk, or when the disk changes.
- Internal disks, solid-state drives, disk images and empty card reader
  slots: the app does not show them.

### Restore a 5th generation iPod

FlashBack can restore a 5th generation iPod (iPod with video, 2005, 30 GB)
without Finder or iTunes, also when the iPod shows **Use iTunes to
restore**. It writes Apple's firmware 1.3 and an empty FAT32 music
partition. Use the procedure in [Prepare a card](#prepare-a-card) and
select **5th generation (iPod with video)** in the **iPod** field. The app
downloads the firmware from Apple.

The 60 GB 5th generation iPod and the 5.5 generation iPod (late 2006) are
not supported yet.

### Add music

You can add music only after the iPod starts from the card one time.

1. Connect the iPod to the Mac. Or put the card in the card reader.
2. In the left column, select the iPod.
3. Click **Sync Music…**.
4. Select the music files or folders. Click **Sync**.
5. If the app asks **Which iPod is this?**, select the iPod model and click
   **Continue Sync**. See the note below.
6. Wait until the status light is green and shows **Done**.
7. Click the eject button next to the iPod in the left column.

The 1st, 2nd and 3rd generation iPods show an empty library when the music
database is larger than about 3.6 MB (about 6,000 songs). The 4th
generation and later iPods do not have this limit. The app reads the
model from the `SysInfo` file of the iPod or from the firmware on the card.
If it cannot find the model and the library is larger than the limit, it
copies nothing and asks you for the model. A card that you prepared some
minutes ago has no `SysInfo` file yet, so the app asks one time.

The app adds MP3, AAC (`.m4a`, `.m4b`, `.aac`), WAV and AIFF files. FLAC
plays only on the flashpod 1.6 firmware for the 1st and 2nd generation
iPod.

### Repair an iPod that disconnects

Some iPods report one more sector than they have. macOS tries to read that
sector when it mounts the iPod. The read fails, and macOS disconnects the
iPod.

FlashBack prevents this problem on cards that it prepares. For a card that
you prepared before, do this procedure:

1. Connect the iPod.
2. In the left column, select the iPod.
3. In the **Disk End** section, click **Fix Disk End…**.
4. Click **Fix**. Enter your password or use Touch ID.
5. Wait for **Done**.
6. Disconnect the iPod. Then connect it again.

This procedure makes the music partition 1 MiB smaller. It keeps all music
and the FAT32 format. If music files use that last 1 MiB, the app does not
make a change.

### Other functions

- The sun or moon button in the toolbar changes between the dark and the
  light theme. The default theme is dark.
- The refresh button looks for cards and iPods again.
- **Show Log File** next to the status light opens the log. FlashBack
  writes each activity line to `~/Library/Logs/FlashBack/FlashBack.log`.
  Attach this file when you report a problem.

## Permissions

FlashBack does not run as root. It asks for permission only when it must
write to a disk.

| What the app does | Permission | Why |
|---|---|---|
| Writes to a card or iPod | Administrator authorization (password or Touch ID) through the macOS `authopen` tool | To prepare a card, add music without a mounted volume, or repair the disk end, the app must write directly to the disk. `authopen` gives the app access to that one disk only. The app asks again for each task. |
| Unmounts and ejects disks | None | The app uses `diskutil`. External disks do not need administrator authorization. |
| Stops automatic mounting of some iPods | None | When an iPod has the extra-sector problem, the app stops macOS from mounting it. This prevents the disconnect. This applies only while the app is open. |
| Pauses `AMPDevicesAgent` and `AMPDeviceDiscoveryAgent` | None | These macOS services let Finder and Music connect to iPods. They can interrupt a write. The app pauses them during a task and starts them again after the task. If the app quits, it starts them again. If the app is stopped by force (for example `kill -9`) or crashes during a task, the services stay paused until you open FlashBack again; it then starts them and writes this in the log. |
| Reads the iPod model | None | The app reads the USB product ID of the iPod or the `SysInfo` file on the card. |
| Takes an image of its own window | None | The theme animation uses an image of the FlashBack window only. The app does not record the screen. |

FlashBack does not need Full Disk Access, Screen Recording, Accessibility,
camera, microphone, contacts or location permissions.

## Privacy and network use

FlashBack does not collect data. It does not have analytics, telemetry,
crash reporting or user accounts. It does not send data about you, your Mac
or your music.

The app connects to the internet for one function only:

- **Firmware download.** When you prepare a card, the app needs the iPod
  firmware file. If the file is not on your Mac, the engine downloads it
  over HTTPS from the
  [flashpod releases on GitHub](https://github.com/davidbarnhart/flashpod/releases/tag/firmware).
  The firmware for the 5th generation iPod comes from Apple's server
  (`secure-appldnld.apple.com`). The engine does a check of the SHA-256 checksum of the file before it
  uses the file. The request sends only the file name and the `flashpod`
  user agent. The engine keeps the file in `~/.cache/flashpod`, and later
  tasks use that copy.

The build script also uses the internet. It downloads PyInstaller and
mutagen from PyPI.

FlashBack keeps these items on your Mac:

| Item | Location |
|---|---|
| Downloaded firmware | `~/.cache/flashpod` |
| Theme selection | App preferences (`io.github.dream1iner.flashback`) |
| A flag that shows that the Apple services are paused | App preferences |

To remove all FlashBack data, delete `FlashBack.app`, the
`~/.cache/flashpod` folder and the app preferences:

```sh
defaults delete io.github.dream1iner.flashback
```

## Known limits

- The ready-made app is for Apple silicon Macs only.
- The app has no Apple Developer ID signature or notarization.
- Restore of the 5th generation iPod is tested only on a 30 GB model with
  an SD card adapter. It is not tested on the original hard disk.
- FlashBack supports iPods made before 2007. The iTunesDB of these iPods
  does not use a checksum.

## License

MIT. Refer to [LICENSE](LICENSE).

- flashpod: © 2026 David Barnhart
- FlashBack: © 2026 Dream1iner

The iPod firmware is the property of Apple. This repository does not
contain it. "iPod" is a trademark of Apple Inc. FlashBack is not made or
approved by Apple.
