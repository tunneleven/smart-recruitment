"""T38 — Chia cặp có nhãn theo ID; chỉ tìm đường dẫn file chia, không đọc dữ liệu."""

import re
from collections import Counter, defaultdict, deque
from collections.abc import Iterable, Sequence
from itertools import permutations
from pathlib import Path
from random import Random
from typing import Literal

from pydantic import BaseModel, Field

Dataset = Literal["d1", "d2", "d4"]
SplitName = Literal["train", "val", "test"]
_SPLITS: tuple[SplitName, ...] = ("train", "val", "test")
_TARGET = (60, 20, 20)
_TOLERANCE = 5
_SEED_COUNT = 100
_D1_LOSS_LIMIT = 30
# Đủ 100 cặp hiệu chỉnh D03 ở val và không để test quá nhỏ (docs/DATA.md §5).
_D1_MIN_EVAL_PAIRS = 100


class SplitPair(BaseModel):
    """F8.6 — Hai ID chuẩn hóa của một cặp có nhãn."""

    jd_id: str = Field(min_length=1)
    cv_id: str = Field(min_length=1)


class SplitResult(BaseModel):
    """F8.6 — Cấu trúc JSON của file chia tập; `cv` rỗng nghĩa là CV dùng chung."""

    seed: int
    jd: dict[str, SplitName]
    cv: dict[str, SplitName]
    dropped_pairs: int

    def of(self, jd_id: str, cv_id: str) -> SplitName | None:
        """F8.6 — Tập của một cặp; None nếu cặp bị bỏ hoặc ID lạ."""
        split = self.jd.get(jd_id)
        return split if not self.cv or self.cv.get(cv_id) == split else None


def share_cvs(result: SplitResult) -> SplitResult:
    """F8.6 — D1: giữ nguyên cách chia JD, CV dùng chung nên không bỏ cặp nào."""
    return SplitResult(seed=result.seed, jd=result.jd, cv={}, dropped_pairs=0)


def latest_split_path(data_root: Path, dataset: str) -> Path:
    """F8.6 — File chia tập có số phiên bản cao nhất của một bộ dữ liệu."""
    versions: list[tuple[int, Path]] = []
    pattern = re.compile(rf"{re.escape(dataset)}_split_v([1-9][0-9]*)\.json")
    for path in (data_root / "splits").glob(f"{dataset}_split_v*.json"):
        match = pattern.fullmatch(path.name)
        if match is not None:
            versions.append((int(match.group(1)), path))
    if not versions:
        raise ValueError(f"Thiếu file split cho {dataset}")
    return max(versions)[1]


