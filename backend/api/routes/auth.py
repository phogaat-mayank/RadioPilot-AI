"""Authentication and multi-user account endpoints."""

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import AdminDep, UserDep
from auth.security import create_token_pair, hash_password, verify_password
from core.config import settings
from core.rate_limit import limiter
from database.session import get_session
from models.entities import AuditLog, User, UserRole
from repositories.radio import RadioRepository
from schemas.radio import (
    AdminUserCreate,
    AdminUserUpdate,
    ChangePasswordRequest,
    LoginRequest,
    RefreshTokenRequest,
    RegisterRequest,
    TokenPair,
    UserOut,
)

router = APIRouter(prefix="/auth", tags=["authentication"])


def _user_out(user: User) -> UserOut:
    """Serialize ORM User cleanly into UserOut."""
    role_str = user.role.value if hasattr(user.role, "value") else str(user.role)
    return UserOut(
        id=user.id,
        email=user.email,
        role=role_str,
        is_active=user.is_active,
        created_at=user.created_at,
    )


@router.post("/register", response_model=TokenPair, status_code=status.HTTP_201_CREATED)
@limiter.limit("10/minute")
async def register(request: Request, payload: RegisterRequest, session: AsyncSession = Depends(get_session)) -> TokenPair:
    """Create a new listener user account (viewer dashboard) and issue tokens."""
    repository = RadioRepository(session)
    if await repository.find_user(payload.email):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists")

    user = User(
        email=payload.email,
        password_hash=hash_password(payload.password),
        role=UserRole.VIEWER,
        is_active=True,
    )
    try:
        user = await repository.add_user(user)
    except IntegrityError as err:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists") from err

    session.add(AuditLog(category="auth", message=f"Registered account {user.email}", actor=user.email))
    await session.commit()

    access, refresh = create_token_pair(user.email)
    return TokenPair(access_token=access, refresh_token=refresh)


@router.post("/login", response_model=TokenPair)
@limiter.limit("10/minute")
async def login(request: Request, payload: LoginRequest, session: AsyncSession = Depends(get_session)) -> TokenPair:
    """Authenticate a user and issue rotation-ready token pair."""
    user = await RadioRepository(session).find_user(payload.email)
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account is disabled. Contact an admin.")
    access, refresh = create_token_pair(user.email)
    return TokenPair(access_token=access, refresh_token=refresh)


@router.get("/me", response_model=UserOut)
async def me(user: UserDep) -> UserOut:
    """Return the currently authenticated operator profile."""
    return _user_out(user)


@router.post("/change-password")
async def change_password(
    payload: ChangePasswordRequest,
    user: UserDep,
    session: AsyncSession = Depends(get_session),
) -> dict[str, str]:
    """Allow an authenticated user to change their own password."""
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect")
    user.password_hash = hash_password(payload.new_password)
    session.add(AuditLog(category="auth", message=f"Updated password for {user.email}", actor=user.email))
    await RadioRepository(session).update_user(user)
    return {"status": "password_updated"}


@router.post("/refresh", response_model=TokenPair)
async def refresh_session(payload: RefreshTokenRequest, session: AsyncSession = Depends(get_session)) -> TokenPair:
    """Exchange a valid refresh token for a fresh token pair."""
    try:
        raw_payload = jwt.decode(payload.refresh_token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        if raw_payload.get("type") != "refresh" or not raw_payload.get("sub"):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token type")
        email = str(raw_payload["sub"])
    except jwt.PyJWTError as err:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Expired or invalid refresh token") from err

    user = await RadioRepository(session).find_user(email)
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User account is inactive or missing")

    access, refresh = create_token_pair(user.email)
    return TokenPair(access_token=access, refresh_token=refresh)


@router.get("/users", response_model=list[UserOut])
async def list_users(
    _: AdminDep,
    session: AsyncSession = Depends(get_session),
) -> list[UserOut]:
    """List all registered accounts (admin only)."""
    users = await RadioRepository(session).list_users()
    return [_user_out(u) for u in users]


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user_account(
    payload: AdminUserCreate,
    admin_user: AdminDep,
    session: AsyncSession = Depends(get_session),
) -> UserOut:
    """Allow an admin to provision a user account with a specific role."""
    repository = RadioRepository(session)
    if await repository.find_user(payload.email):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists")

    user = User(
        email=payload.email,
        password_hash=hash_password(payload.password),
        role=UserRole(payload.role),
        is_active=payload.is_active,
    )
    try:
        user = await repository.add_user(user)
    except IntegrityError as err:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists") from err

    session.add(
        AuditLog(
            category="auth",
            message=f"Admin created user {user.email} ({payload.role})",
            actor=admin_user.email,
        )
    )
    await session.commit()
    return _user_out(user)


@router.patch("/users/{user_id}", response_model=UserOut)
async def update_user_account(
    user_id: int,
    payload: AdminUserUpdate,
    admin_user: AdminDep,
    session: AsyncSession = Depends(get_session),
) -> UserOut:
    """Update a user's role or active status (admin only)."""
    repository = RadioRepository(session)
    target = await repository.get_user(user_id)
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if target.id == admin_user.id:
        if payload.is_active is False:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot disable your own account")
        if payload.role is not None and payload.role != UserRole.ADMIN.value:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot remove your own admin role")

    was_active_admin = target.role == UserRole.ADMIN and target.is_active
    next_role = UserRole(payload.role) if payload.role is not None else target.role
    next_active = payload.is_active if payload.is_active is not None else target.is_active
    will_be_active_admin = next_role == UserRole.ADMIN and next_active
    if was_active_admin and not will_be_active_admin and await repository.count_active_admins() <= 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="At least one active admin must remain")

    target.role = next_role
    target.is_active = next_active
    session.add(
        AuditLog(
            category="auth",
            message=f"Updated account {target.email} (role={target.role.value}, active={target.is_active})",
            actor=admin_user.email,
        )
    )
    updated = await repository.update_user(target)
    return _user_out(updated)


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user_account(
    user_id: int,
    admin_user: AdminDep,
    session: AsyncSession = Depends(get_session),
) -> None:
    """Delete a non-self user account (admin only)."""
    repository = RadioRepository(session)
    target = await repository.get_user(user_id)
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if target.id == admin_user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot delete your own account")
    if target.role == UserRole.ADMIN and target.is_active and await repository.count_active_admins() <= 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="At least one active admin must remain")

    email = target.email
    await repository.delete_user(target)
    session.add(AuditLog(category="auth", message=f"Deleted account {email}", actor=admin_user.email))
    await session.commit()

