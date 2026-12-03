from sqlalchemy import select
from sqlalchemy.orm import Session

from systutor.kernel.audit.models import AuditLog
from systutor.kernel.permissions.models import Permission, Role
from systutor.kernel.permissions.service import list_role_permission_names
from systutor.kernel.tenants.models import Branch, Tenant


def headers(client) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@example.com", "password": "ChangeMe123!"},
    )
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_platform_admin_creates_and_lists_tenant_atomically(
    client, db_session: Session, seeded_demo: dict[str, str]
) -> None:
    for name in [
        "configuracion.company.manage", "ventas.orders.manage", "gre.shipments.manage",
        "core.plugin.manage", "core.plugin.runtime.read", "core.platform.admin", "core.audit.read", "other.read",
    ]:
        if db_session.scalar(select(Permission).where(Permission.name == name)) is None:
            db_session.add(Permission(name=name, description=None))
    db_session.commit()
    response = client.post(
        "/api/v1/core/tenants",
        headers=headers(client),
        json={
            "name": "Acme", "slug": "acme", "domain": "ACME.EXAMPLE.COM/",
            "site_suffix": "ACME", "initial_user": {
                "name": "Acme Admin", "email": "acme@example.com", "password": "Secret123!",
            },
        },
    )
    assert response.status_code == 201
    payload = response.json()
    assert payload["domain"] == "acme.example.com"
    assert payload["user_count"] == 1
    assert payload["role_count"] == 1
    assert db_session.scalar(
        select(Branch).where(Branch.tenant_id == payload["id"], Branch.code == "MAIN")
    ) is not None
    role = db_session.scalar(
        select(Role).where(Role.tenant_id == payload["id"], Role.name == "tenant_admin")
    )
    assert role is not None
    assigned = list_role_permission_names(db_session, role_id=role.id)
    assert "core.auth.me" in assigned
    assert "core.plugin.runtime.read" in assigned
    assert "core.users.read" not in assigned
    assert "core.roles.read" not in assigned
    assert "core.branches.read" not in assigned
    assert "configuracion.company.manage" in assigned
    assert "ventas.orders.manage" in assigned
    assert "gre.shipments.manage" in assigned
    assert "core.platform.admin" not in assigned
    assert "core.plugin.manage" not in assigned
    assert "core.audit.read" not in assigned
    assert "other.read" not in assigned
    assert assigned == sorted(assigned)
    audit = db_session.scalar(select(AuditLog).where(AuditLog.entity_id == payload["id"]))
    assert audit is not None
    listed = client.get("/api/v1/core/tenants?search=acme", headers=headers(client))
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [payload["id"]]


def test_current_tenant_cannot_be_disabled(client, seeded_demo: dict[str, str]) -> None:
    response = client.post(
        f"/api/v1/core/tenants/{seeded_demo['tenant_id']}/disable", headers=headers(client)
    )
    assert response.status_code == 400


def test_tenant_routes_require_platform_permission(
    client, db_session: Session, seeded_demo
) -> None:
    tenant = db_session.get(Tenant, seeded_demo["tenant_id"])
    assert tenant is not None
    response = client.get("/api/v1/core/tenants")
    assert response.status_code == 401
