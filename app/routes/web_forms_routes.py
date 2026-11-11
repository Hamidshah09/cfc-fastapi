from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter()

WEB_FORMS_DIR = Path(__file__).resolve().parent.parent / "web_forms"


@router.get("/check-in-nitb")
def nitb_form():
    return FileResponse(WEB_FORMS_DIR / "check_in_nitb.html")


@router.get("/check-in-other-district")
def other_district_form():
    return FileResponse(WEB_FORMS_DIR / "check_in_other_district.html")
