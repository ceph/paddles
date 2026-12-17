import pytest
from pecan import request
from sqlalchemy import select
from webob import exc

from paddles.controllers import error
from paddles.controllers.jobs import JobsController
from paddles.exceptions import InvalidRequestError
from paddles.models import Run


class TestErrorEndpoints:
    def test_missing_run_jobs_list(self, app):
        response = app.get("/runs/nonexistent-run/jobs/", expect_errors=True)
        assert response.status_code == 404
        assert response.content_type == "application/json"
        assert "not found" in response.json["message"].lower()

    def test_invalid_json_body(self, app):
        response = app.post(
            "/runs/",
            params="not json",
            headers={"Content-Type": "application/json"},
            expect_errors=True,
        )
        assert response.status_code == 400
        assert response.content_type == "application/json"
        assert "json" in response.json["message"].lower()

    def test_invalid_node_count(self, app):
        response = app.get("/nodes/?count=not-a-number", expect_errors=True)
        assert response.status_code == 400
        assert response.content_type == "application/json"
        assert "integer" in response.json["message"].lower()

    def test_node_lock_requires_locked_by(self, app):
        app.post_json("/nodes/", {"name": "test-node"})
        response = app.put_json(
            "/nodes/test-node/lock/",
            {"locked": True},
            expect_errors=True,
        )
        assert response.status_code == 400
        assert response.content_type == "application/json"
        assert "locked_by" in response.json["message"].lower()

    def test_unknown_url_returns_json_404(self, app):
        response = app.get("/a/bogus/url", expect_errors=True)
        assert response.status_code == 404
        assert response.content_type == "application/json"
        assert "message" in response.json

    def test_missing_run_returns_json_404(self, app):
        response = app.get("/runs/does-not-exist/", expect_errors=True)
        assert response.status_code == 404
        assert response.content_type == "application/json"
        assert "not found" in response.json["message"].lower()

    def test_missing_job_returns_json_404(self, app):
        app.post_json("/runs/", {"name": "foo"})
        response = app.get("/runs/foo/jobs/999/", expect_errors=True)
        assert response.status_code == 404
        assert response.content_type == "application/json"
        assert "not found" in response.json["message"].lower()

    def test_missing_trailing_slash_redirects_with_location(self, app, job_conf):
        # teuthology's get_run()/get_jobs(run, job_id) build these URLs and
        # rely on requests following the redirect
        app.post_json("/runs/foo/jobs/", job_conf | {"name": "foo"})
        for path in ("/runs/foo", "/runs/foo/jobs/1"):
            response = app.get(path, status=302)
            assert response.headers["Location"].endswith(path + "/")
            assert app.get(path + "/").status_int == 200


class TestErrorsRollBack:
    """
    A request that ends in an error must not commit what it wrote before
    failing.
    """

    @staticmethod
    def _fail_after_write(failure):
        def create_job(self, data):
            request.session.add(Run("written-before-error"))
            request.session.flush()
            failure()

        return create_job

    def _post_and_check(self, app, session, monkeypatch, failure, status):
        monkeypatch.setattr(
            JobsController, "_create_job", self._fail_after_write(failure)
        )
        response = app.post_json(
            "/runs/foo/jobs/", {"job_id": 1, "name": "foo"}, expect_errors=True
        )
        assert response.status_int == status
        names = session.scalars(select(Run.name)).all()
        assert "written-before-error" not in names
        # the run auto-created by this request is rolled back too
        assert "foo" not in names

    @pytest.mark.parametrize(
        "url, status",
        [
            ("/errors/invalid/", 400),
            ("/errors/forbidden/", 403),
            ("/errors/not_found/", 404),
            ("/errors/unavailable/", 503),
        ],
    )
    def test_api_error(self, app, session, monkeypatch, url, status):
        def failure():
            error(url, "failed after writing")

        self._post_and_check(app, session, monkeypatch, failure, status)

    def test_paddles_error_from_a_model(self, app, session, monkeypatch):
        def failure():
            raise InvalidRequestError("failed after writing")

        self._post_and_check(app, session, monkeypatch, failure, 400)

    def test_http_exception(self, app, session, monkeypatch):
        def failure():
            raise exc.HTTPBadRequest("failed after writing")

        self._post_and_check(app, session, monkeypatch, failure, 400)

    def test_unhandled_exception(self, app, session, monkeypatch):
        def failure():
            raise RuntimeError("failed after writing")

        self._post_and_check(app, session, monkeypatch, failure, 500)
