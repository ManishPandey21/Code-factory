"""A 3x3x3 Rubik's cube as 20 movable cubies, turned with standard face notation.

Moves use Singmaster notation on the six faces U D F B L R: a letter alone is a
clockwise quarter turn (looking at that face), X' is anticlockwise and X2 a half turn.
"""
import re

FACES = 'UDFBLR'
SUFFIXES = ('', '2', "'")          # quarter turns 1, 2 and 3 clockwise
_TOKEN = re.compile(r"^([UDFBLR])(2|'|)$")

# Edge positions UF UR UB UL DF DR DB DL FR FL BR BL (0-11) and corner positions
# UFR URB UBL ULF DRF DFL DLB DBR (0-7, stored at 12-19). For each face: the four
# edges, then the four corners, in the cycle order a clockwise turn moves them.
_CYCLES = (
    (0, 1, 2, 3, 0, 1, 2, 3),      # U
    (4, 7, 6, 5, 4, 5, 6, 7),      # D
    (0, 9, 4, 8, 0, 3, 5, 4),      # F
    (2, 10, 6, 11, 2, 1, 7, 6),    # B
    (3, 11, 7, 9, 3, 2, 6, 5),     # L
    (1, 8, 5, 10, 1, 0, 4, 7),     # R
)
SOLVED = tuple(range(20)) + (0,) * 20


def _quarter(state, face):
    new = list(state)
    cycle = _CYCLES[face]
    for i in range(8):
        corner = i > 3
        offset = 12 if corner else 0
        target = cycle[i] + offset
        source = cycle[i - 3 if (i & 3) == 3 else i + 1] + offset
        if not corner:
            twist = 1 if face in (2, 3) else 0          # F and B flip edges
        else:
            twist = 0 if face < 2 else 2 - (i & 1)      # U and D never twist corners
        new[target] = state[source]
        new[target + 20] = (state[source + 20] + twist) % (3 if corner else 2)
    return tuple(new)


def _build_table():
    table = []
    for face in range(6):
        perms = []
        state = tuple(range(40))       # track where every slot comes from
        for _ in range(3):
            state = _quarter_perm(state, face)
            perms.append(state)
        table.extend(perms)
    return table


def _quarter_perm(src, face):
    """Like _quarter, but on slot indices so a move becomes a reusable permutation."""
    new = list(src)
    cycle = _CYCLES[face]
    for i in range(8):
        offset = 12 if i > 3 else 0
        target = cycle[i] + offset
        source = cycle[i - 3 if (i & 3) == 3 else i + 1] + offset
        new[target] = src[source]
        new[target + 20] = src[source + 20]
    return tuple(new)


def _twists():
    """Orientation added at each slot by each move (move index face*3 + turns-1)."""
    table = []
    for face in range(6):
        for turns in (1, 2, 3):
            state = SOLVED
            for _ in range(turns):
                state = _quarter(state, face)
            table.append(state[20:])
    return table


_PERMS = _build_table()
_TWISTS = _twists()


def turn(state, move):
    """Apply move index ``move`` (face*3 + quarter turns - 1) to a 40-tuple state."""
    perm, twist = _PERMS[move], _TWISTS[move]
    pieces = tuple(state[perm[i]] for i in range(20))
    orient = tuple((state[perm[i + 20]] + twist[i]) % (2 if i < 12 else 3) for i in range(20))
    return pieces + orient


def move_index(token):
    return FACES.index(token[0]) * 3 + SUFFIXES.index(token[1:])


def move_name(index):
    return FACES[index // 3] + SUFFIXES[index % 3]


def parse_moves(text):
    """Split a move sequence such as "R U R' U2" into tokens; raise ValueError on bad notation."""
    if not isinstance(text, str):
        raise ValueError('moves must be a string, got %r' % (text,))
    tokens = text.split()
    for token in tokens:
        if not _TOKEN.match(token):
            raise ValueError('not a face turn: %r (use U D F B L R with an optional \' or 2)' % token)
    return tokens


def _tokens(moves):
    if isinstance(moves, str):
        return parse_moves(moves)
    tokens = list(moves)
    for token in tokens:
        if not isinstance(token, str) or not _TOKEN.match(token):
            raise ValueError('not a face turn: %r' % (token,))
    return tokens


def invert(moves):
    """Return the token list that undoes ``moves`` (a string or a list of tokens)."""
    flip = {'': "'", "'": '', '2': '2'}
    return [t[0] + flip[t[1:]] for t in reversed(_tokens(moves))]


class Cube:
    """An immutable cube state. ``Cube()`` is solved; ``apply`` returns a new cube."""

    __slots__ = ('state',)

    def __init__(self, state=SOLVED):
        self.state = tuple(state)

    def apply(self, moves):
        state = self.state
        for token in _tokens(moves):
            state = turn(state, move_index(token))
        return Cube(state)

    def is_solved(self):
        return self.state == SOLVED

    def __eq__(self, other):
        return isinstance(other, Cube) and other.state == self.state

    def __hash__(self):
        return hash(self.state)

    def __repr__(self):
        return 'Cube(solved)' if self.is_solved() else 'Cube(%r)' % (self.state,)
