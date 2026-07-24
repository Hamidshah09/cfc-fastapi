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
