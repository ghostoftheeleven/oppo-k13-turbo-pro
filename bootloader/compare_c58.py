"""Compare published lists of partition digests. No image, network or USB access."""

import hashlib
import json
import re
import sys
from pathlib import Path

REPORTS = Path(__file__).resolve().parent / "reports"
CATALOG = "1567ddfd4ab3c930c95a30ef53be04abaaccc2a86391418986f84ee31244f4b0"
ROLLBACK = "d345b3cccb8c2075afd767813487e0a5f3f9ba31a7235f06452aae165a7299f6"


def parse(data):
    """Names are labels, never paths to read. Require canonical, unique rows."""
    table = {}
    for row in data.decode("ascii").splitlines(keepends=True):
        match = re.fullmatch(r"([0-9a-f]{64})  ([a-z0-9_]+)\.img\n", row)
        if not match or match[2] in table:
            raise ValueError("Неверная или повторная строка ведомости")
        table[match[2]] = match[1]
    if not table or list(table) != sorted(table):
        raise ValueError("Пустая или несортированная ведомость")
    return table


def read(name, expected):
    data = (REPORTS / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Контрольная сумма ведомости изменилась: " + name)
    return parse(data)


def compare(catalog, rollback):
    common = catalog.keys() & rollback.keys()
    return {
        "equal": sorted(k for k in common if catalog[k] == rollback[k]),
        "different": sorted(k for k in common if catalog[k] != rollback[k]),
        "only_catalog": sorted(catalog.keys() - rollback.keys()),
        "only_rollback": sorted(rollback.keys() - catalog.keys()),
    }


def verify():
    catalog = read("c58-catalog.sha256", CATALOG)
    rollback = read("c58-rollback.sha256", ROLLBACK)
    ref = json.loads((REPORTS / "avb.json").read_bytes())["samples"]["c58"]
    profile = json.loads((REPORTS.parents[1] / "profiles/ple110.json").read_bytes())["builds"][
        "c58"
    ]
    if not (profile["reference_wipe"] is True and profile["reference_is_downgrade"] is True):
        raise ValueError("Ожидался лабораторный профиль отката C.58")
    for key, digest in ref["sources_sha256"].items():
        if rollback.get(key) != digest:
            raise ValueError("Ведомость расходится с контрольным набором AVB")
    for key, image in profile["images"].items():
        if rollback.get(key) != image["sha256"]:
            raise ValueError("Ведомость расходится с профилем C.58")
    return compare(catalog, rollback)


if __name__ == "__main__":
    try:
        result = verify()
    except (OSError, KeyError, ValueError):
        sys.exit("Не удалось сверить ведомости C.58.")
    print("Совпали SHA-256 по имени раздела:", len(result["equal"]))
    print("Различаются:", ", ".join(result["different"]) or "нет")
    print("Только в таблице обычной C.58:", ", ".join(result["only_catalog"]) or "нет")
    print("Только в манифесте отката:", ", ".join(result["only_rollback"]) or "нет")
    print("Содержимое телефона, SOTA, подписи ZIP и допуск OPPO здесь не проверяются.")
