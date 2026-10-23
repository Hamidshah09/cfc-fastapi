from contextlib import contextmanager
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.auth import get_current_user
from app.database import open_con

router = APIRouter()

USER_FIELDS = {
    "ID": "user_id",
    "User Name": "user_name",
    "User Login": "user_login",
    "Role": "role",
}


class UserWrite(BaseModel):
    user_name: str = Field(min_length=1, max_length=45)
    user_login: str = Field(min_length=1, max_length=45)
    password: Optional[str] = Field(default=None, max_length=45)
    role: str = Field(min_length=1, max_length=15)
    user_status: str = Field(min_length=1, max_length=8)
    user_type: str = Field(min_length=1, max_length=15)
    main_user_id: Optional[int] = None
    permissions: dict[str, bool] = Field(default_factory=dict)


@contextmanager
def user_db():
    con, cur = open_con()
    if isinstance(con, str):
        raise HTTPException(status_code=500, detail=str(cur))
    try:
        yield con, cur
    except Exception:
        con.rollback()
        raise
    finally:
        cur.close()
        con.close()


def require_admin(user=Depends(get_current_user)):
    if str(user.get("role", "")).casefold() != "admin":
        raise HTTPException(status_code=403, detail="Administrator access required")
    return user


def _actor_id(cur, user):
    cur.execute(
        "SELECT user_id FROM users WHERE LOWER(user_login) = LOWER(%s) LIMIT 1",
        (user.get("sub", ""),),
    )
    actor = cur.fetchone()
    return actor["user_id"] if actor else None


def _validate_user_type(user_type: str, main_user_id: Optional[int], user_id=None):
    if user_type not in ("Main User", "Temporary User"):
        raise HTTPException(status_code=400, detail="Invalid user type")
    if user_type == "Main User":
        return user_id
    if main_user_id is None:
        raise HTTPException(status_code=400, detail="A main user is required for temporary users")
    return main_user_id


def _validate_main_user(cur, user_type: str, main_user_id: Optional[int], user_id=None):
    resolved_main_user_id = _validate_user_type(user_type, main_user_id, user_id)
    if user_type == "Temporary User":
        if main_user_id == user_id:
            raise HTTPException(status_code=400, detail="A user cannot be their own main user")
        cur.execute(
            "SELECT user_id FROM users WHERE user_id = %s AND user_type = 'Main User'",
            (resolved_main_user_id,),
        )
        if not cur.fetchone():
            raise HTTPException(status_code=400, detail="Selected main user does not exist")
    return resolved_main_user_id


def _validate_permissions(cur, permissions):
    cur.execute("SELECT id, btn_name FROM functions WHERE status = 'Active'")
    functions = cur.fetchall()
    function_ids = {row["btn_name"]: row["id"] for row in functions}
    unknown = set(permissions) - set(function_ids)
    if unknown:
        raise HTTPException(status_code=400, detail="One or more permissions are invalid")
    return functions, function_ids


def _save_permissions(cur, user_id, permissions, functions, function_ids):
    for function in functions:
        btn_name = function["btn_name"]
        status = int(permissions.get(btn_name, False))
        cur.execute(
            "SELECT approvals_id FROM allowed_approvals WHERE user_id = %s AND function_id = %s LIMIT 1",
            (user_id, function_ids[btn_name]),
        )
        existing = cur.fetchone()
        if existing:
            cur.execute(
                "UPDATE allowed_approvals SET status = %s WHERE user_id = %s AND function_id = %s",
                (status, user_id, function_ids[btn_name]),
            )
        else:
            cur.execute(
                "INSERT INTO allowed_approvals (status, user_id, function_id) VALUES (%s, %s, %s)",
                (status, user_id, function_ids[btn_name]),
            )


def _write_history(cur, actor_id, remarks):
    cur.execute(
        "INSERT INTO users_history (user_id, remarks) VALUES (%s, %s)",
        (actor_id, remarks[:100]),
    )


