import json


def encode_key(task_id, profile, trial):
    return f"{task_id}|{profile}|{trial}"
