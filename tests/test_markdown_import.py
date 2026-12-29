import json
from pathlib import Path

import pytest
from ownership_support import ensure_seed_owner
from sqlalchemy import select
from sqlalchemy.orm import Session

from blockwart.models import CatalogObject, Relationship
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import upsert_object
from blockwart.services.markdown_import import (
    MarkdownImportNetworkError,
    _credential_provider,
    build_tools_import_plan,
    import_tools_markdown,
)
from blockwart.services.network_classification import NetworkClassificationEvidence


def _session(alembic_session_factory) -> Session:
    return alembic_session_factory()


@pytest.mark.parametrize(
    ("auth", "expected"),
    [
        ("API token in Infisical /apps/demo", "infisical"),
        ("Infisical project secret", "infisical"),
        ("Web login in Vaultwarden", "vaultwarden"),
        ("stored in secrets.json", "secrets_json"),
        ("read from /opt/demo/.env", "env_file"),
        ("local SSH key", "local_file"),
        ("managed elsewhere", "external"),
    ],
)
def test_credential_provider_normalizes_named_providers(auth: str, expected: str) -> None:
    assert _credential_provider(auth) == expected


def test_build_tools_import_plan_parses_infrastructure_rows(tmp_path: Path) -> None:
    tools_path = tmp_path / "TOOLS.md"
    tools_path.write_text(
        "\n".join(
            [
                "| System | Typ | IP:Port | Status | Access | Auth | Nutzung | Ref | Skill |",
                "|--------|-----|---------|--------|--------|------|---------|-----|-------|",
                (
                    "| Demo Box | CT 200 | 10.23.4.200:22 · :8080 | ✅ | "
                    "SSH(key): demo · Web | SSH key-only; Web login in Vaultwarden | "
                    "Demo service host | [Details](references/demo.md) | - |"
                ),
            ]
        ),
        encoding="utf-8",
    )

    plan = build_tools_import_plan(tools_path, references_root=tmp_path)

    assert plan.source_rows == 1
    assert plan.object_count == 2
    assert plan.credential_reference_count == 0
    system = plan.payload["objects"][0]
    service = plan.payload["objects"][1]
    assert system["id"] == "ct-200"
    assert system["kind"] == "system"
    assert (system["status"], system["lifecycle"], system["health"]) == (
        "active",
        "active",
        "unknown",
    )
    assert system["data"]["platform"] == "LXC"
    assert system["data"]["placement"]["state"] == "unassigned"
    assert system["data"]["related_services"] == ["service:ct-200_demo-box"]
    assert system["data"]["container"] == {
        "id": "ct-200",
        "type": "ct",
        "number": "200",
        "label": "CT 200",
    }
    assert service["id"] == "ct-200_demo-box"
    assert service["kind"] == "service"
    assert (service["status"], service["lifecycle"], service["health"]) == (
        "active",
        "active",
        "unknown",
    )
    assert "platform" not in service["data"]
    assert "system_id" not in service["data"]
    assert system["data"]["network"]["addresses"][0] == {
        "ip": "10.23.4.200",
        "family": "ipv4",
        "interface": "",
        "network": "10.23.4.0/24",
        "scope": "lan",
    }
    assert {item["port"] for item in system["data"]["ports"]} == {22}
    assert {item["port"] for item in service["data"]["endpoints"]} == {8080}
    assert "credential_references" not in system["data"]
    assert {method["type"] for method in system["data"]["access_methods"]} == {"ssh"}
    assert {method["type"] for method in service["data"]["access_methods"]} == {"web"}
    assert all(
        "credential_references" not in method
        for method in system["data"]["access_methods"] + service["data"]["access_methods"]
    )
    assert plan.payload["relationships"] == [
        {
            "from_ref": "system:ct-200",
            "relation_type": "hosts",
            "to_ref": "service:ct-200_demo-box",
        }
    ]


