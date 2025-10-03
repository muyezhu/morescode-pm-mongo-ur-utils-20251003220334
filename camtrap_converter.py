"""Utilities for converting MongoDB exports into Camtrap DP tables."""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable, Mapping, MutableMapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

CAMTRAP_SCHEMA_FILES: Dict[str, str] = {
    "deployments": "camtrap_standards/definitions/deployments-table-schema.json",
    "media": "camtrap_standards/definitions/media-table-schema.json",
    "observations": "camtrap_standards/definitions/observations-table-schema.json",
}

DEFAULT_DEPLOYMENT_ID = "deployment_not_specified"


def load_mongo_export(path: Path) -> List[Dict[str, Any]]:
    """Load a MongoDB export file into a list of document dictionaries."""

    text = path.read_text().strip()
    if not text:
        return []

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        documents: List[Dict[str, Any]] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            documents.append(json.loads(line))
        return documents

    if isinstance(data, list):
        return [doc for doc in data if isinstance(doc, dict)]

    if isinstance(data, dict):
        if all(isinstance(value, dict) for value in data.values()):
            return list(data.values())
        return [data]

    raise TypeError(f"Unsupported JSON structure in {path}")


def load_schema_fields(resource: str) -> List[str]:
    """Return field names for a Camtrap DP resource based on its schema."""

    schema_path = Path(CAMTRAP_SCHEMA_FILES[resource])
    schema = json.loads(schema_path.read_text())
    return [field["name"] for field in schema.get("fields", [])]


def normalise_identifier(value: Any) -> Optional[str]:
    """Normalise MongoDB identifiers and return them as plain strings."""

    if value is None:
        return None
    if isinstance(value, Mapping) and "$oid" in value:
        return str(value["$oid"])
    return str(value)


def to_iso8601(value: Any) -> str:
    """Convert a MongoDB timestamp to an ISO 8601 string."""

    if value in (None, ""):
        return ""

    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)):
        dt = datetime.fromtimestamp(value, tz=timezone.utc)
    elif isinstance(value, str):
        raw_value = value.strip()
        if not raw_value:
            return ""
        cleaned = raw_value.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(cleaned)
        except ValueError:
            alt = raw_value.replace(" ", "T")
            try:
                dt = datetime.fromisoformat(alt)
            except ValueError:
                return raw_value
    else:
        return ""

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def format_bool(value: Any) -> str:
    """Return a boolean value as a lowercase string suitable for CSV output."""

    if isinstance(value, bool):
        return "true" if value else "false"
    if value in (None, ""):
        return ""
    return "true" if str(value).lower() == "true" else "false"


def join_values(values: Optional[Iterable[Any]]) -> str:
    """Join an iterable of values using the Camtrap DP pipe delimiter."""

    if not values:
        return ""
    return " | ".join(str(item) for item in values if str(item).strip())


