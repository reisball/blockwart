"""Opt-in extension only: no new graph types, inferred links or secret fields."""

import pytest
from pydantic import ValidationError

from blockwart.db.graph_types import builtin_types, node_type_key
from blockwart.domain.network_profiles import NETWORK_ROLES, association, network_role
from blockwart.domain.relationships import NETWORK_DEVICE_CATEGORIES
from blockwart.main import create_app
from blockwart.mcp.server import describe_schema_payload
from blockwart.schemas.catalog import CatalogObjectIn, ObjectRenameCandidate
from blockwart.services.record_integrity import _StoredCatalogObjectIn


def data(role=None, category="segment"):
    network = {"category": category, "vendor_extension": {"role": "lan"}}
    if role is not None:
        network["topology_v1"] = {"role": role}
    return {"schema_version": 1, "network": network}


def test_only_explicit_profiles_and_directed_links_are_interpreted():
    site, lan, overlay, vpn = map(data, NETWORK_ROLES)
    assert network_role(data()) == ""
    assert association(data(), "related_to", site) == "at_site"
    assert association(lan, "related_to", site) == "at_site"
    for other in (site, overlay, vpn):
        assert association(other, "related_to", site) == ""
    for category in NETWORK_DEVICE_CATEGORIES:
        device = data(category=category)
        assert association(device, "related_to", site) == "at_site"
        assert association(device, "related_to", lan) == "on_lan"
        for other in (data(), overlay, vpn):
            assert association(device, "related_to", other) == ""
        assert association(site, "related_to", device) == ""
        assert association(device, "uses", lan) == ""
        assert association(device, "uses", vpn) == ""
        eligible = category in ("gateway", "firewall", "router")
        assert association(vpn, "uses", device) == ("vpn_on" if eligible else "")
        assert association(vpn, "routes_via", device) == ""


@pytest.mark.parametrize(
    "profile", [None, "site", {}, {"role": ["lan"]}, {"role": "LAN"}, {"role": "lan", "x": 1}]
)
def test_malformed_profiles_are_not_roles_but_old_extras_stay_readable_and_pinned(profile):
    document = data()
    document["network"]["topology_v1"] = profile
    payload = {"id": "test", "kind": "network", "label": "LAN", "data": document}
    assert network_role(document) == ""
    assert node_type_key("network", document) == "catalog.network"
    for reader in (_StoredCatalogObjectIn, ObjectRenameCandidate):
        assert reader.model_validate(payload).data == document
    with pytest.raises(ValidationError, match=r"data\.network\.topology_v1"):
        CatalogObjectIn.model_validate(payload)


@pytest.mark.parametrize("kind,category", [("host", "segment"), ("network", "switch")])
def test_profile_requires_network_segment(kind, category):
    document = data("lan", category)
    with pytest.raises(ValidationError, match="only allowed for a network"):
        CatalogObjectIn(id="test", kind=kind, label="LAN", data=document)
    assert node_type_key(kind, document) == f"catalog.{kind}"


def test_rest_and_scoped_mcp_discover_the_same_extension_without_changing_v1_declarations():
    assert "topology_v1" not in str(builtin_types())
    schema = create_app().openapi()["x-blockwart-object-schema"]
    network = next(k for k in schema["kinds"] if k["kind"] == "network")
    extension = network["network_topology_v1"]
    assert extension["path"] == "data.network.topology_v1"
    assert extension["role"]["enum"] == list(NETWORK_ROLES)
    assert extension["category"] == "segment"
    scoped = describe_schema_payload("network", sections=["object_fields"])
    assert scoped["kinds"][0]["network_topology_v1"] == extension
    for relation, usage in extension["relationships"].items():
        result = describe_schema_payload(relation_type=relation, sections=["relationships"])
        assert result["relationships"]["types"][0]["network_topology_v1"] == usage