def test_import_tools_markdown_writes_valid_objects(
    tmp_path: Path,
    alembic_session_factory,
) -> None:
    tools_path = tmp_path / "TOOLS.md"
    tools_path.write_text(
        "\n".join(
            [
                "| System | Typ | IP:Port | Status | Access | Auth | Nutzung | Ref | Skill |",
                "|--------|-----|---------|--------|--------|------|---------|-----|-------|",
                (
                    "| No Auth API | Service | 192.168.50.201:9000 | ✅ | API | "
                    "API LAN-only/no auth | Open API | [Details](references/open.md) | - |"
                ),
            ]
        ),
        encoding="utf-8",
    )

    with _session(alembic_session_factory) as session:
        result = import_tools_markdown(
            session,
            tools_path,
            references_root=tmp_path,
            owner_principal_id=ensure_seed_owner(session),
        )
        rows = session.scalars(select(CatalogObject)).all()

    assert result.objects_imported == 1
    assert {row.id for row in rows} == {"no-auth-api"}
    assert rows[0].kind == "service"


def test_build_tools_import_plan_sets_wsl_platform(tmp_path: Path) -> None:
    tools_path = tmp_path / "TOOLS.md"
    tools_path.write_text(
        "\n".join(
            [
                "| System | Typ | IP:Port | Status | Access | Auth | Nutzung | Ref | Skill |",
                "|--------|-----|---------|--------|--------|------|---------|-----|-------|",
                (
                    "| Demo WSL | WSL2 service | 192.168.50.210:8080 | ✅ | "
                    "Web | no auth | Demo WSL service | [Details](references/wsl.md) | - |"
                ),
            ]
        ),
        encoding="utf-8",
    )

    plan = build_tools_import_plan(tools_path, references_root=tmp_path)
    system = plan.payload["objects"][0]

    assert system["kind"] == "service"
    assert system["data"]["platform"] == "WSL"
    assert system["data"]["placement"] == {
        "state": "unassigned",
        "reason": "No canonical parent is defined by the workspace import.",
    }


def test_import_tools_markdown_creates_hosted_service_relationship(
    tmp_path: Path,
    alembic_session_factory,
) -> None:
    tools_path = tmp_path / "TOOLS.md"
    tools_path.write_text(
        "\n".join(
            [
                "| System | Typ | IP:Port | Status | Access | Auth | Nutzung | Ref | Skill |",
                "|--------|-----|---------|--------|--------|------|---------|-----|-------|",
                (
                    "| Agent Zero | CT 121 | 192.168.50.78:80 | ✅ | "
                    "SSH(key): zoe · Web | zoe key-only; Agent Zero auth configured in UI | "
                    "LAN-only Agent Zero AI framework test instance | "
                    "[Details](references/agent-zero.md) | - |"
                ),
            ]
        ),
        encoding="utf-8",
    )

    with _session(alembic_session_factory) as session:
        result = import_tools_markdown(
            session,
            tools_path,
            references_root=tmp_path,
            owner_principal_id=ensure_seed_owner(session),
        )
        objects = {row.id: row for row in session.scalars(select(CatalogObject)).all()}
        relationships = session.scalars(select(Relationship)).all()

    assert result.objects_imported == 2
    assert result.relationships_imported == 1
    assert objects["ct-121"].kind == "system"
    assert objects["ct-121"].label == "Agent Zero"
    assert '"platform": "LXC"' in objects["ct-121"].data_json
    assert objects["ct-121_agent-zero"].kind == "service"
    assert '"platform": "LXC"' not in objects["ct-121_agent-zero"].data_json
    assert "system:ct-121" not in objects["ct-121_agent-zero"].data_json
    assert [
        {
            "from_ref": relationship.from_ref,
            "relation_type": relationship.relation_type,
            "to_ref": relationship.to_ref,
        }
        for relationship in relationships
    ] == [
        {
            "from_ref": "system:ct-121",
            "relation_type": "hosts",
            "to_ref": "service:ct-121_agent-zero",
        }
    ]


