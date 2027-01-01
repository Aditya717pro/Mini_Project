import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, Dataset, DatasetVersion
from app.models.enums import UserRole
from tests.test_synthmed_repository_exchange import (
    GENERATED_CSV,
    REPOSITORY_CSV,
    add_generated_dataset,
    prepare_and_run_etl,
    registration_payload,
    repository_metadata,
)
from tests.test_workflows import create_user, login

MARKER = b"Female"


def _create_two_users(db: Session, client: TestClient):
    owner = create_user(db, f"vis.owner.{uuid4().hex[:6]}@example.org", UserRole.CONTRIBUTOR)
    other = create_user(db, f"vis.other.{uuid4().hex[:6]}@example.org", UserRole.RESEARCHER)
    admin = create_user(db, f"vis.admin.{uuid4().hex[:6]}@example.org", UserRole.ADMINISTRATOR)
    return owner, other, admin, login(client, owner.email), login(client, other.email), login(client, admin.email)


def _approved_dataset(
    client: TestClient,
    db: Session,
    owner_headers: dict[str, str],
    admin_headers: dict[str, str],
    *,
    visibility: str | None = None,
    form_visibility: str | None = None,
    title: str | None = None,
) -> tuple[str, str, dict]:
    metadata = repository_metadata(title or f"Visibility cohort {uuid4().hex[:8]}")
    if visibility is not None:
        metadata["visibility"] = visibility
    data = {"metadata": json.dumps(metadata)}
    if form_visibility is not None:
        data["visibility"] = form_visibility
    upload = client.post(
        "/api/v1/datasets/",
        headers=owner_headers,
        files={"file": ("visibility_cohort.csv", REPOSITORY_CSV, "text/csv")},
        data=data,
    )
    assert upload.status_code == 201, upload.text
    body = upload.json()
    dataset_id = body["dataset"]["id"]
    job_id = body.get("jobId")
    if job_id:
        prepare_and_run_etl(client, owner_headers, job_id)
    approval = client.post(
        f"/api/v1/datasets/{dataset_id}/approve",
        headers=admin_headers,
        json={"reason": "Synthetic test dataset reviewed."},
    )
    assert approval.status_code == 200, approval.text
    version = db.scalar(select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id))
    assert version is not None
    return dataset_id, version.id, body["dataset"]


def test_visibility_defaults_to_private_and_form_overrides_metadata(
    client: TestClient, db_session: Session
) -> None:
    owner, other, admin, owner_headers, other_headers, admin_headers = _create_two_users(db_session, client)

    default_id, _, default_summary = _approved_dataset(client, db_session, owner_headers, admin_headers)
    assert default_summary["visibility"] == "private"
    assert default_summary["isPublic"] is False
    assert db_session.get(Dataset, default_id).visibility.value == "private"

    public_id, _, public_summary = _approved_dataset(
        client, db_session, owner_headers, admin_headers, form_visibility="public", visibility="private"
    )
    assert public_summary["visibility"] == "public"
    assert public_summary["isPublic"] is True
    assert db_session.get(Dataset, public_id).is_public is True

    invalid = client.post(
        "/api/v1/datasets/",
        headers=owner_headers,
        files={"file": ("visibility_cohort.csv", REPOSITORY_CSV, "text/csv")},
        data={"metadata": json.dumps(repository_metadata("Invalid visibility")), "visibility": "secret"},
    )
    assert invalid.status_code == 422
    assert "Visibility must be 'public' or 'private'" in invalid.text

    conflict = client.patch(
        f"/api/v1/datasets/{default_id}/visibility",
        headers=owner_headers,
        json={"visibility": "public", "isPublic": False},
    )
    assert conflict.status_code == 422

    listed = client.get("/api/v1/datasets", headers=other_headers)
    assert listed.status_code == 200
    ids = {item["id"] for item in listed.json()}
    assert public_id in ids
    assert default_id not in ids


