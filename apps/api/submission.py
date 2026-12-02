"""API Data Submission endpoints.

Pick a service template (services/*.yaml) + a scenario (scenarios/*.ttl), convert
the scenario to a model payload with ``convert_scenario`` (CL.X.Y link-walking),
and submit it to the service's connection endpoint.
"""
from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from backend.workspace import WorkspaceContext

from .deps import get_ctx, graph_client, ws_root

router = APIRouter(prefix="/api/workspaces/{workspace_id}/submission", tags=["submission"])



def _load_template(ctx: WorkspaceContext, file: str) -> dict:
    import yaml
    p = ws_root(ctx) / "services" / file
    if not p.exists() or not file.endswith((".yaml", ".yml")):
        raise HTTPException(status_code=404, detail="service template not found")
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


@router.get("/templates")
def templates(ctx: WorkspaceContext = Depends(get_ctx)) -> list[dict[str, Any]]:
    from backend.api_submission.connection import describe_endpoint, resolve_connection

    d = ws_root(ctx) / "services"
    out = []
    if d.exists():
        import yaml
        for p in sorted(d.glob("*.yaml")) + sorted(d.glob("*.yml")):
            try:
                t = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            except Exception:
                t = {}
            raw_conn = t.get("connection") or {}
            resolved = resolve_connection(raw_conn) if raw_conn else None
            out.append({
                "file": p.name,
                "service_name": t.get("service_name", p.stem),
                # Back-compat fields (env-expanded now, like the Streamlit tab).
                "url": (resolved or {}).get("url", ""),
                "method": (resolved or {}).get("method", "POST"),
                "transport": (resolved or {}).get("transport"),
                "endpoint": describe_endpoint(resolved) if resolved else "",
                # The raw block for the connection editor (unexpanded, so
                # ${VAR:-default} forms survive an edit round trip).
                "connection": raw_conn or None,
            })
    return out


@router.get("/scenarios")
def scenarios(ctx: WorkspaceContext = Depends(get_ctx)) -> list[dict[str, Any]]:
    """Saved scenarios with the service each was built for (builtForService),
    so the submit UI can scope scenarios to the selected service the way the
    Streamlit tab does — a scenario built for another service can't be
    submitted to the wrong one."""
    d = ws_root(ctx) / "scenarios"
    out: list[dict[str, Any]] = []
    if d.exists():
        for p in sorted(d.glob("*.ttl")):
            service = None
            try:
                m = re.search(r'builtForService\s+"((?:[^"\\]|\\.)*)"',
                              p.read_text(encoding="utf-8"))
                if m:
                    service = m.group(1)
            except Exception:
                pass
            out.append({"file": p.name, "service": service})
    return out


class ConvertReq(BaseModel):
    template_file: str
    scenario_file: str


