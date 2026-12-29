"""Everything this app keeps on your own machine, in one command.

    python3 -m twin.offline            # get whatever is missing
    python3 -m twin.offline --fresh    # and replace the maps with newer ones

It needs no key and no account. What is already here is left alone. If one
part cannot be fetched the rest still are, and the app runs without it.
"""
from __future__ import annotations

import argparse
import os
import sys

from . import outlines, routes, streetmap, uprn

BIRMINGHAM = (52.48, -1.90)


def _addresses(fresh, log):
    at = os.path.join(os.path.dirname(os.path.abspath(uprn.DB_PATH)),
                      "osopenuprn_csv.zip")
    uprn.download(at, log=log)
    uprn.build(at, near=BIRMINGHAM, km=40.0, log=log)
    os.unlink(at)                               # 620 MB nobody needs again


# name, is it here?, get it. Addresses last: it is by far the biggest, and
# --fresh leaves it alone because property numbers hardly change.
PARTS = (
    ("street map", lambda: streetmap.local() is not None,
     lambda fresh, log: streetmap.get_area(BIRMINGHAM, 40.0, log=log), True),
    ("house outlines", lambda: outlines.facts() is not None,
     lambda fresh, log: outlines.get(fresh=fresh, log=log), True),
    ("directions", lambda: routes.installed() is None,
     lambda fresh, log: routes.get(log=log), True),
    ("addresses", uprn.available, _addresses, False),
)


def run(fresh=False, parts=PARTS, log=print):
    """[names that could not be fetched]"""
    failed = []
    for name, here, get, ages in parts:
        if here() and not (fresh and ages):
            log(f"{name}: already here")
            continue
        log(f"{name}: getting it")
        try:
            get(fresh, lambda m: log("   " + m))
            log(f"{name}: ready")
        except Exception as e:                  # the others are still worth it
            failed.append(name)
            log(f"{name}: NOT done. {e}")
    return failed


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--fresh", action="store_true",
                    help="replace the maps with newer ones")
    return 1 if run(ap.parse_args(argv).fresh) else 0


if __name__ == "__main__":
    sys.exit(main())