def _jd_quotas(total: int) -> list[tuple[int, ...]]:
    """Liệt kê số lượng JD hợp lệ, ưu tiên gần tỷ lệ mục tiêu nhất."""
    lower = [(total * (target - _TOLERANCE) + 99) // 100 for target in _TARGET]
    upper = [total * (target + _TOLERANCE) // 100 for target in _TARGET]
    quotas = [
        (train, val, total - train - val)
        for train in range(lower[0], upper[0] + 1)
        for val in range(lower[1], upper[1] + 1)
        if lower[2] <= total - train - val <= upper[2]
    ]
    if quotas:
        return sorted(
            quotas,
            key=lambda sizes: (
                sum(
                    (size * 100 - total * target) ** 2
                    for size, target in zip(sizes, _TARGET)
                ),
                tuple(-size for size in sizes),
            ),
        )

    # Không có số nguyên trong dải: làm tròn theo phần dư lớn nhất.
    sizes = [total * target // 100 for target in _TARGET]
    order = sorted(
        range(len(_SPLITS)), key=lambda index: -(total * _TARGET[index] % 100)
    )
    for index in order[: total - sum(sizes)]:
        sizes[index] += 1
    return [tuple(sizes)]


def _assign_jds(
    jds: Sequence[str], sizes: Sequence[int], order: Sequence[SplitName] = _SPLITS
) -> dict[str, SplitName]:
    membership: dict[str, SplitName] = {}
    offset = 0
    for split, size in zip(order, sizes, strict=True):
        membership.update((jd, split) for jd in jds[offset : offset + size])
        offset += size
    return membership


def _score(
    seed: int, jd_split: dict[str, SplitName], cv_jds: dict[str, list[str]]
) -> SplitResult:
    cv_split: dict[str, SplitName] = {}
    dropped = 0
    for cv, jds in cv_jds.items():
        counts = Counter(jd_split[jd] for jd in jds)
        # Nếu hòa, ưu tiên train, rồi val, rồi test.
        split = max(_SPLITS, key=lambda name: counts[name])
        cv_split[cv] = split
        dropped += len(jds) - counts[split]
    return SplitResult(seed=seed, jd=jd_split, cv=cv_split, dropped_pairs=dropped)


def _has_eval_pairs(result: SplitResult, cv_jds: dict[str, list[str]]) -> bool:
    """Val và test đều giữ đủ cặp; chỉ đếm ID, không dùng nhãn."""
    kept = Counter(
        result.cv[cv]
        for cv, jds in cv_jds.items()
        for jd in jds
        if result.jd[jd] == result.cv[cv]
    )
    return min(kept["val"], kept["test"]) >= _D1_MIN_EVAL_PAIRS


def _components(
    jd_cvs: dict[str, list[str]], cv_jds: dict[str, list[str]]
) -> list[list[str]]:
    """Duyệt BFS hai phía; giữ thứ tự JD để dùng khi phải cắt."""
    seen_jds: set[str] = set()
    seen_cvs: set[str] = set()
    components: list[list[str]] = []
    for start in jd_cvs:
        if start in seen_jds:
            continue
        seen_jds.add(start)
        queue = deque([start])
        component: list[str] = []
        while queue:
            jd = queue.popleft()
            component.append(jd)
            for cv in jd_cvs[jd]:
                if cv in seen_cvs:
                    continue
                seen_cvs.add(cv)
                for neighbor in cv_jds[cv]:
                    if neighbor not in seen_jds:
                        seen_jds.add(neighbor)
                        queue.append(neighbor)
        components.append(component)
    return sorted(components, key=len, reverse=True)


def _pack_components(
    components: list[list[str]], quotas: list[tuple[int, ...]]
) -> dict[str, SplitName] | None:
    """Quy hoạch động để giữ nguyên thành phần nếu tỷ lệ cho phép."""
    lower = tuple(map(min, zip(*quotas, strict=True)))
    upper = tuple(map(max, zip(*quotas, strict=True)))
    if len(components[0]) > max(upper):
        return None
    remaining = sum(map(len, components))
    # Trạng thái chỉ cần số JD train/val; mã cơ số 3 lưu cách gán các thành phần.
    states = {(0, 0): 0}
    for component in components:
        size = len(component)
        remaining -= size
        next_states: dict[tuple[int, int], int] = {}
        for (train, val), path in states.items():
            test = sum(quotas[0]) - remaining - size - train - val
            for index in range(len(_SPLITS)):
                counts = (
                    train + (index == 0) * size,
                    val + (index == 1) * size,
                    test + (index == 2) * size,
                )
                if all(
                    count <= limit for count, limit in zip(counts, upper, strict=True)
                ) and (
                    sum(
                        max(0, limit - count)
                        for count, limit in zip(counts, lower, strict=True)
                    )
                    <= remaining
                ):
                    next_states.setdefault(
                        (counts[0], counts[1]), path * len(_SPLITS) + index
                    )
        if not next_states:
            return None
        states = next_states

    path = next(iter(states.values()))
    membership: dict[str, SplitName] = {}
    for component in reversed(components):
        path, index = divmod(path, len(_SPLITS))
        membership.update((jd, _SPLITS[index]) for jd in component)
    return membership


def _split_d1(
    baseline: SplitResult,
    jd_cvs: dict[str, list[str]],
    cv_jds: dict[str, list[str]],
    quotas: list[tuple[int, ...]],
) -> SplitResult:
    components = _components(jd_cvs, cv_jds)
    intact = _pack_components(components, quotas)
    if intact is not None:
        return _score(baseline.seed, intact, cv_jds)

    # Heuristic: ghép thành phần theo kích thước giảm dần, giữ thứ tự BFS trong
    # mỗi thành phần. Thử sáu thứ tự tập với hạn ngạch gần mục tiêu nhất và
    # hạn ngạch của baseline, gán lại CV theo đa số và chọn ít cạnh bị cắt nhất
    # trong các phương án đã thử. Không bảo đảm lát cắt tối ưu toàn cục.
    # TODO(spec): Xác nhận có cần thay heuristic bằng tối ưu lát cắt chính xác không.
    jds = [jd for component in components for jd in component]
    baseline_counts = Counter(baseline.jd.values())
    baseline_sizes = tuple(baseline_counts[split] for split in _SPLITS)
    best = baseline
    for sizes in dict.fromkeys((quotas[0], baseline_sizes)):
        by_split = dict(zip(_SPLITS, sizes, strict=True))
        for order in permutations(_SPLITS):
            assignment = _assign_jds(jds, [by_split[split] for split in order], order)
            candidate = _score(baseline.seed, assignment, cv_jds)
            if candidate.dropped_pairs < best.dropped_pairs:
                best = candidate
    return best


def split_pairs(
    pairs: Iterable[SplitPair], *, dataset: Dataset, seed: int
) -> SplitResult:
    """F8.6 — Chia theo ID, bỏ qua thứ tự hàng và gộp cặp ID lặp.

    D1/D4 thử 100 seed từ seed đầu vào, ưu tiên ít cặp bị bỏ rồi seed nhỏ
    nhất. Seed đầu dùng hạn ngạch gần mục tiêu nhất; các seed sau lấy một
    hạn ngạch hợp lệ bằng RNG. Trả seed thắng của lượt thử (D1 giữ seed này
    cả khi dùng nhánh đồ thị). Dùng lại seed đầu vào để tái lập toàn bộ lượt.
    D1 ưu tiên seed giữ ít nhất 100 cặp ở cả val và test, kể cả khi bỏ hơn 30%
    cặp; chỉ khi không seed nào đạt mới dùng luật ít cặp bị bỏ và nhánh đồ thị.
    D2 chỉ gán các ID có mặt vào test, không chấm điểm hay chạy đánh giá.
    """
    if dataset not in ("d1", "d2", "d4"):
        raise ValueError(f"Dataset không hỗ trợ: {dataset!r}")

    edges = sorted({(pair.jd_id, pair.cv_id) for pair in pairs})
    jd_cvs: dict[str, list[str]] = defaultdict(list)
    cv_jds: dict[str, list[str]] = defaultdict(list)
    for jd, cv in edges:
        jd_cvs[jd].append(cv)
        cv_jds[cv].append(jd)
    if dataset == "d2" or not edges:
        return SplitResult(
            seed=seed,
            jd=dict.fromkeys(jd_cvs, "test"),
            cv=dict.fromkeys(sorted(cv_jds), "test"),
            dropped_pairs=0,
        )

    quotas = _jd_quotas(len(jd_cvs))
    best: SplitResult | None = None
    best_eval: SplitResult | None = None
    for trial_seed in range(seed, seed + _SEED_COUNT):
        rng = Random(trial_seed)
        jds = list(jd_cvs)
        rng.shuffle(jds)
        sizes = quotas[0] if trial_seed == seed else rng.choice(quotas)
        candidate = _score(trial_seed, _assign_jds(jds, sizes), cv_jds)
        if best is None or candidate.dropped_pairs < best.dropped_pairs:
            best = candidate
        if (
            dataset == "d1"
            and (best_eval is None or candidate.dropped_pairs < best_eval.dropped_pairs)
            and _has_eval_pairs(candidate, cv_jds)
        ):
            best_eval = candidate
    assert best is not None

    if best_eval is not None:
        best = best_eval
    elif dataset == "d1" and 100 * best.dropped_pairs > _D1_LOSS_LIMIT * len(edges):
        best = _split_d1(best, jd_cvs, cv_jds, quotas)
    return SplitResult(
        seed=best.seed,
        jd=dict(sorted(best.jd.items())),
        cv=dict(sorted(best.cv.items())),
        dropped_pairs=best.dropped_pairs,
    )
