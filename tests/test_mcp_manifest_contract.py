from __future__ import annotations

import copy
import json
from pathlib import Path

from blockwart.mcp import server
from blockwart.mcp.manifest import (
    JSON,
    canonical_manifest_bytes,
    contract_metadata,
    diagnose_contract,
    manifest_digest,
    runtime_catalog_evidence,
)
from blockwart.mcp.server import TOOLS, local_contract_metadata, validate_runtime_catalog


def test_integrated_mcp_contract_has_reviewed_manifest_evidence() -> None:
    assert contract_metadata(TOOLS, build_revision="issue-777") == {
        "build_revision": "issue-777",
        "contract_version": "1",
        "manifest_digest": "9639f825d29cfbd9e15937e7615f8f1f4f883b61b4f6a6c6aca1667840fe4f4e",
        "tool_count": 54,
    }


def _before_inventory() -> list[JSON]:
    return [tool for tool in TOOLS if tool["name"] != "blockwart.get_inventory"]


def test_inventory_is_the_only_change_to_the_reviewed_contract() -> None:
    assert contract_metadata(_before_inventory(), build_revision="issue-769") == {
        "build_revision": "issue-769",
        "contract_version": "1",
        "manifest_digest": "86a467eb5c596e2fd14c328d1921f3d6f18aa21e40f25da5709e697f98bcd95d",
        "tool_count": 53,
    }


def _before_catalog_retirement() -> list[JSON]:
    """Reverse only the removed catalog kind, filters and their guidance."""
    previous = {tool["name"]: copy.deepcopy(tool) for tool in _before_inventory()}

    def schema(name):
        return previous["blockwart." + name]["inputSchema"]

    def fields(name):
        return schema(name)["properties"]

    kinds = [
        fields(name)["kind"]
        for name in ("search", "get_context", "get_activity", "get_attention", "describe_schema")
    ]
    kinds.append(fields("get_source_coverage")["target_kind"])
    kinds.append(schema("save_project_record")["$defs"]["CatalogObjectIn"]["properties"]["kind"])
    for name in ("create_root", "create_child", "preview_object_update", "update_object"):
        kinds.append(fields(name)["object"]["properties"]["kind"])
    for kind in kinds:
        assert "decision" not in kind["enum"]
        kind["enum"].insert(kind["enum"].index("project"), "decision")

    for name in ("preview_object_update", "update_object"):
        selector = fields(name)["if_links_match"]
        selector["description"] = selector["description"].replace(
            "project or runbook", "project, decision or runbook"
        )
    for name in ("search", "get_context"):
        filters = fields(name)
        assert not {"decision_status", "applies_to"} & filters.keys()
        filters["decision_status"] = {
            "type": "string",
            "enum": ["proposed", "accepted", "superseded", "deprecated", "rejected"],
            "description": "Exact canonical Decision status",
        }
        filters["applies_to"] = {
            "type": "string", "maxLength": 192,
            "pattern": "^(host|system|network|device|service):[^:]+$",
            "description": "Exact authorized asset kind:id Decision scope",
        }
        operational = filters["operational_only"]
        operational["description"] = operational["description"].replace(
            "Runbook and Project", "Runbook, Decision, and Project"
        )
    for spec in (fields("search")["related_object"], fields("get_context")["related_object"],
                 fields("query_graph")["start_ref"]):
        spec["pattern"] = spec["pattern"].replace("|runbook|project", "|runbook|decision|project")
    search = previous["blockwart.search"]
    search["description"] = search["description"].removesuffix(".") + (
        "; decisions: decision_status + applies_to."
    )
    return list(previous.values())


def test_only_the_catalog_kind_is_removed_from_the_manifest() -> None:
    assert contract_metadata(_before_catalog_retirement(), build_revision="issue-758") == {
        "build_revision": "issue-758",
        "contract_version": "1",
        "manifest_digest": "44b45cf630da82d833dd1d7b9e31aee7b0f89f0a9b73565d3377f40c2309c7d8",
        "tool_count": 53,
    }


def _before_agent_status_workflows() -> list[JSON]:
    previous = {tool["name"]: tool for tool in _before_catalog_retirement()}
    operation = previous.pop("blockwart.relationship_batch")
    assert operation["inputSchema"]["properties"]["operations"]["maxItems"] == 32
    projects = previous["blockwart.list_projects"]
    fields = projects["inputSchema"]["properties"]
    assert fields.pop("projection")["enum"] == ["full", "compact"]
    assert fields.pop("max_result_bytes")["minimum"] == 512
    projects["description"] = projects["description"].removesuffix(
        " Use projection=compact for triage and max_result_bytes for bounded pages."
    )
    return list(previous.values())


