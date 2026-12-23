def execute(operation, *, idempotent: bool, retries: int = 2):
    for attempt in range(retries + 1):
        try:
            return operation()
        except TimeoutError:
            if not idempotent or attempt >= retries:
                raise
