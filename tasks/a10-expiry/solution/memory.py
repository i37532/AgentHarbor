from merge import latest


def recall(records, now):
    return {
        key: row["value"]
        for key, row in latest(records).items()
        if row["expires"] > now
    }
