from compaction import compact


def payload(turns, limit):
    return [message for group in compact(turns, limit) for message in group]
