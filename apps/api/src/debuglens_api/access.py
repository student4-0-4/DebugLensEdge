"""Operator roles and what they permit (ADR-016).

Each role can do what the role before it can: viewers read stored data,
responders also export Incident Capsules and request AI analyses, and admins
also read the audit log.
"""

from collections.abc import Mapping
from enum import StrEnum
from typing import Final

from debuglens_api.storage.base import Role

ROLES: Final = (Role.VIEWER, Role.RESPONDER, Role.ADMIN)
"""Every role, from the least to the most permitted."""


class Permission(StrEnum):
    """Something an operator may do over HTTP, depending on their role."""

    READ_DATA = "read_data"
    """Read devices, events, rules, findings, incidents, and stored AI analyses."""
    EXPORT_CAPSULES = "export_capsules"
    """Export incidents as Incident Capsules."""
    REQUEST_AI_ANALYSES = "request_ai_analyses"
    """Review and request AI analyses of incidents."""
    READ_AUDIT_LOG = "read_audit_log"
    """Read the audit log."""


_FIRST_ROLE: Final[Mapping[Permission, Role]] = {
    Permission.READ_DATA: Role.VIEWER,
    Permission.EXPORT_CAPSULES: Role.RESPONDER,
    Permission.REQUEST_AI_ANALYSES: Role.RESPONDER,
    Permission.READ_AUDIT_LOG: Role.ADMIN,
}

PERMISSION_WORDS: Final[Mapping[Permission, str]] = {
    Permission.READ_DATA: "reading stored data",
    Permission.EXPORT_CAPSULES: "exporting Incident Capsules",
    Permission.REQUEST_AI_ANALYSES: "reviewing and requesting AI analyses",
    Permission.READ_AUDIT_LOG: "reading the audit log",
}
"""What each permission allows, for messages to people."""


def allows(role: Role, permission: Permission) -> bool:
    """Whether ``role`` permits ``permission``."""
    return ROLES.index(role) >= ROLES.index(_FIRST_ROLE[permission])


def permissions_of(role: Role) -> tuple[Permission, ...]:
    """What ``role`` permits, in the order of :class:`Permission`."""
    return tuple(permission for permission in Permission if allows(role, permission))


def roles_with(permission: Permission) -> tuple[Role, ...]:
    """The roles that permit ``permission``, from the least to the most permitted."""
    return ROLES[ROLES.index(_FIRST_ROLE[permission]) :]
