# Known limitations

Applies to: **platform 0.6.0 plus the unreleased work on `main`** and **core ontology 0.11.1**.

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
registration registered through the agent (shipped in a folder's `services/`, or uploaded
into the chat) is checked against the workspace ontology and refused with the names it does
not have. A contract put into `services/` by hand, or saved from the Service Requirements
Builder page, is still not checked when it is read; that check and SHACL shapes are planned. The language is specified in
[`SERVICE_REQUIREMENTS_SPEC.md`](SERVICE_REQUIREMENTS_SPEC.md).

**Validation checks completeness and stated units, not value types or ranges.**
What: `validate_payload` reports references that did not resolve, links that produced no
components, and a value that is not in the unit its contract field names. It does not check
value types, ranges or allowed values, and a field that names no unit is not checked for one.
Impact: a payload with every field present but a value of the wrong type or out of range passes.
Since: platform 0.5.0 or earlier.
Status: planned as SHACL shapes (see [`SEMANTIC_LAYER.md`](SEMANTIC_LAYER.md)).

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
Since: platform 0.6.0 and core ontology 0.10.0.
Status: open. Edit `workspace_meta/metadata.json`, then provision.

**A workspace cannot give a core attribute a default unit of its own.**
What: since core ontology 0.10.0 the core gives four general attributes no default unit
(`FlowRate`, `FlowCapacity`, `ProcessCapacity`, `StorageCapacity`); the energy module gives
them kW and kWh. A workspace on the core alone, or with another module, reads them with no
default, and its extension cannot set one: the Ontology Manager sets a default unit only on
a class of the extension.
Impact: the Replica Builder stamps no unit on such a value given without one, so the data
must state the unit.
Since: platform 0.6.0 and core ontology 0.10.0.
Status: open. State the unit in the data.

**Attribute groups in older extensions are not marked.**
What: every component class has a class that only groups its attributes (`HerbBedAttribute`).
The core's groups, and groups the Ontology Manager makes from now on, carry
`isAttributeGroup true` and a description for a reader. A group in a workspace extension
written before this has neither until its component is next moved, linked or renamed.
Impact: an ontology browser showing such an extension lists the group beside real concepts,
with an empty box. Nothing in the platform reads the mark to decide anything.
Since: platform 0.5.0 or earlier.
Status: open.

## Scenarios and assumptions

**Sub-scenarios can only change attribute values.**
What: a scenario based on another (`POST .../scenario/variant`) overrides attribute values. It
cannot add, remove or replace components. An assumption is not a node of its own in the
graph: a variant records which scenario it is based on, what it overrides, and the
assumption as a sentence (`assumptionApplied`).
Impact: "what if we add two turbines" has to be built by hand. A scenario inherits the
attribute overrides of the scenario it is based on, but not its structure: every scenario
states its own components and links (a variant copies them from the scenario it is based on).
Since: platform 0.5.0 or earlier.
Status: values-only inheritance is decided (James, 2026-10-10); inheriting structure belongs to
the sub-scenario design, which is planned and needs design decisions, as do assumptions as
nodes.

**A variant overrides single values and categories only.**
What: `POST .../scenario/variant` replaces a number, a text or a category. A curve, a time
series or a date is refused. A value is given in the attribute's own unit; a variant cannot
change the unit. `GET .../scenario/overridable` lists what a variant may override; the
website's Scenario Builder has a tab for it ("Make a Variant"). In the agent's chat,
`show changeable <scenario>` lists the values and
`variant <scenario> as <name>: Component.Attribute = value` writes the variant; there a
component is named by its label, so two components with the same label cannot be told apart.
Impact: a what-if on a curve or a series needs a scenario written by hand.
Since: platform 0.6.0.
Status: open.

**A link counts as real only when the replica connects its two ends in one step.**
What: a scenario's `ComponentLink` names the property of the replica it restates
(`mirrorsLink`); one without it is assumed for the scenario. The platform looks for a property
stated between exactly those two, or between one of them and the catalogue entry the other is
derived from. A link over two other steps (a building in a site in a region, linked region to
building) is listed as assumed. Scenarios saved before this say nothing until
`POST .../scenario/links/annotate` is run on them, so their links are listed as assumed, each
with the note that the replica connects the two.
Impact: "which links of this scenario are assumptions?" is only answered correctly for
scenarios built or annotated since. Nothing stops a model run on an assumed link.
Since: the next platform release (unreleased) and core ontology 0.11.0.
Status: open.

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
Since: platform 0.6.0.
Status: deliberate; a parameter can be annotated with a label.

