from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.models.dataset import Dataset
from app.models.enums import DatasetStatus, DatasetVisibility
from app.models.user import User, UserFollow
from app.schemas.users import (
    FollowStatus,
    PublicProfileDataset,
    PublicUserProfile,
    PublicUserSummary,
    UserListPage,
    UserSearchPage,
)
from app.services.dataset_service import iso, public_download_available
from app.services.public_identity import is_valid_public_user_id, normalize_public_user_id


def _follower_count() -> object:
    return (
        select(func.count())
        .select_from(UserFollow)
        .where(UserFollow.followed_user_id == User.id)
        .correlate(User)
        .scalar_subquery()
    )


def _following_count() -> object:
    return (
        select(func.count())
        .select_from(UserFollow)
        .where(UserFollow.follower_user_id == User.id)
        .correlate(User)
        .scalar_subquery()
    )


def _is_following(viewer_id: str) -> object:
    return (
        exists()
        .where(
            UserFollow.follower_user_id == viewer_id,
            UserFollow.followed_user_id == User.id,
        )
        .correlate(User)
        .select()
        .scalar_subquery()
    )


def _is_followed_by(viewer_id: str) -> object:
    return (
        exists()
        .where(
            UserFollow.follower_user_id == User.id,
            UserFollow.followed_user_id == viewer_id,
        )
        .correlate(User)
        .select()
        .scalar_subquery()
    )


def get_user_by_public_id(db: Session, public_user_id: str) -> User:
    normalized = normalize_public_user_id(public_user_id)
    if not is_valid_public_user_id(normalized):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    user = db.scalar(select(User).where(User.public_user_id == normalized, User.is_active.is_(True)))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user


def _summary_from_row(row: tuple, viewer_id: str) -> PublicUserSummary:
    user, followers_count, following_count, is_following = row
    return PublicUserSummary(
        publicUserId=user.public_user_id,
        fullName=user.full_name,
        bio=user.bio or "",
        followersCount=int(followers_count or 0),
        followingCount=int(following_count or 0),
        isFollowing=bool(is_following),
    )


def _select_summaries(viewer_id: str):
    return select(
        User,
        _follower_count().label("followers_count"),
        _following_count().label("following_count"),
        _is_following(viewer_id).label("is_following"),
    )


