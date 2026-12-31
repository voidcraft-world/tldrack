"""One result's tree. Keep the selection reader's visibility and coverage, but project before sending any records.
A link can cross a page boundary, so take the bounded neighborhood together, even for an anchor on a later page.
"""

from tldrack.project_map import wire
from tldrack.project_map.access import NO_REF
from tldrack.project_map.ops import MapCall, wire_ops
from tldrack.project_map.reads import select_page
from tldrack.project_map.store import MapRefused
from tldrack.project_map.tree import decision_tree


def _tree(call: MapCall, asked: wire.TreeRequest) -> wire.TreeReply:
    page = select_page(call, wire.SelectRequest(**asked, limit=wire.MAP_REPLY_MAX))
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


OPS = wire_ops({"tree": _tree})
