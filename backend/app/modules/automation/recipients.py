import re

# A single SMTP mailbox, including local relay domains. No display names or comments.
_MAILBOX = re.compile(r"[a-z0-9!#$%&'*+/=?^_`{|}~.-]+@[a-z0-9.-]+")


def mailbox(value: str) -> str:
    address = value.strip(" ").lower()
    if address.startswith("<") and address.endswith(">"):
        address = address[1:-1]
    local, _, domain = address.partition("@")
    if (not _MAILBOX.fullmatch(address) or len(address) > 320 or local.startswith(".")
            or local.endswith(".") or ".." in local
            or any(not label or label.startswith("-") or label.endswith("-") for label in domain.split("."))):
        raise ValueError("收件人地址无效")
    return address
