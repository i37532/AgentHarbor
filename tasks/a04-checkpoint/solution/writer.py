import json


def encode_key(task_id, profile, trial):
    return json.dumps([task_id, profile, trial], ensure_ascii=False)