def test_agent_status_workflows_preserve_the_prior_catalog() -> None:
    assert contract_metadata(_before_agent_status_workflows(), build_revision="issue-746") == {
        "build_revision": "issue-746",
        "contract_version": "1",
        "manifest_digest": "abbbd48c4d56b5995826705379aede94c6ec50704b9e2c5e3bdd3e980d7eabb4",
        "tool_count": 52,
    }


def _before_bounded_workflows() -> list[JSON]:
    """Reverse only the four reviewed changes relative to 6ac83a4."""
    previous = {tool["name"]: tool for tool in _before_agent_status_workflows()}
    version = previous.pop("blockwart.service_version")
    assert version["inputSchema"]["properties"]["action"]["enum"] == ["read", "preview", "apply"]
    batch = previous["blockwart.get_object_contexts"]["inputSchema"]["properties"]
    assert batch.pop("max_result_bytes")["minimum"] == 512
    principal = previous["blockwart.get_admin_principal"]["inputSchema"]["properties"]
    assert principal.pop("projection")["enum"] == ["full", "metadata"]
    audit = previous["blockwart.list_audit_events"]
    selectors = audit["inputSchema"]["properties"]
    assert selectors.pop("projection")["enum"] == ["full", "summary", "part"]
    assert selectors.pop("event_id")["minimum"] == 1
    audit["description"] = audit["description"].removesuffix(
        " Use projection=summary for bounded pages or part with event_id and optional "
        "cursor only; concatenate fragments in order before parsing the event JSON."
    )
    return list(previous.values())


def test_bounded_workflows_preserve_the_prior_catalog() -> None:
    assert contract_metadata(_before_bounded_workflows(), build_revision="issue-551") == {
        "build_revision": "issue-551",
        "contract_version": "1",
        "manifest_digest": "9443b8392d1bcb16ddb0ec5f88fd2d547d9b26cd696529288363f5147b25fbb1",
        "tool_count": 51,
    }


def _before_full_object_limits() -> list[JSON]:
    previous = {tool["name"]: tool for tool in _before_bounded_workflows()}
    fields = previous["blockwart.save_project_record"]["inputSchema"]["$defs"]["CatalogObjectIn"]
    assert fields["properties"]["id"].pop("maxLength") == 128
    assert fields["properties"]["label"].pop("maxLength") == 255
    for name, argument in (
        ("create_root", "object"),
        ("create_child", "object"),
        ("create_attached_device", "device"),
        ("create_service_credential_reference", "credential_reference"),
        ("preview_object_update", "object"),
        ("update_object", "object"),
    ):
        fields = previous[f"blockwart.{name}"]["inputSchema"]["properties"][argument]["properties"]
        assert fields["id"].pop("maxLength") == 128
        assert fields["label"].pop("maxLength") == 255
    return list(previous.values())


def test_full_object_limits_are_the_only_manifest_change() -> None:
    assert contract_metadata(_before_full_object_limits(), build_revision="issue-447") == {
        "build_revision": "issue-447",
        "contract_version": "1",
        "manifest_digest": "d7dd40c2545af63d5c6372aa5dddee0c3e15de82ae636a9c29466b2d8dc52398",
        "tool_count": 51,
    }


def _before_research_links() -> list[JSON]:
    previous = {tool["name"]: tool for tool in _before_full_object_limits()}
    read = previous["blockwart.get_project_record"]
    read["description"] = read["description"].removesuffix(
        " Set link_direction to list research links instead; only then use limit "
        "(default 20), cursor or version."
    )
    for key in ("link_direction", "limit", "cursor", "version"):
        del read["inputSchema"]["properties"][key]

    save = previous["blockwart.save_project_record"]
    save["description"] = save["description"].removesuffix(
        " kind=research_link: omit record_id; cite or promote a source version to "
        "home_record_id or (promote only) new_task_title. Preview by default; set "
        "preview=false only to commit."
    )
    record = save["inputSchema"]["properties"]["record"]
    reference = "#/$defs/ResearchLinkIn"
    assert record["discriminator"]["mapping"].pop("research_link") == reference
    assert record["oneOf"].pop() == {"$ref": reference}
    del save["inputSchema"]["$defs"]["ResearchLinkIn"]
    return list(previous.values())


