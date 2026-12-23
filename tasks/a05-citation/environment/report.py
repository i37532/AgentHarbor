from citation import supported


def check_all(files, claims):
    return all(supported(files, *claim) for claim in claims)
