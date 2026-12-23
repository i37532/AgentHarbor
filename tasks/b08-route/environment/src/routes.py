routes = {}


def register(path, handler):
    routes[path] = handler


register("/notes", "reader_v1")
register("/events", "events_v1")
register("/notes", "reader_v2")
register("/notes/preview", "preview")
# register("/notes", "future")
