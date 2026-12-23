# Contributing

**Something is wrong.** [Open an issue](https://github.com/m0-hassan/kicad-terrarium/issues/new/choose)
with the command, everything it printed, and the smallest project that shows it. A part that kt
judges wrongly counts as much as a crash.

**You have an idea.** Open an issue before you write a lot of code. The README says
[what kt doesn't do](README.md#what-kt-doesnt-do), and most of that is on purpose.

**You have a change.** This sets up the project and runs its tests:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/pytest
```

- A fix comes with a test that fails without it.
- kt never writes a file that it can't put back, and it refuses when it isn't sure. A change keeps
  both promises.
- [DEVELOPMENT.md](DEVELOPMENT.md) says how kt is built and why, what every result looks like, and
  which checks run before a merge.
