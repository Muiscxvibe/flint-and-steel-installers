# ps4plugins: the PS5 plugin loader

`ps4plugins.elf` is a PS5 payload that loads GoldHEN-style PS4 plugins listed in `/data/GoldHEN/plugins.ini`
into PS4 games on a jailbroken PS5. It runs in the background, keeps one copy of itself, and logs to
`/data/ps5-plugin-port/loader.log`. Upload any file to `/data/ps5-plugin-port/stop` to make it exit.

## Licence and source

Copyright (C) 2026 Flint and Steel. Parts are derived from [ps5-payload-dev/elfldr](https://github.com/ps5-payload-dev/elfldr)
(`pt.c`, Copyright (C) 2024 John Tornblom) and [ps5-payload-dev/sdk](https://github.com/ps5-payload-dev/sdk).
This loader is free software under the GNU General Public License, version 3 or later, without any warranty.
The full licence text is in [LICENSE](LICENSE).

This folder is its source: `main.c`, `pt.c`, `pt.h` and `Makefile`. It was built with ps5-payload-dev/sdk at commit
[`6dfb63e`](https://github.com/ps5-payload-dev/sdk/tree/6dfb63e80473652badecb1bbe56897a884fd0733):

    make PS5_PAYLOAD_SDK=/path/to/sdk-install
    llvm-strip --strip-debug ps4plugins.elf

After rebuilding, update the loader's SHA-256 in `install_plugin.py` and `install_plugin.ps1`.
