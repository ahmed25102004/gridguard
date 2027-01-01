from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator


class PermissionOut(BaseModel):
    """Granular permission metadata returned by role/permission management endpoints."""

    model_config = ConfigDict(from_attributes=True)

    id: Optional[int] = None
    name: str
    description: Optional[str] = None


class RoleCreateRequest(BaseModel):
    """Payload for POST /roles to create a custom RBAC role."""

    name: str = Field(..., min_length=2, max_length=50, description="Unique role name")
    description: Optional[str] = Field(default=None, max_length=255)
    permissions: List[str] = Field(
        default_factory=list,
        description="Permission keys from the canonical permission catalog",
    )


class RoleResponse(BaseModel):
    """Role detail including assigned permissions and active user count."""

    id: int
    name: str
    description: Optional[str] = None
    permissions: List[str] = Field(default_factory=list)
    user_count: int = 0
    is_system_role: bool = False
    created_at: Optional[datetime] = None


class UserRoleUpdateRequest(BaseModel):
    """Payload for PUT /users/{id}/role to update role and optional substation scope."""

    role_id: Optional[int] = Field(default=None, ge=1)
    role_name: Optional[str] = Field(default=None, min_length=2, max_length=50)
    substation_id: Optional[int] = Field(default=None, ge=1)
    update_substation: bool = Field(
        default=False,
        description="Set true to update substation_id (including clearing it to null for global Admins).",
    )

    @model_validator(mode="after")
    def _ensure_role_specified(self) -> "UserRoleUpdateRequest":
        if self.role_id is None and not (self.role_name and self.role_name.strip()):
            raise ValueError("Either role_id or role_name must be provided.")
        return self


class UserRoleAssignmentResponse(BaseModel):
    """Public user summary returned after role/tenant reassignment."""

    id: int
    email: EmailStr
    full_name: Optional[str] = None
    is_active: bool
    role_id: int
    role: str
    substation_id: Optional[int] = None
    permissions: List[str] = Field(default_factory=list)
