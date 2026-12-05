#!/usr/bin/env python3
"""Numbers-only proof block for a learning or field report (promote-learning, retro field report).
Every field is checked against a strict pattern, so free text, paths, names and secrets cannot get in; a bad value aborts with exit 2.
Usage: scripts/proof-block.py --rule R-ID --metric name --before N --after N --n N --models a,b --effort medium --stem-version X.Y.Z --grade G0..G3 [--unit k]"""
import argparse, re, sys

PAT = {
    "rule": r"R-[A-Z][A-Z0-9-]{1,30}",
    "metric": r"[a-z][a-z0-9_]{1,40}",
    "before": r"-?\d{1,9}(\.\d{1,3})?",
    "after": r"-?\d{1,9}(\.\d{1,3})?",
    "n": r"\d{1,6}",
    "models": r"[a-z][a-z0-9.-]{1,30}(,[a-z][a-z0-9.-]{1,30}){0,4}",
    "effort": r"low|medium|high|xhigh|max",
    "stem_version": r"\d{1,3}\.\d{1,3}\.\d{1,3}",
    "grade": r"G[0-3]",
    "unit": r"|k|M|%|s|turns",
}

# TASK-535: allowed form and a valid example per field, shown on refusal (never the rejected value).
HINT = {
    "rule": ("R- plus 2-31 upper-case letters, digits or hyphens, the first one a letter", "R-EXAMPLE"),
    "metric": ("lower-case letters, digits and underscores, starting with a letter, 2-41 characters, no spaces", "cache_read_per_task"),
    "before": ("a number: optional minus, 1-9 digits, optional point with 1-3 decimals", "12.5"),
    "after": ("a number: optional minus, 1-9 digits, optional point with 1-3 decimals", "9"),
    "n": ("a whole number, up to 6 digits", "8"),
    "models": ("1-5 model ids separated by commas, no spaces; each id 2-31 characters: lower-case letters, digits, dots or hyphens, starting with a letter", "claude-opus-5-5,claude-sonnet-5-5"),
    "effort": ("one of low, medium, high, xhigh, max", "medium"),
    "stem_version": ("three dot-separated whole numbers, each 1-3 digits", "2.5.1"),
    "grade": ("one of G0, G1, G2, G3", "G2"),
    "unit": ("empty or one of k, M, %, s, turns", "k"),
}


def refusal(bad):
    lines = ["proof-block: refused, field(s) not matching the allowed pattern (numbers and fixed words only):"]
    for k in bad:
        form, ex = HINT[k]
        lines.append(f"  --{k.replace('_', '-')}: allowed {form}; example: {ex}")
    return "\n".join(lines)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for k in PAT:
        ap.add_argument("--" + k.replace("_", "-"), dest=k, default="" if k == "unit" else None)
    a = vars(ap.parse_args(argv))
    bad = [k for k, p in PAT.items() if a[k] is None or not re.fullmatch(p, a[k])]
    if bad:
        print(refusal(bad), file=sys.stderr)
        return 2
    u = a["unit"]
    print("**Proof (numbers only; no project data)**")
    print("| Rule | Metric | Before | After | N | Models | Effort | STEM | Grade |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    print(f"| {a['rule']} | {a['metric']} | {a['before']}{u} | {a['after']}{u} | {a['n']} | {a['models']} | {a['effort']} | {a['stem_version']} | {a['grade']} |")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
