# Install and pair

First check [what you need](17-what-you-need.md). Then install Chintu on the computer and the phone, and [pair them](#pair-your-phone-with-a-computer).

Packages are published on [GitHub Releases](https://github.com/mohyt/chintu/releases/latest). The latest final release is v0.6.0; `--pre` installs the newest test release of 0.7.0.

## Phone (Android)

1. On the phone, open <https://github.com/mohyt/chintu/releases/latest>.
2. Scroll down to **Assets** and tap `chintu-<version>.apk`, then open the download.
3. If Android asks, allow your browser to install unknown apps.
4. Google Play Protect may say it has not seen this app before. Tap **Scan app** (or install anyway). The APK is signed with the project's release key, so later versions install over earlier ones.
5. Tap **Install** (or **Update** when an older Chintu is already installed).
6. Open Chintu and allow the microphone. To use the wake word, see [Wake word](19-using-chintu.md#wake-word-chintu). Optional permissions: **Nearby devices** to use a Bluetooth headset, **coarse location** only to name your city in the greeting (read once per launch, never stored or sent), and **notifications** for results that finish while the app is in the background.

<p>
  <img src="images/install/phone-1-release-page.png" width="200" alt="GitHub release page for Chintu 0.4.2 opened in the phone browser">
  <img src="images/install/phone-2-assets.png" width="200" alt="Assets list of the release with chintu-0.4.2.apk among the downloads">
  <img src="images/install/phone-4-home.png" width="200" alt="Chintu home screen after installing: purple orb, greeting and an Add a computer link">
</p>
<p>
  <img src="images/install/phone-3b-play-protect.png" width="240" alt="Google Play Protect dialog: App scan recommended, with Scan app and Don't install app buttons">
  <img src="images/install/phone-3c-looks-safe.png" width="240" alt="Google Play Protect dialog after the scan: This app looks safe, with an Install button">
  <img src="images/install/phone-3a-update-prompt.png" width="240" alt="Android dialog asking Update this app? for Chintu, with Cancel and Update buttons">
</p>

## iPhone, iPad or a browser

Nothing to install: the computer serves a web app. On the computer choose **Show pairing QR**, then **iPhone, iPad or browser** (or run `chintu-desktop pair --web`), scan the code with the device's camera and add the page to the Home Screen. See [iPhone, iPad and browsers](16-iphone-and-ipad.md) for the steps and what it can't do.

## Mac (Apple silicon)

1. Install Tailscale from the Mac App Store or [tailscale.com](https://tailscale.com/download/mac) and sign in.
2. In Terminal, run:

   ```sh
   curl -fsSL https://raw.githubusercontent.com/mohyt/chintu/main/install.sh | bash
   ```

   The installer downloads the disk image from the latest release, verifies its SHA-256, copies `Chintu.app` into `/Applications`, clears the quarantine flag (the app is ad-hoc signed, not notarized) and starts it in the menu bar. It ends with hints if Tailscale or the Claude Code sign-in is missing.

   On a first install it asks for the Chintu folder, your vault, where voice notes go, the folders and permissions the agent gets, and whether to start at login. `--no-setup` keeps the defaults, and `chintu-desktop setup` asks again later.
3. To start Chintu at login, run `/Applications/Chintu.app/Contents/MacOS/chintu-desktop install-autostart` once.

Manual alternative: download `Chintu-<version>-arm64.dmg` from [Releases](https://github.com/mohyt/chintu/releases/latest), open it, drag Chintu to Applications, and open it the first time with right-click, **Open**.

<!-- TODO: Mac screenshots (menu bar, Enable Tailscale Serve, pairing QR) -->

## Ubuntu / Debian

1. Install Tailscale and sign in: `curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up`.
2. Open a terminal **on the computer itself** and run:

   ```sh
   curl -fsSL https://raw.githubusercontent.com/mohyt/chintu/main/install.sh | bash
   ```

   Run it in a real terminal: `sudo` has to ask for your password, which it cannot do over a non-interactive session. The installer verifies the package's SHA-256, installs the `.deb` with `apt`, creates the login item and starts the Chintu tray in the top bar.
3. On GNOME the tray icon needs the AppIndicator extension. Ubuntu ships it enabled; on other GNOME setups see [Troubleshooting](20-troubleshooting.md#tray-icon-missing-on-gnome).

**A computer nobody logs in to.** Without a desktop session there is no top bar, so the installer offers to run Chintu as a service instead (`--background` answers yes). The service starts with the computer, before anyone logs in, and does what the tray does: it runs the gateway and the Ataria engine, starts either again if it stops, and shares the gateway on your tailnet with Tailscale Serve. Pair a phone from a terminal with `chintu-desktop pair`, which prints the QR code. `chintu-desktop services` shows what runs. To set this up later: `chintu-desktop install-service --tailscale-serve`, then `sudo loginctl enable-linger $USER` once. Logging in to the desktop later is fine: the tray then only shows the service's state.

If the repository is private for you, the `curl` command answers 404. Install the [GitHub CLI](https://cli.github.com), run `gh auth login` with an account that has access, and use this instead; the installer downloads the package with the same sign-in:

```sh
gh api -H 'Accept: application/vnd.github.raw' repos/mohyt/chintu/contents/install.sh | bash
```

For the newest test release, on Ubuntu or a Mac:

```sh
curl -fsSL https://raw.githubusercontent.com/mohyt/chintu/main/install.sh | bash -s -- --pre
```

`--version 0.6.0` pins a version (see `--help` for the rest). Running the same command later upgrades Chintu in place: it stops the running tray and gateway, installs, and starts them again. On a first install it also offers to set up [Ataria](19-using-chintu.md#ataria-daily-board). The `.deb` bundles wheels for the system Python 3.12, 3.13 and 3.14, so it installs on Ubuntu 24.04, Ubuntu 26.04 and Debian 13.

<img src="images/install/ubuntu-1-installer.png" width="700" alt="Terminal output of the one-line installer on Ubuntu: checksum verified, chintu-desktop 0.4.2 installed, login item created, Chintu running in the top panel">


## Pair your phone with a computer

On the computer:

1. Click the Chintu icon in the menu bar (Mac) or top bar (Ubuntu) and choose **Enable Tailscale Serve…**.
2. Choose **Confirm: expose the gateway to the whole tailnet**. This makes the gateway reachable from devices on your tailnet only, not from the internet. A notification confirms the tailnet address.
3. Choose **Show pairing QR**. A window titled "Pair \<Computer\>" shows a QR code. The code works once and expires after 10 minutes; **Refresh** makes a new one.

<p>
  <img src="images/install/ubuntu-2-tray-menu.png" width="420" alt="Chintu tray menu on Ubuntu before Serve is on: Tailscale connected, Tailscale Serve off, Enable Tailscale Serve, Show pairing QR">
  <img src="images/install/ubuntu-4-pairing-qr.png" width="300" alt="Pair Cobra window with the QR code blurred for this screenshot, a 10 minute countdown and Refresh and Close buttons">
</p>
<img src="images/install/ubuntu-3-serve-enabled.png" width="520" alt="Notification from Chintu: Available within your tailnet, with the tailnet address of the computer">

On the phone:

1. Tap the computer selector at the bottom of the home screen (**Add a computer** before the first pairing).
2. Tap **Add a computer**, then **Scan the QR code shown by the computer**. The form fills in the address, name and one-time secret.
3. Adjust the spoken name or add voice aliases if you like, then tap **Save & connect**.

<p>
  <img src="images/install/phone-5-add-computer.png" width="240" alt="Add a computer form on the phone with name, voice aliases, address, enrollment secret and the Scan the QR code shown by the computer button">
</p>

Without a desktop, run `chintu-desktop pair` on that computer, in a terminal wide enough for the QR code, and scan it the same way.

Pair each computer separately. After the first one, the other computers on your tailnet appear under "Also on your Tailscale network"; tap one to open its pairing form, then scan that computer's QR code. Switch between computers by voice, using their names or aliases: "Chintu, switch to my Mac" or "Chintu, connect me to Cobra".


## Uninstall

**Ubuntu / Debian**

```sh
chintu-desktop uninstall-autostart
chintu-desktop uninstall-service   # only if Chintu ran in the background
sudo apt purge chintu-desktop
tailscale serve reset          # only if you enabled Serve
```

Your Chintu folder stays. Deleting it also deletes **your vault and voice notes** when they are inside it, so move `vaults/` out first if you want to keep them.

**Mac**

1. Quit Chintu from the menu bar.
2. If you installed the login item: `/Applications/Chintu.app/Contents/MacOS/chintu-desktop uninstall-autostart`.
3. Delete `/Applications/Chintu.app`. Your Chintu folder stays; deleting it also deletes the vault and voice notes inside it.
4. If you enabled Serve: `tailscale serve reset` (with the Tailscale CLI, for example `/Applications/Tailscale.app/Contents/MacOS/Tailscale serve reset`).

**Phone**

Uninstall the app. Then, on each computer you no longer want to reach from that phone, revoke it from the tray: **Paired phones ▸ Revoke \<name\>…**, then confirm. Without a desktop: `chintu-desktop gateway revoke --client-id <id>`, with the id from `chintu-desktop status`.
