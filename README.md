# Taint Recall

Undo only what a bad change actually touched.

Work in progress, mock data only.

## Develop

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python tasks.py check
```

## Results

<!-- results:start -->
**Development**

| System | Scenarios solved | Text-only cases | Wrong undos | Misses | Undo precision | Undo recall | Unrelated records changed |
|---|---|---|---|---|---|---|---|
| B1 follow every link | 48/161 | 3/25 | 145 | 122 | 50.3% | 61.5% | 145 of 40191 |
| B2 ID-field match | 48/161 | 3/25 | 84 | 143 | 60.2% | 53.1% | 84 of 40191 |
| B3 rules engine | 141/161 | 5/25 | 20 | 4 | 91.5% | 90.0% | 20 of 40191 |

Development scenarios were used to tune the prompts, so they flatter the agent.

![Scenarios solved](docs/solved.svg)
![Wrong undos](docs/wrong_undos.svg)

Regenerate: `python eval/report.py`.
<!-- results:end -->