@router.post("/convert")
def convert(req: ConvertReq, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """Convert a scenario to the service payload, and validate it the way the
    Streamlit tab does — against the raw (pre-clean) payload, so unresolved
    references are reported instead of silently stripped."""
    from dataclasses import asdict

    from backend.api_submission.materialize import (
        materialize_against_workspace, workspace_schema,
    )
    from backend.api_submission.ttl_converter import convert_scenario, finish_payload
    from backend.api_submission.validation import validate_payload

    template = _load_template(ctx, req.template_file)
    scen = ws_root(ctx) / "scenarios" / req.scenario_file
    if not scen.exists():
        raise HTTPException(status_code=404, detail="scenario not found")
    # Thin scenarios reference the replica without carrying values — merge
    # them first, like the Streamlit Convert tab and the agent do.
    try:
        client = graph_client(ctx)
    except Exception:
        client = None
    # Aggregates the template asks for (District.FloorAreaMean) are DERIVED:
    # materialize them before the merge, as the Streamlit Convert tab does.
    derived_problems: list[dict[str, str]] = []
    if client is not None:
        from backend.collections import ensure_template_aggregates
        ensure_template_aggregates(client, ctx.id, template, problems=derived_problems)
    skipped_files: list[dict[str, str]] = []
    storage = getattr(ctx, "storage", None)
    schema = workspace_schema(storage, skipped=skipped_files)
    from backend.graphdb.queries.scenarios import ScenarioMaterializationError
    try:
        ttl_text = materialize_against_workspace(storage, scen.read_text(encoding="utf-8"),
                                                 client, skipped=skipped_files,
                                                 ontology_graph=schema, template=template)
    except ScenarioMaterializationError as exc:
        raise HTTPException(status_code=422, detail=f"Scenario cannot be used: {exc}") from exc
    try:
        raw = convert_scenario(template, ttl_text, clean=False, ontology_graph=schema)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Conversion failed: {exc}") from exc
    validation = validate_payload(raw, template)
    for p in derived_problems:
        validation.warnings.append(
            f"Derived value {p['reference']} was not computed: {p['error']}")
    # A replica file that does not parse drops every component in it — say so
    # next to the payload instead of only in the server log.
    for s in skipped_files:
        if s["file"] == "ontology/extensions":
            validation.warnings.append(
                f"The workspace ontology extension could not be read, so only the core "
                f"hierarchy decided what each node is ({s['error']})")
            continue
        if s["file"] == "scenarios":
            validation.warnings.append(s["error"])
            continue
        if s["file"] == "collections":
            validation.warnings.append(
                f"The derived values this service asks for could not be read from the "
                f"collections graph, so they are missing from this payload ({s['error']})")
            continue
        validation.warnings.append(
            f"Replica file {s['file']} could not be parsed and was skipped; its "
            f"components and attributes are missing from this payload ({s['error']})")
    if skipped_files and validation.data_quality == "good":
        validation.data_quality = "needs_review"
    from backend.api_submission.run_settings import workspace_run_settings
    unread_settings: list[dict[str, str]] = []
    settings = workspace_run_settings(storage, schema, skipped=unread_settings)
    for s in unread_settings:
        validation.warnings.append(
            f"Service file {s['file']} could not be parsed, so its run settings are "
            f"missing from this payload ({s['error']})")
    payload = finish_payload(raw, template, settings)
    return {"payload": payload, "validation": asdict(validation)}


class SubmitReq(BaseModel):
    template_file: str
    payload: dict[str, Any]
    # When the scenario is named, the result is persisted under results/
    # (like the Streamlit results viewer); pass persist=False to skip.
    scenario_file: str | None = None
    persist: bool = True
    # An empty payload (or one whose component arrays are all empty), or one the
    # payload check finds invalid against the template, is refused with 422;
    # force=True sends it anyway, and the response and the saved run say so.
    force: bool = False


def _is_empty_value(v: Any) -> bool:
    return v is None or (isinstance(v, (dict, list, str)) and len(v) == 0)


def _hollow_payload_reason(payload: dict[str, Any]) -> str | None:
    """Why ``payload`` carries nothing a service could run on, or None.

    Deliberately minimal (no schema validation): refuses a payload with no
    content besides service_name/description, and one whose top-level
    component arrays (lists at the top level or directly under
    scenario_data) are ALL empty — what a conversion that found no
    components produces.
    """
    content = {k: v for k, v in payload.items() if k not in ("service_name", "description")}
    if not content or all(_is_empty_value(v) for v in content.values()):
        return "the payload is empty"
    arrays = [v for v in content.values() if isinstance(v, list)]
    scenario_data = content.get("scenario_data")
    if isinstance(scenario_data, dict):
        arrays += [v for v in scenario_data.values() if isinstance(v, list)]
    if arrays and all(len(a) == 0 for a in arrays):
        return "every component array in the payload is empty (no components were converted)"
    return None


@router.post("/submit")
def submit(req: SubmitReq, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """Deliver the payload over the template's connection — the same transport
    layer (HTTP with auth/headers, or Redis streams) the Streamlit tab uses,
    with ${VAR:-default} expansion. Successful or not, the outcome can be
    persisted under results/<service>/ for the Past Results view."""
    import json
    from datetime import datetime

    from backend.api_submission.connection import (
        describe_endpoint,
        resolve_connection,
        submit_via_connection,
    )
    from backend.api_submission.result_files import fetch_result_files

    template = _load_template(ctx, req.template_file)
    conn = template.get("connection") or {}
    resolved = resolve_connection(conn)
    if resolved["transport"] == "http" and not resolved["url"]:
        raise HTTPException(
            status_code=400,
            detail=("No service address is set for this registration (its connection has no "
                    "url), so there is nowhere to send the payload. Set the address in the "
                    "service's connection first."))
    # Don't send a hollow payload as if it were a scenario.
    hollow = None if req.force else _hollow_payload_reason(req.payload)
    if hollow:
        raise HTTPException(
            status_code=422,
            detail=(f"Refusing to submit: {hollow}. Re-run the conversion and check its "
                    f"validation report, or pass force=true to submit it anyway."))
    # The payload is checked again against the template, as Convert checks it:
    # a client of this route may send a payload Convert reported invalid, or one
    # it built or edited itself. The check gives the same verdict on the payload
    # as sent as on the raw one Convert checks (refused values and unresolved
    # references are absent from it, which the check reports the same way).
    from backend.api_submission.validation import validate_payload

    check = validate_payload(req.payload, template)
    if not check.is_valid and not req.force:
        shown = "; ".join(check.errors[:10]) + (f"; and {len(check.errors) - 10} more"
                                                 if len(check.errors) > 10 else "")
        raise HTTPException(
            status_code=422,
            detail=(f"Refusing to submit: the payload is not valid for {req.template_file} "
                    f"({len(check.errors)} error{'s' * (len(check.errors) != 1)}: {shown}). "
                    f"Fix the data or the registration, or pass force=true to submit it anyway."))
    forced = None if check.is_valid else {"forced": True, "errors": check.errors}
    # The payload's service_name must match the service actually submitted to
    # (Streamlit stamps it the same way before submitting).
    payload = dict(req.payload)
    if "service_name" in payload and template.get("service_name"):
        payload["service_name"] = template["service_name"]
    tr = submit_via_connection(payload, conn)

    # Best-effort follow-up: pull the full result from the service's results
    # endpoint so the persisted record is complete, not just the summary.
    scenario_id = (tr.response_data or {}).get("scenario_id") if isinstance(tr.response_data, dict) else None
    if tr.success and scenario_id and resolved["transport"] == "http" and resolved["url"]:
        try:
            import requests

            dr = requests.get(f"{resolved['url'].rstrip('/')}/results/{scenario_id}", timeout=15)
            if dr.status_code == 200:
                tr.response_data = {**(tr.response_data or {}), "result_detail": dr.json()}
        except Exception:
            pass

    out: dict[str, Any] = {
        "ok": tr.success,
        "status_code": tr.status_code,
        "url": describe_endpoint(resolved),
        "response": tr.response_data,
    }
    if tr.error_message:
        out["error"] = tr.error_message
    if tr.request_id:
        out["request_id"] = tr.request_id
    if forced:
        out["validation"] = forced

    if req.persist:
        service_name = str(template.get("service_name") or req.template_file.rsplit(".", 1)[0])
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        scen = (req.scenario_file or "payload").rsplit(".", 1)[0]
        d = ws_root(ctx) / "results" / re.sub(r"[^A-Za-z0-9_.\-]", "_", service_name)
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', scen)}_{stamp}.json"

        # Files the response links to are fetched now and kept with this run: the
        # service may overwrite them on its next one.
        def save_file(name: str, data: bytes) -> str:
            kept = d / f"{f.stem}_files" / name
            kept.parent.mkdir(parents=True, exist_ok=True)
            kept.write_bytes(data)
            return str(kept.relative_to(ws_root(ctx))).replace("\\", "/")

        files = fetch_result_files(template, tr.response_data, tr.success, save_file)
        if files:
            out["result_files"] = files
        record = {
            "metadata": {"service_name": service_name, "scenario_name": scen,
                         "timestamp": stamp, "success": tr.success,
                         "status_code": tr.status_code},
            "submission": {"endpoint": out["url"], "request_id": tr.request_id or None},
            "submitted_data": payload,
            "response": tr.response_data,
            "error": tr.error_message or None,
        }
        if files:
            record["result_files"] = files
        if forced:
            record["validation"] = forced
        f.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        out["saved"] = str(f.relative_to(ws_root(ctx))).replace("\\", "/")
    return out


@router.get("/results")
def results(ctx: WorkspaceContext = Depends(get_ctx)) -> list[dict[str, Any]]:
    """Persisted submission results (newest first), from results/<service>/."""
    import json

    root = ws_root(ctx) / "results"
    out: list[dict[str, Any]] = []
    if root.exists():
        for p in root.glob("*/*.json"):
            entry: dict[str, Any] = {
                "file": str(p.relative_to(ws_root(ctx))).replace("\\", "/"),
                "service": p.parent.name,
            }
            try:
                meta = (json.loads(p.read_text(encoding="utf-8")) or {}).get("metadata", {})
                entry.update({k: meta.get(k) for k in
                              ("service_name", "scenario_name", "timestamp", "success", "status_code")})
            except Exception:
                pass
            out.append(entry)
    out.sort(key=lambda e: str(e.get("timestamp") or e["file"]), reverse=True)
    return out


@router.get("/results/content")
def result_content(file: str, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """One persisted result, as saved."""
    import json

    root = (ws_root(ctx) / "results").resolve()
    p = (ws_root(ctx) / file).resolve()
    # The file param must stay inside results/ — no path traversal.
    if root not in p.parents or not p.name.endswith(".json") or not p.exists():
        raise HTTPException(status_code=404, detail="result not found")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        raise HTTPException(status_code=400, detail="result file is not valid JSON")


@router.get("/results/file")
def result_file(file: str, ctx: WorkspaceContext = Depends(get_ctx)) -> FileResponse:
    """A result file kept with a run, as the service wrote it."""
    root = (ws_root(ctx) / "results").resolve()
    p = (ws_root(ctx) / file).resolve()
    # The file param must stay inside results/ — no path traversal.
    if root not in p.parents or not p.is_file():
        raise HTTPException(status_code=404, detail="result file not found")
    return FileResponse(p, filename=p.name)


class TestReq(BaseModel):
    # Probe a saved template's connection, or an unsaved one from the editor.
    template_file: str | None = None
    connection: dict[str, Any] | None = None


@router.post("/test")
def test(req: TestReq, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """Reachability probe: Redis PING, or an empty-body request where any
    status below 500 counts as reachable."""
    from backend.api_submission.connection import test_connection

    conn = req.connection
    if conn is None:
        if not req.template_file:
            raise HTTPException(status_code=400, detail="Pass template_file or connection.")
        conn = _load_template(ctx, req.template_file).get("connection") or {}
    return test_connection(conn)


class ConnectionReq(BaseModel):
    template_file: str
    connection: dict[str, Any]


@router.put("/connection")
def put_connection(req: ConnectionReq, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """Write a connection block back into a service template — the REST
    equivalent of editing a registration in the Streamlit config tab. The rest
    of the template is preserved; the block is stored verbatim (unexpanded),
    so ${VAR:-default} forms keep working across deployments."""
    import yaml

    p = ws_root(ctx) / "services" / req.template_file
    if not p.exists() or not req.template_file.endswith((".yaml", ".yml")):
        raise HTTPException(status_code=404, detail="service template not found")
    template = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    conn = dict(req.connection)
    template["connection"] = conn
    p.write_text(yaml.safe_dump(template, sort_keys=False, default_flow_style=False),
                 encoding="utf-8")
    return {"file": req.template_file, "connection": conn}
