# The service-requirements language: specification

**Status:** normative description of the language as the platform implements it on
`fix/foundations` (October 2026). Every rule names the code it comes from in a
**Source** line, so the text can be checked against the implementation. Where the
code is inconsistent or leaves something undefined, the rule says so and section 13
lists it as an open issue. Nothing in this document is aspirational, except section
12 (SHACL), which is marked as planned.

**Audience:** people who write or check a service contract, and people who need a
precise reference for the mechanism (for example, a paper). For a step-by-step guide,
read [INTEGRATING_A_SERVICE.md](INTEGRATING_A_SERVICE.md) instead.

## 1. Conventions

The key words **MUST**, **MUST NOT**, **SHOULD** and **MAY** are used as in RFC 2119.

A *contract* is one service-requirements document: a YAML file in a workspace's
`services/` folder. A *payload* is what the platform sends to the service for one
scenario. A *scenario* is the RDF graph the contract is resolved against.

Every YAML example in this document starts with a marker comment, and
`tests/test_service_requirements_spec.py` checks each one against the platform's own
parser:

| Marker | Meaning, as checked by the test |
|---|---|
| `# example: valid` | The platform parses it, and the requirement extraction and connection reader accept it. |
| `# example: rejected` | The platform's parser refuses it with an error. |
| `# example: not caught` | Wrong, but the platform accepts it without an error. Section 10 explains each one. |
| `# example: fragment` | Part of a document. Only checked to be valid YAML. |

## 2. What a contract is

A contract states the data a model needs to run, as a template of the payload it
wants. Each field has a name on the left (what the model reads) and a reference on
the right (where Digicities finds the value in the knowledge graph). The platform
resolves the references for one scenario and sends the result.

The running example is the wind power forecaster: a wind park, its turbines, and the
weather stream the park is linked to.

```yaml
# example: valid
service_name: WindForecast
description: Wind power forecaster for one park
connection:
  transport: redis
  host: redis
  port: 6379
  result_stream: windforecast.eolica.Alkmaar
scenario_data:
  uri: Scenario.URI
  label: Scenario.label
  windPark:
    name: WindPark.label
    uri: WindPark.URI
    Roughness: WindPark.Roughness
    windTurbine:
      link: CL.WindPark.WindTurbine
      template:
        uri: WindTurbine.URI
        HubHeight: WindTurbine.HubHeight
        RotorDiameter: WindTurbine.RotorDiameter
        PowerCurve: WindTurbine.PowerCurve
    weather:
      link: CL.WindPark.Weather
      template:
        uri: Weather.URI
        WindspeedForecast_live: Weather.WindspeedForecast.hasLiveTimeSeriesReference
```

For a scenario with one park, two turbines and one weather stream, the payload is:

```json
{
  "service_name": "WindForecast",
  "description": "Wind power forecaster for one park",
  "scenario_data": {
    "uri": "https://digicities.info/proj/ws/Scenario/baseline",
    "label": "Baseline",
    "windPark": [
      {
        "name": "WindparkAlkmaar",
        "uri": "https://digicities.info/proj/ws/WindPark/Alkmaar",
        "Roughness": 0.1,
        "windTurbine": [
          {"uri": ".../WindTurbine/Alkmaar_1", "HubHeight": 80.0, "RotorDiameter": 71.0,
           "PowerCurve": {"points": [[3.0, 0.0], [12.0, 2300.0]], "x_unit": "M-PER-SEC", "y_unit": "KiloW"}},
          {"uri": ".../WindTurbine/Alkmaar_2", "HubHeight": 80.0, "RotorDiameter": 71.0}
        ],
        "weather": [
          {"uri": ".../Weather/weather_forecasts_openmeteo_Alkmaar",
           "WindspeedForecast_live": "weather.forecasts.openmeteo.Alkmaar"}
        ]
      }
    ]
  }
}
```

The weather stream is not special. It is a component (`Weather`) whose attribute
(`WindspeedForecast`) is a live time series. The stream address is that attribute's
`hasLiveTimeSeriesReference` in the replica, and the contract asks for it like any
other value.

## 3. Grammar

```ebnf
contract        = mapping of top-level-key to its value ;
top-level-key   = "service_name"          (* MUST, a non-empty string *)
                | "description"           (* MAY, free text *)
                | "connection"            (* MAY, see section 7 *)
                | "scenario_data"         (* MUST to produce a payload, a block *)
                | "optional_attributes"   (* MAY, list of attribute-ref or class *)
                | "derived_attributes"    (* MAY, list of attribute-ref *)
                | "required_when"         (* MAY, attribute-ref to end condition, below *)
                | "required_attributes" ; (* deprecated, ignored: see section 6 *)

block           = mapping of field-name to value ;
value           = reference | value-spec | literal | block | link-block | list of value ;
value-spec      = mapping with "ref" : reference ,
                  and "unit" : qudt-code and/or "currency" : currency-code ,
                  and no other key ;                       (* section 4.6 *)
link-block      = mapping with "link" : link-ref , "template" : block ,
                  and any number of further field-name : link-block ;

link-ref        = "CL." , class-token , "." , class-token ;
reference       = class-token , "." , member ;  (* class-token not "CL" *)
member          = identity | attribute-token , [ "." , property-token ] ;
identity        = "URI" | "label" ;           (* matched without regard to case *)
attribute-ref   = class-token , "." , attribute-token ;

class-token     = local-name ;                (* a dici_onto: class *)
attribute-token = local-name ;                (* a dici_onto: attribute class *)
property-token  = local-name ;                (* a dici_onto: property *)
local-name      = letter-or-underscore , { letter | digit | "_" | "-" } ;
qudt-code       = a QUDT unit code (KiloW, MegaW-HR, UNITLESS) ;
currency-code   = a QUDT currency code (CHF, EUR) ;
field-name      = any YAML mapping key ;
literal         = any YAML scalar that is not a reference in its context ;
```

