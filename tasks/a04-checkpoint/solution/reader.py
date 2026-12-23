import json


def decode_key(value):
    if value.startswith("["):
        return tuple(json.loads(value))
    task_id, profile, trial = value.split("|")
    return task_id, profile, int(trial)
