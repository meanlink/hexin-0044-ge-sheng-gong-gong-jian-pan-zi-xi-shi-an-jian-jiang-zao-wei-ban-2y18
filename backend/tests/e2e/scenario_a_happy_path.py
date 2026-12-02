#!/usr/bin/env python3
"""Scenario A: happy path - planning, atomic pair hold, idempotent replay, joint sign-off."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_common
from e2e_common import call, check, login, survey_and_rank  # noqa: E402

operator = login("operator", "operator-hexin-demo")
admin = login("admin", "admin-hexin-demo")

print("== 1. two same-row desks: nine-point sampling and ranking ==")
sid_a, opts_a = survey_and_rank(operator, "R-W03", (60.0, 62.0, 61.0))
sid_b, opts_b = survey_and_rank(operator, "R-W04", (65.0, 67.0, 66.0))
print(f"   surveys {sid_a} (R-W03), {sid_b} (R-W04)")
elig_a = [o for o in opts_a if o["conflict"] is None]
elig_b = [o for o in opts_b if o["conflict"] is None]
print(f"   compliant options: R-W03={len(elig_a)} R-W04={len(elig_b)}")
for o in elig_a:
    print(f"     R-W03 {o['screen_code']} angle={o['dial_angle']:<2} delta={o['predicted_delta']}")
for o in elig_b:
    print(f"     R-W04 {o['screen_code']} angle={o['dial_angle']:<2} delta={o['predicted_delta']}")

print("== 2. paired reservation: minimise the louder predicted rear row ==")
key = "pair-W03-W04-001"
status, pair = call("POST", "/paired-reservations", operator,
                    {"survey_a": sid_a, "survey_b": sid_b, "idempotency_key": key}, expect=201)
print(" ", pair["id"], pair["status"], "replayed=", pair["replayed"])
side_a, side_b = pair["pairing"]
check("two different screens held", side_a["screen_code"] != side_b["screen_code"], str(pair["pairing"]))
check("room is the same row", pair["room"] == "滨河室西墙排")
check("not a replay on first call", pair["replayed"] is False)
# Louder desk is W04 (baseline higher); its predicted rear level must be the minimum achievable.
rear_predictions = {s["desk_code"]: s["rear_baseline_dba"] - s["predicted_delta"] for s in pair["pairing"]}
print("   predicted rear levels:", rear_predictions)

# Brute-force the optimum independently from the eligible options to validate the planner.
base_a = {s["desk_code"]: s["rear_baseline_dba"] for s in pair["pairing"]}
best = None
for oa in elig_a:
    for ob in elig_b:
        if oa["screen_code"] == ob["screen_code"]:
            continue
        ra = side_a["rear_baseline_dba"] - oa["predicted_delta"]
        rb = side_b["rear_baseline_dba"] - ob["predicted_delta"]
        score = max(ra, rb)
        if best is None or score < best[0]:
            best = (score, oa["screen_code"], oa["dial_angle"], ob["screen_code"], ob["dial_angle"])
check("planner reaches the min-max optimum",
      (best[1], best[2], best[3], best[4]) ==
      (side_a["screen_code"], side_a["dial_angle"], side_b["screen_code"], side_b["dial_angle"]),
      f"best={best}")

print("== 3. lost receipt: retry with the same idempotency key, no double hold ==")
_, again = call("POST", "/paired-reservations", operator,
                {"survey_a": sid_a, "survey_b": sid_b, "idempotency_key": key}, expect=201)
check("retry returns the same pair id", again["id"] == pair["id"])
check("retry flagged as replayed", again["replayed"] is True)
_, shelf = call("GET", "/screen-shelf", operator, expect=200)
held = sorted(s["code"] for s in shelf["screens"] if s["availability"] != "free")
print("   held screens:", held)
check("exactly two screens held", len(held) == 2, str(held))

print("== 4. GET endpoint shows pairing and sign-off status ==")
_, fetched = call("GET", f"/paired-reservations/{pair['id']}", operator, expect=200)
check("get returns same pairing",
      [s["fit_id"] for s in fetched["pairing"]] == [side_a["fit_id"], side_b["fit_id"]])

print("== 5. independent re-tests: admin measures both desks against the original bar ==")
# Build passing grids: rear rows drop ~5 dB energy-wise, no point rises >1 dB.
def passing_grid(rear):
    return [v - 4.5 for v in [52.0] * 6] + [v - 4.5 for v in rear]

after_a = passing_grid((60.0, 62.0, 61.0))
after_b = passing_grid((65.0, 67.0, 66.0))
_, signed = call("POST", f"/paired-reservations/{pair['id']}/verify", admin,
                 {"after_a": after_a, "after_b": after_b}, expect=200)
print("   pair status:", signed["status"])
for s in signed["pairing"]:
    print(f"     {s['desk_code']} {s['screen_code']} fit={s['fit_status']} actual_delta={s['actual_delta']}")
check("pair completed", signed["status"] == "completed")
check("both fits installed", all(s["fit_status"] == "installed" for s in signed["pairing"]))
check("both clears meet the 3 dB bar", all(s["actual_delta"] >= 3 for s in signed["pairing"]))

print("== 6. operator role is barred from the verification endpoint ==")
status, err = call("POST", f"/paired-reservations/{pair['id']}/verify", operator,
                   {"after_a": after_a, "after_b": after_b}, expect=403)
check("non-admin cannot verify", status == 403, str(err))

print(f"\nSCENARIO A: pass={e2e_common.PASS} fail={e2e_common.FAIL}")
sys.exit(1 if e2e_common.FAIL else 0)
