"""Development collection never executes frozen final benchmark row readers.

There is deliberately no CLI opt-in: benchmark access requires a separately
authorized evaluation workflow, not an ordinary development test invocation.
Hash-only integrity checks remain in the development suite.
"""


def pytest_collection_modifyitems(config, items):
    protected = [
        item for item in items if item.get_closest_marker("protected_benchmark")
    ]
    if protected:
        items[:] = [item for item in items if item not in protected]
        config.hook.pytest_deselected(items=protected)
