"""The SQL-backed implementations behind every tool in service/tools.py.
Every number here comes from a plain SQL query -- never from an LLM. This
is the one place that rule is enforced: Day 6's assistant loop and the
MCP server (Day 8, optional) both call into these same functions, so a
metric is defined once and can't silently diverge between surfaces.
"""

from typing import Optional

from pipeline.retrieval import search_chunks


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
        "total_potential_value": float(potential),
        "total_obligated_value": float(obligated),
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

    return {
        "filters": {"naics_code": naics_code, "agency_name": agency_name, "fiscal_year": fiscal_year},
        "award_count": award_count,
        "total_potential_value": float(potential),
        "total_obligated_value": float(obligated),
    }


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
