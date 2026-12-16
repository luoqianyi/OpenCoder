"""调用明细正文存储编解码：长文本压缩存储，兼容历史明文。"""
import base64
import zlib

_PREFIX = "z:"


def pack_text(text: str) -> str:
    """压缩后更小才落库，否则保持明文（历史数据无需迁移）。"""
    if not text:
        return text or ""
    try:
        packed = _PREFIX + base64.b64encode(
            zlib.compress(text.encode("utf-8"), 6)).decode("ascii")
    except (UnicodeEncodeError, zlib.error, ValueError):
        return text
    return packed if len(packed) < len(text) else text


def unpack_text(stored: str) -> str:
    """识别 z: 前缀解压；历史明文或损坏数据原样返回。"""
    if not stored or not stored.startswith(_PREFIX):
        return stored or ""
    try:
        return zlib.decompress(base64.b64decode(stored[len(_PREFIX):])).decode("utf-8")
    except (ValueError, zlib.error, UnicodeDecodeError):
        return stored
