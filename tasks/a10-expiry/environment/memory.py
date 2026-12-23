from merge import latest


def recall(records, now):
    live = (item for item in records if item["expires"] >= now)
    return {key: row["value"] for key, row in latest(live).items()}
