def latest(records):
    selected = {}
    for item in records:
        slot = item["slot"]
        if slot not in selected or item["version"] >= selected[slot]["version"]:
            selected[slot] = item
    return selected
