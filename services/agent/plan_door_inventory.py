"""Anonymous subscription counts, separate from credential rows and call capacity."""

import math
from collections import Counter
from datetime import UTC, datetime

try:
    from plan_door_auth_store import extract_chatgpt_account_id
except ModuleNotFoundError as exc:
    if exc.name != "plan_door_auth_store":
        raise
    from services.agent.plan_door_auth_store import extract_chatgpt_account_id


def reset_at(value, now: float) -> str | None:
    """Only an actual future provider reset. Token expiry is unrelated."""
    if type(value) not in (int, float) or not now < value < 253402300799 or not math.isfinite(value):
        return None
    return datetime.fromtimestamp(value, UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def account_inventory(entries, listed) -> dict:
    """Use the OAuth store's account identity in memory only. A working copy wins over a stale one."""
    rank = {"ready": 0, "degraded": 1, "resting": 2, "signed_out": 3}
    accounts = {}
    unknown = 0
    for entry, row in zip(entries, listed, strict=True):
        identity = extract_chatgpt_account_id(entry.access_token)
        if not identity:
            unknown += 1
            continue
        # Among resting copies prefer the earliest known reset, if any.
        candidate = (rank[row["state"]], row.get("resetAt") or "~")
        if identity not in accounts or candidate < accounts[identity]:
            accounts[identity] = candidate

    counts = Counter(priority for priority, _ in accounts.values())
    return {
        "signedIn": len(accounts) - counts[rank["signed_out"]],
        "ready": counts[rank["ready"]],
        "resting": counts[rank["resting"]],
        "degraded": counts[rank["degraded"]],
        "signedOut": counts[rank["signed_out"]],
        "duplicateEntries": len(listed) - unknown - len(accounts),
        "unidentifiedEntries": unknown,
        "resetsAt": sorted(reset for priority, reset in accounts.values()
                           if priority == rank["resting"] and reset != "~"),
    }