@router.get("/options")
def get_user_options(_user=Depends(require_admin)):
    with user_db() as (_, cur):
        cur.execute(
            "SELECT user_id, user_name FROM users WHERE user_type = 'Main User' ORDER BY user_name"
        )
        main_users = cur.fetchall()
        cur.execute(
            "SELECT id, function_name, btn_name FROM functions WHERE status = 'Active' ORDER BY id"
        )
        functions = cur.fetchall()
        return {"main_users": main_users, "functions": functions}


@router.get("")
def list_users(
    field: Optional[str] = Query(default=None),
    value: Optional[str] = Query(default=None),
    _user=Depends(require_admin),
):
    query = (
        "SELECT user_id, user_name, user_login, role, user_status, user_type, "
        "main_user_id, created_on FROM users"
    )
    params = []
    if value:
        if field == "Created on":
            dates = value.split()
            try:
                parsed_dates = [date.fromisoformat(item) for item in dates]
            except ValueError:
                raise HTTPException(status_code=400, detail="Created on must use YYYY-MM-DD")
            if len(parsed_dates) == 1:
                query += " WHERE DATE(created_on) = %s"
                params.append(parsed_dates[0])
            elif len(parsed_dates) == 2:
                query += " WHERE DATE(created_on) BETWEEN %s AND %s"
                params.extend(parsed_dates)
            else:
                raise HTTPException(status_code=400, detail="Provide one date or a start and end date")
        elif field == "ID":
            try:
                user_id = int(value)
            except ValueError:
                raise HTTPException(status_code=400, detail="ID must be a number")
            query += " WHERE user_id = %s"
            params.append(user_id)
        elif field in USER_FIELDS:
            query += f" WHERE {USER_FIELDS[field]} LIKE %s"
            params.append(f"%{value}%")
        else:
            raise HTTPException(status_code=400, detail="Invalid search field")
    query += " ORDER BY user_id DESC LIMIT 200"
    with user_db() as (_, cur):
        cur.execute(query, params)
        return {"data": cur.fetchall()}


@router.get("/{user_id}")
def get_user(user_id: int, _user=Depends(require_admin)):
    with user_db() as (_, cur):
        cur.execute(
            """
            SELECT user_id, user_name, user_login, role, user_status,
                   user_type, main_user_id, created_on
            FROM users WHERE user_id = %s
            """,
            (user_id,),
        )
        user = cur.fetchone()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        cur.execute(
            """
            SELECT f.btn_name, a.status
            FROM allowed_approvals AS a
            JOIN functions AS f ON f.id = a.function_id
            WHERE f.status = 'Active' AND a.user_id = %s
            """,
            (user_id,),
        )
        permissions = {row["btn_name"]: bool(row["status"]) for row in cur.fetchall()}
        return {"user": user, "permissions": permissions}


