from fastapi import APIRouter, HTTPException
from app.services.market_data import market_service
from sqlalchemy import select
from app.db.session import AsyncSessionLocal
from app.models.job import Job
from typing import Optional

router = APIRouter()

# Routes Zerodha's browser redirect lands on. It carries no app login token,
# so these must NOT sit behind the auth lock (see api.py).
public_router = APIRouter()

@router.get("/status")
async def get_market_status(job_type: Optional[str] = None):
    """
    Get current market status + latest job progress for the Hub.
    """
    market_data = await market_service.get_market_status()
    
    # [V11 RESTORED] Dashboard-to-Engine Bridge
    if job_type:
        async with AsyncSessionLocal() as session:
            # Step 1: Find the latest job ID to avoid scanning/deserializing huge JSON blobs for multiple rows
            id_query = select(Job.id).where(Job.type == job_type).order_by(Job.created_at.desc()).limit(1)
            id_result = await session.execute(id_query)
            job_id = id_result.scalar()
            
            if job_id:
                from sqlalchemy import func
                row_query = select(
                    Job.id,
                    Job.status,
                    func.json_extract(Job.result, '$.progress').label("progress"),
                    func.json_extract(Job.result, '$.total_steps').label("total_steps"),
                    func.json_extract(Job.result, '$.status_msg').label("status_msg")
                ).where(Job.id == job_id)
                
                row_result = await session.execute(row_query)
                row = row_result.first()
                if row:
                    market_data["latest_job"] = {
                        "id": row.id,
                        "status": row.status,
                        "progress": row.progress or 0,
                        "total": row.total_steps or 0,
                        "status_msg": row.status_msg or ""
                    }
    
    return market_data

@router.get("/live/{symbol}")
async def get_live_price(symbol: str):
    """
    Get live price for a specific stock.
    """
    data = await market_service.get_live_price(symbol)
    if not data:
        raise HTTPException(status_code=404, detail="Stock not found")
    return data

@router.get("/search")
async def search_stocks(q: str):
    """
    Search for stocks by symbol or name.
    """
    if len(q) < 3:
        return []
    results = await market_service.search_symbols(q)
    return results

@router.get("/kite/status")
async def get_kite_status():
    """Returns Kite Connect connection status and login URL if needed."""
    from app.services.kite_data import kite_data
    return kite_data.get_status()

@router.post("/kite/login")
async def trigger_kite_login():
    """Re-initializes Kite Connect and returns login URL."""
    from app.services.kite_data import kite_data
    await kite_data.initialize()
    return kite_data.get_status()

@public_router.get("/kite/callback")
async def kite_callback(request_token: str = "", status: str = ""):
    """
    OAuth callback for Kite Connect. Set the Redirect URL of your app on
    https://developers.kite.trade to:  http://127.0.0.1:8012/api/v1/market/kite/callback
    """
    import asyncio as _asyncio
    from app.services.kite_data import kite_data
    from fastapi.responses import HTMLResponse

    dashboard = "http://localhost:5173/"
    ok = False
    if request_token and kite_data._kite is not None:
        ok = await _asyncio.to_thread(kite_data._process_login, request_token)

    if ok:
        return HTMLResponse(content=f"""
        <html><head><meta http-equiv="refresh" content="2;url={dashboard}"></head>
        <body style="font-family:Inter,sans-serif;text-align:center;padding:60px;background:#0a0a0a;color:#00ff88">
        <h1>&#10003; Kite Login Successful!</h1>
        <p>Taking you back to the dashboard...</p>
        <p><a style="color:#8ab4ff" href="{dashboard}">Go now</a></p>
        </body></html>""")

    reason = ("Kite API key/secret are not set in the backend .env file" if kite_data._kite is None
              else "Zerodha did not return a valid login token (login cancelled or expired). Try again.")
    return HTMLResponse(status_code=400, content=f"""
        <html><body style="font-family:Inter,sans-serif;text-align:center;padding:60px;background:#0a0a0a;color:#ff4444">
        <h1>&#10007; Kite Login Failed</h1>
        <p>{reason}</p>
        <p>Details are in the "Blind Trade Backend API" window.</p>
        <p><a style="color:#8ab4ff" href="{dashboard}">Back to dashboard</a></p>
        </body></html>""")

import asyncio
@router.post("/macro-sync")
async def trigger_macro_sync():
    """Trigger background sync for 1D and 1H historical data via Kite."""
    from app.services.macro_cache import macro_cache
    if macro_cache.is_syncing:
        return {"status": "already_syncing", "message": "Macro Cache Sync is already running in the background."}
    
    asyncio.create_task(macro_cache.sync_cache())
    return {"status": "started", "message": "Macro Cache Sync started in the background. Check backend logs for progress."}
