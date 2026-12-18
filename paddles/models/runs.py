import re
from datetime import datetime
from typing import List

from sqlalchemy import (
    DateTime,
    Integer,
    String,
    delete,
    func,
    select,
)
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import (
    Mapped,
    mapped_column,
    object_session,
    relationship,
)
from sqlalchemy.orm.exc import DetachedInstanceError

from paddles import conf
from paddles.models import TEUTHOLOGY_TIMESTAMP_FMT, Base
from paddles.models.jobs import Job
from paddles.models.run_tags import RunTag, normalize_tags
from paddles.util import local_datetime_to_utc, utcnow

suite_names = [
    "big",
    "ceph-deploy",
    "clusters",
    "dummy",
    "experimental",
    "fs",
    "hadoop",
    "iozone",
    "kcephfs",
    "knfs",
    "krbd",
    "marginal",
    "mixed-clients",
    "mount",
    "multimds",
    "nfs",
    "powercycle",
    "rados",
    "rbd",
    "rest",
    "rgw",
    "samba",
    "smoke",
    "stress",
    "tgt",
    "upgrade:dumpling-x:stress-split",
    "upgrade:dumpling-x",
    "upgrade:dumpling-emperor-x",
    "upgrade-cuttlefish",
    "upgrade-dumpling",
    "upgrade-fs",
    "upgrade-mixed-cluster",
    "upgrade-mixed-mons",
    "upgrade-parallel",
    "upgrade-rados-double",
    "upgrade-rados",
    "upgrade-rbd-double",
    "upgrade-rbd",
    "upgrade-rgw-double",
    "upgrade-rgw",
    "upgrade-small",
    "upgrade",
    "workload",
]


machine_types = ["burnupi", "mira", "plana", "saya", "tala", "vps"]


distros = ["centos", "debian", "fedora", "opensuse", "rhel", "suse", "ubuntu"]


def get_name_regexes(timestamp_regex, suite_names, distros, machine_types):
    """
    Build a regex used for getting timestamp, suite and branch info out of a
    test name.  Typical run names are of the format:
        user-timestamp-suite-branch-kernel_branch-flavor-machine_type

    But sometimes suite, or branch, or both, are hyphenated. Unfortunately the
    delimiter is the same character, so for now we build this regex using the
    list of current suites. If this regex doesn't match, Run._parse_name() uses
    a backup regex.
    """
    regex_templ_base = "(?P<user>.*)-(?P<scheduled>{time})-(?P<suite>{suites})-(?P<branch>.+)-(?P<kernel_branch>.+)-(?P<flavor>[^-]+)"  # noqa
    regex_templ_mtype = regex_templ_base + "-(?P<machine_type>{mtypes})".format(
        mtypes="|".join(machine_types)
    )
    regex_templ_distro = regex_templ_mtype + "-(?P<distro>({distros}))".format(
        distros="|".join(distros)
    )

    # Append '[^-]*' to each suite name to handle suite slices like
    # 'rados:thrash'
    modded_names = [name + "[^-]*" for name in suite_names]
    suites_str = "({names_str})".format(names_str="|".join(modded_names))
    return [
        templ.format(time=timestamp_regex, suites=suites_str)
        for templ in (
            regex_templ_distro + "$",
            regex_templ_mtype + "$",
            regex_templ_base + "$",
        )
    ]


