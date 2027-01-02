# What you need

Next: [install Chintu and pair your devices](18-install-and-pair.md).

You need one computer, where the work is done, and one phone, tablet or browser to talk to it. Set up [the accounts](#accounts) first, then your devices: [Android](#android-phone), [iPhone or iPad](#iphone-or-ipad), [Mac](#mac), [Ubuntu or Debian](#ubuntu-or-debian-computer).

The iPhone and iPad web app, Codex, squads, Live and screen control are new in 0.7.0. Until it is final, get them with [the newest test release](https://github.com/mohyt/chintu/releases) on the computer **and** the Android phone.

## Accounts

- **Tailscale**, signed in to the same tailnet on every device; the free personal plan is enough. In its [admin console, under DNS](https://login.tailscale.com/admin/dns), turn on **MagicDNS** and **HTTPS certificates**.
- **Claude**, with a plan or account that can use [Claude Code](https://docs.claude.com/en/docs/claude-code). Chintu uses the sign-in of Claude Code on each computer.

## Android phone

| | |
| --- | --- |
| Needed | Android 12 or newer, the [Tailscale app](https://tailscale.com/download/android) signed in and connected, and permission to use the microphone |
| To install | Allow your browser to install unknown apps; Chintu is not in the Play Store |
| Speech | A speech recognition service for your language. Google's is on most phones. Download the language for offline use in its settings, so that speech stays on the phone |
| QR code | Google Play services for the scanner. Without them, type the address and the code |
| Wake word | Notifications, **battery: unrestricted** and **Display over other apps** |
| Optional | **Nearby devices** for a Bluetooth headset, **coarse location** for the city in the greeting, and notifications for results while the app is closed |

## iPhone or iPad

| | |
| --- | --- |
| Needed | A current Safari, and the [Tailscale app](https://tailscale.com/download/ios) signed in and connected |
| On the computer | Chintu 0.7.0 or a test release of it, with Tailscale Serve on |
| Not needed | An Apple developer account, the App Store, or anything from this repository |
| To talk | The browser's speech recognition, where it has one, or the microphone on the keyboard. The browser's own may send sound to its maker |
| Not available | The wake word, listening with the screen locked, and alerts while it is closed |

It has been tested in Chrome at iPhone and iPad size, not yet on a real iPhone or iPad. Any other current browser on your tailnet works the same way.

## Mac

| | |
| --- | --- |
| Needed | Apple silicon and macOS 13 or newer |
| Tailscale | The [Mac app](https://tailscale.com/download/mac), signed in |
| Claude Code | Installed; run `claude` once and sign in |
| Installing | An account that can write to `/Applications`. Python is included |
| Screen control, optional | **Accessibility** for Chintu under Privacy & Security, and **Screen Recording** for pictures |

There is no published build for Intel Macs; you can [build one](20-troubleshooting.md) yourself.

## Ubuntu or Debian computer

| | |
| --- | --- |
| Needed | Ubuntu 24.04 or 26.04, or Debian 13, on amd64 or arm64 |
| Installing | Your `sudo` password, in a real terminal. `apt` brings Python and the other parts |
| Tailscale | Installed and signed in. Run `sudo tailscale set --operator=$USER` once, so that Chintu can turn on Serve |
| Claude Code | Installed; run `claude` once and sign in |
| Commands in `develop` chats | `bubblewrap` and `socat`, which `apt` normally installs with Chintu |
| Tray icon on GNOME | The AppIndicator extension; Ubuntu has it. A computer without a desktop runs Chintu [as a service](18-install-and-pair.md#ubuntu--debian) |
| Screen control, optional | GNOME and `sudo apt install gir1.2-atspi-2.0`. Someone must be signed in to the desktop |

## Optional extras

Each is off until you turn it on at the computer, and needs the program installed and signed in there.

| For | You need | Turn on with |
| --- | --- | --- |
| Codex beside Claude | [Codex](https://learn.chatgpt.com/docs/codex-sdk), `codex login` | `chintu-desktop codex on` |
| Grok in squads (Linux) | Grok, `grok login`, and `bubblewrap` | `chintu-desktop grok on` |
| Draft pull requests | The [GitHub CLI](https://cli.github.com), `gh auth login` | `chintu-desktop github on` |
| Screen control | The permissions above | `chintu-desktop screen on` |
| Fewer questions in screen control | An OpenAI API key; on Ubuntu also `libsecret-tools` | `chintu-desktop screen on --decisions` |
| The daily board | See [Ataria](19-using-chintu.md#ataria-daily-board) | `chintu-desktop ataria init` |

Check a computer before you install:

```sh
tailscale status      # lists your devices
claude --version      # Claude Code is installed
```

On a Mac, the `tailscale` command may be missing; the menu bar icon shows the same.
