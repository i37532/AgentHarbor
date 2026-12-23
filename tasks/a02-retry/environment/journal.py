from executor import execute


def submit(append, payload):
    return execute(lambda: append(payload), idempotent=False)
