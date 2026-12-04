import uuid
from datetime import datetime
from sqlalchemy import Column, String, DateTime, Float, Integer, JSON, UniqueConstraint
from app.models.job import Base


class IntradayForwardTrade(Base):
    """
    Forward test of the intraday checklist model: every opening-range breakout/breakdown the
    live checklist scan sees (all probabilities, both sides), followed with the exact
    backtested plan. No orders. status: PENDING -> OPEN -> CLOSED, or SKIPPED at entry.
    """
    __tablename__ = "intraday_forward_trades"
    __table_args__ = (UniqueConstraint("symbol", "trade_date", "side", name="uq_intra_fwd"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    symbol = Column(String, index=True, nullable=False)
    trade_date = Column(String, index=True, nullable=False)     # YYYY-MM-DD
    side = Column(String, nullable=False)                       # LONG / SHORT
    signal_bar = Column(String, nullable=False)                 # HH:MM start of the signal bar
    signal_close = Column(Float, nullable=False)
    stop = Column(Float, nullable=False)
    probability = Column(Float, nullable=False)
    is_signal = Column(Integer, default=0)                      # 1 if probability >= signal threshold
    band = Column(Integer, nullable=True)
    n_bands = Column(Integer, nullable=True)
    model_version = Column(String, nullable=True)
    checklist = Column(JSON, nullable=True)

    status = Column(String, default="PENDING", index=True)
    skip_reason = Column(String, nullable=True)
    entry_price = Column(Float, nullable=True)
    target = Column(Float, nullable=True)
    exit_price = Column(Float, nullable=True)
    exit_bar = Column(String, nullable=True)
    exit_reason = Column(String, nullable=True)                 # STOP, TARGET, EOD
    r_multiple = Column(Float, nullable=True)
    last_price = Column(Float, nullable=True)
    unrealized_r = Column(Float, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
