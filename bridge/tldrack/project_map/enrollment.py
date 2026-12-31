"""Which projects there are: what a reader may choose from, and the operator's own list, with the switch of each.

Enrolling, renaming, switching and reconciling are the operator's, and so is the list of those that are off or lost their
repository. A request names a repository by the worktree plugin's key and never by a path. The rules of each write:
owned by `store.py` and `scope.py`, see the notes there.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import partial
from types import MappingProxyType
from typing import Any

from tldrack.project_map import wire
from tldrack.project_map.access import own_project
from tldrack.project_map.ops import MapCall, Op
from tldrack.project_map.run_sources import shown_line
from tldrack.project_map.scope import ScopeRefused
from tldrack.project_map.store import MapProject, MapStore


def enrolled(store: MapStore, project: MapProject) -> wire.Enrolled:
    """A project's settings as the operator sees them."""
    return {
        "kind": "project",
        "id": project.id,
        "label": project.label,
        "enabled": project.enabled,
        "rev": project.rev,
        "repository": project.repository.key if project.repository is not None else None,
        "standing": store.standing(project.id),
        "enrolled_at": project.enrolled_at,
    }


def _projects(call: MapCall, _asked: wire.ProjectsRequest) -> wire.ProjectsReply:
    """The projects that are on. A session is told of the one it works in."""
    store = call.rack.store
    if call.caller.pane:
        own = own_project(store, call.caller)
        found = [own] if own is not None else []
    else:
        found = store.projects()
    return {"projects": [project.wire() for project in found if project.enabled]}


def _enrolled(call: MapCall, _asked: wire.EnrolledRequest) -> wire.EnrolledReply:
    store = call.rack.store
    served = {str(row["key"]): row.get("label") for row in store.served() or ()}
    keys = [key for key in served if len(key) <= wire.MAP_LINE_MAX and wire.MAP_REPOSITORY_RE.fullmatch(key)]
    return {
        "projects": [enrolled(store, project) for project in store.projects()],
        "repositories": [{"key": key, "label": shown_line(served[key], key)} for key in keys[: wire.MAP_REPLY_MAX]],
    }


def _path_of(store: MapStore, key: str) -> str:
    """Where the worktree plugin says that a repository is."""
    served = store.served()
    if served is None:
        raise ScopeRefused("unavailable", "no worktree plugin says which repositories are served")
    paths = [str(row["path"]) for row in served if row["key"] == key]
    if len(paths) != 1:
        raise ScopeRefused(
            *(("ambiguous", "two repositories have this key") if paths else ("not_served", "no such repository is served"))
        )
    return paths[0]


def _kept(store: MapStore, project: MapProject) -> wire.SettingsReply:
    return {"ok": True, "project": enrolled(store, project)}


def _enroll(call: MapCall, asked: wire.EnrollRequest) -> wire.SettingsReply:
    store = call.rack.store
    path = _path_of(store, asked["repository"])
    return _kept(store, store.enroll_project(path, asked["label"], anew=asked["anew"]))


def _configure(call: MapCall, asked: wire.ConfigureRequest) -> wire.SettingsReply:
    store = call.rack.store
    changed = store.change_project(asked["project"], if_rev=asked["if_rev"], label=asked["label"], enabled=asked["enabled"])
    return _kept(store, changed)


def _reconcile(call: MapCall, asked: wire.ReconcileRequest) -> wire.SettingsReply:
    store = call.rack.store
    path = _path_of(store, asked["repository"])
    return _kept(store, store.reconcile_project(asked["project"], path, if_rev=asked["if_rev"]))


_ANSWERS: Mapping[str, Callable[[MapCall, Any], object]] = MappingProxyType(
    {"projects": _projects, "enrolled": _enrolled, "enroll": _enroll, "configure": _configure, "reconcile": _reconcile}
)
OPS: Mapping[str, Op] = MappingProxyType(
    {
        name: Op(wire.MAP_OPS[name], wire.check_request, answer, partial(wire.check_reply, name), scoped=False)
        for name, answer in _ANSWERS.items()
    }
)