class Run(Base):
    timestamp_regex = (
        "[0-9]{1,4}-[0-9]{1,2}-[0-9]{1,2}_[0-9]{1,2}:[0-9]{1,2}:[0-9]{1,2}"
    )
    name_regexes = get_name_regexes(
        timestamp_regex, suite_names, distros, machine_types
    )
    backup_name_regex = (
        "(?P<user>.*)-(?P<scheduled>%s)-(?P<suite>.*)-(?P<branch>.*)-.*?-.*?-(?P<machine_type>.*?)"
        % timestamp_regex
    )  # noqa

    __tablename__ = "runs"
    id = mapped_column(Integer, primary_key=True)
    name = mapped_column(String(512), index=True, unique=True)
    status = mapped_column(String(16), index=True)
    user = mapped_column(String(32), index=True)
    scheduled = mapped_column(DateTime, index=True)
    suite = mapped_column(String(256), index=True)
    branch = mapped_column(String(128), index=True)
    machine_type = mapped_column(String(32), index=True)
    posted = mapped_column(DateTime, index=True)
    started = mapped_column(DateTime, index=True)
    updated = mapped_column(DateTime, index=True)
    jobs: Mapped[List["Job"]] = relationship(
        "Job",
        back_populates="run",
        cascade="all,delete",
        order_by="Job.job_id",
        # remote_side="Job.id",
        # lazy="dynamic",
    )
    run_tag_rows: Mapped[List["RunTag"]] = relationship(
        "RunTag",
        back_populates="run",
        cascade="all,delete-orphan",
        order_by="RunTag.tag",
    )

    allowed_statuses = (
        "empty",
        "queued",
        "running",
        "waiting",
        "unknown",
        "finished pass",
        "finished dead",
        "finished fail",
    )

    def __init__(self, name, tags=None):
        self.name = name
        self.posted = utcnow()
        self.status = "empty"
        parsed_name = self.parse_name()
        self.user = parsed_name.get("user", "")
        if "scheduled" in parsed_name:
            scheduled_local = parsed_name["scheduled"]
            self.scheduled = local_datetime_to_utc(scheduled_local)
        else:
            self.scheduled = self.posted
        self.suite = parsed_name.get("suite", "")
        self.branch = parsed_name.get("branch", "")
        self.machine_type = parsed_name.get("machine_type", "")
        if tags:
            self.set_tags(tags)

    @property
    def tags(self):
        return [row.tag for row in self.run_tag_rows]

    def set_tags(self, tags):
        """
        Replace the run's tags with ``tags`` (see ``normalize_tags``). A
        client that wants to add or remove a tag without knowing the others
        should use ``change_tags``.
        """
        normalized = normalize_tags(tags)
        session = object_session(self)
        if session is not None:
            # one tag change of this run at a time (see change_tags)
            self._lock_row()
            session.flush()
            if self.id is not None:
                session.execute(
                    delete(RunTag).where(RunTag.run_id == self.id),
                    execution_options={"synchronize_session": "fetch"},
                )
        self.run_tag_rows.clear()
        for tag in normalized:
            self.run_tag_rows.append(RunTag(tag=tag))

    def change_tags(self, add=None, remove=None):
        """
        Add the tags ``add`` and remove the tags ``remove``, keeping the
        run's other tags, and return the run's tags afterwards.

        Unlike ``set_tags``, a client need not read the tags first and write
        them all back, so two clients that change different tags of a run at
        once both keep their changes. The run's row is locked until the
        transaction ends, as ``set_tags`` locks it too, so the changes to one
        run's tags are made one at a time, each on the tags the one before
        left.

        Adding a tag the run has, or removing one it doesn't, changes
        nothing.

        :raises TypeError: if ``add`` or ``remove`` is not a list of strings
        :raises ValueError: if a tag is invalid (see ``normalize_tags``), or
            is in both ``add`` and ``remove``
        """
        add = normalize_tags([] if add is None else add)
        remove = normalize_tags([] if remove is None else remove)
        both = sorted(set(add) & set(remove))
        if both:
            raise ValueError(
                "tags may not be both added and removed: %s" % ", ".join(both))
        session = object_session(self)
        self._lock_row()
        # the tags as the last change to commit left them: under READ
        # COMMITTED, a statement after the lock sees what the change that
        # held it committed
        session.refresh(self, ["run_tag_rows"])
        rows = {row.tag: row for row in self.run_tag_rows}
        for tag in remove:
            if tag in rows:
                self.run_tag_rows.remove(rows.pop(tag))
        for tag in add:
            if tag not in rows:
                rows[tag] = RunTag(tag=tag)
                self.run_tag_rows.append(rows[tag])
        session.flush()
        # in the order a GET gives them
        session.expire(self, ["run_tag_rows"])
        return self.tags

    def __repr__(self):
        try:
            return "<Run %r>" % self.name
        except DetachedInstanceError:
            return "<Run detached>"

    def __json__(self):
        results = self.results
        return dict(
            name=self.name,
            tags=self.tags or [],
            href=self.href,
            user=self.user,
            results=results,
            status=self.status,
            jobs_count=results["total"],
            posted=self.posted,
            scheduled=self.scheduled,
            started=self.started,
            updated=self.updated,
            branch=self.branch,
            suite=self.suite,
            machine_type=self.machine_type,
            sha1=results["sha1"],
            priority=self.priority,
            flavor=results["flavor"],
        )

    @classmethod
    def _parse_name(cls, name):
        name_match = (
            re.match(cls.name_regexes[0], name)
            or re.match(cls.name_regexes[1], name)
            or re.match(cls.name_regexes[2], name)
            or re.match(cls.backup_name_regex, name)
        )
        if name_match:
            match_dict = name_match.groupdict()
            for key, value in match_dict.items():
                match_dict[key] = value.strip(" -")

            match_dict["scheduled"] = datetime.strptime(
                match_dict["scheduled"], TEUTHOLOGY_TIMESTAMP_FMT
            )
            return match_dict
        return dict()

    def parse_name(self):
        return self._parse_name(self.name)

    def get_jobs(self):
        return [job for job in self.jobs]

    def get_jobs_by_description(self):
        jobs = self.get_jobs()
        by_desc = {}
        for job in jobs:
            by_desc[job.description] = job
        return by_desc

    @property
    def _updated(self):
        if self.jobs:
            return sorted([job.updated for job in self.jobs])[-1]
        else:
            return max(self.scheduled, self.posted)

    @property
    def href(self):
        return "%s/runs/%s/" % (conf["address"], self.name)

    @property
    def priority(self):
        jobs = self.jobs
        if jobs:
            job = jobs[0]
            return job.priority

    @hybrid_property
    def total_jobs(self):
        return len(self.jobs)

    @total_jobs.inplace.expression
    def _total_jobs_expr(cls):
        return select(func.count(1)).where(Job.run_id == cls.id).label("total_jobs")

    @property
    def results(self):
        result = {key: 0 for key in Job.allowed_statuses}
        for job in self.jobs:
            result[job.status] = result.get(job.status, 0) + 1
        result["total"] = len(self.jobs)
        result["sha1"] = self.jobs[0].sha1 if self.jobs else None
        result["flavor"] = self.jobs[0].flavor if self.jobs else None
        return result

    @staticmethod
    def _status_from_results(results):
        total = results["total"]
        if total == 0:
            return "empty"
        if results["queued"] == total:
            return "queued"
        if results["running"] > 0:
            return "running"
        if results["waiting"] > 0:
            return "waiting"
        if results["dead"] == total:
            return "finished dead"
        if results["fail"] > 0:
            return "finished fail"
        if results["dead"] > 0:
            return "finished fail"
        if results["pass"] == total:
            return "finished pass"
        if results["queued"]:
            return "queued"
        return "unknown"

    def _lock_row(self):
        """
        Row-lock this run until the transaction ends and re-read its status,
        so that concurrent job changes recompute the status one at a time.
        Without the lock two transactions can each miss the other's job and
        store a stale status.
        """
        session = object_session(self)
        if session is None or not sa_inspect(self).persistent:
            return
        # NO KEY UPDATE: does not block the foreign-key check of a job INSERT
        session.refresh(self, ["status"], with_for_update=dict(key_share=True))

    def set_status(self):
        """
        Recompute ``status`` from the statuses of this run's jobs and store
        it. ``status`` is a real, indexed column: the run list filters
        (``/runs/status/<status>/``) rely on it, so it must be kept current
        whenever a job's status changes.

        :returns: ``(old_status, new_status)``
        """
        self._lock_row()
        old_status = self.status
        new_status = self._status_from_results(self.results)
        if new_status != old_status:
            self.status = new_status
        return old_status, new_status

    def refresh_status(self, session):
        """
        Like set_status(), but counts job statuses with a query instead of
        the loaded ``jobs`` collection. Used after jobs are deleted, when the
        collection may be stale.
        """
        self._lock_row()
        rows = session.execute(
            select(Job.status, func.count())
            .where(Job.run_id == self.id)
            .group_by(Job.status)
        ).all()
        results = {key: 0 for key in Job.allowed_statuses}
        for status, count in rows:
            results[status] = results.get(status, 0) + count
        results["total"] = sum(count for _, count in rows)
        old_status = self.status
        new_status = self._status_from_results(results)
        if new_status != old_status:
            self.status = new_status
        return old_status, new_status
