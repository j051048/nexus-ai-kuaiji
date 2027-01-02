"""Choose the effective book permissions view, never an identifier from input."""

from .database import PostgresConnection


def permissions_view(conn):
    return (
        "rr_book_permissions"
        if isinstance(conn, PostgresConnection)
        else "service_book_user_permissions"
    )
