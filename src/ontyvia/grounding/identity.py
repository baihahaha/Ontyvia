"""Identity links between business keys and source identifiers (decision D4)."""

from __future__ import annotations

from typing import Protocol

from ontyvia.core.store import Store, now
from ontyvia.errors import Conflict, NotFound


class IdentityLinkProvider(Protocol):
    def to_source(self, link_set: str, keys: list[str]) -> dict[str, list[str]]: ...
    def to_business(self, link_set: str, source_keys: list[str]) -> dict[str, str]: ...


class BuiltInLinks:
    """Fallback for enterprises without a master data system. Holds identifiers only."""

    def __init__(self, store: Store):
        self.store = store

    def add(self, link_set: str, business_key: str, source_key: str, origin: str, confirmed=True):
        existing = self.store.one("SELECT * FROM identity_links WHERE link_set=? AND source_key=?", link_set, source_key)
        if existing and existing["status"] == "confirmed" and existing["business_key"] != business_key:
            raise Conflict(f"{source_key} is already linked to {existing['business_key']}")
        if existing and existing["status"] == "confirmed":
            return
        self.store.run("INSERT OR REPLACE INTO identity_links VALUES (?,?,?,?,?,?)", link_set, business_key, source_key,
                       "confirmed" if confirmed else "candidate", origin, now())

    def confirm(self, link_set: str, source_key: str, actor: str):
        done = self.store.run("UPDATE identity_links SET status='confirmed', updated_at=? WHERE link_set=? AND "
                              "source_key=? AND status='candidate'", now(), link_set, source_key)
        if not done.rowcount:
            raise NotFound(f"No candidate link for {source_key}")
        self.store.audit(actor, "identity.confirmed", f"{link_set}/{source_key}")

    def candidates(self) -> list[dict]:
        return self.store.all("SELECT * FROM identity_links WHERE status='candidate' ORDER BY link_set, source_key")

    def _lookup(self, link_set, column, keys):
        rows = []
        for i in range(0, len(keys), 500):
            part = keys[i:i + 500]
            rows += self.store.all(
                f"SELECT * FROM identity_links WHERE link_set=? AND status='confirmed' "
                f"AND {column} IN ({','.join('?' * len(part))})", link_set, *part)
        return rows

    def to_source(self, link_set, keys):
        out: dict[str, list[str]] = {}
        for r in self._lookup(link_set, "business_key", keys):
            out.setdefault(r["business_key"], []).append(r["source_key"])
        return out

    def to_business(self, link_set, source_keys):
        return {r["source_key"]: r["business_key"] for r in self._lookup(link_set, "source_key", source_keys)}
