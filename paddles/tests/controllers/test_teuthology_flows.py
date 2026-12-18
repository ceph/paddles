"""
Regression tests for the request flows teuthology and pulpito actually use,
written after running the SQLAlchemy 2 port against a copy of the Sepia
production database.
"""
import time
from datetime import datetime

import pytest
from sqlalchemy import select, update

from paddles.models import Run
from paddles.models.run_tags import RunTag


def _parse(ts):
    return datetime.fromisoformat(ts)


class TestJobUpdates:
    def test_updated_advances_on_status_put(self, app, job_conf):
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo"})
        before = app.get("/runs/foo/jobs/1/").json
        run_before = app.get("/runs/foo/").json
        time.sleep(0.01)
        app.put_json("/runs/foo/jobs/1/", {"status": "running"})
        after = app.get("/runs/foo/jobs/1/").json
        run_after = app.get("/runs/foo/").json
        assert _parse(after["updated"]) > _parse(before["updated"])
        assert _parse(run_after["updated"]) > _parse(run_before["updated"])

    def test_updated_advances_on_empty_put(self, app, job_conf):
        # teuthology's supervisor watchdog PUTs without a status purely to
        # bump the job's updated time
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo"})
        before = app.get("/runs/foo/jobs/1/").json
        time.sleep(0.01)
        app.put_json("/runs/foo/jobs/1/", {})
        after = app.get("/runs/foo/jobs/1/").json
        assert _parse(after["updated"]) > _parse(before["updated"])

    def test_client_supplied_updated_is_honored(self, app, job_conf):
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo"})
        app.put_json(
            "/runs/foo/jobs/1/", {"status": "pass", "updated": "2020-01-02 03:04:05.678"}
        )
        job = app.get("/runs/foo/jobs/1/").json
        assert job["updated"].startswith("2020-01-02")

    def test_success_is_stored_alongside_status(self, app, job_conf):
        # teuthology's set_status() always sends both
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo"})
        app.put_json("/runs/foo/jobs/1/", {"status": "pass", "success": True})
        job = app.get("/runs/foo/jobs/1/").json
        assert job["status"] == "pass"
        assert job["success"] is True

    def test_invalid_status_is_a_400(self, app, job_conf):
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo"})
        response = app.put_json(
            "/runs/foo/jobs/1/", {"status": "bogus"}, expect_errors=True
        )
        assert response.status_int == 400
        assert "status" in response.json["message"]

    def test_bad_timestamp_is_a_400(self, app, job_conf):
        response = app.post_json(
            "/runs/foo/jobs/",
            job_conf | {"name": "foo", "timestamp": "2026-09-01 16:55:47"},
            expect_errors=True,
        )
        assert response.status_int == 400

    def test_unknown_and_protected_keys_are_ignored(self, app, job_conf):
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo"})
        before = app.get("/runs/foo/jobs/1/").json
        response = app.put_json(
            "/runs/foo/jobs/1/",
            {"href": "x", "id": 12345, "posted": "1999-01-01 00:00:00", "no_such_column": 1},
        )
        assert response.status_int == 200
        after = app.get("/runs/foo/jobs/1/").json
        assert after["id"] == before["id"]
        assert after["posted"] == before["posted"]

    def test_null_queue_key_with_job_id_is_accepted(self, app, job_conf):
        # a job JSON round-tripped from paddles' own GET carries "queue": null
        response = app.post_json(
            "/runs/foo/jobs/", job_conf | {"name": "foo", "queue": None}
        )
        assert response.status_int == 200

    def test_duplicate_post_message(self, app, job_conf):
        # teuthology falls back to PUT only if the message ends this way
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo"})
        response = app.post_json(
            "/runs/foo/jobs/", job_conf | {"name": "foo"}, expect_errors=True
        )
        assert response.status_int == 400
        assert response.json["message"].endswith("already exists")

    def test_targets_on_put_link_nodes(self, app, job_conf):
        # teuthology creates the job first and sends targets later, once
        # nodes are locked
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo"})
        app.put_json(
            "/runs/foo/jobs/1/",
            {
                "status": "running",
                "targets": {"ubuntu@smithi001.front.sepia.ceph.com": "ssh-key"},
            },
        )
        response = app.get("/nodes/smithi001.front.sepia.ceph.com/jobs/")
        assert [job["job_id"] for job in response.json] == ["1"]
        node = app.get("/nodes/smithi001.front.sepia.ceph.com/").json
        assert node["machine_type"] == job_conf["machine_type"]


