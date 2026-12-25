from importlib.resources import files


def _load_queries() -> dict[str, str]:
    queries: dict[str, str] = {}
    name: str | None = None
    lines: list[str] = []

    for line in files(__package__).joinpath("queries.sql").read_text(encoding="utf-8").splitlines():
        if line.startswith("-- name: "):
            if name is not None:
                queries[name] = "\n".join(lines).strip()
            name = line.removeprefix("-- name: ").strip()
            if not name or name in queries:
                raise ValueError(f"Invalid or duplicate SQL query name: {name!r}")
            lines = []
        elif name is not None:
            lines.append(line)
        elif line.strip():
            raise ValueError("SQL queries must start with a name")

    if name is not None:
        queries[name] = "\n".join(lines).strip()
    if not queries or any(not query for query in queries.values()):
        raise ValueError("Empty SQL query file or query")
    return queries


SCHEMA = files(__package__).joinpath("schema.sql").read_text(encoding="utf-8")
QUERIES = _load_queries()
