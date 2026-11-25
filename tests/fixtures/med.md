# Chronic Kidney Disease and Pembrolizumab

## Background

Chronic kidney disease (CKD) is common in patients receiving immune checkpoint inhibitors.
Pembrolizumab, a PD-1 inhibitor, has been associated with acute kidney injury (AKI).

## Methods

We enrolled 412 patients with chronic kidney disease between January 2019 and March 2022.
Myocardial infarction and heart failure were recorded as adverse events of special interest.

| Characteristic | Cohort (n=412) | Control (n=380) |
|---|---|---|
| Age, median | 67 | 65 |
| eGFR, mL/min | 48 | 52 |

> This exploratory analysis was not powered for subgroup comparisons.

- Overall survival was similar between groups.
- Progression-free survival favored combination therapy.

Inline code such as `eGFR < 60` must survive translation untouched.

```python
# 这段代码不该被翻译
def egfr(creatinine, age, sex):
    return 141 * (min(creatinine / 0.9, 1) ** -0.411) * (0.993 ** age)
```

Concluding remark: renal function should be monitored monthly in this population.
