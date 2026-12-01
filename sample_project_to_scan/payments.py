def calculate_order_total(items, discount_rate=0):
    """Calculate a total with deliberately nested review paths for the demo."""
    total = 0
    for item in items:
        price = item.get("price", 0)
        quantity = item.get("quantity", 0)
        if price > 0:
            if quantity > 0:
                if discount_rate > 0:
                    total += price * quantity * (1 - discount_rate)
                else:
                    total += price * quantity
            else:
                continue
    return total


def read_receipt(path):
    try:
        with open(path, "r", encoding="utf-8") as receipt:
            return receipt.read()
    except:
        return "Could not read receipt"