class TestRunStatus:
    def test_status_filter_uses_stored_column(self, app, job_conf):
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo", "status": "queued"})
        assert [r["name"] for r in app.get("/runs/status/queued/").json] == ["foo"]
        assert app.get("/runs/status/running/").json == []

        app.put_json("/runs/foo/jobs/1/", {"status": "running"})
        assert [r["name"] for r in app.get("/runs/status/running/").json] == ["foo"]
        assert app.get("/runs/status/queued/").json == []
        assert "running" in app.get("/runs/status/").json

        app.put_json("/runs/foo/jobs/1/", {"status": "pass"})
        assert [r["name"] for r in app.get("/runs/status/finished%20pass/").json] == ["foo"]

    def test_status_recomputed_on_job_delete(self, app, job_conf):
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo", "status": "running"})
        app.post_json(
            "/runs/foo/jobs/", job_conf | {"name": "foo", "job_id": "2", "status": "pass"}
        )
        assert app.get("/runs/foo/").json["status"] == "running"
        app.delete("/runs/foo/jobs/1/")
        assert app.get("/runs/foo/").json["status"] == "finished pass"
        assert [r["name"] for r in app.get("/runs/status/finished%20pass/").json] == ["foo"]

    def test_started_is_set_once(self, app, job_conf):
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo"})
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo", "job_id": "2"})
        app.put_json("/runs/foo/jobs/1/", {"status": "running"})
        first = app.get("/runs/foo/").json["started"]
        assert first == app.get("/runs/foo/jobs/1/").json["started"]
        time.sleep(0.01)
        app.put_json("/runs/foo/jobs/2/", {"status": "running"})
        assert app.get("/runs/foo/").json["started"] == first
        app.put_json("/runs/foo/jobs/1/", {"status": "pass"})
        app.put_json("/runs/foo/jobs/2/", {"status": "pass"})
        assert app.get("/runs/foo/").json["started"] == first


class TestListEndpoints:
    def test_filter_index_skips_nulls_and_dedupes(self, app, job_conf, session):
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo"})
        app.post_json("/runs/bar/jobs/", job_conf | {"name": "bar"})
        app.post_json("/runs/", {"name": "baz"})
        session.execute(update(Run).where(Run.name == "baz").values(machine_type=None))
        session.commit()
        assert session.scalars(select(Run.machine_type).where(Run.name == "baz")).one() is None
        response = app.get("/runs/machine_type/")
        assert response.status_int == 200
        assert response.json == [job_conf["machine_type"]]


