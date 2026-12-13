# Repository migration — 2026-12-13

AI Platform application code and learning records were separated from the AWS/EKS
infrastructure repository. Only the local Python package, tests, examples, glossary,
agent instructions and learning records are imported here. No Terraform, AWS state,
credentials or infrastructure workflows are included.

## Layout

| Original path in `vllm_eks` | Current path |
| --- | --- |
| `platform/api/src/` | `src/` |
| `platform/api/tests/` | `tests/` |
| `platform/api/examples/` | `examples/` |
| `platform/api/pyproject.toml` | `pyproject.toml` |
| `docs/learning/` | `docs/learning/` |

The roadmap HTML remains a local ignored file. A fresh virtualenv is created here;
the original virtualenv is not reused as the new repository environment. Historical
measurements in W01/W02 records are retained and are not claims about the new checkout.

## Source history

The import keeps W01 and W02 as separate commits with source attribution. Commit
IDs change because the package is moved to the repository root. Original sources:

- W01: `vllm_eks` commit `0f6a63b96f7c9d724c08a83bbba25980b67cbea1` and
  [PR #53](https://github.com/wlodarczyk-devops/vllm_eks/pull/53).
- W02: `vllm_eks` commit `02f632ae2bea24b184189040b6987d43ae38e924` and
  [PR #54](https://github.com/wlodarczyk-devops/vllm_eks/pull/54).

GitHub does not support deleting merged PR history. Those PRs remain historical;
their code is reverted in the infrastructure repository without rewriting history.
Old weekly issues are removed only after their replacements are verified here.

## Issue mapping

| Week | Former `vllm_eks` issue | Current issue |
| --- | --- | --- |
| W01 | #25 | [#1](https://github.com/wlodarczyk-devops/ai_platform/issues/1) |
| W02 | #26 | [#2](https://github.com/wlodarczyk-devops/ai_platform/issues/2) |
| W03 | #27 | [#3](https://github.com/wlodarczyk-devops/ai_platform/issues/3) |
| W04 | #28 | [#4](https://github.com/wlodarczyk-devops/ai_platform/issues/4) |
| W05 | #29 | [#5](https://github.com/wlodarczyk-devops/ai_platform/issues/5) |
| W06 | #30 | [#6](https://github.com/wlodarczyk-devops/ai_platform/issues/6) |
| W07 | #31 | [#7](https://github.com/wlodarczyk-devops/ai_platform/issues/7) |
| W08 | #32 | [#8](https://github.com/wlodarczyk-devops/ai_platform/issues/8) |
| W09 | #33 | [#9](https://github.com/wlodarczyk-devops/ai_platform/issues/9) |
| W10 | #34 | [#10](https://github.com/wlodarczyk-devops/ai_platform/issues/10) |
| W11 | #35 | [#11](https://github.com/wlodarczyk-devops/ai_platform/issues/11) |
| W12 | #36 | [#12](https://github.com/wlodarczyk-devops/ai_platform/issues/12) |
| W13 | #37 | [#13](https://github.com/wlodarczyk-devops/ai_platform/issues/13) |
| W14 | #38 | [#14](https://github.com/wlodarczyk-devops/ai_platform/issues/14) |
| W15 | #39 | [#15](https://github.com/wlodarczyk-devops/ai_platform/issues/15) |
| W16 | #40 | [#16](https://github.com/wlodarczyk-devops/ai_platform/issues/16) |
| W17 | #41 | [#17](https://github.com/wlodarczyk-devops/ai_platform/issues/17) |
| W18 | #42 | [#18](https://github.com/wlodarczyk-devops/ai_platform/issues/18) |
| W19 | #43 | [#19](https://github.com/wlodarczyk-devops/ai_platform/issues/19) |
| W20 | #44 | [#20](https://github.com/wlodarczyk-devops/ai_platform/issues/20) |
| W21 | #45 | [#21](https://github.com/wlodarczyk-devops/ai_platform/issues/21) |
| W22 | #46 | [#22](https://github.com/wlodarczyk-devops/ai_platform/issues/22) |
| W23 | #47 | [#23](https://github.com/wlodarczyk-devops/ai_platform/issues/23) |
| W24 | #48 | [#24](https://github.com/wlodarczyk-devops/ai_platform/issues/24) |
| W25 | #49 | [#25](https://github.com/wlodarczyk-devops/ai_platform/issues/25) |
| W26 | #50 | [#26](https://github.com/wlodarczyk-devops/ai_platform/issues/26) |
| W27 | #51 | [#27](https://github.com/wlodarczyk-devops/ai_platform/issues/27) |
| W28 | #52 | [#28](https://github.com/wlodarczyk-devops/ai_platform/issues/28) |

## Acceptance

W01/W02 acceptance remains partial. The four timeout/cancellation tests must be
predicted individually before running them. No W03 work is implemented as part
of the migration. Verification results for this checkout are recorded below.

## Verification in ai_platform — 2026-12-13

Fresh `.venv` created with Python 3.15.2 and editable installation completed:
`.venv/bin/python -m pip install --no-cache-dir -e ".[dev]"`.

| Command from the repository root | Actual result |
| --- | --- |
| `.venv/bin/python -m pytest -q -k 'not timeout and not cancellation'` | 70 passed, 4 deselected in 0.63s; exit 0 |
| `.venv/bin/python -m mypy` | No issues in 5 source files; exit 0 |
| `.venv/bin/python -m pip check` | No broken requirements; exit 0 |
| `.venv/bin/python examples/poll_timing.py` | Limit 1: 0.6143s; limit 4: 0.1543s; exit 0 |

The timing example uses twelve simulated 50 ms calls. Import inspection resolved
`ai_platform_api.domain` inside this repository's `src/` directory. All source and
test modules were compared byte for byte with the original package and match.
Local Markdown links were checked. No full-suite or GPU benchmark is claimed.
Direct dependencies remain pinned; transitive dependencies are not locked.

The four timeout/cancellation tests remain excluded pending learner predictions.
W01/W02 unaided explanations remain pending. No W03 implementation or paid
infrastructure operations were performed during the split.

## Completed cleanup

- `ai_platform` is private, with `main` published and W01–W28 tracked as #1–#28.
- `vllm_eks` rollback commit `b4a582d` reverts the effects of learning PRs #53/#54.
  Its file tree was compared to pre-learning commit `8ad1378` and is identical.
- Former learning issues #25–#52 and remote learning branches were deleted.
  The eight infrastructure issues and open infrastructure PRs #19/#21 remain.
- Merged learning PRs #53/#54 remain as GitHub history; GitHub has no PR deletion
  operation. No commit history was rewritten in the infrastructure repository.
- The old local learning files/environment were archived outside both repositories;
  the original infrastructure checkout was synchronized with the rollback.
  Its pre-existing untracked AGENTS.md was preserved.
- After the old package was removed from its original location, an installed-package
  import/JSON round-trip smoke check passed from `/private/tmp`, resolving the module
  to this repository's `src/ai_platform_api/domain.py`.

The active application checkout is
`/Users/koxu/Desktop/Learning/ML_path/ai_platform`. Continue future learning work here.
W01/W02 understanding and the four prediction-gated tests remain pending; W03
has not been implemented by this migration.
