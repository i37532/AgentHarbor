def searchable(name, *, explicit=False, session=None):
    if not name.startswith(".state/"):
        return True
    return bool(explicit and session and name.startswith(f".state/offload/{session}/"))
