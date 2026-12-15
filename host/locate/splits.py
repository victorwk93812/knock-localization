"""Train/test splits (proposal section 7.2, and the sets of 7.1).

Every function returns a list of folds; a fold is (train rows, test rows),
two integer arrays without a common row. Seeds are fixed by the caller, so a
split is the same on every run.

    random_folds        by knock: every position is seen in training
    point_folds         leave-points-out: whole knock points held out
    person_folds        leave-one-person-out
    set_folds           train on the main set, test on each other set
"""

from __future__ import annotations

import numpy as np

Fold = tuple[np.ndarray, np.ndarray]


def random_folds(rows: np.ndarray, n_folds: int = 5, seed: int = 0) -> list[Fold]:
    """`n_folds` folds over the knocks in `rows`, shuffled; every knock is
    tested once. Empty if there are fewer knocks than folds."""
    rows = np.asarray(rows, dtype=int)
    if n_folds < 2 or len(rows) < n_folds:
        return []
    order = np.random.default_rng(seed).permutation(rows)
    parts = np.array_split(order, n_folds)
    return [(np.sort(np.concatenate(parts[:k] + parts[k + 1 :])), np.sort(parts[k])) for k in range(n_folds)]


def group_folds(rows: np.ndarray, groups: np.ndarray, n_folds: int, seed: int = 0) -> list[Fold]:
    """Folds that keep every group whole: the groups are shuffled and dealt
    into `n_folds` parts; a group is tested in exactly one fold and is never
    in the training part of that fold. `groups` is indexed like `rows`.
    Empty if there are fewer groups than folds."""
    rows, groups = np.asarray(rows, dtype=int), np.asarray(groups)
    names = np.unique(groups)
    if n_folds < 2 or len(names) < n_folds:
        return []
    names = names[np.random.default_rng(seed).permutation(len(names))]
    folds = []
    for part in np.array_split(names, n_folds):
        test = np.isin(groups, part)
        folds.append((rows[~test], rows[test]))
    return folds


def point_folds(rows: np.ndarray, point: np.ndarray, n_folds: int = 5, seed: int = 0) -> list[Fold]:
    """Leave-points-out: `point[rows]` are the groups."""
    rows = np.asarray(rows, dtype=int)
    return group_folds(rows, np.asarray(point)[rows], n_folds, seed)


def person_folds(rows: np.ndarray, person: np.ndarray) -> list[tuple[str, Fold]]:
    """Leave-one-person-out: one named fold per person. Empty with fewer
    than two people."""
    rows = np.asarray(rows, dtype=int)
    who = np.asarray(person)[rows]
    names = sorted(set(who.tolist()))
    if len(names) < 2:
        return []
    return [(name, (rows[who != name], rows[who == name])) for name in names]


def set_folds(sets: np.ndarray, main: str) -> list[tuple[str, Fold]]:
    """Train on every knock of the set `main`, test on each other set: one
    named fold per other set. Empty if there is no main set or no other."""
    sets = np.asarray(sets)
    train = np.flatnonzero(sets == main)
    if len(train) == 0:
        return []
    return [(name, (train, np.flatnonzero(sets == name))) for name in sorted(set(sets.tolist())) if name != main]