Every reader (the converter, its clean step, payload validation and the Scenario
Builder's completeness gate) decides what is a reference, a link and a control list
with one implementation, so the shape above is the only one. A string inside a YAML
list is a literal.

**Source:** `backend/service_requirements/contract.py` (`parse_reference`,
`parse_link`, `parse_value_spec`).

**Source:** `backend/api_submission/ttl_converter.py` (`RobustTTL2YAMLProcessor._term`,
`_process_value`, `_process_link`, `_resolve_string_value`),
`backend/service_requirements/template.py` (`build_service_template`,
`parse_yaml_to_components`).

A token names the `dici_onto:` IRI with that local name: `WindTurbine` names
`https://digicities.info/ontology#WindTurbine`. A token that is not a valid local name
names nothing. A link-ref MUST have exactly three dot-separated parts.

**Source:** `ttl_converter.py` `_term` (the `_LOCAL_NAME` pattern), `_process_link`.

## 4. Field expressions

### 4.1 Scenario fields

`T.URI` and `T.label`, where `T` is `dici_onto:Scenario` or a subclass of it (the
ontology decides, not the spelling), resolve to the scenario's IRI and to its
`rdfs:label`, or the last segment of its IRI when it has none.

**Source:** `ttl_converter.py` `_resolve_string_value`.

### 4.2 Identity fields

Inside a block for class `T`, `T.URI` resolves to the current instance's IRI, and
`T.label` to its `rdfs:label` (or the last segment of its IRI when it has none). The
member name is compared without regard to case, so `T.uri` works. A root block
SHOULD carry `name: T.label` and `uri: T.URI`, and a link-block's template SHOULD
carry `uri: T.URI`, because the template parser uses them to recognise blocks.

**Source:** `ttl_converter.py` `_resolve_string_value`; `template.py`
`build_service_template`, `parse_yaml_to_components`.

### 4.3 Attribute fields

`T.A` resolves to the value of the current instance's attribute of class `A`: the
node the instance reaches through an attribute edge (a predicate that is
`rdfs:subPropertyOf* dici_onto:hasAttribute`, or any edge to a node that is an
attribute) and that is an instance of `A` (`rdf:type`, then `rdfs:subClassOf*`). Only
that node is used. If the instance has no such node, the field has no value.

The value depends on the attribute's kind, read from the hierarchy:

| Kind | Value sent |
|---|---|
| Physical, SimpleCost, UnitBasedCost, Dynamic (a static value) | `qudt:value`, as a number when its datatype is numeric |
| SimpleValue | `dici_onto:hasAttributeValue` |
| DataPath | `dici_onto:hasDataPath` |
| Categorical | the local name of the `dici_onto:hasCategoricalValue` IRI; for data written before that property was stated, the category the attribute node is typed with |
| Curve | `{"points": [[x, y], ...], "x_unit": ..., "y_unit": ...}` from `dici_onto:hasDataPoints` |
| Event | the temporal value, rewritten as `01-01-<year>` when it holds a year (see issue 7) |

Each value's unit is sent beside it, in the payload's `units` block (section 4.7); a
curve's axis units are in the curve. A field that needs its value in a given unit says
so (section 4.6); the platform then converts.

**Source:** `ttl_converter.py` `_find_attribute`, `_extract_attribute_value`,
`_category_value`, `_convert_literal`; `backend/ontology_kinds.py` (`kind_of_node`).

### 4.4 Nested property fields

`T.A.p` resolves to a property of the attribute node. `p` MUST be a time series
reference property, that is `rdfs:subPropertyOf* dici_onto:hasTimeSeriesReference`
(`hasHistoricTimeSeriesReference`, `hasLiveTimeSeriesReference`,
`hasFutureTimeSeriesReference`). The value is read through `p` or any subproperty of
it, so `T.A.hasTimeSeriesReference` is met by a live reference. Any other property
resolves to nothing. Segments after `p` are ignored (see issue 4).

The generator names these fields `<A>_historic`, `<A>_live` and `<A>_future`.

**Source:** `ttl_converter.py` `_get_nested_attribute`; `template.py`
`attribute_field`, `TS_REFERENCE`.

### 4.5 Literals

A string that is not a reference in its context is sent unchanged. This includes a
string that has the reference shape but names a class other than the current
block's class: it is left as written and then removed by the clean step (section 9).
The clean step removes a string only when it equals the contract's reference at the
same position; any other string is data, whatever it contains.

**Source:** `ttl_converter.py` `_resolve_string_value`, `clean_placeholder_values`.

### 4.6 Fields that name their unit

A field MAY name the unit its value must be in:

```yaml
# example: fragment
CapMax: {ref: EnergyConverter.CapMax, unit: KiloW}
Efficiency: {ref: EnergyCarrierFlow.OutputEfficiency, unit: UNITLESS}
Price: {ref: EnergyCarrierFlow.Price, unit: KiloW-HR, currency: CHF}
Demand: {ref: EnergyCarrierFlow.Demand.hasHistoricTimeSeriesReference, unit: KiloW}
```

`ref` is a reference (sections 4.3, 4.4) and is required or optional like any other
(section 6). `unit` is a QUDT unit code; for a cost it is the unit the cost is per
(CHF per kWh is `unit: KiloW-HR, currency: CHF`). `currency` is a QUDT currency code.

Every value in a replica carries its own `qudt:unit` (a cost also `dici_onto:currency`),
so the platform converts it. Factors come from QUDT (`data/ontology/imports/
qudt_conversions.json`, built by `scripts/build_qudt_conversions.py` from a pinned QUDT
release): SI value = (value + offset) × multiplier. A cost converts inversely by the
unit it is per (0.1 CHF/kWh is 100 CHF/MWh).

The value is **refused**, with the reason, when:

- its unit is a different kind of quantity (a different QUDT dimension vector):
  energy where power is asked;
- either unit is not one QUDT can convert;
- it states no unit, unless the field asks for a plain number (`UNITLESS`,
  `FRACTION`, `NUM`);
- its currency differs from the one asked for (the platform has no exchange rates);
- a currency is asked for something that is not a cost;
- it is a time series in another unit: a series is sent as its file, which the
  platform does not rewrite;
- it is not a number (a category, free text). No limit (`"inf"`, `"-inf"`) is sent
  as written when the unit is one the field accepts.

A refused value is never sent. Payload validation reports it as an error, or a
warning for an optional field (section 10.3). A field without `unit` sends the value
as held, in whatever unit that is; the `units` block says which (section 4.7).

**Source:** `contract.py` `parse_value_spec`, `refused`; `ttl_converter.py`
`_value_in_unit`, `_converted`, `_check_series_unit`; `backend/unit_conversion.py`.

**Not covered:** the Service Requirements Builder UI reads a value spec's attribute
but writes plain references back, so saving a contract from the builder drops its
units.

### 4.7 Units in the payload

The payload carries the unit of every value the data states one for. The values keep
the contract's shape and stay plain numbers and strings; a top-level `units` block of
the same shape gives each value's unit. What the service does with them is up to the
service.

```json
{
  "service_name": "ehubx",
  "scenario_data": {
    "flows": [
      {"uri": "...", "Price": 0.12, "Demand": "resources/heat.csv"},
      {"uri": "...", "Efficiency": 0.9}
    ]
  },
  "units": {
    "scenario_data": {
      "flows": [
        {"Price": {"per": "KiloW-HR", "currency": "CHF"}, "Demand": "KiloW"},
        {"Efficiency": "UNITLESS"}
      ]
    }
  }
}
```

- A unit is a QUDT code (`KiloW`). A cost, or anything with a currency, is
  `{"per": <QUDT code>, "currency": <QUDT currency code>}`, each part only when the
  data states it.
- A field that names its unit (section 4.6) gives the unit the value was sent in.
- A series reference (section 4.4) gives the unit of its series: its series node's
  `qudt:unit`, else the attribute's.
- A dict in `units` holds only the keys with a unit below them. A list keeps every
  position of the list it mirrors, `null` where an element has no unit.
- A value whose data states no unit, or more than one, has none. An identity, a
  link end, a category, a date and a curve have none.
- No value has a unit: there is no `units` block.

A contract with `units_in_payload: false` is sent no `units` block. A contract whose
own payload has a top-level `units` key keeps it, and is sent no block either.

**Source:** `ttl_converter.py` `_get_attribute_value`, `_get_nested_attribute`,
`_stated_unit`, `_unit_sent`, `split_units`, `finish_payload`; `contract.py`
`UNITS_KEY`, `UNITS_IN_PAYLOAD_KEY`.

### 4.8 Run settings in the payload

A service needs the settings of the run (a start, a number of steps, a discount
rate, a solver) as much as the data. They are the workspace's service configuration
profiles (`ServiceConfiguration`, in `services/*.ttl`), never part of a scenario, so
the payload carries every profile in a top-level `configuration` list, one entry per
profile. Their units are under `units.configuration`, in the same shape.

```json
{
  "scenario_data": {"...": "..."},
  "configuration": [
    {"profile": "run", "service": "energy_study", "applies_to": [],
     "settings": {"Start": "2030-01-01T00:00", "TimeSteps": 4, "DiscountRate": 0.05}},
    {"profile": "pypsa", "service": "energy_study", "applies_to": [],
     "settings": {"Solver": "highs"}}
  ],
  "units": {
    "configuration": [{"settings": {"TimeSteps": "NUM", "DiscountRate": "UNITLESS"}}, null]
  }
}
```

- `service` is the service the profile configures; `applies_to` the components it
  is tuned for (empty: the whole run).
- A setting is named by its term (the class under `ConfigurationAttribute`) and is a
  plain number or string.
- A workspace with no profiles is sent no `configuration`.

A contract with `configuration_in_payload: false` is sent none. A contract whose own
payload has a top-level `configuration` key keeps it.

**Source:** `run_settings.py` `read_run_settings`, `workspace_run_settings`;
`ttl_converter.py` `finish_payload`; `contract.py` `CONFIGURATION_IN_PAYLOAD_KEY`.

## 5. Blocks and links

### 5.1 Root blocks

A block directly under `scenario_data` whose fields reference class `T` (the first
field that references a class with instances in the scenario decides `T`) becomes a
**list**: one entry per instance of `T` that the scenario links to. Each entry is the
block resolved with that instance as the current instance. When no instance of `T`
is linked to the scenario, the block yields no list and its references stay
unresolved.

**Source:** `ttl_converter.py` `_detect_implicit_component_type`,
`_find_components_for_context`.

### 5.2 Link blocks

A link-block `{link: CL.S.T, template: ...}` becomes a **list** of the instances of
`T` linked to the source instances, one entry per target, each resolved with that
target as the current instance. The source instances are:

1. the scenario, when `S` is `dici_onto:Scenario` or a subclass of it;
2. else the current instance, when it is an instance of `S`;
3. else every instance of `S` in the scenario.

A link is a `dici_onto:ComponentLink` node in the scenario graph
(`hasInputEntity` to `linksInputyEntityTo`). The platform follows it in **both
directions**. Duplicate targets are sent once. A link-block with no targets yields an
empty list. A link-block always yields a list, even for one target.

Further link-blocks MAY sit beside `link` and `template`, or inside `template`. Both
are resolved with each target as the current instance.

**Source:** `ttl_converter.py` `_process_link`, `_find_linked_components`,
`_build_indexes`.

### 5.3 Root blocks reached through a link

A root-level link-block (for example `rooms: {link: CL.Building.Room, ...}` beside
`building`) sends the rooms linked to the scenario's buildings side by side with the
building block, instead of nested in it.

**Source:** `template.py` `build_service_template` (the `linked_root` case).

### 5.4 Which block contains which

The language does not decide nesting. The contract's author (or the onboarding agent)
decides it when the contract is written. The agent nests the contained class inside
its container, and reads which side contains which from the meaning of the link
predicate in the ontology: `partOf`, `locatedIn`, `hasLocation` and `locatedAt` put
the owner inside the target; `contains`, `hasPart`, `locationOf` and
`locationContains` put the target inside the owner.

At conversion, `CL.WindPark.WindTurbine` and `CL.WindTurbine.WindPark` find the same
pairs, because links are followed in both directions.

**Source:** agent `onboarding_agent/core/template_bridge.py` (`_type_edges`), agent
`core/builder.py` (`owner_contains`); `ttl_converter.py` `_find_linked_components`.

## 6. Optional, derived and required inputs

**Every reference in `scenario_data` is required**, unless the reference, or the
attribute it reads (`T.A` for `T.A.p`), is listed under one of two optional
top-level lists. Both checks that read a contract, the Scenario Builder's
completeness gate and payload validation, apply this one rule through the same
function.

- `optional_attributes: [T.A, ...]`: the data may lack `T.A`. The field stays in the
  payload template; an instance without a value is sent without that field.
  An entry that is a class (`T`) says a scenario may have no `T` at all: a link block
  whose class it is may come out empty, and the payload check notes it instead of
  failing. A registration that serves several scenarios lists the classes some of them
  do not have (a storage case with no generators).
- `derived_attributes: [T.A, ...]`: values the platform computes at convert time
  (section 6.3), exempt in the same way.
- `required_when: {T.A: {destination: C}}`: the value is required of every record
  of a list whose destination (or `source`) is a `C`, and asked of no other record.
  One list can then hold records that need different values: a flow into a consumer
  needs a demand, a flow out of an import a price. A list of classes means any of
  them; naming both ends means both must match. Which class a record at an end is
  comes from the payload's own lists (the converter puts every `C`, subclasses
  included, in a list of `C`), so the contract must list `C` and the block must ask
  for that end (`T.hasDestination`); the payload check reports a rule that breaks
  either. The Scenario Builder's gate treats the value as optional (it keeps every
  record); payload validation applies the rule per record. Never part of the payload.

