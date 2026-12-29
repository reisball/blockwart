from __future__ import annotations

import json
from collections.abc import Generator
from contextlib import contextmanager

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

import blockwart.services.queries as queries_module
from blockwart.api.deps import get_session
from blockwart.db.session import transaction
from blockwart.domain.auth import Permission, PrincipalContext, PrincipalType
from blockwart.main import create_app
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import create_relationship, upsert_object
from blockwart.services.policy import PolicySnapshot
from blockwart.services.queries import query_network_topology
from blockwart.services.read_access import ReadAccess


def _network_payload(object_id: str, category: str) -> CatalogObjectIn:
    return CatalogObjectIn(
        id=object_id,
        kind="network",
        label=object_id.replace("-", " ").title(),
        lifecycle="active",
        health="healthy",
        data={
            "schema_version": 1,
            "network": {"category": category},
        },
    )


def _install_topology(session: Session) -> None:
    for payload in (
        CatalogObjectIn(
            id="topology-host",
            kind="host",
            label="Topology Host",
            lifecycle="active",
            health="healthy",
            data={"schema_version": 1},
        ),
        CatalogObjectIn(
            id="topology-system",
            kind="system",
            label="Topology System",
            lifecycle="active",
            health="healthy",
            data={"schema_version": 1},
        ),
        CatalogObjectIn(
            id="topology-service",
            kind="service",
            label="Topology Service",
            lifecycle="active",
            health="healthy",
            data={"schema_version": 1},
        ),
        CatalogObjectIn(
            id="unassigned-service",
            kind="service",
            label="Unassigned Service",
            lifecycle="active",
            health="healthy",
            data={
                "schema_version": 1,
                "placement": {"state": "unassigned", "reason": "test"},
            },
        ),
        _network_payload("edge-switch", "switch"),
        _network_payload("mesh-node", "mesh"),
        _network_payload("core-router", "router"),
        _network_payload("system-ap", "access_point"),
    ):
        upsert_object(session, payload)
    for from_ref, relation_type, to_ref, metadata in (
        ("host:topology-host", "hosts", "system:topology-system", None),
        ("system:topology-system", "hosts", "service:topology-service", None),
        (
            "host:topology-host",
            "attached_to",
            "network:edge-switch",
            {"link_kind": "ethernet", "primary": True},
        ),
        (
            "network:edge-switch",
            "uplinks_to",
            "network:mesh-node",
            {"link_kind": "ethernet", "primary": True},
        ),
        (
            "network:edge-switch",
            "uplinks_to",
            "network:core-router",
            {"link_kind": "ethernet"},
        ),
        (
            "network:mesh-node",
            "uplinks_to",
            "network:core-router",
            {"link_kind": "mesh", "mode": "mesh"},
        ),
    ):
        create_relationship(
            session,
            from_ref=from_ref,
            relation_type=relation_type,
            to_ref=to_ref,
            metadata=metadata,
        )


@contextmanager
def _client(
    alembic_session_factory,
    install_unrestricted_read_access,
) -> Generator[TestClient, None, None]:
    app = create_app()
    install_unrestricted_read_access(app)

    def override_get_session():
        with alembic_session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as client:
        yield client


