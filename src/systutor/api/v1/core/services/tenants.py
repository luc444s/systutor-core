from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from systutor.api.v1.core.common import CoreActionContext, audit_core_action
from systutor.api.v1.core.services.roles import serialize_core_role
from systutor.api.v1.core.services.users import serialize_core_user
from systutor.kernel.auth.models import User
from systutor.kernel.auth.security import hash_password
from systutor.kernel.permissions.models import Permission, Role
from systutor.kernel.permissions.service import (
    list_permissions_by_names,
    list_roles_by_ids_for_tenant,
    list_roles_for_tenant,
    replace_role_permissions,
    replace_user_roles,
)
from systutor.kernel.tenants.models import Branch, Tenant


def normalize_host(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    normalized = value.strip().lower().rstrip("/")
    if "://" in normalized or "/" in normalized:
        raise ValueError("Domain and site suffix must not include scheme or path")
    return normalized


TENANT_ADMIN_EXACT_PERMISSIONS = {
    "core.auth.me",
    "core.plugin.runtime.read",
}
TENANT_ADMIN_PREFIXES = (
    "configuracion.", "ventas.", "gre.",
)


def tenant_admin_permissions(db: Session) -> list[Permission]:
    permissions = db.scalars(select(Permission).order_by(Permission.name.asc())).all()
    return [
        permission for permission in permissions
        if permission.name in TENANT_ADMIN_EXACT_PERMISSIONS
        or permission.name.startswith(TENANT_ADMIN_PREFIXES)
    ]


def serialize_tenant(db: Session, tenant: Tenant) -> dict[str, object]:
    user_count = db.scalar(select(func.count(User.id)).where(User.tenant_id == tenant.id)) or 0
    role_count = db.scalar(select(func.count(Role.id)).where(Role.tenant_id == tenant.id)) or 0
    return {
        "id": tenant.id, "name": tenant.name, "slug": tenant.slug,
        "domain": tenant.domain, "site_suffix": tenant.site_suffix,
        "active": tenant.is_active, "user_count": user_count, "role_count": role_count,
        "created_at": tenant.created_at, "updated_at": tenant.updated_at,
    }


def list_tenants(db: Session, *, search: str | None = None) -> list[dict[str, object]]:
    stmt = select(Tenant).order_by(Tenant.name.asc())
    if search:
        term = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            func.lower(Tenant.name).like(term) | func.lower(Tenant.slug).like(term)
        )
    return [serialize_tenant(db, item) for item in db.scalars(stmt)]


def get_tenant(db: Session, tenant_id: str) -> Tenant | None:
    return db.get(Tenant, tenant_id)


def create_tenant(
    db: Session, *, name: str, slug: str, domain: str | None, site_suffix: str | None,
    initial_user: dict[str, str] | None, context: CoreActionContext,
) -> dict[str, object]:
    tenant = Tenant(
        name=name.strip(), slug=slug, domain=normalize_host(domain),
        site_suffix=normalize_host(site_suffix), is_active=True,
    )
    db.add(tenant)
    db.flush()
    branch = Branch(tenant_id=tenant.id, name="Main Branch", code="MAIN", is_active=True)
    role = Role(tenant_id=tenant.id, name="tenant_admin", description="Tenant administrator")
    db.add_all([branch, role])
    db.flush()
    replace_role_permissions(db, role=role, permissions=tenant_admin_permissions(db))
    if initial_user is not None:
        user = User(
            tenant_id=tenant.id, branch_id=branch.id, email=initial_user["email"].strip().lower(),
            full_name=initial_user["name"].strip(),
            password_hash=hash_password(initial_user["password"]), is_active=True,
        )
        db.add(user)
        db.flush()
        replace_user_roles(db, user=user, roles=[role])
    audit_core_action(
        db, context=context, action="tenant.create", entity_type="tenant", entity_id=tenant.id,
        details={"target_tenant_id": tenant.id, "slug": tenant.slug},
    )
    return serialize_tenant(db, tenant)


def set_tenant_active(
    db: Session, *, tenant: Tenant, active: bool, context: CoreActionContext,
) -> dict[str, object]:
    tenant.is_active = active
    db.add(tenant)
    db.flush()
    audit_core_action(
        db, context=context, action="tenant.enable" if active else "tenant.disable",
        entity_type="tenant", entity_id=tenant.id,
        details={"target_tenant_id": tenant.id, "active": active},
    )
    return serialize_tenant(db, tenant)


def list_tenant_users(db: Session, tenant_id: str) -> list[dict[str, object]]:
    users = db.scalars(
        select(User).where(User.tenant_id == tenant_id).order_by(User.full_name)
    ).all()
    return [serialize_core_user(db, user) for user in users]


def create_tenant_user(
    db: Session, *, tenant_id: str, name: str, email: str, password: str,
    role_ids: list[str], context: CoreActionContext,
) -> dict[str, object]:
    roles = list_roles_by_ids_for_tenant(db, tenant_id=tenant_id, role_ids=role_ids)
    if len(roles) != len(set(role_ids)):
        raise ValueError("Invalid role for tenant")
    branch = db.scalar(select(Branch).where(Branch.tenant_id == tenant_id, Branch.code == "MAIN"))
    user = User(
        tenant_id=tenant_id, branch_id=branch.id if branch else None, email=email.strip().lower(),
        full_name=name.strip(), password_hash=hash_password(password), is_active=True,
    )
    db.add(user)
    db.flush()
    replace_user_roles(db, user=user, roles=roles)
    audit_core_action(
        db, context=context, action="tenant.user.create", entity_type="user", entity_id=user.id,
        details={"target_tenant_id": tenant_id, "email": user.email, "role_ids": role_ids},
    )
    return serialize_core_user(db, user)


def assign_tenant_user_roles(
    db: Session, *, tenant_id: str, user_id: str, role_ids: list[str], context: CoreActionContext,
) -> dict[str, object] | None:
    user = db.scalar(select(User).where(User.id == user_id, User.tenant_id == tenant_id))
    if user is None:
        return None
    roles = list_roles_by_ids_for_tenant(db, tenant_id=tenant_id, role_ids=role_ids)
    if len(roles) != len(set(role_ids)):
        raise ValueError("Invalid role for tenant")
    replace_user_roles(db, user=user, roles=roles)
    audit_core_action(
        db, context=context, action="tenant.user.roles.update", entity_type="user",
        entity_id=user.id, details={"target_tenant_id": tenant_id, "role_ids": role_ids},
    )
    return serialize_core_user(db, user)


def list_tenant_roles(db: Session, tenant_id: str) -> list[dict[str, object]]:
    roles = list_roles_for_tenant(db, tenant_id=tenant_id)
    return [serialize_core_role(db, role) for role in roles]


def update_tenant_role_permissions(
    db: Session, *, tenant_id: str, role_id: str, permission_names: list[str],
    context: CoreActionContext,
) -> dict[str, object] | None:
    role = db.scalar(select(Role).where(Role.id == role_id, Role.tenant_id == tenant_id))
    if role is None:
        return None
    permissions: list[Permission] = list_permissions_by_names(db, permission_names=permission_names)
    if len(permissions) != len(set(permission_names)):
        raise ValueError("Invalid permission in payload")
    replace_role_permissions(db, role=role, permissions=permissions)
    audit_core_action(
        db, context=context, action="tenant.role.permissions.update", entity_type="role",
        entity_id=role.id,
        details={"target_tenant_id": tenant_id, "permission_names": permission_names},
    )
    return serialize_core_role(db, role)
