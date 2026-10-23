from contextlib import contextmanager
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query, Depends
from datetime import datetime
from pydantic import BaseModel

from app.auth import get_current_user
from app.database import open_arms_con


# 🔐 Protect entire router
router = APIRouter()


class ApproveUrlRequest(BaseModel):
    url: str


@router.get("/lists")
def get_lists_from_db():
    con, cur = open_arms_con()
    if isinstance(con, str):
        raise HTTPException(status_code=500, detail=cur)

    try:
        cur.execute("SELECT wp_id, weapon_type FROM weapon_types;")
        weapon_type_data = cur.fetchall()

        cur.execute("SELECT cal_id, caliber FROM calibers;")
        caliber_data = cur.fetchall()

        cur.execute("SELECT * FROM police_stations;")
        police_station_data = cur.fetchall()

        cur.execute("SELECT service_type_id, service_type FROM service_types;")
        service_type_data = cur.fetchall()

        cur.execute("SELECT cart_id, cartridge_value FROM cartridges;")
        cart_data = cur.fetchall()

        cur.execute("SELECT * FROM districts;")
        districts = cur.fetchall()

        cur.execute("SELECT * FROM tehsils;")
        tehsils = cur.fetchall()

        allowed_commands = []


        query = """
            SELECT * from functions
            WHERE status = 'Active';
        """
        cur.execute(query)
        cmd_data = cur.fetchall()
        allowed_commands = [
            {
                "function_name": row.get("function_name"),
                "btn_name": row.get("btn_name"),
                "status": row.get("status"),
            }
            for row in cmd_data
        ]

        return {
            "server_date": datetime.now().date().isoformat(),
            "weapon_type_data": weapon_type_data,
            "caliber_data": caliber_data,
            "police_station_data": police_station_data,
            "service_type_data": service_type_data,
            "cart_data": cart_data,
            "districts": districts,
            "district_names": [item.get("Dis_Name") for item in districts if item.get("Dis_Name")],
            "tehsils": tehsils,
            "tehsil_names": [item.get("Teh_name") for item in tehsils if item.get("Teh_name")],
            "allowed_commands": allowed_commands,
        }
    finally:
        cur.close()
        con.close()


@router.get("/")
def list_pending():
    con, cur = open_arms_con()
    if type(con) is str:
        raise HTTPException(status_code=500, detail=cur)

    cur.execute("""
        SELECT * 
        FROM approver_app.need_approvals 
        WHERE file_status = 'Pending' 
        ORDER BY id DESC;
    """)
    data = cur.fetchall()

    cur.close()
    con.close()
    return {"data": data}


@router.post("/approve/{id}")
def approve_request(id: int):
    con, cur = open_arms_con()

    cur.execute("SELECT url FROM need_approvals WHERE id = %s;", (id,))
    row = cur.fetchone()

    if not row:
        cur.close()
        con.close()
        raise HTTPException(status_code=404, detail="Record not found")

    result = approve(row["url"], "arms-approval")
    if not result or not result.get("success", True):
        cur.close()
        con.close()
        raise HTTPException(status_code=500, detail="NITB approval failed")

    cur.execute(
        "UPDATE need_approvals SET file_status='Approved', updated_at=%s WHERE id=%s;",
        (datetime.now(), id)
    )
    con.commit()

    cur.close()
    con.close()
    return {"status": "success", "message": f"Request {id} approved"}


@router.post("/approve-url")
def approve_url(payload: ApproveUrlRequest):
    result = approve(
        payload.url,
        "arms-approval",
        request_type="Renewal"
    )

    if not result["success"]:
        raise HTTPException(status_code=400, detail=result)

    return result


@router.post("/deliver/{id}")
def deliver_request(id: int):
    con, cur = open_arms_con()

    cur.execute("SELECT url FROM need_approvals WHERE id=%s;", (id,))
    row = cur.fetchone()

    if not row:
        cur.close()
        con.close()
        raise HTTPException(status_code=404, detail="Record not found")

    result = approve(row["url"], "arms-deliver")
    if not result or not result.get("success", True):
        cur.close()
        con.close()
        raise HTTPException(status_code=500, detail="NITB delivery failed")

    cur.execute(
        "UPDATE need_approvals SET file_status='Approved', updated_at=%s WHERE id=%s;",
        (datetime.now(), id)
    )
    con.commit()

    cur.close()
    con.close()
    return {"status": "success", "message": f"Request {id} delivered"}