```yaml
# example: fragment
required_when:
  EnergyCarrierFlow.SinkUseEquals: {destination: EnergyConsumer}
  EnergyCarrierFlow.FlowOutEff:    {source: [EnergyConverter, EnergyStorage]}
```

The lists hold references as written in the contract (`T.A`), never payload field
names, so two blocks with a field of the same name do not collide. `URI` and `label`
fields are required like any other; they always resolve for an instance.

`required_attributes` is **deprecated** and has no effect: every reference is
required already. Validation reports a warning when a contract still carries it.

**Source:** `backend/service_requirements/contract.py` (`required_references`,
`is_required`, `exempt_references`).

### 6.1 In the Scenario Builder (completeness gate)

When a scenario is built against the contract, an instance of a component type that
lacks a value (no value, or an empty string or list) for any required attribute is
**left out of the scenario**, with its links.

A requirement on a class applies to instances of that class and of every class under
it (`rdfs:subClassOf*` in the workspace extension plus the core): a requirement on
`EnergyConverter` is met by a PV system that carries the required attributes, and a PV
system without them is left out. A component under two requirement classes must meet
both. When the workspace extension cannot be read, only the core hierarchy is used and
the response says so (`warnings`). The Scenario Builder offers the instances of a
required class and of its subclasses, and marks a subclass instance with one `*` per
`rdfs:subClassOf` level below the required class (`PV*` under `EnergyConverter`), so it
is not mistaken for the required class. The API gives the levels: `superclass_distance`
in `GET /scenario/instances`, `requirement_distance` in `POST /scenario/validate`.

