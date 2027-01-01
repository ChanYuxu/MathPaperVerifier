"""Check traceability of design decisions without purporting to accept a manuscript."""
from collections import Counter
from pathlib import Path
import re
from unittest import TestCase


class ArchitectureIndex(TestCase):
    def test_each_construction_item_maps_to_real_implementation_and_regression(self):
        root=Path(__file__).resolve().parents[1]
        table=root/"docs/BUILD-CHECKLIST.md"
        lines=table.read_text().splitlines()
        rows={n:line for line in lines if (hit:=re.match(r"^\| (P[012]\.\d{2}|[GJWA]\d{2}) \|",line))
              for n in (hit[1],)}
        expected={f"P{k}.{i:02d}" for k,n in enumerate((14,15,15)) for i in range(1,n+1)}
        expected.update(f"{name}{i:02d}" for name,n in (("G",15),("J",14),("W",12),("A",12))
                        for i in range(1,n+1))
        self.assertEqual(set(rows),expected)
        counts=Counter(line.split("|")[1].strip() for line in lines if line.startswith("| "))
        for n,line in rows.items():
            with self.subTest(requirement=n):
                self.assertEqual(counts[n],1)
                links=re.findall(r"\[([^\]]+)\]\(([^)]+)\)",line)
                if n.startswith("P"):
                    self.assertEqual([label for label,_ in links],["实现","回归"])
                    self.assertTrue(links[1][1].startswith("../tests/"))
                for _,ref in links:
                    path=(table.parent/ref.split("#",1)[0]).resolve()
                    self.assertTrue(path.is_relative_to(root) and path.is_file(),ref)
                for ref in re.findall(r"\bP[012]\.\d{2}\b",line):
                    self.assertIn(ref,expected)

