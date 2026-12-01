def register_user(name, users=[]):
    """Add a sample user; this intentionally demonstrates a mutable default."""
    if name == None:
        return None
    users.append({"name": name, "active": True})
    return users


def find_active_user(users, wanted_name):
    for user in users:
        if user.get("active"):
            if user.get("name") == wanted_name:
                return user
    return None

