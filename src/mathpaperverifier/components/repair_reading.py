"""One copy of each exact source, diagnostic and conflicting proposal within an author assignment."""
from collections import Counter
from ..core.contracts import canonical, digest, require

FILE = "repair-reading.json"
REF = "same_record"


def restore(book):
    def read(x):
        if type(x)==dict:
            if set(x)=={REF}:
                n=x[REF]
                require(type(n)==int and 1<=n<=len(book["records"]), "Unknown local repair reference.")
                return book["records"][n-1]
            return {k:read(v) for k,v in x.items()}
        if type(x)==list:
            return [read(v) for v in x]
        return x
    value=read(book["assignment"])
    require(digest(value)==book["sha256"],"Changed local repair instructions.")
    return value


def compact(value):
    counts, keys = Counter(), {}
    def scan(x):
        if type(x)==dict:
            if REF in x:
                raise ValueError("Reserved display tag")
            for v in x.values():
                scan(v)
        if type(x)==list:
            for v in x:
                scan(v)
        if type(x) in (str,list,dict) and (key:=canonical(x)) and len(key)>=90:
            keys[id(x)]=key
            counts[key]+=1
    try:
        scan(value)
    except ValueError:
        return None
    refs={}
    def encode(x):
        key = keys.get(id(x))
        if key and counts[key]>1:
            return {REF:refs.setdefault(key,(len(refs)+1,x))[0]}
        if type(x)==dict:
            return {k:encode(v) for k,v in x.items()}
        if type(x)==list:
            return [encode(v) for v in x]
        return x
    # A repeated enclosing record can hide earlier repetitions. Only share
    # records actually used twice in this projection.
    def tally(x, uses):
        if type(x)==dict:
            if set(x)=={REF}:
                uses[x[REF]]+=1
            else:
                for v in x.values():
                    tally(v,uses)
        if type(x)==list:
            for v in x:
                tally(v,uses)
    uses=Counter()
    tally(encode(value),uses)
    counts={k:uses[i] for k,(i,_) in refs.items() if uses[i]>1}
    if not counts:
        return None
    refs.clear()
    counts=Counter(counts)
    result=dict(sha256=digest(value),assignment=encode(value),records=[x for _,x in refs.values()],
                guide="same_record N is the exact Nth record (one based). Read distinct uses and every open issue.")
    require(canonical(restore(result))==canonical(value),"Lost local source evidence.")
    return result if len(canonical(result))<len(canonical(value)) else None