@router.post("/approve-all")
def approve_all():
    con, cur = open_arms_con()

    cur.execute("SELECT url FROM need_approvals WHERE file_status='Pending';")
    rows = cur.fetchall()

    approved_count = 0
    for row in rows:
        result = approve(row["url"], "arms-approval")
        if result and result.get("success", True):
            approved_count += 1

    cur.execute(
        "UPDATE need_approvals SET file_status='Approved', updated_at=%s WHERE file_status='Pending';",
        (datetime.now(),)
    )
    con.commit()

    cur.close()
    con.close()
    return {"status": "success", "approved_count": approved_count}


@router.post("/trash/{id}")
def trash_request(id: int):
    con, cur = open_arms_con()

    cur.execute(
        "UPDATE need_approvals SET file_status='Ignored' WHERE id=%s;",
        (id,)
    )
    con.commit()

    cur.close()
    con.close()
    return {"status": "success", "message": f"Request {id} ignored"}


@router.post("/trash-all")
def trash_all():
    con, cur = open_arms_con()

    cur.execute(
        "UPDATE need_approvals SET file_status='Ignored' WHERE file_status='Pending';"
    )
    con.commit()

    cur.close()
    con.close()
    return {"status": "success", "message": "All pending requests ignored"}


@router.get("/report")
def generate_report(
    report_date1: str = Query(..., description="Start date YYYY-MM-DD"),
    report_date2: str = Query(..., description="End date YYYY-MM-DD")
):
    con, cur = open_arms_con()

    cur.execute(
        """
        SELECT url, cnic, name, license_no, request_type
        FROM need_approvals
        WHERE DATE(updated_at) BETWEEN %s AND %s;
        """,
        (report_date1, report_date2)
    )
    records = cur.fetchall()

    cur.close()
    con.close()
    return {"count": len(records), "data": records}


# ---------------------------------------------------------------------------
# Routes replacing direct DB access in operator_app.py (all require a JWT)
# ---------------------------------------------------------------------------

@contextmanager
def arms_db():
    con, cur = open_arms_con()
    if isinstance(con, str):
        raise HTTPException(status_code=500, detail=str(cur))
    try:
        yield con, cur
    except HTTPException:
        con.rollback()
        raise
    except Exception as e:
        con.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        cur.close()
        con.close()


class ChallanIn(BaseModel):
    applicant_name: Optional[str] = None
    cnic: Optional[str] = None
    license_no: Optional[str] = None
    request_type_id: int
    weapon_type_id: Optional[int] = None
    govt_fee: int
    misc_fee: int
    user_id: int
    remarks: Optional[str] = None


class IssueApplicationIn(BaseModel):
    user_id: int
    remarks: str


class NeedApprovalIn(BaseModel):
    applicant_id: int
    cnic: Optional[str] = None
    name: Optional[str] = None
    license_no: Optional[str] = None
    weapon_no: Optional[str] = None
    request_type: Optional[str] = None
    action: str = "Need approval"
    operator: str
    file_status: Optional[str] = None
    url: str


class NeedApprovalBatchIn(BaseModel):
    items: List[NeedApprovalIn]


class IdsIn(BaseModel):
    ids: List[int]


class TehsilDistrictIn(BaseModel):
    tehsil_name: str
    district_id: int


class DistrictProvinceIn(BaseModel):
    district_name: str
    province_id: int


@router.get("/allowed-commands")
def get_allowed_commands(user_id: int, _user=Depends(get_current_user)):
    with arms_db() as (con, cur):
        cur.execute(
            """
            SELECT f.function_name, f.btn_name, a.status
            FROM allowed_approvals AS a
            JOIN functions AS f ON f.id = a.function_id
            WHERE f.status = 'Active' AND a.status = 1 AND a.user_id = %s;
            """,
            (user_id,),
        )
        return {"data": cur.fetchall()}


@router.post("/challans")
def create_challan(payload: ChallanIn, _user=Depends(get_current_user)):
    with arms_db() as (con, cur):
        cur.execute(
            """
            INSERT INTO challans (applicant_name, cnic, license_no, request_type_id,
                                  weapon_type_id, govt_fee, misc_fee, user_id, remarks)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s);
            """,
            (payload.applicant_name, payload.cnic, payload.license_no, payload.request_type_id,
             payload.weapon_type_id, payload.govt_fee, payload.misc_fee, payload.user_id,
             payload.remarks),
        )
        con.commit()
        return {"status": "success", "challan_id": cur.lastrowid}


