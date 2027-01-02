# Troubleshooting

**Ubuntu install fails with `cffi-… is not a supported wheel on this platform`.**
Packages older than 0.4.1 carried wheels for Python 3.12 only, and Ubuntu 26.04 has Python 3.14. Install 0.4.1 or later: rerun the one-liner.

**`sudo: A terminal is required to authenticate`.**
The installer ran without a terminal (for example through a tool or a non-interactive `ssh`). Run it in a terminal on the computer, or with `ssh -t`.

**The tray says the gateway port is in use by another program.**
Something else listens on 8765 (in testing, a Docker MCP server). Since 0.4.2 Chintu moves to the next free port in 8766-8799 automatically and saves it in `state/desktop.json` in the Chintu folder. Delete that file to go back to 8765. `chintu-desktop status` reports the port in use; `--port` forces one.

**Enable Tailscale Serve fails with "access denied" on Linux.**
Your user is not the Tailscale operator. Run `sudo tailscale set --operator=$USER` once, then choose **Enable Tailscale Serve…** again. The tray and the installer print the same command.

**Tailscale is not installed, signed out or stopped.**
The tray shows which. Install it from [tailscale.com](https://tailscale.com/download), then run `sudo tailscale up` (Linux) or open the Tailscale app and sign in (Mac). The phone and the computer must be on the same tailnet, with MagicDNS and HTTPS certificates enabled.

**The phone says "\<Computer\> is saved but not paired yet".**
The one-time code expired (after 10 minutes) or was already used. On the computer choose **Show pairing QR** (or **Refresh**). On the phone open the computer selector, tap **Edit name, voice aliases & pairing** under that computer, then **Scan the QR code shown by the computer**.

**The agent says it can't write or change files.**
The `inspect` profile is read-only by design. Switch to `develop` in Settings, see [permission profiles](19-using-chintu.md#permission-profiles).

**The phone shows "Refused by the inspect profile: …" while the task still finishes.**
The agent tried something outside the profile, such as a path outside the workspace, and the guard blocked that one step. Switch profiles only if you really want to allow it.

<a id="tray-icon-missing-on-gnome"></a>
**The tray icon is missing on GNOME.**
Enable "AppIndicator and KStatusNotifierItem Support": `sudo apt install gnome-shell-extension-appindicator`, then log out and back in.

**macOS says the app can't be opened or is damaged.**
The app is not notarized. Use the one-liner (it clears the quarantine flag), run `xattr -dr com.apple.quarantine /Applications/Chintu.app`, or open it with right-click, **Open**. There is no published build for Intel Macs; build one with `scripts/package/build-dmg.sh` on an Intel Mac.

**Android says "App not installed" or reports a package conflict.**
An older build signed with a different key (for example a debug build) is installed. Uninstall it once, then install the release APK. Pairings stored on the phone are lost, so pair each computer again.

**An instruction is cut off before you finish speaking.**
Fixed in 0.5.0 on Android 13 and later: Chintu reads the microphone itself and ends an instruction after about two seconds of quiet. Update the app. On Android 12 the recogniser still ends on a short pause; speak continuously or turn off automatic sending to review the transcript.

**Saying "Chintu" does nothing.**
Check that **Wake word** is on in Settings and the "Chintu is listening for its name" notification is showing. After an app update or a phone restart, open Chintu once: Android does not let the listener start the microphone on its own. Allow **battery: unrestricted** for Chintu so Android does not stop it, and wait for the chime before speaking. It is also ignored while Chintu is listening or speaking.

**Chintu wakes up when nobody called it.**
Ordinary speech does not wake it in testing, but the phrase "chin two" or "chin to" can, because that is how the on-device model spells the wake word. Turn the wake word off with the notification's **Turn off** when that is a problem.

**Chintu opens with a "Chintu heard you" notification instead of the app.**
"Display over other apps" is not allowed for Chintu. Allow it in Android settings → Apps → Chintu, or tap the notification to talk.

## Logs and files


| System | Chintu folder |
| --- | --- |
| New installs, Mac and Linux | `~/chintu/`, or the folder you chose in setup |
| Installed before 0.7.0-rc2, Ubuntu / Debian | `~/.local/share/chintu/` |
| Installed before 0.7.0-rc2, macOS | `~/Library/Application Support/Chintu/` |

It is the one folder for everything Chintu keeps, Ataria included:

```
~/chintu/
  config/        what you choose: chintu.json (folders, permissions, vault, services to watch), ataria.json
  data/          what must not be lost: chintu.sqlite3 (phones, chats, tasks, notes), ataria/ (run reports, sent messages)
  state/         desktop.json, the port in use; safe to delete while Chintu is stopped
  secrets/       keys and tokens
  services/      one file for each program that runs for Chintu
  logs/
  vaults/main/   your Markdown vault; voice notes are in 00-Inbox/Notes
  work/          the folder the agent starts with
```

Back up `config/`, `data/`, `secrets/` and `vaults/` with Chintu stopped, and keep the copy private. The agent can open only `vaults/` (your notes) and `work/` here. A folder of an earlier release is put in this order when Chintu next starts; the settings as they were stay in `data/before-layout/`.

**What is running?** `chintu-desktop services` lists it, and `services/` holds the same as JSON: status, process, port, log and last error. To see other programs there too, such as a vault syncer or the WhatsApp bridge, name them in `config/chintu.json`. Chintu only reports on those:

```json
"services": [
  {"name": "vault-sync", "title": "Vault syncer", "systemd": "vault-pull.timer"},
  {"name": "whatsapp", "title": "WhatsApp bridge", "port": 8790}
]
```

Use `systemd` for a user unit on Linux, `launchd` for a label on a Mac, or only `port`.

The tray's **Open daemon log** and **Open Chintu folder** open them, and `chintu-desktop status` prints a JSON snapshot of the gateway, Tailscale and Serve state.
