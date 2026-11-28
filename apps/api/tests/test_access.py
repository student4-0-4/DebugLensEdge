"""Operator roles and their permissions (ADR-016)."""

import pytest

from debuglens_api.access import (
    PERMISSION_WORDS,
    ROLES,
    Permission,
    allows,
    permissions_of,
    roles_with,
)
from debuglens_api.storage.base import Role


def test_each_role_permits_exactly_what_the_adr_says() -> None:
    assert permissions_of(Role.VIEWER) == (Permission.READ_DATA,)
    assert permissions_of(Role.RESPONDER) == (
        Permission.READ_DATA,
        Permission.EXPORT_CAPSULES,
        Permission.REQUEST_AI_ANALYSES,
    )
    assert permissions_of(Role.ADMIN) == tuple(Permission)


@pytest.mark.parametrize("permission", list(Permission))
def test_a_permission_of_a_role_is_permitted_to_every_later_role(permission: Permission) -> None:
    permitted = [role for role in ROLES if allows(role, permission)]

    assert permitted == list(roles_with(permission))
    assert permitted == list(ROLES[ROLES.index(permitted[0]) :])


def test_the_roles_are_ordered_from_the_least_to_the_most_permitted() -> None:
    assert ROLES == (Role.VIEWER, Role.RESPONDER, Role.ADMIN)
    assert set(ROLES) == set(Role)
    counts = [len(permissions_of(role)) for role in ROLES]
    assert counts == sorted(counts)


def test_every_permission_is_explained_in_words() -> None:
    assert set(PERMISSION_WORDS) == set(Permission)
