from window import active


def count(start, end, events):
    return sum(active(start, end, value) for value in set(events))
