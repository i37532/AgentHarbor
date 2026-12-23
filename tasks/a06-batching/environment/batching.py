def batches(events, size):
    pending = []
    for event in events:
        pending.append(event)
        if len(pending) == size:
            yield pending
            pending.clear()