@router.post("", status_code=201)
def create_user(data: UserWrite, user=Depends(require_admin)):
    login = data.user_login.strip().lower()
    if not login or not data.user_name.strip():
        raise HTTPException(status_code=400, detail="Name and login are required")
    if not data.password:
        raise HTTPException(status_code=400, detail="Password is required")
    if data.role not in ("Admin", "Operator", "Approver"):
        raise HTTPException(status_code=400, detail="Invalid role")
    if data.user_status not in ("Active", "Deactive", "New"):
        raise HTTPException(status_code=400, detail="Invalid user status")

    with user_db() as (con, cur):
        cur.execute("SELECT user_id FROM users WHERE LOWER(user_login) = %s", (login,))
        if cur.fetchone():
            raise HTTPException(status_code=409, detail=f"User already created on {login}")
        main_user_id = _validate_main_user(
            cur, data.user_type, data.main_user_id
        )
        functions, function_ids = _validate_permissions(cur, data.permissions)
        actor_id = _actor_id(cur, user)
        cur.execute(
            """
            INSERT INTO users
                (user_type, main_user_id, user_name, user_login, user_pass,
                 role, user_status, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                data.user_type,
                main_user_id,
                data.user_name.strip(),
                login,
                data.password,
                data.role,
                data.user_status,
                actor_id,
            ),
        )
        new_user_id = cur.lastrowid
        if data.user_type == "Main User":
            cur.execute(
                "UPDATE users SET main_user_id = %s WHERE user_id = %s",
                (new_user_id, new_user_id),
            )
        _save_permissions(cur, new_user_id, data.permissions, functions, function_ids)
        _write_history(cur, actor_id, f"User '{data.user_name.strip()}' Created")
        con.commit()
        return {"user_id": new_user_id, "message": "User created"}


@router.put("/{user_id}")
def update_user(user_id: int, data: UserWrite, user=Depends(require_admin)):
    login = data.user_login.strip().lower()
    if not login or not data.user_name.strip():
        raise HTTPException(status_code=400, detail="Name and login are required")
    if data.role not in ("Admin", "Operator", "Approver"):
        raise HTTPException(status_code=400, detail="Invalid role")
    if data.user_status not in ("Active", "Deactive", "New"):
        raise HTTPException(status_code=400, detail="Invalid user status")

    with user_db() as (con, cur):
        cur.execute(
            """
            SELECT user_name, user_login, role, user_status, user_type, main_user_id
            FROM users WHERE user_id = %s
            """,
            (user_id,),
        )
        current = cur.fetchone()
        if not current:
            raise HTTPException(status_code=404, detail="User not found")
        cur.execute(
            "SELECT user_id FROM users WHERE LOWER(user_login) = %s AND user_id <> %s",
            (login, user_id),
        )
        if cur.fetchone():
            raise HTTPException(status_code=409, detail=f"User already created on {login}")

        main_user_id = _validate_main_user(
            cur, data.user_type, data.main_user_id, user_id
        )
        functions, function_ids = _validate_permissions(cur, data.permissions)
        fields = (
            ("user_name", data.user_name.strip()),
            ("user_login", login),
            ("role", data.role),
            ("user_status", data.user_status),
            ("user_type", data.user_type),
            ("main_user_id", main_user_id),
        )
        changes = [
            f"{key} changed"
            for key, value in fields
            if current[key] != value
        ]
        assignments = ", ".join(f"{key} = %s" for key, _ in fields)
        values = [value for _, value in fields]
        if data.password:
            assignments += ", user_pass = %s"
            values.append(data.password)
            changes.append("User Password reset")
        values.append(user_id)
        cur.execute(
            f"UPDATE users SET {assignments} WHERE user_id = %s",
            values,
        )
        _save_permissions(cur, user_id, data.permissions, functions, function_ids)
        if changes:
            _write_history(cur, _actor_id(cur, user), "; ".join(changes))
        con.commit()
        return {"message": "User updated"}


@router.delete("/{user_id}")
def delete_user(user_id: int, user=Depends(require_admin)):
    with user_db() as (con, cur):
        cur.execute(
            "SELECT user_name, user_type FROM users WHERE user_id = %s",
            (user_id,),
        )
        target = cur.fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="User not found")
        if target["user_type"] == "Main User":
            cur.execute(
                "SELECT user_id FROM users WHERE main_user_id = %s AND user_id <> %s LIMIT 1",
                (user_id, user_id),
            )
            if cur.fetchone():
                raise HTTPException(
                    status_code=409,
                    detail="Cannot delete a main user who has temporary users",
                )
        actor_id = _actor_id(cur, user)
        cur.execute("DELETE FROM allowed_approvals WHERE user_id = %s", (user_id,))
        cur.execute("DELETE FROM commands WHERE user_id = %s", (user_id,))
        cur.execute("DELETE FROM users WHERE user_id = %s", (user_id,))
        _write_history(
            cur,
            actor_id,
            f"User '{target['user_name']}' Deleted",
        )
        con.commit()
        return {"message": "User deleted"}