def test_import_tools_markdown_updates_previous_workspace_import_shape(
    tmp_path: Path,
    alembic_session_factory,
) -> None:
    tools_path = tmp_path / "TOOLS.md"
    tools_path.write_text(
        "\n".join(
            [
                "| System | Typ | IP:Port | Status | Access | Auth | Nutzung | Ref | Skill |",
                "|--------|-----|---------|--------|--------|------|---------|-----|-------|",
                (
                    "| Agent Zero | CT 121 | 192.168.50.78:80 | ✅ | "
                    "SSH(key): zoe · Web | zoe key-only | Agent Zero service | "
                    "[Details](references/agent-zero.md) | - |"
                ),
            ]
        ),
        encoding="utf-8",
    )

    with _session(alembic_session_factory) as session:
        session.add(
            CatalogObject(
                id="agent-zero",
                kind="service",
                label="Agent Zero",
                status="active",
                lifecycle="active",
                health="unknown",
                summary="Old import.",
                data_json=(
                    '{"schema_version":1,"source":"workspace_markdown_import",'
                    '"system_id":"system:agent-zero-lxc"}'
                ),
                provenance_json=(
                    '{"source_type":"import",'
                    '"source_ref":"workspace_markdown_import",'
                    '"manual_override":false}'
                ),
            )
        )
        session.flush()
        import_tools_markdown(
            session,
            tools_path,
            references_root=tmp_path,
            owner_principal_id=ensure_seed_owner(session),
        )
        row = session.get(CatalogObject, "ct-121_agent-zero")

    assert row is not None
    assert "system:ct-121" not in row.data_json
    assert "system:agent-zero-lxc" not in row.data_json


def test_import_tools_markdown_removes_stale_workspace_host_relationship(
    tmp_path: Path,
    alembic_session_factory,
) -> None:
    tools_path = tmp_path / "TOOLS.md"
    tools_path.write_text(
        "\n".join(
            [
                "| System | Typ | IP:Port | Status | Access | Auth | Nutzung | Ref | Skill |",
                "|--------|-----|---------|--------|--------|------|---------|-----|-------|",
                (
                    "| Agent Zero | CT 121 | 192.168.50.78:80 | ✅ | "
                    "SSH(key): zoe · Web | zoe key-only | Agent Zero service | "
                    "[Details](references/agent-zero.md) | - |"
                ),
            ]
        ),
        encoding="utf-8",
    )

    with _session(alembic_session_factory) as session:
        upsert_object(
            session,
            CatalogObjectIn(
                id="agent-zero-lxc",
                kind="system",
                label="Agent Zero CT 121",
                status="active",
                summary="Old generated host.",
                data={"schema_version": 1, "source": "workspace_markdown_import"},
                provenance={
                    "source_type": "import",
                    "source_ref": "workspace_markdown_import",
                    "manual_override": False,
                },
            ),
        )
        upsert_object(
            session,
            CatalogObjectIn(
                id="agent-zero",
                kind="service",
                label="Agent Zero",
                status="active",
                summary="Agent Zero service.",
                data={"schema_version": 1, "source": "workspace_markdown_import"},
                provenance={
                    "source_type": "import",
                    "source_ref": "workspace_markdown_import",
                    "manual_override": False,
                },
            ),
        )
        session.add(
            Relationship(
                from_ref="system:agent-zero-lxc",
                relation_type="hosts",
                to_ref="service:agent-zero",
            )
        )
        session.commit()

        import_tools_markdown(
            session,
            tools_path,
            references_root=tmp_path,
            owner_principal_id=ensure_seed_owner(session),
        )
        relationships = session.scalars(select(Relationship)).all()

    assert [
        (relationship.from_ref, relationship.relation_type, relationship.to_ref)
        for relationship in relationships
    ] == [("system:ct-121", "hosts", "service:ct-121_agent-zero")]


