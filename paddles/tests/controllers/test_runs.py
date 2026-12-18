import pytest

from sqlalchemy import select

from paddles.models import Job, Run


class TestRunController:
    def test_get_root(self, app):
        response = app.get("/runs/")
        assert response.status_int == 200

    def test_get_not_found(self, app):
        assert app.get("/runs/new_run/", expect_errors=True).status_int == 404

    def test_get_invalid_url_on_run(self, app):
        assert (
            app.get("/runs/new_run/invalid", expect_errors=True).status_int == 404
        )

    def test_post_valid_body(self, app):
        response = app.post_json("/runs/", dict(name="foo"))
        assert response.status_int == 200
        assert response.json == {}

    def test_create_new_run(self, app, session):
        app.post_json("/runs/", dict(name="foo"))
        assert session.scalars(select(Run).where(Run.name == "foo")).one().name == "foo"

    def test_allows_waiting_status(self, app, session, job_conf):
        app.post_json("/runs/", dict(name="foo"))
        app.post_json("/runs/foo/jobs/", job_conf | {"status": "waiting"})
        new_run = session.scalars(select(Run).where(Run.name == "foo")).one()
        assert new_run.jobs
        assert new_run.status == "waiting"

    def test_running_status_with_waiting_and_running_jobs(self, app, session, job_conf):
        session = session
        app.post_json("/runs/", dict(name="foo"))
        app.post_json("/runs/foo/jobs/", job_conf | {"status": "running"})
        app.post_json(
            "/runs/foo/jobs/", job_conf | {"status": "waiting", "job_id": "2"}
        )
        new_run = session.scalars(select(Run).where(Run.name == "foo")).one()
        assert new_run.status == "running"
        assert session.scalars(select(Job)).first()

    def test_create_then_get_new_run(self, app, job_conf):
        app.post_json("/runs/", job_conf | {"name": "foo"})
        response = app.get("/runs/")
        result = response.json[0]
        assert result["name"] == "foo"

    def test_no_json_posted(self, app):
        # this is just posting a dict in the body, no proper headers
        response = app.post("/runs/", dict(), expect_errors=True)
        assert response.status_int == 400
        assert response.json["message"] == "could not decode JSON body"

    def test_create_new_job(self, app, session, job_conf):
        app.post_json("/runs/", dict(name="foo"))
        app.post_json("/runs/foo/jobs/", job_conf | dict(status="queued"))
        new_job = session.scalars(select(Job).where(Job.job_id == "1")).one()
        assert new_job.job_id == "1"

    def test_delete_empty_run(self, app):
        app.post_json("/runs/", dict(name="foo"))
        app.delete("/runs/foo/")
        response = app.get("/runs/foo/", expect_errors=True)
        assert response.status_int == 404

    def test_delete_full_run(self, app):
        app.post_json("/runs/", dict(name="foo"))
        app.post_json("/runs/foo/", dict(user="test"))
        app.post_json("/runs/foo/", dict(job_id="9"))
        app.post_json("/runs/foo/", dict(job_id="12345"))
        app.delete("/runs/foo/")
        response = app.get("/runs/foo/jobs/12345/", expect_errors=True)
        assert response.status_int == 404

    def test_slice_valid(self, app):
        app.post_json("/runs/", dict(name="slice_valid"))
        print(app.get("/runs/slice_valid/").json)
        response = app.get("/runs/?fields=name,status")
        assert response.json == [
            dict(
                name="slice_valid",
                status="empty",
            )
        ]

    def test_runs_by_branch(self, app):
        run_a_name = "teuthology-2013-01-01_00:00:00-rados-next-testing-basic-plana"
        run_b_name = "teuthology-2013-01-02_00:00:00-big-master-testing-basic-plana"
        app.post_json("/runs/", dict(name=run_a_name))
        app.post_json("/runs/", dict(name=run_b_name))
        response = app.get("/runs/branch/master/")
        assert response.json[0]["name"] == run_b_name

    def test_runs_by_suite(self, app):
        run_a_name = "teuthology-2013-01-01_00:00:00-rados-next-testing-basic-plana"
        run_b_name = "teuthology-2013-01-02_00:00:00-big-master-testing-basic-plana"
        app.post_json("/runs/", dict(name=run_a_name))
        app.post_json("/runs/", dict(name=run_b_name))
        response = app.get("/runs/suite/rados/")
        assert response.json[0]["name"] == run_a_name

    def test_runs_by_branch_then_status(self, app):
        run_a_name = "teuthology-2013-01-01_00:00:00-rados-next-testing-basic-plana"
        run_b_name = "teuthology-2013-01-02_00:00:00-big-master-testing-basic-plana"
        app.post_json("/runs/", dict(name=run_a_name))
        app.post_json("/runs/", dict(name=run_b_name))
        response = app.get("/runs/branch/master/status/empty/")
        assert response.json[0]["name"] == run_b_name

    def test_runs_by_branch_then_suite(self, app):
        run_a_name = "teuthology-2013-01-01_00:00:00-rados-next-testing-basic-plana"
        run_b_name = "teuthology-2013-01-02_00:00:00-big-master-testing-basic-plana"
        app.post_json("/runs/", dict(name=run_a_name))
        app.post_json("/runs/", dict(name=run_b_name))
        response = app.get("/runs/branch/master/suite/big/")
        assert response.json[0]["name"] == run_b_name

    def test_runs_by_suite_then_branch(self, app):
        run_a_name = "teuthology-2013-01-01_00:00:00-rados-next-testing-basic-plana"
        run_b_name = "teuthology-2013-01-02_00:00:00-big-master-testing-basic-plana"
        app.post_json("/runs/", dict(name=run_a_name))
        app.post_json("/runs/", dict(name=run_b_name))
        response = app.get("/runs/suite/rados/branch/next/")
        assert response.json[0]["name"] == run_a_name

    def test_get_branches(self, app):
        run_a_name = "teuthology-2013-01-01_00:00:00-rados-next-testing-basic-plana"
        run_b_name = "teuthology-2013-01-02_00:00:00-big-master-testing-basic-plana"
        app.post_json("/runs/", dict(name=run_a_name))
        app.post_json("/runs/", dict(name=run_b_name))
        response = app.get("/runs/branch/")
        assert sorted(response.json) == ["master", "next"]

    def test_get_suites(self, app):
        run_a_name = "teuthology-2013-01-01_00:00:00-rados-next-testing-basic-plana"
        run_b_name = "teuthology-2013-01-02_00:00:00-big-master-testing-basic-plana"
        app.post_json("/runs/", dict(name=run_a_name))
        app.post_json("/runs/", dict(name=run_b_name))
        response = app.get("/runs/suite/")
        assert sorted(response.json) == ["big", "rados"]

    def test_get_suites_since_runs_by_branch(self, app):
        run_a_name = "teuthology-2013-01-01_00:00:00-rados-next-testing-basic-plana"
        run_b_name = "teuthology-2013-01-02_00:00:00-big-master-testing-basic-plana"
        app.post_json("/runs/", dict(name=run_a_name))
        app.post_json("/runs/", dict(name=run_b_name))
        response = app.get("/runs/branch/master/suite/")
        assert response.json == ["big"]

    def test_get_machine_types(self, app):
        run_a_name = "teuthology-2013-01-01_00:00:00-rados-next-testing-basic-plana"
        run_b_name = "teuthology-2013-01-02_00:00:00-big-master-testing-basic-vps"
        app.post_json("/runs/", dict(name=run_a_name))
        app.post_json("/runs/", dict(name=run_b_name))
        response = app.get("/runs/machine_type/")
        assert response.json == ["plana", "vps"]

    def test_get_runs_by_machine_types(self, app):
        run_a_name = "teuthology-2013-01-01_00:00:00-rados-next-testing-basic-plana"
        run_b_name = "teuthology-2013-01-02_00:00:00-big-master-testing-basic-vps"
        app.post_json("/runs/", dict(name=run_a_name))
        app.post_json("/runs/", dict(name=run_b_name))
        response = app.get("/runs/machine_type/vps/")
        assert response.json[0]["name"] == run_b_name

    def test_queued_fully(self, app, job_conf):
        run_names = ["run_one", "run_two"]
        for run_name in run_names:
            app.post_json("/runs/", dict(name=run_name))
            app.post_json(
                f"/runs/{run_name}/jobs/", job_conf | {"status": "queued"}
            )
            app.post_json(
                f"/runs/{run_name}/jobs/",
                job_conf | {"status": "queued", "job_id": "2"},
            )

        result = app.get("/runs/queued/").json
        result_names = sorted([r["name"] for r in result])
        assert result_names == sorted(run_names)

    def test_queued_partially(self, app, job_conf):
        run_names = ["run_one", "run_two"]
        for run_name in run_names:
            app.post_json("/runs/", dict(name=run_name))
            app.post_json(
                f"/runs/{run_name}/jobs/", job_conf | {"status": "queued"}
            )
            app.post_json(
                f"/runs/{run_name}/jobs/",
                job_conf | {"status": "dead", "job_id": "2"},
            )

        result = app.get("/runs/queued/").json
        result_names = sorted([r["name"] for r in result])
        assert result_names == sorted(run_names)

    def test_create_run_with_tags(self, app, session):
        app.post_json("/runs/", dict(name="tagged_run", tags=["squid"]))
        new_run = session.scalars(select(Run).where(Run.name == "tagged_run")).one()
        assert new_run.tags == ["squid"]

    def test_create_run_with_multiple_tags(self, app, session):
        app.post_json(
            "/runs/", dict(name="multi_tag", tags=["squid", "tracker-123"])
        )
        new_run = session.scalars(select(Run).where(Run.name == "multi_tag")).one()
        assert sorted(new_run.tags) == ["squid", "tracker-123"]

    def test_create_run_without_tags(self, app, session):
        app.post_json("/runs/", dict(name="untagged_run"))
        new_run = session.scalars(select(Run).where(Run.name == "untagged_run")).one()
        assert new_run.tags == []

    def test_create_run_tags_must_be_list(self, app):
        response = app.post_json(
            "/runs/", dict(name="bad", tags="not-a-list"), expect_errors=True
        )
        assert response.status_int == 400

    def test_tags_in_json_response(self, app):
        app.post_json("/runs/", dict(name="foo", tags=["reef", "squid"]))
        response = app.get("/runs/")
        assert sorted(response.json[0]["tags"]) == ["reef", "squid"]

    def test_filter_by_tags_query_param(self, app):
        app.post_json("/runs/", dict(name="run_a", tags=["reef"]))
        app.post_json("/runs/", dict(name="run_b", tags=["squid"]))
        app.post_json("/runs/", dict(name="run_c"))
        response = app.get("/runs/?tags=reef")
        assert len(response.json) == 1
        assert response.json[0]["name"] == "run_a"

    def test_filter_by_tags_query_param_multi(self, app):
        app.post_json("/runs/", dict(name="run_a", tags=["reef", "squid"]))
        app.post_json("/runs/", dict(name="run_b", tags=["squid"]))
        app.post_json("/runs/", dict(name="run_c", tags=["tentacle"]))
        response = app.get("/runs/?tags=squid")
        assert len(response.json) == 2
        got_names = sorted(r["name"] for r in response.json)
        assert got_names == ["run_a", "run_b"]

    def test_filter_by_comma_separated_tags(self, app):
        app.post_json("/runs/", dict(name="run_a", tags=["reef", "squid"]))
        app.post_json("/runs/", dict(name="run_b", tags=["squid"]))
        app.post_json("/runs/", dict(name="run_c", tags=["tentacle"]))
        response = app.get("/runs/?tags=reef,squid")
        assert len(response.json) == 1
        assert response.json[0]["name"] == "run_a"

    def test_filter_by_tags_no_substring_false_positive(self, app):
        app.post_json("/runs/", dict(name="run_abc", tags=["abc"]))
        app.post_json("/runs/", dict(name="run_xyz", tags=["xyz"]))
        response = app.get("/runs/?tags=bc")
        assert response.json == []

    def test_list_tags(self, app):
        app.post_json("/runs/", dict(name="run_a", tags=["reef", "tentacle"]))
        app.post_json("/runs/", dict(name="run_b", tags=["squid", "tentacle"]))
        app.post_json("/runs/", dict(name="run_c"))
        response = app.get("/runs/tags/")
        assert sorted(response.json) == ["reef", "squid", "tentacle"]

    def test_put_tags(self, app):
        app.post_json("/runs/", dict(name="foo"))
        app.put_json("/runs/foo/", dict(tags=["new-tag"]))
        response = app.get("/runs/foo/")
        assert response.json["tags"] == ["new-tag"]

    def test_put_tags_append(self, app):
        app.post_json("/runs/", dict(name="foo", tags=["old"]))
        app.put_json("/runs/foo/", dict(tags=["old", "new"]))
        response = app.get("/runs/foo/")
        assert sorted(response.json["tags"]) == ["new", "old"]

    def test_put_tags_must_be_list(self, app):
        app.post_json("/runs/", dict(name="foo"))
        response = app.put_json(
            "/runs/foo/", dict(tags="not-a-list"), expect_errors=True
        )
        assert response.status_int == 400

    def test_put_nonexistent_run(self, app):
        response = app.put_json(
            "/runs/nope/", dict(tags=["x"]), expect_errors=True
        )
        assert response.status_int == 404

    def test_put_tags_subset_removes(self, app):
        app.post_json("/runs/", dict(name="foo", tags=["a", "b"]))
        app.put_json("/runs/foo/", dict(tags=["b"]))
        assert app.get("/runs/foo/").json["tags"] == ["b"]
        assert app.get("/runs/tags/").json == ["b"]

    def test_put_empty_tags_clears(self, app):
        app.post_json("/runs/", dict(name="foo", tags=["a", "b"]))
        app.put_json("/runs/foo/", dict(tags=[]))
        assert app.get("/runs/foo/").json["tags"] == []

    def test_tags_are_stripped_and_deduplicated(self, app):
        app.post_json("/runs/", dict(name="foo"))
        app.put_json("/runs/foo/", dict(tags=[" a ", "a", ""]))
        assert app.get("/runs/foo/").json["tags"] == ["a"]

    def test_tag_of_max_length(self, app):
        tag = "x" * 256
        app.post_json("/runs/", dict(name="foo", tags=[tag]))
        assert app.get("/runs/foo/").json["tags"] == [tag]

    @pytest.mark.parametrize("method", ["post", "put"])
    def test_too_long_tag(self, app, method):
        response = self._write_tags(app, method, ["x" * 257])
        assert response.status_int == 400
        assert "at most 256 characters" in response.json["message"]

    @pytest.mark.parametrize("method", ["post", "put"])
    def test_tag_with_comma(self, app, method):
        response = self._write_tags(app, method, ["a,b"])
        assert response.status_int == 400
        assert "commas" in response.json["message"]

    @pytest.mark.parametrize("method", ["post", "put"])
    def test_tags_not_strings(self, app, method):
        response = self._write_tags(app, method, ["a", 1])
        assert response.status_int == 400

    @staticmethod
    def _write_tags(app, method, tags):
        if method == "post":
            return app.post_json(
                "/runs/", dict(name="foo", tags=tags), expect_errors=True
            )
        app.post_json("/runs/", dict(name="foo"))
        return app.put_json("/runs/foo/", dict(tags=tags), expect_errors=True)

    @pytest.mark.parametrize("body", [["foo"], "foo", 1])
    def test_post_body_not_object(self, app, body):
        response = app.post_json("/runs/", body, expect_errors=True)
        assert response.status_int == 400
        assert response.json["message"] == "the JSON body must be an object"

    @pytest.mark.parametrize("body", [["tags"], "mytags"])
    def test_put_body_not_object(self, app, body):
        app.post_json("/runs/", dict(name="foo", tags=["a"]))
        response = app.put_json("/runs/foo/", body, expect_errors=True)
        assert response.status_int == 400
        assert app.get("/runs/foo/").json["tags"] == ["a"]

    def test_filter_by_repeated_tags_param(self, app):
        app.post_json("/runs/", dict(name="run_a", tags=["reef", "squid"]))
        app.post_json("/runs/", dict(name="run_b", tags=["squid"]))
        response = app.get("/runs/?tags=reef&tags=squid")
        assert response.status_int == 200
        assert [run["name"] for run in response.json] == ["run_a"]


