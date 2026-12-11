"""Tests for client.py and the node. All HTTP is mocked; nothing reaches the API.
Run from the comfyui folder: python -m unittest discover -s tests   (or pytest tests)"""
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import client  # noqa: E402
import nodes  # noqa: E402
from client import ScreenCompositorError, run_composite  # noqa: E402

KEY = "sc_live_TESTKEY_never_shown"


class Resp(io.BytesIO):
    def __init__(self, status=200, body=b""):
        super().__init__(body if isinstance(body, bytes) else json.dumps(body).encode())
        self.status = status


def http_error(url, status, body):
    return urllib.error.HTTPError(url, status, "err", {}, io.BytesIO(json.dumps(body).encode()))


class FakeAPI:
    """Stands in for urllib.request.urlopen and records every request."""

    def __init__(self, job_start, polls):
        self.job_start, self.polls, self.requests = job_start, list(polls), []

    def __call__(self, req, timeout=None):
        url, method = req.full_url, req.get_method()
        self.requests.append(req)
        if url.endswith("/uploads"):
            kind = json.loads(req.data)["kind"]
            return Resp(200, {"ref": f"storage:{kind}", "upload_url": f"https://up/{kind}", "method": "PUT"})
        if url.startswith("https://up/"):
            return Resp(200)
        if url.endswith("/api/v1/jobs"):
            start = self.job_start
            if isinstance(start, Exception):
                raise start
            return start
        if url.endswith("/cancel"):
            return Resp(200, {"status": "cancelled"})
        if "/api/v1/jobs/" in url and method == "GET":
            p = self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]
            return Resp(200, p)
        if url.startswith("https://dl/"):
            return Resp(200, b"video-bytes")
        raise AssertionError(f"unexpected {method} {url}")


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.plate = os.path.join(self.dir, "shot.mp4")
        self.insert = os.path.join(self.dir, "app.mov")
        for p in (self.plate, self.insert):
            with open(p, "wb") as fh:
                fh.write(b"x")
        self.out_dir = os.path.join(self.dir, "out")

    def run_with(self, api, **kw):
        with mock.patch.object(client.urllib.request, "urlopen", api), mock.patch.object(client.time, "sleep"):
            return run_composite(KEY, self.plate, self.insert, self.out_dir, sleep=lambda s: None, **kw)

    def assert_no_key(self, exc):
        self.assertNotIn(KEY, str(exc))
        self.assertNotIn(KEY, repr(exc))


DONE = {"id": "j1", "status": "done", "seconds": 4.2, "cost_cents": 50,
        "files": {"composite.mp4": "https://dl/composite.mp4"},
        "warnings": ["1.0-1.4 s: motion blur"], "notes": ["The screen is about 220 px wide in this shot."]}


