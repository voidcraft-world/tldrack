"""One result's tree. Keep the selection reader's visibility and coverage, but project before sending any records.
A link can cross a page boundary, so take the bounded neighborhood together, even for an anchor on a later page.

`tried` is what stands beside a tree for the operator alone. It is an op of its own, so that nothing of it, not even that there is some,
can be in what `tree` answers a worker or a LEAD: owned by `visibility.py`, see the note there. It draws the tree again at the revision
that the page has, which opens no run and stores nothing.
"""

from collections.abc import Mapping
from types import MappingProxyType

from tldrack.project_map import tried_wire, wire
from tldrack.project_map.access import NO_REF
from tldrack.project_map.ops import MapCall, Op, wire_ops
from tldrack.project_map.reads import select_page
from tldrack.project_map.review_sources import tried_reply
from tldrack.project_map.store import MapRefused
from tldrack.project_map.tree import decision_tree
from tldrack.project_map.visibility import audience_of

NOT_A_SESSION = "what a result was tried against is the operator's: no session's pane is told"


def _tree(call: MapCall, asked: wire.TreeRequest) -> wire.TreeReply:
    page = select_page(call, wire.SelectRequest(**asked, limit=wire.MAP_REPLY_MAX))
    return tree_reply(page)


def tree_reply(page: wire.SelectReply) -> wire.TreeReply:
    tree = decision_tree(page)
    if tree is None:
        raise MapRefused("unknown_ref", NO_REF)
    sides = (*tree.left, *tree.right)
    linked = {item["id"] for item in tree.center} | {branch.question["id"] for branch in sides}
    page["records"] = [item for item in page["records"] if item["id"] in linked]
    page["edges"] = list(tree.edges)
    page["sources"] = list(tree.sources)
    page["absent"] = list(tree.absent)
    page["coverage"] = list(tree.coverage)
    return {
        "page": page,
        "branches": [{"id": branch.question["id"], "status": branch.status, "grounds": list(branch.grounds)} for branch in sides],
    }


def _tried(call: MapCall, asked: tried_wire.TriedRequest) -> tried_wire.TriedReply:
    stores = call.rack.tried
    if stores is None:
        raise MapRefused("unsupported", "this bridge has no findings, reviews or lessons to read")
    if not audience_of(call.caller, stores.on).operator:
        raise MapRefused("not_operator", NOT_A_SESSION)
    tree = wire.TreeRequest(op="tree", project=asked["project"], ref=asked["ref"], known_at=asked["known_at"], rev=asked["rev"])
    return tried_reply(call, stores, _tree(call, tree)["page"])


OPS: Mapping[str, Op] = MappingProxyType(
    {
        **wire_ops({"tree": _tree}),
        "tried": Op(tried_wire.MAP_TRIED_OPS["tried"], tried_wire.check_tried_request, _tried, tried_wire.check_tried_reply),
    }
)
