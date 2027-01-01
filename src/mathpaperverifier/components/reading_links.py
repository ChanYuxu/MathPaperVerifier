"""Link exact recurring identifiers and source text in one reader's book.

This is an optional, fully decoded and compared reading copy. Keep the
original checklist numbers, review-map, owner table, and full registry.
"""
from collections import Counter
import re

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:-]{13,}")
ALIAS = re.compile(r"~[1-9][0-9]*")
LITERAL = {"anchor","text","claim","reason","label","wording","questions","title","prior_rows",
           "source_lines","context_lines","premise_lines"}


def _visit(v, change, field=None):
    if field in LITERAL:
        return v
    if isinstance(v,str):
        return change(v)
    if isinstance(v,dict):
        return {k:_visit(x,change,k) for k,x in v.items()}
    if isinstance(v,list):
        return [_visit(x,change,field) for x in v]
    return v


def compress(header, rows):
    counts = Counter()
    def count(s):
        if NAME.fullmatch(s):
            counts[s]+=1
        return s
    for row in rows:
        if isinstance(row,dict):
            _visit(row,count)
    # Store each long identifier once. Short or rarely repeated names
    # would cost more to look up than to read.
    names = [s for s,n in counts.items() if (n-1)*(len(s)-5)>10]
    if sum((counts[s]-1)*(len(s)-5) for s in names)<280:
        return header,rows
    aliases = {s:"~"+str(i) for i,s in enumerate(names,1)}
    def replace(s):
        return aliases.get(s,s)
    compact = [_visit(v,replace) if isinstance(v,dict) else v for v in rows]
    return {**header,"names":names,
            "reading":header["reading"]+" ~K refers to literal names[K] (1-based). Use the full name in submissions."},compact


def restore(lines):
    names=lines[0].get("names")
    if not names:
        return lines
    def expand(s):
        return names[int(s[1:])-1] if ALIAS.fullmatch(s) else s
    return [lines[0],*(_visit(r,expand) if isinstance(r,dict) else r for r in lines[1:])]