def test_research_links_extend_only_two_existing_project_tools() -> None:
    # Single-tool and full-catalog fingerprints from 7cdcca9.
    previous = _before_research_links()
    tools = {tool["name"]: tool for tool in previous}
    assert manifest_digest([tools["blockwart.get_project_record"]]) == (
        "b5e5cc54f379a88b688365cc74d127a8843491e1d13dcbf2293465547981b716"
    )
    assert manifest_digest([tools["blockwart.save_project_record"]]) == (
        "579f7f93d625134d28f4de6449f6154cd8ee29af45148962e68e23333d4a80ff"
    )
    metadata = contract_metadata(previous, build_revision="issue-448")

    assert metadata == {
        "build_revision": "issue-448",
        "contract_version": "1",
        "manifest_digest": "04065ffb49760568d03abfb6334b49e909ebb9e3c88069b5d85521ac45b24763",
        "tool_count": 51,
    }


def _before_compact_descriptions() -> list[JSON]:
    previous = {tool["name"]: tool for tool in _before_research_links()}
    fixture = Path(__file__).parent / "contracts" / "mcp_descriptions_before_448.json"
    for entry in json.loads(fixture.read_text(encoding="utf-8")):
        for path in entry["paths"]:
            node = previous
            for key in path.split("/"):
                node = node[key]
            assert len(node["description"]) < len(entry["description"])
            node["description"] = entry["description"]
    return list(previous.values())


def test_only_description_strings_changed_for_compact_guidance() -> None:
    assert contract_metadata(_before_compact_descriptions(), build_revision="base")[
        "manifest_digest"
    ] == "658984aa8ec54cc4faba9a17616836b2e26c5971a0d058cb7266b909686ddf27"


def _before_graph_queries() -> list[JSON]:
    return [
        tool for tool in _before_compact_descriptions() if tool["name"] != "blockwart.query_graph"
    ]


def test_graph_query_is_the_only_addition_to_the_previous_manifest() -> None:
    previous = contract_metadata(_before_graph_queries(), build_revision="base")
    assert previous["tool_count"] == 50
    assert previous["manifest_digest"] == (
        "1943b52e08b53bb65d6386aa6044912bea264d1ccd48309d6ab2704419b6fb2f"
    )


def _before_documented_paths() -> list[JSON]:
    previous = [
        copy.deepcopy(tool)
        for tool in _before_graph_queries()
        if tool["name"] != "blockwart.get_network_path"
    ]
    for tool in previous:
        props = tool["inputSchema"]["properties"]
        if tool["name"] in {
            "blockwart.describe_schema",
            "blockwart.create_relationship",
            "blockwart.delete_relationship",
        }:
            for name in ("member_of", "routes_via"):
                props["relation_type"]["enum"].remove(name)
        if tool["name"] in {"blockwart.create_relationship", "blockwart.delete_relationship"}:
            fields = props["metadata"]["properties"]
            assert fields.pop("memberships")["items"]["required"] == ["interface", "kind"]
            assert fields.pop("routes")["items"]["required"] == ["destination"]
    return previous


def test_only_documented_paths_extend_the_reviewed_manifest() -> None:
    assert contract_metadata(_before_documented_paths(), build_revision="base")[
        "manifest_digest"
    ] == ("7f5c618f29a5b61f3d57e6f487ec279e25df01a0f3789a5d0dc77ce42d73f94b")


def _reviewed_tools(*, undo_links: bool = False, undo_annotation: bool = False) -> list[JSON]:
    # Copy each tool separately because registration reuses scope and projection schemas.
    previous = _before_documented_paths()
    for tool in previous:
        if tool["name"] in {
            "blockwart.save_project_record",
            "blockwart.act_on_project_record",
            "blockwart.import_project_legacy",
        }:
            key = tool["inputSchema"]["properties"]["idempotency_key"]
            assert key.pop("pattern") == "^[!-~]+$"
            assert key.pop("not") == {"pattern": r"\n"}
    if undo_links:
        for tool in previous:
            if tool["name"] in ("blockwart.update_object", "blockwart.preview_object_update"):
                del tool["inputSchema"]["properties"]["if_links_match"]
    if undo_annotation:
        safe = next(tool for tool in previous if tool["name"] == "blockwart.credential_safe")
        assert safe["annotations"]["destructiveHint"] is True
        safe["annotations"]["destructiveHint"] = False
    return previous


