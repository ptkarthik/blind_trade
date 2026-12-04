import uuid
from datetime import datetime
from sqlalchemy import Column, String, DateTime, Float, Integer, JSON, UniqueConstraint
from app.models.job import Base


class LongTermForwardTrade(Base):
    """
    Forward test of the long-term checklist: on the first trading day of each month every
    stock in the universe is scored as of the previous month-end close, "bought" at that day's
    open and followed for 126 trading days against Nifty. All bands are logged, so each month's
    top band can be compared with the other stocks scored the same month.
    """
    __tablename__ = "longterm_forward_trades"
    __table_args__ = (UniqueConstraint("symbol", "cohort", name="uq_lt_fwd"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    symbol = Column(String, index=True, nullable=False)
    cohort = Column(String, index=True, nullable=False)          # YYYY-MM of the scoring month-end
    score_date = Column(String, nullable=False)                  # month-end date the score uses
    probability = Column(Float, nullable=False)
    band = Column(Integer, nullable=False)
    n_bands = Column(Integer, nullable=False)
    model_version = Column(String, nullable=True)
    checklist = Column(JSON, nullable=True)

    status = Column(String, default="PENDING", index=True)      # PENDING -> OPEN -> CLOSED
    entry_date = Column(String, nullable=True)
    entry_price = Column(Float, nullable=True)
    nifty_entry = Column(Float, nullable=True)
    exit_date = Column(String, nullable=True)
    exit_price = Column(Float, nullable=True)
    nifty_exit = Column(Float, nullable=True)
    days_held = Column(Integer, nullable=True)
    stock_ret_pct = Column(Float, nullable=True)
    nifty_ret_pct = Column(Float, nullable=True)
    excess_pct = Column(Float, nullable=True)                    # stock - Nifty - 0.25% costs

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
