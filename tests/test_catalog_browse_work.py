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