def search_users(db: Session, viewer: User, query: str, limit: int, offset: int) -> UserSearchPage:
    term = query.strip()
    if not term:
        return UserSearchPage(items=[], total=0, limit=limit, offset=offset)
    normalized = normalize_public_user_id(term)
    if normalized.startswith("MDB-") and not is_valid_public_user_id(normalized):
        return UserSearchPage(items=[], total=0, limit=limit, offset=offset)
    condition = (
        User.public_user_id == normalized
        if normalized.startswith("MDB-")
        else func.lower(User.full_name).contains(term.lower())
    )
    base = _select_summaries(viewer.id).where(
        condition,
        User.id != viewer.id,
        User.is_active.is_(True),
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.execute(base.order_by(User.full_name.asc()).limit(limit).offset(offset)).all()
    return UserSearchPage(
        items=[_summary_from_row(row, viewer.id) for row in rows],
        total=int(total),
        limit=limit,
        offset=offset,
    )


def get_public_profile(db: Session, viewer: User, target: User) -> PublicUserProfile:
    row = db.execute(
        select(
            User,
            _follower_count().label("followers_count"),
            _following_count().label("following_count"),
            _is_following(viewer.id).label("is_following"),
            _is_followed_by(viewer.id).label("is_followed_by_target"),
        ).where(User.id == target.id)
    ).one()
    summary = _summary_from_row((row[0], row[1], row[2], row[3]), viewer.id)
    public_datasets = db.scalar(
        select(func.count()).select_from(Dataset).where(
            Dataset.owner_id == target.id,
            Dataset.is_public.is_(True),
            Dataset.status == DatasetStatus.AVAILABLE,
        )
    )
    return PublicUserProfile(
        **summary.model_dump(),
        joinedAt=iso(target.created_at),
        publicDatasetsCount=int(public_datasets or 0),
        isFollowedByTarget=bool(row[4]),
    )


def list_relations(
    db: Session, viewer: User, target: User, kind: str, limit: int, offset: int
) -> UserListPage:
    if kind == "followers":
        relation = UserFollow.followed_user_id == target.id
        join_on = User.id == UserFollow.follower_user_id
    else:
        relation = UserFollow.follower_user_id == target.id
        join_on = User.id == UserFollow.followed_user_id
    base = (
        _select_summaries(viewer.id)
        .join(UserFollow, join_on)
        .where(relation, User.is_active.is_(True))
    )
    total = (
        db.scalar(
            select(func.count())
            .select_from(UserFollow)
            .join(User, join_on)
            .where(relation, User.is_active.is_(True))
        )
        or 0
    )
    rows = db.execute(base.order_by(User.full_name.asc()).limit(limit).offset(offset)).all()
    return UserListPage(
        items=[_summary_from_row(row, viewer.id) for row in rows],
        total=int(total),
        limit=limit,
        offset=offset,
    )


def follow_status(db: Session, viewer: User, target: User) -> FollowStatus:
    row = db.execute(_select_summaries(viewer.id).where(User.id == target.id)).one()
    return FollowStatus(
        publicUserId=target.public_user_id,
        isFollowing=bool(row[3]),
        followersCount=int(row[1] or 0),
    )


def follow_user(db: Session, viewer: User, target: User) -> FollowStatus:
    if viewer.id == target.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot follow yourself")
    existing = db.scalar(
        select(UserFollow).where(
            UserFollow.follower_user_id == viewer.id,
            UserFollow.followed_user_id == target.id,
        )
    )
    if existing is None:
        db.add(UserFollow(follower_user_id=viewer.id, followed_user_id=target.id))
        db.flush()
    return follow_status(db, viewer, target)


def unfollow_user(db: Session, viewer: User, target: User) -> FollowStatus:
    if viewer.id == target.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot unfollow yourself")
    existing = db.scalar(
        select(UserFollow).where(
            UserFollow.follower_user_id == viewer.id,
            UserFollow.followed_user_id == target.id,
        )
    )
    if existing is not None:
        db.delete(existing)
        db.flush()
    return follow_status(db, viewer, target)


def remove_follower(db: Session, viewer: User, follower: User) -> FollowStatus:
    if viewer.id == follower.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot remove yourself as a follower"
        )
    existing = db.scalar(
        select(UserFollow).where(
            UserFollow.follower_user_id == follower.id,
            UserFollow.followed_user_id == viewer.id,
        )
    )
    if existing is not None:
        db.delete(existing)
        db.flush()
    return follow_status(db, viewer, viewer)


def public_datasets(
    db: Session, target: User, limit: int, offset: int
) -> tuple[list[PublicProfileDataset], int]:
    base = select(Dataset).where(
        Dataset.owner_id == target.id,
        Dataset.visibility == DatasetVisibility.PUBLIC,
        Dataset.is_public.is_(True),
        Dataset.status == DatasetStatus.AVAILABLE,
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    datasets = db.scalars(
        base.order_by(Dataset.created_at.desc()).limit(limit).offset(offset)
    ).all()
    items = [
        PublicProfileDataset(
            id=dataset.id,
            title=dataset.title,
            description=dataset.description,
            domain=dataset.domain,
            status=str(getattr(dataset.status, "value", dataset.status)),
            owner=target.full_name,
            records=dataset.record_count,
            columns=dataset.column_count,
            createdAt=iso(dataset.created_at),
            isPublic=True,
            downloadable=public_download_available(dataset),
        )
        for dataset in datasets
    ]
    return items, int(total)
