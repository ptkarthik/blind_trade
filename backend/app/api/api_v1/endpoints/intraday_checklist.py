from fastapi import APIRouter

from app.services.intraday_checklist import intraday_checklist

router = APIRouter()


@router.get("/")
async def get_scorecard():
    """Today's intraday checklist events and the intraday forward-test scorecard."""
    return await intraday_checklist.scorecard()


@router.post("/scan")
async def scan_now():
    """Run the intraday checklist scan now (also runs every 15 minutes, 10:01-13:46 IST)."""
    events = await intraday_checklist.scan()
    return {"events": len(events), "signals": sum(1 for e in events if e["is_signal"])}


@router.post("/update")
async def update_now():
    await intraday_checklist.update()
    return {"ok": True}
