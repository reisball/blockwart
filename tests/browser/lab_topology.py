"""Opt-in keyboard checks against pre-rendered synthetic inventory, without a listener."""

import json
import subprocess
from pathlib import Path

from catalog_root_support import root_client, root_state  # noqa: F401
from test_lab_topology import NETWORK, PLACEMENT, SITES, lab  # noqa: F401


def test_placement_keyboard(lab):  # noqa: F811
    pages = {}
    for language in ("de", "en"):
        for url in (
            PLACEMENT, PLACEMENT + "&q=api", PLACEMENT + "&selected=api",
            NETWORK + "&q=switch", SITES + "&q=legacy",
            "/objects/graph/explore?start_ref=network:switch&layout=list",
        ):
            target = url + "&lang=" + language
            response = lab.get(target)
            assert response.status_code == 200
            pages[target] = response.text
    for key in ("api", "desk", "switch", "legacy", "existing-object", "two"):
        response = lab.get(f"/objects/{key}?inspector=1")
        assert response.status_code == 200
        pages[f"/objects/{key}"] = response.text
    subprocess.run(
        ["node", Path(__file__).with_suffix(".js")],
        input=json.dumps(pages), text=True, check=True, timeout=60,
    )