class TestRunTagsFromJobs:
    """
    teuthology-suite --tag writes ``tags`` into every job config; paddles
    adds them to the job's run when the job is created.
    """

    def _tag_rows(self, session, run_name):
        return sorted(
            session.scalars(
                select(RunTag.tag).join(Run).where(Run.name == run_name)
            ).all()
        )

    def test_job_id_post_creates_run_with_tags(self, app, job_conf):
        response = app.post_json(
            "/runs/foo/jobs/", job_conf | {"name": "foo", "tags": ["reef", "t-1"]}
        )
        assert response.status_int == 200
        assert app.get("/runs/foo/").json["tags"] == ["reef", "t-1"]

    def test_queue_post_creates_run_with_tags(self, app, job_conf_no_id):
        response = app.post_json(
            "/runs/foo/jobs/",
            job_conf_no_id | {"name": "foo", "queue": "q", "tags": ["reef"]},
        )
        assert response.status_int == 200
        assert app.get("/runs/foo/").json["tags"] == ["reef"]

    def test_queue_post_adds_tags_to_existing_run(self, app, job_conf_no_id):
        conf = job_conf_no_id | {"name": "foo", "queue": "q"}
        app.post_json("/runs/foo/jobs/", conf | {"tags": ["reef"]})
        app.post_json("/runs/foo/jobs/", conf | {"tags": ["squid"]})
        assert app.get("/runs/foo/").json["tags"] == ["reef", "squid"]
        assert len(app.get("/runs/foo/jobs/").json) == 2

    def test_tags_from_jobs_are_a_union(self, app, job_conf, session):
        app.post_json(
            "/runs/foo/jobs/", job_conf | {"name": "foo", "tags": ["reef", "t-1"]}
        )
        app.post_json(
            "/runs/foo/jobs/",
            job_conf | {"name": "foo", "job_id": "2", "tags": ["t-1", "t-2"]},
        )
        assert app.get("/runs/foo/").json["tags"] == ["reef", "t-1", "t-2"]
        assert self._tag_rows(session, "foo") == ["reef", "t-1", "t-2"]

    def test_existing_run_tags_are_kept(self, app, job_conf):
        app.post_json("/runs/", {"name": "foo"})
        app.put_json("/runs/foo/", {"tags": ["manual"]})
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo", "tags": ["reef"]})
        assert app.get("/runs/foo/").json["tags"] == ["manual", "reef"]

    def test_job_put_does_not_change_run_tags(self, app, job_conf):
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo", "tags": ["reef"]})
        response = app.put_json(
            "/runs/foo/jobs/1/", {"status": "running", "tags": ["other"]}
        )
        assert response.status_int == 200
        assert app.get("/runs/foo/").json["tags"] == ["reef"]

    def test_removed_tag_stays_removed_after_job_put(self, app, job_conf):
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo", "tags": ["reef"]})
        app.put_json("/runs/foo/", {"tags": []})
        app.put_json("/runs/foo/jobs/1/", {"status": "pass", "tags": ["reef"]})
        assert app.get("/runs/foo/").json["tags"] == []

    def test_job_json_has_no_tags(self, app, job_conf):
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo", "tags": ["reef"]})
        assert "tags" not in app.get("/runs/foo/jobs/1/").json
        assert "tags" not in app.get("/runs/foo/jobs/").json[0]

    def test_whitespace_and_empty_tags(self, app, job_conf):
        app.post_json(
            "/runs/foo/jobs/",
            job_conf | {"name": "foo", "tags": [" reef ", "", "  ", "reef", "Squid"]},
        )
        assert sorted(app.get("/runs/foo/").json["tags"]) == ["Squid", "reef"]

    def test_no_tags_or_empty_tags(self, app, job_conf):
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo"})
        app.post_json(
            "/runs/foo/jobs/", job_conf | {"name": "foo", "job_id": "2", "tags": []}
        )
        app.post_json(
            "/runs/foo/jobs/", job_conf | {"name": "foo", "job_id": "3", "tags": None}
        )
        assert app.get("/runs/foo/").json["tags"] == []
        assert len(app.get("/runs/foo/jobs/").json) == 3

    @pytest.mark.parametrize(
        "tags, expected",
        [
            ("reef", []),
            ({"reef": True}, []),
            (42, []),
            (["reef", 1, None, ["x"], {"y": 1}, "squid"], ["reef", "squid"]),
        ],
    )
    def test_bad_tags_do_not_fail_job_creation(self, app, job_conf, tags, expected):
        response = app.post_json(
            "/runs/foo/jobs/", job_conf | {"name": "foo", "tags": tags}
        )
        assert response.status_int == 200
        assert app.get("/runs/foo/jobs/1/").json["job_id"] == "1"
        assert app.get("/runs/foo/").json["tags"] == expected

    def test_bad_tags_do_not_fail_queue_job_creation(self, app, job_conf_no_id):
        response = app.post_json(
            "/runs/foo/jobs/",
            job_conf_no_id | {"name": "foo", "queue": "q", "tags": "reef"},
        )
        assert response.status_int == 200
        assert len(app.get("/runs/foo/jobs/").json) == 1

    @pytest.mark.parametrize(
        "bad_tag",
        [
            "x" * 257,
            "\U0001F600" * 257,
            "x" * 1_000_000,
            "a\x00b",
            "a\ud800b",
        ],
        ids=["too-long", "too-many-chars", "huge", "nul", "lone-surrogate"],
    )
    @pytest.mark.parametrize("path", ["job_id", "queue"])
    def test_unstorable_tags_are_skipped(
        self, app, job_conf, job_conf_no_id, bad_tag, path, caplog
    ):
        # run_tags.tag can't hold these on PostgreSQL; SQLite is more
        # lenient, so they are rejected before reaching the database
        conf = job_conf if path == "job_id" else job_conf_no_id | {"queue": "q"}
        response = app.post_json(
            "/runs/foo/jobs/", conf | {"name": "foo", "tags": ["reef", bad_tag]}
        )
        assert response.status_int == 200
        assert len(app.get("/runs/foo/jobs/").json) == 1
        assert app.get("/runs/foo/").json["tags"] == ["reef"]
        assert "Ignoring a job tag that" in caplog.text

    @pytest.mark.parametrize(
        "tag",
        ["x" * 256, "\U0001F600" * 256],
        ids=["256-ascii", "256-astral"],
    )
    def test_tags_at_the_length_limit_are_kept(self, app, job_conf, tag):
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo", "tags": [tag]})
        assert app.get("/runs/foo/").json["tags"] == [tag]

    def test_length_limit_applies_after_stripping(self, app, job_conf):
        app.post_json(
            "/runs/foo/jobs/",
            job_conf | {"name": "foo", "tags": ["  " + "x" * 256 + "  "]},
        )
        assert app.get("/runs/foo/").json["tags"] == ["x" * 256]

    def test_stale_tag_view_does_not_look_like_duplicate_job(
        self, app, job_conf, session, monkeypatch
    ):
        # Another job of the same run committed the same tags after this
        # request read the run's tags. The insert must not hit the unique
        # constraint, which _create_job would report as a duplicate job.
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo", "tags": ["reef"]})
        with monkeypatch.context() as m:
            m.setattr(Run, "tags", property(lambda self: []))
            response = app.post_json(
                "/runs/foo/jobs/",
                job_conf | {"name": "foo", "job_id": "2", "tags": ["reef", "squid"]},
            )
        assert response.status_int == 200
        assert len(app.get("/runs/foo/jobs/").json) == 2
        assert self._tag_rows(session, "foo") == ["reef", "squid"]

    def test_duplicate_job_post_still_reported(self, app, job_conf):
        conf = job_conf | {"name": "foo", "tags": ["reef"]}
        app.post_json("/runs/foo/jobs/", conf)
        response = app.post_json("/runs/foo/jobs/", conf, expect_errors=True)
        assert response.status_int == 400
        assert response.json["message"] == "job with job_id 1 already exists"

    def test_filter_runs_by_tag_from_jobs(self, app, job_conf):
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo", "tags": ["reef"]})
        app.post_json("/runs/bar/jobs/", job_conf | {"name": "bar"})
        response = app.get("/runs/?tags=reef")
        assert [run["name"] for run in response.json] == ["foo"]
