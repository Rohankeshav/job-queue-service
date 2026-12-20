"""Submit echo jobs as fast as each Locust user can.

The API key comes from JOBQUEUE_API_KEY. The runner sets it; the key is not stored here.

    uv run locust -f loadtest/locustfile.py --headless -u 8 -r 8 -t 60s --host http://127.0.0.1:8000
"""

import os

from locust import HttpUser, constant, task


class SubmitJob(HttpUser):
    wait_time = constant(0)

    def on_start(self) -> None:
        self.key = os.environ["JOBQUEUE_API_KEY"]

    @task
    def submit(self) -> None:
        self.client.post(
            "/jobs",
            json={"kind": "echo", "payload": {}},
            headers={"Authorization": f"Bearer {self.key}"},
            name="POST /jobs",
        )
