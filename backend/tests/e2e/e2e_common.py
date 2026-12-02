#!/usr/bin/env python3
"""End-to-end checks for paired reservations against a running API.

Base URL comes from HEXIN_BASE_URL (default gateway port 18473, or 19473 for the
API directly). The second admin account admin2 is used for independent-witness
checks and is created by scripts/seed_demo.py.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("HEXIN_BASE_URL", "http://127.0.0.1:18473")
PASS, FAIL = 0, 0


def call(method, path, token=None, body=None, expect=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read() or b"null")
            status = resp.status
    except urllib.error.HTTPError as exc:
        payload = json.loads(exc.read() or b"null")
        status = exc.code
    if expect is not None:
        allowed = expect if isinstance(expect, tuple) else (expect,)
        if status not in allowed:
            raise AssertionError(f"{method} {path} -> {status} (want {allowed}): {payload}")
    return status, payload


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {detail}")


def login(username, password):
    _, payload = call("POST", "/auth/login", body={"username": username, "password": password}, expect=200)
    return payload["access_token"]


def wait_job(token, job_id, timeout_s=20):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        _, job = call("GET", f"/jobs/{job_id}", token, expect=200)
        if job["status"] in ("succeeded", "failed"):
            return job
        time.sleep(0.25)
    raise TimeoutError(job_id)


def survey_and_rank(token, desk, rear_row):
    points = [52.0] * 6 + list(rear_row)
    _, survey = call("POST", f"/desks/{desk}/noise-surveys", token,
                     {"points_dba": points}, expect=201)
    _, job = call("POST", f"/surveys/{survey['id']}/rank-screens", token, expect=202)
    result = wait_job(token, job["id"])
    assert result["status"] == "succeeded", result
    _, options = call("GET", f"/surveys/{survey['id']}/screen-options", token, expect=200)
    return survey["id"], options["options"]


if __name__ == "__main__":
    print("use the scenario scripts; helpers loaded")
