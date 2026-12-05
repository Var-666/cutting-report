from hashlib import sha256
from pathlib import PurePosixPath


def file_suffix(name: str | None) -> str:
    suffix = PurePosixPath((name or "").replace("\\", "/").rstrip()).suffix
    return suffix if suffix != "." else ""


def fit_file_name(name: str, byte_limit: int) -> str:
    encoded = name.encode("utf-8")
    if len(encoded) <= byte_limit:
        return name
    suffix = file_suffix(name)
    stem_budget = byte_limit - len(suffix.encode("utf-8"))
    if stem_budget < 1:
        raise ValueError("文件扩展名过长，无法保留完整扩展名")
    digest = sha256(encoded).hexdigest()[:10]
    if stem_budget <= len(digest) + 1:
        return digest[:stem_budget] + suffix
    prefix = encoded[:stem_budget - len(digest) - 1].decode("utf-8", errors="ignore").rstrip(" .")
    return f"{prefix}_{digest}{suffix}"