def test_network_topology_resolves_inheritance_alternatives_and_agent_parity(
    alembic_session_factory,
    install_unrestricted_read_access,
) -> None:
    with alembic_session_factory() as session:
        with transaction(session):
            _install_topology(session)

    with _client(alembic_session_factory, install_unrestricted_read_access) as client:
        v1 = client.get("/api/v1/objects/topology-service/network-topology")
        agent = client.get("/api/agent/objects/topology-service/network-topology")

        assert v1.status_code == 200
        assert agent.status_code == 200
        assert agent.json() == v1.json()
        payload = v1.json()
        assert payload["object_ref"] == "service:topology-service"
        assert payload["resolution"] == "inherited"
        assert payload["resolution_source"] == "placement_host"
        assert payload["resolution_source_ref"] == "host:topology-host"
        assert payload["placement_path"] == [
            "host:topology-host",
            "system:topology-system",
        ]
        assert payload["status"] == "complete"
        assert payload["truncated"] is False
        assert payload["paths"] == [
            {
                "refs": [
                    "service:topology-service",
                    "system:topology-system",
                    "host:topology-host",
                    "network:edge-switch",
                    "network:mesh-node",
                    "network:core-router",
                ],
                "status": "complete",
            },
            {
                "refs": [
                    "service:topology-service",
                    "system:topology-system",
                    "host:topology-host",
                    "network:edge-switch",
                    "network:core-router",
                ],
                "status": "complete",
            },
        ]

        unassigned = client.get(
            "/api/v1/objects/unassigned-service/network-topology"
        ).json()
        assert unassigned["status"] == "unconnected"
        assert unassigned["paths"] == []

        router = client.get("/api/v1/objects/core-router/network-topology").json()
        assert router["resolution"] == "direct"
        assert router["resolution_source"] == "network"
        assert router["paths"] == [
            {"refs": ["network:core-router"], "status": "complete"}
        ]

    with alembic_session_factory() as session:
        with transaction(session):
            create_relationship(
                session,
                from_ref="system:topology-system",
                relation_type="attached_to",
                to_ref="network:system-ap",
                metadata={"link_kind": "wifi"},
            )

    with _client(alembic_session_factory, install_unrestricted_read_access) as client:
        override = client.get(
            "/api/v1/objects/topology-service/network-topology"
        ).json()
        assert override["resolution"] == "inherited"
        assert override["resolution_source"] == "system"
        assert override["resolution_source_ref"] == "system:topology-system"
        assert override["status"] == "incomplete"
        assert override["paths"] == [
            {
                "refs": [
                    "service:topology-service",
                    "system:topology-system",
                    "network:system-ap",
                ],
                "status": "incomplete",
            }
        ]


def test_network_ui_renders_authorized_full_paths_and_keeps_placement_separate(
    alembic_session_factory,
    install_unrestricted_read_access,
) -> None:
    with alembic_session_factory() as session:
        with transaction(session):
            _install_topology(session)
            create_relationship(
                session,
                from_ref="network:edge-switch",
                relation_type="uplinks_to",
                to_ref="network:system-ap",
                metadata={
                    "link_kind": "wifi",
                    "note": "Fallback access-point leg",
                },
            )

    with _client(alembic_session_factory, install_unrestricted_read_access) as client:
        placement = client.get("/?view=topology&q=topology-service")
        network = client.get(
            "/?view=topology&topology_mode=network"
            "&q=topology-service&kind=service&services=1"
        )
        filtered = client.get(
            "/?view=topology&topology_mode=network"
            "&q=topology-service&kind=service&services=1&network_category=mesh"
        )
        no_match = client.get(
            "/?view=topology&topology_mode=network"
            "&q=topology-service&kind=service&services=1&network_category=firewall"
        )
        detail = client.get(
            "/objects/topology-service?view=topology&topology_mode=network"
        )

    assert placement.status_code == 200
    assert 'class="network-path-workbench"' not in placement.text
    assert "No matching placement topology." not in placement.text

    assert network.status_code == 200
    assert 'class="network-path-workbench"' in network.text
    assert "Inherited attachment" in network.text
    assert "Alternative path 2" in network.text
    assert "Link type: Ethernet" in network.text
    assert "Mode: Mesh" in network.text
    assert network.text.index("Core Router") < network.text.index("Mesh Node")
    assert network.text.index("Mesh Node") < network.text.index("Topology Service")
    assert "Router" in network.text
    assert "Switch" in network.text
    network_html = network.text.replace("&amp;", "&")
    assert 'name="topology_mode" value="network"' in network_html
    assert 'name="services" value="1"' in network_html
    assert (
        'window.BLOCKWART_DETAIL_QUERY = "view=topology\\u0026q=topology-service'
        '\\u0026kind=service\\u0026topology_mode=network\\u0026services=1"'
    ) in network.text

    assert filtered.status_code == 200
    assert "Topology Service" in filtered.text
    assert no_match.status_code == 200
    assert "No authorized network paths match these filters." in no_match.text

    assert detail.status_code == 200
    assert "Network path" in detail.text
    assert "Inherited attachment" in detail.text
    assert "host:topology-host" in detail.text
    detail_panel = detail.text.split('class="panel network-detail-panel"', 1)[1]
    assert detail_panel.index("Core Router") < detail_panel.index("Topology Service")
    assert "Primary path" in detail_panel
    assert "Alternative path 3" in detail_panel
    assert "Complete" in detail_panel
    assert "Incomplete" in detail_panel
    assert "Fallback access-point leg" in detail_panel


