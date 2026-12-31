"""Exercise the selected-object fragment through the normal, authorized routes."""

import pytest
from catalog_root_support import root_client, root_state  # noqa: F401
from test_ui_editor_roundtrip import EditorForm
from test_ui_form_retries import OBJECT, _save, _stored, editor  # noqa: F401

PANEL = OBJECT + "?inspector=1&lang=de"


def test_counted_groups_are_scoped_and_edit_the_original_revision(editor):  # noqa: F811
    client, state, _ = editor
    hardware = {
        "model": "Storage box",
        "drives": [{"device": f"d{n}", "capacity_bytes": 1000000000} for n in range(8)],
        "network_adapters": [{"interface": f"eth{n}"} for n in range(4)],
        "memory": {"installed_capacity": "8 GB", "extra": "preserve"},
    }
    _save(state, "host", {
        "hardware": hardware,
        "os": {"name": "Sample OS", "version": "2"},
        "network": {
            "addresses": [{"interface": "eth0", "ip": "192.0.2.34"}],
            "default_gateway": "192.0.2.1",
        },
        "installed_software": [{"name": "Example", "version": "1"}],
        "endpoints": [{"type": "ssh", "url": "ssh://example.invalid", "port": 22}],
    })
    response = client.get(PANEL)
    assert response.status_code == 200
    page = response.text
    for value in ("8 Laufwerke", "4 Adapter", "Storage box", "8 GB", "Sample OS 2",
                  "192.0.2.34", "192.0.2.1", "ssh://example.invalid"):
        assert value in page
    full = client.get(OBJECT + "?lang=de").text
    for value in ("d7", "eth3", "Sample OS 2", "192.0.2.1", "ssh://example.invalid",
                  'id="endpoints-title">Endpunkte', 'id="relationships">Verbindungen'):
        assert value in full
    assert "preserve" not in page
    assert page.count('class="inspect-group"') == 5
    assert page.count("data-section-edit=") == 5
    assert "<form" not in page
    form = EditorForm(client.get(PANEL + "&edit=hardware"))
    assert "hardware_memory" not in form.values
    software = EditorForm(client.get(PANEL + "&edit=installed-software"),
                          action=OBJECT + "/installed-software")
    form.submit(client, hardware_model="New model")
    assert _stored(state).data["hardware"] == {**hardware, "model": "New model"}
    software.submit(client, status=412, software_version="old draft")
    updated = EditorForm(client.get(PANEL + "&edit=installed-software"),
                         action=OBJECT + "/installed-software")
    updated.submit(client, software_version="2")
    assert _stored(state).data["installed_software"][0]["version"] == "2"
    network = EditorForm(client.get(PANEL + "&edit=network"), action=OBJECT + "/network")
    network.submit(client, endpoint_port="2222")
    saved = _stored(state).data
    assert str(saved["endpoints"][0]["port"]) == "2222"
    assert saved["network"]["default_gateway"] == "192.0.2.1"
    assert saved["network"]["addresses"][0]["ip"] == "192.0.2.34"
    assert saved["hardware"]["drives"] == hardware["drives"]


def test_inspector_only_opens_relevant_editors(editor):  # noqa: F811
    client, state, _ = editor
    _save(state, "service", {})
    for section in ("permissions", "hardware", "device", "reference-content", "unknown"):
        page = client.get(PANEL + "&edit=" + section)
        assert page.status_code == 200 and "<form" not in page.text
    connections = client.get(PANEL + "&edit=relationship-add")
    assert connections.status_code == 200
    assert 'data-editor="relationship-add"' in connections.text
    assert "BLOCKWART_EXPLORER_ASSETS" not in connections.text


@pytest.mark.parametrize("cpu", ["Example CPU", [{"name": "Example CPU"}]])
def test_hardware_model_edit_preserves_non_mapping_cpu(editor, cpu):  # noqa: F811
    client, state, _ = editor
    hardware = {"model": "Original", "cpu": cpu}
    _save(state, "host", {"hardware": hardware})
    form = EditorForm(client.get(PANEL + "&edit=hardware"))
    assert not any(key.startswith("hardware_cpu_") for key in form.values)
    form.submit(client, hardware_model="Replacement")
    assert _stored(state).data["hardware"] == {**hardware, "model": "Replacement"}
