import hashlib
import re
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Dataset, DatasetVersion, UserFollow
from app.models.enums import AccessClassification, DatasetStatus, DatasetVisibility, FileFormat, UserRole
from tests.test_workflows import create_user, login

PUBLIC_ID = re.compile(r"^MDB-[0-9A-F]{8}$")


def test_register_generates_permanent_public_id_and_profile_hides_private_fields(
    client: TestClient, db_session: Session
) -> None:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": "public.user@example.org",
            "password": "Abc123",
            "full_name": "Public User",
            "bio": "Public researcher biography.",
            "organisation": "Example Org",
            "title": "Researcher",
        },
    )
    assert response.status_code == 201, response.text
    public_user_id = response.json()["public_user_id"]
    assert PUBLIC_ID.fullmatch(public_user_id)

    headers = login(client, "public.user@example.org")
    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.json()["public_user_id"] == public_user_id

    profile = client.get(f"/api/v1/users/{public_user_id.lower()}", headers=headers)
    assert profile.status_code == 200, profile.text
    body = profile.json()
    assert body["publicUserId"] == public_user_id
    assert body["fullName"] == "Public User"
    assert body["bio"] == "Public researcher biography."
    assert "email" not in body
    assert "phoneNumber" not in body
    assert "phone_number" not in body
    assert "password" not in body


def test_search_follow_and_relation_counts_use_real_users(
    client: TestClient, db_session: Session
) -> None:
    first = create_user(db_session, "follower@example.org", UserRole.CONTRIBUTOR)
    second = create_user(db_session, "target@example.org", UserRole.RESEARCHER)
    create_user(db_session, "third@example.org", UserRole.CONTRIBUTOR)
    headers = login(client, first.email)

    by_name = client.get("/api/v1/users/search?query=Target", headers=headers)
    assert by_name.status_code == 200, by_name.text
    names = [item["fullName"] for item in by_name.json()["items"]]
    assert "Target" in names

    by_partial_name = client.get("/api/v1/users/search?query=Tar", headers=headers)
    assert by_partial_name.status_code == 200, by_partial_name.text
    assert "Target" in [item["fullName"] for item in by_partial_name.json()["items"]]
    assert all(item["publicUserId"] != first.public_user_id for item in by_name.json()["items"])
    assert all(
        "email" not in item and "phoneNumber" not in item for item in by_name.json()["items"]
    )

    by_id = client.get(f"/api/v1/users/search?query={second.public_user_id.lower()}", headers=headers)
    assert [item["publicUserId"] for item in by_id.json()["items"]] == [second.public_user_id]

    invalid = client.get("/api/v1/users/search?query=MDB-INVALID", headers=headers)
    assert invalid.json()["items"] == []

    self_follow = client.post(
        f"/api/v1/users/{first.public_user_id}/follow", headers=headers
    )
    assert self_follow.status_code == 400

    followed = client.post(f"/api/v1/users/{second.public_user_id}/follow", headers=headers)
    assert followed.status_code == 200, followed.text
    assert followed.json()["isFollowing"] is True
    assert followed.json()["followersCount"] == 1

    duplicate = client.post(f"/api/v1/users/{second.public_user_id}/follow", headers=headers)
    assert duplicate.status_code == 200
    assert duplicate.json()["followersCount"] == 1

    reverse_headers = login(client, second.email)
    mutual = client.post(f"/api/v1/users/{first.public_user_id}/follow", headers=reverse_headers)
    assert mutual.status_code == 200
    assert mutual.json()["followersCount"] == 1

    first_profile = client.get(f"/api/v1/users/{first.public_user_id}", headers=headers)
    assert first_profile.json()["followersCount"] == 1
    assert first_profile.json()["followingCount"] == 1

    following = client.get(f"/api/v1/users/{first.public_user_id}/following", headers=headers)
    assert following.status_code == 200
    assert [item["publicUserId"] for item in following.json()["items"]] == [second.public_user_id]

    followers = client.get(f"/api/v1/users/{second.public_user_id}/followers", headers=headers)
    assert [item["publicUserId"] for item in followers.json()["items"]] == [first.public_user_id]

    unfollowed = client.delete(f"/api/v1/users/{second.public_user_id}/follow", headers=headers)
    assert unfollowed.json()["isFollowing"] is False
    assert unfollowed.json()["followersCount"] == 0
    assert first_profile.json()["followingCount"] == 1


