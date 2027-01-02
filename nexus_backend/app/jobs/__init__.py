"""Durable, tenant-scoped background processing for accounting evidence."""

# Immediate work has no not-before boundary. A UTC floor keeps it eligible
# across backwards clock steps without changing recorded times or retry leases.
IMMEDIATE_AT = "1970-01-01T00:00:00.000000+00:00"
