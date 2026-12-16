"""Whether a backend can run here, and if not, why and how to fix it.

Every backend answers this itself, in is_available(), because each one needs
different things: a package, downloaded models, an API key, a switch. These
helpers keep the common checks and the wording the same across backends.
The registry calls is_available() once, when the engine is built, and logs the
reason for each backend it drops.
"""

import importlib.util
from dataclasses import dataclass


@dataclass(frozen=True)
class Availability:
    ok: bool
    reason: str = ""

    def __bool__(self) -> bool:
        return self.ok


AVAILABLE = Availability(True)


def unavailable(reason: str) -> Availability:
    return Availability(False, reason)


def require_packages(*modules: str, install: str) -> Availability:
    """Available when every module can be imported; else names the missing ones and the install command."""
    missing = [m for m in modules if importlib.util.find_spec(m) is None]
    if missing:
        return unavailable(f"{', '.join(missing)} not installed (install with: {install})")
    return AVAILABLE
