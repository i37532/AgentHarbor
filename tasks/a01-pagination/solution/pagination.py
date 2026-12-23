def calc_offset(page: int, size: int) -> int:
    """Return the starting row for the API's one-based page number."""
    return max(0, page - 1) * size
