# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""One record per submission, wherever it was sent from."""
import json

from backend.api_submission import result_store


def test_a_run_is_kept_where_the_past_results_list_reads_it(tmp_path):
    kept = result_store.save_result(
        tmp_path, {"service_name": "Tank Level"}, "dry_week.ttl", {"tanks": [{"id": "T1"}]},
        success=True, status_code=200, endpoint="http://pumps.example/run",
        response={"level_m": 2.4})
    assert kept["saved"].startswith("results/Tank_Level/dry_week_") and kept["result_files"] == []
    record = json.loads((tmp_path / kept["saved"]).read_text(encoding="utf-8"))
    assert record["metadata"]["service_name"] == "Tank Level"
    assert record["metadata"]["scenario_name"] == "dry_week"
    assert record["metadata"]["success"] is True
    assert record["submitted_data"] == {"tanks": [{"id": "T1"}]}
    assert record["response"] == {"level_m": 2.4}


def test_a_failed_run_is_kept_with_its_error(tmp_path):
    kept = result_store.save_result(tmp_path, {"service_name": "Tank Level"}, None, {},
                                    success=False, error="connection refused")
    record = json.loads((tmp_path / kept["saved"]).read_text(encoding="utf-8"))
    assert record["metadata"]["success"] is False and record["error"] == "connection refused"
    assert record["metadata"]["scenario_name"] == "payload"
