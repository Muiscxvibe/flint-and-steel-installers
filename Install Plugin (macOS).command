#!/bin/sh

cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then
    python3 install_plugin.py "$@"
    result=$?
else
    printf '%s\n' 'Install Python 3, then open this launcher again.'
    result=1
fi
if [ "$#" -eq 0 ] && [ -t 0 ]; then
    printf '\nPress Enter to close. '
    read -r unused
fi
exit "$result"
