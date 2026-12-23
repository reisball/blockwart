"""Validation and normalization for object edit forms."""

import json
import re
from collections.abc import Mapping
from ipaddress import ip_address
from typing import Any

from blockwart.domain.interfaces import endpoint_alias, normalize_endpoint
from blockwart.domain.object_schema import (
    is_safe_external_http_url,
)
from blockwart.domain.security import redact_secret_values
from blockwart.ui.object_fields import (
    ATTACHMENT_RELATION_TYPE,
    DECISION_REFERENCE_LIST_FIELDS,
    DECISION_TEXT_FIELDS,
    DECISION_TEXT_LIST_FIELDS,
    DECISION_TIMESTAMP_FIELDS,
    ENDPOINT_TYPES,
    _display_access_methods,
    _endpoint_form_type,
    _list_of_mappings,
    _normalize_endpoint_type,
    _padded_mappings,
    _split_form_lines,
    _split_multivalue,
)


def _network_form_rows(form: Any) -> dict[str, list[dict[str, Any]]]:
    return {
        "network_addresses": _submitted_form_rows(
            form,
            {
                "ip": "address_ip",
                "interface": "address_interface",
                "scope": "address_scope",
            },
        ),
        "network_ports": _submitted_form_rows(
            form,
            {
                "port": "port_value",
                "protocol": "port_protocol",
                "purpose": "port_purpose",
                "exposure": "port_exposure",
            },
        ),
        "network_endpoints": _submitted_form_rows(
            form,
            {
                "type": "endpoint_type",
                "url": "endpoint_url",
                "port": "endpoint_port",
            },
        ),
    }


def _access_form_rows(
    form: Any, read_model: Any
) -> tuple[list[dict[str, Any]], dict[tuple[str, int], str]]:
    rows = _submitted_form_rows(
        form,
        {
            "source_ref": "method_ref",
            "index": "method_index",
            "type": "method_type",
            "endpoint": "method_endpoint",
            "auth_mode": "method_auth_mode",
        },
    )
    catalog_object = read_model.catalog_object
    displayed = _display_access_methods(
        catalog_object, read_model.relationship_groups, read_model.object_map
    )
    original_endpoints = {
        (method["source_ref"], method["index"]): method["endpoint"] for method in displayed
    }
    source_details = {
        str(method["source_ref"]): (
            str(method["source_kind"]),
            str(method["source_label"]),
        )
        for method in displayed
    }
    source_details[f"{catalog_object.kind}:{catalog_object.id}"] = (
        catalog_object.kind,
        catalog_object.label,
    )
    for row in rows:
        source_kind, source_label = source_details.get(
            str(row["source_ref"]),
            ("?", str(row["source_ref"])),
        )
        row["source_kind"] = source_kind
        row["source_label"] = source_label
    return rows, original_endpoints


def _submitted_form_rows(
    form: Any,
    field_names: Mapping[str, str],
) -> list[dict[str, Any]]:
    values = {
        output_name: [str(value) for value in form.getlist(input_name)]
        for output_name, input_name in field_names.items()
    }
    count = max((len(items) for items in values.values()), default=0)
    return [
        {
            output_name: items[index] if index < len(items) else ""
            for output_name, items in values.items()
        }
        for index in range(count)
    ]


def _validated_address_rows(
    existing: Any,
    rows: list[Mapping[str, Any]],
    translator: Any,
) -> list[dict[str, Any]]:
    originals = _padded_mappings(existing, len(rows))
    validated: list[dict[str, Any]] = []
    for row_number, (original, row) in enumerate(
        zip(originals, rows, strict=True),
        start=1,
    ):
        ip_value = str(row.get("ip") or "").strip()
        interface = str(row.get("interface") or "").strip()
        scope = str(row.get("scope") or "").strip()
        if not ip_value and not interface and not scope:
            continue
        if not ip_value:
            raise ValueError(translator("validation.network_ip_required", row=row_number))
        try:
            ip_address(ip_value)
        except ValueError as exc:
            raise ValueError(translator("validation.network_ip_invalid", row=row_number)) from exc
        payload = dict(original)
        payload["ip"] = ip_value
        payload.pop("network", None)
        for key, value in {"interface": interface, "scope": scope}.items():
            if value:
                payload[key] = value
            else:
                payload.pop(key, None)
        validated.append(payload)
    return validated


