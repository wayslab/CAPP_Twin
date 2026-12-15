"""the_set.py -- which pairs and routes the campaign runs.

  ALL  every pair and route in channel/asilomar2027/channel_manifest.json (34 pairs, 124 routes). This is the default.
  RAN  the 13 pairs (50 routes) that were run 5 times for the paper, in the order they were run.

  python3 the_set.py pairs [all|ran]            -> pair names
  python3 the_set.py routes <pair> [all|ran]    -> routes of one pair
  python3 the_set.py count [all|ran]            -> number of pairs and routes
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
MANIFEST = os.path.abspath(os.path.join(HERE, *[os.pardir] * 5, "channel", "asilomar2027", "channel_manifest.json"))

RAN = [
    ("pair_17", ["r1", "r2", "r5"]),
    ("pair_31", ["r0", "r3", "r4", "r5", "r7"]),
    ("pair_14", ["r0", "r2", "r3"]),          # 10 runs per case
    ("pair_29", ["r1", "r3", "r5"]),
    ("pair_21", ["r0", "r1", "r2", "r3"]),
    ("pair_6",  ["r0", "r1", "r3"]),
    ("pair_5",  ["r0", "r1", "r2", "r3", "r4"]),
    ("pair_1",  ["r0", "r1", "r2"]),
    ("pair_25", ["r1", "r4", "r5"]),
    ("pair_28", ["r0", "r1", "r2", "r3", "r4", "r5", "r6", "r7"]),
    ("pair_32", ["r0", "r1"]),
    ("pair_33", ["r0", "r1", "r2"]),
    ("pair_39", ["r0", "r1", "r2", "r3", "r4"]),
]


def the_set(name="all"):
    if name == "ran":
        return RAN
    pairs = json.load(open(MANIFEST))["pairs"]
    return [(p, sorted(pairs[p]["routes"], key=lambda r: int(r[1:]))) for p in sorted(pairs, key=lambda p: int(p[5:]))]


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["pairs"]:
        print(" ".join(p for p, _ in the_set(*a[1:2])))
    elif a[:1] == ["routes"] and len(a) >= 2:
        print(" ".join(dict(the_set(*a[2:3]))[a[1]]))
    elif a[:1] == ["count"]:
        s = the_set(*a[1:2])
        print(len(s), "pairs,", sum(len(r) for _, r in s), "routes")
    else:
        sys.exit(__doc__)
