"""F10.2 — Nạp prompt chỉ đọc và xác nhận phiên bản đã dùng."""

import re
from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict

_PROMPTS = Path(__file__).resolve().parents[2] / "prompts"
_ID = re.compile(r"[a-z][a-z0-9_]*")
_VERSION = re.compile(r"([a-z][a-z0-9_]*)@([1-9][0-9]*)")
_VARIABLE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
_SECTION = re.compile(r"^\[([A-Z_]+)\][ \t]*$|^## .*$", re.MULTILINE)
# Vùng trích nguyên văn: tiêu đề Markdown bên trong không kết thúc khối prompt.
_GUIDE_OPEN = re.compile(r"^<labeling_guide>[ \t]*$", re.MULTILINE)
_GUIDE = re.compile(
    r"^<labeling_guide>[ \t]*$.*?^</labeling_guide>[ \t]*$", re.MULTILINE | re.DOTALL
)


class PromptError(ValueError):
    """F10.2 — Lỗi cấu hình prompt, không chứa giá trị của biến."""


class PromptFile(BaseModel):
    """F10.2 — Tham chiếu tệp tường minh từ cấu hình tin cậy của bên gọi."""

    model_config = ConfigDict(frozen=True)
    relative_path: str

    def __init__(self, relative_path: str) -> None:
        super().__init__(relative_path=relative_path)


class PromptMessages(BaseModel):
    """F10.2 — Hai thông điệp đã điền biến."""

    system: str
    user: str


class PromptTemplate(BaseModel):
    """F10.2 — Nội dung và hash cùng một snapshot của tệp prompt."""

    model_config = ConfigDict(frozen=True)
    prompt_id: str
    prompt_version: str
    prompt_hash: str
    system: str
    user: str

    def render(self, variables: Mapping[str, str | PromptFile]) -> PromptMessages:
        """F10.2 — Điền biến một lần; không diễn giải văn bản đã chèn."""
        names = set(_VARIABLE.findall(self.system)) | set(_VARIABLE.findall(self.user))
        if missing := names.difference(variables):
            raise PromptError(f"Thiếu biến prompt: {', '.join(sorted(missing))}")
        values: dict[str, str] = {}
        for name in sorted(names):
            value = variables[name]
            if isinstance(value, PromptFile):
                values[name] = _decode(_read(value.relative_path))
            elif isinstance(value, str):
                values[name] = value
            else:
                raise PromptError(
                    f"Biến prompt không phải chuỗi hoặc PromptFile: {name}"
                )
        return PromptMessages(
            system=_VARIABLE.sub(lambda match: values[match[1]], self.system),
            user=_VARIABLE.sub(lambda match: values[match[1]], self.user),
        )


def _read(relative_path: str) -> bytes:
    relative = Path(relative_path)
    if relative.is_absolute() or not relative.parts or ".." in relative.parts:
        raise PromptError("Tham chiếu phải nằm trong thư mục prompts")
    try:
        target = (_PROMPTS / relative).resolve()
        root_is_local = _PROMPTS.resolve() == _PROMPTS
    except (OSError, RuntimeError, ValueError):
        target, root_is_local = _PROMPTS, False
    if not root_is_local or not target.is_relative_to(_PROMPTS):
        raise PromptError("Tham chiếu phải nằm trong thư mục prompts")
    try:
        return target.read_bytes()
    except (OSError, ValueError):
        pass
    raise PromptError("Không đọc được tệp trong thư mục prompts")


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeError:
        pass
    raise PromptError("Tệp trong thư mục prompts phải là UTF-8")


def _yaml(text: str) -> object:
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError:
        pass
    raise PromptError("YAML không hợp lệ trong thư mục prompts")


def _read_version(prompt_id: str, version: str) -> bytes:
    return _read(f"{prompt_id}_v{version}.md")


def _check_hash(version: str, actual: str, expected: str) -> None:
    if actual != expected:
        raise PromptError(f"Hash prompt không khớp: {version}; hãy tạo phiên bản mới")


def verify_prompt_hashes(expected: Mapping[str, str]) -> None:
    """F10.2 — So hash lưu trong run, kể cả phiên bản không còn active."""
    for key, digest in expected.items():
        match = _VERSION.fullmatch(key)
        if not match:
            raise PromptError("Khóa hash prompt phải có dạng <id>@<n>")
        raw = _read_version(match[1], match[2])
        _check_hash(key, sha256(raw).hexdigest(), digest)


def load_prompt(
    prompt_id: str,
    *,
    expected_hashes: Mapping[str, str] | None = None,
    block: str | None = None,
) -> PromptTemplate:
    """F10.2 — Nạp bản active và chỉ lấy các khối SYSTEM/USER chuẩn.

    `block="PARSE"` lấy cặp `[PARSE_SYSTEM]`/`[PARSE_USER]` thay cho cặp chuẩn.
    """
    if not _ID.fullmatch(prompt_id):
        raise PromptError("ID prompt không hợp lệ")
    active = _yaml(_decode(_read("ACTIVE.yaml")))
    version = active.get(prompt_id) if isinstance(active, dict) else None
    if type(version) is not int or version < 1:
        raise PromptError(f"Không có phiên bản active hợp lệ cho prompt: {prompt_id}")
    key = f"{prompt_id}@{version}"
    raw = _read_version(prompt_id, str(version))
    digest = sha256(raw).hexdigest()
    if expected_hashes is not None and key in expected_hashes:
        _check_hash(key, digest, expected_hashes[key])

    text = _decode(raw).replace("\r\n", "\n")
    front, separator, body = text.removeprefix("---\n").partition("\n---\n")
    metadata = _yaml(front) if text.startswith("---\n") and separator else None
    if (
        not isinstance(metadata, dict)
        or metadata.get("id") != prompt_id
        or type(metadata.get("version")) is not int
        or metadata["version"] != version
    ):
        raise PromptError(f"Front matter không khớp: {key}")

    # Tiêu đề Markdown sau khối và các khối PARSE/HYDE không thuộc lượt JSON chuẩn.
    guides = [match.span() for match in _GUIDE.finditer(body)]
    if len(guides) != len(_GUIDE_OPEN.findall(body)):
        raise PromptError(f"Khối hướng dẫn chưa đóng hoặc lồng nhau: {key}")
    # Chỉ bỏ qua tiêu đề ##; dấu vai trò [..] luôn được nhận để giữ cách ly khối.
    markers = [
        marker
        for marker in _SECTION.finditer(body)
        if marker[1] or not any(start < marker.start() < end for start, end in guides)
    ]
    prefix = f"{block}_" if block else ""
    wanted = {f"{prefix}SYSTEM": "SYSTEM", f"{prefix}USER": "USER"}
    blocks: dict[str, str] = {}
    for index, marker in enumerate(markers):
        role = wanted.get(marker[1])
        if role is not None:
            if role in blocks:
                raise PromptError(f"Khối prompt bị lặp: {key}")
            stop = markers[index + 1].start() if index + 1 < len(markers) else len(body)
            blocks[role] = body[marker.end() : stop].strip()
    if not (blocks.get("SYSTEM") and blocks.get("USER")):
        raise PromptError(f"Prompt thiếu khối SYSTEM hoặc USER: {key}")
    return PromptTemplate(
        prompt_id=prompt_id,
        prompt_version=key,
        prompt_hash=digest,
        system=blocks["SYSTEM"],
        user=blocks["USER"],
    )
