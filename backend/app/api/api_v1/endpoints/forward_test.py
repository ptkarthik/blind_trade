from fastapi import APIRouter

from app.services.forward_test import forward_tester

router = APIRouter()


@router.get("/")
async def get_scorecard():
    """Forward-test scorecard for the swing checklist model (live results vs the backtest)."""
    return await forward_tester.scorecard()


@router.post("/update")
async def update_now():
    """Advance pending/open forward-test entries from the latest daily bars."""
    return await forward_tester.update_all()
