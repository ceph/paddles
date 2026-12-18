import concurrent.futures
from datetime import datetime

import pytest
import requests


class TestRunTagsRace:
    """
    Many clients change one run's tags at once, through POST
    /runs/<name>/tags/: every change must survive.
    """

    @pytest.fixture()
    def run(self, paddles_server_url):
        name = "test-run-tags-" + datetime.now().strftime("%Y-%m-%dT%H:%M:%S.%f")
        resp = requests.post(paddles_server_url + "/runs/", json=dict(name=name))
        resp.raise_for_status()
        yield name
        resp = requests.delete(paddles_server_url + "/runs/" + name + "/")
        resp.raise_for_status()

    def _change(self, url, body):
        resp = requests.post(url, json=body)
        resp.raise_for_status()
        return resp.json()

    def test_concurrent_adds(self, paddles_server_url, run):
        url = paddles_server_url + "/runs/" + run + "/tags/"
        tags = ["tag-%02d" % n for n in range(40)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
            after = list(pool.map(lambda tag: self._change(url, dict(add=[tag])), tags))
        for tag, tags_after in zip(tags, after):
            assert tag in tags_after
        assert sorted(requests.get(url).json()) == tags

    def test_concurrent_adds_and_removes(self, paddles_server_url, run):
        url = paddles_server_url + "/runs/" + run + "/tags/"
        old = ["old-%02d" % n for n in range(20)]
        new = ["new-%02d" % n for n in range(20)]
        self._change(url, dict(add=old))
        changes = [dict(add=[tag]) for tag in new] + [dict(remove=[tag]) for tag in old]
        with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
            list(pool.map(lambda body: self._change(url, body), changes))
        assert sorted(requests.get(url).json()) == new
