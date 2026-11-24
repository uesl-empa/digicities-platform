# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

import pandas as pd
from rdflib import RDFS, Graph, Literal, URIRef

from backend.ontology_kinds import AttributeKind
from backend.replica_builder.attribute_rules import (
    TIME_SERIES_COLUMNS,
    WorkbookColumn,
    parse_column_type,
)
from backend.replica_builder.utils.ttl_attribute_helpers import (
    curve_points_literal,
    dici_term,
    escape_iri,
    kind_term,
    parse_curve_points,
    prefixed_or_iri,
)
from backend.replica_builder.utils.ttl_attribute_helpers import (
    escape_ttl_string as _lit,
)

_UNIT_NS = "http://qudt.org/vocab/unit/"
_CURRENCY_NS = "http://qudt.org/vocab/currency/"


def process_excel_to_ttl(project_uri, file_path, output_ttl_path, uri_mode="default",
                         default_units=None, *, ontology):
    """
    Extended script to handle different attribute types.
    Now with fixed curve data processing and correct annotation format.
    Updated to include datasource functionality and time-based sources (Historic/Live/Future).
    Enhanced to handle multiple time-based variants of the same attribute.
    Modified to handle Live attributes with /ts pattern and reorder output.
    UPDATED: Changed time series structure to use forward links from attributes.
    UPDATED: Added direct time series reference properties to attributes.
    UPDATED: Added attribute type declarations and merged with additional functionality.
    UPDATED: Added support for Class Object and Identifier attribute types.
    UPDATED: Added support for Event attribute type with temporal precision handling.
    FIXED: Event type formatting and float year recognition.
    UPDATED: Added support for Resource attribute type.
    NEW: Added support for SimpleValue and CustomPhysicalRatio attribute types.
    FIXED: Class Object handling to create direct predicate relationships.
    NEW: Added URI mode parameter to handle different URI generation patterns.
    NEW: Added LinkedClassObjectType support for ClassObject attributes.
    UPDATED: Added dici_onto:hasUnitLabel (DatatypeProperty) alongside qudt:unit (ObjectProperty)
             for Physical, UnitBasedCost, Geospatial, Curve (xUnitLabel/yUnitLabel), and
             TimeSeries (Historic/Live/Future) attribute types to provide a human-readable
             string unit representation for applications, maintaining full backwards compatibility.
             CustomPhysicalRatio now uses dici_onto:hasUnitLabel exclusively (ratio units have
             no single QUDT IRI).

    Unit label strategy per attribute type:
      Physical        -> qudt:unit <IRI> (kept) + dici_onto:hasUnitLabel "string" (new)
      UnitBasedCost   -> qudt:unit <IRI> (kept) + dici_onto:hasUnitLabel "string" (new)
      Geospatial      -> qudt:unit <IRI> (kept) + dici_onto:hasUnitLabel "string" (new)
      Curve           -> dici_onto:xUnit unit:<IRI> (kept) + dici_onto:xUnitLabel "string" (new)
                         dici_onto:yUnit unit:<IRI> (kept) + dici_onto:yUnitLabel "string" (new)
      Historic/Future -> qudt:unit <IRI> on TimeSeries (kept) + dici_onto:hasUnitLabel "string" (new)
      Live            -> qudt:unit <IRI> on TimeSeries (kept) + dici_onto:hasUnitLabel "string" (new)
      CustomPhysical  -> dici_onto:hasUnitLabel "num/den" ONLY (qudt:unit string was invalid before)
      SimpleCost      -> no unit (unchanged)
      SimpleValue     -> no unit (unchanged)
      Event           -> no unit (unchanged)
      Categorical     -> no unit (unchanged)
      Identifier      -> no unit (unchanged)
      Annotation      -> no unit (unchanged)
      ClassObject     -> no unit (unchanged)

    Args:
        project_uri (str): The base project URI
        file_path (str): Path to the Excel file
        output_ttl_path (str): Path for the output TTL file
        uri_mode (str): URI generation mode - "default", "full-uri-in-cell", or "complete-project-uri"
        ontology (rdflib.Graph, required): the workspace ontology extension(s);
            the core is added here. Each attribute value is linked by the
            predicate the ontology declares for that class and attribute (the
            specific predicate of the sheet's class or of its nearest ancestor,
            :func:`backend.ontology_scaffold.link_predicate`); a column no
            declared predicate links is an error naming it. A predicate is
            never made up from the sheet and column names.

    Returns:
        list[str]: what was read but not written, one note per column (a link
        whose target no row defines). Raises ValueError if an id is on more
        than one row of a sheet.
    """
    import pandas as pd
    import math
    import rdflib
    import re
    import warnings
    import datetime
    from collections import defaultdict

    # Suppress openpyxl data validation warnings
    warnings.filterwarnings('ignore', category=UserWarning, module='openpyxl')

    def is_nonempty(val):
        if pd.isna(val):
            return False
        if isinstance(val, str):
            s = val.strip().lower()
            if s == "" or s == "na":
                return False
        return True

    def format_decimal(num):
        if num.is_integer():
            return f"{int(num)}.0"
        else:
            return f"{num}"

    def number_literal(num):
        """A number as a Turtle literal. Infinity (Calliope `.inf`, a
        tool's "no limit") has no xsd:decimal form: written as one it was
        the invalid `"inf"^^xsd:decimal`. xsd:double spells it INF / -INF."""
        if math.isinf(num):
            return f'"{"INF" if num > 0 else "-INF"}"^^xsd:double'
        return f'"{format_decimal(num)}"^^xsd:decimal'

    def measured_literal(value):
        """A measured value or a cost as a Turtle literal, in the form the cell
        gives it: a whole number written as one (`6`, a count) stays a whole
        number, as a simple value does; `6.0` and `6.5` are decimals."""
        import numpy as np
        if isinstance(value, (int, np.integer)) and not isinstance(value, (bool, np.bool_)):
            return f'"{int(value)}"^^xsd:integer'
        if isinstance(value, str) and re.fullmatch(r"-?(0|[1-9][0-9]*)", value.strip()):
            return f'"{int(value.strip())}"^^xsd:integer'
        return number_literal(float(value))

    def simple_value_literal(value):
        """A simple value as a Turtle literal, in the form the cell gives it.
        Text stays text, so a code with leading zeros keeps them."""
        import numpy as np
        if isinstance(value, (bool, np.bool_)):
            return f'"{str(bool(value)).lower()}"^^xsd:boolean'
        try:
            num = float(value)
        except (TypeError, ValueError):
            return f'"{_lit(str(value).strip())}"^^xsd:string'
        if math.isnan(num):
            return f'"{_lit(str(value).strip())}"^^xsd:string'
        if isinstance(value, str):
            text = value.strip()
            if re.fullmatch(r"-?(0|[1-9][0-9]*)", text):     # a whole number written out
                return f'"{int(text)}"^^xsd:integer'
            if not re.fullmatch(r"-?(0|[1-9][0-9]*)?\.[0-9]+([eE][-+]?[0-9]+)?|-?[1-9][0-9]*[eE][-+]?[0-9]+",
                                text) and not math.isinf(num):
                return f'"{_lit(text)}"^^xsd:string'     # a code that only looks like a number (007)
            return number_literal(num)
        if math.isfinite(num) and num.is_integer():
            return f'"{int(num)}"^^xsd:integer'
        return number_literal(num)

    def date_literal(value):
        """A date as a Turtle literal, typed only as what it is: a date, or a
        time stamp at midnight (how a spreadsheet holds a date), is an
        xsd:date; a time stamp with a time of day is an xsd:dateTime; text
        that is neither stays text, never an xsd:date it could not be."""
        if isinstance(value, datetime.datetime):
            stamp = value
        elif isinstance(value, datetime.date):
            return f'"{value.isoformat()}"^^xsd:date'
        else:
            text, stamp = str(value).strip(), None
            for fmt in ('%d.%m.%Y', '%d/%m/%Y'):
                try:
                    stamp = datetime.datetime.strptime(text, fmt)
                    break
                except ValueError:
                    continue
            if stamp is None:
                try:
                    stamp = datetime.datetime.fromisoformat(text)
                except ValueError:
                    return f'"{_lit(text)}"'
        if stamp.time() == datetime.time(0) and stamp.tzinfo is None:
            return f'"{stamp.date().isoformat()}"^^xsd:date'
        return f'"{stamp.isoformat()}"^^xsd:dateTime'

    def generate_instance_uri(project_uri, sheet_name, row_id, uri_mode):
        """Generate instance URI based on the specified URI mode.

        The id comes from a cell, so characters Turtle forbids in an IRI
        (spaces, quotes, <>, ...) are percent-encoded; ClassObject links to the
        row are encoded the same way, so they still resolve."""
        if uri_mode == "default":
            return f"<{project_uri}/{sheet_name}/{escape_iri(str(row_id).strip())}>"
        elif uri_mode == "full-uri-in-cell":
            # Assume row_id contains the complete URI
            return f"<{escape_iri(str(row_id).strip())}>"
        elif uri_mode == "complete-project-uri":
            # project_uri should end with # and row_id is just the identifier
            return f"<{project_uri}{escape_iri(str(row_id).strip())}>"
        else:
            raise ValueError(f"Unknown uri_mode: {uri_mode}")

    def generate_attribute_uri(instance_uri_content, attr_name, uri_mode):
        """Generate attribute URI based on the instance URI and mode"""
        # Remove the angle brackets from instance_uri_content for processing
        base_uri = instance_uri_content.strip('<>')

        if uri_mode == "default":
            return f"<{base_uri}/{attr_name}>"
        elif uri_mode == "full-uri-in-cell":
            return f"<{base_uri}/{attr_name}>"
        elif uri_mode == "complete-project-uri":
            return f"<{base_uri}/{attr_name}>"
        else:
            raise ValueError(f"Unknown uri_mode: {uri_mode}")

    def generate_timeseries_uri(instance_uri_content, attr_name, time_type, uri_mode):
        """Generate time series URI based on the instance URI and mode"""
        # Remove the angle brackets from instance_uri_content for processing
        base_uri = instance_uri_content.strip('<>')

        if uri_mode == "default":
            return f"<{base_uri}/{attr_name}_{time_type.lower()}/ts>"
        elif uri_mode == "full-uri-in-cell":
            return f"<{base_uri}/{attr_name}_{time_type.lower()}/ts>"
        elif uri_mode == "complete-project-uri":
            return f"<{base_uri}/{attr_name}_{time_type.lower()}/ts>"
        else:
            raise ValueError(f"Unknown uri_mode: {uri_mode}")

    if not isinstance(ontology, rdflib.Graph):
        raise TypeError("process_excel_to_ttl needs the workspace ontology as an rdflib "
                        f"Graph (got {type(ontology).__name__})")
    from backend.ontology_kinds import DICI as _DICI, with_core as _with_core
    from backend.ontology_scaffold import link_predicate as _link_predicate
    _schema = _with_core(ontology)
    link_cache = {}

    def specific_predicate(sheet, attr_name):
        """The predicate linking a ``sheet`` instance to its ``attr_name`` value."""
        key = (sheet, attr_name)
        if key not in link_cache:
            pred = _link_predicate(_schema, _DICI[sheet], _DICI[attr_name])
            if pred is None:
                raise ValueError(
                    f"{sheet}.{attr_name}: the ontology declares no predicate linking "
                    f"`{sheet}` to `{attr_name}`; link the attribute to the class in the "
                    "Ontology Manager first")
            link_cache[key] = f"<{pred}>"
        return link_cache[key]

    from backend.ontology_kinds import (categorical_individuals as _individuals,
                                        category_items as _category_items,
                                        resolve_category as _resolve_category)
    category_cache = {}

    def declared_category(sheet, attr_name, value):
        """The declared value (named individual) a categorical cell names, by its
        stated data code or label. A value the ontology does not declare is an
        error: a category IRI is never minted from cell text."""
        key = (attr_name, str(value).strip())
        if key not in category_cache:
            found = _resolve_category(_schema, _DICI[attr_name], value)
            if found is None:
                declared = sorted(str(i) for i in _individuals(_schema, _DICI[attr_name]))
                raise ValueError(
                    f"{sheet}.{attr_name}: the value `{value}` is not a declared value of "
                    f"`{attr_name}` (matched by its data code or label; declared: "
                    f"{', '.join(declared) or 'none'}). Add it as a value of the attribute "
                    "with that code, or correct the cell")
            category_cache[key] = f"<{found}>"
        return category_cache[key]

    def add_specific_attr_uri(sheet, attr_name, attr_uri, specific_attr_list):
        s_attr_uri = f"{specific_predicate(sheet, attr_name)} {attr_uri}"
        if s_attr_uri not in specific_attr_list:
            specific_attr_list.append(s_attr_uri)

    def get_clean_header_value(col_tuple, index, is_nonempty_func):
        """Extract header value, filtering out pandas Unnamed placeholders"""
        if len(col_tuple) <= index:
            return None
        val = col_tuple[index]
        if not is_nonempty_func(val):
            return None
        val_str = str(val).strip()
        if val_str.startswith("Unnamed:") or val_str.startswith("Unnamed_"):
            return None
        return val_str

    def process_curve_data(value, where):
        """Parse a curve cell ('[(x,y);(x,y);...]', JSON pairs, a list of
        pairs, ...) into [[x, y], ...]. Points that cannot be read are never
        dropped silently: the count is reported against ``where``."""
        try:
            points, dropped = parse_curve_points(value)
        except Exception as e:
            print(f"Warning: curve {where}: could not parse curve data ({e}); "
                  f"no points written (value: {str(value)[:80]!r})")
            return []
        if dropped:
            print(f"Warning: curve {where}: {dropped} point(s) could not be parsed "
                  f"and were dropped; {len(points)} kept (value: {str(value)[:80]!r})")
        elif not points:
            print(f"Warning: curve {where}: no points could be parsed "
                  f"(value: {str(value)[:80]!r})")
        return points

    def get_datasource_lines(datasource_value, ref_uri_map):
        """Split a datasource value on ';' and resolve each part.

        Parts that match a known reference ID → prov:wasDerivedFrom <ref_uri>.
        Parts that don't match → dcterms:source "..."^^xsd:string (backwards compat).
        Returns a list of bare predicate-object strings (no leading tab, no trailing ; or .).
        """
        parts = [v.strip() for v in str(datasource_value).split(';') if v.strip()]
        lines = []
        for part in parts:
            if part in ref_uri_map:
                lines.append(f'prov:wasDerivedFrom {ref_uri_map[part]}')
            else:
                lines.append(f'dcterms:source "{_lit(part)}"^^xsd:string')
        return lines

    # Validate uri_mode parameter
    valid_modes = ["default", "full-uri-in-cell", "complete-project-uri"]
    if uri_mode not in valid_modes:
        raise ValueError(f"Invalid uri_mode '{uri_mode}'. Must be one of: {valid_modes}")

    # Check if the Excel file has a 7th header row with "LinkedClassObjectType"
    # First, read just the header area to detect the structure
    def has_linked_class_object_type_header(file_path):
        """Check if any sheet has LinkedClassObjectType in row index 6 (7th row)"""
        try:
            # Read raw Excel without treating rows as headers
            raw_sheets = pd.read_excel(file_path, sheet_name=None, header=None, nrows=7)
            for sheet_name, raw_df in raw_sheets.items():
                if sheet_name in ("Data Validation", "Reference"):  # debt-ok: workbook sheet names, not ontology terms
                    continue
                if len(raw_df) >= 7:
                    # Check row index 6 (7th row, 0-indexed) for "LinkedClassObjectType"
                    row_6_values = raw_df.iloc[6].astype(str).str.strip().tolist()
                    if "LinkedClassObjectType" in row_6_values:
                        return True
            return False
        except Exception as e:
            print(f"Warning: Could not detect header structure: {e}")
            return False

    # Determine number of header rows based on file structure
    has_7th_header = has_linked_class_object_type_header(file_path)

    if has_7th_header:
        # Read Excel file with 7 header rows to include LinkedClassObjectType
        sheets = pd.read_excel(file_path, sheet_name=None, header=[0, 1, 2, 3, 4, 5, 6], dtype=object)
    else:
        # Read Excel file with 6 header rows (original behavior)
        sheets = pd.read_excel(file_path, sheet_name=None, header=[0, 1, 2, 3, 4, 5], dtype=object)

    ttl_lines = []
    # TTL prefixes
    ttl_lines.extend([
        "@prefix dici_onto: <https://digicities.info/ontology#> .",
        "@prefix qudt: <http://qudt.org/schema/qudt/> .",
        "@prefix unit: <http://qudt.org/vocab/unit/> .",
        "@prefix dcterms: <http://purl.org/dc/terms/> .",
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .",
        "@prefix cur: <http://qudt.org/vocab/currency/> .",
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .",
        # Empty prefix maps to the project's own namespace so things like
        # :BaseCarrier (free-form annotation columns) get well-formed,
        # project-scoped IRIs instead of the bogus placeholder.
        f"@prefix : <{project_uri}#> .",
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .",
        "@prefix prov: <http://www.w3.org/ns/prov#> .",
        "@prefix schema: <https://schema.org/> .",
        "",
        "",
    ])

    # Store instance declarations and attribute value declarations separately
    instance_declarations = []
    # Each instance is named by its record id (rdfs:label), unless the sheet
    # gives it a label of its own: a typed name is matched against labels,
    # never against the IRI.
    instance_labels = Graph()
    attribute_value_declarations = []
    class_object_declarations = []  # New: store class object declarations separately
    identifier_declarations = []  # New: store identifier declarations separately
    reference_declarations = []  # Reference class definition and instances
    ref_uri_map = {}  # maps reference ID string -> URI string e.g. "<project_uri/Reference/ref_id>"

    # --- Process Reference tab (before main loop so ref_uri_map is populated) ---
    if "Reference" in sheets:  # debt-ok: the workbook's Reference sheet name
        ref_df = sheets["Reference"]

        reference_declarations.extend([
            "# --- Reference class and instances ---",
            "dici_onto:Reference a owl:Class ;",
            "\trdfs:subClassOf prov:Entity ;",
            '\trdfs:label "Reference" ;',
            '\trdfs:comment "A citable information source used in a Digicities scenario or dataset." .',
            "",
        ])

        ref_id_col = None
        for col in ref_df.columns:
            if col[0] == "id":
                ref_id_col = col
                break

        if ref_id_col is not None:
            for _, ref_row in ref_df.iterrows():
                ref_id = ref_row[ref_id_col]
                if not is_nonempty(ref_id):
                    continue
                ref_id_str = str(ref_id).strip()
                ref_uri = f"<{project_uri}/Reference/{escape_iri(ref_id_str)}>"
                ref_uri_map[ref_id_str] = ref_uri

                ref_props = [f"{ref_uri} a dici_onto:Reference"]

                for col in ref_df.columns:
                    attr_name_r = str(col[0]).strip()
                    if attr_name_r == "id":
                        continue
                    if attr_name_r.startswith("Unnamed:") or attr_name_r.startswith("Unnamed_"):
                        continue
                    val = ref_row[col]
                    if not is_nonempty(val):
                        continue
                    val_str = str(val).strip()

                    if attr_name_r == "description":
                        ref_props.append(f'\trdfs:label "{_lit(val_str)}"')
                    elif attr_name_r == "ReferenceType":  # debt-ok: Reference sheet column header
                        # A declared kind of source (a value of ReferenceType, found
                        # by its code or label); a cell no value declares keeps the
                        # dici_onto term it names, as core's DOI is written.
                        kind = _resolve_category(_schema, _DICI.ReferenceType, val_str)
                        ref_props.append(f'\tdici_onto:hasReferenceType '
                                         f'{f"<{kind}>" if kind else dici_term(val_str)}')
                    elif attr_name_r == "URL":
                        ref_props.append(f'\tschema:url "{_lit(val_str)}"^^xsd:anyURI')
                    elif attr_name_r == "comment":
                        ref_props.append(f'\trdfs:comment "{_lit(val_str)}"')
                    elif attr_name_r == "AccessDate":
                        ref_props.append(f'\tdcterms:dateAccessed {date_literal(val)}')

                reference_declarations.append(" ;\n".join(ref_props) + " .")
                reference_declarations.append("")

    # Track which attributes we've already logged a default-unit stamp for, so a
    # workbook with many rows doesn't repeat the message per instance.
    stamped_default_logged = set()

    # --- Which instances this workbook actually defines -------------------------
    # A ClassObject cell is "Sheet/instanceId" and, in default URI mode, was turned
    # into <project_uri/Sheet/instanceId> with NO check that the target exists. A
    # typo therefore emitted a link to a URI that no row defines — and because the
    # ontology gives these predicates an rdfs:range, materializing the closure then
    # TYPED that URI (RDFS rule rdfs3). The replica gained an "instance" that is in
    # no spreadsheet row, has no attributes and no source, and is counted by every
    # instance query. The replica must contain only what the workbook defines, so
    # collect the real ids up front and refuse to link to anything else.
    known_instances = defaultdict(set)          # sheet name -> {row id}
    # An id names one record: its URI. Two rows with the same id wrote both rows'
    # values onto that one URI (a cost of 400 AND 350 on the same attribute), and
    # every reader then picked one. Which row is meant is the workbook's to say,
    # so a repeated id stops the import, naming each one and its rows.
    first_row = len(next(iter(sheets.values())).columns[0]) + 1 if sheets else 1
    repeated = []
    for _name, _df in sheets.items():
        if _name == "Data Validation":  # debt-ok: workbook sheet name, not an ontology term
            continue
        _id_col = next((c for c in _df.columns if c[0] == "id"), None)
        if _id_col is None:
            continue
        _rows = defaultdict(list)
        for _i, _v in enumerate(_df[_id_col]):
            if is_nonempty(_v):
                _rows[str(_v).strip()].append(first_row + _i)
        repeated += [f"{_name}: id '{_id}' is on rows {', '.join(map(str, _at))}"
                     for _id, _at in _rows.items() if len(_at) > 1]
        if _name != "Reference":  # debt-ok: the workbook's Reference sheet name
            known_instances[_name] = set(_rows)
    if repeated:
        raise ValueError(f"{len(repeated)} id(s) are used on more than one row; an id "
                         f"names one record, so each row needs its own: " + "; ".join(repeated))
    known_instances["Reference"] = set(ref_uri_map)
    unresolved_links = []

    def resolves_in_workbook(value: str) -> bool:
        """True if a default-mode ClassObject cell names a row this workbook defines.

        Conservative on purpose. A cell with no "/" can never address an instance, so
        it is rejected. A "Sheet/id" whose sheet exists but has no such row is a typo,
        so it is rejected. A sheet this workbook doesn't contain is left alone — that
        may be a deliberate reference to data loaded separately into the same project.
        """
        text = str(value).strip()
        if "/" not in text:
            return False
        sheet, _, row_id = text.partition("/")
        sheet, row_id = sheet.strip(), row_id.strip()
        if sheet not in known_instances:
            return True                          # unknown sheet: not ours to judge
        return row_id in known_instances[sheet]

    for sheet_name, df in sheets.items():
        if sheet_name in ("Data Validation", "Reference"):  # debt-ok: workbook sheet names, not ontology terms
            continue

        # Find the "id" column
        id_col = None
        for col in df.columns:
            if col[0] == "id":
                id_col = col
                break
        if id_col is None:
            continue

        # Group columns by attribute name to identify time-based variants
        attr_groups = defaultdict(list)
        for col in df.columns:
            col_name = col[0]
            if col_name == "id":
                continue
            if col_name.endswith("_datasource"):
                continue
            attr_groups[col_name].append(col)

        # Process each row
        for _, row in df.iterrows():
            row_id = row[id_col]
            if not is_nonempty(row_id):
                continue

            # Generate instance URI using the specified mode
            instance_uri = generate_instance_uri(project_uri, sheet_name, row_id, uri_mode)
            instance_lines = [f"{instance_uri} a dici_onto:{sheet_name}"]
            labelled = False

            instance_attr_uris = set()
            attr_uri_list = []
            specific_attr_uri_list = []
            annotation_lines = []
            class_object_lines = []  # New: collect class object properties for this instance
            identifier_uris = []  # New: collect identifier URIs for this instance

            # Process each attribute group
            for attr_name, cols in attr_groups.items():
                # Check if this attribute has time-based variants
                time_variants = {}
                non_time_cols = []

                for col in cols:
                    column_type = parse_column_type(col[1] if len(col) > 1 else None,
                                                    f"{sheet_name}.{attr_name}")
                    if column_type in TIME_SERIES_COLUMNS:
                        time_variants[column_type.value] = col
                    else:
                        non_time_cols.append(col)

                # Process time-based variants. A row whose series cells are all
                # empty has no series: no attribute is written for it.
                if any(is_nonempty(row[c]) for c in time_variants.values()):
                    # Create a single attribute URI for all time variants
                    single_attr_uri = generate_attribute_uri(instance_uri, attr_name, uri_mode)

                    if single_attr_uri not in instance_attr_uris:
                        instance_attr_uris.add(single_attr_uri)
                        attr_uri_list.append(single_attr_uri)

                    add_specific_attr_uri(sheet_name, attr_name, single_attr_uri, specific_attr_uri_list)

                    # Get common properties from the first time variant
                    first_col = next(iter(time_variants.values()))
                    qudt_unit = get_clean_header_value(first_col, 2, is_nonempty)
                    # Stamp the ontology default unit when the workbook gives none, so
                    # the instance stays self-describing. Never silent — it logs (once).
                    if not qudt_unit and default_units and attr_name in default_units:
                        qudt_unit = default_units[attr_name]
                        if attr_name not in stamped_default_logged:
                            print(f"[replica-builder] '{attr_name}': no unit in workbook — "
                                  f"stamped ontology default unit:{qudt_unit}")
                            stamped_default_logged.add(attr_name)

                    # A series of prices (an export price per hour) states its
                    # currency in row 5 like any cost; only the unit used to be read.
                    ts_currency = get_clean_header_value(first_col, 4, is_nonempty)

                    def with_currency(lines):
                        if not ts_currency:
                            return lines
                        return lines[:-1] + [lines[-1][:-2] + " ;",
                                             f"\tdici_onto:currency "  # debt-ok: same hand-built TimeSeries block as above
                                             f"{prefixed_or_iri('cur', _CURRENCY_NS, ts_currency)} ."]

                    # Build the single attribute declaration with all time series references
                    attr_properties = [
                        f"a dici_onto:{attr_name}",
                        f"a dici_onto:DynamicAttribute"
                    ]

                    # Collect time series declarations
                    ts_declarations = []

                    for time_type, col in time_variants.items():
                        value = row[col]
                        if not is_nonempty(value):
                            continue

                        # Create TimeSeries URI
                        ts_attr_uri = generate_timeseries_uri(instance_uri, attr_name, time_type, uri_mode)

                        if time_type == "Historic":
                            attr_properties.extend([
                                f"dici_onto:hasHistoricTimeSeries {ts_attr_uri}",
                                f'dici_onto:hasHistoricTimeSeriesReference "{_lit(value)}"^^xsd:string'
                            ])

                            # Build TimeSeries node lines
                            # qudt:unit <IRI> preserved for backwards compat; hasUnitLabel added for string access
                            if qudt_unit:
                                ts_lines = [
                                    f"{ts_attr_uri} a dici_onto:TimeSeries ;",
                                    f'\tdici_onto:storedAt "{_lit(value)}"^^xsd:string ;',
                                    f'\tdici_onto:hasFileName "{_lit(value)}"^^xsd:string ;',
                                    f'\tqudt:unit <http://qudt.org/vocab/unit/{escape_iri(qudt_unit)}> ;',
                                    f'\tdici_onto:hasUnitLabel "{_lit(qudt_unit)}"^^xsd:string .'
                                ]
                            else:
                                ts_lines = [
                                    f"{ts_attr_uri} a dici_onto:TimeSeries ;",
                                    f'\tdici_onto:storedAt "{_lit(value)}"^^xsd:string ;',
                                    f'\tdici_onto:hasFileName "{_lit(value)}"^^xsd:string .'
                                ]

                            ts_declarations.extend(with_currency(ts_lines))
                            ts_declarations.append("")

                        elif time_type == "Future":
                            attr_properties.extend([
                                f"dici_onto:hasFutureTimeSeries {ts_attr_uri}",
                                f'dici_onto:hasFutureTimeSeriesReference "{_lit(value)}"^^xsd:string'
                            ])

                            if qudt_unit:
                                ts_lines = [
                                    f"{ts_attr_uri} a dici_onto:TimeSeries ;",
                                    f'\tdici_onto:storedAt "{_lit(value)}"^^xsd:string ;',
                                    f'\tdici_onto:hasFileName "{_lit(value)}"^^xsd:string ;',
                                    f'\tqudt:unit <http://qudt.org/vocab/unit/{escape_iri(qudt_unit)}> ;',
                                    f'\tdici_onto:hasUnitLabel "{_lit(qudt_unit)}"^^xsd:string .'
                                ]
                            else:
                                ts_lines = [
                                    f"{ts_attr_uri} a dici_onto:TimeSeries ;",
                                    f'\tdici_onto:storedAt "{_lit(value)}"^^xsd:string ;',
                                    f'\tdici_onto:hasFileName "{_lit(value)}"^^xsd:string .'
                                ]

                            ts_declarations.extend(with_currency(ts_lines))
                            ts_declarations.append("")

                        elif time_type == "Live":
                            attr_properties.extend([
                                f"dici_onto:hasLiveTimeSeries {ts_attr_uri}",
                                f'dici_onto:hasLiveTimeSeriesReference "{_lit(value)}"^^xsd:string'
                            ])

                            if qudt_unit:
                                ts_lines = [
                                    f"{ts_attr_uri} a dici_onto:TimeSeries ;",
                                    f'\tdici_onto:realTimeSource "{_lit(value)}"^^xsd:string ;',
                                    f'\tqudt:unit <http://qudt.org/vocab/unit/{escape_iri(qudt_unit)}> ;',
                                    f'\tdici_onto:hasUnitLabel "{_lit(qudt_unit)}"^^xsd:string .'
                                ]
                            else:
                                ts_lines = [
                                    f"{ts_attr_uri} a dici_onto:TimeSeries ;",
                                    f'\tdici_onto:realTimeSource "{_lit(value)}"^^xsd:string .'
                                ]

                            ts_declarations.extend(with_currency(ts_lines))
                            ts_declarations.append("")

                    # Build the final attribute declaration
                    attr_lines = [f"{single_attr_uri} {attr_properties[0]}"]
                    for prop in attr_properties[1:]:
                        attr_lines.append(f"\t{prop}")

                    # Join with proper semicolons and period
                    formatted_attr = " ;\n".join(attr_lines) + " ."

                    # Add the single attribute and all its time series
                    attribute_value_declarations.append(formatted_attr)
                    attribute_value_declarations.append("")
                    attribute_value_declarations.extend(ts_declarations)

                # Process non-time-based columns (existing logic)
                for col in non_time_cols:
                    # The column's kind (or ClassObject), parsed from header row 2;
                    # None when the header leaves it blank.
                    kind = parse_column_type(col[1] if len(col) > 1 else None,
                                             f"{sheet_name}.{attr_name}")

                    qudt_unit = get_clean_header_value(col, 2, is_nonempty)
                    if not qudt_unit and default_units and attr_name in default_units:
                        qudt_unit = default_units[attr_name]
                        if attr_name not in stamped_default_logged:
                            print(f"[replica-builder] '{attr_name}': no unit in workbook — "
                                  f"stamped ontology default unit:{qudt_unit}")
                            stamped_default_logged.add(attr_name)
                    qudt_unit_y = get_clean_header_value(col, 3, is_nonempty)
                    currency = get_clean_header_value(col, 4, is_nonempty)
                    predicate = get_clean_header_value(col, 5, is_nonempty)  # predicate for class objects

                    # NEW: LinkedClassObjectType - only extract if 7th header exists and value is valid
                    linked_class_type = None
                    if has_7th_header:
                        linked_class_type = get_clean_header_value(col, 6, is_nonempty)

                    value = row[col]
                    if not is_nonempty(value):
                        continue

                    # Generate attribute URI using the new helper function
                    attr_uri = generate_attribute_uri(instance_uri, attr_name, uri_mode)

                    # Handle different attribute types
                    if kind is AttributeKind.ANNOTATION:
                        # `rdfs:` is reserved for W3C-defined annotation
                        # properties (label, comment, seeAlso, isDefinedBy).
                        # Pinning an arbitrary column name like `BaseCarrier`
                        # under `rdfs:` produces a syntactically valid but
                        # semantically nonsense IRI — `rdfs:BaseCarrier`
                        # doesn't exist. So:
                        #
                        #  - if the column name matches a valid rdfs:* annotation
                        #    property, emit `rdfs:<name>` (the usual case for
                        #    labels and comments);
                        #  - otherwise emit it under `dici_onto:` (typed by the
                        #    core ontology if a matching annotation property
                        #    exists there) or fall back to the project namespace
                        #    `:<name>` — which is at least a well-formed,
                        #    project-owned IRI.
                        #
                        # The deeper fix is for workbook authors to use the
                        # right attribute type (e.g. `Categorical` for things
                        # like CarrierCategory or BaseCarrier that draw from a
                        # closed vocabulary). Annotation should be reserved
                        # for free-form labels and comments.
                        VALID_RDFS_ANNOTATIONS = {
                            "label", "comment", "seeAlso", "isDefinedBy"
                        }
                        if attr_name in VALID_RDFS_ANNOTATIONS:
                            labelled = labelled or attr_name == "label"
                            annotation_lines.append(
                                f'\trdfs:{attr_name} "{_lit(str(value).strip())}"'
                            )
                        else:
                            # Project namespace — IRI is well-formed and
                            # project-scoped (https://digicities.info/proj/<P>#name).
                            annotation_lines.append(
                                f'\t:{attr_name} "{_lit(str(value).strip())}"'
                            )
                        continue

                    elif kind is WorkbookColumn.CLASS_OBJECT:
                        # Handle Class Object type - create direct predicate relationship.
                        # ClassObject attributes express entity relationships, not measured quantities,
                        # so no unit label is applicable here.
                        if predicate and is_nonempty(predicate):
                            # Check if LinkedClassObjectType is provided
                            # Cell text is percent-encoded where Turtle forbids it
                            # in an IRI — the same encoding generate_instance_uri
                            # gives the target row, so the link still resolves.
                            if linked_class_type and is_nonempty(linked_class_type):
                                # LinkedClassObjectType is always a full URI prefix including
                                # its trailing separator (/ or #). Concatenate directly.
                                target_uri = f"<{linked_class_type.strip()}{escape_iri(str(value).strip())}>"
                            else:
                                # Fall back to existing behavior based on uri_mode
                                if uri_mode == "default":
                                    # Only link to an instance this workbook defines.
                                    # Emitting the triple anyway invents that instance
                                    # via rdfs:range once the closure is materialized.
                                    if not resolves_in_workbook(value):
                                        unresolved_links.append(
                                            (f"{sheet_name}.{attr_name}", str(row_id).strip(),
                                             str(value).strip()))
                                        continue
                                    link_sheet, _, link_id = str(value).strip().partition("/")
                                    target_uri = (f"<{project_uri}/{escape_iri(link_sheet.strip())}/"
                                                  f"{escape_iri(link_id.strip())}>")
                                elif uri_mode == "full-uri-in-cell":
                                    # Assume the value contains the complete target URI
                                    target_uri = f"<{escape_iri(str(value).strip())}>"
                                elif uri_mode == "complete-project-uri":
                                    # Use the project_uri base with the value
                                    target_uri = f"<{project_uri}{escape_iri(str(value).strip())}>"

                            if predicate == "a":
                                class_object_lines.append(f'\ta {target_uri}')
                            else:
                                class_object_lines.append(f'\t{dici_term(predicate)} {target_uri}')
                        continue

                    elif kind is AttributeKind.IDENTIFIER:
                        # Handle Identifier type.
                        # Identifiers are string keys with no physical unit, so no unit label needed.
                        identifier_uri = generate_attribute_uri(instance_uri, attr_name, uri_mode)
                        identifier_uris.append(f'\tdici_onto:hasIdentifier {identifier_uri}')

                        # Create the identifier declaration
                        identifier_lines = [
                            f"{identifier_uri} a dici_onto:{attr_name} ;",
                            f"\ta {kind_term(kind)} ;",
                            f'\tdici_onto:identifierValue "{_lit(str(value).strip())}" .'
                        ]
                        identifier_declarations.extend(identifier_lines)
                        identifier_declarations.append("")
                        continue

                    elif kind is AttributeKind.RESOURCE:
                        # Handle Resource type
                        if attr_uri not in instance_attr_uris:
                            instance_attr_uris.add(attr_uri)
                            attr_uri_list.append(attr_uri)
                        add_specific_attr_uri(sheet_name, attr_name, attr_uri, specific_attr_uri_list)

                        attr_lines = [
                            f"{attr_uri} a dici_onto:{attr_name} ;",
                            f"\ta {kind_term(kind)} ;",
                            f'\tdici_onto:hasDataPath "{_lit(str(value).strip())}"^^xsd:string .'
                        ]
                        attribute_value_declarations.extend(attr_lines)
                        attribute_value_declarations.append("")
                        continue

                    elif kind is AttributeKind.SIMPLE_VALUE:
                        # Handle SimpleValue type - a basic attribute with just a value, NO units.
                        # SimpleValue attributes carry no physical dimension, so no unit label is needed.
                        if attr_uri not in instance_attr_uris:
                            instance_attr_uris.add(attr_uri)
                            attr_uri_list.append(attr_uri)
                        add_specific_attr_uri(sheet_name, attr_name, attr_uri, specific_attr_uri_list)

                        attr_lines = [
                            f"{attr_uri} a dici_onto:{attr_name}",
                            f"a dici_onto:SimpleValueAttribute"
                        ]

                        # Check for datasource
                        ds_col = next((c for c in df.columns if c[0] == f"{attr_name}_datasource"), None)
                        if ds_col:
                            datasource_value = row[ds_col]
                            if datasource_value and is_nonempty(datasource_value):
                                attr_lines.extend(get_datasource_lines(datasource_value, ref_uri_map))

                        # The value in the form the workbook gives it: a yes/no stays a
                        # yes/no, a whole number a whole number, a fraction a decimal,
                        # anything else text.
                        attr_lines.append(f'dici_onto:hasAttributeValue {simple_value_literal(value)}')

                        # Format with semicolons and final period
                        formatted_attr = f"{attr_lines[0]} ;\n\t" + " ;\n\t".join(attr_lines[1:]) + " ."
                        attribute_value_declarations.append(formatted_attr)
                        attribute_value_declarations.append("")
                        continue

                    elif kind is AttributeKind.CUSTOM_PHYSICAL_RATIO:
                        # Handle CustomPhysicalRatio type.
                        # Ratio units (e.g. KWh/yr) cannot be expressed as a single qudt:Unit IRI,
                        # so dici_onto:hasUnitLabel is used exclusively here — replacing the previous
                        # invalid qudt:unit literal. The constituent IRIs are constrained at the class
                        # level via dici_onto:hasRatioUnits in the ontology extension.
                        if attr_uri not in instance_attr_uris:
                            instance_attr_uris.add(attr_uri)
                            attr_uri_list.append(attr_uri)
                        add_specific_attr_uri(sheet_name, attr_name, attr_uri, specific_attr_uri_list)

                        attr_lines = []
                        attr_lines.append(f"{attr_uri} a dici_onto:{attr_name} ;")
                        attr_lines.append(f"\ta dici_onto:CustomPhysicalRatioAttribute ;")

                        # Check for datasource
                        ds_col = next((c for c in df.columns if c[0] == f"{attr_name}_datasource"), None)
                        if ds_col:
                            datasource_value = row[ds_col]
                            if datasource_value and is_nonempty(datasource_value):
                                for ds_line in get_datasource_lines(datasource_value, ref_uri_map):
                                    attr_lines.append(f'\t{ds_line} ;')

                        # Add the numeric value
                        try:
                            numeric_val = float(value)
                            if not math.isnan(numeric_val):
                                attr_lines.append(f'\tqudt:value {measured_literal(value)} ;')
                            else:
                                attr_lines.append(f'\tqudt:value "{_lit(value)}"^^xsd:string ;')
                        except:
                            attr_lines.append(f'\tqudt:value "{_lit(str(value).strip())}"^^xsd:string ;')

                        # Build the unit label string using dici_onto:hasUnitLabel (DatatypeProperty).
                        # Note: qudt:unit is an ObjectProperty requiring a qudt:Unit IRI — it is NOT
                        # used here because no composite ratio IRI exists in QUDT for arbitrary ratios.
                        if qudt_unit and qudt_unit_y:
                            attr_lines.append(f'\tdici_onto:hasUnitLabel "{_lit(qudt_unit)}/{_lit(qudt_unit_y)}" .')
                        elif qudt_unit:
                            attr_lines.append(f'\tdici_onto:hasUnitLabel "{_lit(qudt_unit)}" .')
                        elif qudt_unit_y:
                            attr_lines.append(f'\tdici_onto:hasUnitLabel "1/{_lit(qudt_unit_y)}" .')
                        else:
                            # No units: remove trailing semicolon from last line and close
                            attr_lines[-1] = attr_lines[-1].rstrip(" ;") + " ."

                        formatted_attr = "\n".join(attr_lines)
                        attribute_value_declarations.append(formatted_attr)
                        attribute_value_declarations.append("")
                        continue

                    elif kind is AttributeKind.EVENT:
                        # Handle Event type for temporal data.
                        # Events represent points in time, not physical quantities, so no unit label.
                        if attr_uri not in instance_attr_uris:
                            instance_attr_uris.add(attr_uri)
                            attr_uri_list.append(attr_uri)
                        add_specific_attr_uri(sheet_name, attr_name, attr_uri, specific_attr_uri_list)

                        # Convert value to string and handle floats like 1957.0
                        value_str = str(value).strip()

                        # If it's a float that represents a year (e.g., 1957.0), convert to int
                        try:
                            float_val = float(value_str)
                            if float_val.is_integer() and 1000 <= float_val <= 9999:
                                value_str = str(int(float_val))
                        except:
                            pass

                        # Start building attribute lines
                        attr_lines = [
                            f"{attr_uri} a dici_onto:{attr_name}",
                            f"\ta dici_onto:EventAttribute"
                        ]

                        # Try to parse different date formats
                        temporal_value = None
                        temporal_type = None

                        try:
                            # Check for full timestamp (ISO format or similar)
                            if 'T' in value_str or (':' in value_str and len(value_str) > 5):
                                # A time stamp as ISO 8601 writes it, its offset kept
                                # (`2026-10-08T06:10:00+02:00`), or day first.
                                try:
                                    dt = datetime.datetime.fromisoformat(value_str.replace('Z', '+00:00'))
                                except ValueError:
                                    try:
                                        dt = datetime.datetime.strptime(value_str, '%d.%m.%Y %H:%M:%S')
                                    except ValueError:
                                        dt = None
                                if dt is not None and isinstance(value, datetime.datetime) \
                                        and dt.time() == datetime.time(0) and dt.tzinfo is None:
                                    # A spreadsheet holds a date as a time stamp at midnight.
                                    temporal_value = dt.date().isoformat()
                                    temporal_type = "xsd:date"
                                    attr_lines.append(f"\tdici_onto:hasTemporalPrecision dici_onto:Date")
                                elif dt is not None:
                                    temporal_value = dt.isoformat()
                                    temporal_type = "xsd:dateTime"
                                    attr_lines.append(f"\tdici_onto:hasTemporalPrecision dici_onto:DateTime")

                            # Check for date with month (MM.YYYY or YYYY-MM or YYYY/MM)
                            elif '.' in value_str or '-' in value_str or '/' in value_str:
                                # Try month.year format (e.g., 07.1970)
                                if re.match(r'^\d{1,2}\.\d{4}$', value_str):
                                    parts = value_str.split('.')
                                    temporal_value = f"{parts[1]}-{parts[0].zfill(2)}"
                                    temporal_type = "xsd:gYearMonth"
                                    attr_lines.append(f"\tdici_onto:hasTemporalPrecision dici_onto:YearMonth")
                                # Try year-month format
                                elif re.match(r'^\d{4}-\d{1,2}$', value_str):
                                    parts = value_str.split('-')
                                    temporal_value = f"{parts[0]}-{parts[1].zfill(2)}"
                                    temporal_type = "xsd:gYearMonth"
                                    attr_lines.append(f"\tdici_onto:hasTemporalPrecision dici_onto:YearMonth")
                                # Try full date (DD.MM.YYYY or YYYY-MM-DD)
                                else:
                                    for fmt in ['%d.%m.%Y', '%Y-%m-%d', '%Y/%m/%d', '%d/%m/%Y']:
                                        try:
                                            dt = datetime.datetime.strptime(value_str, fmt)
                                            temporal_value = dt.strftime('%Y-%m-%d')
                                            temporal_type = "xsd:date"
                                            attr_lines.append(f"\tdici_onto:hasTemporalPrecision dici_onto:Date")
                                            break
                                        except:
                                            continue

                            # Check for year only (4 digits)
                            elif re.match(r'^\d{4}$', value_str):
                                temporal_value = value_str
                                temporal_type = "xsd:gYear"
                                attr_lines.append(f"\tdici_onto:hasTemporalPrecision dici_onto:Year")

                            # If we successfully parsed a temporal value
                            if temporal_value and temporal_type:
                                attr_lines.append(f'\tdici_onto:hasTemporalValue "{_lit(temporal_value)}"^^{temporal_type}')
                            else:
                                # Fallback to string if we can't parse it
                                attr_lines.append(f'\tdici_onto:hasTemporalValue "{_lit(value_str)}"^^xsd:string')
                                attr_lines.append(f"\tdici_onto:hasTemporalPrecision dici_onto:Unknown")

                        except Exception as e:
                            # If all parsing fails, store as string
                            attr_lines.append(f'\tdici_onto:hasTemporalValue "{_lit(value_str)}"^^xsd:string')
                            attr_lines.append(f"\tdici_onto:hasTemporalPrecision dici_onto:Unknown")

                        # Check for datasource
                        ds_col = next((c for c in df.columns if c[0] == f"{attr_name}_datasource"), None)
                        if ds_col:
                            datasource_value = row[ds_col]
                            if datasource_value and is_nonempty(datasource_value):
                                for ds_line in get_datasource_lines(datasource_value, ref_uri_map):
                                    attr_lines.append(f'\t{ds_line}')

                        # Properly format the attribute declaration with semicolons and final period
                        attr_lines[-1] = attr_lines[-1] + " ."
                        formatted_attr = " ;\n".join(attr_lines)

                        attribute_value_declarations.append(formatted_attr)
                        attribute_value_declarations.append("")
                        continue

                    elif kind is AttributeKind.CATEGORICAL:
                        # Categorical attributes classify instances, not measured
                        # quantities, so no unit label is needed.
                        if attr_uri not in instance_attr_uris:
                            instance_attr_uris.add(attr_uri)
                            attr_uri_list.append(attr_uri)
                        add_specific_attr_uri(sheet_name, attr_name, attr_uri, specific_attr_uri_list)

                        # The category is the named individual the Ontology
                        # Manager declared for this value (found by its data code
                        # or label), stated with hasCategoricalValue, never as an
                        # extra rdf:type.
                        # A cell may state several values (a CHP's two output
                        # carriers): one hasCategoricalValue per value node.
                        category = " , ".join(dict.fromkeys(
                            declared_category(sheet_name, attr_name, v)
                            for v in _category_items(value)))
                        if not category:                 # an empty list states nothing
                            continue
                        attr_lines = [
                            f"{attr_uri} a dici_onto:{attr_name} ;",
                            f"\ta dici_onto:CategoricalAttribute ;",
                            f"\tdici_onto:hasCategoricalValue {category} .",
                        ]
                        attribute_value_declarations.extend(attr_lines)
                        attribute_value_declarations.append("")
                        continue

                    # Add to attribute URI lists for non-time-based attributes
                    if attr_uri not in instance_attr_uris:
                        instance_attr_uris.add(attr_uri)
                        attr_uri_list.append(attr_uri)
                    add_specific_attr_uri(sheet_name, attr_name, attr_uri, specific_attr_uri_list)

                    attr_lines = []

                    # Check for _datasource column
                    ds_col = next((c for c in df.columns if c[0] == f"{attr_name}_datasource"), None)
                    datasource_value = None
                    if ds_col:
                        datasource_value = row[ds_col]

                    if kind is AttributeKind.CURVE:
                        # Handle Curve type.
                        # xUnit / yUnit (ObjectProperties → qudt:Unit IRI) with their
                        # xUnitLabel / yUnitLabel (DatatypeProperties → xsd:string) alongside,
                        # so applications can read the unit string without resolving QUDT IRIs.
                        #
                        # Both are OPTIONAL and must be omitted when the header row is blank:
                        # interpolating a missing value emitted the literal IRI `unit:None`,
                        # which resolves to nothing and silently poisoned every curve whose
                        # y-unit row was empty — whether deliberately (a dimensionless thrust
                        # coefficient) or by omission upstream.
                        attr_lines.extend([
                            f"{attr_uri} a dici_onto:{attr_name} ;",
                            f"\ta dici_onto:CurveAttribute ;",
                        ])
                        if qudt_unit:
                            attr_lines.append(f"\tdici_onto:xUnit {prefixed_or_iri('unit', _UNIT_NS, qudt_unit)} ;")
                            attr_lines.append(f'\tdici_onto:xUnitLabel "{_lit(qudt_unit)}"^^xsd:string ;')
                        if qudt_unit_y:
                            attr_lines.append(f"\tdici_onto:yUnit {prefixed_or_iri('unit', _UNIT_NS, qudt_unit_y)} ;")
                            attr_lines.append(f'\tdici_onto:yUnitLabel "{_lit(qudt_unit_y)}"^^xsd:string ;')

                        # The literal is JSON ([[x, y], ...], comma-separated) so
                        # readers can json.loads it; one point per line for humans.
                        points = process_curve_data(
                            value, f"{sheet_name}.{row_id}.{attr_name}")
                        attr_lines.append(
                            '\tdici_onto:hasDataPoints """' + curve_points_literal(points) + '"""')

                        # Add datasource if present
                        if datasource_value and is_nonempty(datasource_value):
                            ds_lines = get_datasource_lines(datasource_value, ref_uri_map)
                            attr_lines.append(' ;\n\t' + ' ;\n\t'.join(ds_lines) + ' .')
                        else:
                            attr_lines[-1] += ' .'

                    elif kind in (AttributeKind.SIMPLE_COST, AttributeKind.UNIT_BASED_COST):
                        # Handle cost attributes.
                        # SimpleCost has no physical unit (currency only), so no unit label.
                        # UnitBasedCost carries a QUDT unit IRI; a hasUnitLabel string is added
                        # alongside it for backwards-compatible string access.
                        attr_lines.append(f"{attr_uri} a dici_onto:{attr_name} ;")
                        attr_lines.append(f"\ta {kind_term(kind)} ;")

                        try:
                            numeric_val = float(value)
                            if not math.isnan(numeric_val):
                                attr_lines.append(f'\tqudt:value {measured_literal(value)} ;')
                            else:
                                attr_lines.append(f'\tqudt:value "{_lit(value)}"^^xsd:string ;')
                        except:
                            attr_lines.append(f'\tqudt:value "{_lit(value)}"^^xsd:string ;')

                        if kind is AttributeKind.UNIT_BASED_COST and qudt_unit:
                            # Preserve existing qudt:unit IRI
                            attr_lines.append(f"\tqudt:unit <http://qudt.org/vocab/unit/{escape_iri(qudt_unit)}> ;")
                            # Add string label for backwards-compatible string-based access
                            attr_lines.append(f'\tdici_onto:hasUnitLabel "{_lit(qudt_unit)}"^^xsd:string ;')

                        # Add datasource if present
                        if datasource_value and is_nonempty(datasource_value):
                            for ds_line in get_datasource_lines(datasource_value, ref_uri_map):
                                attr_lines.append(f"\t{ds_line} ;")

                        if currency:
                            attr_lines.append(f"\tdici_onto:currency {prefixed_or_iri('cur', _CURRENCY_NS, currency)} .")
                        else:
                            attr_lines[-1] = attr_lines[-1].rstrip(" ;") + " ."

                    else:
                        # Physical, Geospatial, and any other attr types with a unit dimension.
                        # qudt:unit <IRI> is preserved unchanged for backwards compatibility.
                        # dici_onto:hasUnitLabel is added alongside it so applications can
                        # access the unit as a plain string (e.g. SPARQL query without QUDT vocab).
                        attr_lines.append(f"{attr_uri} a dici_onto:{attr_name} ;")

                        # Add the kind's core class when the header names one
                        if kind is not None:
                            attr_lines.append(f"\ta {kind_term(kind)} ;")

                        if qudt_unit:
                            # Preserve the existing IRI-based unit triple
                            attr_lines.append(f"\tqudt:unit <http://qudt.org/vocab/unit/{escape_iri(qudt_unit)}> ;")
                            # Add human-readable string label alongside the IRI
                            attr_lines.append(f'\tdici_onto:hasUnitLabel "{_lit(qudt_unit)}"^^xsd:string ;')

                        # Add datasource if present
                        if datasource_value and is_nonempty(datasource_value):
                            for ds_line in get_datasource_lines(datasource_value, ref_uri_map):
                                attr_lines.append(f"\t{ds_line} ;")

                        try:
                            numeric_val = float(value)
                            if not math.isnan(numeric_val):
                                attr_lines.append(f'\tqudt:value {measured_literal(value)} ;')
                            else:
                                attr_lines.append(f'\tqudt:value "{_lit(value)}"^^xsd:string ;')
                        except:
                            attr_lines.append(f'\tqudt:value "{_lit(value)}"^^xsd:string ;')

                        attr_lines[-1] = attr_lines[-1].rstrip(" ;") + " ."

                    attribute_value_declarations.extend(attr_lines)
                    attribute_value_declarations.append("")

            # Create the instance block
            if annotation_lines:
                instance_lines.extend(annotation_lines)
            if class_object_lines:
                instance_lines.extend(class_object_lines)
            if identifier_uris:
                instance_lines.extend(identifier_uris)
            if attr_uri_list:
                instance_lines.append("\tdici_onto:hasAttribute " + ",\n\t".join(attr_uri_list))
            instance_declarations.append(" ;\n".join(instance_lines) + " .")
            if not labelled:
                instance_labels.add((URIRef(instance_uri.strip("<>")), RDFS.label,
                                     Literal(str(row_id).strip())))

            if specific_attr_uri_list:
                specific_str = f"\n{instance_uri} " + ";\n\t".join(specific_attr_uri_list) + "."
                instance_declarations.append(specific_str)

            instance_declarations.append("")

    # Combine everything in the correct order: prefixes, references, instance declarations, attribute values
    ttl_lines.extend(reference_declarations)
    ttl_lines.extend(instance_declarations)
    if len(instance_labels):
        ttl_lines.append(instance_labels.serialize(format="nt"))
    ttl_lines.extend(attribute_value_declarations)
    ttl_lines.extend(identifier_declarations)

    # Write TTL file
    with open(output_ttl_path, "w", encoding="utf-8") as f:
        f.write("\n".join(ttl_lines))

    # Say what was dropped. A skipped link is a real loss of information — quieter
    # than an invented instance, but it must not be silent: it is printed AND
    # returned, one note per column, so the caller can show it to the user.
    warnings_out = []
    by_column = defaultdict(list)
    for column, row_id, value in unresolved_links:
        by_column[column].append((row_id, value))
    for column, cells in by_column.items():
        named = sorted({v for _, v in cells})
        shown = ", ".join(f"'{v}'" for v in named[:5]) + (", …" if len(named) > 5 else "")
        warnings_out.append(
            f"{column}: {len(cells)} link(s) not written, because no row of this workbook "
            f"is the record they name ({shown}). A link names a record as Sheet/id; give "
            f"each target a row of its own, or the column a LinkedClassObjectType.")
    for note in warnings_out:
        print(f"Warning: {note}")

    # Validate with rdflib. A file that does not parse is skipped wholesale by
    # everything that loads it (provisioning, convert), so say so plainly.
    g = rdflib.Graph()
    try:
        g.parse(output_ttl_path, format="turtle")
        print(f"TTL file successfully created and validated: {output_ttl_path}")
        print(f"URI mode used: {uri_mode}")
    except Exception as e:
        print(f"ERROR: the generated TTL does not parse and will be skipped by "
              f"everything that loads it ({output_ttl_path}): {e}")
    return warnings_out


