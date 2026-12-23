#!/usr/bin/env python3
"""Make today's dated copy of what can't be rebuilt (utils/core/dated_copies.py).

    venv/bin/python3 tools/maintenance/dated_copies.py            # today's copy, now
    venv/bin/python3 tools/maintenance/dated_copies.py --list     # the copies there are

Where and how many: `backup:` in the config. The bot runs this once a day when
`backup.enabled` is true; by hand it runs whatever that says. A line starting
with `!` is something to look at. Exits 1 when there is no copy.

To put something back: stop the bot, copy the file or folder from the day you
want over the live one, start the bot.
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true", help="show the copies there are and stop")
    args = ap.parse_args()
    from utils.core import dated_copies as dc
    from utils.infrastructure.system.yaml_config import config
    where = str(config.get("backup.dir", "") or "")
    if args.list:
        folder = dc.there(where)
        if folder is None:
            print(f"{where or 'backup.dir'} isn't there")
            return 1
        print("\n".join(dc.copies(folder)) or "no copies yet")
        return 0
    os.nice(15)
    try:
        said, look = dc.run(where, int(config.get("backup.keep_daily", 7)), int(config.get("backup.keep_weekly", 4)),
                            int(config.get("backup.keep_monthly", 6)))
    except dc.NotCopied as e:
        dc.keep_stamp(False, str(e), where)
        print(f"No dated copy today: {e}")
        return 1
    dc.keep_stamp(True, said, where)
    for line in look:
        print(f"! {line}")
    print(said)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
