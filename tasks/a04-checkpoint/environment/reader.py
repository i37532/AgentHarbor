import json


def decode_key(value):
    task_id, profile, trial = value.split("|")
    return task_id, profile, trial
