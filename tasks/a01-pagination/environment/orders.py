from pagination import calc_offset


def list_orders(rows, page, size):
    start = calc_offset(page, size)
    return rows[start:start+size]