def test_network_topology_stops_before_unreadable_network_neighbors(
    alembic_session_factory,
) -> None:
    with alembic_session_factory() as session:
        with transaction(session):
            _install_topology(session)
            create_relationship(
                session,
                from_ref="system:topology-system",
                relation_type="attached_to",
                to_ref="network:system-ap",
                metadata={"link_kind": "wifi"},
            )
        permissions = {
            object_id: frozenset({Permission.DISCOVER, Permission.READ})
            for object_id in (
                "topology-host",
                "topology-system",
                "topology-service",
                "edge-switch",
            )
        }
        access = ReadAccess(
            principal=PrincipalContext(
                id="network-reader",
                principal_type=PrincipalType.SERVICE_ACCOUNT,
                login="network-reader",
                display_name="Network Reader",
            ),
            policy=PolicySnapshot(
                principal_id="network-reader",
                _permissions=permissions,
                _grants={},
            ),
        )
        topology = query_network_topology(session, "topology-service", access)

        assert topology is not None
        assert topology["status"] == "incomplete"
        assert topology["resolution"] == "inherited"
        assert topology["resolution_source"] == "placement_host"
        assert topology["resolution_source_ref"] == "host:topology-host"
        serialized = json.dumps(topology, sort_keys=True)
        assert "edge-switch" in serialized
        assert "system-ap" not in serialized
        assert "mesh-node" not in serialized
        assert "core-router" not in serialized
        assert topology["paths"] == [
            {
                "refs": [
                    "service:topology-service",
                    "system:topology-system",
                    "host:topology-host",
                    "network:edge-switch",
                ],
                "status": "incomplete",
            }
        ]

        groups = queries_module.query_catalog_browse(
            session, access, include_network_topology=True, include_inherited_services=True
        ).explorer["network_path_groups"]
        assert {group["anchor"]["id"] for group in groups} == set(permissions)
        assert all(group["status"] == "incomplete" for group in groups)
        assert not any(key in str(groups) for key in ("mesh-node", "core-router", "system-ap"))

        discover_only = ReadAccess(
            principal=access.principal,
            policy=PolicySnapshot(
                principal_id="network-reader",
                _permissions={
                    "topology-service": frozenset({Permission.DISCOVER})
                },
                _grants={},
            ),
        )
        assert query_network_topology(
            session,
            "topology-service",
            discover_only,
        ) is None


def test_network_topology_reports_truncation_without_dangling_edges(
    alembic_session_factory,
    unrestricted_read_access,
) -> None:
    with alembic_session_factory() as session:
        with transaction(session):
            _install_topology(session)
        topology = query_network_topology(
            session,
            "topology-service",
            unrestricted_read_access(session),
            max_nodes=5,
        )

        assert topology is not None
        assert topology["truncated"] is True
        assert topology["status"] == "incomplete"
        node_refs = {node["ref"] for node in topology["nodes"]}
        assert len(node_refs) <= 5
        assert topology["paths"] == []
        assert all(
            edge["from_ref"] in node_refs and edge["to_ref"] in node_refs
            for edge in topology["edges"]
        )


def test_network_topology_node_bound_stops_traversal(
    alembic_session_factory,
    unrestricted_read_access,
    monkeypatch,
) -> None:
    terminal_lookups: list[str] = []
    original_category_lookup = queries_module._network_category_for_ref

    def record_category_lookup(ref, object_map):
        terminal_lookups.append(ref)
        return original_category_lookup(ref, object_map)

    monkeypatch.setattr(
        queries_module,
        "_network_category_for_ref",
        record_category_lookup,
    )
    with alembic_session_factory() as session:
        with transaction(session):
            _install_topology(session)
        topology = query_network_topology(
            session,
            "topology-service",
            unrestricted_read_access(session),
            max_nodes=3,
        )

        assert topology is not None
        assert topology["truncated"] is True
        assert topology["status"] == "incomplete"
        assert topology["paths"] == []
        assert len(topology["nodes"]) == 3
        assert terminal_lookups == []


