def supported(files, path, line_no, quote):
    lines = files.get(path, "").splitlines()
    return 1 <= line_no <= len(lines) and lines[line_no - 1] == quote
