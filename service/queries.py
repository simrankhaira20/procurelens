"""The SQL-backed implementations behind every tool in service/tools.py.
Every number here comes from a plain SQL query -- never from an LLM. This
is the one place that rule is enforced: Day 6's assistant loop and the
MCP server (Day 8, optional) both call into these same functions, so a
metric is defined once and can't silently diverge between surfaces.

Dataset scope: every aggregate/ranking function below returns a
`dataset_scope` field. The ingested data is a bounded sample (3 NAICS
codes x 5 agencies x FY2023-2025 filter, top ~100 awards by value per
agency), not a comprehensive view of federal procurement -- see README
"Discovered scope caveat". This is attached to the TOOL RESULT, not only
documented in the README, specifically so the AI assistant (Day 6) sees
it every time it calls one of these tools and can't present a ranking or
concentration figure as if it covered the whole federal market.
"""

from typing import Optional

from pipeline.retrieval import search_chunks

DATASET_SCOPE_NOTE = (
    "Based on a bounded ingested sample (NAICS 541512/541330/541611, 5 agencies, "
    "FY2023-2025 filter, up to ~100 awards by value per agency) -- not a comprehensive "
    "federal procurement database. Rankings and concentration metrics reflect only this "
    "sample, not the full federal market."
)

AWARD_DATE_CAVEAT = (
    "award_date here is the contract's original signing date. USAspending's fiscal-year "
    "filter at ingestion time matched on award ACTIVITY (including later modifications), "
    "not only original signing -- some ingested contracts have an award_date well outside "
    "FY2023-2025 as a result. This filter uses award_date as-is; it does not attempt to "
    "reinterpret it as a modification/activity date."
)

# Consolidated Days 6-9 quality pass, item 1: the stored USAspending payload
# has no modification/action-date field to group by instead -- confirmed by
# inspecting a real stored raw_records.payload (and its nested
# latest_transaction_contract_data), which carries date_signed but no
# action_date, modification_number, or last_modified_date. award_date IS
# date_signed (see pipeline/transform.py), so grouping by fiscal_year here
# is grouping by ORIGINAL SIGNING DATE, not recent procurement activity --
# despite agency_naics_year_activity's own name. This caveat (and
# CHART_TITLE below, which the dashboard renders verbatim rather than
# hardcoding its own title) is the honest correction for that: no activity
# date is manufactured or inferred.
ORIGINAL_AWARD_DATE_CHART_TITLE = "Original Award-Date Distribution in the Ingested Sample"
ORIGINAL_AWARD_DATE_CAVEAT = (
    "This groups contracts by their ORIGINAL award_date (date_signed) -- the only date "
    "available in the ingested USAspending payload; there is no modification/activity date "
    "in the stored data to group by instead. It is the distribution of original signing "
    "dates within this bounded sample, NOT a measure of actual procurement activity during "
    "FY2023-2025: USAspending's ingestion-time filter matched on award activity (including "
    "later modifications), so a contract originally signed well before FY2023 can still "
    "appear here if it was modified during that window."
)


def get_supplier_profile(conn, supplier_name: str) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT supplier_id, canonical_name, uei FROM suppliers "
            "WHERE canonical_name ILIKE %s ORDER BY canonical_name LIMIT 10",
            (f"%{supplier_name}%",),
        )
        matches = cur.fetchall()

    if not matches:
        return {"found": False, "message": f"No supplier found matching '{supplier_name}'."}
    if len(matches) > 1:
        return {
            "found": False,
            "message": f"Multiple suppliers match '{supplier_name}' -- be more specific.",
            "candidates": [{"canonical_name": m[1], "uei": m[2]} for m in matches],
        }

    supplier_id, canonical_name, uei = matches[0]

    with conn.cursor() as cur:
        cur.execute(
            "SELECT award_count, distinct_agencies, total_potential_value, total_obligated_value "
            "FROM supplier_spend_summary WHERE supplier_id = %s",
            (supplier_id,),
        )
        spend_row = cur.fetchone()
    with conn.cursor() as cur:
        cur.execute("SELECT cik FROM supplier_external_links WHERE supplier_id = %s", (supplier_id,))
        ciks = [r[0] for r in cur.fetchall()]

    award_count, distinct_agencies, potential, obligated = spend_row or (0, 0, 0, 0)
    return {
        "found": True,
        "supplier_id": str(supplier_id),
        "canonical_name": canonical_name,
        "uei": uei,
        "cik_links": ciks,
        "award_count": award_count,
        "distinct_agencies": distinct_agencies,
        # Kept as two separate measures on purpose: potential_value is the
        # contract ceiling, obligated_value is what's actually committed --
        # neither is revenue or cash received. See README "Metric definitions".
        "total_potential_value": float(potential),
        "total_obligated_value": float(obligated),
        "dataset_scope": DATASET_SCOPE_NOTE,
    }


