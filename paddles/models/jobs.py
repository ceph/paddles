import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from pecan import conf

# pre 2.x
from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    select,
)

## 2.x
from sqlalchemy.orm import (
    Mapped,
    Session,
    deferred,
    load_only,
    mapped_column,
    relationship,
    validates,
)
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm.exc import DetachedInstanceError, NoResultFound

from paddles.models import TEUTHOLOGY_TIMESTAMP_FMT, Base
from paddles.models.nodes import Node
from paddles.models.types import JSONType
from paddles.util import local_datetime_to_utc, utcnow

from .job_nodes import job_nodes_table

if TYPE_CHECKING:
    from paddles.models import Run

log = logging.getLogger(__name__)

# Longest failure_reason stored, in characters.
MAX_FAILURE_REASON_LEN = 64 * 1024


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (UniqueConstraint("run_id", "job_id", name="uq_jobs_run_id_job_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    posted: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=True)
    started: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=True)
    updated: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=True)
    run_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("runs.id", ondelete="CASCADE"), index=True, nullable=True
    )
    run: Mapped["Run"] = relationship(
        "Run",
        back_populates="jobs",
    )
    status: Mapped[Optional[str]] = mapped_column(String(32), index=True)

    archive_path: Mapped[str] = mapped_column(String(512), nullable=True)
    description: Mapped[str] = deferred(mapped_column(Text))
    duration = mapped_column(Integer)
    email: Mapped[str] = mapped_column(String(128), nullable=True)
    failure_reason: Mapped[str] = deferred(mapped_column(Text))
    flavor: Mapped[str] = mapped_column(String(128), nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=False)
    kernel = deferred(mapped_column(JSONType()))
    last_in_suite = mapped_column(Boolean())
    machine_type: Mapped[str] = mapped_column(String(32), nullable=True)
    name: Mapped[str] = mapped_column(String(512), nullable=True)
    nuke_on_error = mapped_column(Boolean())
    os_type: Mapped[str] = mapped_column(String(32), nullable=True)
    os_version: Mapped[str] = mapped_column(String(16), nullable=True)
    overrides = deferred(mapped_column(JSONType()))
    owner = mapped_column(String(128))
    priority = mapped_column(Integer, index=True)
    pid = mapped_column(String(32))
    repo = mapped_column(String(256))
    roles = deferred(mapped_column(JSONType()))
    sentry_event = mapped_column(String(128))
    success = mapped_column(Boolean(), index=True)
    branch = mapped_column(String(128), index=True)
    seed = mapped_column(Integer)
    sha1 = mapped_column(String(40), index=True)
    sleep_before_teardown = mapped_column(Integer)
    subset = mapped_column(String(32))
    suite = mapped_column(String(256))
    suite_branch = mapped_column(String(128), index=True)
    suite_path = mapped_column(String(256))
    suite_relpath = mapped_column(String(256))
    suite_repo = mapped_column(String(256))
    suite_sha1 = mapped_column(String(40), index=True)
    targets = deferred(mapped_column(JSONType()))
    target_nodes = relationship(
        "Node",
        secondary=job_nodes_table,
        back_populates="jobs",
        remote_side="Node.id",
    )
    tasks = deferred(mapped_column(JSONType()))
    teuthology_branch = mapped_column(String(64))
    teuthology_sha1 = mapped_column(String(40), index=True)
    timestamp = mapped_column(DateTime)
    user = mapped_column(String(64))
    verbose = mapped_column(Boolean())
    issue_url = deferred(mapped_column(Text))
    comment = deferred(mapped_column(Text))
    pcp_grafana_url = mapped_column(Text)
    queue = mapped_column(String(32), index=True)
    package_source: Mapped[str | None] = mapped_column(String(32), nullable=True)

    allowed_statuses = (
        "pass",
        "fail",
        "queued",
        "running",
        "dead",
        "unknown",
        "waiting",
    )

    status_map = {
        True: "pass",
        False: "fail",
        None: "unknown",
    }

    # Keys a client may never set directly; they are derived server-side.
    _protected_keys = frozenset(("id", "posted", "started", "updated", "run_id"))

    def __init__(self, json_data, run):
        self.run = run
        self.posted = utcnow()
        self.update(json_data)

    def update(self, data):
        """
        Apply a job dict as posted by teuthology.

        Only real columns are settable, ``status``/``success`` are reconciled,
        the run's status (and ``started``) is recomputed, and ``updated`` is
        stamped on every call unless the client supplied one.
        """
        data = dict(data)
        data.pop("run", None)
        status = data.pop("status", None)
        success = data.pop("success", None)
        updated = data.pop("updated", None)

        old_status = self.status
        if status:
            self.status = status
        elif success is not None:
            self.status = self.status_map[success]
        elif self.status is None:
            self.status = "queued"
        if success is not None:
            self.success = success
        if old_status in (None, "queued") and self.status == "running":
            self.started = utcnow()

        columns = self.__table__.columns.keys()
        for k, v in data.items():
            key = k.replace("-", "_")
            if key in self._protected_keys or key not in columns:
                continue
            setattr(self, key, v)

        if self.run is not None:
            old_run_status, run_status = self.run.set_status()
            if old_run_status != "running" and run_status == "running":
                self.run.started = self.started

        if updated:
            self.set_updated(updated)
        else:
            self.updated = utcnow()

    def set_updated(self, value: str):
        """
        Given a string in the format of '%Y-%m-%d %H:%M:%S', in the local
        timezone, create a datetime object, convert it to UTC, and store it in
        self.updated.
        """
        self.run.updated = self.updated = local_datetime_to_utc(
            datetime.strptime(value.split(".")[0], "%Y-%m-%d %H:%M:%S")
        )

    @validates("status")
    def validate_status(self, key, status):
        if status not in self.allowed_statuses:
            raise ValueError("Job status must be one of: %s" % (self.allowed_statuses,))
        if self.status in ["pass", "fail"]:
            return self.status
        return status

    @validates("failure_reason")
    def validate_failure_reason(self, key, failure_reason):
        """
        Cap an oversized failure_reason, keeping its head and tail.
        """
        if (
            not isinstance(failure_reason, str)
            or len(failure_reason) <= MAX_FAILURE_REASON_LEN
        ):
            return failure_reason
        log.warning(
            "Truncating %s character failure_reason of job %s",
            len(failure_reason),
            self.job_id,
        )
        marker = "\n[... truncated %s characters ...]\n" % (
            len(failure_reason) - MAX_FAILURE_REASON_LEN
        )
        half = MAX_FAILURE_REASON_LEN // 2
        return failure_reason[:half] + marker + failure_reason[-half:]

    @property
    def href(self):
        return "%s/runs/%s/jobs/%s/" % (conf.address, self.run.name, self.job_id)

    @property
    def log_href(self):
        return conf.job_log_href_templ.format(
            run_name=self.run.name, job_id=self.job_id
        )

    def __repr__(self):
        try:
            return "<Job %r %r>" % (self.name, self.job_id)
        except DetachedInstanceError:
            return "<Job detached>"

    def __json__(self):
        obj = dict(log_href=self.log_href)
        for field in self.__table__.columns:
            if field.name in ["run_id"]:
                continue
            obj[field.name] = getattr(self, field.name)
        return obj