def _validated_port_rows(
    existing: Any,
    rows: list[Mapping[str, Any]],
    translator: Any,
) -> list[dict[str, Any]]:
    originals = _padded_mappings(existing, len(rows))
    validated: list[dict[str, Any]] = []
    for row_number, (original, row) in enumerate(
        zip(originals, rows, strict=True),
        start=1,
    ):
        port_text = str(row.get("port") or "").strip()
        protocol = str(row.get("protocol") or "").strip()
        purpose = str(row.get("purpose") or "").strip()
        exposure = str(row.get("exposure") or "").strip()
        if not port_text and protocol in {"", "tcp"} and not purpose and not exposure:
            continue
        port = _validated_port(port_text, translator, row_number)
        payload = {
            **original,
            "port": port,
            "protocol": protocol or "tcp",
        }
        for key, value in {"purpose": purpose, "exposure": exposure}.items():
            if value:
                payload[key] = value
            else:
                payload.pop(key, None)
        validated.append(payload)
    return validated


def _apply_endpoint_rows(
    data: dict[str, Any],
    rows: list[Mapping[str, Any]],
    translator: Any,
) -> None:
    originals = _padded_mappings(data.get("endpoints"), len(rows))
    changed_urls: dict[str, str] = {}
    validated: list[dict[str, Any]] = []
    for row_number, (original, row) in enumerate(
        zip(originals, rows, strict=True),
        start=1,
    ):
        endpoint_type = str(row.get("type") or "").strip()
        url = str(row.get("url") or "").strip()
        port_text = str(row.get("port") or "").strip()
        if not endpoint_type and not url and not port_text:
            continue
        if not endpoint_type:
            raise ValueError(translator("validation.endpoint_type_required", row=row_number))
        if not _normalize_endpoint_type(endpoint_type):
            raise ValueError(
                translator(
                    "validation.endpoint_type_invalid",
                    row=row_number,
                    allowed=", ".join(ENDPOINT_TYPES),
                )
            )
        if not url:
            raise ValueError(translator("validation.endpoint_url_required", row=row_number))
        port = (
            _validated_port(
                port_text,
                translator,
                row_number,
                message_key="validation.endpoint_port_invalid",
            )
            if port_text
            else ""
        )
        payload = _endpoint_payload(original, endpoint_type, url, port)
        validated.append(payload)
        endpoint_id = original.get("id")
        if isinstance(endpoint_id, str) and payload != original:
            # Host-only aliases also change when just the separate port changes.
            changed_urls[endpoint_id] = endpoint_alias(normalize_endpoint(payload))
    data["endpoints"] = validated
    # Keep existing compatibility aliases in sync, without converting
    # standalone legacy access URLs into bindings.
    for method in _list_of_mappings(data.get("access_methods")):
        endpoint_id = method.get("endpoint_id")
        if isinstance(endpoint_id, str) and endpoint_id in changed_urls and "endpoint" in method:
            method["endpoint"] = changed_urls[endpoint_id]


def _validated_port(
    value: str,
    translator: Any,
    row_number: int,
    *,
    message_key: str = "validation.port_invalid",
) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise ValueError(translator(message_key, row=row_number)) from exc
    if not 1 <= port <= 65535:
        raise ValueError(translator(message_key, row=row_number))
    return port


def _split_label_values(raw_labels: str) -> list[str]:
    labels: list[str] = []
    seen: set[str] = set()
    for value in re.split(r"[,;\n]+", raw_labels):
        label = value.strip()
        if not label or label.casefold() in seen:
            continue
        seen.add(label.casefold())
        labels.append(label)
    return labels


def _decision_submitted_docs(
    source_types: list[str] | None,
    titles: list[str] | None,
    urls: list[str] | None,
    published_values: list[str] | None,
) -> list[dict[str, str]]:
    columns = [source_types or [], titles or [], urls or [], published_values or []]
    count = max((len(column) for column in columns), default=0)
    return [
        {
            "source_type": columns[0][index] if index < len(columns[0]) else "",
            "title": columns[1][index] if index < len(columns[1]) else "",
            "url": columns[2][index] if index < len(columns[2]) else "",
            "published_at": columns[3][index] if index < len(columns[3]) else "",
        }
        for index in range(count)
    ]


def _safe_decision_form_values(
    values: Mapping[str, str | None],
) -> dict[str, str]:
    return {key: str(redact_secret_values(value or "")) for key, value in values.items()}


def _safe_decision_form_docs(
    rows: list[Mapping[str, Any]],
) -> list[dict[str, str]]:
    safe_rows: list[dict[str, str]] = []
    for row in rows:
        url = str(row.get("url") or "")
        safe_rows.append(
            {
                "source_type": str(redact_secret_values(row.get("source_type") or "")),
                "title": str(redact_secret_values(row.get("title") or "")),
                "url": url if is_safe_external_http_url(url) else "",
                "published_at": str(redact_secret_values(row.get("published_at") or "")),
            }
        )
    return safe_rows


