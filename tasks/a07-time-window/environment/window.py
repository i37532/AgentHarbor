from datetime import datetime


def active(start, end, event):
    return start <= event <= end