@router.get("/challans/exists")
def challan_exists(license_no: str, date: str = Query(..., description="YYYY-MM-DD"),
                   _user=Depends(get_current_user)):
    with arms_db() as (con, cur):
        cur.execute(
            "SELECT challan_id FROM challans WHERE license_no = %s AND DATE(created_at) = %s;",
            (license_no, date),
        )
        return {"exists": len(cur.fetchall()) > 0}


@router.get("/approved-applications")
def get_approved_applications(
    request_id: int,
    cnic: Optional[str] = None,
    name: Optional[str] = None,
    _user=Depends(get_current_user),
):
    if not cnic and not name:
        raise HTTPException(status_code=400, detail="cnic or name is required")

    query = """
        SELECT a.application_id, ap.name AS app_name, ap.cnic, c.caliber,
               wt.weapon_type, r.request_type, s.service_type
        FROM applications AS a
        JOIN applicants AS ap ON a.applicant_id = ap.applicant_id
        JOIN weapon_types AS wt ON a.weapon_type_id = wt.wp_id
        JOIN calibers AS c ON a.caliber_id = c.cal_id
        JOIN request_types AS r ON a.request_type_id = r.request_id
        JOIN service_types AS s ON a.service_type_id = s.service_type_id
        WHERE a.app_status_id = 4 AND r.request_id = %s AND """
    if cnic:
        query += "ap.cnic = %s"
        params = (request_id, cnic)
    else:
        query += "ap.name = %s"
        params = (request_id, name)

    with arms_db() as (con, cur):
        cur.execute(query, params)
        return {"data": cur.fetchall()}


@router.post("/applications/{application_id}/issue")
def issue_application(application_id: int, payload: IssueApplicationIn,
                      _user=Depends(get_current_user)):
    with arms_db() as (con, cur):
        cur.execute(
            "INSERT INTO applications_history (application_id, user_id, remarks) VALUES (%s, %s, %s);",
            (application_id, payload.user_id, payload.remarks),
        )
        cur.execute(
            "UPDATE applications SET app_status_id = 8 WHERE application_id = %s;",
            (application_id,),
        )
        con.commit()
        return {"status": "success"}


@router.post("/need-approvals")
def create_need_approvals(payload: NeedApprovalBatchIn, _user=Depends(get_current_user)):
    with arms_db() as (con, cur):
        cur.executemany(
            """
            INSERT INTO need_approvals (applicant_id, cnic, name, license_no, weapon_no,
                                        request_type, action, operator, file_status, url)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
            """,
            [
                (i.applicant_id, i.cnic, i.name, i.license_no, i.weapon_no,
                 i.request_type, i.action, i.operator, i.file_status, i.url)
                for i in payload.items
            ],
        )
        con.commit()
        return {"status": "success", "inserted": len(payload.items)}


@router.get("/need-approvals")
def list_need_approvals(_user=Depends(get_current_user)):
    with arms_db() as (con, cur):
        cur.execute("SELECT * FROM need_approvals WHERE file_status <> 'Approved';")
        return {"data": cur.fetchall()}


@router.post("/need-approvals/mark-approved")
def mark_need_approvals_approved(payload: IdsIn, _user=Depends(get_current_user)):
    if not payload.ids:
        return {"status": "success", "updated": 0}
    with arms_db() as (con, cur):
        placeholders = ",".join(["%s"] * len(payload.ids))
        cur.execute(
            f"UPDATE need_approvals SET file_status = 'Approved', updated_at = %s WHERE id IN ({placeholders});",
            (datetime.now(), *payload.ids),
        )
        con.commit()
        return {"status": "success", "updated": cur.rowcount}


@router.put("/tehsils/district")
def set_tehsil_district(payload: TehsilDistrictIn, _user=Depends(get_current_user)):
    with arms_db() as (con, cur):
        cur.execute(
            "UPDATE tehsils SET Dis_Id = %s WHERE Teh_name = %s;",
            (payload.district_id, payload.tehsil_name),
        )
        con.commit()
        return {"status": "success", "updated": cur.rowcount}


@router.put("/districts/province")
def set_district_province(payload: DistrictProvinceIn, _user=Depends(get_current_user)):
    with arms_db() as (con, cur):
        cur.execute(
            "UPDATE districts SET Pro_Id = %s WHERE Dis_Name = %s;",
            (payload.province_id, payload.district_name),
        )
        con.commit()
        return {"status": "success", "updated": cur.rowcount}
