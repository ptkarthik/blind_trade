import uuid
from datetime import datetime
from sqlalchemy import Column, String, DateTime, Float, Integer, JSON, UniqueConstraint
from app.models.job import Base


class ForwardTrade(Base):
    """
    Forward test of the swing checklist model: every confirmed (end-of-day) checklist
    breakout, followed with exactly the backtested plan. No money, no orders — a log.

    status: PENDING (waiting for the next open) -> OPEN -> CLOSED, or SKIPPED at the open.
    """
    __tablename__ = "forward_trades"
    __table_args__ = (UniqueConstraint("symbol", "signal_date", name="uq_forward_symbol_date"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    symbol = Column(String, index=True, nullable=False)
    sector = Column(String, nullable=True)
    signal_date = Column(String, index=True, nullable=False)   # YYYY-MM-DD of the breakout close
    signal_close = Column(Float, nullable=False)
    stop = Column(Float, nullable=False)
    probability = Column(Float, nullable=False)
    band = Column(Integer, nullable=False)                       # 1..n_bands (n_bands = top)
    n_bands = Column(Integer, nullable=False)
    model_version = Column(String, nullable=True)
    checklist = Column(JSON, nullable=True)

    status = Column(String, default="PENDING", index=True)
    skip_reason = Column(String, nullable=True)
    entry_date = Column(String, nullable=True)
    entry_price = Column(Float, nullable=True)
    target = Column(Float, nullable=True)
    exit_date = Column(String, nullable=True)
    exit_price = Column(Float, nullable=True)
    exit_reason = Column(String, nullable=True)                  # STOP, GAP_STOP, TARGET, TIME
    r_multiple = Column(Float, nullable=True)                    # after 0.3% round-trip costs
    days_held = Column(Integer, nullable=True)
    last_price = Column(Float, nullable=True)
    unrealized_r = Column(Float, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
