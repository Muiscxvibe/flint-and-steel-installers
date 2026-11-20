# Flint and Steel · PS4 plugin installer

Install the Flint and Steel online plugin for **Minecraft PlayStation 4 Edition 1.95 (`CUSA00265`)**. The installer finds your PS4 on your local network and sets up the official LCE Server automatically.

[Download the complete ZIP](https://github.com/Muiscxvibe/flint-and-steel-installers/releases/latest/download/Flint-and-Steel-Online-Installer.zip) · [Release notes and SHA-256](https://github.com/Muiscxvibe/flint-and-steel-installers/releases/latest)

## Install

1. Load GoldHEN on a jailbroken PS4. In GoldHEN settings, turn on **Enable Plugins** and **FTP Server**.
2. **Close Minecraft completely**. On the home screen, highlight Minecraft and choose **OPTIONS → Close Application** if it is running.
3. Put your computer and PS4 on the same home network, then extract the complete release ZIP. Keep all the extracted files together.
4. Run the launcher for your computer and confirm Minecraft is closed.

| Computer | Launcher |
| --- | --- |
| Windows | Open **Install Plugin (Windows).bat**. It uses Windows PowerShell. |
| macOS | Open **Install Plugin (macOS).command**, or open Terminal in the extracted folder and run `python3 install_plugin.py`. Requires Python 3. |
| Linux | Open a terminal in the extracted folder and run `sh 'Install Plugin (Linux).sh'`. Requires Python 3. |

5. Wait for **Done**, then open Minecraft. If the game offers an update, choose **Update Later** to stay on 1.95. Open **Play Game → Join → LCE Server** and sign in on the PS4.

## If setup stops

- **PS4 not found.** Check GoldHEN is loaded, FTP is on, and both devices are on the same home network. Disconnect a VPN or move off guest Wi-Fi and retry.
- **More than one PS4 found.** Turn FTP off on the other consoles, then retry.
- **Checksum failed.** Extract a fresh copy of the release ZIP. The launchers can verify their bundled files without touching a console. Run `python3 install_plugin.py --dry-run` on macOS or Linux, or run `"Install Plugin (Windows).bat" -DryRun` from Command Prompt.
- **The game stops starting after install.** With Minecraft closed, restore the previous `/data/GoldHEN/plugins.ini` from the `plugins.ini.bak-<suffix>` reported by the installer, if present. During a first install without a prior INI, set the new `mc195_lce_session_…prx` entry to `false` in the `[CUSA00265]` section. Previous plugin files stay on the console.
- **Still stuck.** In Discord’s **help-and-ideas** forum, include your Minecraft version, the installer’s build line, your computer’s OS, and the error text with personal details redacted.

## Inspect the installer

[Windows PowerShell source](install_plugin.ps1) · [macOS and Linux Python source](install_plugin.py) · [Plugin build and SHA-256](builds.json)

Both installers verify the bundled PRX and server certificate before looking for GoldHEN FTP on your local network. They place the plugin under `/data/GoldHEN/plugins/`, activate it for `CUSA00265`, and back up any configuration they replace. The game server and account service are fixed to the official LCE Server. An existing console sign-in identity is preserved. The bundled PEM is the public certificate the plugin uses to verify its server.

The release ZIP includes the compiled PS4 plugin. This repository contains the installer and launcher source. GoldHEN’s plugin and FTP documentation is available in its official repositories. [GoldHEN](https://github.com/GoldHEN/GoldHEN) · [GoldHEN plugins](https://github.com/GoldHEN/GoldHEN_Plugins_Repository)
