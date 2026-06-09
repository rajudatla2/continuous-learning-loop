from __future__ import annotations

import re


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    normalized = pattern.replace("\\", "/")
    parts: list[str] = ["^"]
    i = 0
    while i < len(normalized):
        if normalized[i : i + 2] == "**":
            i += 2
            if i >= len(normalized):
                # trailing ** matches everything below (e.g. "api-service/**")
                parts.append(".*")
            else:
                parts.append("(?:.*/)?")
                if normalized[i] == "/":
                    i += 1
        elif normalized[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif normalized[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            j = i
            while j < len(normalized) and normalized[j] not in "*?":
                j += 1
            parts.append(re.escape(normalized[i:j]))
            i = j
    parts.append("$")
    return re.compile("".join(parts))


def path_matches_glob(path: str, pattern: str) -> bool:
    return bool(glob_to_regex(pattern).match(path.replace("\\", "/")))