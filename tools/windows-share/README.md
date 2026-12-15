# Flight Wall Share for Windows

Find the white paper plane on the blue screen in the Windows tray, possibly
under the up arrow. Right-click it to choose what to show on the family TV.
**Show for** sets the next share to 30 seconds, 2 minutes, 5 minutes, or
until dismissed. Each launch starts at 2 minutes.

## Share a live area or screen

1. Close private windows or notifications that could appear in the area.
   **Live sharing sends everything visible in a fixed rectangle**, including
   any window you move over it. Audio stays off.
2. Choose **Live share area** and drag on any one monitor. You can drag
   again before sharing. **Lock area to 16:9** in the tray menu keeps
   the rectangle within your selection at widescreen proportions.
   For a whole display, choose **Share full screen** and click the
   monitor you want, even if you only have one.
3. Review the outline, pixel dimensions and duration. Press **Enter** or
   click **Share on TV** to start. **Esc** or a right-click cancels.
   The picker uses a translucent overlay and captures nothing.
4. The tray icon turns red. When space permits, a red border and a
   **Stop sharing** button appear outside the shared area. A whole
   display may have no room for either. **Ctrl + Alt + Esc** stops
   the live share from any app. You can also click the red tray icon
   or use **Stop sharing** in its right-click menu.

Only the confirmed region is read. The area stays inside the monitor where
you started dragging, including on mixed-DPI desktops. The minimum area is
16 × 16 pixels. Each side is limited to 16,384 pixels and the area to
40 million pixels. Live sharing ends on lock, session changes, suspend,
display changes, exit, timeout, dismissal or loss of the connection.
It never restarts on its own. If Windows cannot provide physical coordinates
or another app owns the stop shortcut, the sender prevents live capture.
Keep the tray icon visible for a constant status indicator.

## Share a still image

Use **Windows + Shift + S** to snip the part of the screen you want to share.
Review it, then press **Ctrl + Alt + F** once. Flight Wall Share sends **the
current clipboard image**, including an image you copied in another app. It
never watches for clipboard changes. Stop any active live share first.

- **Send clipboard image** works even if another app owns the shortcut.
- **Choose photo** opens a file picker for a single JPEG or PNG. An empty
  clipboard also gives you the option to choose a photo.
- **Stop showing on TV** ends the active share. Use this before exiting if
  a still image should come down immediately.
- **Open Companion for live screen** opens the private sharing page in your
  default browser. Browser pairing and screen permission are separate.
- **Exit Flight Wall Share** ends desktop live sharing, releases the
  shortcuts and removes the icon.

The sender converts images in memory, strips photo metadata and preserves
aspect ratio up to 3,840 pixels on the long edge. It prefers PNG for screenshots
and compresses larger transfers as JPEG to fit the 12 MiB limit. It leaves the
original file and clipboard intact. Windows notifications report the response
from Flight Wall. Verify the TV separately if you need to confirm visibility.

## Upgrade an existing installation

Exit Flight Wall Share. Run the first two PowerShell commands below to
rebuild the sender, then launch `FlightWallShare.exe` again. For a board
already paired to this Windows account, the same desktop credential and
Startup shortcut continue to work.

## Build and pair

Exit any running copy before building or replacing its pairing. Use PowerShell
7 as the Windows user who will run the sender. The build uses
Microsoft's local .NET Framework 4.8 compiler. No admin account, package
download or service is required. The local build has no Authenticode signature.
Run the following from the repository root.

```powershell
$dir = Join-Path $env:LOCALAPPDATA 'FlightWall\Share'
.\tools\windows-share\Build.ps1 -OutDir $dir
$companionUrl = Read-Host 'Private HTTPS address ending in /companion'
$configPath = Read-Host 'Path to your existing SSH configuration file'
$board = Read-Host 'Trusted Batocera host alias from the SSH configuration'
```

Use the verified HTTPS address for your own board and the corresponding SSH
host. The SSH configuration must already trust that host's key and support
noninteractive login with write access to Flight Wall's private directory.
Pairing replaces the previous desktop sender. Existing phone and browser
pairings are independent.

```powershell
.\tools\windows-share\Pair.ps1 -SshConfig $configPath -HostName $board -CompanionUrl $companionUrl
if (-not $?) { throw 'Pairing failed' }
& "$dir\PairFlightWall.exe" --check
if ($LASTEXITCODE -ne 0) { throw 'Pairing is unreadable' }
Start-Process -FilePath "$dir\FlightWallShare.exe" -WindowStyle Hidden
```

Pair.ps1 generates 32 random bytes locally, passes the Base64url token through
a private input pipe to PairFlightWall.exe and checks the encrypted pairing.
Only its SHA-256 digest travels over SSH. The board stores that digest atomically
in `/userdata/system/configs/flightwall/desktop-share.sha256` with mode 0600.
No manual token entry is needed. A failed connection restores the previous
local pairing. If SSH disconnected during installation, rerun the pairing step.

The address and desktop-only token are stored together in `pairing.dat` under
the folder above, protected by Windows DPAPI for this user. The check verifies
local decryption without a network request. The sender uses direct HTTPS with
certificate validation, no redirects and no browser cookies. It only posts
to the Companion photo, live, frame and stop endpoints. Live frames stay
in memory. If you replace the pairing,
exit and reopen the tray program to load it.

## Start at sign-in

Launching `FlightWallShare.exe` by itself starts the tray program on demand.
For automatic startup, add one shortcut to the current user's Startup folder.

```powershell
$dir = Join-Path $env:LOCALAPPDATA 'FlightWall\Share'
$linkPath = Join-Path ([Environment]::GetFolderPath('Startup')) 'Flight Wall Share.lnk'
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($linkPath)
$shortcut.TargetPath = Join-Path $dir 'FlightWallShare.exe'
$shortcut.WorkingDirectory = $dir
$shortcut.Description = 'Share a live area, screen or clipboard image on Flight Wall'
$shortcut.Save()
```

## Test or remove

For offline checks, use `.\tools\windows-share\Build.ps1 -OutDir .\.local-install\windows-share-check -Test`.
The test program uses synthetic images, a throwaway DPAPI file and an in-memory
HTTP handler. It never reads the clipboard, reserves a hotkey or contacts the TV.
For a manual test, send a harmless snip, look for confirmation, then use **Stop
showing on TV**. A missing icon can mean Windows put it under the up arrow.
If a 403 appears, check the pairing, Guest mode and Demo mode.

For a live test, choose a harmless window and select a small area. First
press Esc and verify that the TV stays unchanged. Repeat and press Enter.
Move content inside the rectangle, check that surrounding content stays
private, then press Ctrl + Alt + Esc. Verify normal TV rotation resumes.

To disable startup, open **Windows + R**, enter `shell:startup` and remove only
**Flight Wall Share**. To uninstall, also exit the tray program and remove
`FlightWallShare.exe`, `PairFlightWall.exe` and `pairing.dat` from
`%LOCALAPPDATA%\FlightWall\Share`. Remove `ShareTests.exe` there if you built
the offline tests in that folder. To revoke the sender on the board, remove
only `/userdata/system/configs/flightwall/desktop-share.sha256` or run the
pairing step on a trusted replacement PC.
