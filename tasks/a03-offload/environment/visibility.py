def searchable(name, *, explicit=False, session=None):
    return not name.startswith(".state/")
