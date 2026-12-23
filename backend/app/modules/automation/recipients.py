from email.utils import parseaddr


def mailbox(value: str) -> str:
    # Use the SMTP envelope address for both legacy display names and delivery receipts.
    if any(char in value for char in "\r\n,;\x00"):
        raise ValueError("收件人地址无效")
    address = parseaddr(value.strip())[1].lower()
    if "@" not in address or address.startswith("@") or address.endswith("@"):
        raise ValueError("收件人地址无效")
    return address
