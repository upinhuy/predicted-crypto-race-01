"""Sandbox entrypoint for predicted-crypto-race-01 (program/v1, Python 3.13, stdlib only).

Copies PREDICTED.json from the repository root (/bot) to /output/PREDICTED.json.
Nothing else written by this program is scored. The live trading bot (bot.py)
runs outside the sandbox on the entrant's own machine against
https://api.predicted.gg; this sandbox runs with no network and
env_secrets: false, so this file reads no secrets and makes no network calls.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    output_dir.mkdir(parents=True, exist_ok=True)
    src = bot_dir / "PREDICTED.json"
    dst = output_dir / "PREDICTED.json"
    try:
        # Validate the bind file before copying: it must be JSON holding the
        # handle, the bind order and the signed receipt. Validation only reads;
        # the copy below stays byte-identical so the two sandbox runs agree.
        doc = json.loads(src.read_text(encoding="utf-8"))
        for key in ("handle", "order", "receipt"):
            if key not in doc:
                print(f"PREDICTED.json is missing {key!r}", file=sys.stderr)
                return 1
        if not doc["receipt"].get("signature"):
            print("PREDICTED.json receipt carries no signature", file=sys.stderr)
            return 1
    except (OSError, ValueError) as exc:
        print(f"PREDICTED.json could not be read from {bot_dir}: {exc}", file=sys.stderr)
        return 1
    try:
        shutil.copyfile(src, dst)
    except OSError as exc:
        print(f"PREDICTED.json could not be copied from {bot_dir}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