**A secret written literally in a configuration file is only left out if the user confirms it.**
What: empty values and `${ENV}` placeholders are recorded as "set at deployment" and never
stored. A literal password is stored unless the agent proposes to leave it out and the user
agrees.
Impact: a literal secret can end up in the services graph if nobody notices the proposal.
Since: platform 0.6.0.
Status: open; keep secrets out of configuration files (use `${ENV}` placeholders).

**The Excel import is strict.**
What: every column of a workbook must have its link declared in the workspace extension first;
column headers that are not valid class names are renamed (`CAPEX_energy` becomes
`CAPEXEnergy`) and the rename is reported.
Impact: an older workbook may need its extension built first (the Ontology Manager does this).
Since: platform 0.6.0.
Status: deliberate: the converter never makes up a predicate.

**Workspaces built before core 0.6.0 need rebuilding.**
What: older extensions follow the Ontology Manager's old pattern, and older stores keep the
reasoner's output in the same graphs as the asserted data.
Impact: queries that read only asserted data see extra triples in those stores.
Since: platform 0.6.0 and core ontology 0.6.0.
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
Since: platform 0.6.0 and core ontology 0.7.0.
Status: re-provision every workspace; re-onboard workspaces onboarded before 2026-08-13; rebuild
(or re-onboard) workspaces whose services ask for derived values, so the agent declares them.

**Deprecated core aliases are kept longer than one release.**
What: the aliases core 0.6.0 deprecated (renamed attribute categories and duplicate predicates,
such as `WindResourceAttribute` → `WindAttribute`) are still in ontology 0.10.0, although the
rule is to keep an alias for one release.
Impact: none for data; the deprecated names remain visible in the ontology.
Since: core ontology 0.7.0.
Status: decided (James, 2026-10-10): kept until the live workspaces are re-onboarded. They were
re-onboarded on 2026-12-03, so the aliases can go in the next ontology release.

## Code quality

**Error handling and hand-built Turtle are still being cleaned up.**
What: a test (`tests/test_code_debt_ratchet.py`) counts these per file and only lets them go
down. In platform 0.6.0: platform 252 broad `except`, 53 silent `except`, 227
f-string Turtle lines (see `tests/code_debt_baseline.json` for the current counts).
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

### In the next platform release (unreleased) and core ontology 0.11.1

- A working folder that shipped its services' registrations (`services/*.yaml`) had them
  ignored, and they were copied into the workspace by hand. The agent now registers them when
  it builds the folder, and takes a registration uploaded into the chat of a built workspace.
- A folder's own registration with no address read like a service that could not be
  submitted to. It is now shown as the foundation: every record of the workspace in one view.
  The website's Scenario Builder and Submission pages label it the same way and offer no
  Submit for it (`GET .../submission/templates` states `foundation` per registration).
- A registration could be added to a built workspace only through the agent's chat. The
  Service Requirements Builder page now takes one too, with the same check.
- `submit` in a new chat on a built workspace answered "upload a working folder". It now
  sends the scenario on disk, as `convert` already showed it.
- A run submitted in the chat was missing from the website's Past Results list: only the
  website's Submit kept the record. Both now write the same record.
- The 60 classes that only group attributes (`EnergyConverterAttribute`) read, in an ontology
  browser, like concepts with no content, under a description written for developers. Each is
  now marked `isAttributeGroup` and described in plain words; the Ontology Manager does the
  same for the group of a new workspace class.

### In the next platform release (unreleased) and core ontology 0.11.0

- A scenario could not say which of its links exist in the replica and which it assumes:
  `linkType` held `scenario_automatic` for nearly every link. A `ComponentLink` now names the
  link it restates (`mirrorsLink`), written by the platform at build time and listed by
  `GET .../scenario/links`.

### In platform 0.6.0 and core ontology 0.10.0

- The REST submit checks the payload against the contract again and refuses an incomplete
  one. `force=true` sends it anyway, and the response and the saved run say so.
- A contract field can name the unit its value must be in; the platform converts, the payload
  carries the units of its values, and validation reports a value that is not in the unit asked for.
- Overrides can be created again, now through the API: `POST .../scenario/variant` writes a
  scenario based on a saved one with some attribute values overridden (the Streamlit
  assumption tools were the only writer and went with that app). Tests check the writer and
  the reader together, including two variants of one attribute and a refused double override.

### In platform 0.6.0 and core ontology 0.7.0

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
  Builder's completeness gate and instance lists, and scenario sync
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

### In platform 0.6.0 and core ontology 0.6.0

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
