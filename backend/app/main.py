from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from app.core.config import settings
from app.api.api_v1.api import api_router
from app.services.market_data import market_service

import os
# PROXY BYPASS (Fix for N/A values and Connectivity issues)
os.environ['NO_PROXY'] = '*'
os.environ['HTTP_PROXY'] = ''
os.environ['HTTPS_PROXY'] = ''
import socket
# Phase 97: Global socket timeout to prevent hanging threads from network data
socket.setdefaulttimeout(15.0)

import sys
import io
import logging
from logging.handlers import RotatingFileHandler

# --- Setup FastAPI System Logger ---
_log_dir = os.path.join(os.getcwd(), "logs")
if not os.path.exists(_log_dir):
    os.makedirs(_log_dir)

fastapi_logger = logging.getLogger("uvicorn.error")
fastapi_logger.setLevel(logging.INFO)

if not any(isinstance(h, RotatingFileHandler) for h in fastapi_logger.handlers):
    _fastapi_log_file = os.path.join(_log_dir, "fastapi_system.log")
    _handler = RotatingFileHandler(_fastapi_log_file, maxBytes=50*1024*1024, backupCount=5, encoding='utf-8')
    _formatter = logging.Formatter('[%(asctime)s] [%(levelname)s] %(message)s', '%H:%M:%S')
    _handler.setFormatter(_formatter)
    fastapi_logger.addHandler(_handler)

if sys.platform == "win32":
    try:
        if hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8')
        if hasattr(sys.stderr, 'reconfigure'):
            sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')

print(f"DEBUG: sys.path: {sys.path}")
print(f"DEBUG: __file__: {__file__}")

app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url=f"{settings.API_V1_STR}/openapi.json"
)