def convert_deployments(
    deployment_documents: Sequence[Mapping[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """Convert deployment location documents to Camtrap DP deployments."""

    fields = load_schema_fields("deployments")
    rows: List[Dict[str, Any]] = []
    lookup: Dict[str, str] = {}

    for document in deployment_documents:
        deployment_id = normalise_identifier(
            document.get("deploymentID")
        ) or document.get("locationName") or normalise_identifier(document.get("_id"))

        if deployment_id is None:
            deployment_id = DEFAULT_DEPLOYMENT_ID

        lookup_keys = {
            normalise_identifier(document.get("_id")),
            document.get("locationName"),
            deployment_id,
        }
        for key in lookup_keys:
            if key:
                lookup[str(key)] = deployment_id

        coordinates = document.get("location", {}).get("coordinates") if isinstance(document.get("location"), Mapping) else None
        longitude: Optional[float] = None
        latitude: Optional[float] = None
        if isinstance(coordinates, Sequence) and len(coordinates) >= 2:
            longitude = coordinates[0]
            latitude = coordinates[1]

        groups: List[str] = []
        if document.get("zone"):
            groups.append(f"zone:{document['zone']}")
        if document.get("projectArea"):
            groups.append(f"projectArea:{document['projectArea']}")

        row: Dict[str, Any] = {field: "" for field in fields}
        row.update(
            {
                "deploymentID": deployment_id,
                "locationID": normalise_identifier(document.get("_id")) or "",
                "locationName": document.get("locationName", ""),
                "latitude": latitude if latitude is not None else "",
                "longitude": longitude if longitude is not None else "",
                "deploymentStart": "",
                "deploymentEnd": "",
                "deploymentGroups": join_values(groups),
                "deploymentTags": join_values(document.get("tags")),
                "deploymentComments": document.get("notes", ""),
            }
        )
        rows.append(row)

    if not rows:
        lookup[DEFAULT_DEPLOYMENT_ID] = DEFAULT_DEPLOYMENT_ID

    return rows, lookup


def resolve_deployment_id(
    media_document: Mapping[str, Any],
    deployment_lookup: Mapping[str, str],
) -> str:
    """Resolve the deployment identifier for a media document."""

    candidate_keys = [
        media_document.get("deploymentID"),
        media_document.get("deploymentId"),
        media_document.get("deployment"),
        media_document.get("deploymentLocation"),
        media_document.get("deploymentLocationId"),
        media_document.get("deploymentLocationID"),
        media_document.get("locationId"),
        media_document.get("locationID"),
        media_document.get("locationName"),
    ]

    for candidate in candidate_keys:
        normalised = normalise_identifier(candidate)
        if normalised and normalised in deployment_lookup:
            return deployment_lookup[normalised]

    return deployment_lookup.get(DEFAULT_DEPLOYMENT_ID, DEFAULT_DEPLOYMENT_ID)


def convert_media(
    media_documents: Sequence[Mapping[str, Any]],
    deployment_lookup: Mapping[str, str],
) -> Tuple[List[Dict[str, Any]], Dict[str, str], bool]:
    """Convert media documents to Camtrap DP media rows."""

    fields = load_schema_fields("media")
    rows: List[Dict[str, Any]] = []
    media_to_deployment: Dict[str, str] = {}
    used_default_deployment = False

    for document in media_documents:
        media_id = document.get("mediaID") or document.get("mediaId")
        if not media_id:
            continue

        deployment_id = resolve_deployment_id(document, deployment_lookup)
        if deployment_id == DEFAULT_DEPLOYMENT_ID:
            used_default_deployment = True

        timestamp = (
            document.get("timestamp")
            or document.get("exifData", {}).get("DateTimeOriginal")
            or document.get("createdAt")
        )

        if isinstance(document.get("mediaComments"), list):
            comments = "; ".join(
                str(item.get("text", "")) if isinstance(item, Mapping) else str(item)
                for item in document["mediaComments"]
                if item
            )
        else:
            comments = document.get("mediaComments", "")

        file_path = document.get("publicURL") or document.get("filePath") or ""
        exif = document.get("exifData")
        exif_serialised = json.dumps(exif, ensure_ascii=False) if isinstance(exif, Mapping) else (exif or "")

        row: Dict[str, Any] = {field: "" for field in fields}
        row.update(
            {
                "mediaID": media_id,
                "deploymentID": deployment_id,
                "captureMethod": document.get("captureMethod", ""),
                "timestamp": to_iso8601(timestamp),
                "filePath": file_path,
                "filePublic": format_bool(document.get("filePublic")),
                "fileName": document.get("fileName", ""),
                "fileMediatype": document.get("fileMediatype", ""),
                "exifData": exif_serialised,
                "favorite": format_bool(document.get("favorite")),
                "mediaComments": comments,
            }
        )
        rows.append(row)
        media_to_deployment[str(media_id)] = deployment_id

    return rows, media_to_deployment, used_default_deployment


def convert_observations(
    observation_documents: Sequence[Mapping[str, Any]],
    media_to_deployment: Mapping[str, str],
) -> List[Dict[str, Any]]:
    """Convert observation documents to Camtrap DP observation rows."""

    fields = load_schema_fields("observations")
    rows: List[Dict[str, Any]] = []

    for document in observation_documents:
        observation_id = normalise_identifier(document.get("_id"))
        if not observation_id:
            continue

        media_id = document.get("mediaID") or document.get("mediaId")
        deployment_id = media_to_deployment.get(str(media_id), "")

        row: Dict[str, Any] = {field: "" for field in fields}
        row.update(
            {
                "observationID": observation_id,
                "deploymentID": deployment_id,
                "mediaID": media_id or "",
                "eventID": "",
                "eventStart": to_iso8601(document.get("eventStart")),
                "eventEnd": to_iso8601(document.get("eventEnd")),
                "observationLevel": document.get("observationLevel", ""),
                "observationType": document.get("observationType", ""),
                "scientificName": document.get("scientificName", ""),
                "count": document.get("count", ""),
                "classifiedBy": normalise_identifier(document.get("creator")) or "",
                "classificationTimestamp": to_iso8601(document.get("updatedAt")),
            }
        )
        rows.append(row)

    return rows


def ensure_default_deployment(
    deployment_rows: MutableMapping[str, Dict[str, Any]],
    used_default_deployment: bool,
) -> None:
    """Add a placeholder deployment when records refer to the default ID."""

    if not used_default_deployment:
        return

    if DEFAULT_DEPLOYMENT_ID not in deployment_rows:
        deployment_rows[DEFAULT_DEPLOYMENT_ID] = {
            "deploymentID": DEFAULT_DEPLOYMENT_ID,
            "locationID": "",
            "locationName": "",
            "latitude": "",
            "longitude": "",
            "deploymentStart": "",
            "deploymentEnd": "",
            "deploymentGroups": "",
            "deploymentTags": "",
            "deploymentComments": "",
        }


def merge_deployment_rows(
    deployments: Sequence[Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """Index deployment rows by their identifier for easier updates."""

    indexed: Dict[str, Dict[str, Any]] = {}
    for row in deployments:
        deployment_id = row.get("deploymentID")
        if deployment_id:
            indexed[str(deployment_id)] = row
    return indexed


def write_camtrap_csv(path: Path, rows: Sequence[Mapping[str, Any]], fields: Sequence[str]) -> None:
    """Write Camtrap DP rows to disk as CSV."""

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})


def convert_exports_to_camtrap(
    export_dir: Path,
    output_dir: Path,
) -> Dict[str, List[Dict[str, Any]]]:
    """Convert MongoDB export files to Camtrap DP tables and write CSV files."""

    deployments_path = export_dir / "samples_deploymentlocations.json"
    media_path = export_dir / "samples_cameratrapmedias.json"
    observations_path = export_dir / "samples_observations.json"

    deployment_docs = load_mongo_export(deployments_path)
    media_docs = load_mongo_export(media_path)
    observation_docs = load_mongo_export(observations_path)

    deployment_rows, deployment_lookup = convert_deployments(deployment_docs)
    media_rows, media_to_deployment, used_default = convert_media(media_docs, deployment_lookup)
    observation_rows = convert_observations(observation_docs, media_to_deployment)

    deployments_index = merge_deployment_rows(deployment_rows)
    ensure_default_deployment(deployments_index, used_default)
    deployment_rows = list(deployments_index.values())

    resources = {
        "deployments": deployment_rows,
        "media": media_rows,
        "observations": observation_rows,
    }

    for resource, rows in resources.items():
        fields = load_schema_fields(resource)
        write_camtrap_csv(output_dir / f"{resource}.csv", rows, fields)

    return resources


__all__ = [
    "convert_deployments",
    "convert_media",
    "convert_observations",
    "convert_exports_to_camtrap",
    "load_mongo_export",
]