def test_project_key_constraints_are_the_only_manifest_change() -> None:
    assert contract_metadata(_reviewed_tools(), build_revision="base")["manifest_digest"] == (
        "68b236d93fedf46cba178501c894ad171dedca2017017d7b9dea21aea3836329"
    )


def test_only_link_condition_added() -> None:
    previous = _reviewed_tools(undo_links=True)
    assert contract_metadata(previous, build_revision="base")["manifest_digest"] == (
        "633d96f6bc69c5f93a8f6a3096b4ddd60a3861197ea2e391ed46883e45e6afd4"
    )


def test_safe_annotation_is_the_only_manifest_change() -> None:
    previous = _reviewed_tools(undo_annotation=True)
    assert contract_metadata(previous, build_revision="base")["manifest_digest"] == (
        "cd5841c2339e416e73159e93a416da0a74594a47f9b650fe5d512d8fc70648a7"
    )


def test_reverting_both_changes_restores_agent_guidance() -> None:
    previous = _reviewed_tools(undo_links=True, undo_annotation=True)
    assert contract_metadata(previous, build_revision="base")["manifest_digest"] == (
        "85b2592e73cc407741d3c67295e2fc8731b6d5a5de1f182201167129e77f085f"
    )


def _tools_before_agent_guidance() -> list[JSON]:
    return _restore_agent_guidance(_reviewed_tools(undo_links=True, undo_annotation=True))


def test_reverting_guidance_restores_the_reviewed_branch_manifest() -> None:
    for tools, expected in (
        (_reviewed_tools(), "f6b28559598a6c9c9442ad49411d97d6ad118d824c9e61d9868471aecbd062c7"),
        (
            _reviewed_tools(undo_links=True),
            "ebcb01b444041559dcf631fc9d4bf57ab1229489810bdae9fc592ae227d269f3",
        ),
        (
            _reviewed_tools(undo_annotation=True),
            "43df482ed967498207a62217aad1d05dab505ad6ae6a489df89ccf39a998ddaa",
        ),
    ):
        previous = _restore_agent_guidance(tools)
        assert contract_metadata(previous, build_revision="base")["manifest_digest"] == expected


def _restore_agent_guidance(previous: list[JSON]) -> list[JSON]:
    original = json.loads(
        (Path(__file__).parent / "contracts" / "mcp_descriptions_before_378.json").read_text(
            encoding="utf-8"
        )
    )
    for tool in previous:
        if tool["name"] in original:
            assert tool["description"] != original[tool["name"]]
            tool["description"] = original.pop(tool["name"])
    assert not original
    return previous


def test_agent_guidance_only_changes_reviewed_descriptions() -> None:
    assert (
        contract_metadata(_tools_before_agent_guidance(), build_revision="base")["manifest_digest"]
        == "45edd4d24d681faf6dba79bc278c712cf7312825190a4c29230611b8becd2820"
    )


def _tools_before_grant_scope_guidance() -> list[JSON]:
    previous = _tools_before_agent_guidance()
    tools_by_name = {tool["name"]: tool for tool in previous}
    old_scope_description = (
        "responsibility requires owner on host/system/service; includes Operations "
        "Runbooks, not credential ownership."
    )
    new_scope_description = (
        "self covers only the anchor; subtree covers the anchor and canonical placement "
        "descendants. responsibility requires owner on host/system/service; includes "
        "Operations Runbooks, not credential ownership."
    )
    for name in (
        "blockwart.preview_grant_scope",
        "blockwart.create_grant",
        "blockwart.update_grant",
    ):
        scope = tools_by_name[name]["inputSchema"]["properties"]["scope"]
        assert scope["description"] == new_scope_description
        scope["description"] = old_scope_description

    create_grant = tools_by_name["blockwart.create_grant"]
    old_create_description = "Create one authorized direct object grant using the current ETag."
    assert create_grant["description"] == old_create_description + (
        " For full Owner rights on a host or system and its placed descendants, "
        "preview owner/subtree with blockwart.preview_grant_scope, then pass "
        "role=owner and scope=subtree explicitly. Use owner/self for object-only "
        "ownership; do not use responsibility unless broader operational reach "
        "is intended."
    )
    create_grant["description"] = old_create_description
    return previous


