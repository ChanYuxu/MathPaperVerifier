"""Bounded scheduling signals, never proof or acceptance evidence."""
import json
from pathlib import Path
import re
import shlex


class ProofProgress:
    """One extension only after recent, distinct compiler diagnostics on the leased file."""
    def __init__(self, target):
        self.target = target
        self.errors = re.compile(r"^(?:\./)?"+re.escape(target)+r":(\d+):(\d+): error(?:\([^)]*\))?:([^\n]*)", re.M)
        self.seen = set()
        self.samples = []
        self.offset, self.buffer, self.next_poll = 0, b"", 0.
        self.extra = 0.
        self.decided = False

    def observe(self, item, elapsed):
        if (not isinstance(item,dict) or item.get("type") != "command_execution"
                or item.get("status") not in {"completed","failed"} or not isinstance(item.get("id"),str)
                or item["id"] in self.seen or not isinstance(item.get("aggregated_output"),str)):
            return
        try:
            command = item["command"]
            args = shlex.split(command) if isinstance(command,str) else command
            if not isinstance(args,list) or not args or not all(isinstance(x,str) for x in args):
                return
            if len(args)==3 and args[1] in {"-c","-lc"}:
                args = shlex.split(args[2].splitlines()[0])
            if len(args)<4 or args[:3]!=["lake","env","lean"] or args[3].removeprefix("./")!=self.target:
                return
        except (ValueError, KeyError, IndexError):
            return
        errors = self.errors.findall(item["aggregated_output"])
        # A declaration-wide heartbeat error is anchored at the theorem header.
        # It stays in the total, but is not a failing tactic's source position.
        local = [int(line) for line, _, message in errors
                 if not message.lstrip().startswith("(deterministic) timeout")]
        self.seen.add(item["id"])
        self.samples.append((elapsed, len(errors), min(local, default=0)))

    def poll(self, path: Path, elapsed):
        if self.decided or elapsed < self.next_poll:
            return
        self.next_poll = elapsed+1
        try:
            with path.open("rb") as stream:
                stream.seek(self.offset)
                chunk = stream.read(1024*1024)
                self.offset = stream.tell()
        except OSError:
            return
        *lines,self.buffer = (self.buffer+chunk).split(b"\n")
        if len(self.buffer)>4*1024*1024:
            self.buffer=b""
        for line in lines:
            try:
                event = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(event,dict) and event.get("type")=="item.completed":
                self.observe(event.get("item"),elapsed)

    def decide(self, elapsed, available):
        if not self.decided:
            self.decided = True
            if len(self.samples)>=3:
                (t,a,i),(u,b,j),(v,c,k) = self.samples[-3:]
                if (0 <= elapsed-v <= 120 and elapsed-t <= 300 and t<u<v and
                        a>b>c>0 and 0<i<=j<=k and k>i):
                    self.extra = min(300.,max(0.,available))
        return self.extra