```yaml
# example: valid
service_name: OrchardYield
scenario_data:
  uri: Scenario.URI
  tree:
    name: Tree.label
    uri: Tree.URI
    Variety: Tree.Variety
    WeightMean: Tree.WeightMean
    WeightStandardDeviation: Tree.WeightStandardDeviation
optional_attributes:
  - Tree.Variety
derived_attributes:
  - Tree.WeightMean
  - Tree.WeightStandardDeviation
```

**Source:** `backend/scenario_builder/requirements.py`
(`extract_required_attributes_enhanced`, `drop_optional_requirements`);
`backend/scenario_builder/emitter.py` (`get_filtered_components_for_ttl`,
`_requirement_absent`).

### 6.2 In payload validation

A required field whose reference does not resolve, or comes back unchanged, is an
**error**. An optional or derived field that does not resolve is a **warning**.

**Source:** `backend/api_submission/validation.py` (`validate_payload`).

### 6.3 Derived values

A derived value is a statistic over the components linked to each instance:
`Tree.WeightMean` is the mean of `Apple.Weight` over the apples linked to each tree.
A contract that uses one MUST list it under `derived_attributes`, and the workspace
ontology MUST declare its attribute class as an aggregate (core 0.7.0):

```turtle
dici_onto:WeightMean rdfs:subClassOf dici_onto:AggregateAttribute ;
    dici_onto:aggregatesAttribute dici_onto:Weight ;
    dici_onto:usesStatistic dici_onto:mean .
```

