"""Retain ambiguous members until a wire parser can determine their failure scope."""

class WireObject(dict[str, object]):
    """Keep the identity of ambiguous members; neither conflicting value wins."""

    def __init__(self, pairs: list[tuple[str, object]]) -> None:
        super().__init__()
        self.duplicates: set[str] = set()
        for key, value in pairs:
            if key in self:
                del self[key]
                self.duplicates.add(key)
            elif key not in self.duplicates:
                self[key] = value


def has_duplicate(value: object) -> bool:
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, WireObject):
            if item.duplicates:
                return True
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return False
