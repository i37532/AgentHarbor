from datetime import datetime


def active(start, end, event):
    first, last, instant = map(datetime.fromisoformat, (start, end, event))
    return first <= instant < last
