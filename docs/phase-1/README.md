# Phase 1 — Requirement Analysis & System Design

| Deliverable (from the Phase 1 brief) | Where |
|---|---|
| Software Requirement Specification | [SRS.md](SRS.md) |
| Use-case diagrams | [SRS §6.1](SRS.md#61-use-case-diagrams) · SVG files in [diagrams/](diagrams/) (regenerate with `python diagrams/make_diagrams.py`) |
| Functional requirements | [SRS §4](SRS.md#4-functional-requirements): FR-01 … FR-31 with acceptance criteria and status |
| Non-functional requirements | [SRS §5](SRS.md#5-non-functional-requirements): privacy, security, reliability, scalability, maintainability, performance, availability, auditability, reproducibility, explainability, data integrity, usability |
| User stories | [SRS §7](SRS.md#7-user-stories): US-01 … US-25 in six epics |
| System constraints | [SRS §8](SRS.md#8-system-constraints): technical, academic, legal/ethical |
| Risk analysis | [SRS §9](SRS.md#9-risk-analysis): 16 risks with likelihood × impact scoring |
| Initial system design and traceability | [SRS §10–11](SRS.md#10-initial-system-design) |
| Local model selection evidence | [model-benchmark.md](model-benchmark.md) |

Every one of the 25 functional requirements in the brief is implemented and covered by automated tests
(`tests/test_phase1.py`, `tests/test_flow.py`, `tests/test_units.py`).
