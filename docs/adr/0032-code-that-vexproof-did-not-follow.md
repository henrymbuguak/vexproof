# ADR 0032: Functions that import a name they are given, and packages from outside PyPI

**Status:** accepted · **Date:** 2026-12-31 · Extends ADRs 0022, 0024 and 0031 · Evidence: the held-out evaluation of
`v1.0.0-rc.2` ([record](../../eval/results/v1.0.0-rc.2/held-out-run.md))

## Context

`v1.0.0-rc.2` missed the target of ADR 0030 on 25 new projects. Its wrong claims had two causes, and every release
so far has both.

- **`eventlet` loads `dnspython` with a function of its own.** `import_patched("dns")` passes the name through three
  functions to `__import__`. vexproof saw a computed import at one end, a plain string at the other, and no
  connection. Three clears of `dnspython` were wrong.
- **Packages that do not come from PyPI were skipped without a word.** OpenContracts installs one from a Git address,
  and that package loads `pdfminer`. vexproof called `pdfminer` never loaded.

The first also showed that vexproof has two answers to "is this package loaded". The package-level closure clears whole
packages, and follows import statements only. The module-level one also follows strings, plugins and framework rules
(ADRs 0022, 0031). A package could be cleared by the first while the second knew that it loads.

## Decision

Each rule only adds modules to what the project loads, or withholds a claim.

- **A function that hands a parameter on to an import function is an import function too.** So is one that hands it to
  such a function, and a class that keeps it and imports it later (`LazyLoader("numpy")`). What their calls name is
  loaded. A partly literal name (`"dns." + pkg`) loads every module that fits it, in any package. Project code can call
  the functions of a package it imports; one library calling another's is not followed.
- **A package is not cleared if any of its modules is reached** in the module-level closure.
- **What the project installs from a Git address, a URL or a path outside the repository is named, and stops clears.**
  This covers requirements files, lockfiles, the project's own metadata and `pip install` with an address in deploy
  files. "Never loaded" is not said either: a blocker alone kept that claim, and that is what was wrong on OpenContracts.
  The project itself (`-e .`) does not count, nor does a line for another platform.
- **A folder of the repository that is installed as a package stops clears.** Its code is read with the project's, but
  what it requires is not.
- **Only names are shown,** never addresses, because an address can hold a password.

A model has no part in this.

Not chosen: downloading the Git address and reading it. It would keep the claims that this rule gives up, but it means
fetching code from any host a project names. It can come later.

## Consequences

Free scans without a model, scored against the published runs and labels:

| | 25 projects of the second evaluation | | 42 earlier projects | |
|---|---:|---:|---:|---:|
| | Before | After | Before | After |
| Clears | 16 | 13 | 103 | 62 |
| of these, checked by a run | 16 in 3 groups | 13 in 2 groups | 37 in 24 groups | 36 in 23 groups |
| of these, wrong | 3 | 0 | 0 | 0 |
| "Never loaded", left open, checked | 118 in 60 groups | 95 in 52 groups | 250 in 88 groups | 236 in 83 groups |
| of these, wrong | 4 in 3 groups | 0 | 0 | 0 |
| Loaded modules that the scans missed | 1,193 | 1,031 | 123 | 123 |

- **This is not a held-out result,** and `v1.0.0` still waits. The rules were written after reading these very runs, so 0
  wrong is what they were built to give. The published result of `v1.0.0-rc.2` does not change.
- On the six tuning projects 775 of 776 verdicts are the same, with and without recorded model answers. The other is the
  `zipp` clear below, so 34 clears in 22 groups are left there (35 in 23 before). *(Corrected on the day it was
  written: it first said that all 776 were the same, because that check had reused saved scans.)*
- **41 clears on the earlier projects are given up, and nothing showed that they were wrong.** 40 are of GitPython on
  fastapi-realworld, on a version that no run installed. The package-level closure cleared it while the module-level
  one said that `git` loads, because `black` holds the string `"git.exe"`. That reading is too careful, but a clear
  that vexproof contradicts itself cannot stand. The other is `zipp` on djangogirls.
- Seven of the 67 projects install a package from outside PyPI. They have no clears, and vexproof no longer calls any of
  their packages never loaded.
- Still not followed: a function of one library called by another library, and names read from data.