class TestClient(Base):
    def test_happy_path(self):
        api = FakeAPI(Resp(202, {"id": "j1", "status": "queued"}), [{"id": "j1", "status": "running"}, DONE])
        path, job, messages = self.run_with(api, focus_match=0.25, loop_insert=True, insert_start_s=2.0)
        self.assertEqual(path, os.path.join(self.out_dir, "screen_compositor_j1.mp4"))
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(), b"video-bytes")
        self.assertEqual(messages, ["1.0-1.4 s: motion blur", "The screen is about 220 px wide in this shot."])
        start = [r for r in api.requests if r.full_url.endswith("/api/v1/jobs")][0]
        self.assertEqual(json.loads(start.data), {"plate": "storage:plate", "insert": "storage:insert",
                                                  "options": {"insert_start_s": 2.0, "loop_insert": True,
                                                              "focus_match": 0.25}})
        self.assertEqual(start.get_header("Authorization"), f"Bearer {KEY}")
        self.assertTrue(start.get_header("Idempotency-key"))
        self.assertTrue(start.full_url.startswith("https://screencompositor.app/"))
        puts = [r for r in api.requests if r.full_url.startswith("https://up/")]
        self.assertEqual([r.get_method() for r in puts], ["PUT", "PUT"])
        self.assertEqual(puts[0].get_header("Content-type"), "video/mp4")
        self.assertEqual(puts[1].get_header("Content-type"), "video/quicktime")
        # The signed upload URL and the download URL never get the key.
        for r in api.requests:
            if not r.full_url.startswith("https://screencompositor.app/"):
                self.assertIsNone(r.get_header("Authorization"))

    def test_api_error(self):
        err = http_error("https://screencompositor.app/api/v1/jobs", 429,
                         {"error": {"code": "too_many_jobs", "message": "2 jobs are already running"}})
        with self.assertRaises(ScreenCompositorError) as cm:
            self.run_with(FakeAPI(err, []))
        self.assertIn("2 jobs are already running", str(cm.exception))
        self.assertIn("too_many_jobs", str(cm.exception))
        self.assert_no_key(cm.exception)

    def test_failed_job(self):
        api = FakeAPI(Resp(202, {"id": "j2", "status": "running"}),
                      [{"id": "j2", "status": "failed", "error": "no green screen found in the shot"}])
        with self.assertRaises(ScreenCompositorError) as cm:
            self.run_with(api)
        self.assertIn("ended failed: no green screen found in the shot", str(cm.exception))
        self.assert_no_key(cm.exception)

    def test_timeout_cancels_job(self):
        t = [0.0]

        def clock():
            t[0] += 400.0
            return t[0]

        api = FakeAPI(Resp(202, {"id": "j3", "status": "running"}), [{"id": "j3", "status": "running"}])
        with self.assertRaises(ScreenCompositorError) as cm:
            self.run_with(api, clock=clock, timeout_seconds=1200)
        self.assertIn("did not finish within 20 minutes", str(cm.exception))
        self.assertTrue(any(r.full_url.endswith("/jobs/j3/cancel") for r in api.requests))
        self.assert_no_key(cm.exception)

    def test_key_never_in_messages_even_if_echoed(self):
        err = http_error("https://screencompositor.app/api/v1/jobs", 401,
                         {"error": {"code": "unauthorized", "message": f"bad key {KEY}"}})
        with self.assertRaises(ScreenCompositorError) as cm:
            self.run_with(FakeAPI(err, []))
        self.assert_no_key(cm.exception)
        self.assertIn("unauthorized", str(cm.exception))

    def test_missing_key(self):
        with self.assertRaises(ScreenCompositorError) as cm:
            run_composite("", self.plate, self.insert, self.out_dir)
        self.assertIn("SC_API_KEY", str(cm.exception))


class TestNode(Base):
    def test_mappings(self):
        self.assertIn("ScreenCompositorReplaceScreen", nodes.NODE_CLASS_MAPPINGS)
        self.assertEqual(nodes.NODE_DISPLAY_NAME_MAPPINGS["ScreenCompositorReplaceScreen"],
                         "Screen Compositor: Replace Screen")
        req = nodes.ScreenCompositorReplaceScreen.INPUT_TYPES()["required"]
        self.assertEqual(req["focus_match"][1]["default"], 1.0)
        self.assertEqual(len(nodes.ScreenCompositorReplaceScreen.RETURN_TYPES), 2)

    def test_node_uses_env_key_and_output_folder(self):
        api = FakeAPI(Resp(202, {"id": "j1", "status": "queued"}), [DONE])
        cwd = os.getcwd()
        os.chdir(self.dir)  # no ComfyUI here, so output falls back to ./output
        try:
            with mock.patch.dict(os.environ, {"SC_API_KEY": KEY}), \
                    mock.patch.object(client.urllib.request, "urlopen", api), \
                    mock.patch.object(client.time, "sleep"):
                path, notes = nodes.ScreenCompositorReplaceScreen().run(
                    self.plate, self.insert, "", 1.0, False, 0.0)
        finally:
            os.chdir(cwd)
        self.assertEqual(os.path.realpath(path),
                         os.path.realpath(os.path.join(self.dir, "output", "screen_compositor",
                                                       "screen_compositor_j1.mp4")))
        self.assertIn("motion blur", notes)
        start = [r for r in api.requests if r.full_url.endswith("/api/v1/jobs")][0]
        self.assertEqual(start.get_header("Authorization"), f"Bearer {KEY}")

    def test_node_error_hides_key(self):
        err = http_error("https://screencompositor.app/api/v1/jobs", 402,
                         {"error": {"code": "insufficient_credit", "message": "not enough credit"}})
        with mock.patch.object(client.urllib.request, "urlopen", FakeAPI(err, [])), \
                mock.patch.object(client.time, "sleep"):
            with self.assertRaises(RuntimeError) as cm:
                nodes.ScreenCompositorReplaceScreen().run(self.plate, self.insert, KEY, 1.0, False, 0.0)
        self.assertIn("not enough credit", str(cm.exception))
        self.assert_no_key(cm.exception)


if __name__ == "__main__":
    unittest.main()