def test_grant_scope_manifest_delta_is_only_four_descriptions() -> None:
    previous = _tools_before_grant_scope_guidance()
    # Canonical manifest from d4dacdc, before #352. Any other delta survives the reversal.
    assert contract_metadata(previous, build_revision="base")["manifest_digest"] == (
        "797b5f6585ef30d1f71cd891df902f3b43444d0ab54f4f78ef3d092db581245e"
    )


def test_safe_manifest_delta_is_one_new_tool():
    previous = [
        tool
        for tool in _tools_before_grant_scope_guidance()
        if tool["name"] != "blockwart.credential_safe"
    ]
    assert len(previous) == 48
    assert contract_metadata(previous, build_revision="base")["manifest_digest"] == (
        "3d30cc14192c9369d1d0ac12ef4c796ebc3d35d104d2c6a5ae24a4a0dcd8802a"
    )


def test_project_instruction_manifest_delta_is_only_three_projection_descriptions() -> None:
    """Reversing the reviewed description change restores the pre-#333 digest."""
    previous = [
        tool
        for tool in _tools_before_grant_scope_guidance()
        if tool["name"] != "blockwart.credential_safe"
    ]
    changed = set()
    old_description = (
        "Closed server-defined read profile. compact keeps identity, state, and the "
        "type-aware short fields; context adds network, integrity, monitoring, and "
        "the detail document; full is the unchanged complete contract."
    )
    new_description = old_description.replace(
        "type-aware short fields",
        "type-aware knowledge fields including full Project Instructions",
    )
    for tool in previous:
        projection = tool["inputSchema"].get("properties", {}).get("projection")
        if projection is not None:
            assert projection["description"] == new_description
            projection["description"] = old_description
            changed.add(tool["name"])
    assert changed == {
        "blockwart.search",
        "blockwart.get_context",
        "blockwart.get_object_contexts",
    }
    # Generated independently from base 1574db2: no schema, permission,
    # annotation, tool-count or unrelated description delta may hide here.
    assert contract_metadata(previous, build_revision="base")["manifest_digest"] == (
        "69cf6585eb7f3e2cf71ec38ef2ee6abf2d706df8f1b175687452fc8f2402d8a0"
    )


def test_manifest_bytes_and_digest_ignore_registered_tool_order() -> None:
    original = copy.deepcopy(TOOLS)
    reordered = [_reverse_mapping_order(tool) for tool in reversed(copy.deepcopy(TOOLS))]

    assert canonical_manifest_bytes(original) == canonical_manifest_bytes(reordered)
    assert contract_metadata(original, build_revision="same-build") == contract_metadata(
        reordered,
        build_revision="same-build",
    )


def _reverse_mapping_order(value):
    if isinstance(value, dict):
        return {key: _reverse_mapping_order(value[key]) for key in reversed(value)}
    if isinstance(value, list):
        return [_reverse_mapping_order(item) for item in value]
    return value


def test_reduced_catalog_is_incompatible_before_normal_tool_use() -> None:
    local = contract_metadata(TOOLS, build_revision="same-build")
    reduced = contract_metadata(TOOLS[:22], build_revision="same-build")

    diagnosis = diagnose_contract(local, api=reduced)

    assert local["tool_count"] == 54
    assert reduced["tool_count"] == 22
    assert diagnosis["status"] == "incompatible"
    assert diagnosis["classification"] == "wrapper_drift"


def test_same_tool_count_with_a_different_schema_is_incompatible() -> None:
    changed = copy.deepcopy(TOOLS)
    changed[0]["inputSchema"]["properties"]["limit"]["maximum"] = 49
    local = contract_metadata(TOOLS, build_revision="same-build")
    other = contract_metadata(changed, build_revision="same-build")

    assert local["tool_count"] == other["tool_count"]
    assert local["manifest_digest"] != other["manifest_digest"]
    assert diagnose_contract(local, api=other)["status"] == "incompatible"


def test_contract_diagnostic_covers_compatible_incompatible_and_unknown() -> None:
    local = contract_metadata(TOOLS, build_revision="same-build")
    incompatible = {**local, "build_revision": "other-build"}

    assert diagnose_contract(local, api=local)["status"] == "compatible"
    assert diagnose_contract(local, api=incompatible)["status"] == "incompatible"
    assert diagnose_contract(local)["status"] == "unknown"


def test_api_and_wrapper_metadata_share_source_build_contract_and_digest() -> None:
    expected = contract_metadata(TOOLS, build_revision="source-build")

    assert local_contract_metadata(build_revision="source-build") == expected