def test_public_dataset_is_accessible_to_other_users(client: TestClient, db_session: Session) -> None:
    owner, other, admin, owner_headers, other_headers, admin_headers = _create_two_users(db_session, client)
    dataset_id, version_id, summary = _approved_dataset(
        client, db_session, owner_headers, admin_headers, visibility="public", title="Public cohort"
    )
    assert summary["visibility"] == "public"
    assert summary["isPublic"] is True

    for suffix in ("", "/preview", "/download", f"/versions/{version_id}/download"):
        response = client.get(f"/api/v1/datasets/{dataset_id}{suffix}", headers=other_headers)
        assert response.status_code == 200, response.text

    assert b"Female" in client.get(f"/api/v1/datasets/{dataset_id}/download", headers=other_headers).content
    profile = client.get(f"/api/v1/users/{owner.public_user_id}/datasets", headers=other_headers)
    assert profile.status_code == 200, profile.text
    assert dataset_id in {item["id"] for item in profile.json()["items"]}

    source = client.post(f"/api/v1/synthmed/sources/from-repository/{dataset_id}", headers=other_headers)
    assert source.status_code == 201, source.text


def test_private_dataset_is_invisible_and_blocked_for_other_users(
    client: TestClient, db_session: Session
) -> None:
    owner, other, admin, owner_headers, other_headers, admin_headers = _create_two_users(db_session, client)
    dataset_id, version_id, summary = _approved_dataset(
        client, db_session, owner_headers, admin_headers, title="Secret private cohort"
    )
    assert summary["visibility"] == "private"
    assert summary["isPublic"] is False

    listed = client.get("/api/v1/datasets", headers=other_headers)
    assert listed.status_code == 200
    assert dataset_id not in {item["id"] for item in listed.json()}

    searched = client.get("/api/v1/datasets?search=Secret%20private%20cohort", headers=other_headers)
    assert searched.status_code == 200
    assert searched.json() == []

    mine = client.get("/api/v1/datasets?mine=true", headers=other_headers)
    assert mine.status_code == 200
    assert dataset_id not in {item["id"] for item in mine.json()}

    profile = client.get(f"/api/v1/users/{owner.public_user_id}/datasets", headers=other_headers)
    assert profile.status_code == 200
    assert dataset_id not in {item["id"] for item in profile.json()["items"]}

    for suffix in (
        "",
        "/preview",
        "/download",
        f"/versions/{version_id}/download",
        "/versions",
        "/lineage",
    ):
        response = client.get(f"/api/v1/datasets/{dataset_id}{suffix}", headers=other_headers)
        assert response.status_code == 403, response.text
        assert MARKER not in response.content

    access = client.post(
        f"/api/v1/datasets/{dataset_id}/access-requests",
        headers=other_headers,
        json={"projectTitle": "Bypass attempt", "purpose": "Attempt to access a private dataset."},
    )
    assert access.status_code == 403, access.text
    assert "This dataset is private" in access.text

    assert client.get("/api/v1/access-requests", headers=other_headers).json() == []
    source = client.post(f"/api/v1/synthmed/sources/from-repository/{dataset_id}", headers=other_headers)
    assert source.status_code == 403, source.text

    for suffix in ("", "/preview", "/download", f"/versions/{version_id}/download"):
        response = client.get(f"/api/v1/datasets/{dataset_id}{suffix}", headers=owner_headers)
        assert response.status_code == 200, response.text
    assert b"Female" in client.get(f"/api/v1/datasets/{dataset_id}/download", headers=owner_headers).content