@app.on_event("startup")
async def startup_event():
    # 1. Initialize Market Service
    await market_service.initialize()
    
    # 2. Ensure Database Tables exist
    from app.db.session import engine
    from app.models.job import Base
    # Import all models to ensure they are registered with Base.metadata
    from app.models.job import Job
    from app.models.papertrade import PaperTrade, Account
    from app.models.swing_trade import SwingTrade
    from app.models.forward_trade import ForwardTrade  # noqa: F401  (swing model forward test)
    from app.models.intraday_forward_trade import IntradayForwardTrade  # noqa: F401  (intraday forward test)
    from app.models.longterm_forward_trade import LongTermForwardTrade  # noqa: F401  (long-term forward test)
    from app.models.scan_snapshot import ScanSnapshot
    from app.models.trap_pattern import TrapPattern
    from app.models.trade_alert import TradeAlert
    from app.models.user import User
    
    async with engine.begin() as conn:
        # This will create tables if they don't exist
        await conn.run_sync(Base.metadata.create_all)
    
    # 3. Synchronize TradeManager from DB
    from app.services.trade_manager import trade_manager
    await trade_manager.sync_from_db()
    
    # Sync Portfolio Engine state with active trades
    from app.services.portfolio_engine import portfolio_engine
    portfolio_engine.sync_active_positions(trade_manager.active_trades)
    
    # 4. Cleanup disabled in API tier
    # Background Runner is now handled by external Worker process (app.worker.worker_main)
    # The worker has its own Zombie Job Reaper, so the API should not touch job states on reload.
            
    # Background Runner is now handled by external Worker process (app.worker.worker_main)
    print("API Startup Complete. Background Jobs System Ready.")

    # 5. Start Live Monitor Scheduler & Automated Scans
    try:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
        import pytz
        from app.services.live_monitor import live_monitor
        from app.services.position_manager import position_manager
        from app.services.kite_data import kite_data
        from app.services.automated_scans import automated_scans_service
        
        ist = pytz.timezone('Asia/Kolkata')
        scheduler = AsyncIOScheduler(timezone=ist)
        
        # 15-Minute Intraday Market Guard
        scheduler.add_job(live_monitor.run_intraday_check, 'cron', day_of_week='mon-fri', hour='9-15', minute='*/15')
        # 15-Minute Guardian Loop (for trailing stops)
        scheduler.add_job(position_manager.run_evaluation_cycle, 'cron', day_of_week='mon-fri', hour='9-15', minute='2,17,32,47')
        # Hourly Deep Scan and Summary Push
        scheduler.add_job(position_manager.run_hourly_deep_scan, 'cron', day_of_week='mon-fri', hour='9-15', minute='0')
        # Automated Kite Pre-Market Login (07:00 AM)
        scheduler.add_job(kite_data.initialize, 'cron', day_of_week='mon-fri', hour=7, minute=0)
        # Forward test of the swing checklist model: entries at the open, exits on daily bars
        from app.services.forward_test import forward_tester
        scheduler.add_job(forward_tester.update_all, 'cron', day_of_week='mon-fri', hour='9-15', minute=20)
        scheduler.add_job(forward_tester.update_all, 'cron', day_of_week='mon-fri', hour=15, minute=45)
        # Intraday checklist: score opening-range events just after each 15-min bar closes
        # (signal bars 9:45-13:30), then keep the forward test current until the close.
        from app.services.intraday_checklist import intraday_checklist
        scheduler.add_job(intraday_checklist.scan, 'cron', day_of_week='mon-fri', hour='10-13', minute='1,16,31,46',
                          max_instances=1, coalesce=True)
        scheduler.add_job(intraday_checklist.update, 'cron', day_of_week='mon-fri', hour='14-15', minute='5,35',
                          max_instances=1, coalesce=True)
        # Long-term checklist forward test: new monthly cohort + daily mark-to-market after the close
        from app.services.longterm_checklist import longterm_checklist
        scheduler.add_job(longterm_checklist.monthly_cycle, 'cron', day_of_week='mon-fri', hour=16, minute=0,
                          max_instances=1, coalesce=True)
        # Restore today's Kite session (and open the :5000 login callback) right away,
        # in the background so a slow Zerodha check never delays API startup.
        import asyncio as _asyncio
        async def _kite_then_forward_test():
            await kite_data.initialize()
            try:
                await forward_tester.update_all()  # catch up on anything missed while the app was off
                await longterm_checklist.monthly_cycle()
            except Exception as e:
                print(f"Forward test catch-up failed: {e}")
        _asyncio.create_task(_kite_then_forward_test())
        
        # ==========================================
        # 🤖 FULLY AUTOMATED TRADING SCANS (IST)
        # ==========================================
        # 1. Morning Momentum (09:35 AM)
        scheduler.add_job(automated_scans_service.trigger_scheduled_scan, 'cron', args=["intraday", "Morning Momentum"], day_of_week='mon-fri', hour=9, minute=35)
        # 2. Afternoon Thrust (13:30 PM)
        scheduler.add_job(automated_scans_service.trigger_scheduled_scan, 'cron', args=["intraday", "Afternoon Thrust"], day_of_week='mon-fri', hour=13, minute=30)
        # 3. EOD Breakout Catcher (15:10 PM)
        scheduler.add_job(automated_scans_service.trigger_scheduled_scan, 'cron', args=["swing_scan", "EOD Breakout Catcher"], day_of_week='mon-fri', hour=15, minute=10)
        # 4. Deep Night Audit (18:30 PM)
        scheduler.add_job(automated_scans_service.trigger_scheduled_scan, 'cron', args=["swing_scan", "Deep Night Audit"], day_of_week='mon-fri', hour=18, minute=30)
        
        scheduler.start()
        print(" [SCHEDULER] Live Monitor, Guardian, and Auto-Scans Started in IST.")
    except Exception as e:
        print(f" [SCHEDULER] Failed to start: {e}")

from fastapi.staticfiles import StaticFiles
import os

# Set all CORS enabled origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# GZip Compression for large JSON payloads (Fast Toggles)
app.add_middleware(GZipMiddleware, minimum_size=1000)

# Mount Reports for Visualization
if not os.path.exists("app/reports"):
    os.makedirs("app/reports")
app.mount("/reports", StaticFiles(directory="app/reports"), name="reports")

app.include_router(api_router, prefix=settings.API_V1_STR)

@app.get("/")
def root():
    return {"message": "Blind Trade API is running", "status": "OK"}
