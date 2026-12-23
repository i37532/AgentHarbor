from visibility import searchable


def search_text(files, needle, *, path=None, session=None):
    """files maps normalized project-relative POSIX paths to text."""
    results = []
    for name in sorted(files):
        if path is not None and name != path:
            continue
        if not searchable(name, explicit=path is not None, session=session):
            continue
        for number, line in enumerate(files[name].splitlines(), 1):
            if needle in line:
                results.append((name, number, line))
    return results