`usesStatistic` names the statistic property the Collections compute: `mean`,
`median`, `sum`, `minValue`, `maxValue`, `count` or `standardDeviation`. What to
compute comes from this declaration, never from the class name: the name
`WeightMean` is only the convention the onboarding agent uses when it writes the
declaration (instruction `add_aggregate_attribute`). A reference that is listed but
not declared is not computed, and the reason is reported with the conversion.

At convert time the platform computes the statistic in the Collections graph and
adds exactly the values the contract names to the scenario. The scenario never
receives any other collection data.

**Source:** `backend/collections/materializer.py` (`ensure_template_aggregates`);
`backend/collections/queries.py` (`aggregate_declarations`);
`backend/api_submission/materialize.py` (`derived_values`,
`materialize_against_workspace`); `backend/ontology_manager/instructions.py`
(`add_aggregate_attribute`).

## 7. The connection block

`connection` says where the service listens. It is registration data, and the
platform removes it before conversion, so it never reaches the payload. Values MAY use
`${VAR}` or `${VAR:-default}`, expanded from the environment.

```yaml
# example: fragment
connection:
  transport: http
  url: ${MODEL_URL:-http://host.docker.internal:8020/api/digicities/run}
  method: POST          # POST, PUT or GET (section 7.1)
  auth_type: none       # none | bearer | api_key | basic
  timeout: 120
```

```yaml
# example: fragment
connection:
  transport: redis
  host: redis
  port: 6379
  request_stream: windforecast.requests       # where the platform publishes
  result_stream: windforecast.eolica.Alkmaar  # where results are read
  timeout: 120
```

| Key | Transport | Default |
|---|---|---|
| `transport` | both | `http` |
| `url`, `method`, `headers`, `auth_type`, `auth_credentials`, `timeout` | http | `""`, `POST`, `{}`, `none`, `{}`, `60` |
| `host`, `port`, `request_stream`, `result_stream`, `payload_field`, `request_id_field`, `encode_payload_as_json`, `poll_timeout`, `timeout` | redis | `localhost`, `6379`, `""`, `""`, `payload`, `request_id`, `true`, `120`, `120` |

A Redis contract MAY omit `request_stream`. The platform then cannot start a run
(submission fails with an error) and can only read results. The connection block
MUST NOT list the streams a model reads its inputs from: a stream belongs to the
component it describes, through that component's live time series attribute
(section 2).