def test_private_dataset_cannot_be_reached_via_direct_or_storage_paths(
    client: TestClient, db_session: Session
) -> None:
    owner, other, admin, owner_headers, other_headers, admin_headers = _create_two_users(db_session, client)
    dataset_id, version_id, _ = _approved_dataset(client, db_session, owner_headers, admin_headers)
    version = db_session.get(DatasetVersion, version_id)
    assert version is not None
    stored = version.processed_file_path or version.raw_file_path
    assert stored

    blocked_paths = [
        f"/api/v1/datasets/{dataset_id}",
        f"/api/v1/datasets/{dataset_id}/download",
        f"/api/v1/datasets/{dataset_id}/versions/{version_id}/download",
        f"/storage/{stored}",
        f"/api/v1/storage/{stored}",
        f"/uploads/{stored}",
        f"/api/v1/datasets/{uuid4().hex}",
    ]
    for path in blocked_paths:
        response = client.get(path, headers=other_headers)
        assert response.status_code in (403, 404), (path, response.status_code)
        assert MARKER not in response.content

    owner_detail = client.get(f"/api/v1/datasets/{dataset_id}", headers=owner_headers)
    assert owner_detail.status_code == 200
    assert stored not in owner_detail.text


def test_visibility_toggle_is_owner_only_and_effective_immediately(
    client: TestClient, db_session: Session
) -> None:
    owner, other, admin, owner_headers, other_headers, admin_headers = _create_two_users(db_session, client)
    dataset_id, version_id, _ = _approved_dataset(client, db_session, owner_headers, admin_headers)
    url = f"/api/v1/datasets/{dataset_id}/visibility"

    assert client.patch(url, headers=other_headers, json={"visibility": "public"}).status_code == 403
    assert client.patch(url, headers=admin_headers, json={"visibility": "public"}).status_code == 403
    assert db_session.get(Dataset, dataset_id).visibility.value == "private"

    made_public = client.patch(url, headers=owner_headers, json={"visibility": "public"})
    assert made_public.status_code == 200, made_public.text
    assert made_public.json()["visibility"] == "public"
    assert made_public.json()["isPublic"] is True
    row = db_session.get(Dataset, dataset_id)
    assert row is not None and row.visibility.value == "public" and row.is_public is True
    assert client.get(f"/api/v1/datasets/{dataset_id}/download", headers=other_headers).status_code == 200

    made_private = client.patch(url, headers=owner_headers, json={"visibility": "private"})
    assert made_private.status_code == 200, made_private.text
    assert made_private.json()["visibility"] == "private"
    assert made_private.json()["isPublic"] is False
    row = db_session.get(Dataset, dataset_id)
    assert row is not None and row.visibility.value == "private" and row.is_public is False
    for suffix in ("", "/preview", "/download", f"/versions/{version_id}/download"):
        response = client.get(f"/api/v1/datasets/{dataset_id}{suffix}", headers=other_headers)
        assert response.status_code == 403, response.text
        assert MARKER not in response.content
    assert dataset_id not in {
        item["id"] for item in client.get("/api/v1/datasets", headers=other_headers).json()
    }

    audits = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "dataset.visibility_changed", AuditLog.resource_id == dataset_id)
    ).all()
    assert [entry.details_json["visibility"] for entry in audits] == ["public", "private"]


def test_non_owner_cannot_edit_or_delete_public_dataset(client: TestClient, db_session: Session) -> None:
    owner, other, admin, owner_headers, other_headers, admin_headers = _create_two_users(db_session, client)
    dataset_id, version_id, _ = _approved_dataset(
        client, db_session, owner_headers, admin_headers, visibility="public"
    )
    base = f"/api/v1/datasets/{dataset_id}"

    assert client.patch(f"{base}/visibility", headers=other_headers, json={"visibility": "private"}).status_code == 403
    assert client.request("DELETE", base, headers=other_headers, json={"confirmation": "delete"}).status_code == 403
    assert client.post(f"{base}/versions", headers=other_headers, json={"note": "Snapshot"}).status_code == 403
    assert client.post(f"{base}/versions/{version_id}/restore", headers=other_headers).status_code == 403
    assert client.post(f"{base}/approve", headers=other_headers, json={"reason": "Hijack"}).status_code == 403
    assert db_session.get(Dataset, dataset_id).visibility.value == "public"


