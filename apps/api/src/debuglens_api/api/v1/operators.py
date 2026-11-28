"""Operator endpoints (contract: docs/api/contracts.md, ADR-010, ADR-016)."""

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from debuglens_api.access import Permission, permissions_of
from debuglens_api.api.v1.dependencies import OPERATOR_RESPONSES, SignedInOperator
from debuglens_api.storage.base import Role

router = APIRouter(prefix="/operators", tags=["operators"])


class CurrentOperator(BaseModel):
    """The operator who sent the request, and what their role permits."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(description="The operator's name.", examples=["alice"])
    role: Role = Field(description="The operator's role.", examples=["responder"])
    permissions: list[Permission] = Field(
        description="What the role permits.",
        examples=[["read_data", "export_capsules", "request_ai_analyses"]],
    )


@router.get(
    "/me", summary="Name the signed-in operator and their role", responses=OPERATOR_RESPONSES
)
async def get_current_operator(operator: SignedInOperator) -> CurrentOperator:
    """Return the operator the token belongs to; the dashboard's sign-in check."""
    return CurrentOperator(
        name=operator.name, role=operator.role, permissions=list(permissions_of(operator.role))
    )
