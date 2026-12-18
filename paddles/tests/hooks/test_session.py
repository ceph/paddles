import pytest

from paddles.hooks.session import SessionHook


class FakeSession:
    def __init__(self):
        self.calls = []

    def commit(self):
        self.calls.append("commit")

    def rollback(self):
        self.calls.append("rollback")

    def close(self):
        self.calls.append("close")


class State:
    def __init__(self, status_int):
        self.request = type("Request", (), {"session": FakeSession()})()
        self.response = type("Response", (), {"status_int": status_int})()


class TestSessionHookAfter:
    @pytest.mark.parametrize("status", [200, 201, 302])
    def test_commits_success(self, status):
        state = State(status)
        SessionHook(bind=None).after(state)
        assert state.request.session.calls == ["commit", "close"]

    @pytest.mark.parametrize("status", [400, 403, 404, 500, 503])
    def test_rolls_back_errors(self, status):
        state = State(status)
        SessionHook(bind=None).after(state)
        assert state.request.session.calls == ["rollback", "close"]