def test_network_topology_node_bound_caps_inherited_placement_prefix(
    alembic_session_factory,
    unrestricted_read_access,
) -> None:
    with alembic_session_factory() as session:
        with transaction(session):
            _install_topology(session)
        topology = query_network_topology(
            session,
            "topology-service",
            unrestricted_read_access(session),
            max_nodes=1,
        )

        assert topology is not None
        assert topology["truncated"] is True
        assert topology["status"] == "incomplete"
        assert topology["resolution"] is None
        assert topology["resolution_source"] is None
        assert topology["resolution_source_ref"] is None
        assert topology["placement_path"] == []
        assert [node["ref"] for node in topology["nodes"]] == [
            "service:topology-service"
        ]
        assert topology["edges"] == []
        assert topology["paths"] == []


def test_network_topology_direct_anchor_stops_at_exhausted_node_budget(
    alembic_session_factory,
    unrestricted_read_access,
) -> None:
    with alembic_session_factory() as session:
        with transaction(session):
            _install_topology(session)
        topology = query_network_topology(
            session,
            "edge-switch",
            unrestricted_read_access(session),
            max_nodes=1,
            max_paths=3,
        )

        assert topology is not None
        assert topology["truncated"] is True
        assert topology["status"] == "incomplete"
        assert [node["ref"] for node in topology["nodes"]] == [
            "network:edge-switch"
        ]
        assert topology["edges"] == []
        assert topology["paths"] == []


def test_explorer_scales_by_one_network_index(
    alembic_session_factory, unrestricted_read_access, monkeypatch
):
    from collections import Counter

    with alembic_session_factory() as session:
        with transaction(session):
            _install_topology(session)
        access = unrestricted_read_access(session)
        model = queries_module.query_catalog_browse(session, access)
    objects = model.all_objects
    edges = model._relationships
    host = next(obj for obj in objects if obj.kind == "host")
    extra = [host.model_copy(update={"id": f"extra-{i}"}) for i in range(250)]
    counts = Counter()
    original = queries_module.PlacementGraph
    original_sort = queries_module._network_edge_sort_key
    original_index = queries_module._network_index

    def index(*args):
        counts["indexes"] += 1
        return original_index(*args)

    monkeypatch.setattr(queries_module, "_network_index", index)

    def graph(*args):
        counts["graphs"] += 1
        return original(*args)

    def sort_key(edge):
        if edge["relation_type"] == "uplinks_to":
            counts["uplinks"] += 1
        return original_sort(edge)

    monkeypatch.setattr(queries_module, "PlacementGraph", graph)
    monkeypatch.setattr(queries_module, "_network_edge_sort_key", sort_key)

    def browse(more, **options):
        counts.clear()
        return queries_module.build_explorer_read_model(
            [*objects, *more],
            edges,
            include_network_topology=True,
            include_inherited_services=True,
            **options,
        )["network_path_groups"]

    selected = {"service:topology-service"}
    single = browse([], included_refs=selected)
    assert counts["graphs"] == counts["indexes"] == 1
    assert len(single) == 1 and single[0]["resolution"] == "inherited"
    assert [[r["asset"]["id"] for r in p["rows"]] for p in single[0]["paths"]] == [
        [
            "core-router",
            "mesh-node",
            "edge-switch",
            "topology-host",
            "topology-system",
            "topology-service",
        ],
        ["core-router", "edge-switch", "topology-host", "topology-system", "topology-service"],
    ]
    baseline = browse([])
    base_counts = counts.copy()
    scale = browse(extra)
    assert len(scale) == len(baseline) + len(extra)
    assert counts == base_counts and counts["graphs"] == counts["indexes"] == 1
    filtered = browse(extra, network_category="mesh")
    assert filtered == [
        g
        for g in baseline
        if any(row["asset"]["id"] == "mesh-node" for path in g["paths"] for row in path["rows"])
    ]

    # Fan-out exhausts the switch's path budget, not the next anchor's.
    router = next(obj for obj in objects if obj.id == "core-router")
    peers = [router.model_copy(update={"id": f"router-{i}"}) for i in range(257)]
    edges = [
        *edges,
        *(
            dict(
                from_ref="network:edge-switch",
                relation_type="uplinks_to",
                to_ref=f"network:{peer.id}",
                metadata={},
            )
            for peer in peers
        ),
    ]
    groups = {
        group["anchor"]["id"]: group
        for group in browse(peers, included_refs={"network:edge-switch", "network:mesh-node"})
    }
    assert groups["edge-switch"]["truncated"] and len(groups["edge-switch"]["paths"]) == 256
    assert not groups["mesh-node"]["truncated"] and len(groups["mesh-node"]["paths"]) == 1
