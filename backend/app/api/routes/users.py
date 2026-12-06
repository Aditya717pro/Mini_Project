from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser
from app.db.session import get_db
from app.schemas.users import (
    FollowStatus,
    PublicDatasetPage,
    PublicUserProfile,
    UserListPage,
    UserSearchPage,
)
from app.services import user_service
from app.services.audit_service import log_audit

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/search", response_model=UserSearchPage)
def search_users(
    query: Annotated[str, Query(max_length=200)],
    db: Annotated[Session, Depends(get_db)],
    viewer: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> UserSearchPage:
    return user_service.search_users(db, viewer, query, limit, offset)


@router.get("/{public_user_id}/follow-status", response_model=FollowStatus)
def follow_status(
    public_user_id: str,
    db: Annotated[Session, Depends(get_db)],
    viewer: CurrentUser,
) -> FollowStatus:
    target = user_service.get_user_by_public_id(db, public_user_id)
    return user_service.follow_status(db, viewer, target)


@router.post("/{public_user_id}/follow", response_model=FollowStatus)
def follow_user(
    public_user_id: str,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    viewer: CurrentUser,
) -> FollowStatus:
    target = user_service.get_user_by_public_id(db, public_user_id)
    result = user_service.follow_user(db, viewer, target)
    log_audit(
        db,
        action="user.followed",
        resource_type="user",
        resource_id=target.id,
        actor_id=viewer.id,
        request=request,
    )
    db.commit()
    return result


@router.delete("/{public_user_id}/follow", response_model=FollowStatus)
def unfollow_user(
    public_user_id: str,
    db: Annotated[Session, Depends(get_db)],
    viewer: CurrentUser,
) -> FollowStatus:
    target = user_service.get_user_by_public_id(db, public_user_id)
    result = user_service.unfollow_user(db, viewer, target)
    db.commit()
    return result


@router.delete("/followers/{public_user_id}", response_model=FollowStatus)
def remove_follower(
    public_user_id: str,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    viewer: CurrentUser,
) -> FollowStatus:
    follower = user_service.get_user_by_public_id(db, public_user_id)
    result = user_service.remove_follower(db, viewer, follower)
    log_audit(
        db,
        action="user.follower_removed",
        resource_type="user",
        resource_id=follower.id,
        actor_id=viewer.id,
        request=request,
    )
    db.commit()
    return result


@router.get("/{public_user_id}/followers", response_model=UserListPage)
def list_followers(
    public_user_id: str,
    db: Annotated[Session, Depends(get_db)],
    viewer: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> UserListPage:
    target = user_service.get_user_by_public_id(db, public_user_id)
    return user_service.list_relations(db, viewer, target, "followers", limit, offset)


@router.get("/{public_user_id}/following", response_model=UserListPage)
def list_following(
    public_user_id: str,
    db: Annotated[Session, Depends(get_db)],
    viewer: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> UserListPage:
    target = user_service.get_user_by_public_id(db, public_user_id)
    return user_service.list_relations(db, viewer, target, "following", limit, offset)


@router.get("/{public_user_id}/datasets", response_model=PublicDatasetPage)
def list_public_datasets(
    public_user_id: str,
    db: Annotated[Session, Depends(get_db)],
    _viewer: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PublicDatasetPage:
    target = user_service.get_user_by_public_id(db, public_user_id)
    items, total = user_service.public_datasets(db, target, limit, offset)
    return PublicDatasetPage(items=items, total=total, limit=limit, offset=offset)


@router.get("/{public_user_id}", response_model=PublicUserProfile)
def get_public_profile(
    public_user_id: str,
    db: Annotated[Session, Depends(get_db)],
    viewer: CurrentUser,
) -> PublicUserProfile:
    target = user_service.get_user_by_public_id(db, public_user_id)
    return user_service.get_public_profile(db, viewer, target)
