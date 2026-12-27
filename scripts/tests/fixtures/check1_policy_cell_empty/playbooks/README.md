# Playbook catalog (fixture: check1 empty Policy cell)

This fixture is deliberately broken for
`scripts/check-doc-consistency.py` check1: the Policy cell below is left
blank. An explicit `なし` passes (see `clean_baseline/`); a blank does not.

| Playbook | 対象 | 用途 | `tester-gate` | Policy | 主な role / 実装 |
| --- | --- | --- | --- | --- | --- |
| [`sample.yml`](sample.yml) | `localhost` | fixture用ダミー | `safe-readonly` |  | none |
