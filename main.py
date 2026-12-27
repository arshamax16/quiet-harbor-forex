"""Quiet Harbor Forex entrypoint.

The make.fun sandbox runs this file with no network and no secrets. Its one
job is to hand the bind-by-receipt file to the scorer: copy PREDICTED.json
from the repository mount (/bot) into /output, byte for byte, so repeated
runs produce identical output. The live trading logic lives in strategy.py
and runs on our own infrastructure against predicted.gg; nothing here
trades, reads credentials, or touches the network.
"""

import os
import sys

MAX_BIND_BYTES = 16384  # the scorer's hard cap on PREDICTED.json

# The grader runs `python3 -P -s /bot/main.py`, which keeps this file's own
# folder off sys.path. Put it back so sibling modules stay importable if
# this entrypoint ever needs one.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def source_path():
    """Locate PREDICTED.json: the sandbox mount first, then beside main.py."""
    mounted = "/bot/PREDICTED.json"
    if os.path.isfile(mounted):
        return mounted
    beside = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "PREDICTED.json")
    if os.path.isfile(beside):
        return beside
    raise FileNotFoundError("PREDICTED.json not found at /bot or beside main.py")


def main():
    src = source_path()
    out_dir = "/output" if os.path.isdir("/output") else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "output")
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, "PREDICTED.json")
    # Copy raw bytes only: no parsing, no re-serialising, so the output is
    # exactly the committed bind file on every run.
    with open(src, "rb") as f:
        payload = f.read()
    if not payload or len(payload) > MAX_BIND_BYTES:
        raise ValueError("PREDICTED.json size outside the scorer's cap")
    with open(dst, "wb") as f:
        f.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
