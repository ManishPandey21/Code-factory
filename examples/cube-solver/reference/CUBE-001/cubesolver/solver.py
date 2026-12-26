"""Solve any reachable cube with Thistlethwaite's four-phase method.

Each phase moves the cube into a smaller subgroup, using only the turns that keep
it there, by a bidirectional breadth-first search on what that phase cares about.
Solutions are at most about 50 moves and take well under a few seconds in CPython.
"""
from collections import deque

from cubesolver.cube import Cube, SOLVED, move_name, turn

# Moves allowed in each phase (bit i = move index i): all; F and B only as half
# turns; then L and R too; then only half turns.
_ALLOWED = (0x3FFFF, 259263, 74943, 74898)


def _key(phase, state):
    if phase == 0:                                   # edge orientation
        return state[20:32]
    if phase == 1:                                   # corner orientation + E-slice edges
        slice_mask = 0
        for e in range(12):
            slice_mask |= (state[e] // 8) << e
        return (slice_mask,) + state[32:40]
    if phase == 2:                                   # M/S slices, corner tetrads, parity
        edges = corners = parity = 0
        for e in range(12):
            edges |= (2 if state[e] > 7 else state[e] & 1) << (2 * e)
        for c in range(8):
            corners |= ((state[c + 12] - 12) & 5) << (3 * c)
        for i in range(12, 20):
            for j in range(i + 1, 20):
                parity ^= state[i] > state[j]
        return edges, corners, parity
    return state


def _inverse(move):
    return move + 2 - 2 * (move % 3)


def _phase(phase, start):
    """Return move indices taking ``start`` to the solved key of ``phase``."""
    start_key, goal_key = _key(phase, start), _key(phase, SOLVED)
    if start_key == goal_key:
        return []
    moves = [m for m in range(18) if _ALLOWED[phase] >> m & 1]
    side = {start_key: 1, goal_key: 2}
    parent = {}
    queue = deque([start, SOLVED])
    while queue:
        state = queue.popleft()
        key = _key(phase, state)
        direction = side[key]
        for move in moves:
            nxt = turn(state, move)
            nkey = _key(phase, nxt)
            seen = side.get(nkey)
            if seen is None:
                side[nkey] = direction
                parent[nkey] = (key, move)
                queue.append(nxt)
            elif seen != direction:
                if direction == 1:
                    near, far, link = key, nkey, move
                else:
                    near, far, link = nkey, key, _inverse(move)
                path = [link]
                while near != start_key:
                    near, m = parent[near]
                    path.insert(0, m)
                while far != goal_key:
                    far, m = parent[far]
                    path.append(_inverse(m))
                return path
    raise ValueError('this cube cannot be solved: it is not a reachable state')


def _merge(moves):
    """Combine consecutive turns of the same face (R R2 -> R')."""
    out = []
    for move in moves:
        if out and out[-1] // 3 == move // 3:
            face, total = move // 3, (out[-1] % 3 + 1 + move % 3 + 1) % 4
            out.pop()
            if total:
                out.append(face * 3 + total - 1)
        else:
            out.append(move)
    return out


def solve(cube):
    """Return a list of move tokens that takes ``cube`` to solved."""
    if not isinstance(cube, Cube):
        raise TypeError('solve() needs a Cube')
    state, solution = cube.state, []
    for phase in range(4):
        path = _phase(phase, state)
        for move in path:
            state = turn(state, move)
        solution.extend(path)
    if state != SOLVED:
        raise ValueError('this cube cannot be solved: it is not a reachable state')
    return [move_name(m) for m in _merge(solution)]
