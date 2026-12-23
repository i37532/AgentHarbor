def batches(events, size):
    if size <= 0:
        raise ValueError("positive batch size required")
    pending = []
    for event in events:
        pending.append(event)
        if len(pending) == size:
            yield pending
            pending = []
    if pending:
        yield pending
