# iPhone, iPad and browsers

Decision D53 · Requirement FR-54

The gateway serves a web app at `https://<computer>.<tailnet>.ts.net/app/`. It needs no Apple account, no Xcode and no installation from a store, and it is updated together with the computer. It works in any current browser that can reach the computer over Tailscale.

## Put it on the Home Screen

1. Turn on Tailscale on the iPhone or iPad.
2. On the computer, open Chintu, choose **Show pairing QR**, then **iPhone, iPad or browser**. In a terminal: `chintu-desktop pair --web`.
3. Scan the code with the device's camera and open the link.
4. Tap **Copy the code**, then Share, then **Add to Home Screen**.
5. Open Chintu from the Home Screen and tap **Paste the code**.

The Home Screen app keeps its own storage, apart from Safari's; that is why the code is copied. The code works once, for ten minutes. Each computer has its own page, so a second computer is a second icon.

## What it does

| | Web app |
|---|---|
| Chats with any agent, model and permission offered; saved sessions; stop; restart with a recap | Yes |
| Cards, decisions, sending a result back, the Agents page | Yes |
| Notes: read, write, add to one | Yes |
| Screen control: the question, **Allow once** and **Don't allow** | Yes |
| Ataria dashboard | Opens in the same window |
| iPad: list and chat side by side | Yes |
| Talk, and hear the answer | Where the browser offers speech recognition; otherwise the microphone on the keyboard |
| Alerts while it is closed | Not yet |
| Listening with the screen locked, the wake word, choosing an audio device | No; a web page cannot |

## How it is protected

- The files hold no data and no secret, and are the same for everyone who can reach the gateway. Every request needs the device's token, exactly like the phone app's, and the device can be revoked from the tray.
- The pairing secret is after the `#` of the link. A browser does not send that part to a server, and the page removes it from the address at once.
- The token is kept in the browser's storage for this address. A script on the page could read it, so the page's policy runs only the gateway's own files, connects only to the gateway and cannot be framed, and what agents write is placed as text, never as HTML.
- A decision that needs an unlocked phone is accepted from a visible page: a web page cannot be seen or tapped on a locked device, and cannot ask the system.