def test_import_tools_markdown_merges_canonical_existing_objects(
    tmp_path: Path,
    alembic_session_factory,
) -> None:
    tools_path = tmp_path / "TOOLS.md"
    tools_path.write_text(
        "\n".join(
            [
                "| System | Typ | IP:Port | Status | Access | Auth | Nutzung | Ref | Skill |",
                "|--------|-----|---------|--------|--------|------|---------|-----|-------|",
                (
                    "| Fabrik (Proxmox) | Host | 192.168.50.20:8006 | ✅ | "
                    "SSH(key): zoe | SSH key-only | Proxmox Host | "
                    "[Details](references/fabrik.md) | - |"
                ),
            ]
        ),
        encoding="utf-8",
    )

    with _session(alembic_session_factory) as session:
        upsert_object(
            session,
            CatalogObjectIn(
                id="fabrik-proxmox",
                kind="service",
                label="Fabrik Proxmox",
                status="active",
                data={"schema_version": 1},
            ),
        )
        upsert_object(
            session,
            CatalogObjectIn(
                id="fabrik",
                kind="system",
                label="Fabrik",
                status="active",
                summary="Existing seed object.",
                data={"schema_version": 1, "related_services": ["service:fabrik-proxmox"]},
            ),
        )
        result = import_tools_markdown(
            session,
            tools_path,
            references_root=tmp_path,
            owner_principal_id=ensure_seed_owner(session),
        )
        row = session.get(CatalogObject, "fabrik")

    assert result.objects_imported == 0
    assert row is not None
    assert row.label == "Fabrik"
    assert "workspace_markdown_import" not in row.data_json
    assert '"source_type":"manual"' in row.provenance_json
    assert '"manual_override":true' in row.provenance_json


@pytest.mark.parametrize(
    ("source_status", "expected"),
    [
        ("planned", ("inactive", "planned", "unknown")),
        ("partial", ("active", "active", "degraded")),
        ("unknown", ("active", "active", "unknown")),
        ("", ("active", "active", "unknown")),
        ("maintenance", ("inactive", "active", "maintenance")),
        ("offline", ("inactive", "active", "down")),
    ],
)
def test_markdown_import_preserves_lifecycle_and_health_semantics(
    tmp_path: Path,
    source_status: str,
    expected: tuple[str, str, str],
) -> None:
    tools_path = tmp_path / "TOOLS.md"
    tools_path.write_text(
        "\n".join(
            [
                "| System | Typ | IP:Port | Status | Access | Auth | Nutzung | Ref | Skill |",
                "|--------|-----|---------|--------|--------|------|---------|-----|-------|",
                (
                    f"| State Demo | Service | 192.168.50.210:8080 | {source_status} | "
                    "Web | no auth | State demo | - | - |"
                ),
            ]
        ),
        encoding="utf-8",
    )

    plan = build_tools_import_plan(tools_path, references_root=tmp_path)
    catalog_object = plan.payload["objects"][0]

    assert (
        catalog_object["status"],
        catalog_object["lifecycle"],
        catalog_object["health"],
    ) == expected


def test_markdown_network_rows_require_exact_reviewed_category_evidence(
    tmp_path: Path,
) -> None:
    tools_path = tmp_path / "TOOLS.md"
    tools_path.write_text(
        "\n".join(
            [
                "| System | Typ | IP:Port | Status | Access | Auth | Nutzung | Ref | Skill |",
                "|--------|-----|---------|--------|--------|------|---------|-----|-------|",
                (
                    "| Edge Router | Network | 192.0.2.1:443 | ✅ | Web | none | "
                    "Pilot edge | [Details](references/edge.md) | - |"
                ),
            ]
        ),
        encoding="utf-8",
    )

    with pytest.raises(MarkdownImportNetworkError) as exc_info:
        build_tools_import_plan(tools_path, references_root=tmp_path)

    assert exc_info.value.diagnostics == (
        "missing_category_evidence:network:edge-router",
    )


