from fastapi import APIRouter

from app.services.longterm_checklist import longterm_checklist

router = APIRouter()


@router.get("/")
async def get_scorecard():
    """Long-term checklist forward test: monthly cohorts, top band vs the rest."""
    return await longterm_checklist.scorecard()


@router.post("/run")
async def run_now():
    """Log this month's cohort if due, and advance open entries."""
    await longterm_checklist.monthly_cycle()
    return {"ok": True}
