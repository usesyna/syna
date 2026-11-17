"""Job failures.

The queue itself lives in the ``procrastinate_*`` tables, created by an Alembic
revision from the schema of the installed Procrastinate version and left out
of the SQLAlchemy metadata. Procrastinate records that an attempt failed, not
why: every failed attempt adds a row here, read by the status page.
"""

from sqlalchemy import BigInteger, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base


class JobError(Base):
    __tablename__ = "job_errors"
    __table_args__ = (Index(None, "job_id"), Index(None, "created_at"))

    # procrastinate_jobs.id; no foreign key, so finished jobs can be deleted freely.
    job_id: Mapped[int] = mapped_column(BigInteger)
    task_name: Mapped[str] = mapped_column(String(128))
    # 0 for the first run, as in procrastinate_jobs.attempts.
    attempt: Mapped[int] = mapped_column(Integer)
    error: Mapped[str] = mapped_column(Text)
