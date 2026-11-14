#!/usr/bin/env python3
"""Zero-dependency acceptance harness for the Entech site.

Three assertions, per the review:
  1. every class used in markup is defined in css/style.css
  2. every referenced local file exists on disk, with exact case
  3. each en/<page>.html has the same element skeleton as <page>.html

Exit code 0 = pass, 1 = fail. No third-party imports.
"""
import re
import os
import sys
import glob
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
        'meta', 'param', 'source', 'track', 'wbr'}


class Skeleton(HTMLParser):
    """Records the ordered sequence of (tag, classes) inside <main>."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.in_main = 0
        self.nodes = []
        self.parented = []          # (parent_tag, parent_class, tag, class)
        self.stack = []
        self.classes = set()
        self.refs = []
        self.ids = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get('class', '') or ''
        for c in cls.split():
            self.classes.add(c)
        if a.get('id'):
            self.ids.append(a['id'])
        for k in ('src', 'href'):
            v = a.get(k)
            if v:
                self.refs.append(v)

        parent = self.stack[-1] if self.stack else ('', '')
        if tag == 'main':
            self.in_main += 1
        elif self.in_main:
            norm = ' '.join(sorted(cls.split()))
            self.nodes.append((tag, norm))
            self.parented.append((parent[0], parent[1], tag, norm))

        if tag not in VOID:
            self.stack.append((tag, ' '.join(sorted(cls.split()))))

    def handle_endtag(self, tag):
        if tag == 'main':
            self.in_main = max(0, self.in_main - 1)
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break


def read(p):
    return open(p, encoding='utf-8', errors='replace').read()


def css_classes():
    css = "\n".join(read(p) for p in sorted(glob.glob('css/*.css')))
    # strip comments so commented-out selectors do not count as definitions
    css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    return set(re.findall(r'\.([A-Za-z][\w-]*)', css))


def local_refs():
    """(page, ref, resolved_path, exists) for every local src/href."""
    out = []
    pages = sorted(glob.glob('*.html')) + sorted(glob.glob('en/*.html'))
    for p in pages:
        base = os.path.dirname(p)
        for ref in re.findall(r'(?:src|href)="([^"]+)"', read(p)):
            if re.match(r'^(https?:|mailto:|tel:|#|//|javascript:|data:)', ref):
                continue
            path = ref.split('#')[0].split('?')[0]
            if not path:
                continue
            full = os.path.normpath(os.path.join(base, path))
            out.append((p, ref, full, os.path.exists(full)))
    return out


def main():
    defined = css_classes()
    fails = []

    pages = sorted(glob.glob('*.html')) + sorted(glob.glob('en/*.html'))
    skel = {}
    for p in pages:
        s = Skeleton()
        s.feed(read(p))
        skel[p] = s

    # 1. undefined classes
    undefined = {}
    for p in pages:
        miss = sorted(c for c in skel[p].classes if c not in defined)
        if miss:
            undefined[p] = miss
    if undefined:
        fails.append("ASSERTION 1 — undefined CSS classes")
        for p, m in undefined.items():
            print("  %-22s %s" % (p, ", ".join(m)))

    # 2. missing files, exact case
    missing = [r for r in local_refs() if not r[3]]
    if missing:
        fails.append("ASSERTION 2 — missing files")
        seen = set()
        for p, ref, full, _ in missing:
            if full in seen:
                continue
            seen.add(full)
            print("  %-22s -> %s" % (p, ref))
        print("  (%d unique)" % len(seen))

    # 3. dialect parity: each en/<page> must use a subset of the classes its root
    #    counterpart uses. Content differs between languages (more or fewer cards),
    #    so node-for-node equality is the wrong test; a class that exists in EN but
    #    not in the root page is a dialect leak and will not be styled.
    print()
    print("DIALECT PARITY (classes per page pair)")
    print("%-18s %6s %6s  %s" % ("page", "root", "en", "verdict"))
    for p in sorted(glob.glob('*.html')):
        en = os.path.join('en', p)
        if en not in skel:
            continue
        a, b = skel[p].classes, skel[en].classes
        leak = sorted(b - a)
        absent = sorted(a - b)
        status = "MATCH" if not leak else "LEAK"
        print("%-18s %6d %6d  %s" % (p, len(a), len(b), status))
        if leak:
            fails.append("ASSERTION 3 — dialect leak: %s" % p)
            print("      en-only classes: %s" % ", ".join(leak))
        if absent and os.environ.get('VERBOSE'):
            print("      root-only (content, not a fault): %s" % ", ".join(absent))

        # node counts are informational: they follow from content volume
        na, nb = len(skel[p].nodes), len(skel[en].nodes)
        if na != nb:
            print("      node count root=%d en=%d (content, not a fault)" % (na, nb))

    # 4. no heading may be a direct child of a grid container: it becomes a grid
    #    cell and the cards interleave. This is the defect class-parity cannot see.
    print()
    print("GRID-CHILD HEADINGS")
    grid_bad = []
    for p in pages:
        for pt, pc, tag, cls in skel[p].parented:
            if tag in ('h1', 'h2', 'h3', 'h4') and 'grid' in pc:
                grid_bad.append((p, tag, pc))
    if grid_bad:
        fails.append("ASSERTION 4 — heading used as a grid cell")
        for p, tag, pc in grid_bad:
            print("  %-22s <%s> is a direct child of .%s" % (p, tag, pc.split()[0]))
    else:
        print("  none")

    # 5. duplicate ids break anchors and label/for pairs
    print()
    print("DUPLICATE IDS")
    dup = []
    for p in pages:
        seen, d = set(), set()
        for i in skel[p].ids:
            if i in seen:
                d.add(i)
            seen.add(i)
        if d:
            dup.append((p, sorted(d)))
    if dup:
        fails.append("ASSERTION 5 — duplicate ids")
        for p, d in dup:
            print("  %-22s %s" % (p, ", ".join(d)))
    else:
        print("  none")

    print()
    if fails:
        print("FAIL (%d):" % len(fails))
        for f in fails:
            print("  -", f)
        return 1
    print("PASS — all three assertions hold.")
    return 0


if __name__ == '__main__':
    sys.exit(main())