def get_contract_spend(
    conn, naics_code: Optional[str] = None, agency_name: Optional[str] = None, fiscal_year: Optional[int] = None
) -> dict:
    conditions = []
    params = []
    if naics_code:
        conditions.append("c.naics_code = %s")
        params.append(naics_code)
    if agency_name:
        conditions.append("a.name ILIKE %s")
        params.append(f"%{agency_name}%")
    if fiscal_year:
        # Same federal fiscal-year math as db/schema.sql's agency_naics_year_activity view.
        conditions.append(
            "(CASE WHEN extract(MONTH FROM c.award_date) >= 10 THEN extract(YEAR FROM c.award_date) + 1 "
            "ELSE extract(YEAR FROM c.award_date) END) = %s"
        )
        params.append(fiscal_year)

    where_sql = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    sql = f"""
        SELECT count(c.contract_id), coalesce(sum(c.potential_value), 0), coalesce(sum(c.obligated_value), 0)
        FROM contracts c
        JOIN agencies a ON a.agency_id = c.agency_id
        {where_sql}
    """
    with conn.cursor() as cur:
        cur.execute(sql, params)
        award_count, potential, obligated = cur.fetchone()

    result = {
        "filters": {"naics_code": naics_code, "agency_name": agency_name, "fiscal_year": fiscal_year},
        "award_count": award_count,
        "total_potential_value": float(potential),
        "total_obligated_value": float(obligated),
        "dataset_scope": DATASET_SCOPE_NOTE,
    }
    if fiscal_year is not None:
        result["date_semantics_caveat"] = AWARD_DATE_CAVEAT
    return result


def get_top_suppliers(
    conn, naics_code: Optional[str] = None, agency_name: Optional[str] = None, top_n: int = 5
) -> dict:
    conditions = []
    params = []
    if naics_code:
        conditions.append("c.naics_code = %s")
        params.append(naics_code)
    if agency_name:
        conditions.append("a.name ILIKE %s")
        params.append(f"%{agency_name}%")
    where_sql = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    sql = f"""
        SELECT s.canonical_name, s.uei, sum(c.obligated_value) AS total_obligated, count(*) AS award_count
        FROM contracts c
        JOIN suppliers s ON s.supplier_id = c.supplier_id
        JOIN agencies a ON a.agency_id = c.agency_id
        {where_sql}
        GROUP BY s.supplier_id, s.canonical_name, s.uei
        ORDER BY total_obligated DESC
        LIMIT %s
    """
    params.append(top_n)
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()

    return {
        "filters": {"naics_code": naics_code, "agency_name": agency_name},
        "suppliers": [
            {"canonical_name": r[0], "uei": r[1], "total_obligated_value": float(r[2]), "award_count": r[3]}
            for r in rows
        ],
        "dataset_scope": DATASET_SCOPE_NOTE,
        "ranking_caveat": (
            "This ranks suppliers within the bounded ingested sample only -- it is not a "
            "comprehensive ranking of federal contractors."
        ),
    }


