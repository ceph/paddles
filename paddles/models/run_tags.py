from sqlalchemy import ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from paddles.models import Base

# The longest tag the run_tags.tag column holds.
TAG_MAX_LENGTH = 256


def normalize_tags(tags):
    """
    Return ``tags`` stripped, without empty strings and duplicates, in their
    order.

    :raises TypeError: if ``tags`` is not a list of strings
    :raises ValueError: if a tag is longer than ``TAG_MAX_LENGTH``, or
        contains a comma: ``?tags=`` splits on commas, so such a tag could
        never be found
    """
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise TypeError("'tags' must be a list of strings")
    normalized, seen = [], set()
    for item in tags:
        tag = item.strip()
        if not tag or tag in seen:
            continue
        if len(tag) > TAG_MAX_LENGTH:
            raise ValueError(
                "tags must be at most %d characters long" % TAG_MAX_LENGTH)
        if "," in tag:
            raise ValueError("tags must not contain commas")
        seen.add(tag)
        normalized.append(tag)
    return normalized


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
    tag: Mapped[str] = mapped_column(
        String(TAG_MAX_LENGTH), nullable=False, index=True)

    run: Mapped["Run"] = relationship("Run", back_populates="run_tag_rows")  # noqa: F821