def test_follow_back_uses_directed_database_rows_and_updates_both_lists(
    client: TestClient, db_session: Session
) -> None:
    user_a = create_user(db_session, "user-a@example.org", UserRole.CONTRIBUTOR)
    user_b = create_user(db_session, "user-b@example.org", UserRole.RESEARCHER)
    a_headers = login(client, user_a.email)
    b_headers = login(client, user_b.email)

    b_before = client.get(f"/api/v1/users/{user_b.public_user_id}", headers=a_headers)
    assert b_before.json()["isFollowing"] is False
    assert b_before.json()["isFollowedByTarget"] is False

    a_follows_b = client.post(f"/api/v1/users/{user_b.public_user_id}/follow", headers=a_headers)
    assert a_follows_b.status_code == 200, a_follows_b.text
    assert a_follows_b.json() == {
        "publicUserId": user_b.public_user_id,
        "isFollowing": True,
        "followersCount": 1,
    }

    a_as_seen_by_b = client.get(f"/api/v1/users/{user_a.public_user_id}", headers=b_headers)
    assert a_as_seen_by_b.json()["isFollowing"] is False
    assert a_as_seen_by_b.json()["isFollowedByTarget"] is True

    assert client.get(
        f"/api/v1/users/{user_a.public_user_id}/followers", headers=b_headers
    ).json()["items"] == []
    assert [
        item["publicUserId"]
        for item in client.get(
            f"/api/v1/users/{user_a.public_user_id}/following", headers=b_headers
        ).json()["items"]
    ] == [user_b.public_user_id]
    assert [
        item["publicUserId"]
        for item in client.get(
            f"/api/v1/users/{user_b.public_user_id}/followers", headers=b_headers
        ).json()["items"]
    ] == [user_a.public_user_id]
    assert client.get(
        f"/api/v1/users/{user_b.public_user_id}/following", headers=b_headers
    ).json()["items"] == []

    b_follows_back = client.post(f"/api/v1/users/{user_a.public_user_id}/follow", headers=b_headers)
    assert b_follows_back.status_code == 200, b_follows_back.text
    assert b_follows_back.json() == {
        "publicUserId": user_a.public_user_id,
        "isFollowing": True,
        "followersCount": 1,
    }

    for user, headers in ((user_a, a_headers), (user_b, b_headers)):
        profile = client.get(f"/api/v1/users/{user.public_user_id}", headers=headers)
        assert profile.json()["followersCount"] == 1
        assert profile.json()["followingCount"] == 1
        assert profile.json()["isFollowing"] is False
        assert profile.json()["isFollowedByTarget"] is False

    mutual_as_seen_by_a = client.get(f"/api/v1/users/{user_b.public_user_id}", headers=a_headers)
    assert mutual_as_seen_by_a.json()["isFollowing"] is True
    assert mutual_as_seen_by_a.json()["isFollowedByTarget"] is True

    mutual_as_seen_by_b = client.get(f"/api/v1/users/{user_a.public_user_id}", headers=b_headers)
    assert mutual_as_seen_by_b.json()["isFollowing"] is True
    assert mutual_as_seen_by_b.json()["isFollowedByTarget"] is True

    assert [
        item["publicUserId"]
        for item in client.get(
            f"/api/v1/users/{user_a.public_user_id}/followers", headers=a_headers
        ).json()["items"]
    ] == [user_b.public_user_id]
    assert [
        item["publicUserId"]
        for item in client.get(
            f"/api/v1/users/{user_b.public_user_id}/following", headers=b_headers
        ).json()["items"]
    ] == [user_a.public_user_id]

    stored = set(
        db_session.execute(
            select(UserFollow.follower_user_id, UserFollow.followed_user_id)
        ).all()
    )
    assert stored == {(user_a.id, user_b.id), (user_b.id, user_a.id)}


def test_owner_can_remove_a_follower(client: TestClient, db_session: Session) -> None:
    follower = create_user(db_session, "follower-remove@example.org", UserRole.CONTRIBUTOR)
    owner = create_user(db_session, "owner-remove@example.org", UserRole.RESEARCHER)
    follower_headers = login(client, follower.email)
    owner_headers = login(client, owner.email)

    followed = client.post(f"/api/v1/users/{owner.public_user_id}/follow", headers=follower_headers)
    assert followed.status_code == 200, followed.text
    assert followed.json()["followersCount"] == 1

    removed = client.delete(
        f"/api/v1/users/followers/{follower.public_user_id}", headers=owner_headers
    )
    assert removed.status_code == 200, removed.text
    assert removed.json() == {
        "publicUserId": owner.public_user_id,
        "isFollowing": False,
        "followersCount": 0,
    }

    assert client.get(
        f"/api/v1/users/{owner.public_user_id}/followers", headers=owner_headers
    ).json()["items"] == []
    assert client.get(
        f"/api/v1/users/{follower.public_user_id}/following", headers=follower_headers
    ).json()["items"] == []

    repeated = client.delete(
        f"/api/v1/users/followers/{follower.public_user_id}", headers=owner_headers
    )
    assert repeated.status_code == 200
    assert repeated.json()["followersCount"] == 0

    self_remove = client.delete(
        f"/api/v1/users/followers/{owner.public_user_id}", headers=owner_headers
    )
    assert self_remove.status_code == 400


