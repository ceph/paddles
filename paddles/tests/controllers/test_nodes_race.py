import asyncio
import concurrent.futures
import json
import threading
from queue import Queue

import httpx
import pytest
import requests


@pytest.fixture
def user_count():
    return 20


@pytest.fixture
def user_names(user_count):
    return [f"user{i + 1:03}" for i in range(user_count)]


@pytest.fixture
def node_count() -> int:
    return 20


@pytest.fixture
def node_names(node_count):
    return [f"node{i + 1:03}" for i in range(node_count)]


@pytest.fixture
def machine_type():
    return "mtype"


@pytest.fixture
def nodes(node_names, machine_type, paddles_server_url):
    for name in node_names:
        response = requests.post(
            f"{paddles_server_url}/nodes/",
            json.dumps(
                dict(name=name, machine_type=machine_type, up=True, locked=False)
            ),
        )
        assert response.ok, f"{response.status_code} {response.text}"
    assert len(requests.get(f"{paddles_server_url}/nodes/").json()) == len(node_names)
    yield
    for name in node_names:
        response = requests.delete(f"{paddles_server_url}/nodes/{name}/")
        assert response.ok, f"{response.status_code} {response.text}"
    assert requests.get(f"{paddles_server_url}/nodes/").json() == []


class TestNodesLockingRace(object):
    nodes_per_attempt = 2
    attempts_per_user = 2
    queue_size = 0

    @pytest.mark.asyncio
    async def test_node_lock_race_async(
        self,
        paddles_server_url,
        user_count,
        user_names,
        machine_type,
        node_count,
        nodes,
    ):
        attempts_remaining = {user: self.attempts_per_user for user in user_names}
        requests_ = []
        async with httpx.AsyncClient() as client:
            while sum(attempts_remaining.values()):
                for user in attempts_remaining.keys():
                    request = client.post(
                        f"{paddles_server_url}/nodes/lock_many/",
                        json=dict(
                            count=self.nodes_per_attempt,
                            machine_type=machine_type,
                            description=f"desc {user}",
                            locked_by=user,
                        ),
                    )
                    requests_.append(request)
                    attempts_remaining[user] -= 1
            responses = await asyncio.gather(*requests_)

        statuses = [r.status_code for r in responses]
        expected_successes = min(
            (node_count / self.nodes_per_attempt),
            (user_count * self.attempts_per_user),
        )
        assert statuses.count(200) == expected_successes
        assert statuses.count(503) == user_count * self.attempts_per_user - expected_successes
        assert statuses.count(500) == 0
        seen = set()
        for resp in responses:
            if resp.status_code != 200:
                continue
            for node in resp.json():
                assert node["name"] not in seen, node["name"]
                seen.add(node["name"])
        assert len(seen) == node_count
        for resp in responses:
            if resp.status_code == 200:
                assert len(resp.json()) == self.nodes_per_attempt

        response = requests.get(f"{paddles_server_url}/nodes/")
        assert response.ok
        nodes = response.json()
        assert len(nodes) == node_count
        for node in nodes:
            assert node["locked"] is True, f"{node['name']} not locked as expected"

    def test_node_lock_race_threaded(
        self, paddles_server_url, user_names, machine_type, node_count, nodes
    ):
        def lock_attempt(user, count):
            response = requests.post(
                f"{paddles_server_url}/nodes/lock_many/",
                json.dumps(
                    dict(
                        count=count,
                        machine_type=machine_type,
                        description=f"desc {user}",
                        locked_by=user,
                    )
                ),
                headers={"content-type": "application/json"},
            )
            return dict(text=response.text, status=response.status_code)

        in_queue = Queue(maxsize=self.queue_size)
        out_queue = Queue()

        def worker():
            while not in_queue.empty():
                item = in_queue.get(timeout=1)
                result = lock_attempt(item["user"], item["count"])
                out_queue.put({"user": item["user"], "result": result["status"]})
                in_queue.task_done()

        attempts_remaining = {user: self.attempts_per_user for user in user_names}
        while sum(attempts_remaining.values()):
            for user in attempts_remaining.keys():
                in_queue.put({"user": user, "count": self.nodes_per_attempt})
                attempts_remaining[user] -= 1
        threading.Thread(target=worker, daemon=True).start()

        in_queue.join()
        response = requests.get(f"{paddles_server_url}/nodes/")
        assert response.ok
        nodes = response.json()
        assert len(nodes) == node_count
        for node in nodes:
            assert node["locked"] is True, f"{node['name']} not locked as expected"
        assert len(response.json()) == node_count
        assert set([node["locked"] for node in response.json()]) == {True}


class TestNodesControllerNew(object):
    def test_lock_many_threaded(
        self, paddles_server_url, user_names, machine_type, node_count, nodes
    ):
        num_per_attempt = node_count

        def lock_attempt(user, queue):
            response = requests.post(
                f"{paddles_server_url}/nodes/lock_many/",
                json.dumps(
                    dict(
                        count=num_per_attempt,
                        machine_type=machine_type,
                        description="desc",
                        locked_by=user,
                    )
                ),
                headers={"content-type": "application/json"},
            )
            results = queue.get()
            results.append(dict(text=response.text, status_int=response.status_code))
            queue.put(results)

        jobs = []
        queue = Queue()
        queue.put([])
        for user in user_names:
            proc = threading.Thread(target=lock_attempt, args=(user, queue))
            jobs.append(proc)
        for job in jobs:
            job.start()
        for job in jobs:
            job.join()
        results = queue.get()
        statuses = [result["status_int"] for result in results]
        should_succeed = min(len(user_names), int(node_count / num_per_attempt))
        assert statuses.count(200) == should_succeed
        got_nodes = requests.get(
            f"{paddles_server_url}/nodes/?machine_type={machine_type}"
        ).json()
        statuses = [node["locked"] for node in got_nodes]
        print(statuses)
        num_locked = statuses.count(True)
        assert num_locked == should_succeed * num_per_attempt


class TestSingleNodeLockRace(object):
    def test_node_lock_one_winner(
        self, paddles_server_url, user_names, node_names, nodes
    ):
        def lock_attempt(attempt):
            name, user = attempt
            response = requests.put(
                f"{paddles_server_url}/nodes/{name}/lock",
                json.dumps(
                    dict(locked=True, locked_by=user, description=f"desc {user}")
                ),
                headers={"content-type": "application/json"},
            )
            return name, user, response

        # grouped by node, so the pool sends every user at the same node at once
        attempts = [(name, user) for name in node_names for user in user_names]
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as executor:
            results = list(executor.map(lock_attempt, attempts))

        winners = {name: [] for name in node_names}
        for name, user, response in results:
            if response.status_code == 200:
                winners[name].append(user)
            else:
                assert response.status_code == 403, response.text
        for name in node_names:
            assert len(winners[name]) == 1, f"{name} locked by {winners[name]}"
            node = requests.get(f"{paddles_server_url}/nodes/{name}/").json()
            assert node["locked"] is True
            assert node["locked_by"] == winners[name][0]
            assert node["description"] == f"desc {winners[name][0]}"