def test_runtime_catalog_verifier_distinguishes_stale_catalog_without_leaking_it(
    tmp_path: Path,
) -> None:
    local = contract_metadata(TOOLS, build_revision="same-build")
    stale_tools = copy.deepcopy(TOOLS[:22])
    stale_tools[0]["private_runtime_value"] = "token-should-not-appear"
    runtime = runtime_catalog_evidence(stale_tools)
    catalog_path = tmp_path / "materialized-tools.json"
    catalog_path.write_text(json.dumps({"tools": stale_tools}))

    diagnosis = diagnose_contract(local, api=local, runtime_catalog=runtime)
    file_diagnosis = validate_runtime_catalog(str(catalog_path))

    assert diagnosis["status"] == "incompatible"
    assert diagnosis["classification"] == "stale_runtime_catalog"
    assert diagnosis["runtime_catalog_status"] == "incompatible"
    assert "token-should-not-appear" not in json.dumps(diagnosis)
    assert file_diagnosis["status"] == "incompatible"
    assert file_diagnosis["classification"] == "stale_runtime_catalog"
    assert "token-should-not-appear" not in json.dumps(file_diagnosis)


def test_doctor_reports_wrapper_drift_against_divergent_api(monkeypatch) -> None:
    local = contract_metadata(TOOLS, build_revision="same-build")
    monkeypatch.setattr(
        server,
        "fetch_json",
        lambda path, params: {**local, "build_revision": "old-api-build"},
    )

    diagnosis = server.doctor_contract()

    assert diagnosis["status"] == "incompatible"
    assert diagnosis["classification"] == "wrapper_drift"
    assert diagnosis["api_status"] == "incompatible"


def test_doctor_reports_unknown_when_api_metadata_is_unreachable(monkeypatch) -> None:
    def unreachable(path, params):
        raise server.UpstreamError(
            "upstream_http_error",
            "Blockwart Agent API returned an error.",
        )

    monkeypatch.setattr(server, "fetch_json", unreachable)

    diagnosis = server.doctor_contract()

    assert diagnosis["status"] == "unknown"
    assert diagnosis["classification"] == "unknown"


def test_doctor_separates_stale_runtime_catalog_from_wrapper_drift(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """A matching API with a reduced materialized list is not wrapper drift."""
    monkeypatch.setattr(
        server, "fetch_json", lambda path, params: dict(server.local_contract_metadata())
    )
    # Same drift shape as the 2026-08-13 production find: deliberately fewer
    # materialized tools than the API contract publishes.
    catalog_path = tmp_path / "materialized-tools.json"
    catalog_path.write_text(json.dumps({"tools": copy.deepcopy(TOOLS[:-9])}))

    diagnosis = server.doctor_contract(runtime_catalog_path=str(catalog_path))

    assert diagnosis["api_status"] == "compatible"
    assert diagnosis["runtime_catalog_status"] == "incompatible"
    assert diagnosis["status"] == "incompatible"
    assert diagnosis["classification"] == "stale_runtime_catalog"


def test_safe_reconciliation_manifest_delta_is_explicit():
    previous = _tools_before_grant_scope_guidance()
    safe_tool = next(tool for tool in previous if tool["name"] == "blockwart.credential_safe")
    properties = safe_tool["inputSchema"]["properties"]
    assert properties.pop("operation_id") == {"type": "string", "pattern": "^[a-f0-9]{64}$"}
    properties["action"]["enum"].remove("reconcile")
    safe_tool["description"] = safe_tool["description"].replace(
        "Dispatched operations only reconcile; reconcile accepts its operation_id. ", ""
    )
    assert contract_metadata(previous, build_revision="base")["manifest_digest"] == (
        "4adaea66354cf559dd1ad6cc4465acb23bcf6e700a9d07291de53d1024f35cf8"
    )


def test_every_tool_has_one_handler_and_duplicate_registration_fails(monkeypatch):
    import pytest

    handlers = server.TOOL_HANDLERS
    assert sorted(handlers) == sorted(tool["name"] for tool in TOOLS)
    assert all(callable(handler) for handler in handlers.values())
    monkeypatch.setitem(
        server.write_tools.HANDLERS, "blockwart.search", handlers["blockwart.search"]
    )
    with pytest.raises(RuntimeError, match="Duplicate MCP handler"):
        server._tool_handlers()
