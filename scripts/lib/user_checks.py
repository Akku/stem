"""Guides for acceptance criteria only the user can check (R-LIFECYCLE 1.5, marker `[user]`; TASK-674). Used by check-backlog-done.py and user-waits.py.
A guide is due once a started task has no open AC left but `[user]` ones (an AC waiting for its own usage probe does not count as open work).
It is a notes block: 'User check AC#n: <why no agent can check it>', then numbered steps.
Catch metric: refused commits that led to a guide or to a check by an agent; no catch by 2027-06-30: turn the refusal into a notice."""
import re

AC_OPEN = re.compile(r"^- \[ \] #(\d+) (.*?)[ \t]*$", re.M)
HEAD = re.compile(r"^[ \t#*]*User check AC#(\d+):[ \t*]*(.*)$", re.M)
STEPS = re.compile(r"\A(?:\n[ \t]*\S.*)*?\n\s*1[.)][ \t]+\S")   # the first step follows the heading (its text may wrap), with no other paragraph between


def is_user(ac_text):
    """The marker counts at the start or the end of the AC text; an AC that only mentions `[user]` is agent work."""
    return re.search(r"^\[user\]|\[user\]$", ac_text.strip(), re.I) is not None


def section(text, name, suffix=""):
    m = re.search(rf"<!-- {name}:BEGIN{suffix} -->(.*?)<!-- {name}:END{suffix} -->", text, re.S)
    return m.group(1) if m else ""


def missing_guides(text, tid, status, st):
    """Numbers of the [user] ACs that need a guide and have none. `st`: the status names (stem_status.load())."""
    if st.active == st.todo or status in (st.todo, st.done, ""):   # two status names: a new task is active at once, no moment to check
        return []
    acs = AC_OPEN.findall(section(text, "AC"))
    if any(not is_user(t) and not t.endswith(f"[probe: {tid}#{n}]") for n, t in acs):
        return []
    notes = section(text, "SECTION:NOTES")
    heads, have = list(HEAD.finditer(notes)), set()
    for h, nxt in zip(heads, heads[1:] + [None]):
        if re.match(r"[^<\s]", h.group(2)) and STEPS.search(notes[h.end():nxt.start() if nxt else len(notes)]):
            have.add(h.group(1))
    return [n for n, t in acs if is_user(t) and n not in have]
