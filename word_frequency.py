from collections import Counter
from dataclasses import dataclass, field
from itertools import groupby
from unicodedata import category, normalize

import pandas as pd


WORD_FREQUENCY = "단어빈도"


def tokens(value):
    if not isinstance(value, str):
        return
    text = normalize("NFKC", value).lower()
    for is_word, chars in groupby(text, lambda char: category(char)[0] in "LMN"):
        if is_word:
            word = "".join(chars)
            if any(category(char)[0] == "L" for char in word):
                yield word


def count_words(series):
    return Counter(word for value in series for word in tokens(value))


@dataclass
class WordGroup:
    word: str
    enabled: bool
    count: int = 0
    originals: list[str] = field(default_factory=list)


def word_groups(counts, rules):
    groups = {}
    for original, count in counts.items():
        word, enabled = rules.get(original, (original, True))
        key = (word, enabled)
        if key not in groups:
            groups[key] = WordGroup(word, enabled)
        group = groups[key]
        group.count += count
        group.originals.append(original)
    return sorted(groups.values(), key=lambda group: (not group.enabled, -group.count, group.word))


def apply_word_edits(groups, edits, rules):
    updated = rules.copy()
    for group, (replacement, enabled) in zip(groups, edits, strict=True):
        replacement = normalize("NFKC", replacement.strip()).lower()
        if enabled and replacement and list(tokens(replacement)) != [replacement]:
            raise ValueError(f"‘{group.word}’의 치환에는 단어 하나만 입력해 주세요.")
        word = replacement if enabled and replacement else group.word
        for original in group.originals:
            if (word, enabled) == (original, True):
                updated.pop(original, None)
            else:
                updated[original] = (word, enabled)
    return updated


def word_table(counts, rules):
    records = [(group.word, group.count) for group in word_groups(counts, rules) if group.enabled]
    return pd.DataFrame(records, columns=["단어", "빈도"])
