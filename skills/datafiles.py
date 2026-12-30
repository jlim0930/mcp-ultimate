"""DuckDB SQL over the data files (CSV/Parquet/JSON) in the sandbox workspace.

One tool:
- sql_on_files  run DuckDB SQL against workspace data files; empty SQL lists
                the workspace top level.

DuckDB sniffs file types by extension and reads them in place -- no import step.
Complements db_query/db_execute (SQLite) for flat-file analysis.
"""

from skills.sandbox import WORKSPACE


def sql_on_files(sql: str = "", max_rows: int = 50) -> str:
    """Run DuckDB SQL against data files in the sandbox workspace (CSV, Parquet, JSON).

    Reference files by workspace-relative path in quotes -- DuckDB sniffs the type
    by extension: SELECT * FROM 'data/sales.csv' LIMIT 10, or glob patterns like
    'data/*.parquet'. Pass empty SQL to list the workspace top level. max_rows caps
    returned rows. Example: sql_on_files("SELECT country, sum(amount) FROM 'sales.csv' GROUP BY 1")
    """
    try:
        import duckdb
    except ImportError:
        return "error: duckdb not installed (add to requirements.txt and rebuild the image)"

    if not sql or not sql.strip():
        entries = sorted(c.name + ("" if c.is_file() else "/") for c in WORKSPACE.iterdir())
        return "workspace top level:\n" + ("\n".join(entries[:100]) or "(empty)")

    con = duckdb.connect()
    try:
        # Relative file paths (and globs like 'data/*.csv') in the SQL resolve
        # against the sandbox workspace instead of the process cwd (/app).
        con.execute(f"SET file_search_path='{WORKSPACE}'")
    except Exception:
        pass  # older duckdb: relative paths resolve against the process cwd instead
    try:
        result = con.execute(sql)
        columns = [d[0] for d in result.description]
        rows = result.fetchmany(max_rows + 1)
    except Exception as e:
        return f"error: {e}"
    finally:
        con.close()

    truncated = len(rows) > max_rows
    rows = rows[:max_rows]
    widths = [max(len(str(c)), *(len(str(r[i])) for r in rows)) if rows else len(str(c)) for i, c in enumerate(columns)]
    lines = [" | ".join(str(c).ljust(widths[i]) for i, c in enumerate(columns))]
    lines.append("-+-".join("-" * w for w in widths))
    for r in rows:
        lines.append(" | ".join(str(v).ljust(widths[i]) for i, v in enumerate(r)))
    suffix = f"\n({len(rows)} rows shown" + (f", more available (max_rows={max_rows})" if truncated else "") + ")"
    return "\n".join(lines) + suffix


def register(mcp):
    mcp.tool()(sql_on_files)