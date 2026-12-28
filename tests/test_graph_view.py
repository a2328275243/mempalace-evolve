"""Real graph and tag connections across library changes."""

import pytest
from mempalace_evolve.desktop import DesktopError, DesktopStore


def test_graph_edit_rollback_and_search(palace):
    call = DesktopStore(palace).dispatch
    palace.add_fact("设备", "使用", "SHT31")
    item = call({"op": "save", "content": "监测设备", "tags": ["项目"], "room": "工作"})["item"]
    view = call({"op": "graph", "q": "设备"})
    assert view["facts"] == 1 and view["tag_edges"] == 1
    assert view["related"][0]["id"] == item["id"]
    key = view["edges"][0]["id"]
    change = {"op": "graph_save", "subject": "设备", "predicate": "包含", "object": "显示屏"}
    call(change)
    with pytest.raises(DesktopError):
        call(dict(change, id=key))
    assert call({"op": "graph", "focus": "设备"})["degree"] == 2
    call(dict(change, id=key, object="主控"))
    assert call({"op": "graph", "q": "SHT31"})["edges"] == []
    view = call({"op": "graph", "q": "主控"})
    call({"op": "graph_delete", "id": view["edges"][0]["id"]})
    assert call({"op": "graph", "tags": False})["facts"] == 1
    assert call({"op": "graph", "tags": False})["entities"] == 2
    with pytest.raises(DesktopError):
        call({"op": "graph_delete", "id": ""})


def test_graph_neighbors_are_reachable(palace):
    for index in range(21):
        palace.add_fact("cluster", "contains", f"id_{index}")
    call = DesktopStore(palace).dispatch
    pages = [call({"op": "graph", "q": "CLUSTER", "page": i}) for i in range(3)]
    assert all(p["focus"] == "cluster" and p["degree"] == 21 for p in pages)
    assert len({e["other"] for p in pages for e in p["edges"]}) == 21
