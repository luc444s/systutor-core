from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from systutor.api.deps import get_db_session
from systutor.api.v1.core.common import (
    build_action_context,
    handle_integrity_error,
    tenant_not_found,
)
from systutor.api.v1.core.schemas import (
    CoreRoleRead,
    CoreTenantCreateRequest,
    CoreTenantRead,
    CoreUserCreateRequest,
    CoreUserRead,
    TenantRoleAssignmentRequest,
    TenantRolePermissionsRequest,
)
from systutor.api.v1.core.services.tenants import (
    assign_tenant_user_roles,
    create_tenant,
    create_tenant_user,
    get_tenant,
    list_tenant_roles,
    list_tenant_users,
    list_tenants,
    set_tenant_active,
    update_tenant_role_permissions,
)
from systutor.kernel.auth.dependencies import get_current_tenant_context, require_permission
from systutor.kernel.auth.models import User
from systutor.kernel.tenants.context import TenantContext

router = APIRouter(prefix="/core/tenants", tags=["core"])
DB = Depends(get_db_session)
CONTEXT = Depends(get_current_tenant_context)
PLATFORM_ADMIN = Depends(require_permission("core.platform.admin"))


def _ensure_tenant(db: Session, tenant_id: str):
    tenant = get_tenant(db, tenant_id)
    if tenant is None:
        raise tenant_not_found("Tenant")
    return tenant


def _run_tenant_provisioners(
    request: Request, db: Session, tenant_id: str, created_by: str
) -> None:
    runtime = getattr(request.app.state, "plugin_runtime", None)
    if runtime is None:
        return
    for plugin in runtime.list_results():
        registration = plugin.registration
        if plugin.status != "enabled" or registration is None:
            continue
        provisioner = registration.metadata.get("tenant_provisioner")
        if callable(provisioner):
            provisioner(db=db, tenant_id=tenant_id, created_by=created_by)


@router.get("", response_model=list[CoreTenantRead])
def get_tenants(
    search: str | None = Query(default=None, max_length=255), db: Session = DB,
    _: TenantContext = CONTEXT, __: User = PLATFORM_ADMIN,
) -> list[CoreTenantRead]:
    return [CoreTenantRead.model_validate(item) for item in list_tenants(db, search=search)]


@router.post("", response_model=CoreTenantRead, status_code=status.HTTP_201_CREATED)
def post_tenant(
    payload: CoreTenantCreateRequest, request: Request, db: Session = DB,
    context: TenantContext = CONTEXT, actor: User = PLATFORM_ADMIN,
) -> CoreTenantRead:
    try:
        item = create_tenant(
            db, name=payload.name, slug=payload.slug, domain=payload.domain,
            site_suffix=payload.site_suffix,
            initial_user=payload.initial_user.model_dump() if payload.initial_user else None,
            context=build_action_context(request, context),
        )
        created_by = actor.id
        if payload.initial_user is not None:
            target_user = db.scalar(
                select(User).where(
                    User.tenant_id == item["id"],
                    User.email == payload.initial_user.email.strip().lower(),
                )
            )
            if target_user is not None:
                created_by = target_user.id
        _run_tenant_provisioners(request, db, str(item["id"]), created_by)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise handle_integrity_error(exc) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CoreTenantRead.model_validate(item)


def _set_active(
    tenant_id: str, active: bool, request: Request, db: Session, context: TenantContext,
) -> CoreTenantRead:
    if not active and tenant_id == context.current_tenant_id:
        raise HTTPException(status_code=400, detail="Current tenant cannot be disabled")
    item = set_tenant_active(
        db, tenant=_ensure_tenant(db, tenant_id), active=active,
        context=build_action_context(request, context),
    )
    db.commit()
    return CoreTenantRead.model_validate(item)


@router.post("/{tenant_id}/enable", response_model=CoreTenantRead)
def enable_tenant(tenant_id: str, request: Request, db: Session = DB,
                  context: TenantContext = CONTEXT, _: User = PLATFORM_ADMIN) -> CoreTenantRead:
    return _set_active(tenant_id, True, request, db, context)


@router.post("/{tenant_id}/disable", response_model=CoreTenantRead)
def disable_tenant(tenant_id: str, request: Request, db: Session = DB,
                   context: TenantContext = CONTEXT, _: User = PLATFORM_ADMIN) -> CoreTenantRead:
    return _set_active(tenant_id, False, request, db, context)


@router.get("/{tenant_id}/users", response_model=list[CoreUserRead])
def get_users(tenant_id: str, db: Session = DB, _: TenantContext = CONTEXT,
              __: User = PLATFORM_ADMIN) -> list[CoreUserRead]:
    _ensure_tenant(db, tenant_id)
    return [CoreUserRead.model_validate(item) for item in list_tenant_users(db, tenant_id)]


@router.post("/{tenant_id}/users", response_model=CoreUserRead, status_code=201)
def post_user(tenant_id: str, payload: CoreUserCreateRequest, request: Request,
              db: Session = DB, context: TenantContext = CONTEXT,
              _: User = PLATFORM_ADMIN) -> CoreUserRead:
    _ensure_tenant(db, tenant_id)
    try:
        item = create_tenant_user(
            db, tenant_id=tenant_id, name=payload.name, email=payload.email,
            password=payload.password, role_ids=payload.role_ids,
            context=build_action_context(request, context),
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise handle_integrity_error(exc) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CoreUserRead.model_validate(item)


@router.put("/{tenant_id}/users/{user_id}/roles", response_model=CoreUserRead)
def put_user_roles(tenant_id: str, user_id: str, payload: TenantRoleAssignmentRequest,
                   request: Request, db: Session = DB, context: TenantContext = CONTEXT,
                   _: User = PLATFORM_ADMIN) -> CoreUserRead:
    _ensure_tenant(db, tenant_id)
    try:
        item = assign_tenant_user_roles(
            db, tenant_id=tenant_id, user_id=user_id, role_ids=payload.role_ids,
            context=build_action_context(request, context),
        )
        if item is None:
            raise tenant_not_found("User")
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CoreUserRead.model_validate(item)


@router.get("/{tenant_id}/roles", response_model=list[CoreRoleRead])
def get_roles(tenant_id: str, db: Session = DB, _: TenantContext = CONTEXT,
              __: User = PLATFORM_ADMIN) -> list[CoreRoleRead]:
    _ensure_tenant(db, tenant_id)
    return [CoreRoleRead.model_validate(item) for item in list_tenant_roles(db, tenant_id)]


@router.put("/{tenant_id}/roles/{role_id}/permissions", response_model=CoreRoleRead)
def put_role_permissions(tenant_id: str, role_id: str, payload: TenantRolePermissionsRequest,
                         request: Request, db: Session = DB, context: TenantContext = CONTEXT,
                         _: User = PLATFORM_ADMIN) -> CoreRoleRead:
    _ensure_tenant(db, tenant_id)
    try:
        item = update_tenant_role_permissions(
            db, tenant_id=tenant_id, role_id=role_id,
            permission_names=payload.permission_names,
            context=build_action_context(request, context),
        )
        if item is None:
            raise tenant_not_found("Role")
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CoreRoleRead.model_validate(item)
