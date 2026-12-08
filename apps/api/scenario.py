"""Scenario Builder endpoints.

Pick component instances from the workspace into a scenario, then build the
scenario TTL and save it under scenarios/. Two builds share one endpoint
(issue #17): a reference-only spec uses the thin ``build_scenario_ttl``
(usedInScenario + ComponentLink edges); as soon as any component carries
``attributes``/``nested_properties`` the request becomes a full ScenarioDraft
and goes through ``backend.scenario_builder.emitter.generate_full_ttl``.
"""
from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.workspace import WorkspaceContext

from .deps import get_ctx, graph_client, ws_root, ws_storage

router = APIRouter(prefix="/api/workspaces/{workspace_id}/scenario", tags=["scenario"])



def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.\-]", "_", name.strip()) or "scenario"


def _workspace_schema(ctx: WorkspaceContext, warnings: list[str]):
    """The workspace's ontology extension, which places its own classes under
    core, so a requirement on a class reaches the instances of its subclasses.
    When it cannot be read the reason goes into ``warnings`` and only the core
    hierarchy is used."""
    from backend.api_submission.materialize import workspace_schema

    skipped: list = []
    schema = workspace_schema(ws_storage(ctx), skipped=skipped)
    warnings.extend(f"{e['file']}: {e['error']}; only the core class hierarchy was used"
                    for e in skipped)
    return schema


@router.get("/instances")
def instances(ctx: WorkspaceContext = Depends(get_ctx)) -> list[dict[str, Any]]:
    """Component types with their instance URIs, to pick into a scenario.

    ``superclasses`` lists the class and every class above it
    (``rdfs:subClassOf*``, local names), so a requirement on ``EnergyConverter``
    can offer the PV instances. ``superclass_distance`` gives, for each of
    them, the number of ``rdfs:subClassOf`` steps from this class (0 = itself,
    the shortest path when there are several), so a client can mark an
    instance offered under a class above its own (``PV*``)."""
    from backend.explorer import (
        get_component_types_with_instances,
        get_component_data_unified,
        process_enhanced_component_data,
    )
    from rdflib import URIRef

    from backend.ontology_kinds import dici_local_name, superclass_distances
    from backend.scenario_builder.semantics import schema_view

    client = graph_client(ctx)
    types = get_component_types_with_instances(client)
    if types is None or types.empty:
        return []
    view = schema_view(_workspace_schema(ctx, []))
    out = []
    for r in types.itertuples():
        name = str(r.componentName)
        insts, attrs = get_component_data_unified(client, name)
        rows = []
        if insts:
            df = process_enhanced_component_data(insts, attrs)
            for _, row in df.iterrows():
                uri = row.get("URI")
                if isinstance(uri, str) and uri:
                    rows.append({"uri": uri, "label": str(row.get("instance_id") or row.get("label") or uri)})
        dist = {dici_local_name(c): d for c, d in
                superclass_distances(view, URIRef(str(r.componentType))).items()}
        dist = {n: dist[n] for n in sorted(n for n in dist if n)}
        out.append({"component": name, "class": str(r.componentType), "instances": rows,
                    "superclasses": list(dist), "superclass_distance": dist})
    return out


@router.get("/list")
def list_scenarios(ctx: WorkspaceContext = Depends(get_ctx)) -> list[str]:
    d = ws_root(ctx) / "scenarios"
    return sorted(p.name for p in d.glob("*.ttl")) if d.exists() else []


@router.get("/ttl")
def scenario_ttl(name: str, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, str]:
    p = ws_root(ctx) / "scenarios" / name
    if not p.exists():
        raise HTTPException(status_code=404, detail="scenario not found")
    return {"name": name, "ttl": p.read_text(encoding="utf-8")}


