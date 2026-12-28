"""Work budget for the catalog explorer, including its template context."""

from unittest.mock import patch

from catalog_root_support import _asset, _login, root_client, root_state  # noqa: F401

from blockwart.db.session import transaction
from blockwart.services import queries
from blockwart.services.catalog import create_relationship, upsert_object


def test_browse_skips_individual_relationship_and_topology_models(
    root_client,  # noqa: F811
    root_state,  # noqa: F811
) -> None:
    with root_state["session_factory"]() as session, transaction(session):
        for i in range(48):
            service_id = f"fanout-{i:02}"
            upsert_object(session, _asset(service_id, kind="service"))
            create_relationship(
                session,
                from_ref="host:existing-object",
                relation_type="hosts",
                to_ref=f"service:{service_id}",
            )

    _login(root_client, root_state["owner_session"])
    with (
        patch.object(
            queries, "_relationship_display_cards", wraps=queries._relationship_display_cards
        ) as cards,
        patch.object(
            queries, "build_topology_read_model", wraps=queries.build_topology_read_model
        ) as topology,
    ):
        response = root_client.get("/")
        assert response.status_code == 200
        assert "service:fanout-47" in response.text
        assert (cards.call_count, topology.call_count) == (0, 0)


def test_detail_scales_by_one_actor_policy(
    root_client,  # noqa: F811
    root_state,  # noqa: F811
):
    from sqlalchemy import event

    from blockwart.domain.auth import CatalogRole
    from blockwart.services.identity import create_service_account

    _login(root_client, root_state["owner_session"])
    counts = []
    for before, after in ((0, 1), (1, 21)):
        with root_state["session_factory"]() as session, transaction(session):
            engine = session.get_bind()
            for i in range(before, after):
                create_service_account(
                    session,
                    login=f"view.{i:02}",
                    display_name=f"Viewer {i}",
                    catalog_role=CatalogRole.CATALOG_VIEWER,
                )
        statements = []

        def capture(_conn, _cursor, sql, *_, statements=statements):
            statements.append(" ".join(sql.split()))

        event.listen(engine, "before_cursor_execute", capture)
        try:
            page = root_client.get("/objects/existing-object?edit=permissions&lang=en")
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert page.status_code == 200 and f"view.{after - 1:02}" in page.text
        counts.append(statements.count("SELECT catalog_objects.id FROM catalog_objects"))
    assert counts[0] == counts[1], counts
