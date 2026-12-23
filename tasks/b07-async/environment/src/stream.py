# Leave refresh_catalog as an asynchronous entry point.
from catalog import refresh_catalog as load_all


async def refresh_catalog(rows, *, limit=50):
    return load_all(rows)[:limit]
