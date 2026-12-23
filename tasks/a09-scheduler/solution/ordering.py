def plan(dependencies):
    remaining = {task: set(deps) for task, deps in dependencies.items()}
    result = []
    while remaining:
        available = [key for key, deps in remaining.items() if not deps]
        if not available:
            raise ValueError("cycle or missing dependency")
        task = min(available)
        result.append(task)
        del remaining[task]
        for deps in remaining.values():
            deps.discard(task)
    return result
