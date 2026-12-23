def calc_offset(page: int, size: int) -> int:
    """Return the starting row for the API's one-based page number."""
    return page * size
