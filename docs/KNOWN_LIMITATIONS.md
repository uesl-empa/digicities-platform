# Known limitations

Applies to: **platform 0.5.0 plus the unreleased `fix/foundations` work** (it ships in the next
platform release) and **core ontology 0.7.0**.

This is the one list of what Digicities does not do yet, or does not do well. Other pages
link here instead of keeping their own list.

**How to keep it current.** Every entry says since which release it applies ("Since"). Review
the whole page before every release. When you find a new limitation, add it with what it is,
what it means for a user, since which release, and its status. When one is fixed, move it to
"Resolved" under the release that ships the fix, and delete that release's section once the
release after it is out. "The next platform release" means the first release that contains
the change; replace it with the version number when you tag the release.

## Requirements and validation

**Requirements are read by syntax, not against a schema.**
What: a service contract (`services/<Name>.yaml`) states its inputs as dotted strings
(`WindTurbine.HubHeight`, `CL.WindPark.WindTurbine`). One reader
(`backend/service_requirements/contract.py`) takes any value of the grammar's shape
(dot-separated names) as a reference and `CL.S.T` as a link; nothing checks that the names
exist in the ontology when the contract is read. There is no schema for the language yet.
Impact: a constant of that shape (`Acme.Industries`) is read as a reference, and so as a
required input. Mistakes in the contract show up late, at conversion.
Since: platform 0.5.0 or earlier.
Status: decided (James, 2026-10-10): by the grammar, a reference-shaped constant is a required
input; write constants in a shape that is not a reference (`Acme Industries`). A check of a
contract's references against the workspace ontology, when the contract is read, is planned,
as are SHACL shapes. The language is specified in
[`SERVICE_REQUIREMENTS_SPEC.md`](SERVICE_REQUIREMENTS_SPEC.md).

**Validation checks completeness, not values.**
What: `validate_payload` reports references that did not resolve and links that produced no
components. It does not check units, value types, ranges or allowed values.
Impact: a payload with every field present but a value in the wrong unit passes.
Since: platform 0.5.0 or earlier.
Status: planned as SHACL shapes (see [`SEMANTIC_LAYER.md`](SEMANTIC_LAYER.md)).

**The REST submit does not re-check validation.**
What: `POST .../submission/convert` returns the validation report, but `POST .../submission/submit`
only refuses an empty payload. The Streamlit Submit tab and the onboarding agent do block on
validation errors.
Impact: a client that ignores the convert report can submit an incomplete payload over REST.
Since: platform 0.5.0 or earlier.
Status: open.

**References inside a YAML list are not resolved.**
What: a reference in a mapping inside a list (`rows: [{height: Site.Height}]`) is required by
the completeness gate and validation, but the converter sends the list as written; a reference
directly in a list is sent as text.
Impact: such a contract can never be complete. No bundled or test contract uses a list today.
Since: platform 0.5.0 or earlier.
Status: open, needs a decision ([spec issue 14](SERVICE_REQUIREMENTS_SPEC.md)).

