def supported(files, path, line_no, quote):
    return path in files and quote in files[path]