@event.listens_for(Job.branch, "set")
def branch_cb(target: Job, value, oldvalue, initiator):
    if target.run.branch != value:
        target.run.branch = value


@event.listens_for(Job.suite, "set")
def suite_cb(target: Job, value, oldvalue, initiator):
    if target.run.suite != value:
        target.run.suite = value


@event.listens_for(Job.machine_type, "set")
def machine_type_cb(target: Job, value, oldvalue, initiator):
    if target.run.machine_type != value:
        target.run.machine_type = value


@event.listens_for(Job.timestamp, "set", retval=True)
def timestamp_cb(target: Job, value, oldvalue, initiator):
    if value is None or isinstance(value, datetime):
        return value
    return datetime.strptime(
        value,
        TEUTHOLOGY_TIMESTAMP_FMT,
    )


@event.listens_for(Job.updated, "set")
def updated_cb(target: Job, value: datetime, oldvalue, initiator):
    """
    Keep Run.updated at the newest Job.updated of its jobs.
    """
    if value is None or target.run is None:
        return
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    run_updated = target.run.updated
    if run_updated is not None and run_updated.tzinfo is not None:
        run_updated = run_updated.astimezone(timezone.utc).replace(tzinfo=None)
    if run_updated is None or run_updated < value:
        target.run.updated = value

@event.listens_for(Session, "before_flush")
def before_flush(session, flush_context, instances):
    """
    Populate Job.target_nodes from Job.targets, creating Node rows as needed.

    teuthology creates a job without targets and adds them later with a PUT
    once nodes are locked, so this has to run for updated jobs as well as
    new ones.
    """
    for obj in list(session.new) + list(session.dirty):
        if not isinstance(obj, Job) or not obj.targets:
            continue
        if obj not in session.new:
            if not sa_inspect(obj).attrs.targets.history.has_changes():
                continue
        for key in obj.targets:
            node_name = key.split("@")[-1]
            node_query = (
                select(Node).options(load_only(Node.id, Node.name)).where(Node.name == node_name)
            )
            try:
                node = session.scalars(node_query).one()
            except NoResultFound:
                node = Node(name=node_name, machine_type=obj.machine_type or "")
                session.add(node)
            if node not in obj.target_nodes:
                obj.target_nodes.append(node)