def test_etl_process_publish_honours_explicit_visibility(client: TestClient, db_session: Session) -> None:
    owner, other, admin, owner_headers, other_headers, admin_headers = _create_two_users(db_session, client)
    content = b"participant_id,age_years,outcome\nP1,34,0\nP2,41,1\n"
    results = []
    for visibility, title in (("private", "ETL private cohort"), ("public", "ETL public cohort")):
        created = client.post(
            "/api/v1/etl-process/jobs",
            headers=owner_headers,
            files={"file": ("etl_cohort.csv", content, "text/csv")},
            data={"title": title},
        )
        assert created.status_code == 201, created.text
        job_id = created.json()["id"]
        metadata = {
            "title": title,
            "description": "Synthetic ETL Process publish test.",
            "domain": "Women's health",
            "access": "Controlled",
            "visibility": visibility,
        }
        published = client.post(
            f"/api/v1/etl-process/jobs/{job_id}/publish",
            headers=owner_headers,
            json=metadata,
        )
        assert published.status_code == 201, published.text
        summary = published.json()["dataset"]
        assert summary["visibility"] == visibility
        assert summary["isPublic"] is (visibility == "public")
        results.append((visibility, summary["id"]))

    private_id = results[0][1]
    public_id = results[1][1]
    assert client.get(f"/api/v1/datasets/{private_id}", headers=other_headers).status_code == 403
    assert client.get(f"/api/v1/datasets/{public_id}", headers=other_headers).status_code == 200
    assert public_id in {item["id"] for item in client.get("/api/v1/datasets", headers=other_headers).json()}
    assert private_id not in {item["id"] for item in client.get("/api/v1/datasets", headers=other_headers).json()}


def test_synthmed_generated_registration_never_inherits_public_source(
    client: TestClient, db_session: Session
) -> None:
    owner, other, admin, owner_headers, other_headers, admin_headers = _create_two_users(db_session, client)
    source_id, _, source_summary = _approved_dataset(
        client, db_session, owner_headers, admin_headers, visibility="public", title="Public synth source"
    )
    assert source_summary["visibility"] == "public"
    source_response = client.post(
        f"/api/v1/synthmed/sources/from-repository/{source_id}", headers=owner_headers
    )
    assert source_response.status_code == 201, source_response.text
    source = source_response.json()

    first_generated = add_generated_dataset(
        db_session,
        client,
        owner_id=owner.id,
        source_id=source["id"],
        content=GENERATED_CSV,
        filename="generated_default_private.csv",
    )
    default_registration = client.post(
        "/api/v1/datasets/",
        headers=owner_headers,
        data={
            "metadata": json.dumps(registration_payload("Generated default private")),
            "generated_dataset_id": first_generated.id,
        },
    )
    assert default_registration.status_code == 201, default_registration.text
    default_summary = default_registration.json()["dataset"]
    assert default_summary["visibility"] == "private"
    assert default_summary["isPublic"] is False
    assert client.get(f"/api/v1/datasets/{default_summary['id']}", headers=other_headers).status_code == 403

    second_generated = add_generated_dataset(
        db_session,
        client,
        owner_id=owner.id,
        source_id=source["id"],
        content=GENERATED_CSV,
        filename="generated_explicit_public.csv",
    )
    explicit_registration = client.post(
        f"/api/v1/synthmed/generated/{second_generated.id}/register-in-repository",
        headers=owner_headers,
        json={**registration_payload("Generated explicit public"), "visibility": "public"},
    )
    assert explicit_registration.status_code == 201, explicit_registration.text
    explicit_summary = explicit_registration.json()["dataset"]
    assert explicit_summary["visibility"] == "public"
    assert explicit_summary["isPublic"] is True
    assert client.get(f"/api/v1/datasets/{explicit_summary['id']}", headers=other_headers).status_code == 200
