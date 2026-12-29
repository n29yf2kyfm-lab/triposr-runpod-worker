"""What somebody said a house looks like, kept for next time.

No public record holds a front door's colour, so once a person has looked
and said, typing the same address again must not go back to guessing. The
choices sit in one small file on this machine, never in the repository and
never sent anywhere. Houses are filed under a hash, so the file is not a
list of addresses.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading

_lock = threading.Lock()


def _path():
    return os.environ.get("TWIN_LOOKS", os.path.join(
        os.path.expanduser("~"), ".twin", "looks.json"))


def _read():
    try:
        with open(_path()) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def key(uprn=None, feature_id=None):
    """The same house however it was found, or None if it has no identity."""
    ident = f"uprn:{uprn}" if uprn else f"map:{feature_id}" if feature_id \
        else None
    return ident and hashlib.sha256(ident.encode()).hexdigest()[:32]


def recall(k):
    return dict(_read().get(k) or {}) if k else {}


def keep(k, project):
    """File what this project's own history says about the look. Undoing it
    all forgets it. Failing to write must never fail the edit."""
    if not k:
        return
    look = {}
    for c in project.commands:
        if c.kind == "set_look":
            look.update({a: v for a, v in c.params.items()
                         if v not in (None, "")})
    with _lock:
        all_ = _read()
        if (all_.get(k) or {}) == look:
            return
        if look:
            all_[k] = look
        else:
            all_.pop(k, None)
        try:
            os.makedirs(os.path.dirname(_path()) or ".", exist_ok=True)
            tmp = _path() + ".part"
            with open(tmp, "w") as f:
                json.dump(all_, f, indent=1, sort_keys=True)
            os.replace(tmp, _path())
        except OSError:
            pass