**Source:** `backend/api_submission/connection.py` (`resolve_connection`,
`expand_env`, `submit_via_connection`); `backend/api_submission/transports.py`
(`submit_redis`); `ttl_converter.py` `process` (removes `connection`).

### 7.1 A service that reads its request from the URL

With `method: GET` the payload travels in the URL, not in a body.

```yaml
# example: fragment
connection:
  transport: http
  url: ${MODEL_URL:-http://host.docker.internal:8000}/simulate/{pc6}
  method: GET
  timeout: 600
```

- The platform makes one call per component of the request. The fields outside the
  component list go with every call.
- A `{field}` in the URL is filled from the field of that name, and the other fields
  become the query. A field's name is its own, whichever blocks hold it, and a field
  nearer the component wins. So the contract should state only what the service reads:
  a `uri` or `name` left in it is sent too.
- `service_name`, `description` and `units` are not sent.
- A URL holds single values. A request with two component lists, or a list inside a
  component (a series), is refused before anything is sent, naming the field. So is a
  component with no value for a `{field}` the URL needs.
- A failed call does not stop the others, but a call that gets no answer does. The
  outcome is `{"calls": [...]}`: for each call what it asked, its URL, its status and
  what came back. The run counts as failed if any call failed.
- Keep a `{field}` outside `${VAR:-default}`, as above. A brace inside the default ends
  the variable early.
