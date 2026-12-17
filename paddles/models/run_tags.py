from sqlalchemy import ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from paddles.models import Base


class RunTag(Base):
    __tablename__ = "run_tags"
    __table_args__ = (
        UniqueConstraint("run_id", "tag", name="uq_run_tags_run_id_tag"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tag: Mapped[str] = mapped_column(String(256), nullable=False, index=True)

    run: Mapped["Run"] = relationship("Run", back_populates="run_tag_rows")  # noqa: F821
