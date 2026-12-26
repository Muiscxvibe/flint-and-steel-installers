# Flint and Steel · PS4 and PS5 plugin installer

Install the Flint and Steel online plugin for **Minecraft PlayStation 4 Edition 1.95 (`CUSA00265`)** on a jailbroken PS4, or on a jailbroken PS5 that runs that PS4 version. The installer always downloads the **current official plugin build** for your console from GitHub, checks its SHA-256, finds the console on your local network and sets up the official LCE Server automatically. Version 1.4.0.

[Download the complete ZIP](https://github.com/Muiscxvibe/flint-and-steel-installers/releases/latest/download/Flint-and-Steel-Online-Installer.zip) · [Release notes and SHA-256](https://github.com/Muiscxvibe/flint-and-steel-installers/releases/latest)

## Install on PS4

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

## Install on PS5

The PS5 needs its own official plugin build. Until one is published the installer says so and installs nothing; it never puts the PS4 build on a PS5.

Turn these on first:

- Your PS5 jailbreak, with its **ELF loader** (port 9021).
- If FTP is off and the PS5 refuses the connection, check the address shown against Settings > Network > Connection Status > View Connection Status. Answer **y** only for your own PS5 on a trusted network. The installer downloads [ftpsrv v0.23](https://github.com/ps5-payload-dev/ftpsrv/releases/tag/v0.23), checks its SHA-256 and starts it for this session. FTP can remain accessible to other devices on your network until you stop it or restart. It is never added to autoload.
- If the connection times out, start ftpsrv manually and check that both devices can communicate. You can enter the correct IP after a failed automatic search.
- **Payload Manager** with **Autoload** turned on (recommended). The installer adds the plugin loader to its autoload list and keeps your other entries.

Then:

1. Have Minecraft **1.95** installed on the PS5 and **close it completely**.
2. Run the launcher for your computer, as for the PS4. If it finds more than one console, pick the PS5 from the list.
3. Wait for **Done**. Start Minecraft **from the PS5 home screen** and choose **Update Later**. Do not start it from a web tool or payload menu: that can make the PS5 download Sony's update.

The loader has to be running before Minecraft starts. With Payload Manager it starts after each jailbreak. **Without Payload Manager, run the installer again after every PS5 restart**, with Minecraft closed.

The loader has been tested on PS5 firmware 13.40 only. It is free software (GPLv3 or later); its source and licence are in [ps5-loader](ps5-loader/README.md). The installer puts it at `/data/pldmgr/payloads/local/ps4plugins/` and adds `local/ps4plugins` to `/data/pldmgr/autoload.txt`, with a `.bak-<suffix>` copy of anything it replaces. To remove it, delete that line.

## If setup stops

- **No console found.** PS4: check GoldHEN is loaded and FTP is on. PS5: check the jailbreak, its ELF loader and ftpsrv. Both devices must be on the same home network. Disconnect a VPN or move off guest Wi-Fi and retry.
- **Found ftpsrv but no ELF loader.** Run your PS5 jailbreak again so its ELF loader is on, then retry.
- **The console does not answer on FTP port 2121.** On the PS5, start ftpsrv again, even if it shows as started. On a PS4, turn on GoldHEN FTP. Then retry.
- **The FTP server is not GoldHEN or ftpsrv.** Another FTP server, such as zftpd, uses the port. Stop it, start ftpsrv and retry.
- **You are asked for the IP address.** The search did not find your console. Type its address (PS5: Settings, Network, View Connection Status) or press Enter to stop.
- **Phone hotspot.** It works but can be slow. Keep the hotspot page open on the phone while you install.
- **More than one console found.** Type the number of the one to install on.
- **The console says it is a PS4, but it also has an ELF loader.** Answer `y` only if it really is a PS4. If it is a PS5, answer `n`, stop the other FTP server and start ftpsrv.
- **Setup stops partway.** The installer puts your old settings back by itself. If it prints **Restore failed**, copy the `.bak-<suffix>` file back yourself, if there is one. Then run the installer again.
- **No official PS5 plugin build is published yet.** Nothing was installed. Try again later.
- **ftpsrv cannot check uploads.** Update ftpsrv on the PS5 and retry.
- **The Payload Manager autoload list is full.** Remove an entry you do not need in Payload Manager, then run the installer again.
- **Plugin does not load on PS5.** The loader writes `/data/ps5-plugin-port/loader.log`. Make sure it was running before you started Minecraft.
- **Could not reach GitHub.** The installer needs internet access to fetch the current plugin. It never installs an older copy instead. Check your connection and retry.
- **The current official build is not available for public download yet.** A new build was just announced and its download is still being prepared. Nothing was installed. Try again later.
- **Checksum failed.** For the plugin download, just retry. For `lce-account-ca.pem`, extract a fresh copy of the release ZIP. To check everything without touching a console, run `python3 install_plugin.py --dry-run` on macOS or Linux, or run `"Install Plugin (Windows).bat" -DryRun` from Command Prompt.
- **Download blocked on this computer.** Download `mc195_lce_session_<build>.prx` for the current build from the [plugin releases](https://github.com/Muiscxvibe/lce-ps4-superplugin/releases) in a browser, then run `python3 install_plugin.py --file /full/path/to/that.prx`, or `"Install Plugin (Windows).bat" -File "C:\full\path\to\that.prx"`. The file must still match the current official SHA-256.
- **The game stops starting after install.** With Minecraft closed, restore the previous `/data/GoldHEN/plugins.ini` from the `plugins.ini.bak-<suffix>` reported by the installer, if present. During a first install without a prior INI, set the new `mc195_lce_session_…prx` entry to `false` in the `[CUSA00265]` section. Previous plugin files stay on the console.
- **Still stuck.** In Discord’s **help-and-ideas** forum, include your Minecraft version, the installer’s build line, your computer’s OS, and the error text with personal details redacted.

## Inspect the installer

[Windows PowerShell source](install_plugin.ps1) · [macOS and Linux Python source](install_plugin.py) · [Current official build and SHA-256](https://github.com/Muiscxvibe/lce-ps4-superplugin/blob/main/official-builds.json)

Both installers read `current` and its `prx_sha256` from the plugin repository's [`official-builds.json`](https://github.com/Muiscxvibe/lce-ps4-superplugin/blob/main/official-builds.json), download that build's PRX from the public GitHub release, and refuse to continue unless its SHA-256 matches. They also verify the bundled server certificate (and, for a PS5, the bundled loader) before writing anything. A PS4 is recognised by its GoldHEN FTP greeting; a PS5 by the ftpsrv greeting together with an open ELF loader port, and if it has no Payload Manager the installer asks you to confirm. It also asks if a console that says it is a PS4 has that port open. The PS5 build is the one named by `current_ps5` in the build list. They place the plugin under `/data/GoldHEN/plugins/`, activate it for `CUSA00265`, and back up any configuration they replace. The game server and account service are fixed to the official LCE Server. An existing console sign-in identity is preserved. The bundled PEM is the public certificate the plugin uses to verify its server.

The release ZIP does not include a compiled plugin, so it never goes stale; it does include the small PS5 loader with its source. This repository contains the installer and launcher source; `python3 -m unittest discover -s tests` runs the installer tests and `python3 scripts/build_release.py` builds the ZIP. GoldHEN’s plugin and FTP documentation is available in its official repositories. [GoldHEN](https://github.com/GoldHEN/GoldHEN) · [GoldHEN plugins](https://github.com/GoldHEN/GoldHEN_Plugins_Repository)