def test_markdown_network_mapping_is_bound_to_the_exact_import_plan(
    tmp_path: Path,
) -> None:
    tools_path = tmp_path / "TOOLS.md"
    tools_path.write_text(
        "\n".join(
            [
                "| System | Typ | IP:Port | Status | Access | Auth | Nutzung | Ref | Skill |",
                "|--------|-----|---------|--------|--------|------|---------|-----|-------|",
                (
                    "| Edge Router | Network | 192.0.2.1:443 | ✅ | Web | none | "
                    "Pilot edge | [Details](references/edge.md) | - |"
                ),
            ]
        ),
        encoding="utf-8",
    )
    evidence = {
        "edge-router": NetworkClassificationEvidence(
            object_id="edge-router",
            target_category="router",
            evidence_source="references/edge.md#role",
        )
    }

    plan = build_tools_import_plan(
        tools_path,
        references_root=tmp_path,
        network_evidence=evidence,
    )
    catalog_object = plan.payload["objects"][0]

    assert catalog_object["data"]["network"]["category"] == "router"
    assert catalog_object["data"]["import_notes"]["network_category_evidence"] == (
        "references/edge.md#role"
    )

    with pytest.raises(MarkdownImportNetworkError) as exc_info:
        build_tools_import_plan(
            tools_path,
            references_root=tmp_path,
            network_evidence={
                "unknown": NetworkClassificationEvidence(
                    object_id="unknown",
                    target_category="switch",
                    evidence_source="references/edge.md#unknown",
                )
            },
        )
    assert exc_info.value.diagnostics == (
        "unknown_mapping_ref:network:unknown",
        "missing_category_evidence:network:edge-router",
    )


def test_markdown_import_uses_documented_urls_and_omits_unresolved_access(
    tmp_path: Path,
) -> None:
    tools_path = tmp_path / "TOOLS.md"
    tools_path.write_text(
        "\n".join(
            [
                "| System | Typ | Ort | Status | Access/Auth | Nutzung | Ref |",
                "|--------|-----|-----|--------|-------------|---------|-----|",
                (
                    "| Hosted API | External Service | https://example.invalid/api | ✅ | "
                    "Web · REST API | Hosted API | - |"
                ),
                (
                    "| Local Plugin | Gateway Plugin | Denkstube · ~/.local/plugin | ✅ | "
                    "local config | Local plugin | - |"
                ),
            ]
        ),
        encoding="utf-8",
    )

    plan = build_tools_import_plan(tools_path, references_root=tmp_path)
    objects = {item["id"]: item for item in plan.payload["objects"]}

    assert {
        method["endpoint"]
        for method in objects["hosted-api"]["data"]["access_methods"]
    } == {"https://example.invalid/api"}
    assert objects["local-plugin"]["data"]["access_methods"] == []


def test_runtime_designation_requires_a_token(tmp_path, alembic_session_factory):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        "|Name|Type|\n|---|---|\n|Demo|Object Storage Service|\n", encoding="utf-8",
    )
    plan = build_tools_import_plan(path)
    assert [(o["id"], o["kind"]) for o in plan.payload["objects"]] == [("demo", "service")]
    assert not plan.payload["relationships"]
    with _session(alembic_session_factory) as session:
        import_tools_markdown(session, plan, owner_principal_id=ensure_seed_owner(session))
        assert session.execute(select(CatalogObject.id, CatalogObject.kind)).all() == [
            ("demo", "service")
        ]
        assert not session.scalars(select(Relationship)).all()


@pytest.mark.parametrize(
    ("typ", "runtime"),
    [
        ("App on cT 120 (Linux)", "ct-120"),
        ("vM 121 service", "vm-121"),
        ("Hosted LxC 122", "ct-122"),
        ("Linux CoNtAiNeR service", "demo-runtime"),
    ],
)
def test_explicit_runtime_designations(tmp_path, typ, runtime):
    path = tmp_path / "TOOLS.md"
    path.write_text(f"|Name|Type|\n|---|---|\n|Demo|{typ}|\n", encoding="utf-8")
    plan = build_tools_import_plan(path)
    assert plan.payload["relationships"] == [{
        "from_ref": f"system:{runtime}",
        "relation_type": "hosts",
        "to_ref": f"service:{runtime}_demo",
    }]


