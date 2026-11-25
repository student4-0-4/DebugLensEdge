"""Operator endpoints (contract: docs/api/contracts.md, ADR-010)."""

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from debuglens_api.api.v1.dependencies import OPERATOR_RESPONSES, SignedInOperator

router = APIRouter(prefix="/operators", tags=["operators"])


class CurrentOperator(BaseModel):
    """The operator who sent the request."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(description="The operator's name.", examples=["alice"])


@router.get("/me", summary="Name the signed-in operator", responses=OPERATOR_RESPONSES)
async def get_current_operator(operator: SignedInOperator) -> CurrentOperator:
    """Return the operator the token belongs to; the dashboard's sign-in check."""
    return CurrentOperator(name=operator.name)
