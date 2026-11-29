"""The key a character's data is kept under in the app's files: "Name-Realm", as the add-on sends it (ns.CharKey).

The realm part is not to be relied on. Client 1.60.1 of WoW Forever gives no realm name (GetRealmName() is "", so
since 21.11 a character comes as "Name-"), the clients before it gave the realm's name, and a client that does not
know it gives "?". So every store that keeps something per character (memory.json, flights.json, long_routes.json)
finds the character's data under any key of its name and folds it into the key the add-on sends now, when it is
asked for that character: the data written before the realm went missing (or came back) is moved, once. Two
characters of one name on two realms stay apart when both realms are known; a key with no realm is then neither's."""

from __future__ import annotations

import re
from typing import Any, Callable


def parts(key: Any) -> tuple[str, str]:
    """(name, realm) of a key; the realm "" when the add-on did not know it. (A name has no "-", a realm can.)"""
    name, _, realm = str(key or "").partition("-")
    realm = re.sub(r"\s+", " ", realm).strip()
    return name.strip(), "" if realm == "?" else realm


def others(keys, key: str) -> list[str]:
    """The keys of ``keys`` besides ``key`` that hold data of the character ``key`` names: the same name, and the same
    realm or one of the two realms not known. A key with no realm belongs to the character only while its name has no
    more than one known realm among ``keys`` and ``key``."""
    name, realm = parts(key)
    if not name:
        return []
    same = [k for k in keys if k != key and parts(k)[0] == name]
    realms = {r.casefold() for r in [realm] + [parts(k)[1] for k in same] if r}
    return [k for k in same if parts(k)[1].casefold() == realm.casefold()
            or (not (parts(k)[1] and realm) and len(realms) <= 1)]


def fold(data: dict, key: str, merge: Callable[[Any, Any], Any]) -> bool:
    """The entries of ``data`` that hold the character ``key`` names under other keys, folded into ``data[key]``:
    ``merge(kept, other) -> the value kept``, with ``kept`` None while ``key`` has nothing, the other keys taken the
    newest first (the last written into the file first). Returns whether ``data`` changed: the store saves it then."""
    if not isinstance(data, dict):
        return False
    found = others(list(data), key)
    if not found:
        return False
    kept = data.get(key)
    for k in reversed(found):
        kept = merge(kept, data.pop(k))
    if kept is None:
        data.pop(key, None)
    else:
        data[key] = kept
    return True