def get_supplier_concentration(conn, naics_code: str) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT total_obligated_value, supplier_count, hhi FROM naics_concentration WHERE naics_code = %s",
            (naics_code,),
        )
        row = cur.fetchone()

    if row is None:
        return {
            "naics_code": naics_code,
            "found": False,
            "message": (
                "No concentration data for this NAICS code -- either no contracts exist for it, "
                "or every supplier's net obligated value nets to zero or negative (see README "
                "'Concentration (HHI) methodology')."
            ),
            "dataset_scope": DATASET_SCOPE_NOTE,
        }

    total, supplier_count, hhi = row
    hhi = float(hhi)
    band = "highly concentrated" if hhi > 2500 else "moderately concentrated" if hhi > 1500 else "unconcentrated"
    return {
        "naics_code": naics_code,
        "found": True,
        "total_obligated_value": float(total),
        "supplier_count": supplier_count,
        "hhi": hhi,
        "concentration_band": band,
        "dataset_scope": DATASET_SCOPE_NOTE,
        "concentration_caveat": (
            "HHI is computed over the bounded ingested sample for this NAICS code, not the "
            "entire federal market for it -- a small sample size can itself produce an "
            "artificially high HHI even in a genuinely competitive market."
        ),
    }


def search_supplier_documents(
    conn, query: str, supplier_name: Optional[str] = None, top_k: int = 5
) -> dict:
    supplier_id = None
    if supplier_name:
        profile = get_supplier_profile(conn, supplier_name)
        if not profile.get("found"):
            return {"found": False, "message": profile.get("message", f"Supplier '{supplier_name}' not found.")}
        supplier_id = profile["supplier_id"]

    results = search_chunks(conn, query, supplier_id=supplier_id, top_k=top_k)
    return {
        "query": query,
        "results": [
            {
                "chunk_id": str(r["chunk_id"]),
                "document_id": str(r["document_id"]),
                "cik": r["cik"],
                "source_url": r["source_url"],
                "section_label": r["section_label"],
                "chunk_text": r["chunk_text"],
                "similarity": round(float(r["similarity"]), 4),
            }
            for r in results
        ],
    }


def get_extracted_facts_for_document(conn, document_id) -> list:
    """Read helper for Day 6+: every extracted fact for a document, joined
    with its source chunk's section_label and chunk_text so the dashboard
    can display the evidence alongside the fact without a second lookup.
    Not registered as an LLM-callable tool (no new tool was requested) --
    this is forward-looking plumbing for the dashboard, same spirit as
    pipeline/document_queries.py's documents_for_supplier.

    LIMITATION, always true of this data: each fact is grounded in ONE
    selected excerpt (pipeline.fact_extraction.pick_source_chunk), not a
    full-document analysis -- see that module's docstring. A returned
    fact_class='extracted_fact' means the model found that risk factor
    named in the excerpt; it is not independently verified by anything
    other than the model having read that one excerpt.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT ef.fact_id, ef.fact_class, ef.fact_type, ef.fact_value, ef.validation_status,
                   ef.chunk_id, dc.section_label, dc.chunk_text, d.source_url
            FROM extracted_facts ef
            JOIN document_chunks dc ON dc.chunk_id = ef.chunk_id
            JOIN documents d ON d.document_id = ef.document_id
            WHERE ef.document_id = %s
            ORDER BY ef.fact_type, ef.fact_id
            """,
            (document_id,),
        )
        columns = [desc[0] for desc in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]


def get_dataset_summary(conn) -> dict:
    """Top-line counts for the Executive Overview page. Not an LLM tool --
    plain dashboard plumbing, same spirit as the other read helpers above."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                (SELECT count(*) FROM suppliers),
                (SELECT count(*) FROM agencies),
                (SELECT count(*) FROM contracts),
                (SELECT count(*) FROM documents)
            """
        )
        supplier_count, agency_count, contract_count, document_count = cur.fetchone()
    return {
        "supplier_count": supplier_count,
        "agency_count": agency_count,
        "contract_count": contract_count,
        "document_count": document_count,
        "dataset_scope": DATASET_SCOPE_NOTE,
    }


