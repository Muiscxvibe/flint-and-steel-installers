# Flint and Steel · PS4 plugin installer

Install the Flint and Steel online plugin for **Minecraft PlayStation 4 Edition 1.95 (`CUSA00265`)**. The installer always downloads the **current official plugin build** from GitHub, checks its SHA-256, finds your PS4 on your local network and sets up the official LCE Server automatically.

[Download the complete ZIP](https://github.com/Muiscxvibe/flint-and-steel-installers/releases/latest/download/Flint-and-Steel-Online-Installer.zip) · [Release notes and SHA-256](https://github.com/Muiscxvibe/flint-and-steel-installers/releases/latest)

## Install

1. Load GoldHEN on a jailbroken PS4. In GoldHEN settings, turn on **Enable Plugins** and **FTP Server**.
2. **Close Minecraft completely**. On the home screen, highlight Minecraft and choose **OPTIONS → Close Application** if it is running.
3. Put your computer and PS4 on the same home network and make sure the computer is online. Download and extract the current release ZIP and keep the extracted files together. If you already installed the plugin using an older ZIP, run the new installer once to switch your server list and account connection to EU LCE. Your console sign-in identity is preserved.
4. Run the launcher for your computer and confirm Minecraft is closed.

| Computer | Launcher |
| --- | --- |
| Windows | Open **Install Plugin (Windows).bat**. It uses Windows PowerShell. |
| macOS | Open **Install Plugin (macOS).command**, or open Terminal in the extracted folder and run `python3 install_plugin.py`. Requires Python 3. |
| Linux | Open a terminal in the extracted folder and run `sh 'Install Plugin (Linux).sh'`. Requires Python 3. |

5. Wait for **Done**, then open Minecraft. If the game offers an update, choose **Update Later** to stay on 1.95. Open **Play Game → Join → EU LCE** and sign in on the PS4. Battle, Tumble and Glide have their own entries.

## If setup stops

- **PS4 not found.** Check GoldHEN is loaded, FTP is on, and both devices are on the same home network. Disconnect a VPN or move off guest Wi-Fi and retry.
- **More than one PS4 found.** Turn FTP off on the other consoles, then retry.
- **Could not reach GitHub.** The installer needs internet access to fetch the current plugin. It never installs an older copy instead. Check your connection and retry.
- **The current official build is not available for public download yet.** A new build was just announced and its download is still being prepared. Nothing was installed. Try again later.
- **Checksum failed.** For the plugin download, just retry. For `lce-account-ca.pem`, extract a fresh copy of the release ZIP. To check everything without touching a console, run `python3 install_plugin.py --dry-run` on macOS or Linux, or run `"Install Plugin (Windows).bat" -DryRun` from Command Prompt.
- **Download blocked on this computer.** Download `mc195_lce_session_<build>.prx` for the current build from the [plugin releases](https://github.com/Muiscxvibe/lce-ps4-superplugin/releases) in a browser, then run `python3 install_plugin.py --file /full/path/to/that.prx`, or `"Install Plugin (Windows).bat" -File "C:\full\path\to\that.prx"`. The file must still match the current official SHA-256.
- **The game stops starting after install.** With Minecraft closed, restore the previous `/data/GoldHEN/plugins.ini` from the `plugins.ini.bak-<suffix>` reported by the installer, if present. During a first install without a prior INI, set the new `mc195_lce_session_…prx` entry to `false` in the `[CUSA00265]` section. Previous plugin files stay on the console.
- **Still stuck.** In Discord’s **help-and-ideas** forum, include your Minecraft version, the installer’s build line, your computer’s OS, and the error text with personal details redacted.

## Inspect the installer

[Windows PowerShell source](install_plugin.ps1) · [macOS and Linux Python source](install_plugin.py) · [Current official build and SHA-256](https://github.com/Muiscxvibe/lce-ps4-superplugin/blob/main/official-builds.json)

Both installers read `current` and its `prx_sha256` from the plugin repository's [`official-builds.json`](https://github.com/Muiscxvibe/lce-ps4-superplugin/blob/main/official-builds.json), download that build's PRX from the public GitHub release, and refuse to continue unless its SHA-256 matches. They also verify the bundled server certificate before looking for GoldHEN FTP on your local network. They place the plugin under `/data/GoldHEN/plugins/`, activate it for `CUSA00265`, and back up any configuration they replace. The game server and account service are fixed to the official LCE Server. An existing console sign-in identity is preserved. The bundled PEM is the public certificate the plugin uses to verify its server.

The release ZIP does not include a compiled plugin, so it never goes stale. This repository contains the installer and launcher source; `python3 -m unittest discover -s tests` runs the installer tests and `python3 scripts/build_release.py` builds the ZIP. GoldHEN’s plugin and FTP documentation is available in its official repositories. [GoldHEN](https://github.com/GoldHEN/GoldHEN) · [GoldHEN plugins](https://github.com/GoldHEN/GoldHEN_Plugins_Repository)
