# Flight Wall Share for Windows

Use **Windows + Shift + S** to snip the part of the screen you want to share.
Review it, then press **Ctrl + Alt + F** once. Flight Wall Share sends **the
current clipboard image**, including an image you copied in another app. Check
for personal details before sharing on a family TV. It never captures the screen
itself or watches for clipboard changes.

Find the white paper plane on the blue screen in the Windows tray, possibly
under the up arrow. Right-click it for these controls.

- **Send clipboard image** works even if another app owns the shortcut.
- **Choose photo** opens a file picker for a single JPEG or PNG. An empty
  clipboard also gives you the option to choose a photo.
- **Show for** changes the next share to 30 seconds, 2 minutes, 5 minutes,
  or until dismissed. Each launch starts at 2 minutes.
- **Stop showing on TV** ends the active share. Use this before exiting if
  the image should come down immediately.
- **Open Companion for live screen** opens the private sharing page in your
  default browser. Browser pairing and screen permission are separate.
- **Exit Flight Wall Share** releases the shortcut and removes the icon.

The sender converts images in memory, strips photo metadata and preserves
aspect ratio up to 3,840 pixels on the long edge. It prefers PNG for screenshots
and compresses larger transfers as JPEG to fit the 12 MiB limit. It leaves the
original file and clipboard intact. Windows notifications report the response
from Flight Wall. Verify the TV separately if you need to confirm visibility.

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
local decryption without a network request. The sender uses direct HTTPS with certificate
validation, no redirects, no browser cookies and no automatic retry. It only
posts to the Companion photo and stop endpoints. If you replace the pairing,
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
$shortcut.Description = 'Send a clipboard image to Flight Wall with Ctrl+Alt+F'
$shortcut.Save()
```

## Test or remove

For offline checks, use `.\tools\windows-share\Build.ps1 -OutDir .\.local-install\windows-share-check -Test`.
The test program uses synthetic images, a throwaway DPAPI file and an in-memory
HTTP handler. It never reads the clipboard, reserves a hotkey or contacts the TV.
For a manual test, send a harmless snip, look for confirmation, then use **Stop
showing on TV**. A missing icon can mean Windows put it under the up arrow.
If a 403 appears, check the pairing, Guest mode and Demo mode.

To disable startup, open **Windows + R**, enter `shell:startup` and remove only
**Flight Wall Share**. To uninstall, also exit the tray program and remove
`FlightWallShare.exe`, `PairFlightWall.exe` and `pairing.dat` from
`%LOCALAPPDATA%\FlightWall\Share`. Remove `ShareTests.exe` there if you built
the offline tests in that folder. To revoke the sender on the board, remove
only `/userdata/system/configs/flightwall/desktop-share.sha256` or run the
pairing step on a trusted replacement PC.