class TestRunTagsController:
    def test_get(self, app):
        app.post_json("/runs/", dict(name="foo", tags=["b", "a"]))
        assert app.get("/runs/foo/tags/").json == ["a", "b"]

    def test_get_missing_run(self, app):
        assert app.get("/runs/nope/tags/", expect_errors=True).status_int == 404

    def test_add_keeps_other_tags(self, app):
        app.post_json("/runs/", dict(name="foo", tags=["a"]))
        response = app.post_json("/runs/foo/tags/", dict(add=["b"]))
        assert response.json == ["a", "b"]
        assert app.get("/runs/foo/").json["tags"] == ["a", "b"]

    def test_add_existing_tag(self, app):
        app.post_json("/runs/", dict(name="foo", tags=["a"]))
        assert app.post_json("/runs/foo/tags/", dict(add=["a"])).json == ["a"]

    def test_remove_keeps_other_tags(self, app):
        app.post_json("/runs/", dict(name="foo", tags=["a", "b", "c"]))
        response = app.post_json("/runs/foo/tags/", dict(remove=["b", "nope"]))
        assert response.json == ["a", "c"]
        assert app.get("/runs/tags/").json == ["a", "c"]

    def test_add_and_remove(self, app):
        app.post_json("/runs/", dict(name="foo", tags=["a", "b"]))
        response = app.post_json(
            "/runs/foo/tags/", dict(add=["c"], remove=["a"])
        )
        assert response.json == ["b", "c"]

    def test_normalizes(self, app):
        app.post_json("/runs/", dict(name="foo"))
        response = app.post_json("/runs/foo/tags/", dict(add=[" a ", "a", ""]))
        assert response.json == ["a"]

    def test_interleaved_adds_keep_both(self, app):
        # Two clients each add a tag after reading the run. With PUT, the
        # second to write would put back the list it read, without the
        # first's tag.
        app.post_json("/runs/", dict(name="foo", tags=["a"]))
        assert app.get("/runs/foo/tags/").json == ["a"]  # the first reads
        assert app.get("/runs/foo/tags/").json == ["a"]  # the second reads
        app.post_json("/runs/foo/tags/", dict(add=["b"]))
        app.post_json("/runs/foo/tags/", dict(add=["c"]))
        assert app.get("/runs/foo/").json["tags"] == ["a", "b", "c"]

    def test_add_and_remove_same_tag(self, app):
        app.post_json("/runs/", dict(name="foo", tags=["a"]))
        response = app.post_json(
            "/runs/foo/tags/", dict(add=["a"], remove=["a"]), expect_errors=True
        )
        assert response.status_int == 400
        assert "both added and removed" in response.json["message"]
        assert app.get("/runs/foo/").json["tags"] == ["a"]

    @pytest.mark.parametrize(
        "body",
        [
            dict(tags=["a"]),
            dict(add="a"),
            dict(remove=[1]),
            dict(add=["a,b"]),
            dict(add=["x" * 257]),
            ["a"],
        ],
    )
    def test_invalid(self, app, body):
        app.post_json("/runs/", dict(name="foo", tags=["z"]))
        response = app.post_json("/runs/foo/tags/", body, expect_errors=True)
        assert response.status_int == 400
        assert app.get("/runs/foo/").json["tags"] == ["z"]

    def test_missing_run(self, app):
        response = app.post_json(
            "/runs/nope/tags/", dict(add=["a"]), expect_errors=True
        )
        assert response.status_int == 404


