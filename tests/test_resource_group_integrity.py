# Copyright (c) 2026
"""Exercise registration and review of independently counted resource groups."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from codex_session_gc.resources.access import AccessDeniedError, Grant, Right
from codex_session_gc.resources.cleanup import request
from codex_session_gc.resources.registry import Registry, version_id

if TYPE_CHECKING:
    from pathlib import Path

    from codex_session_gc.resources.access import AccessContext

type Object = dict[str, object]


def _items(result: Object, field: str = "items") -> list[Object]:
    value = result[field]
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise TypeError(result)
    return value


def _index(item: Object) -> int:
    value = item["index"]
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError(item)
    return value


def _register(
    registry: Registry, context: AccessContext, paths: list[Path], label: str
) -> tuple[str, list[tuple[int, str, str]], list[int]]:
    group: dict[str, str] = {}
    accepted: list[tuple[int, str, str]] = []
    rejected: list[int] = []
    for start in range(0, len(paths), 256):
        result = registry.request(
            context,
            "register",
            {
                "request_key": f"{label}-{start}",
                "group": label,
                "task": "build",
                "producer": "compiler",
                "purpose": "output",
                "chunked": True,
                "items": [{"path": str(path)} for path in paths[start : start + 256]],
                **group,
            },
        )
        accepted.extend(
            (start + _index(row), str(row["path"]), str(row["version_id"]))
            for row in _items(result, "accepted")
        )
        rejected.extend(start + _index(row) for row in _items(result, "rejected"))
        group = {"group_id": str(result["group_id"])}
    registry.request(context, "complete", {"request_key": f"{label}-done", **group})
    return group["group_id"], accepted, rejected


def _lookup(registry: Registry, context: AccessContext, group: str) -> list[tuple[str, str]]:
    params: Object = {"group_id": group, "limit": 100}
    result: list[tuple[str, str]] = []
    while True:
        page = registry.request(context, "lookup", params)
        if page["complete"] is not True:
            raise AssertionError(page)
        result.extend((str(item["path"]), str(item["version_id"])) for item in _items(page))
        if page["cursor"] is None:
            return result
        params["cursor"] = page["cursor"]


def test_accepted_group_tail_alias_repeat_and_access(tmp_path: Path) -> None:
    """Match every accepted declaration while withholding a restricted tail."""
    public = tmp_path / "public"
    public.mkdir(mode=0o700)
    secret = tmp_path / "private"
    secret.mkdir(mode=0o700)
    service = tmp_path / "service"
    service.mkdir()
    files = [public / f"{index:04}" for index in range(1022)]
    for path in files:
        path.write_text("x")
    alias, tail, missing = public / "alias", secret / "tail", public / "missing"
    alias.hardlink_to(files[0])
    tail.write_text("t")
    submitted = [*files, alias, files[0], missing, tail]
    expected = [
        (index, str(path), version_id(path.stat()))
        for index, path in enumerate(submitted)
        if path != missing
    ]
    if len(expected) != len(files) + 3 or len({path for _, path, _ in expected}) != len(files) + 2:
        raise AssertionError
    if len({version for _, _, version in expected}) != len(files) + 1:
        raise AssertionError
    registry = Registry.create(service / "registry", ())
    rights = frozenset(Right)
    owner = registry.provision(Grant("owner", "project", "", rights, (public, secret)))
    group, accepted, rejected = _register(registry, owner, submitted, "large")
    if accepted != expected or rejected != [submitted.index(missing)]:
        raise AssertionError((accepted, rejected))
    expected_pairs = [(path, version) for _, path, version in expected]
    actual = _lookup(registry, owner, group)
    if actual != expected_pairs or actual[-1] != (str(tail), version_id(tail.stat())):
        raise AssertionError(actual)
    if sum(path == str(files[0]) for path, _ in actual) != len((files[0], files[0])):
        raise AssertionError(actual)
    limited = registry.provision(
        Grant("limited", "project", "", frozenset({Right.OBSERVE}), (public,))
    )
    with pytest.raises(AccessDeniedError):
        registry.request(limited, "lookup", {"group_id": group, "limit": 1})
    with pytest.raises(AccessDeniedError):
        request(registry, limited, "plan", {"group_id": group})
    first = registry.request(owner, "lookup", {"group_id": group, "limit": 1})
    if not first["cursor"]:
        raise AssertionError(first)
    registry.revoke(owner.actor)
    with pytest.raises(AccessDeniedError):
        registry.request(
            owner, "lookup", {"group_id": group, "limit": 1, "cursor": first["cursor"]}
        )
    with pytest.raises(AccessDeniedError):
        request(registry, owner, "plan", {"group_id": group})


def test_small_group_keep_is_visible_in_fresh_plan(tmp_path: Path) -> None:
    """A new plan reports Keep without changing the previously saved review."""
    root = tmp_path / "job"
    root.mkdir(mode=0o700)
    service = tmp_path / "service"
    service.mkdir()
    public, private = root / "a-public", root / "z-private"
    public.mkdir(mode=0o700)
    private.mkdir(mode=0o700)
    first, last = public / "first", private / "last"
    first.write_text("a")
    last.write_text("b")
    registry = Registry.create(service / "registry", ())
    owner = registry.provision(Grant("owner", "project", "", frozenset(Right), (root,)))
    group, accepted, rejected = _register(registry, owner, [first, last], "small")
    if len(accepted) != len((first, last)) or rejected:
        raise AssertionError((accepted, rejected))
    old = request(registry, owner, "plan", {"group_id": group, "limit": 1})
    limited = registry.provision(
        Grant("limited", "project", "", frozenset({Right.OBSERVE}), (public,))
    )
    with pytest.raises(AccessDeniedError):
        registry.request(limited, "lookup", {"group_id": group})
    with pytest.raises(AccessDeniedError):
        request(registry, limited, "plan", {"group_id": group})
    last_version = version_id(last.stat())
    registry.request(
        owner, "decide", {"request_key": "protect", "decision": "keep", "version_id": last_version}
    )
    new = request(registry, owner, "plan", {"group_id": group, "limit": 1})
    page = request(registry, owner, "plan", {"plan_id": new["plan_id"], "offset": 1, "limit": 1})
    (held,) = _items(page)
    reasons = held["reasons"]
    if (
        held["version_id"] != last_version
        or held["decision"] != "retained"
        or not isinstance(reasons, (list, tuple))
        or "keep" not in reasons
    ):
        raise AssertionError(held)
    old_page = request(
        registry, owner, "plan", {"plan_id": old["plan_id"], "offset": 1, "limit": 1}
    )
    (previous,) = _items(old_page)
    previous_reasons = previous["reasons"]
    if not isinstance(previous_reasons, (list, tuple)):
        raise TypeError(previous)
    if "keep" in previous_reasons or _lookup(registry, owner, group) != [
        (str(first), version_id(first.stat())),
        (str(last), last_version),
    ]:
        raise AssertionError(previous)
