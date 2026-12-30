"""The map is a view of the same visible proofs, not another graph search."""

from unittest.mock import Mock

from starlette.requests import Request

from blockwart.domain.security import REDACTED_SECRET_VALUE
from blockwart.services.graph import Node
from blockwart.services.graph_walk import Step, Walk
from blockwart.ui import graph_explorer as explorer


def _render(monkeypatch, start, proofs, *, selected=None, layout="map"):
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/objects/graph/explore",
            "headers": [],
            "query_string": b"lang=en",
        }
    )
    monkeypatch.setattr(explorer, "graph_installed", lambda session: True)
    monkeypatch.setattr(explorer, "_start", lambda *args: start)
    walk = Walk(tuple(path[-1].destination for path in proofs), proofs, ())
    monkeypatch.setattr(explorer, "query_graph", lambda *args, **kwargs: walk)
    session = Mock()
    session.execute.return_value = [(start.instance, start.revision, 'A "name" <b>')]
    response = explorer.graph_explorer(
        request,
        session,
        Mock(),
        start.ref,
        depth=2,
        selected=explorer._key(selected) if selected else "",
        layout=layout,
    )
    return response.body.decode(), session


def test_map_uses_canonical_arrows_and_only_the_returned_proof_nodes(monkeypatch):
    center = Node("private-instance-1", "service:a", 3)
    neighbor = Node("private-instance-2", "service:b & c", 5)
    project = Node("private-instance-3", "project:d", 2)
    incoming = Step(neighbor, "catalog.depends_on", center, True, neighbor, None)
    reference = Step(project, "catalog.references", neighbor, True, project, None)
    proofs = ((incoming,), (incoming, reference))
    page, session = _render(monkeypatch, center, proofs, selected=neighbor)
    session.execute.assert_called_once()
    assert page.count("data-vertex=") == 3 and page.count('class="lane"') == 2
    assert page.count('data-source="1" data-target="0"') == 2
    assert 'data-source="2" data-target="1"' in page
    assert 'data-default-inspect="/objects/b%20%26%20c"' in page
    assert 'data-inspect-url="/objects/b%20%26%20c"' in page
    assert "/?view=catalog&amp;selected=b%20%26%20c" in page
    assert "/?view=topology&amp;selected=b%20%26%20c" in page
    assert 'data-caption="A &#34;name&#34; &lt;b&gt;"' in page
    assert "private-instance-" not in page
    text, session = _render(monkeypatch, center, proofs, layout="list")
    session.execute.assert_not_called()
    assert "graph-canvas" not in text and "data-vertex=" not in text
    assert "Recorded edge: service:b &amp; c" in text and "(Reverse)" in text


def test_map_captions_use_public_labels_before_resolving_ambiguity():
    one = Node("a", "service:a", 1)
    two = Node("b", "service:b", 2)
    session = Mock()
    first = ("a", 1, "redis://example.invalid")
    session.execute.return_value = [first]
    assert explorer._captions(session, (one,)) == {one: REDACTED_SECRET_VALUE}
    # Distinct internal labels can collapse to the same public caption.
    session.execute.return_value = [first, ("b", 2, "redis://other.invalid")]
    assert explorer._captions(session, (one, two)) == {}


def test_selected_project_record_has_no_inspector_or_label_read(monkeypatch):
    start = Node("project-instance", "project:d", 3, "record-a", "item")
    target = Node("project-instance", "project:d", 4, "record-b", "item")
    citation = Step(start, "project.informed_by", target, False, start, 2)
    page, session = _render(monkeypatch, start, ((citation,),), selected=target)
    session.execute.assert_not_called()
    assert "data-inspect-url=" not in page and "data-default-inspect=" not in page
    assert 'href="/projects/d/workspace/record/record-b"' in page
    assert "Linked version: 2" in page and "project-instance" not in page