class TestRunControllerDateFilters:
    @pytest.fixture(scope="function", autouse=True)
    def runs(self, app):
        self.day1_runs = [
            "teuthology-2013-01-01_00:00:00-rados-next-testing-basic-plana",
            "teuthology-2013-01-01_00:00:01-nfs-next-testing-basic-plana",
            "teuthology-2013-01-01_00:00:02-rados-master-testing-basic-plana",
            "teuthology-2013-01-01_00:00:03-nfs-master-testing-basic-plana",
        ]
        self.day2_runs = [
            "teuthology-2013-01-02_00:00:00-rados-next-testing-basic-plana",
            "teuthology-2013-01-02_00:00:01-nfs-next-testing-basic-plana",
            "teuthology-2013-01-02_00:00:02-rados-master-testing-basic-plana",
            "teuthology-2013-01-02_00:00:03-nfs-master-testing-basic-plana",
        ]
        self.day3_runs = [
            "teuthology-2013-01-03_00:00:00-rados-next-testing-basic-plana",
            "teuthology-2013-01-03_00:00:01-nfs-next-testing-basic-plana",
            "teuthology-2013-01-03_00:00:02-rados-master-testing-basic-plana",
            "teuthology-2013-01-03_00:00:03-nfs-master-testing-basic-plana",
        ]
        self.day4_runs = [
            "teuthology-2013-01-04_00:00:00-rados-next-testing-basic-plana",
            "teuthology-2013-01-04_00:00:01-nfs-next-testing-basic-plana",
            "teuthology-2013-01-04_00:00:02-rados-master-testing-basic-plana",
            "teuthology-2013-01-04_00:00:03-nfs-master-testing-basic-plana",
        ]
        for run in self.day1_runs + self.day2_runs + self.day3_runs + self.day4_runs:
            app.post_json("/runs/", dict(name=run))

    def test_date_filter_finds_runs(self, app):
        response = app.get("/runs/date/2013-01-02/")
        assert response.status_int == 200
        got_names = [run["name"] for run in response.json]
        assert got_names == sorted(self.day2_runs, reverse=True)

    def test_bad_date_returns_error(self, app):
        response = app.get("/runs/date/2097-13-32/", expect_errors=True)
        assert response.json.get("message").startswith("date format must match")

    def test_date_range_filter_finds_runs(self, app):
        response = app.get("/runs/date/from/2013-01-02/to/2013-01-03/")
        got_names = [run["name"] for run in response.json]
        assert sorted(got_names) == sorted(self.day2_runs + self.day3_runs)

    def test_bad_date_range_returns_error(self, app):
        response = app.get(
            "/runs/date/from/yesterday/to/2097-13-32/", expect_errors=True
        )
        assert response.json.get("message").startswith("date format must match")

    def test_branch_and_since(self, app):
        response = app.get("/runs/branch/next/?since=2013-01-03")
        got_names = sorted(run["name"] for run in response.json)
        assert got_names == self.day3_runs[0:2] + self.day4_runs[0:2]

    def test_suite_and_since(self, app):
        response = app.get("/runs/suite/nfs/?since=2013-01-03")
        got_names = sorted(run["name"] for run in response.json)
        assert got_names == (self.day3_runs + self.day4_runs)[1::2]

    def test_suite_and_branch_and_since(self, app):
        response = app.get("/runs/suite/nfs/branch/next/?since=2013-01-03")
        got_names = sorted(run["name"] for run in response.json)
        assert got_names == [self.day3_runs[1], self.day4_runs[1]]


class TestRunControllerDateFiltersUTC:
    def test_branch_and_since(self, app, monkeypatch):
        import pytz

        import paddles.util

        monkeypatch.setattr(paddles.util, "localtz", pytz.UTC)

        day3_runs = [
            "teuthology-2013-01-03_00:00:00-rados-next-testing-basic-plana",
            "teuthology-2013-01-03_00:00:01-nfs-next-testing-basic-plana",
        ]
        day4_runs = [
            "teuthology-2013-01-04_00:00:00-rados-next-testing-basic-plana",
            "teuthology-2013-01-04_00:00:01-nfs-next-testing-basic-plana",
        ]
        for run in day3_runs + day4_runs:
            app.post_json("/runs/", dict(name=run))

        response = app.get("/runs/branch/next/?since=2013-01-03")
        got_names = sorted(run["name"] for run in response.json)
        assert got_names == day3_runs + day4_runs
