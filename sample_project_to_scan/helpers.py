def find_item(items, item_id):
    """Return the first matching item, or None when it is not present."""
    for item in items:
        if item.get("id") == item_id:
            return item
    return None


def format_name(first, last):
    return (first.strip() + " " + last.strip()).title()

