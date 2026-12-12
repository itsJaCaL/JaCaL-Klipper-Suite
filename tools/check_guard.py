"""Makes "0 problems" mean something: every test has to have run.

Both checkers call finish() at the very end. It fails the run when:
  - code sits after the line that prints the summary (it never runs),
  - a test function is defined but never run,
  - fewer checks ran than the last good run (tests skipped or lost).
When tests are removed on purpose, run the checker with --accept-fewer once.
"""
import ast
import json
import os
import sys

COUNTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'check_counts.json')


def structure(path, run_names):
    """Problems with the shape of a checker file."""
    tree = ast.parse(open(path, encoding='utf-8').read())
    probs = []
    # the summary (finish(), sys.exit() or the __main__ call) has to be the last thing in the file
    ends = [i for i, n in enumerate(tree.body) if any(k in ast.dump(n) for k in ("attr='finish'", "attr='exit'", "'__main__'"))]
    if not ends:
        probs.append('%s never calls check_guard.finish()' % os.path.basename(path))
    elif ends[-1] != len(tree.body) - 1:
        probs.append('%s has code after its summary (line %d on): it never runs'
                     % (os.path.basename(path), tree.body[ends[-1] + 1].lineno))
    defined = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and run_names(n.name)]
    src = open(path, encoding='utf-8').read()
    for name in defined:
        if src.count(name) < 2:     # defined, and never used anywhere
            probs.append('%s: %s is defined but never run' % (os.path.basename(path), name))
    return probs


def finish(name, count, what, errors):
    """Print the summary and exit. count = how many checks ran this time."""
    accept = '--accept-fewer' in sys.argv
    try:
        saved = json.load(open(COUNTS, encoding='utf-8'))
    except (OSError, ValueError):
        saved = {}
    was = saved.get(name, 0)
    if count < was and not accept:
        errors.append('%s: only %d %s ran, %d did last time - some tests were skipped or lost '
                      '(run with --accept-fewer if they were removed on purpose)' % (name, count, what, was))
        print('ERROR:', errors[-1])
    if not errors and (count > was or accept):
        saved[name] = count
        with open(COUNTS, 'w', encoding='utf-8') as f:
            json.dump(saved, f, indent=1, sort_keys=True)
            f.write('\n')
    print('\n%d problem(s). %d %s ran (last good run: %d).' % (len(errors), count, what, was))
    sys.exit(1 if errors else 0)