def _apply_decision_form_data(
    data: dict[str, Any],
    values: Mapping[str, str | None],
    docs_rows: list[Mapping[str, Any]],
    *,
    concealed_references: Mapping[str, list[str]] | None = None,
    preserve_legacy_docs: bool = False,
) -> None:
    data["schema_version"] = 1
    for field_name in ("decision_status", *DECISION_TEXT_FIELDS, *DECISION_TIMESTAMP_FIELDS):
        value = str(values.get(field_name) or "").strip()
        if value:
            data[field_name] = value
        else:
            data.pop(field_name, None)
    for field_name in (*DECISION_TEXT_LIST_FIELDS, *DECISION_REFERENCE_LIST_FIELDS):
        items = _split_form_lines(values.get(field_name))
        for reference in (concealed_references or {}).get(field_name, []):
            if reference not in items:
                items.append(reference)
        if items:
            data[field_name] = items
        else:
            data.pop(field_name, None)
    successor = str(values.get("superseded_by") or "").strip()
    concealed_successors = (concealed_references or {}).get("superseded_by", [])
    if concealed_successors:
        successor = concealed_successors[0]
    if successor:
        data["superseded_by"] = successor
    else:
        data.pop("superseded_by", None)
    docs: list[dict[str, str]] = []
    for row in docs_rows:
        source_type = str(row.get("source_type") or "").strip()
        title = str(row.get("title") or "").strip()
        url = str(row.get("url") or "").strip()
        published_at = str(row.get("published_at") or "").strip()
        if not any((source_type, title, url, published_at)):
            continue
        entry = {"source_type": source_type, "title": title, "url": url}
        if published_at:
            entry["published_at"] = published_at
        docs.append(entry)
    if docs:
        data["docs"] = docs
    elif not preserve_legacy_docs:
        data.pop("docs", None)


def _apply_hardware_fields(
    data: dict[str, Any],
    *,
    model: str | None,
    cpu_vendor: str | None,
    cpu_name: str | None,
    cpu_cores: str | None,
    memory: str | None,
    gpu: str | None,
    storage: str | None,
) -> None:
    existing_hardware = data.get("hardware")
    hardware = dict(existing_hardware if isinstance(existing_hardware, Mapping) else {})
    for key, value in {
        "model": model,
        "memory": memory,
        "gpu": gpu,
        "storage": storage,
    }.items():
        if value is None:
            continue
        clean_value = value.strip()
        if clean_value:
            hardware[key] = clean_value
        else:
            hardware.pop(key, None)
    cpu = dict(hardware.get("cpu") if isinstance(hardware.get("cpu"), Mapping) else {})
    for key, value in {
        "vendor": cpu_vendor,
        "name": cpu_name,
        "cores": cpu_cores,
    }.items():
        if value is None:
            continue
        clean_value = value.strip()
        if clean_value:
            cpu[key] = clean_value
        else:
            cpu.pop(key, None)
    if cpu:
        hardware["cpu"] = cpu
    else:
        hardware.pop("cpu", None)
    if hardware:
        data["hardware"] = hardware
    else:
        data.pop("hardware", None)


def _apply_service_information_fields(
    data: dict[str, Any],
    *,
    sources: str | None,
    running_version: str | None,
) -> None:
    service_information = dict(
        data.get("service_information")
        if isinstance(data.get("service_information"), Mapping)
        else {}
    )
    if sources is not None:
        source_values = _split_multivalue(sources)
        if source_values:
            service_information["sources"] = source_values
        else:
            service_information.pop("sources", None)
    if running_version is not None:
        service_information["running_version"] = running_version.strip()
    service_information = {key: value for key, value in service_information.items() if value}
    if service_information:
        data["service_information"] = service_information
    else:
        data.pop("service_information", None)


def _apply_device_fields(
    data: dict[str, Any],
    *,
    category: str | None,
    manufacturer: str | None,
    model: str | None,
) -> None:
    device = dict(data.get("device") if isinstance(data.get("device"), Mapping) else {})
    for key, value in {
        "category": category,
        "manufacturer": manufacturer,
        "model": model,
    }.items():
        if value is None:
            continue
        clean_value = value.strip()
        if clean_value:
            device[key] = clean_value
        else:
            device.pop(key, None)
    if device:
        data["device"] = device
    else:
        data.pop("device", None)


