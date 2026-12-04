from fastapi import APIRouter, HTTPException
import requests
from pydantic import BaseModel
from passlib.context import CryptContext

from app import config
from app.database import open_con, open_arms_con
from app.utils import create_access_token

router = APIRouter()

pwd_context = CryptContext(schemes=["argon2", "bcrypt"], deprecated="auto")


class EmailRequest(BaseModel):
    email: str


class NitbTokenRequest(BaseModel):
    email: str
    nitb_session: str


def _find_arms_user(email: str):
    con, cur = open_arms_con()
    if type(con) is str:
        raise HTTPException(status_code=500, detail=str(cur))
    try:
        cur.execute(
            "SELECT user_id, user_name, user_login, role, user_status FROM users WHERE LOWER(user_login) = %s",
            (email.strip().lower(),),
        )
        user = cur.fetchone()
    finally:
        cur.close()
        con.close()
    if not user:
        raise HTTPException(status_code=404, detail="Invalid user")
    if user["user_status"] != "Active":
        raise HTTPException(status_code=403, detail="User account is inactive")
    return user


@router.post("/check-user")
def check_user(data: EmailRequest):
    user = _find_arms_user(data.email)
    return {"user_id": user["user_id"], "user_name": user["user_name"], "role": user["role"]}


@router.post("/nitb-token")
def issue_token_from_nitb(data: NitbTokenRequest):
    user = _find_arms_user(data.email)
    try:
        r = requests.get(
            f"{config.NITB_BASE}/dashboard",
            cookies={"ict_administration_session": data.nitb_session},
            allow_redirects=False,
            timeout=20,
        )
    except requests.RequestException:
        raise HTTPException(status_code=502, detail="Unable to reach NITB")
    if r.status_code != 200:
        raise HTTPException(status_code=401, detail="NITB session is not valid")
    token = create_access_token({"sub": user["user_login"], "role": user["role"]})
    return {"access_token": token, "token_type": "bearer", "user": user}


class TokenRequest(BaseModel):
    username: str
    password: str


@router.post("/token")
def issue_token(data: TokenRequest):
    con, cur = open_arms_con()

    if type(con) is str:
        raise HTTPException(status_code=500, detail=cur)

    # Fetch user from DB
    cur.execute(
        "SELECT user_id, user_name, user_login, user_pass, role, user_status FROM users WHERE LOWER(user_login) = %s and user_pass = %s",
        (data.username.strip().lower(), data.password)
    )
    user = cur.fetchone()

    

    # Validate user
    if not user:
        cur.close()
        con.close()
        raise HTTPException(status_code=401, detail="Invalid username or password")

    if user["user_status"] != "Active":
        cur.close()
        con.close()
        raise HTTPException(status_code=403, detail="User account is inactive")
    cur.execute(
        """
        SELECT f.function_name, f.btn_name, a.status
        FROM allowed_approvals AS a
        JOIN functions AS f ON f.id = a.function_id
        WHERE f.status = 'Active' AND a.status = 1 AND a.user_id = %s
        ORDER BY f.id;
        """,
        (user["user_id"],),
    )
    allowed_commands = cur.fetchall()
    Query = """
            Select settings.setting_name, user_settings.setting_value 
            from user_settings 
            join settings 
                on user_settings.setting_id = settings.id 
            where user_settings.user_id = %s;
            """
    cur.execute(Query, (user['user_id'],))
    setting_data = cur.fetchall()
    user_settings = {}
    for row in setting_data:
        user_settings[row['setting_name']] = row['setting_value']
    cur.close()
    con.close()
    # Create JWT
    token = create_access_token({
        "sub": user["user_login"],
        "role": user["role"]
    })

    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "user_id": user["user_id"],
            "user_name": user["user_name"],
            "user_login": user["user_login"],
            "role": user["role"],
            "user_status": user["user_status"],
        },
        "allowed_commands": allowed_commands,
        "user_settings":user_settings
    }