**Service-side adapters can hide missing data.**
What: an adapter in front of a model (the flexibility optimiser's, for example) can match names
loosely and fill in defaults.
Impact: the model may return a confident answer for an incomplete input.
Since: platform 0.5.0 or earlier.
Status: open; the aim is a contract precise enough that adapters only move data.

## Ontology

**Domain and range are not used for reasoning.**
What: by design, using a link never changes what a thing is, so `rdfs:domain` and `rdfs:range`
are kept as documentation and left out of the reasoner (see [`INFERENCE.md`](INFERENCE.md)).
Impact: a tool that expects RDFS domain/range typing will not find it in Digicities data.
Since: platform 0.5.0 or earlier.
Status: deliberate.

**No resolvable IRIs and no DOI yet.**
What: `https://digicities.info/ontology#` terms do not resolve in a browser, and releases have
no DOI.
Impact: harder to cite and to look terms up.
Since: core ontology 0.5.0 or earlier.
Status: planned (a persistent IRI service such as w3id.org, and a Zenodo DOI per release).
Changing IRIs needs a migration plan.

**A workspace's ontology modules are chosen only when it is created.**
What: since core ontology 0.10.0 a workspace uses the core and the domain modules its card
names (`ontology_modules`). The web app's New workspace form and the API set them at
creation; neither can change them afterwards.
Impact: a workspace that later needs another module has its card edited by hand, then is
provisioned again so its graph loads the module. Dropping a module whose classes the
workspace already uses leaves those instances with a type no loaded ontology declares (the
agent's meaning check reports them).
Since: the next platform release (unreleased) and core ontology 0.10.0.
Status: open. Edit `workspace_meta/metadata.json`, then provision.

**A workspace cannot give a core attribute a default unit of its own.**
What: since core ontology 0.10.0 the core gives four general attributes no default unit
(`FlowRate`, `FlowCapacity`, `ProcessCapacity`, `StorageCapacity`); the energy module gives
them kW and kWh. A workspace on the core alone, or with another module, reads them with no
default, and its extension cannot set one: the Ontology Manager sets a default unit only on
a class of the extension.
Impact: the Replica Builder stamps no unit on such a value given without one, so the data
must state the unit.
Since: the next platform release (unreleased) and core ontology 0.10.0.
Status: open. State the unit in the data.

## Scenarios and assumptions

**Sub-scenarios can only change attribute values.**
What: a scenario cannot add, remove or replace components, and the assumption tools do not
cover curves, events or data-path attributes. An assumption is not a node of its own in the
graph.
Impact: "what if we add two turbines" has to be built by hand. A scenario inherits the
attribute overrides of the scenario it is based on, but not its structure: every scenario
states its own components and links.
Since: platform 0.5.0 or earlier.
Status: values-only inheritance is decided (James, 2026-10-10); inheriting structure belongs to
the sub-scenario design, which is planned and needs design decisions, as do assumptions as
nodes.

## Data and onboarding

**The onboarding agent's mapping proposals vary between runs.**
What: records and configuration are now read by code (the extraction plan, every key of the
configuration files), but the classes, parents and links are proposed by a language model.
Impact: two onboardings of the same folder can propose different class names or links. Every
proposal is shown as a decision for the user to confirm.
Since: platform 0.5.0 or earlier.
Status: by design for proposals; the decisions are what make the result the user's.

**Configuration parameter names come from the configuration file's keys.**
What: `model_parameters.k` becomes `ModelParametersK`.
Impact: names are reproducible but not always readable.
Since: the next platform release (unreleased).
Status: deliberate; a parameter can be annotated with a label.

**A secret written literally in a configuration file is only left out if the user confirms it.**
What: empty values and `${ENV}` placeholders are recorded as "set at deployment" and never
stored. A literal password is stored unless the agent proposes to leave it out and the user
agrees.
Impact: a literal secret can end up in the services graph if nobody notices the proposal.
Since: the next platform release (unreleased).
Status: open; keep secrets out of configuration files (use `${ENV}` placeholders).

**The Excel import is strict.**
What: every column of a workbook must have its link declared in the workspace extension first;
column headers that are not valid class names are renamed (`CAPEX_energy` becomes
`CAPEXEnergy`) and the rename is reported.
Impact: an older workbook may need its extension built first (the Ontology Manager does this).
Since: the next platform release (unreleased).
Status: deliberate: the converter never makes up a predicate.

**Workspaces built before core 0.6.0 need rebuilding.**
What: older extensions follow the Ontology Manager's old pattern, and older stores keep the
reasoner's output in the same graphs as the asserted data.
Impact: queries that read only asserted data see extra triples in those stores.
Since: the next platform release (unreleased) and core ontology 0.6.0.
Status: re-provision the workspace, and re-onboard or replay its extension instructions.

**Workspaces need re-provisioning for core 0.7.0.**
What: the triplestore holds the core it was provisioned with. Provenance written as
`hasDataSource` (onboardings from 2026-08-13 on) is found through the core's deprecated alias
only once core 0.7.0 is loaded. Data onboarded before 2026-08-13 used `hasSource` for
provenance, which no alias can fix because `hasSource` is the flow property.
A contract's derived values (`Tree.WeightMean`) are computed only when the workspace
extension declares the aggregate class (`aggregatesAttribute`, `usesStatistic`); extensions
written before 0.7.0 do not.
Impact: until re-provisioned, the Collections data-source filter finds no sources. Pre-August
workspaces show no record sources. A workspace whose service asks for derived values (the
orchard use case) sends them empty, with a warning naming the undeclared class, until it is
rebuilt.
Since: the next platform release (unreleased) and core ontology 0.7.0.
Status: re-provision every workspace; re-onboard workspaces onboarded before 2026-08-13; rebuild
(or re-onboard) workspaces whose services ask for derived values, so the agent declares them.

**Deprecated core aliases are kept longer than one release.**
What: the aliases core 0.6.0 deprecated (renamed attribute categories and duplicate predicates,
such as `WindResourceAttribute` → `WindAttribute`) are still in core 0.7.0, although the rule is
to keep an alias for one release.
Impact: none for data; the deprecated names remain visible in the ontology.
Since: core ontology 0.7.0.
Status: decided (James, 2026-10-10): kept until the live workspaces are re-onboarded; removal is
planned for the release after 0.7.0.

## Code quality

**Error handling and hand-built Turtle are still being cleaned up.**
What: a test (`tests/test_code_debt_ratchet.py`) counts these per file and only lets them go
down. In the next platform release: platform 542 broad `except`, 114 silent `except`, 233
f-string Turtle lines; onboarding agent 169, 68 and 14.
Impact: some failures are still swallowed instead of reported.
Since: platform 0.5.0 or earlier.
Status: being reduced module by module; new code cannot add any.

**A missing reasoner library is only printed.**
What: if `owlrl` is not installed, provisioning prints a message and skips the reasoner
(`backend/workspace/inference.py`).
Impact: queries that need derived triples return less, with no error.
Since: platform 0.5.0 or earlier.
Status: planned: make it an error. `owlrl` is in `requirements.txt`, so this only happens in
an old image.

## Resolved

### In the next platform release (unreleased) and core ontology 0.7.0

- A scenario's materialised view holds only its own overrides: overrides are scoped by the
  scenario's `usedInScenario` tag, with a test of two scenarios overriding one attribute. Two
  overrides of one attribute in one scenario are refused.
- Scenario lineage is followed: a scenario inherits the overrides of the scenarios it is
  `basedOn`, recursively, and its own override wins (tested on a 2030 → 2040 → 2050 chain). A
  cycle or two parents is an error; a parent that cannot be found is reported. `basedOn` is a
  sub-property of `prov:wasDerivedFrom`; `derivedFrom` is its deprecated alias.
- `hasSource` has one meaning, the flow property. Provenance is the core's `hasReference`
  (under `prov:wasDerivedFrom`, range `Reference`), which the onboarding agent now writes;
  the old `hasDataSource` is its deprecated alias. Tests read the real vendored core.
- The core no longer gives `qudt:unit` and `qudt:value` a domain or a Digicities parent
  property.
- A service contract's inputs are required unless listed optional, in the Scenario Builder and
  in payload validation alike (they used to have opposite defaults); the optional lists hold
  references, never field names; control lists are no longer sent to the service; free text
  that mentions `.URI` / `.label` is no longer dropped; one reference shape for every reader.
- A requirement on a class is met by instances of its subclasses everywhere: the Scenario
  Builder's completeness gate and instance lists, scenario sync and the Assumptions module
  (a requirement on `EnergyConverter` takes a PV system that carries the required attributes).
  Such instances are marked where they are offered: one `*` per subclass level below the
  required class (`PV*`, `RooftopPV**`), with a "subclass of EnergyConverter (N levels)" tooltip.
- Reading a contract back takes the time series flavour from the reference property, not
  from the field name.
- Derived values are read from the ontology, not from their names: a contract lists them
  under `derived_attributes`, and the workspace ontology declares each aggregate class with
  `aggregatesAttribute` and `usesStatistic` (core 0.7.0; the onboarding agent writes the
  declaration). A real attribute whose name ends in `Mean` or `Count` is no longer computed
  as a statistic.

### In the next platform release (unreleased) and core ontology 0.6.0

- A categorical value is an IRI: `hasCategoricalValue` is an object property pointing at the
  category (a named individual of the attribute's class), and every writer states it.
- Instances carry their record id as `rdfs:label`, and typed instance names are matched by label.
- String matching on class and predicate names removed from platform and agent; a test now bans
  it (`test_no_string_matching_in_code`), including names compared after changing their
  spelling (`a.lower() == b.lower()`).
- Derived triples live in their own graphs (`http://inferred/...`), so the graph a user built
  holds exactly what they asserted.
- `locatedIn` and `hasLocation` no longer collapse into each other under reasoning (`locatedIn`
  has its own inverse, `locationContains`).
- A materialised scenario no longer carries collection bookkeeping; it carries only the derived
  values its contract asks for.
- A data stream that feeds a component (a weather feed) is modelled as that component's live
  time series, and the contract links to it (`CL.WindPark.Weather`).
- Configuration extraction is deterministic: every key of the configuration files.
- The core ontology is built by the Ontology Manager from `bare_core.ttl` and
  `scaffold_instructions.json`, so core and extensions follow one pattern.