def test_public_datasets_require_explicit_visibility_and_processed_artifacts(
    client: TestClient, db_session: Session, tmp_path: Path
) -> None:
    owner = create_user(db_session, "owner@example.org", UserRole.CONTRIBUTOR)
    viewer = create_user(db_session, "viewer@example.org", UserRole.RESEARCHER)
    owner_headers = login(client, owner.email)
    viewer_headers = login(client, viewer.email)

    settings = client.app.state.settings
    raw_root = Path(settings.raw_storage_dir)
    processed_root = Path(settings.processed_storage_dir)
    raw_root.mkdir(parents=True, exist_ok=True)
    processed_root.mkdir(parents=True, exist_ok=True)
    raw_content = b"patient_id,notes\nP1,secret\n"
    processed_content = b"age,outcome\n34,0\n29,1\n"
    (raw_root / "private.csv").write_bytes(raw_content)
    (processed_root / "public.csv").write_bytes(processed_content)

    dataset = Dataset(
        owner_id=owner.id,
        title="Public synthetic cohort",
        description="Sanitised synthetic data.",
        domain="Women's health",
        access_classification=AccessClassification.CONTROLLED,
        status=DatasetStatus.AVAILABLE,
        is_public=False,
        format=FileFormat.CSV,
        original_filename="private.csv",
        original_path="private.csv",
        checksum_sha256=hashlib.sha256(raw_content).hexdigest(),
        file_size_bytes=100,
        record_count=2,
        column_count=2,
        research_task="General clinical research",
    )
    version = DatasetVersion(
        dataset=dataset,
        version_number=1,
        version_label="v1.0",
        raw_file_path="private.csv",
        processed_file_path="public.csv",
        checksum_sha256=hashlib.sha256(processed_content).hexdigest(),
        file_size_bytes=50,
        record_count=2,
        column_count=2,
        is_current=True,
    )
    db_session.add_all([dataset, version])
    db_session.commit()

    denied = client.get(f"/api/v1/datasets/{dataset.id}/download", headers=viewer_headers)
    assert denied.status_code == 403

    forbidden_change = client.patch(
        f"/api/v1/datasets/{dataset.id}/visibility",
        headers=viewer_headers,
        json={"isPublic": True},
    )
    assert forbidden_change.status_code == 403

    follow = client.post(f"/api/v1/users/{owner.public_user_id}/follow", headers=viewer_headers)
    assert follow.status_code == 200
    still_denied = client.get(f"/api/v1/datasets/{dataset.id}/download", headers=viewer_headers)
    assert still_denied.status_code == 403

    published = client.patch(
        f"/api/v1/datasets/{dataset.id}/visibility",
        headers=owner_headers,
        json={"isPublic": True},
    )
    assert published.status_code == 200, published.text
    assert published.json()["isPublic"] is True

    public_list = client.get(
        f"/api/v1/users/{owner.public_user_id}/datasets", headers=viewer_headers
    )
    assert public_list.status_code == 200, public_list.text
    assert [item["id"] for item in public_list.json()["items"]] == [dataset.id]
    assert public_list.json()["items"][0]["downloadable"] is True

    downloaded = client.get(f"/api/v1/datasets/{dataset.id}/download", headers=viewer_headers)
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.content == b"age,outcome\n34,0\n29,1\n"
    assert b"patient_id" not in downloaded.content
    assert b"secret" not in downloaded.content

    version.processed_file_path = None
    db_session.commit()
    unavailable = client.get(f"/api/v1/datasets/{dataset.id}/download", headers=viewer_headers)
    assert unavailable.status_code == 403

    version.processed_file_path = "public.csv"
    dataset.status = DatasetStatus.PROCESSING
    dataset.visibility = DatasetVisibility.PRIVATE
    dataset.is_public = False
    db_session.commit()
    hidden_again = client.get(f"/api/v1/datasets/{dataset.id}", headers=viewer_headers)
    assert hidden_again.status_code == 403

    toggled_processing = client.patch(
        f"/api/v1/datasets/{dataset.id}/visibility",
        headers=owner_headers,
        json={"isPublic": True},
    )
    assert toggled_processing.status_code == 200
    assert client.get(f"/api/v1/datasets/{dataset.id}", headers=viewer_headers).status_code == 200
