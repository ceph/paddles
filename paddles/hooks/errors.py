import logging
from os import path

from pecan import redirect, request
from pecan.hooks import PecanHook
from webob import exc
from webob.response import Response as WebObResponse

from paddles.exceptions import PaddlesError

log = logging.getLogger(__name__)


def json_error_response(status_int, message):
    return WebObResponse(
        json_body={"message": message},
        content_type="application/json",
        status=status_int,
    )


def redirect_error(exc: PaddlesError):
    msg = str(exc) or getattr(exc, "message", None)
    url = exc.url
    if msg:
        request.context["error_message"] = msg
        url = path.join(url, "?error_message=%s" % msg)
    redirect(url, internal=True)


def _http_exception_message(error):
    if error.detail:
        return str(error.detail)
    if error.title:
        return str(error.title)
    return "request failed"


def rollback_request_session(state):
    """
    Discard what a failed request wrote. This hook runs before
    SessionHook.on_error, and its internal redirect or returned response
    keeps that from running, so SessionHook.after would otherwise commit
    the request's session: on a redirect it still sees the original status
    (200), and it commits on a 400.
    """
    session = getattr(getattr(state, "request", None), "session", None)
    if session is not None:
        session.rollback()


class PaddlesErrorHook(PecanHook):
    def on_error(self, state, e):
        if isinstance(e, exc.HTTPRedirection):
            # e.g. pecan's trailing-slash redirect. Leave it alone so the
            # Location header survives; clients like teuthology follow it.
            return None

        rollback_request_session(state)

        if isinstance(e, PaddlesError):
            redirect_error(e)
            return

        if isinstance(e, exc.HTTPException):
            return json_error_response(e.status_int, _http_exception_message(e))

        log.exception("Unhandled error")
        return json_error_response(500, "internal server error")