def _relationship_metadata_from_form(
    relation_type: str,
    *,
    source_interface: str,
    target_interface_or_port: str,
    link_kind: str,
    mode: str,
    primary: str | None,
    note: str,
) -> dict[str, object]:
    if relation_type not in {ATTACHMENT_RELATION_TYPE, "uplinks_to"}:
        return {}
    if primary is not None and primary not in {"1", "on", "true"}:
        raise ValueError("Invalid primary attachment value")
    metadata: dict[str, object] = {}
    for key, value in {
        "source_interface": source_interface,
        "target_interface_or_port": target_interface_or_port,
        "link_kind": link_kind,
        "note": note,
    }.items():
        if cleaned := value.strip():
            metadata[key] = cleaned
    if primary is not None:
        metadata["primary"] = True
    if relation_type == "uplinks_to" and (clean_mode := mode.strip()):
        metadata["mode"] = clean_mode
    return metadata


def _parse_object_form_data(value: str) -> dict[str, Any]:
    data = json.loads(value or "{}")
    if not isinstance(data, dict):
        raise ValueError("Object data must be a JSON object.")
    return data


def _editable_data_copy(data: Mapping[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(data))


def _submitted_gatus_document(
    stored: Any,
    *,
    submitted: bool,
    source: str,
    group: str,
    endpoint: str,
) -> Any | None:
    """Decide the Gatus identity one monitoring save should store.

    The whole monitoring document is rewritten on every save, so a form that
    did not carry the Gatus fields would silently destroy the identity. The
    hidden ``monitoring_gatus_submitted`` marker makes the difference explicit:

    - the marker is absent — this save did not offer the Gatus section at all,
      so the stored identity is carried through byte-for-byte;
    - the marker is present with a source or an endpoint — the submitted
      identity replaces the stored one;
    - the marker is present and every field is blank — the operator cleared the
      identity on purpose, so it is removed.

    A partially filled submission is passed through unchanged, so schema
    validation rejects it with an exact field path instead of this form
    guessing a completion.
    """

    if not submitted:
        existing = stored.get("gatus") if isinstance(stored, Mapping) else None
        return existing if existing is not None else None
    values = {
        "source": source.strip(),
        "group": group.strip(),
        "endpoint": endpoint.strip(),
    }
    if not values["source"] and not values["endpoint"] and not values["group"]:
        return None
    return values


def _endpoint_payload(
    endpoint: Mapping[str, Any],
    endpoint_type: object,
    url: object,
    port_value: object,
) -> dict[str, Any]:
    payload = dict(endpoint)
    normalized_type = _normalize_endpoint_type(endpoint_type)
    if not normalized_type:
        allowed = ", ".join(ENDPOINT_TYPES)
        raise ValueError(f"endpoint type must be one of: {allowed}")
    port = int(port_value) if str(port_value).strip() else None
    old_url = endpoint.get("url")
    submitted_url = str(url).strip()
    previous_address = str(old_url or endpoint.get("host") or "").strip()
    type_changed = _endpoint_form_type(endpoint) != normalized_type
    # Keep independent protocol and path on type/port edits or bare host
    # renames. A new address with a new type needs fresh protocol defaults.
    if (
        previous_address
        and "://" not in previous_address
        and (submitted_url == previous_address or (not type_changed and "/" not in submitted_url))
    ):
        if type_changed:
            payload["type"] = normalized_type
        if submitted_url != previous_address:
            if old_url:
                payload["url"] = submitted_url
            if "host" in payload:
                payload["host"] = submitted_url
        if port is None:
            payload.pop("port", None)
        else:
            payload["port"] = port
        normalize_endpoint(payload)
        return payload
    payload["type"] = normalized_type
    payload["url"] = submitted_url
    if old_url and old_url != payload["url"] and port is not None and port == endpoint.get("port"):
        # The form also submits an unchanged port derived from the previous
        # URL. Retain a separate override, but recompute an inherited port.
        old_address = normalize_endpoint(
            {"url": old_url, "type": endpoint.get("type"), "protocol": endpoint.get("protocol")}
        )
        if port == old_address.get("port"):
            port = None
    address = normalize_endpoint({"type": normalized_type, "url": payload["url"], "port": port})
    # Keep sparse UI rows sparse, but refresh all parts on normalized rows.
    structured = "host" in endpoint or "path" in endpoint
    if structured or "protocol" in endpoint:
        payload["protocol"] = address["protocol"]
    if structured:
        if "host" in address:
            payload["host"] = address["host"]
        if "path" in address:
            payload["path"] = address["path"]
        else:
            payload.pop("path", None)
    if (structured or str(port_value).strip()) and address.get("port") is not None:
        payload["port"] = address["port"]
    else:
        payload.pop("port", None)
    return payload
