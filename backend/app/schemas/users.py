from pydantic import BaseModel, ConfigDict, Field


class PublicUserSummary(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    public_user_id: str = Field(alias="publicUserId")
    full_name: str = Field(alias="fullName")
    bio: str = ""
    followers_count: int = Field(default=0, alias="followersCount")
    following_count: int = Field(default=0, alias="followingCount")
    is_following: bool = Field(default=False, alias="isFollowing")


class PublicUserProfile(PublicUserSummary):
    joined_at: str = Field(alias="joinedAt")
    public_datasets_count: int = Field(default=0, alias="publicDatasetsCount")
    is_followed_by_target: bool = Field(default=False, alias="isFollowedByTarget")


class FollowStatus(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    public_user_id: str = Field(alias="publicUserId")
    is_following: bool = Field(alias="isFollowing")
    followers_count: int = Field(alias="followersCount")


class UserSearchPage(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    items: list[PublicUserSummary]
    total: int
    limit: int
    offset: int


class UserListPage(UserSearchPage):
    pass


class PublicProfileDataset(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    title: str
    description: str
    domain: str
    status: str
    owner: str
    records: int
    columns: int
    created_at: str = Field(alias="createdAt")
    is_public: bool = Field(default=True, alias="isPublic")
    downloadable: bool = False


class PublicDatasetPage(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    items: list[PublicProfileDataset]
    total: int
    limit: int
    offset: int
