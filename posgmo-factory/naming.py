"""Module-name helpers shared by every agent and rule.

pluralize() is the single definition of a module's plural (SP names, OPENJSON
keys, FOR JSON ROOT, modules/{plural}.py, table name). Keep every caller on it so
the generator, fixer and reviewer can't disagree.

Words ending in a sibilant (s, x, z, ch, sh) take "es": address -> addresses,
box -> boxes. Everything else keeps the historical "+s" (supplier -> suppliers),
including -y words, so names of modules already generated don't change.
"""

_ES_ENDINGS = ("s", "x", "z", "ch", "sh")


def pluralize(module: str) -> str:
    if not module:
        return ""
    if module.lower().endswith(_ES_ENDINGS):
        return f"{module}es"
    return f"{module}s"
