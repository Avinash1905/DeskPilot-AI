"""Role-based access control (RBAC) policy engine scoped to DeskPilot workspaces."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from deskpilot.safety.base import (
    ActionRequest,
    PermissionEffect,
    PolicyDecision,
    RiskLevel,
    SafetyGuard,
)


class Permission(str, Enum):
    """Granular capabilities assignable to RBAC roles."""

    WORKSPACE_READ = "workspace:read"
    WORKSPACE_WRITE = "workspace:write"
    FILES_READ = "files:read"
    FILES_WRITE = "files:write"
    FILES_DELETE = "files:delete"
    SHELL_EXEC = "shell:exec"
    WORKFLOW_RUN = "workflow:run"
    WORKFLOW_EDIT = "workflow:edit"
    POLICY_ADMIN = "policy:admin"
    AUDIT_READ = "audit:read"


@dataclass(frozen=True, slots=True)
class Role:
    """Named permission bundle supporting inheritance from parent roles."""

    name: str
    permissions: frozenset[Permission] = field(default_factory=frozenset)
    inherits: frozenset[str] = field(default_factory=frozenset)
    description: str = ""


@dataclass(frozen=True, slots=True)
class Principal:
    """Identity representing a user, service, or agent requesting access."""

    principal_id: str
    display_name: str = ""
    is_agent: bool = False
    denied_permissions: frozenset[Permission] = field(default_factory=frozenset)


@dataclass(frozen=True, slots=True)
class WorkspaceGrant:
    """Assigns a named role to a principal inside a specific workspace (or ``*``)."""

    principal_id: str
    role_name: str
    workspace: str = "*"


@dataclass(frozen=True, slots=True)
class AccessCheckResult:
    """Decision returned by ``RBACEngine.authorize``."""

    allowed: bool
    principal_id: str
    workspace: str
    permission: Permission
    reason: str
    granted_by_roles: tuple[str, ...] = ()


def default_roles() -> list[Role]:
    """Return built-in least-privilege roles for DeskPilot workspaces."""
    viewer = Role(
        name="viewer",
        permissions=frozenset(
            {Permission.WORKSPACE_READ, Permission.FILES_READ, Permission.AUDIT_READ}
        ),
        description="Read-only visibility into workspace files and audit logs.",
    )
    operator = Role(
        name="operator",
        permissions=frozenset(
            {Permission.FILES_WRITE, Permission.WORKFLOW_RUN}
        ),
        inherits=frozenset({"viewer"}),
        description="Can run approved workflows and modify workspace files.",
    )
    editor = Role(
        name="editor",
        permissions=frozenset(
            {Permission.WORKSPACE_WRITE, Permission.FILES_DELETE, Permission.WORKFLOW_EDIT, Permission.SHELL_EXEC}
        ),
        inherits=frozenset({"operator"}),
        description="Full workspace authoring and command execution privileges.",
    )
    admin = Role(
        name="admin",
        permissions=frozenset({Permission.POLICY_ADMIN}),
        inherits=frozenset({"editor"}),
        description="Complete workspace and safety policy administration.",
    )
    return [viewer, operator, editor, admin]


class RBACEngine(SafetyGuard):
    """Evaluates workspace-scoped RBAC grants with role inheritance and deny overrides."""

    def __init__(self, *, load_default_roles: bool = True) -> None:
        self._roles: dict[str, Role] = {}
        self._principals: dict[str, Principal] = {}
        self._grants: list[WorkspaceGrant] = []
        if load_default_roles:
            for role in default_roles():
                self.define_role(role)

    def define_role(self, role: Role) -> None:
        """Register or update a role definition."""
        self._roles[role.name] = role

    def register_principal(self, principal: Principal) -> None:
        """Register or update a principal."""
        self._principals[principal.principal_id] = principal

    def grant(self, principal_id: str, role_name: str, workspace: str = "*") -> WorkspaceGrant:
        """Assign ``role_name`` to ``principal_id`` within ``workspace``."""
        if role_name not in self._roles:
            raise KeyError(f"Unknown RBAC role: '{role_name}'")
        grant_entry = WorkspaceGrant(
            principal_id=principal_id,
            role_name=role_name,
            workspace=workspace,
        )
        if grant_entry not in self._grants:
            self._grants.append(grant_entry)
        return grant_entry

    def revoke(self, principal_id: str, role_name: str, workspace: str = "*") -> bool:
        """Revoke a matching workspace grant and return True if removed."""
        before = len(self._grants)
        self._grants = [
            g
            for g in self._grants
            if not (
                g.principal_id == principal_id
                and g.role_name == role_name
                and g.workspace == workspace
            )
        ]
        return len(self._grants) < before

    def resolve_role_permissions(self, role_name: str) -> frozenset[Permission]:
        """Compute effective permissions of ``role_name`` including inherited roles."""
        visited: set[str] = set()
        effective: set[Permission] = set()

        def _walk(name: str) -> None:
            if name in visited or name not in self._roles:
                return
            visited.add(name)
            role = self._roles[name]
            effective.update(role.permissions)
            for parent in role.inherits:
                _walk(parent)

        _walk(role_name)
        return frozenset(effective)

    def authorize(
        self,
        principal_id: str,
        permission: Permission,
        workspace: str = "default",
    ) -> AccessCheckResult:
        """Check whether ``principal_id`` holds ``permission`` in ``workspace``."""
        principal = self._principals.get(principal_id)
        if principal is None:
            return AccessCheckResult(
                False, principal_id, workspace, permission, f"Unknown principal '{principal_id}'"
            )
        if permission in principal.denied_permissions:
            return AccessCheckResult(
                False,
                principal_id,
                workspace,
                permission,
                f"Explicitly denied permission '{permission.value}'",
            )

        matching_roles = [
            g.role_name
            for g in self._grants
            if g.principal_id == principal_id and g.workspace in {workspace, "*"}
        ]
        granting = tuple(
            sorted(
                role_name
                for role_name in set(matching_roles)
                if permission in self.resolve_role_permissions(role_name)
            )
        )
        if granting:
            return AccessCheckResult(
                True,
                principal_id,
                workspace,
                permission,
                f"Granted via role(s): {', '.join(granting)}",
                granted_by_roles=granting,
            )
        return AccessCheckResult(
            False,
            principal_id,
            workspace,
            permission,
            f"Principal '{principal_id}' lacks '{permission.value}' in workspace '{workspace}'",
        )

    def check(self, request: ActionRequest) -> PolicyDecision:
        """Map an ``ActionRequest`` to an RBAC ``Permission`` and evaluate access."""
        raw_perm = request.params.get("permission")
        if isinstance(raw_perm, Permission):
            permission = raw_perm
        elif isinstance(raw_perm, str):
            permission = Permission(raw_perm)
        else:
            permission = Permission.WORKFLOW_RUN
        result = self.authorize(request.actor, permission, request.workspace)
        return PolicyDecision(
            effect=PermissionEffect.ALLOW if result.allowed else PermissionEffect.DENY,
            reason=result.reason,
            risk_level=RiskLevel.LOW if result.allowed else RiskLevel.HIGH,
        )
