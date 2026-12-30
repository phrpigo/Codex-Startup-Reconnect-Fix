# Codex Reconnect Fix

[简体中文](README.md) · **English**　|　[Install with an AI assistant](#install-with-an-ai-assistant) · [Windows x64 releases](https://github.com/phrpigo/Codex-Startup-Reconnect-Fix/releases) · [Report an issue](https://github.com/phrpigo/Codex-Startup-Reconnect-Fix/issues)

Every time I quit and reopened Codex on Windows, the first message would get stuck on `Reconnecting 1/5`, sometimes all the way to `5/5`. Once the first reply came through, the rest of the conversation worked normally.

My logs showed WebSocket timeouts, retries and a fallback to HTTP. I added the local proxy I was already using to the Codex `.env` file. After restarting Codex, I went several days without seeing the startup retries again. I built this utility so others could check their logs, preview the same change and undo it if needed.

> **Who this is for**　If the first message often retries and you already use a trusted local HTTP proxy, this workaround may help. The initial scan is read-only. You can use **Activity** to inspect the logs even without a proxy.

| Latest 5/5 | Latest first turn |
| :---: | :---: |
| ![An earlier request reached 5/5 retries and completed after HTTP fallback](docs/images/retries-en.png) | ![A later first turn completed over WebSocket with no retries observed](docs/images/reply-en.png) |

*These screenshots use simulated data. The retries on the left happened at 09:10. The first turn on the right started at 09:24. Check the timestamps to see whether an older error is still happening.*

## Install with an AI assistant

Copy the entire prompt below into an assistant that can run commands on your Windows PC. The repository's [AGENTS.md](AGENTS.md) covers installation, self-tests and multiple proxies. To install manually, skip to [Getting started](#getting-started).

```text
Install Codex Reconnect Fix on this Windows PC and investigate repeated
retries on the first message after startup using read-only checks.
https://github.com/phrpigo/Codex-Startup-Reconnect-Fix

Read README.en.md and AGENTS.md in the repository root first.
Check the system architecture and any existing installation.
Prefer the portable Windows x64 build from this repository's Releases.
If no suitable build is available, use an isolated Python virtual environment
to run from source. Run --self-test and check its exit code.

Check the Codex configuration directory, Windows manual proxy, listening port
and latest first turn. If there are multiple proxies or the HTTP port is
unclear, ask me before choosing. Do not guess a port or switch proxies.
Report the install location, launch instructions, self-test result,
diagnostic findings and anything that still needs verification.

I authorize installation and read-only diagnostics only. Leave the real .env,
Windows proxy, registry and TUN settings unchanged. If a repair may help,
show the target file, proposed proxy values and undo steps, then wait for
my approval. Keep secrets, full configuration files and raw logs private.
```

**Verify the first connection separately.** `--self-test` checks startup, repair and undo in a temporary folder. It cannot verify a live WebSocket connection. If your assistant cannot operate the desktop, open the app and follow the steps below. A chat-only assistant can walk you through installation.

## Getting started

1. Check [Releases](https://github.com/phrpigo/Codex-Startup-Reconnect-Fix/releases) for a Windows x64 build. If no build is available yet, [run from source](#run-from-source). Extract the ZIP if applicable and open `Codex-Reconnect-Fix.exe`. No separate Python installation is required. The v0.1.0 build is unsigned.
2. Select **EN** if the app opens in Chinese. Open **Activity** and look for timeouts, retries or HTTP fallback. To try the controls first, use **Practice → Apply fix → Undo**. Leaving practice clears its temporary files.
3. Return to **Local** and open **Details**. Check the file path, proxy address, port and listening process. Verify HTTP support in your proxy app. A listening port alone only tells you a program is using it.
4. If **Apply fix** appears, open the preview. Confirm only if the file and proxy are the ones you intend to use. Skip this step if the proxy addresses already match.
5. **Fully quit and restart Codex.** Send a message and wait for a reply. In the utility, select **Recheck → Activity → Latest first turn**. Check that the timestamp is newer than the change, then look at the transport and peak retries.

You can close the utility after checking the result. Keep your proxy running while it is configured.

## What changes

The default file is `%USERPROFILE%\.codex\.env`. If the utility starts with `CODEX_HOME` set to a local absolute path, it uses the `.env` in that directory. After confirmation, the utility adds or updates only these two settings.

```dotenv
HTTP_PROXY=http://127.0.0.1:7897
HTTPS_PROXY=http://127.0.0.1:7897
```

The port `7897` is an example. Check your proxy app for its **HTTP or mixed port**. Both values use `http://` here because both types of request go through the same local HTTP proxy.

The utility leaves Windows proxy settings, the registry and TUN settings untouched. It does not track proxy changes in the background. Recheck the configuration if you switch apps, change ports or stop using the proxy.

### Why is Apply fix missing?

| What you see | What to check |
| --- | --- |
| Both entries match | No rewrite is needed. If retries continue, look at the latest turn. |
| No listener found or status unknown | Check that your proxy is running on the intended port, then recheck. |
| TUN only, a PAC script, SOCKS only, or separate HTTP and HTTPS addresses | The utility cannot select a single HTTP endpoint from these settings. Review them manually. |
| Duplicate entries, credentials, remote addresses or unsupported syntax | Automatic editing stops to protect existing settings. |

### Undo a change

Select **Undo**, review the preview, confirm and restart Codex. Keep the `reconnect-backups` folder next to `.env`. It holds the changed proxy values and recovery metadata, without copying the entire file.

Undo is available only for changes backed up by this utility. It stops if the proxy entries have since been edited. If the utility created a new `.env`, undo removes it only when the file is still unchanged.

## Reading the activity view

- **Latest first turn** requires a startup marker and evidence of a completed reply, retry or fallback. An event marked *Not observed* may be missing from the available logs.
- **Latest 5/5** searches all scanned turns. It can show an older incident or a retry that occurred midway through a conversation.
- **Before / after** groups first turns by the last modification time of `.env`. Editing an unrelated setting moves the boundary. Turns crossing that boundary or sharing its timestamp are excluded. Counts can overlap. A dash means there are no eligible samples for that group.

The utility reads up to 25,000 recent entries from the most recently updated local Codex log database. It does not send a test request or upload logs. Log formats can change, and network or service issues can also cause retries. The results on one computer cannot establish the cause of every reconnect.

## Run from source

The development environment uses Windows x64 and Python 3.11. From the project root in PowerShell, run the following commands.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B main.py --practice
```

Omit `--practice` to inspect your local configuration. The following command runs the unit tests, builds a single executable and checks repair and undo in a temporary directory.

```powershell
.\.venv\Scripts\python.exe -B build.py
```

The output is `dist\Codex-Reconnect-Fix.exe`.

## Feedback and license

When [reporting an issue](https://github.com/phrpigo/Codex-Startup-Reconnect-Fix/issues), include the Windows and Codex versions, proxy type, steps to reproduce and the status shown in the app. Redact usernames, paths, account details and credentials. Keep your full `.env`, raw logs and backups private.

Independent community project. Unaffiliated with OpenAI. Released under the [MIT License](LICENSE).
