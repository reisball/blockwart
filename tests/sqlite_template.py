"""Opt-in for tests that need a current, empty schema, not the migration itself."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

# Only the standard alembic_database fixture uses this list. New modules, explicit
# factory calls and custom backend fixtures keep fresh migrations by default.
# Never opt in startup, migration, backup/recovery, SQLite file, WAL, lock or
# isolation tests. Keep exceptions in mixed modules below (all parameter values).
TEMPLATE_MODULES = {
    "test_activity_feed.py",
    "test_agent_api.py",
    "test_agent_search_relevance.py",
    "test_api_auth.py",
    "test_api_v1.py",
    "test_application_queries.py",
    "test_attention_filters_313.py",
    "test_attention_tasks.py",
    "test_attention_view.py",
    "test_authorization_policy.py",
    "test_authorized_reads.py",
    "test_boundary_contract.py",
    "test_catalog_api.py",
    "test_catalog_owner_escalation.py",
    "test_catalog_role_admin.py",
    "test_catalog_root_creation.py",
    "test_credential_safe.py",
    "test_credential_safe_ui.py",
    "test_device_commands.py",
    "test_device_ui.py",
    "test_endpoint_host_roundtrip.py",
    "test_endpoint_omitted_types.py",
    "test_endpoint_url_edits.py",
    "test_field_validation_errors.py",
    "test_identity.py",
    "test_identity_ui.py",
    "test_interface_type_errors.py",
    "test_knowledge_link_preservation.py",
    "test_login_challenge.py",
    "test_network_topology.py",
    "test_object_context_batch.py",
    "test_object_rename.py",
    "test_object_schema.py",
    "test_object_update_preview.py",
    "test_own_direct_grants.py",
    "test_pending_reference_checks.py",
    "test_principal_admin_api.py",
    "test_principal_admin_ui.py",
    "test_principal_management.py",
    "test_project_access_preview.py",
    "test_project_agent_instructions.py",
    "test_project_empty_source.py",
    "test_project_objects.py",
    "test_project_workspace.py",
    "test_rbac_boundaries_297.py",
    "test_read_projection.py",
    "test_read_projection_budget.py",
    "test_reference_content_activity_review_315.py",
    "test_reference_content_boundary.py",
    "test_reference_content_history_review_315.py",
    "test_reference_content_typed_preservation_315.py",
    "test_reference_content_ui_315.py",
    "test_relationship_integrity.py",
    "test_relationship_schema_contract.py",
    "test_remember_session.py",
    "test_responsibility_boundaries_320.py",
    "test_responsibility_ui_320.py",
    "test_root_project_creator.py",
    "test_service_components.py",
    "test_service_credential_references.py",
    "test_shared_input_diagnostics.py",
    "test_sqlite_template.py",
    "test_ui.py",
    "test_ui_json_shape.py",
    "test_workspace_search.py",
}

FRESH_CASES = {
    "test_concurrent_catalog_role_removal_cannot_orphan_the_last_owner",
    "test_concurrent_renames_from_one_base_etag_let_exactly_one_win",
    "test_migration_is_dry_run_first_and_apply_is_explicit",
    "test_migration_rejects_stale_plans_and_is_all_or_nothing",
    "test_migration_reports_fingerprint_and_unknown_mapping_blockers",
    "test_parallel_creations_on_one_service_revision_have_exactly_one_winner",
    "test_parallel_last_admin_demotions_have_exactly_one_winner",
    "test_parallel_retries_with_one_key_create_exactly_once",
    "test_parallel_same_key_project_chronology_appends_once",
    "test_previews_leave_the_catalog_byte_and_row_exact_on_sqlite",
    "test_rest_parallel_create_root_same_key_creates_exactly_once",
}


def clone_template(source: Path, destination: Path) -> None:
    """Back up committed pages, including WAL content, without sharing connections."""
    destination.touch(exist_ok=False)
    with (
        closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)) as template,
        closing(sqlite3.connect(destination)) as clone,
    ):
        template.backup(clone)
