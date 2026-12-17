from sqlalchemy import ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from paddles.models import Base

MAX_TAG_LENGTH = 256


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
        String(MAX_TAG_LENGTH), nullable=False, index=True
    )

    run: Mapped["Run"] = relationship("Run", back_populates="run_tag_rows")  # noqa: F821


def normalize_tags(tags):
    """
    Strip whitespace from each tag and drop empty strings and duplicates,
    keeping the first occurrence's position. Case is preserved.

    :raises TypeError: if tags is not a list of strings
    """
    if not isinstance(tags, list):
        raise TypeError("tags must be a list")
    normalized = []
    seen = set()
    for item in tags:
        if not isinstance(item, str):
            raise TypeError("tags must be a list of strings")
        tag = item.strip()
        if not tag or tag in seen:
            continue
        seen.add(tag)
        normalized.append(tag)
    return normalized


def unstorable_reason(tag):
    """
    Explain why the ``run_tags.tag`` column can't hold a stripped tag, or
    return None if it can. With PostgreSQL, inserting any of these fails;
    with SQLite, only text that isn't valid Unicode does.
    """
    if len(tag) > MAX_TAG_LENGTH:
        return f"is longer than {MAX_TAG_LENGTH} characters"
    if "\x00" in tag:
        return "contains a NUL character"
    try:
        tag.encode("utf-8")
    except UnicodeEncodeError:
        return "is not valid Unicode"
    return None