- A link-local address (a cloud host's own metadata) is refused, directly or by
  redirect, because a GET hands back what it reads.
- **test connection** sends HEAD to the URL before its first `{field}`, because a real
  GET could start a run.

**Source:** `transports.py` (`submit_http`, `url_records`); `connection.py`
(`test_connection`).

## 7A. What comes back: the outputs block

A contract can say what the service returns, and which input component each result
belongs to. The block is optional, and is never sent. A contract without it means
what it always did: what comes back is undeclared.

```yaml
# example: fragment
outputs:
  - component: Building            # one result per Building of the request
    stream: flexibility.schedules  # where it is published; absent = in the response
    identified_by: uri             # the result field naming the instance
    attributes:
      power_g2b: {ref: Building.GridImportPower, unit: KiloW}
      ElectricityCost: {ref: Building.ElectricityCost, currency: CHF}
      IndoorTemperature: Building.IndoorTemperature
  - component: Location            # one result per Location: for the whole region
    attributes:
      peak_kw: {ref: Location.PeakLoad, unit: KiloW}
```

`attributes` has the grammar of the request: the service's field on the left, and on
the right a reference (section 4.3), or a value spec naming its unit and currency
(section 4.6). The fields of a nested result are written with dots, for example
`months.summary.grid_import_kwh`.

When the response holds a link to a file instead of the values, `file_field` names the
response field holding it (with dots if nested), and `attributes` then names the file's
columns:

```yaml
# example: fragment
connection:
  url: ${MODEL_URL:-http://host.docker.internal:8000}/simulate/{pc6}
  method: GET
  file_base_url: ${MODEL_FILES:-http://host.docker.internal:8080}
outputs:
  - component: PostcodeArea
    file_field: url                # {"status": "success", "pc6": "1842EM", "url": "/files/a.csv"}
    identified_by: pc6
    attributes:
      demand_kwh: {ref: PostcodeArea.ElectricityDemand, unit: KiloW-HR}
```

The platform fetches each file straight after its call and keeps it under
`results/<service>/<run>_files/`, because the service may overwrite it on its next run. A
relative link is read against the URL that was called, or `file_base_url` where another
host serves the files. The run's record gets one `result_files` entry per block and call:
the `component`, the `instance` (`identified_by`, from the response or else the request;
without one, the `uri` the call sent),
the `source`, where it was `saved`, and for a csv or tsv file its `columns`, `rows` and the
declared `missing_columns`. A file that cannot be had is an `error` in its entry, up to
200 MB. Credentials go only to the service's own host. A block has `stream` or
`file_field`, not both.

The values stay in the file: as with results in a response, they are kept with the run and
are not written to the graph.

`component` is the point of the block: a result for a building and a result for the
region it belongs to are different things, and only this says which one a service
returns. It must be a class the request reads, or `Scenario` for a result of the
whole run. Every reference in the block must read that class. Saving a contract that
breaks either rule is refused, because the results would link to nothing.

The attribute is a class, declared in the core or an extension like any other.

The platform records each output in the service's Turtle as a
`ComponentAttributeOutput` (section 11): `providesOutputEntity` is the component,
`providesOutputAttribute` the class, `atStreamAddress` the stream, `hasResultFileField`
the response field holding the link, `hasResultField` the field and `hasUnitLabel` the
unit.

## 8. Field names

The left side of a field is the name the model reads, and the contract's author MAY
choose it freely. The generator's defaults are:

| Field | Default name |
|---|---|
| a block | the class name in camelCase (`windPark`) |
| a static attribute `A` | `A` |
| a time series attribute `A` | `A_historic`, `A_live`, `A_future` |
| the root's label | `name` |
| an instance's IRI | `uri` |

A rename changes only the field name, never the reference. A child block never
carries its instance's label unless a rename asks for it, because the generator skips
a child's `label` field.

**Source:** `template.py` (`build_service_template`, `attribute_field`,
`list_template_fields`).

## 9. What is sent when a value is missing

A field whose reference does not resolve is left out of the payload. A block that
ends up empty is left out. Lists stay, possibly empty.

`service_name` and `description` are copied into the payload. `connection`,
`units_in_payload` and the control lists (`optional_attributes`, `derived_attributes`,
`required_attributes`) describe the contract and are never sent. A value left out has
no unit in the `units` block (section 4.7).

**Source:** `ttl_converter.py` (`process`, `clean_placeholder_values`, `finish_payload`).

## 10. Checks: what they guarantee, and what they do not

### 10.1 Parsing

The platform refuses a contract that is not valid YAML or has no `service_name`.

```yaml
# example: rejected
description: a contract without a service name
scenario_data:
  uri: Scenario.URI
```

Nothing else is refused when a contract is read. These are accepted without an
error:

```yaml
# example: not caught
service_name: BrokenLink
scenario_data:
  sites:
    link: CL.Site
    template:
      uri: Site.URI
```

A link-ref with two parts names no link. Reading the contract accepts it; only payload
validation later reports that the block found no components (section 10.3).

```yaml
# example: not caught
service_name: WrongNestedProperty
scenario_data:
  park:
    name: WindPark.label
    uri: WindPark.URI
    RoughnessUnit: WindPark.Roughness.hasUnitLabel
```

A nested property that is not a time series reference resolves to nothing
(section 4.4). Validation reports the field as a missing required input.

**Source:** `template.py` `parse_yaml_to_components`, `parse_service_template`.

### 10.2 Scenario completeness gate

**Guarantees:** every component in a scenario built by the Scenario Builder against
a contract has a non-empty value for every attribute the contract requires of its
type (section 6.1), including nested time series references.

**Does not guarantee:** that the values are correct, in range or in the right unit;
that the required links exist; anything about
scenarios written by other tools (the onboarding agent writes its own baseline
scenarios and checks them with its own build gate).

**Source:** `emitter.py` `get_filtered_components_for_ttl`.

### 10.3 Payload validation

Validation runs on the converted payload before placeholders are removed.

**Guarantees:**
- An error for every link-block or root block that found no component.
- An error when the payload holds nothing besides `service_name` and `description`.
- For every required field (section 6): an error when its reference did not
  resolve or came back unchanged.
- A warning for every optional or derived field whose reference did not resolve.
- For a field that names its unit (section 4.6): an error when its value could not
  be given in that unit (a warning when the field is optional), with the reason.

The result is `is_valid` (no errors), the errors and warnings, and a data quality of
`good`, `needs_review` or `poor`.

**Does not catch:**
- Wrong values: ranges, datatypes, plausibility; units only for fields that name
  them (section 4.6).
- A reference to a class or attribute that does not exist in the ontology. It just
  does not resolve, which is an error unless the field is listed optional.
- Why a link-block found nothing: a malformed link-ref (section 10.1), a class with
  no instances and a missing link all give the same error.
- A missing `request_stream` on a Redis contract.
- Duplicated or contradictory field names.

**Where it blocks:** the Streamlit submission and the web app refuse a payload that
failed validation. The REST `POST /submit` checks the payload it is given against the
template again and refuses an invalid one, or an empty one (all component lists
empty), with 422, unless `force` is set; a forced submission carries the errors in
its response and in the saved run (`validation`). The check gives the same verdict
on the payload as sent as on the raw payload Convert checks.

**Source:** `validation.py` `validate_payload`, `ValidationResult`;
`apps/api/submission.py` (`convert`, `_hollow_payload_reason`, `submit`);
`apps/streamlit/components/api_submission_module/submission_core.py`.

### 10.4 The onboarding agent's build gate

When the onboarding agent builds a workspace, it converts the baseline scenario
exactly as submission does and compares the payload with the source data: every
instance and every value the source holds for what the service consumes must be in
the payload, or the build lists what is missing and submission is refused until the
user fixes or overrides it. This is a check of the agent's build, not of the
language.

**Source:** agent `onboarding_agent/core/payload_gate.py` (`check_payload`).

## 11. What the platform records from a contract

When a service is registered, the platform writes its requirements into the
workspace's `<http://services>` graph:

- one `dici_onto:Service` node;
- one `ComponentAttributeRequirement` per required attribute
  (`hasInputEntity` the class, `hasInputAttribute` the attribute class);
- one `ComponentComponentRequirement` per required link (two `hasInputEntity`);
- one `ComponentAttributeOutput` per output the model produces, with its result
  stream as `atStreamAddress`, or the response field linking its file as
  `hasResultFileField`.

Configuration profiles (`ServiceConfiguration`, `hasConfigurationParameter`) live in
the same graph. They are not part of the contract YAML and are not sent in the
payload.

**Source:** `backend/service_requirements/requirements.py` (`requirements_ttl`); agent
`core/builder.py` (`_write_service`), agent `core/configuration.py`.

## 12. Relation to SHACL (planned, not implemented)

The language is checked today by the converter and the two checks in section 10.
A SHACL version is planned. It would state the same requirements as shapes, so any
SHACL validator could check a scenario without the converter. The mapping would be:

| Construct | SHACL |
|---|---|
| root block of class `T` | a node shape with `sh:targetClass dici_onto:T`, limited to instances linked to the scenario (a SPARQL-based target) |
| field `T.A` | a property shape on the attribute edge (`dici_onto:hasAttribute`, read with the inferred subproperty triples) with `sh:qualifiedValueShape [ sh:class dici_onto:A ]` |
| required (gate) | `sh:qualifiedMinCount 1`, plus a value shape (`qudt:value` or the kind's value property, `sh:minCount 1`) |
| optional | the same shape without a minimum count |
| `T.A.p` | a property shape on the attribute node with `sh:path p` and `sh:minCount 1` |
| link-block `CL.S.T` | a property shape on `S` whose path walks the scenario's ComponentLink nodes in both directions (`sh:alternativePath`), with `sh:class dici_onto:T` |

What SHACL would add that the language cannot state today:

- datatypes (`sh:datatype`); units are stated today by value specs (section 4.6),
  which SHACL would state as `qudt:unit` with `sh:in`;
- cardinality (exactly one hub height per turbine, at least one turbine per park);
- value ranges (`sh:minInclusive`, `sh:maxInclusive`);
- a standard validation report, published with the service in the services graph.

Derived values (section 6.3) need computed data, so they would stay outside plain
SHACL (SHACL rules or the current Collections step).

## 13. Open issues found while writing this specification

These are inconsistencies or gaps in the implementation. Fixed ones are marked
FIXED; each open one needs a decision.

1. **"Required" had opposite defaults.** FIXED: one rule, required unless listed
   optional or derived, read by one function for the gate and validation
   (section 6).
2. **Two meanings of `required_attributes`.** FIXED: the control lists hold
   references (`T.A`), never field names; `required_attributes` is deprecated and
   ignored. The requirement extraction's class-to-attributes map
   (`parse_service_requirements`, `GET /scenario/requirements`) is called
   `requirements_by_class`; the API also returns it under the old name
   `required_attributes` for one release.
3. **Control lists reached the payload.** FIXED: they are never sent (section 9).
4. **Nested paths differ between modules.** The converter reads one time series
   reference property and ignores further segments; the Scenario Builder accepts any
   property and any depth.
5. **Type matching differs.** FIXED: the
   completeness gate, the Scenario Builder's instance lists and the Assumptions
   module now match classes through `rdfs:subClassOf*`, like the converter
   (section 6.1).
6. **Link direction and predicate are not part of resolution.** Conversion walks the
   scenario's ComponentLink nodes in both directions; the replica's link predicate
   plays no part. Nesting is decided only when the contract is written (section 5.4).
7. **Event values are shortened.** A temporal value holding a year is sent as
   `01-01-<year>`, dropping its month and day.
8. **The template parser reads names.** FIXED:
   reading a contract back (`parse_yaml_to_components`) takes the flavour from the
   reference property's place under the time series reference properties
   (`rdfs:subPropertyOf*`), never from the field name, and a field belongs to a block
   only when its reference's class segment is the block's class.
9. **Text that looked like a reference was removed.** FIXED: the clean step
   removes a string only when it equals the contract's reference at that position.
10. **REST submission does not block on validation errors.** FIXED: `POST /submit`
    checks the payload again and refuses an invalid one unless `force` is set
    (section 10.3).
11. **Aggregates were found by name.** FIXED: the platform computes the references
    listed under `derived_attributes`, from the ontology's declaration of each
    aggregate class (`aggregatesAttribute`, `usesStatistic`, core 0.7.0), never
    from a statistic suffix of the name (section 6.3).
12. **Three reference shapes.** FIXED: one shape (section 3), shared by the
    converter, the validator, the clean step and the gate.
13. **No version.** A contract carries no language version; changes to the language
    are visible only in the platform's history.
14. **References inside a YAML list never resolve, but the gate requires them.** A
    mapping inside a list (`rows: [{height: Site.Height}]`) is read for its
    references, so the completeness gate and payload validation require
    `Site.Height`; the converter returns the list as written, so the service receives
    the text `Site.Height` and validation reports it unresolved. A string directly in
    a list (`names: [Site.Name]`) is read as a literal by every reader and sent as
    written. No contract in the bundled demo workspaces, the test use cases, the
    regression harness or the test suites uses either form (checked 2026-10-10), so
    nothing depends on it yet. It needs a decision: resolve references in lists
    (one value per listed reference), or refuse a reference in a list when the
    contract is read.

## 14. Versioning

The language has no version field (issue 13). This document describes the language
as implemented on the platform's `fix/foundations` branch. Changes to the language
are recorded in the platform's `CHANGELOG.md`.