def get_supplier_contracts(conn, supplier_id) -> list:
    """Every contract for one supplier, for the Supplier Intelligence
    page's contract-history table. potential_value/obligated_value stay
    separate columns here too -- same rule as everywhere else in this file."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT c.source_award_id, a.name AS agency_name, c.naics_code,
                   c.potential_value, c.obligated_value, c.award_date, c.description
            FROM contracts c
            JOIN agencies a ON a.agency_id = c.agency_id
            WHERE c.supplier_id = %s
            ORDER BY c.obligated_value DESC NULLS LAST
            """,
            (supplier_id,),
        )
        columns = [desc[0] for desc in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]


def get_fiscal_year_activity(
    conn, naics_code: Optional[str] = None, agency_name: Optional[str] = None, min_fiscal_year: Optional[int] = None
) -> dict:
    """Original-award-date distribution by fiscal year, for the Executive
    Overview chart. Reads agency_naics_year_activity -- fiscal_year there
    is the US federal fiscal year, not calendar year (see db/schema.sql).

    NOT an activity trend despite the view's name: fiscal_year here is
    derived from award_date (date_signed), the only date in the ingested
    payload -- see ORIGINAL_AWARD_DATE_CAVEAT above for why no activity
    date is substituted. The returned chart_title/caveat fields are the
    single source of truth for how the dashboard labels this chart; it
    must never carry its own hardcoded "activity" title.

    min_fiscal_year matters because of the discovered scope caveat: 403 of
    500 ingested contracts have an award_date (and therefore a fiscal_year
    here) well before FY2023, since USAspending's ingestion-time filter
    matched on award *activity*, not original signing date. Without a
    floor, a naive chart would show decades of scatter instead of a clean
    FY2023-2025 comparison -- see README "Discovered scope caveat"."""
    conditions = []
    params = []
    if naics_code:
        conditions.append("naics_code = %s")
        params.append(naics_code)
    if agency_name:
        conditions.append("agency_name ILIKE %s")
        params.append(f"%{agency_name}%")
    if min_fiscal_year:
        conditions.append("fiscal_year >= %s")
        params.append(min_fiscal_year)
    where_sql = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    sql = f"""
        SELECT fiscal_year, sum(award_count) AS award_count, sum(total_obligated_value) AS total_obligated_value
        FROM agency_naics_year_activity
        {where_sql}
        GROUP BY fiscal_year
        ORDER BY fiscal_year
    """
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()

    return {
        "filters": {"naics_code": naics_code, "agency_name": agency_name, "min_fiscal_year": min_fiscal_year},
        "rows": [
            {"fiscal_year": r[0], "award_count": r[1], "total_obligated_value": float(r[2])} for r in rows
        ],
        "chart_title": ORIGINAL_AWARD_DATE_CHART_TITLE,
        "dataset_scope": DATASET_SCOPE_NOTE,
        "date_semantics_caveat": ORIGINAL_AWARD_DATE_CAVEAT,
    }


def list_documents(conn) -> list:
    """Every ingested document plus the supplier name(s) linked via its CIK,
    for the Document Intelligence page's document picker. A document can
    show more than one supplier name when its CIK is shared (see
    db/schema.sql's documents.supplier_id comment, e.g. General Dynamics
    Information Technology and Electric Boat Corporation)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT d.document_id, d.document_type, d.cik, d.source_url, d.retrieved_at,
                   coalesce(
                       string_agg(DISTINCT s.canonical_name, ', ' ORDER BY s.canonical_name),
                       '(no linked supplier)'
                   ) AS supplier_names
            FROM documents d
            LEFT JOIN supplier_external_links sel ON sel.cik = d.cik
            LEFT JOIN suppliers s ON s.supplier_id = sel.supplier_id
            GROUP BY d.document_id, d.document_type, d.cik, d.source_url, d.retrieved_at
            ORDER BY d.retrieved_at DESC
            """
        )
        columns = [desc[0] for desc in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]
