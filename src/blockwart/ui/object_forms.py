"""Validation and normalization for object edit forms."""

import json
import re
from collections.abc import Iterator, Mapping
from ipaddress import ip_address
from typing import Annotated, Any

from fastapi import Form
from pydantic import ValidationError

from blockwart.domain.interfaces import (
    CANONICAL_EXPOSURES,
    InterfaceContractError,
    endpoint_alias,
    endpoint_url_fingerprint,
    normalize_endpoint,
)
from blockwart.domain.network_routes import MAX_LINK_ENTRIES, Membership, Route
from blockwart.domain.object_schema import BUILTIN_SCHEMAS
from blockwart.domain.ui_schema import UiTypeSchema, schema_field_payload
from blockwart.ui.form_errors import LocalizedFormError
from blockwart.ui.forms import ParsedForm
from blockwart.ui.object_fields import (
    ATTACHMENT_RELATION_TYPE,
    PATH_RELATIONS,
    _display_access_methods,
    _endpoint_form_type,
    _endpoint_type_options,
    _list_of_mappings,
    _normalize_endpoint_type,
    _padded_mappings,
    _split_form_lines,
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


def _bind_row_choices(
    form: Any,
    rows: list[dict[str, Any]],
    control: str,
    field: str,
    translator: Any,
) -> None:
    """Old forms may omit a column; a partial column cannot safely identify its rows."""
    if control not in form:
        return
    choices = form.getlist(control)
    if len(choices) != len(rows):
        raise LocalizedFormError(translator("validation.row_choices_invalid"))
    for row, choice in zip(rows, choices, strict=True):
        row[field] = str(choice)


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
            raise LocalizedFormError(
                translator("validation.network_ip_required", row=row_number)
            )
        try:
            address = ip_address(ip_value)
        except ValueError as exc:
            raise LocalizedFormError(
                translator("validation.network_ip_invalid", row=row_number)
            ) from exc
        payload = dict(original)
        payload["ip"] = ip_value
        if ip_value != original.get("ip"):
            payload.pop("network", None)
            if "family" in original:
                payload["family"] = f"ipv{address.version}"
        # Older rows display network as a fallback; a separate scope is not a subnet.
        if not original.get("scope") and "network" in original:
            if scope == original["network"]:
                scope = ""
            else:
                payload.pop("network", None)
        for key, value in {"interface": interface, "scope": scope}.items():
            if value == original.get(key):
                continue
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
    validated: list[dict[str, Any]] = []
    for row_number, (original, row) in enumerate(
        zip(originals, rows, strict=True),
        start=1,
    ):
        endpoint_type = str(row.get("type") or "").strip()
        url = str(row.get("url") or "").strip()
        port_text = str(row.get("port") or "").strip()
        exposure = row.get("exposure")
        if exposure and exposure not in CANONICAL_EXPOSURES:
            raise LocalizedFormError(
                translator("validation.endpoint_exposure_invalid", row=row_number)
            )
        if not endpoint_type and not url and not port_text and not exposure:
            validated.append({})  # Keep row positions until bindings have been reconciled.
            continue
        if not endpoint_type:
            raise LocalizedFormError(
                translator("validation.endpoint_type_required", row=row_number)
            )
        options = _endpoint_type_options(original)
        if not _normalize_endpoint_type(endpoint_type, options):
            raise LocalizedFormError(
                translator(
                    "validation.endpoint_type_invalid",
                    row=row_number,
                    allowed=", ".join(options),
                )
            )
        if not url:
            raise LocalizedFormError(
                translator("validation.endpoint_url_required", row=row_number)
            )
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
        validated.append(_endpoint_payload(original, endpoint_type, url, port))
    _preserve_endpoint_bindings(originals, validated, _list_of_mappings(data.get("access_methods")))
    # An exposure-only change must not rewrite a bound method's compatibility URL.
    for payload, row in zip(validated, rows, strict=True):
        if payload and "exposure" in row:
            if row["exposure"]:
                payload["exposure"] = row["exposure"]
            else:
                payload.pop("exposure", None)
    data["endpoints"] = [endpoint for endpoint in validated if endpoint]


def _declared_endpoint_rows(
    rows: list[dict[str, Any]],
) -> Iterator[tuple[int, dict[str, Any]]]:
    # As in normalize_interface_data, only the first declaration of a URL
    # consumes an ID. Keep the form index even across duplicates and blanks.
    seen_urls: set[str] = set()
    for index, row in enumerate(rows):
        if not row:
            continue
        url = endpoint_url_fingerprint(row)
        if url:
            if url in seen_urls:
                continue
            seen_urls.add(url)
        yield index, row


def _preserve_endpoint_bindings(
    originals: list[dict[str, Any]],
    edited: list[dict[str, Any]],
    methods: list[Mapping[str, Any]],
) -> None:
    bound_ids = {m["endpoint_id"] for m in methods if m.get("endpoint_id")}
    if not bound_ids:
        return

    # Resolve generated IDs in the original order, before a type/address
    # change or a cleared row can shift another endpoint's collision suffix.
    used_ids: set[str] = set()
    bindings: dict[int, str] = {}
    for index, original in _declared_endpoint_rows(originals):
        endpoint_id = normalize_endpoint(original, used_ids=used_ids)["id"]
        used_ids.add(endpoint_id)
        if endpoint_id in bound_ids:
            bindings[index] = endpoint_id

    reserved = bound_ids | {row["id"] for row in edited if row.get("id")}
    used_ids.clear()
    changed_urls: dict[str, str] = {}
    for index, payload in _declared_endpoint_rows(edited):
        endpoint = normalize_endpoint(payload, used_ids=used_ids)
        endpoint_id = bindings.get(index)
        if endpoint_id:
            if payload != originals[index]:
                changed_urls[endpoint_id] = endpoint_alias(endpoint)
            # Materialize only IDs that would otherwise change.
            if endpoint["id"] != endpoint_id:
                payload["id"] = endpoint_id
        elif not payload.get("id") and endpoint["id"] in reserved:
            # An earlier row must not claim a later (or removed) binding.
            payload["id"] = normalize_endpoint(payload, used_ids=used_ids | reserved)["id"]
        effective_id = payload.get("id") or endpoint["id"]
        # URL deduplication can expose a previously hidden explicit ID.
        # It must not inherit another row's binding, even if that row disappeared.
        if effective_id in bound_ids and effective_id != endpoint_id:
            raise InterfaceContractError(
                f"Endpoint row {index + 1}: This ID is bound to another endpoint."
            )
        used_ids.add(effective_id)

    # Never promote standalone access URLs or add absent compatibility aliases.
    for method in methods:
        endpoint_id = method.get("endpoint_id")
        if endpoint_id in changed_urls and "endpoint" in method:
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
        raise LocalizedFormError(
            translator(message_key, row=row_number)
        ) from exc
    if not 1 <= port <= 65535:
        raise LocalizedFormError(
            translator(message_key, row=row_number)
        )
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


def retain_omitted_references(
    kind: str,
    data: Mapping[str, Any],
    values: dict[str, str | None],
    submitted_controls: frozenset[str],
) -> None:
    """Bind missing controls to visible links only; posted blanks still mean clear."""
    for field in BUILTIN_SCHEMAS[kind].fields:
        if field.field_type != "reference":
            continue
        key = field.path.removesuffix("[]")
        if key in values and data.get(key) is not None and key not in submitted_controls:
            raw = data[key]
            values[key] = "\n".join(raw) if field.path.endswith("[]") else raw


def _apply_hardware_fields(
    data: dict[str, Any],
    *,
    model: str | None = None,
    cpu_vendor: str | None = None,
    cpu_name: str | None = None,
    cpu_cores: str | None = None,
    memory: str | None = None,
    gpu: str | None = None,
    storage: str | None = None,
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
    elif isinstance(hardware.get("cpu"), Mapping):
        hardware.pop("cpu")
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
        source_values = _split_form_lines(sources)
        if source_values:
            service_information["sources"] = source_values
        else:
            service_information.pop("sources", None)
    if running_version is not None:
        if version := running_version.strip():
            service_information["running_version"] = version
        else:
            service_information.pop("running_version", None)
    if service_information:
        data["service_information"] = service_information
    else:
        data.pop("service_information", None)


class DeviceForm:
    """Apply only submitted controls supported by the selected device schema."""

    def __init__(
        self,
        form: ParsedForm,
        device_category: Annotated[str | None, Form()] = None,
        device_manufacturer: Annotated[str | None, Form()] = None,
        device_model: Annotated[str | None, Form()] = None,
    ) -> None:
        values = {
            "category": device_category,
            "manufacturer": device_manufacturer,
            "model": device_model,
        }
        self.values = {
            key: value or "" for key, value in values.items() if f"device_{key}" in form
        }
        self.submitted = bool(self.values)

    def apply(self, data: dict[str, Any], schema: UiTypeSchema) -> None:
        allowed = {field["key"] for field in schema_field_payload(schema)}
        _apply_device_fields(
            data,
            **{key: value for key, value in self.values.items() if f"device_{key}" in allowed},
        )

    def draft_rows(self) -> dict[str, list[dict[str, str]]]:
        return {"device_fields": [self.values]}


def _apply_device_fields(
    data: dict[str, Any],
    *,
    category: str | None = None,
    manufacturer: str | None = None,
    model: str | None = None,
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


def path_field_errors(relation: str, draft: str) -> list[tuple[int, str]]:
    """Locate rejected fields in a redacted draft, without echoing validator inputs."""
    if relation not in PATH_RELATIONS or not draft:
        return []
    entries = json.loads(draft)
    if not isinstance(entries, list) or len(entries) > MAX_LINK_ENTRIES:
        return []
    model = Route if relation == "routes_via" else Membership
    fields = []
    for index, entry in enumerate(entries):
        try:
            model.model_validate(entry)
        except ValidationError as exc:
            for error in exc.errors(include_input=False, include_url=False):
                location = error["loc"]
                if location and location[0] in model.model_fields:
                    fields.append((index, location[0]))
    return fields


def _relationship_metadata_from_form(
    relation_type: str,
    *,
    source_interface: str,
    target_interface_or_port: str,
    link_kind: str,
    mode: str,
    primary: str | None,
    note: str,
    entries_json: str = "",
) -> dict[str, object]:
    if relation_type in PATH_RELATIONS:
        return {PATH_RELATIONS[relation_type]: json.loads(entries_json)}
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
    options = _endpoint_type_options(endpoint)
    normalized_type = _normalize_endpoint_type(endpoint_type, options)
    if not normalized_type:
        allowed = ", ".join(options)
        raise ValueError(f"endpoint type must be one of: {allowed}")
    port = int(port_value) if str(port_value).strip() else None
    old_url = endpoint.get("url")
    submitted_url = str(url).strip()
    previous_address = str(old_url or endpoint.get("host") or "").strip()
    type_changed = _endpoint_form_type(endpoint) != normalized_type
    if not type_changed and submitted_url == previous_address and port == endpoint.get("port"):
        # An unedited URL must not overwrite independently stored parts with URL defaults.
        normalize_endpoint(payload)
        return payload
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
    if (
        previous_address
        and previous_address != submitted_url
        and port is not None
        and port == endpoint.get("port")
    ):
        # The form also submits an unchanged port derived from the previous
        # URL or host. Retain a separate override, but recompute an inherited port.
        old_address = normalize_endpoint(
            {key: value for key, value in endpoint.items() if key != "port"}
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