def _resolve_service_template(ctx: WorkspaceContext, service: str) -> tuple[str, dict]:
    """A service template by file name or service_name from services/."""
    import yaml

    d = ws_root(ctx) / "services"
    candidates = (sorted(d.glob("*.yaml")) + sorted(d.glob("*.yml"))) if d.exists() else []
    for p in candidates:
        if p.name == service or p.stem == service:
            return p.name, yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    for p in candidates:
        try:
            t = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception:
            continue
        if t.get("service_name") == service:
            return p.name, t
    raise HTTPException(status_code=404, detail="service template not found")


@router.get("/requirements")
def service_requirements(service: str, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """The constraints a service template puts on a scenario: required
    component types, ``CL.Source.Target`` links, and required attributes
    (dotted ``Base.nestedProp`` form — the same form the emitter's
    completeness gate resolves). ``service`` is a file name or service_name
    under the workspace ``services/`` folder."""
    from backend.scenario_builder.requirements import parse_service_requirements

    file, template = _resolve_service_template(ctx, service)
    out = parse_service_requirements(template)
    # Deprecated name of requirements_by_class, kept one release for clients
    # that read it (the React Scenario Builder until it is updated).
    out["required_attributes"] = out["requirements_by_class"]
    out["file"] = file
    if not out.get("service_name"):
        out["service_name"] = file.rsplit(".", 1)[0]
    return out


@router.get("/draft")
def scenario_draft(name: str, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """A saved scenario parsed back into the builder's editable draft shape
    (components as uri/type/label, links with the 'scenario' pseudo-source),
    so an existing scenario can be reloaded, edited, and rebuilt."""
    from backend.scenario_builder.reload import draft_from_ttl
    # The sync gate's read: the graph's instance types plus the reads that
    # failed, so an unreachable graph is told apart from an empty one.
    from backend.scenario_builder.sync import _instance_types as read_instance_types

    p = ws_root(ctx) / "scenarios" / name
    if not p.exists():
        raise HTTPException(status_code=404, detail="scenario not found")
    text = p.read_text(encoding="utf-8")
    try:
        out = draft_from_ttl(text)
    except Exception as bad_ttl:
        raise HTTPException(status_code=400, detail=f"could not parse the scenario TTL: {bad_ttl}")
    # A thin scenario references instances without their types; the workspace
    # graph holds them. Without the graph those components stay untyped, with
    # a warning (never a type guessed from the IRI).
    if any(not c.get("type") for c in out.get("components", [])):
        types, failures = read_instance_types(graph_client(ctx))
        out = draft_from_ttl(text, instance_types=types)
        if failures:
            out.setdefault("warnings", []).insert(
                0, f"The workspace graph gave no instance types ({'; '.join(failures)}); "
                   "components the scenario does not type itself are left untyped.")
    out["file"] = name
    return out


@router.get("/materialized")
def materialized(name: str, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """The scenario as a SELF-CONTAINED full TTL: the thin source merged with
    the workspace replica, with any supersedesAttribute overrides applied —
    the exact document the converter works on. Thin scenarios stay the
    editable single-source-of-truth; this derives the frozen, portable
    snapshot on demand (best of both worlds)."""
    from backend.api_submission.materialize import materialize_against_workspace

    p = ws_root(ctx) / "scenarios" / name
    if not p.exists():
        raise HTTPException(status_code=404, detail="scenario not found")
    source = p.read_text(encoding="utf-8")
    try:
        client = graph_client(ctx)
    except Exception:
        client = None
    from backend.graphdb.queries.scenarios import ScenarioMaterializationError

    skipped: list[dict[str, str]] = []
    try:
        ttl = materialize_against_workspace(ws_storage(ctx), source, client,
                                            skipped=skipped)
    except ScenarioMaterializationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"name": name, "ttl": ttl, "chars": len(ttl),
            "materialized": ttl != source,
            # Replica files that did not parse (their data is missing above).
            "skipped_files": skipped}


class PushReq(BaseModel):
    name: str


@router.post("/push")
def push(req: PushReq, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """Append a saved scenario to the <scenarios> named graph, so other
    modules (Convert tab, explorers) see it without reprovisioning."""
    from backend.scenario_builder.publish import push_scenario_to_graph

    p = ws_root(ctx) / "scenarios" / req.name
    if not p.exists():
        raise HTTPException(status_code=404, detail="scenario not found")
    try:
        ok, status, _resp = push_scenario_to_graph(graph_client(ctx), p.read_text(encoding="utf-8"))
    except Exception as push_error:
        raise HTTPException(status_code=502, detail=f"Push failed: {push_error}")
    return {"ok": ok, "status_code": status, "name": req.name}


@router.get("/links")
def links(name: str, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """The links of the saved scenario ``name``, each with what it is:
    ``membership`` (scenario to component), ``real`` (it names the link of the
    replica it mirrors, ``mirrors``) or ``assumed`` (it exists only in this
    scenario). ``in_replica`` is what the replica holds between the two now,
    and ``problem`` says where that and the scenario disagree."""
    from backend.scenario_builder.link_origin import scenario_links

    try:
        return scenario_links(ws_storage(ctx), name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class AnnotateReq(BaseModel):
    name: str
    save: bool = True
    drop_self_links: bool = False


@router.post("/links/annotate")
def annotate_links(req: AnnotateReq, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """State ``mirrorsLink`` on the links of a saved scenario that lack it and
    whose two components the replica links (scenarios written before the
    platform stated it). Nothing else in the file changes. With
    ``drop_self_links`` the links that run from a thing to itself are removed
    too, and the file is then written out again as a whole. ``save: false``
    only reports what would change."""
    from backend.scenario_builder.link_origin import annotate_scenario_file
    from backend.scenario_builder.publish import push_scenario_to_graph

    try:
        out = annotate_scenario_file(ws_storage(ctx), req.name, save=req.save,
                                     drop_self=req.drop_self_links)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    out["pushed"] = False
    if out["saved"]:
        try:
            out["pushed"] = bool(push_scenario_to_graph(graph_client(ctx), out["ttl"])[0])
        except Exception as exc:  # debt-ok: the file is saved; the graph copy is reported
            out["push_error"] = f"{type(exc).__name__}: {exc}"
    out["chars"] = len(out.pop("ttl"))
    return out


class Override(BaseModel):
    # The attribute's IRI; or, with ``component``, the attribute's class name.
    attribute: str
    value: Any = None
    component: str | None = None


class VariantSpec(BaseModel):
    scenario_name: str
    based_on: str                      # the saved scenario's file name
    overrides: list[Override] = []
    description: str | None = None
    assumption: str | None = None      # why the values differ, in words
    save: bool = True


@router.post("/variant")
def variant(spec: VariantSpec, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """A scenario based on a saved one, with some attribute values overridden.

    The new scenario keeps the structure of the one it is based on and
    inherits every value it does not override (also the overrides of the
    scenarios that one is based on). A value is given in the attribute's own
    unit. Nothing is written when an override cannot be applied as asked: the
    400 says which one and why."""
    from backend.graphdb.queries.scenarios import ScenarioMaterializationError
    from backend.scenario_builder.publish import push_scenario_to_graph
    from backend.scenario_builder.variant import (
        VariantError, scenario_filename, write_variant,
    )

    try:
        out = write_variant(
            ws_storage(ctx), spec.based_on, spec.scenario_name, ctx.id,
            [o.model_dump() for o in spec.overrides],
            filename=scenario_filename(spec.scenario_name),
            description=spec.description, assumption=spec.assumption, save=spec.save)
    except ScenarioMaterializationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except VariantError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # The file is the scenario; the graph copy is for the explorers and the agent.
    out["pushed"] = False
    if spec.save:
        try:
            out["pushed"] = bool(push_scenario_to_graph(graph_client(ctx), out["ttl"])[0])
        except Exception as exc:  # debt-ok: the file is saved; the graph copy is reported
            out["push_error"] = f"{type(exc).__name__}: {exc}"
    out["chars"] = len(out["ttl"])
    return out


@router.get("/overridable")
def overridable(name: str, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """What a variant of the saved scenario ``name`` may override: per
    component, the attributes that hold a single value or a category, each
    with the value in force, its unit and (for a category) the values it may
    take. What is listed here is what ``POST …/variant`` accepts."""
    from backend.graphdb.queries.scenarios import ScenarioMaterializationError
    from backend.scenario_builder.variant import VariantError, list_overridable

    try:
        return list_overridable(ws_storage(ctx), name)
    except ScenarioMaterializationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except VariantError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("")
def delete_scenario(name: str, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """Delete a saved scenario: the scenarios/ file, plus a best-effort
    removal of its triples from the <scenarios> graph (scoped to this
    scenario's usedInScenario marks; other scenarios are untouched)."""
    from backend.scenario_builder.publish import remove_scenario_from_graph
    from backend.scenario_builder.reload import draft_from_ttl

    p = ws_root(ctx) / "scenarios" / name
    if not p.exists():
        raise HTTPException(status_code=404, detail="scenario not found")
    graph_cleaned = False
    try:
        scenario_uri = draft_from_ttl(p.read_text(encoding="utf-8")).get("scenario_uri")
        if scenario_uri:
            remove_scenario_from_graph(graph_client(ctx), scenario_uri)
            graph_cleaned = True
    except Exception:
        pass  # the file is the source of truth; graph cleanup is best-effort
    p.unlink()
    return {"deleted": name, "graph_cleaned": graph_cleaned}


@router.get("/link-suggestions")
def link_suggestions(service: str | None = None,
                     ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """Physical component links discovered in the workspace graph
    (locatedIn / linksComponent subproperties), optionally matched to a
    service's CL.Source.Target requirements — each match oriented so
    suggested_source/suggested_target fulfil the requirement directly."""
    from backend.scenario_builder.link_discovery import (
        discover_component_links,
        match_links_to_requirements,
    )

    try:
        discovered = discover_component_links(graph_client(ctx))
    except Exception:
        discovered = []

    matched: dict[str, Any] = {}
    if service and discovered:
        from backend.scenario_builder.requirements import extract_component_links

        _, template = _resolve_service_template(ctx, service)
        matched = match_links_to_requirements(discovered, extract_component_links(template))

    return {"discovered": discovered, "matched": matched}


class ScenComponent(BaseModel):
    uri: str
    type: str | None = None
    label: str | None = None
    # Full-draft fields (issue #17) — shapes match the Scenario Builder's
    # session state, which is what backend.scenario_builder.emitter consumes.
    source: str | None = None
    attributes: dict[str, dict[str, Any]] | None = None
    nested_properties: dict[str, dict[str, Any]] | None = None


class ScenLink(BaseModel):
    source: str
    target: str
    link_type: str | None = None


class ScenarioSpec(BaseModel):
    scenario_name: str
    components: list[ScenComponent] = []
    links: list[ScenLink] = []
    service_name: str | None = None
    description: str | None = None
    ttl_specificity: str = "High"
    required_attributes: dict[str, list[str]] | None = None
    save: bool = True


class ValidateSpec(BaseModel):
    components: list[ScenComponent] = []
    links: list[ScenLink] = []
    # Either name a service (its template supplies the requirements) or pass
    # required_attributes directly; a direct pass wins.
    service: str | None = None
    required_attributes: dict[str, list[str]] | None = None


def _attach_graph_attributes(ctx: WorkspaceContext, comps: list[dict[str, Any]]) -> None:
    """Fill in attributes/nested_properties from the workspace graph for
    components that didn't bring their own — the builder UI only holds
    uri/type/label. Delegates to the backend's client-first helper (shared
    with the scenario sync)."""
    from backend.scenario_builder.sync import attach_graph_attributes

    try:
        client = graph_client(ctx)
    except Exception:
        return
    attach_graph_attributes(client, comps)


@router.post("/validate")
def validate(spec: ValidateSpec, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """Check the picked components against a service's required attributes,
    and preview the emitter's completeness gate: components missing any
    required attribute are excluded from the built TTL, along with their
    links. Same resolver as the emitter, so this is exactly what a build
    would do."""
    from backend.scenario_builder.emitter import (
        get_filtered_components_for_ttl,
        get_filtered_links_for_ttl,
        resolve_nested_attribute_requirement,
    )
    from backend.scenario_builder.semantics import requirement_distances, requirements_for

    warnings: list[str] = []
    schema = _workspace_schema(ctx, warnings)
    required = spec.required_attributes
    if required is None and spec.service:
        from backend.scenario_builder.requirements import extract_required_attributes_enhanced

        _, template = _resolve_service_template(ctx, spec.service)
        required, _nested = extract_required_attributes_enhanced(template)
    required = required or {}

    comps = [{"uri": c.uri, "type": c.type, "label": c.label or c.uri,
              "attributes": c.attributes or {}, "nested_properties": c.nested_properties or {}}
             for c in spec.components]
    _attach_graph_attributes(ctx, [c for c in comps
                                   if requirements_for(c["type"], required, schema)])
    # URI/label are injected as synthetic attributes
    # (templates reference them via e.g. Building.URI), so
    # they never show up as missing.
    for comp in comps:
        comp["attributes"].setdefault("URI", {"value": comp["uri"]})
        comp["attributes"].setdefault("label", {"value": comp["label"]})

    results = []
    for comp in comps:
        reqs = requirements_for(comp["type"], required, schema)
        missing = []
        for req_attr in reqs:
            try:
                present = resolve_nested_attribute_requirement(comp, req_attr)
            except Exception:
                present = None
            if not present:
                missing.append(req_attr)
        if not reqs:
            status = "compliant"
        elif not missing:
            status = "compliant"
        elif len(missing) == len(reqs):
            status = "missing_all"
        else:
            status = "partial"
        results.append({"uri": comp["uri"], "type": comp["type"], "label": comp["label"],
                        "status": status, "missing": missing, "required": list(reqs),
                        # requirement class -> subClassOf steps from the
                        # component's class (0 = the class itself)
                        "requirement_distance": requirement_distances(
                            comp["type"], required, schema)})

    included = get_filtered_components_for_ttl(comps, required, schema)
    included_uris = {c["uri"] for c in included}
    for r in results:
        r["included"] = r["uri"] in included_uris

    links = [{"source": l.source, "target": l.target,
              **({"link_type": l.link_type} if l.link_type else {})} for l in spec.links]
    kept_links = get_filtered_links_for_ttl(links, included)

    # Diagnostics: an attribute missing on EVERY component of a type points at
    # a template <-> replica mismatch (the requirement doesn't match how the
    # workspace stores that data), not at fixable individual instances.
    diagnostics = []
    by_type: dict[str, list[dict[str, Any]]] = {}
    for r in results:
        by_type.setdefault(r["type"] or "", []).append(r)
    for type_name, rs in by_type.items():
        for req_attr in requirements_for(type_name, required, schema):
            if rs and all(req_attr in r["missing"] for r in rs):
                diagnostics.append({
                    "type": type_name,
                    "attribute": req_attr,
                    "note": (f"All {len(rs)} {type_name} component(s) are missing "
                             f"'{req_attr}' — no instance carries it, so this looks like "
                             "a mismatch between the service template and the replica, "
                             "not a per-instance data gap. Edit the service template "
                             "(Service Requirements → load existing) or restructure how "
                             "the replica stores this value."),
                })

    return {
        "warnings": warnings,
        "diagnostics": diagnostics,
        "components": results,
        "summary": {
            "total": len(results),
            "compliant": sum(1 for r in results if r["status"] == "compliant"),
            "partial": sum(1 for r in results if r["status"] == "partial"),
            "missing_all": sum(1 for r in results if r["status"] == "missing_all"),
            "excluded": sum(1 for r in results if not r["included"]),
        },
        "links": {"total": len(links), "kept": len(kept_links),
                  "dropped": len(links) - len(kept_links)},
    }


class SyncSpec(BaseModel):
    # File name or service_name under services/ — same resolution as
    # /scenario/requirements.
    service: str


@router.post("/sync")
def sync_scenarios(spec: SyncSpec, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """Cascade a service change onto the scenarios built for it: re-validate
    every ``builtForService``-tagged scenario against the service's CURRENT
    template, rewrite partially-valid ones thin (previous file archived to
    ``scenarios/_archive/``), remove empty ones — file and named graph both.
    Call after saving a changed service template so its scenarios never go
    stale."""
    from backend.scenario_builder.sync import sync_scenarios_for_service

    file, _template = _resolve_service_template(ctx, spec.service)
    return sync_scenarios_for_service(ws_storage(ctx), graph_client(ctx), f"services/{file}")


def _wants_full_emitter(spec: ScenarioSpec) -> bool:
    """The full emitter kicks in as soon as any component carries attribute
    data; the thin reference-only build stays byte-for-byte what it was."""
    return any(c.attributes or c.nested_properties for c in spec.components)


@router.post("/build")
def build(spec: ScenarioSpec, ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    if not spec.scenario_name.strip():
        raise HTTPException(status_code=400, detail="Give the scenario a name.")
    if not spec.components:
        raise HTTPException(status_code=400, detail="Add at least one component to the scenario.")

    warnings: list[str] = []
    if _wants_full_emitter(spec):
        from backend.scenario_builder.draft import ScenarioDraft
        from backend.scenario_builder.emitter import generate_full_ttl

        comps: list[dict[str, Any]] = []
        for c in spec.components:
            comp: dict[str, Any] = {"uri": c.uri, "type": c.type, "label": c.label,
                                    "source": c.source, "attributes": c.attributes,
                                    "nested_properties": c.nested_properties}
            comps.append(comp)
        links = []
        for l in spec.links:
            link: dict[str, Any] = {"source": l.source, "target": l.target}
            if l.link_type is not None:
                link["link_type"] = l.link_type
            links.append(link)
        try:
            draft = ScenarioDraft.from_request(
                spec.scenario_name, ctx.id, comps, links,
                workspace_name=getattr(ctx, "name", None) or ctx.id,
                service_name=spec.service_name, description=spec.description,
                ttl_specificity=spec.ttl_specificity,
                required_attributes=spec.required_attributes,
            )
        except ValueError as bad_draft:
            raise HTTPException(status_code=400, detail=str(bad_draft))
        ttl = generate_full_ttl(draft, _workspace_schema(ctx, warnings))
    else:
        from backend.scenario_builder import build_scenario_ttl, scenario_uri_for

        comps = [{"uri": c.uri, "type": c.type, "label": c.label} for c in spec.components]
        # The builder UIs use the pseudo-source 'scenario' for automatic
        # scenario→component links; the full emitter substitutes the scenario
        # IRI itself, the thin builder emits sources verbatim — so do it here.
        sc = scenario_uri_for(ctx.id, spec.scenario_name)
        links = []
        for l in spec.links:
            link = {"source": sc if l.source == "scenario" else l.source, "target": l.target}
            if l.link_type is not None:
                link["link_type"] = l.link_type
            links.append(link)
        ttl = build_scenario_ttl(
            spec.scenario_name, ctx.id, comps, links,
            service_name=spec.service_name, description=spec.description,
        )
    # Each link between two components the replica links says which link it mirrors.
    from backend.scenario_builder.link_origin import annotate_for_workspace

    ttl, mirrored, skipped = annotate_for_workspace(ws_storage(ctx), ttl)
    warnings.extend(f"{e['file']}: {e['error']}; its links were not seen" for e in skipped)
    saved = None
    if spec.save:
        d = ws_root(ctx) / "scenarios"
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{_safe(spec.scenario_name)}.ttl"
        path.write_text(ttl, encoding="utf-8")
        saved = path.name
    return {"ttl": ttl, "chars": len(ttl), "saved": saved, "warnings": warnings,
            "mirrored": len(mirrored)}
