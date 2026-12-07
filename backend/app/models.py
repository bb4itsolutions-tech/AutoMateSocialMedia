from datetime import datetime, timezone
from enum import Enum
from typing import Optional, Union
import uuid

from pydantic import BaseModel, ConfigDict, field_validator
from sqlmodel import Field, Relationship, SQLModel


def utcnow() -> datetime:
    """Return current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    """Generate a new UUID4 string."""
    return str(uuid.uuid4())


class JobStatus(str, Enum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    GENERATING = "generating"
    REVIEWING = "reviewing"
    UPLOADING = "uploading"
    COMPLETED = "completed"
    FAILED = "failed"


class PrivacyStatus(str, Enum):
    PUBLIC = "public"
    UNLISTED = "unlisted"
    PRIVATE = "private"


class Job(SQLModel, table=True):
    """Represents a single Instagram-to-YouTube video pipeline job."""

    __tablename__ = "job"

    id: str = Field(default_factory=new_uuid, primary_key=True)
    instagram_url: str = Field(index=True)
    status: JobStatus = Field(default=JobStatus.QUEUED, index=True)
    video_path: Optional[str] = Field(default=None)
    thumbnail_path: Optional[str] = Field(default=None)
    provider_used: Optional[str] = Field(default=None)
    error_message: Optional[str] = Field(default=None)
    created_at: datetime = Field(default_factory=utcnow)
    completed_at: Optional[datetime] = Field(default=None)

    # Named job_metadata rather than metadata to avoid shadowing SQLModel.metadata.
    job_metadata: Optional["Metadata"] = Relationship(
        back_populates="job",
        sa_relationship_kwargs={"uselist": False, "cascade": "all, delete-orphan"},
    )
    youtube_result: Optional["YouTubeResult"] = Relationship(
        back_populates="job",
        sa_relationship_kwargs={"uselist": False, "cascade": "all, delete-orphan"},
    )


class Metadata(SQLModel, table=True):
    """Stores original Instagram, AI-generated, and user-confirmed YouTube metadata."""

    __tablename__ = "metadata"

    id: str = Field(default_factory=new_uuid, primary_key=True)
    job_id: str = Field(foreign_key="job.id", unique=True, index=True)
    ig_caption: Optional[str] = Field(default=None)
    ig_username: Optional[str] = Field(default=None)
    ai_title: Optional[str] = Field(default=None)
    ai_description: Optional[str] = Field(default=None)
    ai_tags: Optional[str] = Field(default=None)
    final_title: Optional[str] = Field(default=None)
    final_description: Optional[str] = Field(default=None)
    final_tags: Optional[str] = Field(default=None)
    privacy: PrivacyStatus = Field(default=PrivacyStatus.PUBLIC)
    category: str = Field(default="22")

    job: Optional[Job] = Relationship(back_populates="job_metadata")


class YouTubeResult(SQLModel, table=True):
    """Stores resulting YouTube video details after a successful upload."""

    __tablename__ = "youtube_result"

    id: str = Field(default_factory=new_uuid, primary_key=True)
    job_id: str = Field(foreign_key="job.id", unique=True, index=True)
    youtube_id: str
    youtube_url: str
    channel_id: Optional[str] = Field(default=None)
    uploaded_at: datetime = Field(default_factory=utcnow)

    job: Optional[Job] = Relationship(back_populates="youtube_result")


class ProviderQuota(SQLModel, table=True):
    """Tracks monthly download quota consumption per provider."""

    __tablename__ = "provider_quota"

    id: str = Field(default_factory=new_uuid, primary_key=True)
    provider: str = Field(unique=True, index=True)
    used_this_month: int = Field(default=0)
    monthly_limit: Optional[int] = Field(default=None)
    reset_date: str


# --- API Request / Response Schemas ---


class JobCreate(BaseModel):
    instagram_url: str

    @field_validator("instagram_url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError("instagram_url must start with http:// or https://")
        return cleaned


class JobConfirm(BaseModel):
    final_title: str
    final_description: str = ""
    final_tags: Union[list[str], str] = ""
    privacy: PrivacyStatus = PrivacyStatus.PUBLIC
    category: str = "22"
    target_channel: str = "ig"

    @field_validator("final_title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("final_title must not be empty")
        return cleaned[:100]

    @field_validator("final_tags", mode="before")
    @classmethod
    def normalize_tags(cls, value: Union[list[str], str, None]) -> str:
        if value is None:
            return ""
        if isinstance(value, list):
            return ", ".join(str(item).strip() for item in value if str(item).strip())
        return value.strip()


class MetadataRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    job_id: str
    ig_caption: Optional[str] = None
    ig_username: Optional[str] = None
    ai_title: Optional[str] = None
    ai_description: Optional[str] = None
    ai_tags: Optional[str] = None
    final_title: Optional[str] = None
    final_description: Optional[str] = None
    final_tags: Optional[str] = None
    privacy: PrivacyStatus = PrivacyStatus.PUBLIC
    category: str = "22"


class YouTubeResultRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    job_id: str
    youtube_id: str
    youtube_url: str
    channel_id: Optional[str] = None
    uploaded_at: datetime


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    instagram_url: str
    status: JobStatus
    video_path: Optional[str] = None
    thumbnail_path: Optional[str] = None
    provider_used: Optional[str] = None
    error_message: Optional[str] = None
    created_at: datetime
    completed_at: Optional[datetime] = None
    metadata: Optional[MetadataRead] = None
    youtube_result: Optional[YouTubeResultRead] = None

    @classmethod
    def from_job(cls, job: Job) -> "JobRead":
        """Build a JobRead response including nested metadata and YouTube result."""
        return cls(
            id=job.id,
            instagram_url=job.instagram_url,
            status=job.status,
            video_path=job.video_path,
            thumbnail_path=job.thumbnail_path,
            provider_used=job.provider_used,
            error_message=job.error_message,
            created_at=job.created_at,
            completed_at=job.completed_at,
            metadata=MetadataRead.model_validate(job.job_metadata) if job.job_metadata else None,
            youtube_result=(
                YouTubeResultRead.model_validate(job.youtube_result) if job.youtube_result else None
            ),
        )
