def compact(turns, budget):
    start = len(turns)
    for group in reversed(turns):
        if len(group) > budget:
            break
        start -= 1
        budget -= len(group)
    return turns[start:]
