"""Small Screen Compositor API client, standard library only.

API docs: https://screencompositor.app/docs
Used by nodes.py and by tests/test_client.py.
"""
import json
import mimetypes
import os
import shutil
import time
import urllib.error
import urllib.request
import uuid

BASE_URL = "https://screencompositor.app"
API = BASE_URL + "/api/v1"
USER_AGENT = "ComfyUI-ScreenCompositor/0.1.0"

# The docs: poll every 10 seconds; "a 10-second shot usually takes 3 to 9 minutes; a hard one can take over 20".
# Shots are at most 60 s, so we wait up to an hour, then cancel (cancelled jobs are not charged).
POLL_SECONDS = 10
TIMEOUT_SECONDS = 60 * 60
END_STATES = ("done", "failed", "cancelled")


class ScreenCompositorError(RuntimeError):
    """A plain message from the API or about the job. Never contains the API key."""


class _Stopped(Exception):
    pass


def _clean(text, api_key):
    text = str(text)
    return text.replace(api_key, "[key]") if api_key else text


def _call(method, url, api_key=None, body=None, headers=None, data=None, timeout=60):
    """Returns (status, parsed JSON or None, raw text). HTTP errors are returned, not raised."""
    h = {"User-Agent": USER_AGENT}
    if api_key:
        h["Authorization"] = f"Bearer {api_key}"
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read() or b""
    text = raw.decode("utf-8", "replace")
    try:
        parsed = json.loads(text) if text else None
    except ValueError:
        parsed = None
    return status, parsed, text


def _check(status, parsed, text, api_key, what):
    if status < 400:
        return
    err = (parsed or {}).get("error") if isinstance(parsed, dict) else None
    err = err if isinstance(err, dict) else {}
    message = err.get("message") or text.strip()[:300] or "no details"
    code = err.get("code")
    tail = f" ({code}, HTTP {status})" if code else f" (HTTP {status})"
    raise ScreenCompositorError(_clean(f"{what} failed: {message}{tail}", api_key))


def _lines(value):
    out = []
    for item in value or []:
        if isinstance(item, dict):
            item = item.get("message") or item.get("text") or ", ".join(f"{k}: {v}" for k, v in item.items())
        out.append(str(item))
    return out


def upload(api_key, kind, path):
    """POST /uploads, then PUT the file to the returned upload_url. Returns the ref."""
    filename = os.path.basename(path)
    status, up, text = _call("POST", f"{API}/uploads", api_key, body={"kind": kind, "filename": filename}, timeout=30)
    _check(status, up, text, api_key, f"Upload link for the {kind}")
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        # The upload URL is signed; the API key is not sent to it.
        status, _, _ = _call((up.get("method") or "PUT").upper(), up["upload_url"], data=fh,
                             headers={"Content-Type": content_type, "Content-Length": str(size)}, timeout=600)
    if status >= 400:
        raise ScreenCompositorError(f"Uploading the {kind} failed (HTTP {status}).")
    return up["ref"]


def start_job(api_key, plate_ref, insert_ref, options):
    body = {"plate": plate_ref, "insert": insert_ref, "options": options}
    # One key for this job; a repeat with the same key returns the first job instead of charging again.
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    for attempt in range(3):
        try:
            status, job, text = _call("POST", f"{API}/jobs", api_key, body=body, headers=headers, timeout=60)
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == 2:
                raise ScreenCompositorError("Could not reach Screen Compositor to start the job.")
            time.sleep(3)
            continue
        code = ((job or {}).get("error") or {}).get("code") if isinstance(job, dict) else None
        if status == 409 and code == "idempotency_key_in_use" and attempt < 2:
            time.sleep(3)
            continue
        _check(status, job, text, api_key, "Starting the job")
        return job
    raise ScreenCompositorError("Could not start the job.")


def cancel_job(api_key, job_id):
    """Best effort. A cancelled job costs nothing."""
    try:
        _call("POST", f"{API}/jobs/{job_id}/cancel", api_key, timeout=30)
    except Exception:
        pass


def wait_for_job(api_key, job, poll_seconds=POLL_SECONDS, timeout_seconds=TIMEOUT_SECONDS,
                 sleep=None, clock=time.monotonic, should_stop=None):
    deadline = clock() + timeout_seconds
    try:
        while job.get("status") not in END_STATES:
            if should_stop and should_stop():
                raise _Stopped()
            if clock() >= deadline:
                cancel_job(api_key, job["id"])
                raise ScreenCompositorError(
                    f"The job did not finish within {timeout_seconds // 60} minutes, so it was cancelled. "
                    "Cancelled jobs are not charged.")
            (sleep or time.sleep)(poll_seconds)
            try:
                status, polled, text = _call("GET", f"{API}/jobs/{job['id']}", api_key, timeout=60)
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                continue  # passing network error; ask again next round
            if status >= 500:
                continue
            _check(status, polled, text, api_key, "Checking the job")
            job = polled
    except ScreenCompositorError:
        raise
    except _Stopped:
        cancel_job(api_key, job["id"])
        raise ScreenCompositorError("Stopped. The job was cancelled and is not charged.")
    except BaseException:
        # Stopped from outside (Ctrl+C and the like): stop the job too so it is not charged.
        cancel_job(api_key, job["id"])
        raise
    if job["status"] != "done":
        reason = job.get("error") or "no reason given"
        if isinstance(reason, dict):
            reason = reason.get("message") or str(reason)
        raise ScreenCompositorError(_clean(f"The job ended {job['status']}: {reason}", api_key))
    return job


def download(url, out_path):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=600) as resp, open(out_path, "wb") as fh:
            shutil.copyfileobj(resp, fh, 1 << 20)
    except urllib.error.HTTPError as e:
        raise ScreenCompositorError(f"Downloading the result failed (HTTP {e.code}).")
    return out_path


def run_composite(api_key, plate_path, insert_path, out_dir, *, insert_start_s=0.0, loop_insert=False,
                  focus_match=1.0, poll_seconds=POLL_SECONDS, timeout_seconds=TIMEOUT_SECONDS,
                  sleep=None, clock=time.monotonic, should_stop=None):
    """Upload both files, run one job and save composite.mp4 into out_dir.

    Returns (path, job, messages): messages are the job's warnings and notes as plain lines.
    """
    if not api_key:
        raise ScreenCompositorError(
            "A Screen Compositor API key is needed. Put it in the node or in the SC_API_KEY environment variable. "
            "Make one at https://screencompositor.app/app.")
    for label, p in (("shot", plate_path), ("recording", insert_path)):
        if not p or not os.path.isfile(p):
            raise ScreenCompositorError(f"The {label} file was not found: {p}")
    if not 0.0 <= float(focus_match) <= 1.0:
        raise ScreenCompositorError("focus_match must be between 0 and 1.")
    plate_ref = upload(api_key, "plate", plate_path)
    insert_ref = upload(api_key, "insert", insert_path)
    options = {"insert_start_s": float(insert_start_s), "loop_insert": bool(loop_insert),
               "focus_match": float(focus_match)}
    job = start_job(api_key, plate_ref, insert_ref, options)
    job = wait_for_job(api_key, job, poll_seconds, timeout_seconds, sleep, clock, should_stop)
    url = (job.get("files") or {}).get("composite.mp4")
    if not url:
        raise ScreenCompositorError("The job finished but returned no composite.mp4.")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"screen_compositor_{job['id']}.mp4")
    download(url, out_path)
    return out_path, job, _lines(job.get("warnings")) + _lines(job.get("notes"))