def test_health_observations_in_preview_and_apply(tmp_path, alembic_session_factory):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        "|Name|Type|Status|\n|---|---|---|\n"
        "|Demo|Service|unhealthy|\n|App|CT 120|UnHeAlThY|\n"
        "|Other|Service|not healthy|\n|Ready|Service|healthy|\n"
        "|Slow|Service|degraded|\n|Stopped|Service|offline|\n|Work|Service|maintenance|\n",
        encoding="utf-8",
    )
    expected = {
        "demo": ("active", "unknown", "active"),
        "ct-120": ("active", "unknown", "active"),
        "ct-120_app": ("active", "unknown", "active"),
        "other": ("active", "unknown", "active"),
        "ready": ("active", "healthy", "active"),
        "slow": ("active", "degraded", "active"),
        "stopped": ("active", "down", "inactive"),
        "work": ("active", "maintenance", "inactive"),
    }
    plan = build_tools_import_plan(path)
    assert {
        o["id"]: (o["lifecycle"], o["health"], o["status"]) for o in plan.payload["objects"]
    } == expected
    with _session(alembic_session_factory) as session:
        import_tools_markdown(session, plan, owner_principal_id=ensure_seed_owner(session))
        assert {
            o.id: (o.lifecycle, o.health, o.status) for o in session.scalars(select(CatalogObject))
        } == expected


@pytest.mark.parametrize(
    ("cell", "web_ip", "documented"),
    [
        ("192.0.2.10:22 · 192.0.2.20:8080", "192.0.2.20", ""),
        ("192.0.2.20:8080 · 192.0.2.10:22", "192.0.2.20", ""),
        ("192.0.2.10:22 · :8080", "192.0.2.10", ""),
        ("192.0.2.10:22 · 192.0.2.20:8080", "192.0.2.20", "https://example.org/app"),
    ],
)
def test_hosted_address_port_pairs(tmp_path, cell, web_ip, documented):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        "|Name|Type|IP:Port|Access|\n|---|---|---|---|\n"
        f"|Demo|CT 120|{cell} {documented}|SSH · Web|\n", encoding="utf-8",
    )
    system, service = build_tools_import_plan(path).payload["objects"]
    assert [p["port"] for p in system["data"]["ports"]] == [22]
    if web_ip != "192.0.2.10":
        assert system["data"]["ports"][0]["ip"] == "192.0.2.10"
    assert system["data"]["access_methods"][0]["endpoint"] == "ssh://192.0.2.10:22"
    url = f"http://{web_ip}:8080"
    assert [e["url"] for e in service["data"]["endpoints"]] == [url]
    assert service["data"]["access_methods"][0]["endpoint"] == (documented or url)


def test_address_port_roles_survive_apply(tmp_path, alembic_session_factory):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        "|Name|Type|IP:Port|Access|\n|---|---|---|---|\n"
        "|Demo|CT 120|192.0.2.20:8080 · 192.0.2.10:22 · 192.0.2.30:445|SSH · Web · API · SMB|\n",
        encoding="utf-8",
    )
    with _session(alembic_session_factory) as session:
        import_tools_markdown(session, path, owner_principal_id=ensure_seed_owner(session))
        system = json.loads(session.get(CatalogObject, "ct-120").data_json)
        service = json.loads(session.get(CatalogObject, "ct-120_demo").data_json)
    assert {m["endpoint"] for m in system["access_methods"]} == {
        "ssh://192.0.2.10:22", "//192.0.2.30",
    }
    assert {m["endpoint"] for m in service["access_methods"]} == {"http://192.0.2.20:8080"}
    assert [e["url"] for e in service["endpoints"]] == ["http://192.0.2.20:8080"]


def test_same_service_port_on_two_addresses(tmp_path):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        "|Name|Type|IP:Port|\n|---|---|---|\n"
        "|Demo|CT 120|192.0.2.10:8080 · 192.0.2.20:8080 · 192.0.2.10:8080|\n",
        encoding="utf-8",
    )
    _, service = build_tools_import_plan(path).payload["objects"]
    assert [e["url"] for e in service["data"]["endpoints"]] == [
        "http://192.0.2.10:8080", "http://192.0.2.20:8080",
    ]
