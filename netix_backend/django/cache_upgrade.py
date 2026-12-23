"""Copy state to the current cache format: ``python -m netix_backend.django.cache_upgrade PREFIX...``.

Run it in the migration Job, before pods on the new format start, and once more after the last old pod is gone.
It copies and never overwrites, so running it again is safe. Name only state that cannot be rebuilt (sessions,
revocations, one-time markers): a copied cache would miss an invalidation made by an old pod in the meantime.
"""

from __future__ import annotations

import io
import os
import pickle  # nosec B403 - only through _DataUnpickler, which cannot reach a callable outside _SAFE_GLOBALS
import sys
from collections import Counter
from collections.abc import Sequence
from itertools import batched
from typing import Any, Final

import django
from django.core.cache import caches

__all__ = ("upgrade",)

_OLD_VERSION: Final[int] = 1
_BATCH: Final[int] = 500
# ZoneInfo is missing on purpose: its pickle goes through builtins.getattr, which could reach anything.
_SAFE_GLOBALS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("collections", "OrderedDict"),
        ("datetime", "date"),
        ("datetime", "datetime"),
        ("datetime", "time"),
        ("datetime", "timedelta"),
        ("datetime", "timezone"),
        ("decimal", "Decimal"),
        ("django.utils.safestring", "SafeString"),
        ("uuid", "UUID"),
    }
)


class _DataUnpickler(pickle.Unpickler):
    def find_class(self, module: str, name: str) -> Any:
        if (module, name) not in _SAFE_GLOBALS:
            raise pickle.UnpicklingError(f"{module}.{name} is not plain data")
        return super().find_class(module, name)


def _load_old(raw: bytes) -> Any:
    try:
        return int(raw)
    except ValueError:
        return _DataUnpickler(io.BytesIO(raw)).load()


def upgrade(prefixes: Sequence[str], alias: str = "default") -> Counter[str]:
    """Copy version-1 entries whose key starts with one of ``prefixes`` to the current version, keeping their TTL."""
    client: Any = caches[alias].client  # type: ignore[attr-defined]
    server = client.get_client(write=True)
    counts: Counter[str] = Counter()
    for prefix in prefixes:
        pattern = client.make_pattern(f"{prefix}*", version=_OLD_VERSION)
        for keys in batched(server.scan_iter(match=str(pattern), count=_BATCH, _type="string"), _BATCH, strict=False):
            pipe = server.pipeline(transaction=False)
            for key in keys:
                pipe.get(key)
                pipe.pttl(key)
            answers = pipe.execute()
            for key, raw, ttl in zip(keys, answers[::2], answers[1::2], strict=True):
                # -1 is "no expiry"; a key that expired since the scan answers None and -2.
                if raw is None or ttl == 0 or ttl < -1:
                    continue
                try:
                    encoded = client.encode(_load_old(raw))
                except Exception:  # noqa: BLE001 - whatever is wrong with one old entry, the rest still move
                    counts["skipped"] += 1
                    continue
                new_key = client.make_key(client.reverse_key(key.decode()))
                copied = server.set(new_key, encoded, px=ttl if ttl > 0 else None, nx=True)
                counts["copied" if copied else "present"] += 1
    return counts


def main(argv: Sequence[str]) -> None:
    if not argv:
        raise SystemExit("usage: python -m netix_backend.django.cache_upgrade PREFIX...")
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "app.settings")
    django.setup()
    counts = upgrade(argv)
    print(f"cache upgrade: {counts['copied']} copied, {counts['present']} already there, {counts['skipped']} skipped")


if __name__ == "__main__":  # pragma: no cover
    main(sys.argv[1:])
